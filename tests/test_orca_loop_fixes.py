"""Regression tests for fix round 1 (F1-F10, R1-R21 in .omc/plans/orca-issue-loop.md). Offline: fake runner/clock."""
import contextlib
import io
import json
import sys
import time
import types
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from orca_loop_support import NOW, REPO, Base, FakeClock, load_cli, raw_issue  # noqa: E402
from orcaloop import classify, config, executor, issues, loop, models, state  # noqa: E402
from orcaloop.runner import Result, Runner  # noqa: E402

AGENTS = ("codex", "agy", "claude", "copilot")


def local_ts(*parts):
    return datetime(*parts).timestamp()


class FixBase(Base):
    def agent_spawns(self):
        return [s for s in self.runner.spawned if s["argv"][0] in AGENTS]

    def seed(self, records, **extra):
        store = self.store()
        st = state.fresh()
        st["issues"] = records
        st.update(extra)
        store.save(st)

    def patch_run(self, predicate, result):
        orig = self.runner.run
        self.runner.run = lambda argv, cwd=None, timeout=120: result if predicate(argv) else orig(argv, cwd, timeout)

    def only(self, number, *labels):
        self.runner.issues[REPO] = [raw_issue(number, labels)]


class WorkerContractTests(FixBase):
    def test_f1_stale_result_is_deleted_before_every_launch(self):
        self.only(3, "p0")
        seen = []

        def behave(argv, cwd):
            seen.append((Path(cwd) / ".orca-loop" / "result.json").exists())
            if len(seen) == 1:
                self.runner.dirty.add(cwd)
                return self.runner.work(cwd)  # valid result, but the tree is dirty -> rejected
            return 0, "did nothing"

        self.runner.behaviors["codex"] = behave
        self.drain(self.make_loop())
        self.assertEqual(seen, [False, False, False])
        self.assertEqual(self.statuses()[f"{REPO}#3"], "failed")

    def test_f2_commands_get_git_common_dir_and_permission_flags(self):
        cfg = config.load()
        cand = lambda agent: {"agent": agent, "id": "m", "effort": "high"}
        build = lambda agent, common="/g/.git": executor.build_command(cfg, cand(agent), "P", "/w", common)
        codex = build("codex")
        self.assertEqual(codex[codex.index("--add-dir") + 1], "/g/.git")
        self.assertEqual(codex[codex.index("--sandbox") + 1], "workspace-write")
        self.assertIn("sandbox_workspace_write.network_access=true", codex)
        claude = build("claude")
        self.assertEqual(claude[claude.index("--permission-mode") + 1], "bypassPermissions")
        self.assertEqual(claude[claude.index("--add-dir") + 1], "/g/.git")
        self.assertNotIn("acceptEdits", claude)
        copilot = build("copilot")
        self.assertEqual(copilot[copilot.index("--add-dir") + 1], "/g/.git")
        for agent in ("codex", "claude", "copilot", "antigravity"):
            self.assertFalse([t for t in build(agent) if "{" in t and "}" in t and t != "P"], agent)
        self.assertNotIn("--add-dir", build("codex", common=""))  # unknown dir: flag and value dropped together

    def test_f2_loop_passes_the_worktrees_git_common_dir(self):
        self.only(3, "p0")
        self.drain(self.make_loop())
        argv = self.agent_spawns()[0]["argv"]
        wt = self.store().load()["issues"][f"{REPO}#3"]["worktree"]
        self.assertEqual(wt["git_common_dir"], f"{wt['path']}/.git-common")
        self.assertEqual(argv[argv.index("--add-dir") + 1], wt["git_common_dir"])


