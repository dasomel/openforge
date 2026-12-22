import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ontology" / "certify_terms.py"
spec = importlib.util.spec_from_file_location("certify_terms", SCRIPT)
certify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(certify)


def entries(root):
    """Every (source, id, certification) in the copied ontology."""
    onto = root / "ontology"
    files = [(onto / "concepts.json", "concepts", "concepts"), (onto / "relations.json", "relations", "relations")]
    files += [(p, p.stem, "terms") for p in sorted((onto / "vocabularies").glob("*.json"))]
    out = []
    for path, source, key in files:
        for e in json.loads(path.read_text(encoding="utf-8"))[key]:
            out.append((source, e["id"], e["certification"]))
    return out


class CertifyTermsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        shutil.copytree(ROOT / "ontology", self.root / "ontology")
        # An all-proposed fixture, so the test does not depend on what the real files hold today.
        for path in (self.root / "ontology").rglob("*.json"):
            if path.parent.name == "schemas" or path.name == "known-issues.json":
                continue
            doc = json.loads(path.read_text(encoding="utf-8"))
            for key in ("concepts", "relations", "terms"):
                for e in doc.get(key, []):
                    e["certification"] = {"status": "proposed", "by": None, "date": None, "note": None}
            path.write_text(certify.dump(doc), encoding="utf-8")
        self.proposed = sum(1 for _ in entries(self.root)) - len(certify.HOLD)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = certify.main([*args, "--root", str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def snapshot(self):
        return {p: p.read_bytes() for p in (self.root / "ontology").rglob("*.json")}

    def test_dry_run_writes_nothing(self):
        before = self.snapshot()
        code, out, _ = self.run_main("--by", "dasomel", "--expect", str(self.proposed), "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn(f"{self.proposed} to certify, 8 held", out)
        self.assertEqual(before, self.snapshot())

    def test_run_certifies_all_but_the_hold_list_and_keeps_layout(self):
        code, _, _ = self.run_main("--by", "dasomel", "--date", "2026-12-21", "--expect", str(self.proposed))
        self.assertEqual(code, 0)
        for source, ident, cert in entries(self.root):
            if (source, ident) in certify.HOLD:
                self.assertEqual(cert["status"], "proposed", ident)
                self.assertIsNone(cert["by"], ident)
            else:
                self.assertEqual(cert, {"status": "certified", "by": "dasomel", "date": "2026-12-21", "note": None})
        for path in (self.root / "ontology" / "vocabularies").glob("*.json"):
            text = path.read_text(encoding="utf-8")
            self.assertEqual(certify.dump(json.loads(text)), text)
        # a second run finds nothing new and stops on the count
        code, _, err = self.run_main("--by", "dasomel", "--expect", str(self.proposed), "--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("found 0", err)

    def test_wrong_count_writes_nothing(self):
        before = self.snapshot()
        code, _, err = self.run_main("--by", "dasomel", "--expect", str(self.proposed + 1))
        self.assertEqual(code, 1)
        self.assertIn("nothing written", err)
        self.assertEqual(before, self.snapshot())

    def test_requires_a_maintainer_name(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                certify.main(["--root", str(self.root)])
        for name in ("claude", "dependabot[bot]", "  "):
            code, _, _ = self.run_main("--by", name, "--expect", str(self.proposed))
            self.assertEqual(code, 2, name)

    def test_hold_entry_in_use_stops_the_run(self):
        path = self.root / "ontology" / "relations.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        for r in doc["relations"]:
            if r["id"] == "implements":
                r["usage"] = "active"
        path.write_text(certify.dump(doc), encoding="utf-8")
        before = self.snapshot()
        code, _, err = self.run_main("--by", "dasomel", "--expect", str(self.proposed))
        self.assertEqual(code, 1)
        self.assertIn("relations/implements is on the hold list", err)
        self.assertEqual(before, self.snapshot())

    def test_extra_hold(self):
        code, out, _ = self.run_main(
            "--by", "dasomel", "--hold", "domain/kubernetes", "--expect", str(self.proposed - 1), "--dry-run"
        )
        self.assertEqual(code, 0, out)
        self.assertNotIn("certify domain/kubernetes\n", out)
        code, _, err = self.run_main("--by", "dasomel", "--hold", "domain/nope", "--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("domain/nope", err)


if __name__ == "__main__":
    unittest.main()
