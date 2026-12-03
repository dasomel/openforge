"""Tests for ontology/scripts/validate_ontology.py (Phase 1: AC-001..AC-004, AC-007, AC-012-adjacent).

Expected values come from the requirements or are derived by hand from the registry files
(for example the five baseline keys below), never from running the validator.
"""
import ast
import datetime as dt
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ONTOLOGY = ROOT / "ontology"
sys.path.insert(0, str(ONTOLOGY / "scripts"))
import ontology_common as common  # noqa: E402

# Hand-derived from portfolio/projects.json (beluga status.proposed_relationships) and
# portfolio/capability-ownership.json (beluga is a consumer of kubemetal's and nfs-quota-agent's capabilities).
BASELINE_KEYS = [
    "ownership-contradiction:beluga->kubemetal:unavailable",
    "ownership-contradiction:beluga->nfs-quota-agent:not-applicable",
    "vocabulary-leak:beluga->kubemetal:unavailable",
    "vocabulary-leak:beluga->narwhal:peer",
    "vocabulary-leak:beluga->nfs-quota-agent:not-applicable",
]
REGISTRY_PATHS = ["portfolio", "docs/adr", "templates/portfolio.example.yml", "templates/scripts/audit-portfolio.py"]


class Workspace:
    """Temp copy of the ontology plus the registry data it reads (layout of the repo root)."""

    def __init__(self, test):
        self.root = Path(tempfile.mkdtemp(prefix="ontology-test-"))
        test.addCleanup(shutil.rmtree, self.root, True)
        shutil.copytree(ONTOLOGY, self.root / "ontology", ignore=shutil.ignore_patterns("__pycache__"))
        for rel in REGISTRY_PATHS:
            src, dst = ROOT / rel, self.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst) if src.is_dir() else shutil.copy(src, dst)

    def path(self, rel):
        return self.root / rel

    def edit_json(self, rel, fn):
        p = self.path(rel)
        doc = json.loads(p.read_text())
        fn(doc)
        p.write_text(json.dumps(doc, indent=2))

    def run(self, *args, source_root=None, script_dir=None):
        script = (script_dir or self.root / "ontology") / "scripts/validate_ontology.py"
        cmd = [sys.executable, str(script), "--source-root", str(source_root or self.root), *args]
        return subprocess.run(cmd, capture_output=True, text=True)

    def run_json(self, *args, **kw):
        proc = self.run("--format", "json", *args, **kw)
        return proc.returncode, json.loads(proc.stdout)