class ClassificationFixTests(FixBase):
    CODEX = ("ERROR: You’ve hit your usage limit. Upgrade to Plus to continue using Codex "
             "(https://chatgpt.com/explore/plus), or try again at Jan 1st, 2027 9:18 AM.")

    def test_f3_real_codex_sample_is_quota_with_local_reset(self):
        kind, reset = classify.classify(1, "warming up\n" + self.CODEX, NOW)
        self.assertEqual((kind, reset), ("quota", local_ts(2027, 1, 1, 9, 18)))

    def test_f3_earlier_log_lines_do_not_decide_the_outcome(self):
        noise = ["grep: quota exceeded handler", "rate limit exceeded in retry.go", "HTTP 401 Unauthorized fixture",
                 "network error simulated", "model foo does not exist"]
        output = "\n".join(noise + ["ok line"] * 70 + ["FAILED (failures=2)"])
        self.assertEqual(classify.classify(1, output, NOW)[0], "failed")
        self.assertEqual(classify.classify(1, "\n".join(["ok line"] * 3 + noise[:1]), NOW)[0], "quota")

    def test_f3_exit_zero_needs_a_provider_error_marker(self):
        self.assertEqual(classify.classify(0, "Error: quota exceeded handling fixed", NOW)[0], "success")
        self.assertEqual(classify.classify(0, "all done\nAGY_ERROR rpc RESOURCE_EXHAUSTED", NOW)[0], "quota")
        self.assertEqual(classify.classify(0, "ERROR: boom", NOW)[0], "failed")

    def test_f3_bare_words_are_not_incidents(self):
        for text in ("quota table updated", "authentication module refactored", "network layer tests", "no such file"):
            self.assertEqual(classify.classify(1, text, NOW)[0], "failed", text)

    def test_f3_claude_json_output(self):
        err = json.dumps({"type": "result", "is_error": True, "result": "Claude AI usage limit reached|1795566000"})
        self.assertEqual(classify.classify(1, "log\n" + err, NOW), ("quota", 1795566000.0))
        ok = json.dumps({"type": "result", "is_error": False, "result": "documented the rate limit exceeded path"})
        self.assertEqual(classify.classify(0, ok, NOW)[0], "success")

    def test_f4_dated_reset_formats(self):
        p = lambda text: classify.parse_reset(text, NOW)
        self.assertEqual(p("try again at Jan 1st, 2027 9:18 AM."), local_ts(2027, 1, 1, 9, 18))
        self.assertEqual(p("Mon Dec 7th, 2026 11:05 PM"), local_ts(2026, 12, 7, 23, 5))
        self.assertEqual(p("resets Dec 2, 2026 12:00 AM"), local_ts(2026, 12, 2, 0, 0))
        self.assertEqual(p("try again at Feb 23rd, 2027 12:30 pm"), local_ts(2027, 2, 23, 12, 30))

    def codex_dir(self, *lines):
        d = Path(self.tmpdir.name) / "sessions"
        d.mkdir(exist_ok=True)
        (d / "a.jsonl").write_text("\n".join(json.dumps(line) for line in lines) + "\n")
        self.cfg["codex_session_globs"] = [str(d)]

    def limit_event(self, message=None):
        return {"type": "event_msg", "payload": {"type": "task_complete", "error": {
            "message": message or self.CODEX, "codex_error_info": "usage_limit_exceeded"}}}

    def test_f5_codex_usage_limit_event_means_exhausted_until_reset(self):
        self.codex_dir({"payload": {"type": "agent_message"}}, self.limit_event())
        info = models.probe_codex(self.cfg, NOW)
        self.assertEqual(info, {"remaining": 0.0, "reset": local_ts(2027, 1, 1, 9, 18)})
        self.assertIsNone(models.probe_codex(self.cfg, local_ts(2027, 1, 2)))  # reset passed: back to unknown

    def test_f5_loop_does_not_launch_codex_while_exhausted(self):
        self.codex_dir(self.limit_event())
        self.only(3, "p0")
        self.drain(self.make_loop())
        names = {s["argv"][0] for s in self.agent_spawns()}
        self.assertNotIn("codex", names)
        self.assertEqual(self.statuses()[f"{REPO}#3"], "done")


class ModelOrderTests(FixBase):
    def test_f6_light_models_last_for_critical_first_for_low(self):
        self.runner.agents["codex"] = ["zed-1", "zed-2"]  # zed-1 is Orca's default
        self.runner.descriptions["zed-1"] = "Fast and affordable model for easier tasks"
        cands = models.discover_models(self.runner, self.cfg)
        self.assertEqual({c["id"]: c["light"] for c in cands}, {"zed-1": True, "zed-2": False, "qux-2": False,
                                                                 "claude-x": False})
        pick = lambda sev: models.select(cands, {}, {}, self.cfg, sev, NOW)[0]["id"]
        self.assertEqual((pick("critical"), pick("high")), ("zed-2", "zed-2"))
        self.assertEqual(pick("low"), "zed-1")
        self.assertEqual(pick("medium"), "zed-1")  # unchanged: default model first
        self.assertFalse(models.select(cands, {}, {}, self.cfg, "critical", NOW)[0]["claude"])


