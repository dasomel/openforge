"""Guard: every status/relationship/evidence vocabulary value defined in the schema, data or generator
must appear in both governance docs, so docs/portfolio-governance*.md cannot drift from the source of truth.
Values are read from the sources; nothing here restates them."""
import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = {
    "en": (ROOT / "docs" / "portfolio-governance.md", "## Schema and vocabulary reference"),
    "ko": (ROOT / "docs" / "portfolio-governance-ko.md", "## 스키마 및 어휘 레퍼런스"),
}


def reference_section(path, heading):
    """Only the reference section counts: a value mentioned elsewhere in prose must not mask a missing row."""
    text = path.read_text(encoding="utf-8")
    start = text.index(heading + "\n")
    end = text.find("\n## ", start + len(heading))
    return text[start:] if end == -1 else text[start:end]


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def vocabularies():
    schema = load("portfolio/status.schema.json")["properties"]
    relationships = load("portfolio/relationships.json")
    generator = (ROOT / "templates/scripts/generate-portfolio.py").read_text(encoding="utf-8")
    evidence = schema["evidence"]["properties"]
    verification = schema["capabilities"]["additionalProperties"]["properties"]["verification"]
    return {
        "development.status (schema)": schema["development"]["properties"]["status"]["enum"],
        "milestones allowed_statuses": load("portfolio/milestones.json")["allowed_statuses"],
        "capability status (schema)": schema["capabilities"]["additionalProperties"]["properties"]["status"]["enum"],
        "evidence ci (schema)": evidence["ci"]["enum"],
        "evidence security (schema)": evidence["security"]["enum"],
        "evidence runtime (schema)": evidence["runtime"]["enum"],
        "capability verification result (schema)": verification["additionalProperties"]["enum"],
        "capability verification keys (generator)": re.search(r"VERIFICATION_FIELDS = \(([^)]*)\)", generator).group(1).replace('"', "").replace(" ", "").split(","),
        "relationship_types": relationships["relationship_types"],
        "relationship_statuses": relationships["relationship_statuses"],
        "impact (generator)": sorted(ast.literal_eval(re.search(r"ALLOWED_IMPACT = (\{[^}]*\})", generator).group(1))),
        "freshness levels (generator)": sorted(set(re.findall(r'"level": "(\w+)"', generator))),
    }


class PortfolioVocabularyDocsTests(unittest.TestCase):
    def test_every_vocabulary_value_is_documented_in_both_languages(self):
        missing = []
        for lang, (path, heading) in DOCS.items():
            text = reference_section(path, heading)
            for name, values in vocabularies().items():
                self.assertTrue(values, f"{name}: no values found in source")
                for value in values:
                    if f"`{value}`" not in text:
                        missing.append(f"{path.name}: {name}: `{value}`")
        self.assertEqual([], missing)


if __name__ == "__main__":
    unittest.main()
