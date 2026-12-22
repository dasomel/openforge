#!/usr/bin/env python3
"""ORCA issue loop CLI: discover -> prioritize -> worker -> validate across configured OSS repos.

Scheduling is done by Orca (`install-automation`); long agent/test runs are detached and polled from state.
Never merges PRs, closes issues or deploys. See docs/orca-issue-loop.md.
"""
import argparse
import json
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from orcaloop import config, issues, loop, models, state  # noqa: E402
from orcaloop.runner import Clock, Runner  # noqa: E402

AUTOMATION = "orca-loop"
SLEEPERS = (loop.IDLE, loop.RUNNING, loop.BACKOFF, loop.PAUSED)


def emit(data):
    print(json.dumps(data, indent=1, sort_keys=True, default=str))


def cmd_discover(ctx, args):
    found, errors = issues.discover(ctx.runner, ctx.repos)
    per_repo = {}
    for issue in found:
        per_repo[issue["repo"]] = per_repo.get(issue["repo"], 0) + 1
    emit({"open_issues": len(found), "per_repo": per_repo, "errors": errors})


def cmd_plan(ctx, args):
    found, errors = issues.discover(ctx.runner, ctx.repos)
    st = ctx.store.load()
    queue, skipped = issues.build_queue(found, ctx.cfg, st["issues"], ctx.clock.now(),
                                        issues.resolve_login(ctx.runner, ctx.cfg, st))
    emit({"queue": [{"key": i["key"], "severity": i["severity"], "security": i["security"], "blocks": i["blocks"],
                     "impact": i["impact"], "title": i["title"]} for i in queue[:args.limit]],
          "queued_total": len(queue), "skipped_untrusted": sum(1 for _, r in skipped if r == "untrusted author"),
          "skipped": [{"key": i["key"], "reason": r} for i, r in skipped][:args.limit],
          "errors": errors})


def cmd_models(ctx, args):
    cands = models.discover_models(ctx.runner, ctx.cfg)
    now = ctx.clock.now()
    quotas = models.probe_quota(ctx.runner, ctx.cfg, {c["agent"] for c in cands}, now)
    chosen, verdicts, earliest = models.select(cands, quotas, ctx.store.load()["models"], ctx.cfg, args.severity, now)
    emit({"chosen": chosen and {k: chosen[k] for k in ("agent", "id", "effort", "group")}, "earliest_reset": earliest,
          "candidates": [{"agent": c["agent"], "id": c["id"], "claude": c["claude"], "verdict": r or "eligible",
                          "quota": models.quota_for(c, quotas)} for c, r in verdicts]})


def tick_error(ctx, exc):
    """F9: a failing tick is recorded and reported, never fatal to a daemon."""
    detail = f"{type(exc).__name__}: {exc}"[:500]
    try:
        ctx.store.event("tick_error", error=detail)
    except OSError:
        pass
    print(f"tick error: {detail}", file=sys.stderr)