class TrustTests(FixBase):
    def queue(self, raws, **cfg):
        self.cfg.update(cfg)
        self.runner.issues[REPO] = raws
        found, _ = issues.discover(self.runner, [REPO])
        return issues.build_queue(found, self.cfg, {}, NOW, self.cfg["login"])

    def test_f7_login_resolved_via_gh_and_cached(self):
        self.cfg["login"] = None
        self.runner.issues[REPO] = [raw_issue(1, ["bug"], assignees=[{"login": "me"}]),
                                    raw_issue(2, ["bug"], assignees=[{"login": "someone"}])]
        worker = self.make_loop()
        self.assertEqual(worker.tick(dry_run=True)["issue"], f"{REPO}#1")
        self.drain(worker)
        self.assertEqual(self.store().load()["login"], "me")
        lookups = [c for c in self.runner.calls if c[:3] == ["gh", "api", "user"]]
        self.assertEqual(len(lookups), 2)  # dry-run (uncached) + the first real pick; later picks use the cache
        self.assertEqual(self.statuses(), {f"{REPO}#1": "done"})

    def test_f8_untrusted_authors_are_skipped_each_time(self):
        queue, skipped = self.queue([raw_issue(1, ["bug"], author={"login": "Stranger"}),
                                     raw_issue(2, ["bug"], author={"login": "ME"}),
                                     raw_issue(3, ["bug", "ai-ready"], author={"login": "stranger"}),
                                     raw_issue(4, ["bug"], author=None)])
        self.assertEqual([i["number"] for i in queue], [2, 3])
        self.assertEqual({i["number"]: r for i, r in skipped}, {1: "untrusted author", 4: "untrusted author"})

    def test_f8_configured_authors_and_labels(self):
        queue, _ = self.queue([raw_issue(1, ["bug"], author={"login": "bob"}), raw_issue(2, ["bug", "vetted"],
                                                                                            author={"login": "x"})],
                              trusted_authors=["Bob"], trust_labels=["vetted"])
        self.assertEqual([i["number"] for i in queue], [1, 2])

    def test_f8_unknown_login_trusts_nobody_but_labels(self):
        queue, _ = self.queue([raw_issue(1, ["bug"], author={"login": "me"}), raw_issue(2, ["ai-ready"])], login=None)
        self.assertEqual([i["number"] for i in queue], [2])

    def test_f8_untrusted_issue_never_reaches_an_agent(self):
        self.runner.issues[REPO] = [raw_issue(3, ["p0"], author={"login": "stranger"})]
        out = self.make_loop().tick(dry_run=True)
        self.assertEqual((out["action"], out["queued"], out["skipped_untrusted"]), ("idle", 0, 1))
        self.drain(self.make_loop())
        self.assertEqual(self.agent_spawns(), [])


