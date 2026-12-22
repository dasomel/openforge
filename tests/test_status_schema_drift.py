import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "portfolio/status.schema.json").read_text(encoding="utf-8"))
EVIDENCE = SCHEMA["properties"]["evidence"]
WORKFLOWS = [
    ROOT / ".github/workflows/publish-project-status.yml",
    ROOT / "templates/workflows/publish-openforge-status.yml",
]


def registry_evidence():
    projects = json.loads((ROOT / "portfolio/projects.json").read_text(encoding="utf-8"))
    projects = projects["projects"] if isinstance(projects, dict) else projects
    for project in projects:
        evidence = (project.get("status") or {}).get("evidence")
        if evidence is not None:
            yield project.get("id") or project.get("name"), evidence


def workflow_evidence_keys(text):
    """Keys the payload builder writes into `evidence`: the dict literal and evidence['k'] = ... lines."""
    keys = set()
    literal = re.search(r"^\s*evidence = \{\n(.*?)^\s*\}", text, re.S | re.M)
    if literal:
        keys |= set(re.findall(r"'([a-z_]+)'\s*:", literal.group(1)))
    keys |= set(re.findall(r"evidence\['([a-z_]+)'\]\s*=", text))
    return keys


class StatusSchemaDriftTest(unittest.TestCase):
    def test_evidence_is_closed_so_drift_matters(self):
        self.assertIs(EVIDENCE.get("additionalProperties"), False)

    def test_registry_evidence_keys_are_declared(self):
        declared = set(EVIDENCE["properties"])
        for name, evidence in registry_evidence():
            self.assertEqual(set(), set(evidence) - declared, f"{name}: undeclared evidence keys")

    def test_publisher_evidence_keys_are_declared(self):
        declared = set(EVIDENCE["properties"])
        for path in WORKFLOWS:
            if "evidence" not in path.read_text(encoding="utf-8"):
                continue
            keys = workflow_evidence_keys(path.read_text(encoding="utf-8"))
            if path.name == "publish-project-status.yml":
                self.assertTrue({"ci", "commit", "workflow"} <= keys, f"extraction failed: {keys}")
            self.assertEqual(set(), keys - declared, f"{path.name}: undeclared evidence keys")

    def test_registry_values_match_declared_patterns(self):
        props = EVIDENCE["properties"]
        for name, evidence in registry_evidence():
            for key, value in evidence.items():
                spec = props[key]
                if isinstance(value, str) and "pattern" in spec:
                    self.assertRegex(value, spec["pattern"], f"{name}.evidence.{key}")
                if "enum" in spec:
                    self.assertIn(value, spec["enum"], f"{name}.evidence.{key}")

    def test_example_matches_schema_when_jsonschema_available(self):
        try:
            import jsonschema
        except ImportError:
            return  # optional extra check; the assertions above always run
        example = json.loads((ROOT / "templates/portfolio/status.example.json").read_text(encoding="utf-8"))
        jsonschema.validate(example, SCHEMA)
        for _, evidence in registry_evidence():
            jsonschema.validate(evidence, EVIDENCE)


if __name__ == "__main__":
    unittest.main()