def cmd_tick(ctx, args):
    exit_code = 1 if args.precheck else 0  # D2: a precheck never passes, so Orca never spends an agent run
    try:
        if args.dry_run:
            emit(ctx.loop().tick(dry_run=True))
            return exit_code
        ctx.store.acquire()
        print(ctx.loop().tick())
    except state.LockError as exc:
        print(exc, file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - see tick_error
        tick_error(ctx, exc)
        return 1
    return exit_code


def cmd_run(ctx, args):
    ctx.store.acquire()
    worker, ticks = ctx.loop(), 0
    while args.max_ticks is None or ticks < args.max_ticks:
        try:
            result = worker.tick()
        except Exception as exc:  # noqa: BLE001 - keep the daemon alive; the next tick retries from state
            tick_error(ctx, exc)
            result = "error"
        ticks += 1
        print(f"tick {ticks}: {result}", flush=True)
        if args.max_ticks is not None and ticks >= args.max_ticks:
            break
        wait = args.interval if result in SLEEPERS + ("error",) else 0
        if result == loop.PAUSED:
            try:
                wait = min(args.interval, ctx.store.load()["pause"]["until"] - ctx.clock.now())
            except (OSError, ValueError, TypeError, KeyError):
                pass
        ctx.clock.sleep(max(1, wait))  # F9: never spin; RETRY-heavy stretches still pause one second per tick


def cmd_status(ctx, args):
    st = ctx.store.load()
    counts = {}
    for rec in st["issues"].values():
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
    emit({"current": st["current"], "run": st["run"], "pause": st["pause"], "counts": counts, "usage": st["usage"],
          "models": st["models"], "recent": ctx.store.history()[-10:]})


def cmd_reset_model(ctx, args):
    ctx.store.acquire()
    st = ctx.store.load()
    gone = [k for k in st["models"] if k == args.name or k.startswith(args.name + "/")]
    for key in gone:
        del st["models"][key]
    st["pause"], st["backoff"] = None, 0
    ctx.store.save(st)
    ctx.store.event("reset_model", name=args.name, cleared=gone)
    emit({"cleared": gone})


def cmd_unblock(ctx, args):
    ctx.store.acquire()
    st = ctx.store.load()
    if st["current"] == args.key or args.key not in st["issues"]:
        print(f"{args.key}: not unblockable (current or unknown)", file=sys.stderr)
        return 1
    old = st["issues"].pop(args.key)
    if old.get("worktree"):  # R2: keep the loop's own worktree so the next pick reuses it
        st["issues"][args.key] = {"status": "queued", "repo": old["repo"], "number": old["number"],
                                  "worktree": old["worktree"], "attempts": [], "counted": 0}
    ctx.store.save(st)
    ctx.store.event("unblocked", key=args.key)


def automations(ctx):
    res = ctx.runner.run(["orca", "automations", "list", "--json"], timeout=60)
    try:
        return [a for a in json.loads(res.out)["result"]["automations"] if a.get("name") == AUTOMATION]
    except (ValueError, KeyError, TypeError):
        return []


def cmd_install(ctx, args):
    """F10: one automation bound to THIS checkout (--workspace; --repo would create a worktree per run)."""
    if automations(ctx):
        print(f"automation '{AUTOMATION}' already exists; run uninstall-automation first", file=sys.stderr)
        return 1
    inner = shlex.join(["python3", str(Path(__file__).resolve()), *ctx.passthrough, "tick", "--precheck"])
    precheck = shlex.join(["zsh", "-lc", inner])  # login shell: gh/agy/codex live on the login PATH
    argv = ["orca", "automations", "create", "--name", AUTOMATION, "--trigger", args.cron, "--prompt",
            "No-op: the orca-loop precheck performs the tick and never passes.", "--provider",
            ctx.cfg["agent_preference"][0], "--workspace", args.workspace or f"path:{config.REPO_ROOT}",
            "--precheck", precheck, "--precheck-timeout", "900", "--json"]
    res = ctx.runner.run(argv, timeout=120)
    print(res.out.strip())
    return res.code


def cmd_uninstall(ctx, args):
    found = automations(ctx)
    for auto in found:
        print(ctx.runner.run(["orca", "automations", "remove", auto["id"], "--json"], timeout=60).out.strip())
    if not found:
        print("no orca-loop automation installed")


class Context:
    def __init__(self, args):
        self.cfg = config.load(args.config)
        self.runner, self.clock = Runner(), Clock()
        self.store = state.Store(args.state_dir or state.default_dir(), self.clock)
        self.repos = config.repos(self.cfg)
        self.passthrough = (["--config", str(Path(args.config).resolve())] if args.config else []) + \
                           (["--state-dir", str(Path(args.state_dir).resolve())] if args.state_dir else [])

    def loop(self):
        return loop.Loop(self.cfg, self.runner, self.clock, self.store, self.repos)


def parser():
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    p.add_argument("--config", help="JSON config (see config.example.json)")
    p.add_argument("--state-dir", help="default: ${XDG_STATE_HOME:-~/.local/state}/openforge/orca-loop")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("discover", help="count open issues per repo").set_defaults(fn=cmd_discover)
    plan = sub.add_parser("plan", help="ranked queue and skip reasons; no side effects")
    plan.add_argument("--limit", type=int, default=20)
    plan.set_defaults(fn=cmd_plan)
    mod = sub.add_parser("models", help="model candidates, quota and the current choice")
    mod.add_argument("--severity", default="medium", choices=sorted(issues.SEV_RANK))
    mod.set_defaults(fn=cmd_models)
    tick = sub.add_parser("tick", help="one short step of the state machine")
    tick.add_argument("--precheck", action="store_true", help="always exit 1 (Orca precheck mode)")
    tick.add_argument("--dry-run", action="store_true", help="report what would happen; change nothing")
    tick.set_defaults(fn=cmd_tick)
    run = sub.add_parser("run", help="loop ticks with sleeps")
    run.add_argument("--max-ticks", type=int)
    run.add_argument("--interval", type=float, default=60)
    run.set_defaults(fn=cmd_run)
    sub.add_parser("status", help="state summary").set_defaults(fn=cmd_status)
    reset = sub.add_parser("reset-model", help="clear cooldown/disabled flags (agent or agent/model) and the pause")
    reset.add_argument("name")
    reset.set_defaults(fn=cmd_reset_model)
    unblock = sub.add_parser("unblock", help="forget a blocked/failed/skipped issue so it can be picked again")
    unblock.add_argument("key", help="owner/repo#N")
    unblock.set_defaults(fn=cmd_unblock)
    inst = sub.add_parser("install-automation", help="create the Orca automation that drives tick")
    inst.add_argument("--workspace", help="Orca worktree selector to run in (default: path:<this checkout>)")
    inst.add_argument("--cron", default="*/15 * * * *")
    inst.set_defaults(fn=cmd_install)
    sub.add_parser("uninstall-automation", help="remove the Orca automation").set_defaults(fn=cmd_uninstall)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.fn(Context(args), args) or 0
    except state.LockError as exc:
        print(exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