class DaemonAndAutomationTests(FixBase):
    def ctx(self, worker):
        return types.SimpleNamespace(store=self.store(), clock=self.clock, loop=lambda: worker)

    def test_f9_run_survives_tick_exceptions_and_always_sleeps(self):
        results = iter([RuntimeError("gh exploded"), loop.RETRY, loop.RETRY, loop.IDLE])

        class Flaky:
            def tick(self, dry_run=False):
                item = next(results)
                if isinstance(item, Exception):
                    raise item
                return item

        cli, ctx = load_cli(), self.ctx(Flaky())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            cli.cmd_run(ctx, types.SimpleNamespace(max_ticks=4, interval=60))
        ctx.store.release()
        self.assertEqual(self.events("tick_error")[0]["error"], "RuntimeError: gh exploded")
        self.assertGreaterEqual(self.clock.t - NOW, 60 + 1 + 1)  # error -> interval, each RETRY -> at least 1s

    def test_f9_tick_command_records_error_and_exits_nonzero(self):
        class Broken:
            def tick(self, dry_run=False):
                raise ValueError("bad state")

        cli, ctx = load_cli(), self.ctx(Broken())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = cli.cmd_tick(ctx, types.SimpleNamespace(dry_run=False, precheck=False))
        ctx.store.release()
        self.assertEqual(code, 1)
        self.assertTrue(self.events("tick_error"))

    def test_f10_precheck_fails_even_for_dry_run(self):
        class Fine:
            def tick(self, dry_run=False):
                return {"action": "idle"}

        cli, ctx = load_cli(), self.ctx(Fine())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.cmd_tick(ctx, types.SimpleNamespace(dry_run=True, precheck=True)), 1)
            self.assertEqual(cli.cmd_tick(ctx, types.SimpleNamespace(dry_run=True, precheck=False)), 0)

    def test_f10_install_targets_workspace_via_login_shell_and_is_idempotent(self):
        cli = load_cli()
        ctx = types.SimpleNamespace(runner=self.runner, cfg=config.load(), passthrough=["--config", "/c.json"])
        args = types.SimpleNamespace(workspace=None, cron="*/15 * * * *")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.cmd_install(ctx, args), 0)
            self.assertEqual(cli.cmd_install(ctx, args), 1)  # same name exists: refuse
        creates = [c for c in self.runner.calls if c[:3] == ["orca", "automations", "create"]]
        self.assertEqual(len(creates), 1)
        argv = creates[0]
        self.assertNotIn("--repo", argv)
        self.assertEqual(argv[argv.index("--workspace") + 1], f"path:{config.REPO_ROOT}")
        precheck = argv[argv.index("--precheck") + 1]
        self.assertTrue(precheck.startswith("zsh -lc "), precheck)
        self.assertIn("tick --precheck", precheck)
        self.assertIn("/c.json", precheck)


class PersistenceTests(FixBase):
    def test_r1_state_is_saved_after_worktree_and_after_spawn(self):
        snaps, seqs = [], []

        class SnapStore(state.Store):
            def save(self, st):
                super().save(st)
                snaps.append(json.loads((self.dir / "state.json").read_text()))

        def behave(argv, cwd):
            seqs.append(json.loads((self.sdir / "state.json").read_text())["seq"])
            return None

        self.only(3, "p0")
        self.runner.behaviors["codex"] = behave
        loop.Loop(self.cfg, self.runner, self.clock, SnapStore(self.sdir, self.clock), repos=[REPO]).tick()
        self.assertEqual(seqs, [1])  # R10: the sequence number is on disk before the process starts
        first = snaps[0]
        self.assertEqual((first["current"], first["run"]), (f"{REPO}#3", None))
        self.assertEqual(first["issues"][f"{REPO}#3"]["status"], "in_progress")
        with_run = [s for s in snaps if s["run"]]
        self.assertGreaterEqual(len(with_run), 2)  # saved right after spawn AND at the end of the tick
        self.assertIn("pid_start", with_run[0]["run"])

    def test_r7_failure_after_worktree_create_reuses_the_worktree(self):
        self.only(3, "p0")
        self.runner.git_fail = {"--git-common-dir"}
        worker = self.make_loop()
        self.assertEqual(worker.tick(), loop.BACKOFF)
        st = self.store().load()
        self.assertEqual(st["current"], f"{REPO}#3")
        self.assertEqual(st["issues"][f"{REPO}#3"]["status"], "in_progress")
        self.runner.git_fail = set()
        self.drain(worker)
        creates = [c for c in self.runner.calls if c[:3] == ["orca", "worktree", "create"]]
        self.assertEqual(len(creates), 1)
        self.assertEqual(self.statuses()[f"{REPO}#3"], "done")

    def test_r10_stale_run_files_removed_and_corrupt_exit_file_is_transient(self):
        runs = self.sdir / "runs"
        runs.mkdir(parents=True)
        (runs / "00001-agent.exit").write_text("0")
        (runs / "00001-agent.log").write_text("old")
        seen = []
        self.only(3, "p0")
        self.runner.behaviors["codex"] = lambda argv, cwd: (
            seen.append([(runs / f"00001-agent.{e}").exists() for e in ("exit", "log")]), None)[1]
        self.make_loop().tick()
        self.assertEqual(seen, [[False, False]])
        run = {"pid": 1, "log": str(runs / "x.log"), "exit_file": str(runs / "x.exit"), "started": 0, "timeout": 99}
        (runs / "x.exit").write_text("not-a-number")
        self.assertEqual(executor.poll(self.runner, run, 1)[:2], ("finished", 124))

    def test_r17_corrupt_state_is_set_aside_and_dedupe_is_rebuilt(self):
        self.runner.issues[REPO] = [raw_issue(1, ["bug"]), raw_issue(2, ["low"]), raw_issue(3, ["p0"])]
        self.drain(self.make_loop())
        before = len(self.agent_spawns())
        self.assertEqual(before, 3)
        (self.sdir / "state.json").write_text("{not json")
        self.assertEqual(self.make_loop().tick(), loop.IDLE)
        self.assertEqual(len(self.agent_spawns()), before)  # done issues are not re-processed
        self.assertEqual(len(list(self.sdir.glob("state.json.corrupt-*"))), 1)
        self.assertEqual(set(self.statuses().values()), {"done"})
        self.assertTrue(self.events("state_recovered"))

    def test_r17_plain_load_still_raises(self):
        self.sdir.mkdir()
        (self.sdir / "state.json").write_text("{not json")
        with self.assertRaises(ValueError):
            self.store().load()