class ValidatorTests(unittest.TestCase):
    def ws(self):
        return Workspace(self)

    def keys(self, result, bucket="new"):
        return sorted(v["key"] for v in result[bucket])

    # --- AC-001 -----------------------------------------------------------------
    def test_current_registry_passes_with_exact_baseline(self):
        proc = subprocess.run([sys.executable, str(ONTOLOGY / "scripts/validate_ontology.py"), "--format", "json"], capture_output=True, text=True)
        result = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(self.keys(result, "baselined"), BASELINE_KEYS)
        self.assertEqual(result["new"], [])
        self.assertEqual(result["rules"], {"ownership-contradiction": {"new": 0, "baselined": 2}, "vocabulary-leak": {"new": 0, "baselined": 3}})

    def test_text_output_prints_counts_per_rule(self):
        proc = subprocess.run([sys.executable, str(ONTOLOGY / "scripts/validate_ontology.py")], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("vocabulary-leak: new=0 baselined=3", proc.stdout)
        self.assertIn("ownership-contradiction: new=0 baselined=2", proc.stdout)

    def test_without_baseline_exactly_the_known_violations_are_new(self):
        ws = self.ws()
        ws.edit_json("ontology/known-issues.json", lambda d: d.update(issues=[]))
        code, result = ws.run_json()
        self.assertEqual(code, 1)
        self.assertEqual(self.keys(result), BASELINE_KEYS)

    def test_inventory_sizes_follow_the_requirements(self):
        _, result = self.ws().run_json()
        self.assertEqual(result["summary"]["concepts"], 20)  # R2 initial concept list
        domain = json.loads((ONTOLOGY / "vocabularies/domain.json").read_text())
        self.assertEqual(len(domain["terms"]), 39)  # R3: all 39 current domains

    # --- R11 --------------------------------------------------------------------
    def test_everything_is_proposed_and_unattributed(self):
        docs = [json.loads((ONTOLOGY / "concepts.json").read_text())["concepts"]]
        docs += [json.loads(p.read_text())["terms"] for p in (ONTOLOGY / "vocabularies").glob("*.json")]
        for items in docs:
            for item in items:
                self.assertEqual(item["certification"]["status"], "proposed", item["id"])
                self.assertIsNone(item["certification"]["by"], item["id"])

    def test_counts_by_certification_and_certified_needs_attribution(self):
        ws = self.ws()
        ws.edit_json("ontology/concepts.json", lambda d: d["concepts"][0]["certification"].update(status="certified"))
        code, result = ws.run_json()
        self.assertEqual(code, 1)
        self.assertEqual([v["rule"] for v in result["new"]], ["certification"])
        ws.edit_json("ontology/concepts.json", lambda d: d["concepts"][0]["certification"].update(by="dasomel", date="2026-12-04"))
        code, result = ws.run_json()
        self.assertEqual(code, 0)
        self.assertEqual(result["summary"]["certification"]["concepts"], {"certified": 1, "proposed": 19})

    # --- AC-002 / R4 --------------------------------------------------------------
    def test_unknown_domain_names_file_path_and_term(self):
        ws = self.ws()
        ws.edit_json("portfolio/projects.json", lambda d: d["projects"][0]["domains"].append("unknown-domain"))
        proc = ws.run()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("portfolio/projects.json:$.projects[0].domains[5]", proc.stdout)
        self.assertIn("'unknown-domain'", proc.stdout)

    def test_dangling_project_and_unknown_relationship_type_are_new_violations(self):
        ws = self.ws()
        ws.edit_json("portfolio/relationships.json", lambda d: d["relationships"].append(
            {"source": "openforge", "target": "ghost", "type": "bogus-type", "impact": "low", "scope": "x"}))
        _, result = ws.run_json()
        self.assertEqual(self.keys(result), ["dangling-project:openforge->ghost:ghost", "unknown-term:openforge->ghost:relationship-type=bogus-type"])

    def test_capability_owner_and_consumer_must_be_projects(self):
        ws = self.ws()
        def edit(d):
            d["capabilities"][0]["owner"] = "ghost-owner"
            d["capabilities"][0]["consumers"].append("ghost-consumer")
        ws.edit_json("portfolio/capability-ownership.json", edit)
        _, result = ws.run_json()
        self.assertEqual(self.keys(result), ["dangling-project:portfolio-engineering-governance:ghost-consumer", "dangling-project:portfolio-engineering-governance:ghost-owner"])

    def test_unknown_capability_standard_and_design_archetype(self):
        ws = self.ws()
        ws.edit_json("portfolio/projects.json", lambda d: d["projects"][3]["status"]["capabilities"]["stream-iceberg"].update(standard="openforge/nonexistent"))
        yml = ws.path("templates/portfolio.example.yml")
        yml.write_text(yml.read_text().replace("archetype: Admin Console", "archetype: Bogus Archetype", 1))
        _, result = ws.run_json()
        new = self.keys(result)
        self.assertIn("unknown-term:beluga.stream-iceberg:standard=openforge/nonexistent", new)
        self.assertTrue(any(k.endswith("design-archetype=Bogus Archetype") for k in new), new)

    # --- AC-004 / D5' ---------------------------------------------------------------
    def test_design_adopted_is_valid_per_project_but_registry_is_untouched(self):
        milestones = json.loads((ROOT / "portfolio/milestones.json").read_text())
        self.assertNotIn("design-adopted", milestones["allowed_statuses"])  # D5': no registry change
        self.assertEqual(milestones["milestones"][1]["projects"]["narwhal"], "design-adopted")
        _, result = self.ws().run_json()
        self.assertFalse([v for v in result["new"] + result["baselined"] if "milestone" in v["key"]])

    def test_unknown_per_project_milestone_status_fails(self):
        ws = self.ws()
        ws.edit_json("portfolio/milestones.json", lambda d: d["milestones"][1]["projects"].update(narwhal="half-adopted"))
        _, result = ws.run_json()
        self.assertEqual(self.keys(result), ["unknown-term:agent-execution-security-rollout.narwhal:milestone-project-status=half-adopted"])

    def test_milestone_level_status_may_not_use_design_adopted(self):
        ws = self.ws()
        ws.edit_json("portfolio/milestones.json", lambda d: d["milestones"][0].update(status="design-adopted"))
        _, result = ws.run_json()
        self.assertEqual(self.keys(result), ["unknown-term:portfolio-adoption-m2:milestone-status=design-adopted"])

    # --- R3' parity ---------------------------------------------------------------
    def test_parity_drift_is_an_error_in_both_directions(self):
        ws = self.ws()
        ws.edit_json("portfolio/relationships.json", lambda d: d["relationship_types"].append("new-type"))
        ws.edit_json("portfolio/milestones.json", lambda d: d["allowed_statuses"].remove("blocked"))
        audit = ws.path("templates/scripts/audit-portfolio.py")
        audit.write_text(audit.read_text().replace('    "Admin Console",\n', "", 1))
        _, result = ws.run_json()
        self.assertEqual(self.keys(result), sorted([
            "vocab-parity:relationship-type:new-type:missing-from-ontology",
            "vocab-parity:milestone-status:blocked:missing-from-registry",
            "vocab-parity:design-archetype:Admin Console:missing-from-registry",
        ]))

    def test_project_status_must_match_status_schema_enum(self):
        ws = self.ws()
        ws.edit_json("portfolio/status.schema.json", lambda d: d["properties"]["development"]["properties"]["status"]["enum"].append("paused"))
        _, result = ws.run_json()
        self.assertEqual(self.keys(result), ["vocab-parity:project-status:paused:missing-from-ontology"])

    def test_relationship_type_usage_must_match_registry(self):
        ws = self.ws()
        def edit(d):  # consumes is used by 7 edges; implements is unused in relationships.json
            for term in d["terms"]:
                if term["id"] == "consumes": term["usage"] = "reserved"
                if term["id"] == "implements": term["usage"] = "active"
        ws.edit_json("ontology/vocabularies/relationship-type.json", edit)
        _, result = ws.run_json()
        # Phase 2: relations.json must also agree with the vocabulary, so the same edit shows up as relations-parity too.
        self.assertEqual(self.keys(result), ["relations-parity:consumes:usage", "relations-parity:implements:usage",
                                             "usage-mismatch:relationship-type:consumes", "usage-mismatch:relationship-type:implements"])

    # --- R8' -----------------------------------------------------------------------
    def test_adr_ko_twin_is_not_a_decision(self):
        ws = self.ws()
        adr = ws.path("docs/adr")
        (adr / "0099-only-korean-ko.md").write_text("x")
        (adr / "0098-has-english.md").write_text("x")
        (adr / "0098-has-english-ko.md").write_text("x")
        def edit(d):
            d["standards"] += [{"id": "adr-0099-only-korean", "source": "openforge", "affected_projects": []},
                               {"id": "adr-0098-has-english", "source": "openforge", "affected_projects": []}]
        ws.edit_json("portfolio/relationships.json", edit)
        _, result = ws.run_json()
        self.assertEqual(self.keys(result), ["decision-unresolved:openforge:ADR-0099"])
        # 15 existing English ADRs + 0098; READMEs and every -ko file are excluded.
        self.assertEqual(result["summary"]["decisions"]["openforge_adrs"], 16)
        self.assertEqual(result["summary"]["decisions"]["resolved"], 2)  # adr-0013 and adr-0098

    def test_downstream_decisions_are_namespaced_and_not_verified_locally(self):
        ws = self.ws()
        ws.edit_json("portfolio/relationships.json", lambda d: d["standards"].append({"id": "adr-0001-anything", "source": "narwhal", "affected_projects": []}))
        code, result = ws.run_json()
        self.assertEqual(code, 0)
        self.assertEqual(result["summary"]["decisions"]["unverified_external"], 1)

    # --- AC-003 / R5' ---------------------------------------------------------------
    def entry(self, **kw):
        base = {"id": "unknown-term:ghost:domain=zzz", "rule": "unknown-term", "subject": "ghost:domain=zzz", "owner": "dasomel",
                "reason": "test", "review_by": "2027-03-04"}
        return {**base, **kw}

    def test_stale_entry_fails_and_is_not_reported_as_expired(self):
        ws = self.ws()
        ws.edit_json("ontology/known-issues.json", lambda d: d["issues"].append(self.entry()))
        code, result = ws.run_json("--today", "2026-12-04")
        self.assertEqual(code, 1)
        self.assertEqual([e["id"] for e in result["stale"]], ["unknown-term:ghost:domain=zzz"])
        self.assertEqual(result["expired"], [])

    def test_expired_entry_fails_while_it_still_reproduces(self):
        ws = self.ws()
        def edit(d):
            next(i for i in d["issues"] if i["id"] == BASELINE_KEYS[0])["review_by"] = "2026-12-01"
        ws.edit_json("ontology/known-issues.json", edit)
        code, result = ws.run_json("--today", "2026-12-04")
        self.assertEqual(code, 1)
        self.assertEqual([e["key"] for e in result["expired"]], [BASELINE_KEYS[0]])
        self.assertEqual(result["stale"], [])
        self.assertEqual(result["new"], [])

    def test_today_is_injectable_and_warns_14_days_before_review_by(self):
        ws = self.ws()
        code, result = ws.run_json("--today", "2027-02-18")  # 14 days before 2027-03-04
        self.assertEqual((code, len(result["expiring"])), (0, 5))
        code, result = ws.run_json("--today", "2027-02-17")  # 15 days: no warning
        self.assertEqual((code, result["expiring"]), (0, []))
        code, result = ws.run_json("--today", "2027-03-04")  # the review_by day itself is still valid
        self.assertEqual((code, result["expired"]), (0, []))
        code, result = ws.run_json("--today", "2027-03-05")
        self.assertEqual((code, len(result["expired"])), (1, 5))

    def test_invalid_today_is_a_usage_error(self):
        self.assertEqual(self.ws().run("--today", "04/12/2026").returncode, 2)

    def test_baseline_id_must_equal_rule_and_subject(self):
        ws = self.ws()
        ws.edit_json("ontology/known-issues.json", lambda d: d["issues"][0].update(id="made-up-id"))
        _, result = ws.run_json()
        self.assertIn("baseline-key:made-up-id", self.keys(result))

    def test_baseline_pure_function(self):
        v = [common.Violation("r", "s", "m")]
        issues = [{"id": "r:s", "rule": "r", "subject": "s", "owner": "o", "review_by": "2026-12-10"}]
        out = common.apply_baseline(v, issues, dt.date(2026, 12, 4))
        self.assertEqual((out["new"], len(out["baselined"]), out["stale"], out["expired"], len(out["expiring"])), ([], 1, [], [], 1))

    # --- determinism / extraction ---------------------------------------------------
    def test_json_output_is_deterministic(self):
        ws = self.ws()
        first, second = ws.run("--format", "json").stdout, ws.run("--format", "json").stdout
        self.assertEqual(first, second)
        self.assertEqual(first.strip(), json.dumps(json.loads(first), indent=2, sort_keys=True))

    def test_ontology_alone_runs_with_source_root(self):  # AC-007
        ws = self.ws()
        lonely = Path(tempfile.mkdtemp(prefix="ontology-alone-"))
        self.addCleanup(shutil.rmtree, lonely, True)
        shutil.copytree(ws.path("ontology"), lonely / "ontology")
        registry = ws.root
        shutil.rmtree(registry / "ontology")
        proc = ws.run(source_root=registry, script_dir=lonely / "ontology")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse((lonely / "portfolio").exists())

    def test_missing_source_is_reported(self):
        ws = self.ws()
        ws.path("templates/portfolio.example.yml").unlink()
        _, result = ws.run_json()
        self.assertIn("mapping-source-missing:DesignArchetype:templates/portfolio.example.yml", self.keys(result))

    # --- malformed ontology: structured violations, never a traceback ----------------
    def assert_only_new(self, ws, expected):
        proc = ws.run("--format", "json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(self.keys(json.loads(proc.stdout)), expected)
        self.assertEqual(ws.run().returncode, 1)  # text mode reports it too

    def test_unknown_vocabulary_in_mapping_is_a_violation(self):
        ws = self.ws()
        ws.edit_json("ontology/concepts.json", lambda d: d["concepts"][0]["mappings"][0].update(vocabulary="ghost-vocab"))
        self.assert_only_new(ws, ["ontology-ref:Capability.mapping:ghost-vocab"])

    def test_unknown_extends_is_a_violation(self):
        ws = self.ws()
        ws.edit_json("ontology/vocabularies/domain.json", lambda d: d.update(extends="ghost-vocab"))
        self.assert_only_new(ws, ["ontology-ref:domain.extends:ghost-vocab"])

    def test_unsupported_schema_keyword_is_a_violation(self):
        ws = self.ws()
        ws.edit_json("ontology/schemas/concepts.schema.json", lambda d: d.update(minimum=1))
        self.assert_only_new(ws, ["schema:schemas/concepts.schema.json:$.minimum"])

    def test_object_form_additional_properties_is_rejected(self):
        ws = self.ws()
        ws.edit_json("ontology/schemas/concepts.schema.json", lambda d: d.update(additionalProperties={"type": "string"}))
        self.assert_only_new(ws, ["schema:schemas/concepts.schema.json:$.additionalProperties"])

    def test_unknown_schema_type_is_a_violation(self):
        ws = self.ws()
        ws.edit_json("ontology/schemas/concepts.schema.json", lambda d: d["properties"]["version"].update(type="integer"))
        self.assert_only_new(ws, ["schema:schemas/concepts.schema.json:$.properties.version.type"])

    def test_mapping_source_may_not_escape_source_root(self):
        for source in ("../outside.json", "/etc/hosts"):
            ws = self.ws()
            ws.edit_json("ontology/concepts.json", lambda d: d["concepts"][0]["mappings"][0].update(source=source))
            self.assert_only_new(ws, [f"mapping-source-escape:Capability:{source}"])

    def test_scripts_import_only_stdlib_and_each_other(self):  # D1, D11
        siblings = {p.stem for p in (ONTOLOGY / "scripts").glob("*.py")}
        for script in (ONTOLOGY / "scripts").glob("*.py"):
            for node in ast.walk(ast.parse(script.read_text())):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) else []
                for name in names:
                    top = name.split(".")[0]
                    self.assertTrue(top in sys.stdlib_module_names or top in siblings, f"{script.name} imports {name}")


class SchemaTests(unittest.TestCase):
    def schema(self, name):
        return json.loads((ONTOLOGY / "schemas" / name).read_text())

    def test_schemas_use_only_keywords_the_validator_enforces(self):  # D11/D12 parity
        for path in (ONTOLOGY / "schemas").glob("*.schema.json"):
            self.assertEqual(common.unsupported_keywords(json.loads(path.read_text())), [], path.name)

    def test_certification_enum_is_the_requirement(self):  # R2
        for name in ("concepts.schema.json", "vocabulary.schema.json"):
            enum = self.schema(name)["$defs"]["certification"]["properties"]["status"]["enum"]
            self.assertEqual(sorted(enum), ["certified", "deprecated", "proposed"])

    def test_required_fields_are_enforced(self):
        schema = self.schema("concepts.schema.json")
        concept = json.loads((ONTOLOGY / "concepts.json").read_text())["concepts"][0]
        for field in ("id", "definition", "mappings", "certification"):
            doc = {"version": "openforge-ontology-concepts/v1", "concepts": [{k: v for k, v in concept.items() if k != field}]}
            errors = common.schema_errors(doc, schema)
            self.assertTrue(any(f"'{field}'" in m for _, m in errors), field)

    def test_enum_pattern_and_date_are_enforced(self):
        schema = self.schema("known-issues.schema.json")
        issue = {"id": "a:b", "rule": "a", "subject": "b", "owner": "o", "reason": "r", "review_by": "2027-13-40"}
        errors = common.schema_errors({"version": "openforge-ontology-known-issues/v1", "issues": [issue]}, schema)
        self.assertEqual([p for p, _ in errors], ["$.issues[0].review_by"])
        cert = {"status": "approved", "by": None}
        errors = common.schema_errors(cert, self.schema("concepts.schema.json")["$defs"]["certification"])
        self.assertEqual([p for p, _ in errors], ["$.status"])

    def test_additional_properties_are_rejected(self):
        issue = {"id": "a", "rule": "a", "subject": "b", "owner": "o", "reason": "r", "review_by": "2027-01-01", "extra": 1}
        errors = common.schema_errors({"version": "openforge-ontology-known-issues/v1", "issues": [issue]}, self.schema("known-issues.schema.json"))
        self.assertEqual(len(errors), 1)


class ResolverTests(unittest.TestCase):
    DOC = {"items": [{"id": "a", "tags": ["x", "y"], "sub": {"k1": "v1", "k2": "v2"}}, {"id": "b", "tags": []}]}

    def test_paths(self):
        values = lambda p: [h.value for h in common.resolve_json_path(self.DOC, p)[0]]
        self.assertEqual(values("$.items[*].id"), ["a", "b"])
        self.assertEqual(values("$.items[*].tags[*]"), ["x", "y"])
        self.assertEqual(values("$.items[*].sub.*"), ["v1", "v2"])
        self.assertEqual(values("$.items[*].sub.{keys}"), ["k1", "k2"])

    def test_missing_keys_are_counted_and_ctx_is_nearest_id(self):
        hits, missing = common.resolve_json_path(self.DOC, "$.items[*].sub.*")
        self.assertEqual(missing, 1)  # item b has no `sub`
        self.assertEqual([h.ctx for h in hits], ["a.k1", "a.k2"])


if __name__ == "__main__":
    unittest.main()
