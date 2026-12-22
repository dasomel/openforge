import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/publish-automation-pr.py"
BOT = "openforge-status-bot@users.noreply.github.com"

# Stands in for `gh`: serves $STUB/prs.json, records every call, fails the subcommand in $STUB_FAIL.
GH_STUB = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
stub = Path(os.environ["STUB"])
args = sys.argv[1:]
with (stub / "calls.log").open("a") as log:
    log.write(json.dumps(args) + "\\n")
if args[1] == os.environ.get("STUB_FAIL"):
    sys.exit("stub gh: HTTP 502")
if args[1] == "list":
    print((stub / "prs.json").read_text())
"""


class PublishAutomationPrTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        gh = self.tmp / "bin/gh"
        gh.parent.mkdir()
        gh.write_text(GH_STUB)
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        self.env = {
            **os.environ,
            "PATH": f"{gh.parent}{os.pathsep}{os.environ['PATH']}",
            "STUB": str(self.tmp),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
        self.env.pop("PUSH_REMOTE", None)
        self.prs([])
        self.origin = self.tmp / "origin.git"
        self.git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.seed = self.clone("seed", shallow=False, email="human@example.com")
        self.advance_main("status.txt", "v0\n")
        self.advance_main("other.txt", "o0\n")
        self.runs = 0

    def git(self, cwd, *args):
        result = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True)
        self.assertEqual(0, result.returncode, f"git {args}: {result.stderr}")
        return result.stdout.strip()

    def clone(self, name, shallow=True, email=BOT):
        path = self.tmp / name
        depth = ["--depth=1"] if shallow else []
        self.git(self.tmp, "clone", "-q", *depth, self.origin.as_uri(), str(path))
        self.git(path, "config", "user.name", "test")
        self.git(path, "config", "user.email", email)
        return path

    def commit_file(self, repo, name, content):
        (repo / name).write_text(content)
        self.git(repo, "add", name)
        self.git(repo, "commit", "-q", "-m", f"write {name}")

    def advance_main(self, name, content):
        self.commit_file(self.seed, name, content)
        self.git(self.seed, "push", "-q", "origin", "HEAD:main")

    def prs(self, entries):
        (self.tmp / "prs.json").write_text(json.dumps(entries))

    def pr(self, number, branch, fork=False):
        return {"number": number, "headRefName": branch, "isCrossRepository": fork}

    def publish(self, content, prefix="portfolio-status/kube", suffix=None, env=None):
        """One workflow run: fresh shallow checkout of main, regenerate a file, publish."""
        self.runs += 1
        work = self.clone(f"run{self.runs}")
        (work / "status.txt").write_text(content)
        (self.tmp / "body.md").write_text("body\n")
        (self.tmp / "calls.log").write_text("")
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", "o/r", "--prefix", prefix,
             "--suffix", suffix or str(100 + self.runs), "--title", "t", "--message", "chore: m",
             "--body-file", str(self.tmp / "body.md"), "--", "status.txt"],
            cwd=work, env={**self.env, **(env or {})}, capture_output=True, text=True,
        )

    def calls(self):
        log = (self.tmp / "calls.log").read_text()
        return [json.loads(line)[1:] for line in log.splitlines()]

    def verbs(self):
        return [call[0] for call in self.calls()]

    def branches(self):
        out = self.git(self.origin, "for-each-ref", "--format=%(refname:short)", "refs/heads")
        return sorted(b for b in out.splitlines() if b != "main")

    def tip(self, branch):
        return self.git(self.origin, "rev-parse", branch)

    def assert_ok(self, result):
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def open_first_pr(self):
        self.assert_ok(self.publish("v1\n", suffix="101"))
        self.prs([self.pr(7, "portfolio-status/kube-101")])
        return self.tip("portfolio-status/kube-101")

    def test_creates_branch_and_pr_when_none_is_open(self):
        self.assert_ok(self.publish("v1\n", suffix="101"))
        self.assertEqual(["portfolio-status/kube-101"], self.branches())
        self.assertEqual(["list", "create"], self.verbs())
        self.assertIn("portfolio-status/kube-101", self.calls()[1])
        self.assertEqual("v1", self.git(self.origin, "show", "portfolio-status/kube-101:status.txt"))

    def test_update_is_fast_forward_and_merges_cleanly_into_advanced_main(self):
        old = self.open_first_pr()
        # main changes the very line the PR changed (the old PR now conflicts) plus another file.
        self.advance_main("status.txt", "main-moved\n")
        self.advance_main("other.txt", "o1\n")

        self.assert_ok(self.publish("v2\n"))

        branch = "portfolio-status/kube-101"
        self.assertEqual([branch], self.branches())
        self.assertEqual(["list", "edit"], self.verbs())
        self.assertEqual("7", self.calls()[1][1])
        self.git(self.origin, "merge-base", "--is-ancestor", old, branch)
        self.git(self.origin, "merge-base", "--is-ancestor", "main", branch)
        merged = self.git(self.origin, "merge-tree", "--write-tree", "main", branch)
        self.assertEqual("v2", self.git(self.origin, "show", f"{merged}:status.txt"))
        self.assertEqual("o1", self.git(self.origin, "show", f"{merged}:other.txt"))
        # A second update stacks on the merge commit just created.
        self.advance_main("other.txt", "o2\n")
        self.assert_ok(self.publish("v3\n"))
        self.assertEqual(["list", "edit"], self.verbs())
        self.assertEqual("status.txt", self.git(self.origin, "diff", "--name-only", "main", branch))

    def test_newest_matching_pr_is_updated_and_forks_are_ignored(self):
        self.assert_ok(self.publish("v1\n", suffix="101"))
        self.assert_ok(self.publish("v1b\n", suffix="102"))
        older = self.tip("portfolio-status/kube-101")
        self.prs([
            self.pr(7, "portfolio-status/kube-101"),
            self.pr(8, "portfolio-status/kube-102"),
            self.pr(9, "portfolio-status/kube-999", fork=True),
        ])
        self.assert_ok(self.publish("v2\n"))
        self.assertEqual("8", self.calls()[1][1])
        self.assertEqual(older, self.tip("portfolio-status/kube-101"))

    def test_project_id_that_is_a_prefix_of_another_does_not_match(self):
        self.prs([
            self.pr(7, "portfolio-status/kube-ready-box-101"),
            self.pr(8, "portfolio-status/kube-2-101"),
        ])
        self.assert_ok(self.publish("v1\n", suffix="103"))
        self.assertEqual(["list", "create"], self.verbs())
        self.assertEqual(["portfolio-status/kube-103"], self.branches())

    def test_audit_style_run_and_attempt_suffix_is_matched(self):
        self.assert_ok(self.publish("v1\n", prefix="agent-audit/refresh", suffix="101-1"))
        self.prs([self.pr(7, "agent-audit/refresh-101-1")])
        self.assert_ok(self.publish("v2\n", prefix="agent-audit/refresh", suffix="102-2"))
        self.assertEqual(["list", "edit"], self.verbs())
        self.assertEqual(["agent-audit/refresh-101-1"], self.branches())

    def test_human_commit_on_pr_branch_is_preserved(self):
        self.open_first_pr()
        human = self.clone("human", shallow=False, email="human@example.com")
        self.git(human, "checkout", "-q", "portfolio-status/kube-101")
        self.commit_file(human, "notes.txt", "mine\n")
        self.git(human, "push", "-q", "origin", "HEAD")
        theirs = self.tip("portfolio-status/kube-101")

        result = self.publish("v2\n", suffix="102")

        self.assert_ok(result)
        self.assertIn("::warning::", result.stdout)
        self.assertEqual(theirs, self.tip("portfolio-status/kube-101"))
        self.assertEqual(["list", "create"], self.verbs())
        self.assertEqual("v2", self.git(self.origin, "show", "portfolio-status/kube-102:status.txt"))

    def test_lookup_failure_publishes_nothing(self):
        result = self.publish("v1\n", env={"STUB_FAIL": "list"})
        self.assertNotIn(result.returncode, (0, 3))
        self.assertEqual([], self.branches())
        self.assertEqual(["list"], self.verbs())

    def test_unchanged_tree_does_nothing(self):
        old = self.open_first_pr()
        self.assert_ok(self.publish("v1\n"))
        self.assertEqual(old, self.tip("portfolio-status/kube-101"))
        self.assertEqual(["portfolio-status/kube-101"], self.branches())
        self.assertEqual(["list"], self.verbs())

    def test_no_change_against_main_does_nothing(self):
        self.assert_ok(self.publish("v0\n"))
        self.assertEqual([], self.branches())
        self.assertEqual([], self.calls())

    def test_blocked_pr_creation_exits_3_with_branch_pushed(self):
        result = self.publish("v1\n", suffix="101", env={"STUB_FAIL": "create"})
        self.assertEqual(3, result.returncode, result.stderr)
        self.assertEqual(["portfolio-status/kube-101"], self.branches())

    def test_push_remote_env_overrides_origin(self):
        mirror = self.tmp / "mirror.git"
        self.git(self.tmp, "clone", "-q", "--bare", str(self.origin), str(mirror))
        self.assert_ok(self.publish("v1\n", suffix="101", env={"PUSH_REMOTE": mirror.as_uri()}))
        self.assertEqual([], self.branches())
        self.git(mirror, "rev-parse", "portfolio-status/kube-101")


class WorkflowWiringTests(unittest.TestCase):
    def test_workflows_publish_through_the_script(self):
        for name in ("publish-project-status.yml", "refresh-agent-audit.yml"):
            text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
            self.assertIn("scripts/publish-automation-pr.py", text, name)
            self.assertNotIn("gh pr create", text, name)
            self.assertNotIn("git push", text, name)


if __name__ == "__main__":
    unittest.main()