class DedupeAndRecheckTests(FixBase):
    def record(self, number, **over):
        path = Path(self.tmpdir.name) / f"own-{number}"
        path.mkdir(exist_ok=True)
        rec = {"status": "failed", "repo": REPO, "number": number, "updated": "old", "attempts": [], "counted": 3,
               "worktree": {"path": str(path), "branch": "orca/own"}}
        rec.update(over)
        return rec

    def test_r2_own_worktree_is_not_a_foreign_link_and_is_reused(self):
        rec = self.record(3)
        self.seed({f"{REPO}#3": rec})
        self.only(3, "p0")
        self.runner.linked["https://github.com/o/r/issues/3"] = [{"workspace": {"path": rec["worktree"]["path"]}}]
        self.drain(self.make_loop())
        self.assertEqual(self.statuses()[f"{REPO}#3"], "done")
        self.assertEqual(self.agent_spawns()[0]["cwd"], rec["worktree"]["path"])
        self.assertFalse([c for c in self.runner.calls if c[:3] == ["orca", "worktree", "create"]])

    def test_r2_foreign_link_still_skips(self):
        self.only(3, "p0")
        self.runner.linked["https://github.com/o/r/issues/3"] = [{"workspace": {"path": "/elsewhere/wt"}}]
        self.drain(self.make_loop())
        self.assertEqual(self.statuses()[f"{REPO}#3"], "skipped")
        self.assertEqual(self.agent_spawns(), [])

    def test_r2_existing_named_worktree_is_found_not_recreated(self):
        existing = Path(self.tmpdir.name) / "pre-existing"
        existing.mkdir()
        self.runner.rows = [{"path": str(existing), "displayName": "orca-loop-r-3", "branch": "refs/heads/orca/3"}]
        self.only(3, "p0")
        self.drain(self.make_loop())
        self.assertFalse([c for c in self.runner.calls if c[:3] == ["orca", "worktree", "create"]])
        self.assertEqual(self.agent_spawns()[0]["cwd"], str(existing))

    def test_r2_orca_collision_suffix_is_reused(self):
        # Measured live: Orca appends -2 when the default branch/name is taken.
        existing = Path(self.tmpdir.name) / "orca-loop-r-3-2"
        existing.mkdir()
        self.runner.rows = [{"path": str(existing), "displayName": "orca-loop-r-3-2", "branch": "refs/heads/orca/3"},
                            {"path": "/x/orca-loop-r-33", "displayName": "orca-loop-r-33", "branch": "refs/heads/x"}]
        self.only(3, "p0")
        self.drain(self.make_loop())
        self.assertFalse([c for c in self.runner.calls if c[:3] == ["orca", "worktree", "create"]])
        self.assertEqual(self.agent_spawns()[0]["cwd"], str(existing))

    def test_r2_unblock_keeps_the_worktree_for_reuse(self):
        rec = self.record(3)
        self.seed({f"{REPO}#3": rec})
        cli = load_cli()
        ctx = types.SimpleNamespace(store=self.store())
        cli.cmd_unblock(ctx, types.SimpleNamespace(key=f"{REPO}#3"))
        ctx.store.release()
        kept = self.store().load()["issues"][f"{REPO}#3"]
        self.assertEqual((kept["status"], kept["worktree"]), ("queued", rec["worktree"]))

    def test_r9_recorded_branch_head_counts_as_a_proposal(self):
        self.seed({f"{REPO}#3": self.record(3)})
        self.only(3, "p0")
        self.runner.proposals.add(f"{REPO}:orca/own")
        self.drain(self.make_loop())
        self.assertEqual(self.statuses()[f"{REPO}#3"], "has_pr")
        self.assertEqual(self.agent_spawns(), [])

    def test_r14_updated_issue_reopens_failed_has_pr_and_skipped(self):
        keep = lambda n, status: {"status": status, "updated": "2026-02-01T00:00:00Z"}
        states = {f"{REPO}#1": keep(1, "failed"), f"{REPO}#2": keep(2, "has_pr"), f"{REPO}#3": keep(3, "skipped"),
                  f"{REPO}#4": {"status": "failed", "updated": "older"}, f"{REPO}#5": {"status": "skipped",
                                                                                      "updated": "older"},
                  f"{REPO}#6": {"status": "done", "updated": "older"}}
        self.runner.issues[REPO] = [raw_issue(n, ["bug"]) for n in range(1, 7)]
        found, _ = issues.discover(self.runner, [REPO])
        queue, _ = issues.build_queue(found, self.cfg, states, NOW, "me")
        self.assertEqual(sorted(i["number"] for i in queue), [4, 5])  # done is final; unchanged ones stay skipped

    def test_r19_failing_repo_keeps_its_cached_issues(self):
        self.runner.issues["bad/repo"], self.runner.prs["bad/repo"] = [raw_issue(7, ["bug"])], []
        worker = loop.Loop(self.cfg, self.runner, self.clock, self.store(), repos=[REPO, "bad/repo"])
        self.runner.issues[REPO] = []
        worker.tick(dry_run=True)
        worker._queue(self.store().load(), NOW)
        orig = self.runner._gh
        self.runner._gh = lambda argv: Result(1, "boom") if "bad/repo" in argv else orig(argv)
        self.clock.sleep(self.cfg["discovery_ttl_s"] + 1)
        state_ = self.store().load()
        worker._queue(state_, self.clock.now())
        cached = json.loads((self.sdir / "discovery.json").read_text())
        self.assertEqual([i["key"] for i in cached], ["bad/repo#7"])

    def test_r19_issue_closed_since_discovery_is_skipped_before_a_worktree(self):
        self.runner.issues[REPO] = [raw_issue(3, ["p0"]), raw_issue(1, ["bug"])]
        self.runner.closed = {3}  # the cached list still shows it open
        self.drain(self.make_loop())
        self.assertEqual(self.statuses(), {f"{REPO}#3": "skipped", f"{REPO}#1": "done"})
        creates = [c for c in self.runner.calls if c[:3] == ["orca", "worktree", "create"]]
        self.assertEqual(len(creates), 1)


