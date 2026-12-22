import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ontology" / "research.py"
spec = importlib.util.spec_from_file_location("ontology_research", SCRIPT)
research = importlib.util.module_from_spec(spec)
spec.loader.exec_module(research)


class ModelSelectionTest(unittest.TestCase):
    def test_line_comes_from_field_or_id(self):
        self.assertEqual(research.model_line({"id": "x", "line": "Opus"}), "opus")
        self.assertEqual(research.model_line({"id": "claude-sonnet-5-5"}), "sonnet")
        self.assertEqual(research.model_line({"id": "other-model"}), "")

    def test_newest_sonnet_without_line_field(self):
        models = [
            {"id": "claude-opus-5-5", "created_at": "2026-11-01"},
            {"id": "claude-sonnet-5", "created_at": "2026-05-01"},
            {"id": "claude-sonnet-5-5", "created_at": "2026-10-01"},
        ]
        self.assertEqual(research.select_model(models), ("claude-sonnet-5-5", "sonnet"))

    def test_falls_back_and_fails(self):
        self.assertEqual(research.select_model([{"id": "claude-haiku-5-5"}]), ("claude-haiku-5-5", "haiku"))
        with self.assertRaises(RuntimeError):
            research.select_model([{"id": "claude-sonnet-5-5", "lifecycle": "deprecated"}])


class FileSelectionTest(unittest.TestCase):
    def test_decision_records_come_first_but_capped(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        files = ["README.md", "docs/guide.md", "Cargo.toml", "docs/glossary.md", "notes/quadrant.md"]
        files += [f"docs/adr/{n:04d}-x.md" for n in range(1, 6)]
        for name in files:
            (tmp / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp / name).write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
        subprocess.run(["git", "add", "."], cwd=tmp, check=True)
        selected = research.select_files(tmp)
        self.assertEqual(selected[0], "README.md")
        self.assertEqual(selected[1:4], ["docs/glossary.md", "docs/adr/0001-x.md", "docs/adr/0002-x.md"])
        self.assertNotIn("docs/adr/0003-x.md", selected)
        self.assertIn("docs/guide.md", selected)
        self.assertIn("Cargo.toml", selected)
        self.assertNotIn("notes/quadrant.md", selected)


class WikiDraftTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_ontology_files_include_vocabularies(self):
        files = research.ontology_files(ROOT)
        self.assertEqual(files[:2], ["ontology/concepts.json", "ontology/relations.json"])
        self.assertIn("ontology/vocabularies/role.json", files)

    def test_facts_block(self):
        page = (ROOT / "wiki" / "projects" / "narwhal.md").read_text(encoding="utf-8")
        facts = research.facts_block(page)
        self.assertTrue(facts.startswith("<!-- BEGIN facts"))
        self.assertTrue(facts.endswith("<!-- END facts -->"))
        self.assertIsNone(research.facts_block("no markers"))

    def test_draft_written_from_facts_and_report(self):
        calls = []

        def fake(api_key, model, system, prompt, max_tokens, allow_truncated=True):
            calls.append((system, prompt, allow_truncated))
            return "Narwhal is the reference platform."

        with mock.patch.object(research, "call_api", fake):
            status = research.write_wiki_draft("k", "claude-sonnet-5-5", ROOT, self.tmp,
                                               "narwhal", "dasomel/narwhal", "abcdef1234567", "report")
        self.assertEqual(status, "drafted")
        system, prompt, allow_truncated = calls[0]
        self.assertIs(system, research.NARRATIVE_SYSTEM)
        self.assertIn("<!-- BEGIN facts", prompt)
        self.assertIn("report", prompt)
        self.assertFalse(allow_truncated)
        draft = json.loads((self.tmp / "wiki-drafts" / "narwhal.json").read_text(encoding="utf-8"))
        self.assertEqual(draft, {"project": "narwhal", "repository": "dasomel/narwhal",
                                 "commit": "abcdef1234567", "model": "claude-sonnet-5-5",
                                 "text": "Narwhal is the reference platform."})

    def test_missing_page_and_api_error(self):
        self.assertEqual(research.write_wiki_draft("k", "m", ROOT, self.tmp, "ghost", "a/b", "abc1234", "r"),
                         "skipped: no wiki page")

        def failing(*args, **kwargs):
            raise RuntimeError("cut off")

        with mock.patch.object(research, "call_api", failing):
            status = research.write_wiki_draft("k", "m", ROOT, self.tmp, "narwhal", "a/b", "abc1234", "r")
        self.assertTrue(status.startswith("error: cut off"))
        self.assertFalse((self.tmp / "wiki-drafts").exists())


class SynthesisTest(unittest.TestCase):
    def test_failure_is_recorded_not_raised(self):
        def refusing(*args, **kwargs):
            raise RuntimeError("Anthropic API declined the request (stop_reason refusal)")

        with mock.patch.object(research, "call_api", refusing), mock.patch("sys.stderr"):
            text, status = research.synthesize("k", "m", ROOT, ["## narwhal\nreport"])
        self.assertTrue(status.startswith("error: Anthropic API declined"))
        self.assertIn("No synthesis produced", text)

    def test_produced_and_skipped(self):
        prompts = []

        def fake(api_key, model, system, prompt, max_tokens, allow_truncated=True):
            prompts.append(prompt)
            return "synthesis"

        with mock.patch.object(research, "call_api", fake):
            self.assertEqual(research.synthesize("k", "m", ROOT, ["## a\nr"]), ("synthesis", "produced"))
            self.assertEqual(research.synthesize("k", "m", ROOT, [])[1], "skipped")
        self.assertEqual(len(prompts), 1)
        self.assertIn("--- EXISTING ontology/vocabularies/role.json ---", prompts[0])


class CallApiTest(unittest.TestCase):
    def respond(self, payload):
        response = mock.MagicMock()
        response.read.return_value = json.dumps(payload).encode()
        response.__enter__.return_value = response
        return mock.patch.object(research.urllib.request, "urlopen", return_value=response)

    def test_refusal_and_truncation(self):
        with self.respond({"stop_reason": "refusal", "content": []}):
            with self.assertRaisesRegex(RuntimeError, "declined"):
                research.call_api("k", "m", "s", "p", 10)
        cut = {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "half"}]}
        with self.respond(cut):
            with self.assertRaisesRegex(RuntimeError, "max_tokens"):
                research.call_api("k", "m", "s", "p", 10, allow_truncated=False)
        with self.respond(cut), mock.patch("sys.stderr"):
            self.assertEqual(research.call_api("k", "m", "s", "p", 10), "half")
        with self.respond({"stop_reason": "end_turn", "content": [{"type": "text", "text": " ok "}]}):
            self.assertEqual(research.call_api("k", "m", "s", "p", 10), "ok")


if __name__ == "__main__":
    unittest.main()
