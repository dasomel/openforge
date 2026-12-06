"""Tick state machine: pick -> worker -> validate -> next. Every transition is persisted before returning."""
from . import config, executor, issues, models, worktree
from .outcomes import RETRY, Outcomes  # noqa: F401  (RETRY is part of the tick vocabulary)

IDLE, RUNNING, PAUSED, BACKOFF = "idle", "running", "paused", "backoff"
# R3: external trouble (gh/orca/git down, bad JSON) means "try again later", never a crashed tick.
RECOVERABLE = (issues.DiscoveryError, ValueError, RuntimeError, OSError)


class Loop(Outcomes):
    def __init__(self, cfg, runner, clock, store, repos=None):
        self.cfg, self.runner, self.clock, self.store = cfg, runner, clock, store
        self.repos = repos or config.repos(cfg)

    # ---- public -----------------------------------------------------------------------------
    def tick(self, dry_run=False):
        """One short step. Returns a status string; callers sleep only on idle/running/paused/backoff."""
        now = self.clock.now()
        if dry_run:
            return self._dry_run(self.store.load(), now)
        state = self.store.load(recover=True)
        pause = state["pause"]
        if pause and now < pause["until"]:
            return PAUSED
        if pause:  # D3: reset reached -> continue the same issue, never drop it
            self.store.event("resumed", paused_for=now - pause["since"], current=state["current"])
            state["pause"] = None
        try:
            return self._step(state, now)
        finally:
            self.store.save(state)

    # ---- steps ------------------------------------------------------------------------------
    def _step(self, state, now):
        if state["run"]:
            return self._poll(state, now)
        if state.get("retry_after", 0) > now:
            return BACKOFF
        try:
            return self._advance(state, now)
        except RECOVERABLE as exc:
            self.store.event("error", class_="transient", detail=f"{type(exc).__name__}: {exc}"[:300],
                             key=state["current"])
            state["retry_after"] = now + self.cfg["transient_backoff_s"]
            return BACKOFF

    def _advance(self, state, now):
        if not state["current"]:
            chosen, earliest, _ = self._available(state, now, "medium")
            if not chosen:  # check before picking so a paused loop never creates a worktree
                return self._pause(state, now, earliest)
            if not self._pick(state, now):
                return IDLE
        rec = state["issues"][state["current"]]
        if rec.get("retry_after", 0) > now:
            return BACKOFF
        if rec["status"] == "validating":
            return self._launch_tests(state, rec, now)
        return self._launch_agent(state, rec, now)

    def _available(self, state, now, severity):
        cands = models.discover_models(self.runner, self.cfg)
        quotas = models.probe_quota(self.runner, self.cfg, {c["agent"] for c in cands}, now)
        chosen, verdicts, earliest = models.select(cands, quotas, state["models"], self.cfg, severity, now)
        return chosen, earliest, verdicts

    def _pause(self, state, now, earliest):
        """D3: nothing eligible (Claude is last in the chain) -> persist, wait for the earliest reset or back off."""
        wait = min(self.cfg["backoff_base_s"] * 2 ** state["backoff"], self.cfg["backoff_max_s"])
        known = bool(earliest and earliest > now)  # R18: a reset in the past is stale, i.e. unknown
        until = earliest if known else now + wait
        state["backoff"] += 0 if known else 1
        state["pause"] = {"since": now, "until": until, "reason": "no eligible model"}
        self.store.event("paused", until=until, current=state["current"], known_reset=known)
        return PAUSED

    def _pick(self, state, now):
        queue = self._queue(state, now)
        selectors = worktree.repo_selectors(self.runner, self.cfg, {i["repo"] for i in queue})
        for issue in queue:
            key = issue["key"]
            if issue["repo"] not in selectors:
                self.store.event("skipped_unmapped", key=key)
                continue
            old = state["issues"].get(key, {})
            wt = old.get("worktree")  # R2: a recheck/unblock reuses the loop's own worktree
            if issues.has_proposal(self.runner, issue["repo"], issue["number"], wt and wt.get("branch")):
                self._mark(state, issue, "has_pr", now, reason="existing proposal PR")
                continue
            if worktree.linked_workspaces(self.runner, issue, [wt["path"]] if wt else []):
                self._mark(state, issue, "skipped", now, reason="orca workspace already linked")
                continue
            if issues.issue_closed(self.runner, issue["repo"], issue["number"]):
                self._mark(state, issue, "skipped", now, reason="issue closed")
                continue
            try:
                wt = wt or worktree.create_worktree(self.runner, self.cfg, issue, selectors[issue["repo"]])
            except RuntimeError as exc:  # R8: back this issue off and try the next one
                state["issues"][key] = {"status": "queued", "retry_after": now + self.cfg["transient_backoff_s"],
                                        "repo": issue["repo"], "number": issue["number"], "updated": issue["updated"],
                                        "attempts": [], "counted": 0}
                self.store.event("error", key=key, class_="transient", detail=str(exc)[:300])
                continue
            # R1/R7: the record (with the worktree) is durable before anything else can fail.
            state["issues"][key] = {"status": "in_progress", "repo": issue["repo"], "number": issue["number"],
                                    "title": issue["title"], "url": issue["url"], "body": issue["body"],
                                    "severity": issue["severity"], "worktree": wt, "attempts": [], "counted": 0,
                                    "started": now, "updated": issue["updated"]}
            state["current"] = key
            self.store.save(state)
            self.store.event("selected_issue", key=key, severity=issue["severity"], worktree=wt["path"])
            return True
        return False

    def _queue(self, state, now):
        """Re-discover on every pick (cache TTL only damps repeated plan/dry-run calls)."""
        cache = self.store.read_json("discovery.json", [])
        if now - state["discovery_at"] > self.cfg["discovery_ttl_s"] or not cache:
            fresh, errors = issues.discover(self.runner, self.repos)
            if errors:
                self.store.event("discovery_error", errors=errors)
            cache = fresh + [i for i in cache if i["repo"] in errors]  # R19: a failing repo keeps its last good list
            if cache or not errors:
                self.store.write_json("discovery.json", cache)
                state["discovery_at"] = now
            self.store.event("discovered", count=len(cache))
        login = issues.resolve_login(self.runner, self.cfg, state)
        queue, _ = issues.build_queue(cache, self.cfg, state["issues"], now, login)
        self.store.event("ranked", top=[i["key"] for i in queue[:5]])
        return queue

    def _mark(self, state, issue, status, now, reason):
        rec = {"status": status, "reason": reason, "updated": issue["updated"], "repo": issue["repo"],
               "number": issue["number"], "attempts": [], "counted": 0}
        old = state["issues"].get(issue["key"], {})
        if old.get("worktree"):
            rec["worktree"] = old["worktree"]
        state["issues"][issue["key"]] = rec
        self.store.event("status_change", key=issue["key"], status=status, reason=reason)

    def _launch_agent(self, state, rec, now):
        key = state["current"]
        chosen, earliest, verdicts = self._available(state, now, rec["severity"])
        self.store.event("selected_model", key=key, chosen=chosen and f"{chosen['agent']}/{chosen['id']}",
                         skipped=[f"{c['agent']}/{c['id']}:{r}" for c, r in verdicts if r])
        if not chosen:
            return self._pause(state, now, earliest)
        state["backoff"] = 0
        wt = rec["worktree"]
        if not wt.get("git_common_dir"):
            worktree.prepare_worktree(self.runner, wt)  # R7: idempotent; the record already exists if this raises
        prompt = executor.build_prompt(dict(rec, key=key), self.cfg, wt["branch"])
        if rec.get("feedback"):
            prompt += "\n\nPrevious attempt was rejected by the loop: " + rec["feedback"]
        argv = executor.build_command(self.cfg, chosen, prompt, wt["path"], wt["git_common_dir"])
        att = {"agent": chosen["agent"], "model": chosen["id"], "effort": chosen["effort"], "started": now,
               "ended": None, "classification": None, "exit_code": None, "log_path": None}
        rec["attempts"].append(att)
        executor.clear_result(wt["path"])  # F1
        try:
            run = executor.launch(self.runner, self.store, state, "agent", argv, wt["path"],
                                  self.cfg["agent_timeout_s"], now)
        except OSError as exc:  # R4: the process never started; that is a failed, counted attempt
            att.update(ended=now, classification="failed")
            self.store.event("spawn_error", key=key, agent=chosen["agent"], detail=str(exc)[:200])
            return self._count(state, rec, now, f"could not start agent: {exc}")
        run.update(agent=chosen["agent"], model=chosen["id"], effort=chosen["effort"], group=chosen["group"])
        att["log_path"] = run["log"]
        state["run"] = run
        self.store.save(state)  # R1: the pid is durable right after spawn
        use = state["usage"].setdefault(f"{chosen['agent']}/{chosen['id']}", {"launched": 0})
        use["launched"] += 1
        self.store.event("launched", key=key, agent=chosen["agent"], model=chosen["id"], effort=chosen["effort"],
                         pid=run["pid"], log=run["log"])
        return RUNNING

    def _poll(self, state, now):
        run = state["run"]
        status, code, out = executor.poll(self.runner, run, now)
        if status == "running":
            return RUNNING
        state["run"] = None
        rec = state["issues"][state["current"]]
        if run["kind"] == "test":
            return self._tests_finished(state, rec, run, code, out, now)
        return self._agent_finished(state, rec, run, code, out, now)

    def _launch_tests(self, state, rec, now):
        key = state["current"]
        wt = rec["worktree"]
        argv = executor.test_command(self.cfg, rec["repo"], wt["path"])
        if not argv:  # D5: nothing to run is recorded as partial, not as success
            return self._done(state, rec, now, "partial", {"command": None, "exit_code": None})
        try:
            run = executor.launch(self.runner, self.store, state, "test", argv, wt["path"], self.cfg["test_timeout_s"], now)
        except OSError as exc:  # R4
            self.store.event("spawn_error", key=key, run="test", detail=str(exc)[:200])
            return self._count(state, rec, now, f"could not start tests: {exc}")
        run["command"] = argv
        state["run"] = run
        self.store.save(state)
        self.store.event("launched", key=key, run="test", command=argv, pid=run["pid"])
        return RUNNING

    def _dry_run(self, state, now):
        if state["pause"] and now < state["pause"]["until"]:
            return {"action": PAUSED, "until": state["pause"]["until"]}
        if state["run"] or state["current"]:
            return {"action": "continue", "current": state["current"], "run": bool(state["run"])}
        issues_, errors = issues.discover(self.runner, self.repos)
        login = issues.resolve_login(self.runner, self.cfg, state)
        queue, skipped = issues.build_queue(issues_, self.cfg, state["issues"], now, login)
        pick = queue[0] if queue else None
        chosen = self._available(state, now, pick["severity"] if pick else "medium")[0]
        return {"action": "pick" if pick else IDLE, "issue": pick and pick["key"], "errors": errors,
                "queued": len(queue), "skipped_untrusted": sum(1 for _, r in skipped if r == "untrusted author"),
                "model": chosen and f"{chosen['agent']}/{chosen['id']}/{chosen['effort']}"}