class RobustnessTests(FixBase):
    def test_r3_orca_failure_backs_off_instead_of_crashing(self):
        self.patch_run(lambda a: a[:3] == ["orca", "agent", "installed"], Result(1, "orca not running"))
        worker = self.make_loop()
        self.assertEqual(worker.tick(), loop.BACKOFF)
        self.assertTrue(self.store().load()["retry_after"] > NOW)
        calls = len(self.runner.calls)
        self.assertEqual(worker.tick(), loop.BACKOFF)  # still inside the backoff window: nothing is called
        self.assertEqual(len(self.runner.calls), calls)
        self.assertTrue(self.events("error"))

    def test_r3_gh_failure_during_pick_backs_off(self):
        self.only(3, "p0")
        self.patch_run(lambda a: a[:2] == ["gh", "pr"] and "--head" in a, Result(1, "gh: HTTP 502"))
        self.assertEqual(self.make_loop().tick(), loop.BACKOFF)

    def test_r3_garbage_orca_json_does_not_crash_selector_lookup(self):
        self.only(3, "p0")
        self.patch_run(lambda a: a[:3] == ["orca", "repo", "list"], Result(0, "<<not json>>"))
        self.assertEqual(self.make_loop().tick(), loop.IDLE)  # no mapped repo -> nothing to do, no exception

    def test_r4_spawn_failure_is_a_counted_failed_attempt(self):
        self.only(3, "p0")
        self.runner.spawn_error = {"codex"}
        worker = self.make_loop()
        worker.tick()
        rec = self.store().load()["issues"][f"{REPO}#3"]
        self.assertEqual((rec["counted"], rec["attempts"][0]["classification"]), (1, "failed"))
        self.drain(worker)
        self.assertEqual(self.statuses()[f"{REPO}#3"], "failed")

    def test_r8_worktree_create_failure_backs_off_that_issue_and_continues(self):
        self.runner.issues[REPO] = [raw_issue(3, ["p0"]), raw_issue(1, ["bug"])]
        self.runner.fail_create = {"3"}
        self.drain(self.make_loop())
        self.assertEqual([e["key"] for e in self.events("selected_issue")], [f"{REPO}#1"])
        st = self.store().load()["issues"]
        self.assertEqual((st[f"{REPO}#1"]["status"], st[f"{REPO}#3"]["status"]), ("done", "queued"))
        self.assertGreater(st[f"{REPO}#3"]["retry_after"], NOW)

    def test_r18_stale_reset_counts_as_unknown_and_backs_off_exponentially(self):
        self.runner.agents = {"antigravity": ["qux-2"]}
        self.runner.agy_usage = {"command": {"data": {"groups": [{
            "name": "G", "description": "Models within this group: Qux-2",
            "buckets": [{"remaining_fraction": 0.01, "reset_time": "2020-01-01T00:00:00Z"}]}]}}}
        self.assertEqual(self.make_loop().tick(), loop.PAUSED)
        st = self.store().load()
        self.assertEqual(st["backoff"], 1)
        self.assertEqual(st["pause"]["until"], st["pause"]["since"] + self.cfg["backoff_base_s"])


