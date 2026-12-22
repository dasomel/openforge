"""Token isolation checks for .github/workflows/publish-project-status.yml (#203).

`build` runs third-party build code (cargo) and never sees OPENFORGE_STATUS_TOKEN.
`publish` treats the build artifact as untrusted data. The `run:` blocks below are
executed as written, against temporary repositories, a local bare remote and a stub `gh`.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.test_publish_automation_pr import GH_STUB

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/publish-project-status.yml"
TOKEN = "stub-token"
PUSH_URL = f"https://x-access-token:{TOKEN}@github.com/dasomel/openforge.git"
PUBLISHED = (
    "portfolio/projects.json", "portfolio/dashboard.json", "docs/portfolio-dashboard.md",
    "docs/portfolio-architecture.md", "docs/portfolio-impact.md", "wiki/projects/kube.md",
)


def jobs(text):
    """Job name -> job text, split on two-space-indented keys under `jobs:`."""
    parts = re.split(r"(?m)^  ([A-Za-z0-9_-]+):\n", text.split("\njobs:\n", 1)[1])
    return dict(zip(parts[1::2], parts[2::2]))


def steps(job):
    return re.split(r"(?m)^(?=      - )", job.split("    steps:\n", 1)[1])[1:]


def run_block(job, name):
    step = next(s for s in steps(job) if s.startswith(f"      - name: {name}\n"))
    body = step.split("        run: |\n", 1)[1]
    lines = []
    for line in body.splitlines():
        if line.strip() and not line.startswith("          "):
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines))


def code(text):
    """Workflow text without comment lines."""
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))


class StructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.jobs = jobs(WORKFLOW.read_text(encoding="utf-8"))

    def test_build_has_no_secret_and_publish_has_no_cargo(self):
        self.assertEqual(["build", "publish"], list(self.jobs))
        self.assertNotIn("secrets", code(self.jobs["build"]))
        self.assertNotIn("OPENFORGE_STATUS_TOKEN", code(self.jobs["build"]))
        self.assertIn("cargo run --locked", self.jobs["build"])
        for word in ("cargo", "rust-toolchain", "generate-portfolio"):
            self.assertNotIn(word, code(self.jobs["publish"]))
        self.assertIn("    needs: build\n", self.jobs["publish"])

    def test_only_the_final_publish_step_gets_the_token(self):
        *earlier, last = steps(self.jobs["publish"])
        for step in earlier:
            self.assertNotIn("secrets.", step)
        self.assertIn("GH_TOKEN: ${{ secrets.OPENFORGE_STATUS_TOKEN }}", last)
        self.assertIn("scripts/publish-automation-pr.py", last)

    def test_checkouts_persist_no_credentials_and_actions_are_pinned(self):
        for name, job in self.jobs.items():
            for step in steps(job):
                if "actions/checkout@" in step:
                    self.assertIn("persist-credentials: false", step, name)
                    self.assertNotIn("token:", step, name)
            for ref in re.findall(r"uses: (\S+)", job):
                self.assertRegex(ref, r"@[0-9a-f]{40}$")

    def test_artifact_is_unique_short_lived_and_downloaded_outside_the_checkout(self):
        self.assertIn("name: ${{ steps.source.outputs.artifact }}", self.jobs["build"])
        self.assertIn("retention-days: 1\n", self.jobs["build"])
        self.assertIn("path: ${{ runner.temp }}/openforge-status\n", self.jobs["publish"])

    def test_no_expression_is_expanded_into_a_script(self):
        for job in self.jobs.values():
            for step in steps(job):
                if "        run: |\n" in step:
                    self.assertNotIn("${{", step.split("        run: |\n", 1)[1])


class RunBlockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.jobs = jobs(WORKFLOW.read_text(encoding="utf-8"))
        gh = self.tmp / "bin/gh"
        gh.parent.mkdir()
        gh.write_text(GH_STUB)
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        self.origin = self.tmp / "origin.git"
        config = self.tmp / "gitconfig"
        # Redirects the workflow's token-bearing GitHub URL to the local bare remote.
        config.write_text(f'[url "{self.origin.as_uri()}"]\n\tinsteadOf = {PUSH_URL}\n'
                          '[user]\n\tname = t\n\temail = t@example.com\n')
        self.env = {
            **os.environ,
            "PATH": f"{gh.parent}{os.pathsep}{os.environ['PATH']}",
            "STUB": str(self.tmp),
            "GIT_CONFIG_GLOBAL": str(config),
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
        for name in ("PUSH_REMOTE", "GH_TOKEN"):
            self.env.pop(name, None)
        self.prs([])
        self.git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        seed = self.tmp / "seed"
        self.git(self.tmp, "clone", "-q", str(self.origin), str(seed))
        for name in PUBLISHED + ("scripts/publish-automation-pr.py",):
            (seed / name).parent.mkdir(parents=True, exist_ok=True)
            (seed / name).write_text("v0\n")
        shutil.copy(ROOT / "scripts/publish-automation-pr.py", seed / "scripts")
        self.git(seed, "add", ".")
        self.git(seed, "commit", "-q", "-m", "seed")
        self.git(seed, "push", "-q", "origin", "HEAD:main")
        self.seed = seed
        self.count = 0

    def git(self, cwd, *args):
        result = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True)
        self.assertEqual(0, result.returncode, f"git {args}: {result.stderr}")
        return result.stdout.strip()

    def clone(self):
        self.count += 1
        path = self.tmp / f"run{self.count}"
        self.git(self.tmp, "clone", "-q", str(self.origin), str(path))
        return path

    def prs(self, entries):
        (self.tmp / "prs.json").write_text(json.dumps(entries))

    def step(self, job, name, cwd, **env):
        return subprocess.run(
            ["bash", "-c", run_block(self.jobs[job], name)], cwd=cwd,
            env={**self.env, **env}, capture_output=True, text=True,
        )

    def assert_ok(self, result):
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def package(self, change):
        """The build job's packaging step on a checkout modified by `change`."""
        work = self.clone()
        change(work)
        (work / ".status-report.md").write_text("# report for kube\n")
        temp = self.tmp / f"temp{self.count}"
        temp.mkdir()
        self.assert_ok(self.step(
            "build", "Package generated result", work, RUNNER_TEMP=str(temp),
            SOURCE_REPOSITORY="o/kube", REVISION="abc1234",
            EVIDENCE_WORKFLOW_URL="https://github.com/o/kube/actions/runs/1"))
        return temp / "openforge-status"

    def apply(self, artifact):
        work = self.clone()
        return work, self.step("publish", "Apply untrusted status patch", work, ARTIFACT_DIR=str(artifact))

    def publish(self, content, run_id):
        def change(work):
            for name in PUBLISHED:
                (work / name).write_text(content)

        artifact = self.package(change)
        work, applied = self.apply(artifact)
        self.assert_ok(applied)
        (self.tmp / "calls.log").write_text("")
        result = self.step(
            "publish", "Publish reviewable portfolio status PR", work, ARTIFACT_DIR=str(artifact),
            GH_TOKEN=TOKEN, PROJECT="kube", GITHUB_RUN_ID=run_id)
        self.assert_ok(result)
        self.assertNotIn(TOKEN, result.stdout + result.stderr)
        self.assertNotIn(TOKEN, (work / ".git/config").read_text())
        log = (self.tmp / "calls.log").read_text().splitlines()
        return result, [json.loads(line) for line in log], artifact

    def test_create_update_and_no_change(self):
        _, calls, artifact = self.publish("v1\n", "101")
        self.assertEqual("create", calls[-1][1])
        branch = "portfolio-status/kube-101"
        for name in PUBLISHED:
            self.assertEqual("v1", self.git(self.origin, "show", f"{branch}:{name}"))
        body = (artifact / "body.md").read_text()
        for text in ("`o/kube`", "`abc1234`", "actions/runs/1", "# report for kube"):
            self.assertIn(text, body)

        self.prs([{"number": 7, "headRefName": branch, "isCrossRepository": False}])
        _, calls, _ = self.publish("v2\n", "102")
        self.assertIn("repos/dasomel/openforge/pulls/7", calls[-1])
        self.assertEqual("v2", self.git(self.origin, "show", f"{branch}:wiki/projects/kube.md"))

        before = self.git(self.origin, "rev-parse", branch)
        result, calls, artifact = self.publish("v0\n", "103")
        self.assertEqual(b"", (artifact / "status.patch").read_bytes())
        self.assertIn("::warning::No change", result.stdout)
        self.assertEqual(["list"], [call[1] for call in calls])
        self.assertEqual(before, self.git(self.origin, "rev-parse", branch))

    def test_new_and_deleted_wiki_pages_are_applied(self):
        def change(work):
            (work / "wiki/projects/kube.md").unlink()
            (work / "wiki/projects/new page.md").write_text("new\n")

        work, result = self.apply(self.package(change))
        self.assert_ok(result)
        self.assertFalse((work / "wiki/projects/kube.md").exists())
        self.assertEqual("new\n", (work / "wiki/projects/new page.md").read_text())

    def artifact(self, patch):
        path = self.tmp / f"artifact{self.count}"
        self.count += 1
        path.mkdir()
        (path / "status.patch").write_text(patch)
        (path / "body.md").write_text("body\n")
        return path

    def assert_rejected(self, artifact):
        work, result = self.apply(artifact)
        self.assertNotEqual(0, result.returncode, result.stdout)
        # A rejected patch may sit in the index (the job aborts there) but never in the worktree.
        self.git(work, "reset", "--quiet")
        self.assertEqual("", self.git(work, "status", "--porcelain", "--untracked-files=all"))
        self.assertEqual("v0\n", (work / "wiki/projects/kube.md").read_text())
        self.assertFalse((work / ".git/hooks/pre-push").exists())
        self.assertFalse((work.parent / "escape").exists())

    def test_rejects_paths_outside_the_published_set(self):
        allowed = self.new_file("wiki/ok.md")
        for name in (
            "scripts/evil.py", ".git/hooks/pre-push", ".github/workflows/evil.yml", "../escape",
            "wiki/../../escape", "portfolio/relationships.json", "docs/portfolio-dashboard.md.sh",
            "wiki/.gitattributes", "wiki/.git/config", "wikiX/a.md", "README.md",
        ):
            with self.subTest(name=name):
                self.assert_rejected(self.artifact(allowed + self.new_file(name)))

    @staticmethod
    def new_file(name, mode="100644", content="x"):
        return (f"diff --git a/{name} b/{name}\nnew file mode {mode}\n--- /dev/null\n+++ b/{name}\n"
                f"@@ -0,0 +1 @@\n+{content}\n\\ No newline at end of file\n")

    def test_rejects_symlinks_modes_renames_and_garbage(self):
        cases = {
            "symlink": self.new_file("wiki/link.md", "120000", "../scripts"),
            "executable": self.new_file("wiki/run.md", "100755"),
            "gitlink": self.new_file("wiki/sub", "160000", "Subproject commit " + "1" * 40),
            "chmod": "diff --git a/wiki/projects/kube.md b/wiki/projects/kube.md\n"
                     "old mode 100644\nnew mode 100755\n",
            "rename from outside": "diff --git a/scripts/publish-automation-pr.py b/wiki/s.md\n"
                                   "similarity index 100%\nrename from scripts/publish-automation-pr.py\n"
                                   "rename to wiki/s.md\n",
            "garbage": "not a patch\n",
        }
        for label, patch in cases.items():
            with self.subTest(label=label):
                self.assert_rejected(self.artifact(patch))

    def test_rejects_symlinked_or_missing_artifact_files(self):
        for name in ("body.md", "status.patch"):
            with self.subTest(name=name, kind="symlink"):
                artifact = self.artifact("")
                (artifact / name).unlink()
                (artifact / name).symlink_to("/etc/hosts")
                self.assert_rejected(artifact)
            with self.subTest(name=name, kind="missing"):
                artifact = self.artifact("")
                (artifact / name).unlink()
                self.assert_rejected(artifact)

    def test_checks_out_only_a_commit_on_main(self):
        first = self.git(self.seed, "rev-parse", "HEAD")
        (self.seed / "other.txt").write_text("later\n")
        self.git(self.seed, "add", ".")
        self.git(self.seed, "commit", "-q", "-m", "later")
        self.git(self.seed, "push", "-q", "origin", "HEAD:main")
        self.git(self.seed, "commit", "-q", "--allow-empty", "-m", "not on main")
        foreign = self.git(self.seed, "rev-parse", "HEAD")
        self.git(self.seed, "push", "-q", "origin", "HEAD:refs/heads/elsewhere")
        name = "Check out the commit the status was built from"

        work = self.clone()
        self.assert_ok(self.step("publish", name, work, OPENFORGE_SHA=first))
        self.assertEqual(first, self.git(work, "rev-parse", "HEAD"))
        for sha in (foreign, "", "main", "-f"):
            with self.subTest(sha=sha):
                work = self.clone()
                self.assertNotEqual(0, self.step("publish", name, work, OPENFORGE_SHA=sha).returncode)


if __name__ == "__main__":
    unittest.main()
