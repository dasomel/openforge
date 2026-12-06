"""Shared offline fakes for the orca-loop tests (fake command runner, fake clock, issue builders)."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "orca-loop"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from orcaloop import config, loop, state  # noqa: E402
from orcaloop.runner import Result, Runner  # noqa: E402

NOW = 1_795_000_000.0


def load_cli():
    spec = importlib.util.spec_from_file_location("orca_loop_cli", ROOT / "scripts" / "orca-loop" / "orca-loop.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REPO = "o/r"


class FakeClock:
    def __init__(self):
        self.t = NOW

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def raw_issue(number, labels=(), title=None, **extra):
    base = {"number": number, "title": title or f"issue {number}", "body": "", "labels": [{"name": n} for n in labels],
            "createdAt": f"2026-01-{number:02d}T00:00:00Z", "updatedAt": "2026-02-01T00:00:00Z",
            "url": f"https://github.com/{REPO}/issues/{number}", "comments": [], "reactionGroups": [],
            "blockedBy": {"nodes": [], "totalCount": 0}, "blocking": {"nodes": [], "totalCount": 0},
            "closedByPullRequestsReferences": [], "assignees": [], "author": {"login": "me"}}
    base.update(extra)
    return base


def good_result(**over):
    data = {"status": "resolved", "summary": "fixed", "options": [{"name": "a", "pros": "p", "cons": "c"},
                                                                  {"name": "b", "pros": "p", "cons": "c"}],
            "selected": {"name": "a", "rationale": "simplest"}, "blocker": None, "commits": ["abc"],
            "tests": [{"command": "t", "exit_code": 0, "summary": "ok"}]}
    data.update(over)
    return data


class FakeRunner:
    """Offline stand-in for every external command (gh, orca, agy, git, agents, tests)."""

    def __init__(self, tmp):
        self.tmp = Path(tmp)
        self.issues = {REPO: []}
        self.prs = {REPO: []}  # open PR head refs
        self.proposals = set()  # "repo:head" with a PR in any state
        self.agents = {"codex": ["zed-1"], "antigravity": ["qux-2"], "claude": ["claude-x"]}
        self.agy_usage = {"command": {"data": {"groups": []}}}
        self.behaviors = {}  # argv[0] -> fn(argv, cwd) -> (code, output) | None (keeps running)
        self.spawned, self.calls, self.running, self.worktrees, self.commits = [], [], {}, {}, {}
        self.dirty = set()
        self.descriptions = {}  # model id -> description
        self.closed = set()  # issue numbers that `gh issue view` reports as CLOSED
        self.gh_login = "me"
        self.fail_create = set()  # issue numbers whose `orca worktree create` fails
        self.git_fail = set()  # git sub-commands (e.g. "--git-common-dir") that fail
        self.linked = {}  # issue url -> reference matches
        self.rows = []  # worktrees Orca knows about
        self.automations = []
        self.stubborn = set()  # pids that ignore TERM
        self.kills = []
        self.spawn_error = set()

    # --- Runner interface
    def run(self, argv, cwd=None, timeout=120):
        self.calls.append(list(argv))
        head = argv[:3]
        if argv[0] == "gh":
            return self._gh(argv)
        if argv[0] == "agy":
            return Result(0, json.dumps(self.agy_usage))
        if argv[:2] == ["orca", "automations"]:
            return self._automations(argv)
        if argv[0] == "git":
            return self._git(argv)
        if head == ["orca", "agent", "installed"]:
            return self._ok({"agents": [{"id": a} for a in self.agents]})
        if head == ["orca", "agent", "models"]:
            agent = argv[argv.index("--agent") + 1]
            return self._ok({"models": [{"id": m, "label": m.title(), "isDefault": i == 0,
                                         "description": self.descriptions.get(m, ""),
                                         "efforts": [{"value": e} for e in ("low", "medium", "high")]}
                                        for i, m in enumerate(self.agents[agent])]})
        if head == ["orca", "repo", "list"]:
            return self._ok({"repos": [{"id": "rid", "path": "/x/r", "displayName": "r", "kind": "git"}]})
        if head == ["orca", "reference", "find"]:
            return self._ok({"matches": self.linked.get(argv[3], [])})
        if head == ["orca", "worktree", "list"]:
            return self._ok({"worktrees": self.rows})
        if head == ["orca", "worktree", "create"]:
            n = argv[argv.index("--issue") + 1]
            if n in self.fail_create:
                return Result(1, "orca: cannot create worktree")
            path = self.tmp / f"wt-{n}"
            path.mkdir(exist_ok=True)
            self.worktrees[str(path)] = n
            self.rows.append({"path": str(path), "displayName": argv[argv.index("--name") + 1],
                              "branch": f"refs/heads/orca/{n}"})
            return self._ok({"worktree": {"path": str(path), "branch": f"refs/heads/orca/{n}"}})
        raise AssertionError(f"unexpected command {argv}")

    def spawn(self, argv, log, exit_file, cwd):
        if argv[0] in self.spawn_error:
            raise OSError("exec format error")
        self.spawned.append({"argv": list(argv), "cwd": cwd})
        pid = 1000 + len(self.spawned)
        outcome = self.behaviors.get(argv[0], self.default_behavior)(argv, cwd)
        if outcome is None:
            self.running[pid] = (log, exit_file)
        else:
            self.finish(pid, log, exit_file, *outcome)
        return pid

    def finish(self, pid, log, exit_file, code, out):
        Path(log).write_text(out)
        Path(exit_file).write_text(str(code))
        self.running.pop(pid, None)

    def start_time(self, pid):
        return f"start-{pid}"

    def alive(self, pid, start=None):
        return pid in self.running

    def kill(self, pid, start=None, force=False):
        self.kills.append((pid, force))
        if force or pid not in self.stubborn:
            self.running.pop(pid, None)

    # --- helpers
    def default_behavior(self, argv, cwd):
        if argv[0] in ("codex", "agy", "claude", "copilot"):
            return self.work(cwd)
        return 0, "tests ok"

    def work(self, cwd, **over):
        (Path(cwd) / ".orca-loop").mkdir(exist_ok=True)
        (Path(cwd) / ".orca-loop" / "result.json").write_text(json.dumps(good_result(**over)))
        self.commits[cwd] = 1
        return 0, "done"

    @staticmethod
    def _ok(result):
        return Result(0, json.dumps({"ok": True, "result": result}))

    def _automations(self, argv):
        if argv[2] == "list":
            return self._ok({"automations": self.automations})
        self.automations.append({"id": "a1", "name": argv[argv.index("--name") + 1]})
        return self._ok({"automation": {"id": "a1"}})

    def _gh(self, argv):
        if argv[1] == "api":
            return Result(0, self.gh_login + "\n")
        repo = argv[argv.index("-R") + 1]
        if argv[1:3] == ["issue", "view"]:
            return Result(0, json.dumps({"state": "CLOSED" if int(argv[3]) in self.closed else "OPEN"}))
        if argv[1] == "issue":
            return Result(0, json.dumps(self.issues[repo]))
        if "--head" in argv:
            hit = f"{repo}:{argv[argv.index('--head') + 1]}" in self.proposals
            return Result(0, json.dumps([{"number": 1}] if hit else []))
        return Result(0, json.dumps([{"number": 9, "headRefName": h} for h in self.prs[repo]]))

    def _git(self, argv):
        path = argv[2]
        if any(flag in argv for flag in self.git_fail):
            return Result(128, "fatal: injected")
        if "--git-common-dir" in argv:
            return Result(0, f"{path}/.git-common\n")
        if "--git-path" in argv:
            return Result(0, str(Path(path) / "exclude"))
        if argv[3] == "rev-parse":
            return Result(0, "base0\n")
        if argv[3] == "rev-list":
            return Result(0, f"{self.commits.get(path, 0)}\n")
        return Result(0, "?? junk\n" if path in self.dirty else "")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        tmp = Path(self.tmpdir.name)
        self.runner = FakeRunner(tmp)
        self.clock = FakeClock()
        self.cfg = config.load()
        self.cfg.update(codex_session_globs=[], claude_snapshot_glob=str(tmp / "none-*.json"),
                        test_commands={REPO: ["true"]}, login="me")
        self.sdir = tmp / "state"

    def make_loop(self):
        return loop.Loop(self.cfg, self.runner, self.clock, state.Store(self.sdir, self.clock), repos=[REPO])

    def store(self):
        return state.Store(self.sdir, self.clock)

    def drain(self, worker, limit=60):
        seen = []
        for _ in range(limit):
            seen.append(worker.tick())
            if seen[-1] in (loop.IDLE, loop.PAUSED):
                return seen
            if seen[-1] in (loop.RUNNING, loop.BACKOFF):
                self.clock.sleep(400)
        self.fail(f"did not settle: {seen[-8:]}")

    def statuses(self):
        return {k: v["status"] for k, v in self.store().load()["issues"].items()}

    def events(self, kind):
        return [e for e in self.store().history() if e["kind"] == kind]