class TransientTests(FixBase):
    def setUp(self):
        super().setUp()
        self.only(3, "p0")
        self.down = lambda argv, cwd: (1, "HTTP 529 overloaded")

    def test_r6_transient_never_counts_and_a_sick_agent_is_cooled_down(self):
        self.runner.behaviors["codex"] = self.down
        self.drain(self.make_loop())
        names = [s["argv"][0] for s in self.agent_spawns()]
        self.assertEqual(names, ["codex", "codex", "codex", "agy"])
        rec = self.store().load()["issues"][f"{REPO}#3"]
        self.assertEqual((rec["status"], rec["counted"], rec["transient"]), ("done", 0, 3))
        self.assertEqual(self.events("transient_cooldown")[0]["group"], "codex")

    def test_r6_backoff_grows_exponentially(self):
        self.runner.behaviors["codex"] = self.down
        worker = self.make_loop()
        retries = []
        for _ in range(2):
            worker.tick()
            worker.tick()
            retries.append(self.store().load()["issues"][f"{REPO}#3"]["retry_after"] - self.clock.now())
            self.clock.sleep(retries[-1] + 1)
        self.assertEqual(retries, [self.cfg["transient_backoff_s"], self.cfg["transient_backoff_s"] * 2])

    def test_r6_max_transient_fails_the_issue(self):
        self.cfg["max_transient"] = 2
        self.runner.agents = {"codex": ["zed-1"]}
        self.runner.behaviors["codex"] = self.down
        self.drain(self.make_loop())
        rec = self.store().load()["issues"][f"{REPO}#3"]
        self.assertEqual((rec["status"], rec["counted"]), ("failed", 0))
        self.assertIn("transient", rec["reason"])

    def test_r6_process_disappearing_is_transient(self):
        self.runner.behaviors["codex"] = lambda argv, cwd: None
        worker = self.make_loop()
        worker.tick()
        self.runner.running.clear()  # the detached process is gone and left no exit file
        worker.tick()
        rec = self.store().load()["issues"][f"{REPO}#3"]
        self.assertEqual((rec["attempts"][0]["classification"], rec["counted"]), ("transient", 0))

    def test_r5_kill_escalates_from_term_to_kill_after_a_grace_period(self):
        self.runner.behaviors["codex"] = lambda argv, cwd: None
        self.runner.stubborn = {1001}
        worker = self.make_loop()
        worker.tick()
        self.clock.sleep(self.cfg["agent_timeout_s"] + 1)
        self.assertEqual(worker.tick(), loop.RUNNING)
        self.assertEqual(self.runner.kills, [(1001, False)])
        self.clock.sleep(5)
        self.assertEqual(worker.tick(), loop.RUNNING)
        self.assertEqual(self.runner.kills, [(1001, False)])
        self.clock.sleep(6)
        worker.tick()
        self.assertEqual(self.runner.kills, [(1001, False), (1001, True)])
        rec = self.store().load()["issues"][f"{REPO}#3"]
        self.assertEqual(rec["attempts"][0]["classification"], "transient")


