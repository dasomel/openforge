"""Structure checks for .github/workflows/ontology-research.yml.

The workflow is billed per run, so it is not run in CI; these checks keep its security
properties from regressing: only the read-only research job gets the Anthropic key, the
write job checks its changes before it builds or pushes, and no input reaches a shell
script by template expansion.
"""
import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/ontology-research.yml"


def jobs(text):
    """Job name -> the job's lines, split on two-space-indented keys under `jobs:`."""
    body = text.split("\njobs:\n", 1)[1]
    found, name = {}, None
    for line in body.splitlines():
        match = re.fullmatch(r"  ([A-Za-z0-9_-]+):", line)
        if match:
            name = match.group(1)
            found[name] = []
        elif name:
            found[name].append(line)
    return found


def run_scripts(lines):
    """The text of every `run:` script, inline or block."""
    scripts, current, indent = [], None, 0
    for line in lines:
        if current is not None:
            if line.strip() and len(line) - len(line.lstrip()) <= indent:
                scripts.append("\n".join(current))
                current = None
            else:
                current.append(line)
                continue
        match = re.match(r"( *)(?:- )?run: ?(.*)", line)
        if match:
            indent = len(match.group(1))
            if match.group(2) in ("|", ">", ""):
                current = []
            else:
                scripts.append(match.group(2))
    if current is not None:
        scripts.append("\n".join(current))
    return scripts


class OntologyResearchWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.jobs = jobs(cls.text)

    def test_jobs_and_default_permissions(self):
        self.assertEqual(set(self.jobs), {"research", "propose-wiki"})
        top = self.text.split("\njobs:\n", 1)[0]
        self.assertRegex(top, r"\npermissions:\n  contents: read\n")
        research = "\n".join(self.jobs["research"])
        self.assertNotIn("permissions:", research)

    def test_only_research_job_gets_the_api_key(self):
        self.assertEqual(self.text.count("secrets.ANTHROPIC_API_KEY"), 1)
        self.assertIn("secrets.ANTHROPIC_API_KEY", "\n".join(self.jobs["research"]))
        self.assertNotIn("ANTHROPIC", "\n".join(self.jobs["propose-wiki"]))

    def test_checkouts_do_not_persist_credentials(self):
        for name, lines in self.jobs.items():
            job = "\n".join(lines)
            with self.subTest(job=name):
                self.assertEqual(job.count("actions/checkout@"), job.count("persist-credentials: false"))

    def test_write_job_checks_changes_before_build_and_push(self):
        job = "\n".join(self.jobs["propose-wiki"])
        self.assertIn("if: ${{ inputs.propose_wiki }}", job)
        self.assertIn("contents: write", job)
        first_check = job.index("wiki_narrative.py --check-changes")
        self.assertLess(job.index("wiki_narrative.py --wiki-dir"), first_check)
        self.assertLess(first_check, job.index("dtolnay/rust-toolchain"))
        self.assertLess(first_check, job.index("cargo run"))
        last_check = job.rindex("wiki_narrative.py --check-changes")
        self.assertNotEqual(first_check, last_check)
        self.assertLess(last_check, job.index("git push"))
        self.assertIn("git add wiki/projects", job)
        self.assertIn("--draft", job)

    def test_no_template_expansion_inside_shell_scripts(self):
        for name, lines in self.jobs.items():
            for script in run_scripts(lines):
                with self.subTest(job=name, script=script.strip()[:40]):
                    self.assertNotIn("${{", script)


if __name__ == "__main__":
    unittest.main()
