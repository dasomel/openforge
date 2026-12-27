"""Token isolation checks for .github/workflows/publish-project-status.yml (#203).

`build` runs third-party build code (cargo): it never sees OPENFORGE_STATUS_TOKEN, has no Actions
cache access, and decides nothing for `publish` beyond the artifact content. `resolve` picks the
OpenForge commit and artifact name before it runs.
`publish` treats the build artifact as untrusted data and executes code only from the
reusable workflow's own commit (`job.workflow_sha`), never from the data checkout. The `run:` blocks below are
executed as written, against temporary repositories, a local bare remote and a stub `gh`.
"""
import importlib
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
        self.assertEqual(["resolve", "build", "publish"], list(self.jobs))
        self.assertNotIn("secrets", code(self.jobs["build"]))
        self.assertNotIn("OPENFORGE_STATUS_TOKEN", code(self.jobs["build"]))
        self.assertIn("cargo run --locked", self.jobs["build"])
        for word in ("cargo", "rust-toolchain", "generate-portfolio"):
            self.assertNotIn(word, code(self.jobs["publish"]))
        self.assertIn("    needs: resolve\n", self.jobs["build"])
        self.assertIn("    needs: [resolve, build]\n", self.jobs["publish"])

    def test_the_job_that_runs_third_party_code_has_no_cache_access(self):
        running = [job for job in self.jobs.values() if "cargo " in code(job)]
        self.assertEqual([self.jobs["build"]], running)
        self.assertIn("\n    cache-mode: none\n", "\n" + running[0])

    def test_resolve_runs_before_any_third_party_code(self):
        resolve = code(self.jobs["resolve"])
        self.assertNotIn("needs", resolve)
        self.assertNotIn("secrets", resolve)
        for word in ("cargo", "rust-toolchain", "templates/", "scripts/"):
            self.assertNotIn(word, resolve)
        self.assertEqual(["actions/checkout"], [u.split("@")[0] for u in re.findall(r"uses: (\S+)", resolve)])
        self.assertTrue(steps(self.jobs["resolve"])[0].startswith("      - name: Validate caller identity\n"))
        self.assertIn("openforge_sha: ${{ steps.source.outputs.sha }}\n", resolve)
        self.assertIn("artifact: ${{ steps.source.outputs.artifact }}\n", resolve)

    def test_build_decides_only_the_artifact_content(self):
        self.assertNotIn("outputs:", code(self.jobs["build"]).split("    steps:\n")[0])
        for name in ("build", "publish"):
            job = code(self.jobs[name])
            for use in re.findall(r"\bneeds\b(?!:)[^ }\n]*", job):
                self.assertRegex(use, r"^needs\.resolve\.outputs\.(openforge_sha|artifact)$", name)
            data = next(s for s in steps(self.jobs[name]) if "path: openforge\n" in s)
            self.assertIn("ref: ${{ needs.resolve.outputs.openforge_sha }}\n", data)
            transfer = next(s for s in steps(self.jobs[name]) if "-artifact@" in s)
            self.assertIn("name: ${{ needs.resolve.outputs.artifact }}\n", transfer)

    def test_artifact_is_downloaded_before_any_checkout(self):
        self.assertIn("actions/download-artifact@", steps(self.jobs["publish"])[0])

    def test_publish_is_skipped_when_an_earlier_job_fails(self):
        # A job-level condition such as always() would publish what a failed build left behind.
        self.assertNotRegex(self.jobs["publish"], r"(?m)^    if:")

    def test_only_the_final_publish_step_gets_the_token(self):
        # The declaration under workflow_call and the single use: nothing else may name the
        # secrets context, in any case or form (inherit, secrets[...], toJSON, format).
        text = code(WORKFLOW.read_text(encoding="utf-8"))
        self.assertEqual(2, len(re.findall(r"(?i)\bsecrets\b", text)))
        last = steps(self.jobs["publish"])[-1]
        self.assertIn("          GH_TOKEN: ${{ secrets.OPENFORGE_STATUS_TOKEN }}\n", last)

    def test_publish_runs_the_script_of_the_workflow_commit(self):
        publish = steps(self.jobs["publish"])
        names = [step.split("\n", 1)[0] for step in publish]
        check = names.index("      - name: Require the workflow commit")
        tooling = names.index("      - name: Checkout the publisher at the workflow commit")
        self.assertLess(check, tooling)
        self.assertIn("WORKFLOW_SHA: ${{ job.workflow_sha }}\n", publish[check])
        self.assertIn("ref: ${{ job.workflow_sha }}\n", publish[tooling])
        self.assertIn("repository: dasomel/openforge\n", publish[tooling])
        self.assertIn("path: publisher\n", publish[tooling])
        self.assertNotIn("github.workflow_sha", code(self.jobs["publish"]))
        last = code(publish[-1])
        self.assertIn('python3 -I "$GITHUB_WORKSPACE/publisher/scripts/publish-automation-pr.py"', last)
        self.assertIn("working-directory: openforge\n", last)
        # No step of this job executes a file of the data checkout.
        self.assertNotRegex(code(self.jobs["publish"]), r"(python3|bash|sh)( -I)? +(\./)?(scripts|templates)/")

    def test_checkouts_persist_no_credentials_and_actions_are_pinned(self):
        for name, job in self.jobs.items():
            for step in steps(job):
                if "actions/checkout@" in step:
                    self.assertIn("persist-credentials: false", step, name)
                    self.assertNotIn("token:", step, name)
            for ref in re.findall(r"uses: (\S+)", job):
                self.assertRegex(ref, r"@[0-9a-f]{40}$")

    def test_artifact_is_unique_short_lived_and_downloaded_outside_the_checkout(self):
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
            "GITHUB_WORKSPACE": str(self.tmp),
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
        # The data checkout's copy must never run.
        (seed / "scripts/publish-automation-pr.py").write_text("raise SystemExit('data checkout executed')\n")
        (self.tmp / "publisher/scripts").mkdir(parents=True)
        shutil.copy(ROOT / "scripts/publish-automation-pr.py", self.tmp / "publisher/scripts")
        self.git(seed, "add", ".")
        self.git(seed, "commit", "-q", "-m", "seed")
        self.git(seed, "push", "-q", "origin", "HEAD:main")
        self.seed = seed
        self.count = 0

    def git(self, cwd, *args):
        result = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True)
        self.assertEqual(0, result.returncode, f"git {args}: {result.stderr}")
        return result.stdout.strip()

    def clone(self, *options):
        self.count += 1
        path = self.tmp / f"run{self.count}"
        self.git(self.tmp, "clone", "-q", *options, self.origin.as_uri(), str(path))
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

    def package(self, change, report="# report for kube\n"):
        """The build job's packaging step on a checkout modified by `change`."""
        work = self.clone()
        change(work)
        (work / ".status-report.md").write_text(report)
        temp = self.tmp / f"temp{self.count}"
        temp.mkdir()
        self.assert_ok(self.step("build", "Package generated result", work, RUNNER_TEMP=str(temp)))
        return temp / "openforge-status"

    def compose(self, artifact, revision="", url=""):
        temp = self.tmp / f"compose{self.count}"
        self.count += 1
        temp.mkdir()
        result = self.step(
            "publish", "Compose pull request body", temp, RUNNER_TEMP=str(temp), ARTIFACT_DIR=str(artifact),
            SOURCE_REPOSITORY="o/kube", REVISION_OVERRIDE=revision, CALLER_REVISION="abc1234",
            WORKFLOW_URL_OVERRIDE=url, CALLER_RUN_URL="https://github.com/o/kube/actions/runs/1")
        return temp, result

    def apply(self, artifact):
        work = self.clone("--depth", "1")
        return work, self.step("publish", "Apply untrusted status patch", work, ARTIFACT_DIR=str(artifact))

    def publish(self, content, run_id):
        def change(work):
            for name in PUBLISHED:
                (work / name).write_text(content)

        artifact = self.package(change)
        work, applied = self.apply(artifact)
        self.assert_ok(applied)
        temp, composed = self.compose(artifact)
        self.assert_ok(composed)
        (self.tmp / "calls.log").write_text("")
        result = self.step(
            "publish", "Publish reviewable portfolio status PR", work, RUNNER_TEMP=str(temp),
            GH_TOKEN=TOKEN, PROJECT="kube", GITHUB_RUN_ID=run_id)
        self.assert_ok(result)
        self.assertNotIn(TOKEN, result.stdout + result.stderr)
        self.assertNotIn(TOKEN, (work / ".git/config").read_text())
        log = (self.tmp / "calls.log").read_text().splitlines()
        calls = [json.loads(line) for line in log]
        return result, calls, artifact, (temp / "openforge-pr-body.md").read_text()

    def test_create_update_and_no_change(self):
        _, calls, _, body = self.publish("v1\n", "101")
        self.assertEqual("create", calls[-1][1])
        branch = "portfolio-status/kube-101"
        for name in PUBLISHED:
            self.assertEqual("v1", self.git(self.origin, "show", f"{branch}:{name}"))
        self.assertIn(f"body-file", " ".join(calls[-1]))
        for text in ("`o/kube`", "`abc1234`", "actions/runs/1", "# report for kube"):
            self.assertIn(text, body)

        self.prs([{"number": 7, "headRefName": branch, "isCrossRepository": False}])
        _, calls, _, _ = self.publish("v2\n", "102")
        self.assertIn("repos/dasomel/openforge/pulls/7", calls[-1])
        self.assertEqual("v2", self.git(self.origin, "show", f"{branch}:wiki/projects/kube.md"))

        before = self.git(self.origin, "rev-parse", branch)
        result, calls, artifact, _ = self.publish("v0\n", "103")
        self.assertEqual(b"", (artifact / "status.patch").read_bytes())
        self.assertIn("::warning::No change", result.stdout)
        self.assertEqual(["list"], [call[1] for call in calls])
        self.assertEqual(before, self.git(self.origin, "rev-parse", branch))

    def test_new_and_deleted_wiki_pages_are_applied(self):
        def change(work):
            (work / "wiki/projects/kube.md").unlink()
            (work / "wiki/projects/new-page.md").write_text("new\n")

        work, result = self.apply(self.package(change))
        self.assert_ok(result)
        self.assertFalse((work / "wiki/projects/kube.md").exists())
        self.assertEqual("new\n", (work / "wiki/projects/new-page.md").read_text())

    def test_every_tracked_wiki_page_is_publishable(self):
        # `ontology export` accepts ids the publish job rejects ("_", "."): catch that in CI.
        pages = self.git(ROOT, "ls-files", "wiki").splitlines()
        self.assertGreater(len(pages), 1)
        patch = "".join(self.new_file(f"wiki/new/{name[len('wiki/'):]}") for name in pages)
        work, result = self.apply(self.artifact(patch))
        self.assert_ok(result)

    def artifact(self, patch):
        path = self.tmp / f"artifact{self.count}"
        self.count += 1
        path.mkdir()
        (path / "status.patch").write_text(patch, encoding="utf-8")
        (path / "report.md").write_text("report\n")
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
            "wiki/a.txt", "wiki/run.sh", "wiki/a.md/evil.py", "wiki/noext", "wiki/CLAUDE.md",
            "wiki/AGENTS.md", "wiki/projects/claude.MD", "wiki/Agents.md", "wiki/CLAUDE.md/x.md",
            "wiki/CLAUDE.local.md", "wiki/AGENTS.override.md", "wiki/AGENT\u017f.md", "wiki/GEMINI.md",
            "wiki/projects/Skill.md", "wiki/a_b.md",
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
        for name in ("report.md", "status.patch"):
            with self.subTest(name=name, kind="symlink"):
                artifact = self.artifact("")
                (artifact / name).unlink()
                (artifact / name).symlink_to("/etc/hosts")
                self.assert_rejected(artifact)
            with self.subTest(name=name, kind="missing"):
                artifact = self.artifact("")
                (artifact / name).unlink()
                self.assert_rejected(artifact)

    def test_requires_a_full_workflow_commit_sha(self):
        name = "Require the workflow commit"
        self.assert_ok(self.step("publish", name, self.tmp, WORKFLOW_SHA="0123456789abcdef" * 2 + "01234567"))
        for sha in ("", "main", "abc1234", "a" * 39, "a" * 41, "g" * 40, "a" * 40 + "\nmain"):
            with self.subTest(sha=sha):
                self.assertNotEqual(0, self.step("publish", name, self.tmp, WORKFLOW_SHA=sha).returncode)

    def body_for(self, report, **inputs):
        artifact = self.artifact("")
        (artifact / "report.md").write_text(report, encoding="utf-8")
        temp, result = self.compose(artifact, **inputs)
        path = temp / "openforge-pr-body.md"
        return result, path.read_text(encoding="utf-8") if path.exists() else None

    def test_normal_body_is_unchanged(self):
        sys.path.insert(0, str(ROOT / "templates/scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / "templates/scripts"))
        apply = importlib.import_module("apply-portfolio-status")
        old = {"revision": "a" * 40, "evidence": {"ci": "pass", "security": "pass"}}
        _, report = apply.apply_status_update(old, {
            "project": "kube-ready-box", "revision": "b" * 40, "updated_at": "2026-12-01",
            "development": {"status": "active"}, "evidence": {"ci": "pass", "commit": "b" * 40}})
        report = apply.render_change_report(report)

        result, body = self.body_for(report)

        self.assert_ok(result)
        self.assertEqual(
            "Automated portfolio status proposal from `o/kube` at verified revision `abc1234`.\n\n"
            "Verification evidence: https://github.com/o/kube/actions/runs/1\n\n"
            "OpenForge CI independently validates registry integrity and generated-output freshness; "
            "merge remains the official portfolio state transition.\n\n" + report, body)
        _, body = self.body_for("r\n", revision=" def5678 ", url="https://github.com/o/kube/actions/runs/9\n")
        self.assertIn("revision `def5678`.\n", body)
        self.assertIn("evidence: https://github.com/o/kube/actions/runs/9\n\n", body)

    def test_report_cannot_mention_or_close_issues(self):
        report = ("@dasomel @org/team &#64;x &commat;y <!-- -->\n"
                  "Closes #1, fixes dasomel/openforge#2, resolve: GH-3, "
                  "fixed https://github.com/dasomel/openforge/issues/4 "
                  "close https://github.com/dasomel/openforge/pull/5 clos**es** &num;6 &#35;7 \\#8\n"
                  "Closes _GH-203_ https://github.com/dasomel/openforge/discussions/203 "
                  "[x](https://github.com/dasomel/openforge/issues\\/203)\n"
                  "@\x00dasomel #\x019 GH\x1f-10 /\x7f11 a\rb\tc\n")
        result, body = self.body_for(report)
        self.assert_ok(result)
        untrusted = body.split("official portfolio state transition.\n\n", 1)[1]
        self.assertNotRegex(untrusted, r"@[A-Za-z0-9]")
        self.assertNotRegex(untrusted, r"(?i)(#|GH-|/)\d")
        self.assertNotRegex(untrusted, r"[\x00-\x08\x0b-\x1f\x7f]")
        self.assertIn("ab\tc\n", untrusted)
        self.assertNotIn("<", untrusted)
        self.assertNotRegex(untrusted, r"&(?!amp;|lt;)")

    def test_oversized_body_fails_before_the_token_step(self):
        _, body = self.body_for("")
        room = 60000 - len(body.encode())
        result, body = self.body_for("x" * room)
        self.assert_ok(result)
        self.assertEqual(60000, len(body.encode()))
        for report in ("x" * (room + 1), "\u00e9" * room, "@" * (room // 2)):
            result, body = self.body_for(report)
            self.assertNotEqual(0, result.returncode)
            self.assertIsNone(body)

    def test_resolve_outputs_are_never_empty(self):
        # An empty checkout ref or artifact name silently means "default", so fail instead.
        name = "Record source revision and artifact name"
        output = self.tmp / "output"
        work = self.clone()
        self.assert_ok(self.step("resolve", name, work, GITHUB_OUTPUT=str(output)))
        sha = self.git(work, "rev-parse", "HEAD")
        self.assertRegex(output.read_text(), rf"\Asha={sha}\nartifact=openforge-status-result-[0-9a-f]{{32}}\n\Z")
        output.write_text("")
        empty = self.tmp / "not-a-checkout"
        empty.mkdir()
        result = self.step("resolve", name, empty, GITHUB_OUTPUT=str(output), GIT_CEILING_DIRECTORIES=str(self.tmp))
        self.assertNotEqual(0, result.returncode)
        self.assertEqual("", output.read_text())


if __name__ == "__main__":
    unittest.main()