class RealProcessTests(unittest.TestCase):
    def test_r5_pid_is_only_signalled_when_the_start_time_matches(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            spawner, other = Runner(), Runner()  # `other` has no Popen handle: the pid-recycling path
            pid = spawner.spawn(["sleep", "30"], f"{tmp}/l", f"{tmp}/e", tmp)
            try:
                start = spawner.start_time(pid)
                self.assertTrue(start)
                self.assertTrue(other.alive(pid, start))
                self.assertFalse(other.alive(pid, "Thu Jan  1 00:00:00 1970"))
                other.kill(pid, "Thu Jan  1 00:00:00 1970", force=True)  # wrong identity: must not kill
                self.assertTrue(other.alive(pid, start))
                other.kill(pid, start, force=True)
                for _ in range(100):
                    if not spawner.alive(pid):
                        break
                    time.sleep(0.05)
                self.assertFalse(spawner.alive(pid))
            finally:
                other.kill(pid, None, force=True)


class PrioritizationFixTests(FixBase):
    def test_r12_dependency_regex_collects_lists_and_ignores_quotes(self):
        self.assertEqual(issues.body_deps("Blocked by #1, #2 and #3."), [1, 2, 3])
        self.assertEqual(issues.body_deps("> blocked by #9\n  > depends on #8\ndepends on #4"), [4])
        self.assertEqual(issues.body_deps("see #5"), [])

    def test_r12_all_listed_dependencies_block(self):
        self.runner.issues[REPO] = [raw_issue(1, ["bug"], body="blocked by #2, #3"), raw_issue(2, ["bug"]),
                                    raw_issue(3, ["bug"])]
        found, _ = issues.discover(self.runner, [REPO])
        self.assertEqual(next(i for i in found if i["number"] == 1)["body_deps"], [2, 3])

    def test_r13_listing_is_paginated_to_1000(self):
        self.runner.issues[REPO] = []
        issues.discover(self.runner, [REPO])
        lists = [c for c in self.runner.calls if c[:2] == ["gh", "issue"] or c[:3] == ["gh", "pr", "list"]]
        self.assertEqual(len(lists), 2)
        for argv in lists:
            self.assertEqual(argv[argv.index("--limit") + 1], "1000")

    def test_r21_title_keywords_raise_to_high_only_labels_make_critical(self):
        sev = lambda title, *labels: issues.severity({"title": title, "labels": list(labels)}, self.cfg)
        self.assertEqual(sev("Security hardening of parser"), "high")
        self.assertEqual(sev("CVE-2026-1 in dependency"), "high")
        self.assertEqual(sev("crash on start"), "high")
        self.assertEqual(sev("Security hardening", "security"), "critical")
        self.assertEqual(sev("[P0] outage"), "critical")
        self.assertTrue(issues.is_security({"title": "Security hardening", "labels": []}))  # tie-break flag stays


if __name__ == "__main__":
    unittest.main()
