"""Parity gate for the Rust ontology engine (#212, RR4): the Python scripts stay authoritative until PR-R2.

Every case runs both engines on the same workspace with the same `--today` and requires the same exit code and a
byte-identical stdout (JSON and text). The fixtures are the ones the Python ontology tests build (tests/test_ontology*.py),
so a rule that one engine implements differently shows up here, not in review.

Opt-in (a cargo build, about a minute): runs only with OPENFORGE_ONTOLOGY_PARITY=1, which the `rust-quality` CI job sets; otherwise
it is skipped so `python3 -m unittest discover -s tests` stays fast. With the variable set, a missing cargo is a failure, never a skip.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ontology import ONTOLOGY, ROOT, Workspace  # noqa: E402
from test_ontology_graph import GraphWorkspace  # noqa: E402

TODAY = "2026-12-04"
TARGET = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target"))
BINARY = TARGET / "debug" / "openforge"
IMPACT_PROJECTS = ("narwhal", "cka-lab")


def edge(source, target, etype, impact="medium"):
    return {"source": source, "target": target, "type": etype, "impact": impact, "scope": "test"}


class ParityCase(unittest.TestCase):
    """Builds the binary once per class and compares the two engines."""

    @classmethod
    def setUpClass(cls):
        if os.environ.get("OPENFORGE_ONTOLOGY_PARITY") != "1":
            raise unittest.SkipTest("opt-in: set OPENFORGE_ONTOLOGY_PARITY=1 to run the Rust ontology parity gate (cargo build, ~1 min)")
        if not shutil.which("cargo"):
            raise AssertionError("OPENFORGE_ONTOLOGY_PARITY=1 but cargo is not on PATH: the parity gate cannot run")
        build = subprocess.run(["cargo", "build", "-q", "--bin", "openforge"], cwd=ROOT, capture_output=True, text=True)
        if build.returncode != 0:
            raise AssertionError(f"cargo build failed:\n{build.stderr}")

    def ws(self):
        return GraphWorkspace(self)

    # --- running both engines ------------------------------------------------------------
    def rust(self, *args):
        return subprocess.run([str(BINARY), "ontology", *args], capture_output=True, text=True, cwd=ROOT)

    def python(self, script, *args):
        return subprocess.run([sys.executable, str(ONTOLOGY / "scripts" / script), *args], capture_output=True, text=True)

    def same(self, label, py, rs):
        # Two engines that both crash would "agree" on an empty stdout; the Python side must have answered.
        self.assertNotIn("Traceback", py.stderr, f"{label}: the Python engine crashed")
        if py.returncode != 2:
            self.assertTrue(py.stdout.strip(), f"{label}: the Python engine printed nothing")
        self.assertEqual(rs.returncode, py.returncode, f"{label}: exit code\nrust stderr: {rs.stderr}\npython stderr: {py.stderr}")
        self.assertEqual(rs.stdout, py.stdout, f"{label}: stdout differs")

    def compare(self, ws, *, today=TODAY, source_root=None, script_dir=None, impact=IMPACT_PROJECTS, fmts=("json", "text")):
        """validate, graph (both formats) and the impact query (JSON) on one workspace."""
        root = str(source_root or ws.root)
        rs_common = ["--source-root", root, "--today", today]
        py_common = ["--today", today]
        if script_dir:
            rs_common += ["--ontology-dir", str(script_dir)]
        for fmt in fmts:
            py_validate = ws.run("--format", fmt, *py_common, source_root=source_root, script_dir=script_dir)
            self.same(f"validate --format {fmt}", py_validate, self.rust("validate", *rs_common, "--format", fmt))
            py_graph = ws.graph("--format", fmt, *py_common, source_root=source_root, script_dir=script_dir)
            self.same(f"graph --format {fmt}", py_graph, self.rust("graph", *rs_common, "--format", fmt))
        for project in impact:
            py_impact = ws.graph("--impact", project, "--format", "json", *py_common, source_root=source_root, script_dir=script_dir)
            self.same(f"impact {project}", py_impact, self.rust("impact", project, *rs_common, "--format", "json"))

    def edit(self, ws, rel, fn):
        ws.edit_json(rel, fn)

    def relation(self, ws, rid, **fields):
        self.edit(ws, "ontology/relations.json", lambda d: next(r for r in d["relations"] if r["id"] == rid).update(fields))

    def set_edges(self, ws, edges, clear_ownership=True):
        self.edit(ws, "portfolio/relationships.json", lambda d: d.update(relationships=edges))
        if clear_ownership:  # the baselined gaps would drown the finding under test
            self.edit(ws, "portfolio/capability-ownership.json", lambda d: d.update(capabilities=[]))
            self.edit(ws, "ontology/known-issues.json", lambda d: d.update(issues=[]))

    def run_cases(self, cases, **kw):
        for name, build in cases.items():
            with self.subTest(name):
                ws = self.ws()
                build(ws)
                self.compare(ws, **kw)


class RealDataParity(ParityCase):
    """AC-R1 (a): the repository's own ontology and registry."""

    def test_real_registry_defaults_and_dates(self):
        py = self.python("validate_ontology.py", "--format", "json", "--today", TODAY)
        self.same("validate real", py, self.rust("validate", "--source-root", str(ROOT), "--today", TODAY, "--format", "json"))
        self.assertEqual(py.returncode, 0, py.stdout)
        py = self.python("check_graph.py", "--format", "json", "--today", TODAY)
        self.same("graph real", py, self.rust("graph", "--source-root", str(ROOT), "--today", TODAY, "--format", "json"))
        self.assertEqual(py.returncode, 0, py.stdout)

    def test_real_registry_text_and_system_date(self):
        # No --today: both engines use the system date, so only the shape can be compared when the day rolls over mid-run.
        for script, sub in (("validate_ontology.py", "validate"), ("check_graph.py", "graph")):
            with self.subTest(sub):
                py = self.python(script)
                rs = self.rust(sub, "--source-root", str(ROOT))
                self.assertEqual((rs.returncode, rs.stdout.splitlines()[1:]), (py.returncode, py.stdout.splitlines()[1:]))

    def test_expiry_window_boundaries(self):
        ws = self.ws()
        for today in ("2027-02-17", "2027-02-18", "2027-02-20", "2027-03-04", "2027-03-05", "2026-11-30"):
            with self.subTest(today):
                self.compare(ws, today=today, impact=())

    def test_impact_sets(self):
        ws = self.ws()
        for project in ("narwhal", "kubemetal", "openforge", "clusterdeck", "kube-ready-box", "kairos"):
            for level in (None, "low", "medium", "high"):
                with self.subTest((project, level)):
                    extra = ["--min-impact", level] if level else []
                    for fmt in ("json", "text"):
                        py = self.python("check_graph.py", "--impact", project, "--format", fmt, *extra)
                        self.same(f"impact {project}", py, self.rust("impact", project, "--source-root", str(ROOT), "--format", fmt, *extra))
                        self.assertEqual(py.returncode, 0, py.stderr)

    def test_usage_errors_exit_2_in_both(self):
        py = self.python("check_graph.py", "--impact", "ghost")
        self.same("unknown project", py, self.rust("impact", "ghost", "--source-root", str(ROOT)))
        self.assertEqual(py.returncode, 2)
        py = self.python("validate_ontology.py", "--today", "04/12/2026")
        self.assertEqual((self.rust("validate", "--source-root", str(ROOT), "--today", "04/12/2026").returncode, py.returncode), (2, 2))
        py = self.python("check_graph.py", "--today", "2026-13-01")
        self.assertEqual((self.rust("graph", "--source-root", str(ROOT), "--today", "2026-13-01").returncode, py.returncode), (2, 2))
        self.assertEqual(self.rust("impact", "narwhal", "--min-impact", "critical").returncode, 2)


class ValidatorParity(ParityCase):
    """AC-R1 (b): negative fixtures of tests/test_ontology.py."""

    def test_registry_value_and_reference_negatives(self):
        def milestone_project(ws):
            self.edit(ws, "portfolio/milestones.json", lambda d: d["milestones"][1]["projects"].update(narwhal="half-adopted"))

        def milestone_status(ws):
            self.edit(ws, "portfolio/milestones.json", lambda d: d["milestones"][0].update(status="design-adopted"))

        def owners(ws):
            def edit(d):
                d["capabilities"][0]["owner"] = "ghost-owner"
                d["capabilities"][0]["consumers"].append("ghost-consumer")
            self.edit(ws, "portfolio/capability-ownership.json", edit)

        def standard_and_archetype(ws):
            self.edit(ws, "portfolio/projects.json", lambda d: d["projects"][3]["status"]["capabilities"]["stream-iceberg"].update(standard="openforge/nonexistent"))
            yml = ws.path("templates/portfolio.example.yml")
            yml.write_text(yml.read_text().replace("archetype: Admin Console", "archetype: Bogus Archetype", 1))

        def missing_source(ws):
            ws.path("templates/portfolio.example.yml").unlink()

        self.run_cases({
            "unknown domain": lambda ws: self.edit(ws, "portfolio/projects.json", lambda d: d["projects"][0]["domains"].append("unknown-domain")),
            "dangling project and unknown type": lambda ws: self.edit(ws, "portfolio/relationships.json", lambda d: d["relationships"].append(
                {"source": "openforge", "target": "ghost", "type": "bogus-type", "impact": "low", "scope": "x"})),
            "capability owner and consumer": owners,
            "unknown standard and archetype": standard_and_archetype,
            "milestone project status": milestone_project,
            "milestone level status": milestone_status,
            "missing source": missing_source,
        })

    def test_parity_drift(self):
        def drift(ws):
            self.edit(ws, "portfolio/relationships.json", lambda d: d["relationship_types"].append("new-type"))
            self.edit(ws, "portfolio/milestones.json", lambda d: d["allowed_statuses"].remove("blocked"))
            audit = ws.path("templates/scripts/audit-portfolio.py")
            audit.write_text(audit.read_text().replace('    "Admin Console",\n', "", 1))

        def usage(ws):
            def edit(d):
                for term in d["terms"]:
                    if term["id"] == "consumes":
                        term["usage"] = "reserved"
                    if term["id"] == "implements":
                        term["usage"] = "active"
            self.edit(ws, "ontology/vocabularies/relationship-type.json", edit)

        def relations_missing(ws):
            self.edit(ws, "ontology/relations.json", lambda d: d.update(relations=[r for r in d["relations"] if r["id"] != "provides"]))

        def relations_extra(ws):
            self.edit(ws, "ontology/relations.json", lambda d: d["relations"].append({**d["relations"][0], "id": "bogus"}))

        self.run_cases({
            "drift in both directions": drift,
            "project status enum": lambda ws: self.edit(ws, "portfolio/status.schema.json", lambda d: d["properties"]["development"]["properties"]["status"]["enum"].append("paused")),
            "relationship usage": usage,
            "relations missing a term": relations_missing,
            "relations with an extra type": relations_extra,
            "relations usage vs vocabulary": lambda ws: self.relation(ws, "depends-on", usage="active"),
        })

    def test_decisions(self):
        def ko_twin(ws):
            adr = ws.path("docs/adr")
            (adr / "0099-only-korean-ko.md").write_text("x")
            (adr / "0098-has-english.md").write_text("x")
            (adr / "0098-has-english-ko.md").write_text("x")
            self.edit(ws, "portfolio/relationships.json", lambda d: d["standards"].extend([
                {"id": "adr-0099-only-korean", "source": "openforge", "affected_projects": []},
                {"id": "adr-0098-has-english", "source": "openforge", "affected_projects": []}]))

        self.run_cases({
            "ko twin is not a decision": ko_twin,
            "downstream decision": lambda ws: self.edit(ws, "portfolio/relationships.json", lambda d: d["standards"].append(
                {"id": "adr-0001-anything", "source": "narwhal", "affected_projects": []})),
            "malformed decision id": lambda ws: self.edit(ws, "portfolio/relationships.json", lambda d: d["standards"].append(
                {"id": "not-an-adr", "source": "openforge", "affected_projects": []})),
        })

    def test_baseline(self):
        entry = {"id": "unknown-term:ghost:domain=zzz", "rule": "unknown-term", "subject": "ghost:domain=zzz", "owner": "dasomel",
                 "reason": "test", "review_by": "2027-03-04"}
        first = "ownership-contradiction:beluga->kubemetal:unavailable"

        def expire(d):
            next(i for i in d["issues"] if i["id"] == first)["review_by"] = "2026-12-01"

        cases = {
            "stale entry": lambda ws: self.edit(ws, "ontology/known-issues.json", lambda d: d["issues"].append(entry)),
            "expired entry": lambda ws: self.edit(ws, "ontology/known-issues.json", expire),
            "no baseline": lambda ws: self.edit(ws, "ontology/known-issues.json", lambda d: d.update(issues=[])),
            "id must equal rule:subject": lambda ws: self.edit(ws, "ontology/known-issues.json", lambda d: d["issues"][0].update(id="made-up-id")),
            "duplicate entry": lambda ws: self.edit(ws, "ontology/known-issues.json", lambda d: d["issues"].append(dict(d["issues"][0]))),
            "bad review_by date": lambda ws: self.edit(ws, "ontology/known-issues.json", lambda d: d["issues"][0].update(review_by="2027-13-40")),
        }
        self.run_cases(cases)
        self.run_cases({"expired entry, later today": cases["expired entry"]}, today="2027-03-05")

    def test_certification(self):
        def certified(ws):
            self.edit(ws, "ontology/concepts.json", lambda d: d["concepts"][0]["certification"].update(status="certified"))

        def attributed(ws):
            certified(ws)
            self.edit(ws, "ontology/concepts.json", lambda d: d["concepts"][0]["certification"].update(by="dasomel", date="2026-12-04"))

        self.run_cases({"certified without attribution": certified, "certified with attribution": attributed})

    def test_malformed_ontology(self):
        concepts = "ontology/schemas/concepts.schema.json"
        self.run_cases({
            "unknown vocabulary in mapping": lambda ws: self.edit(ws, "ontology/concepts.json", lambda d: d["concepts"][0]["mappings"][0].update(vocabulary="ghost-vocab")),
            "unknown extends": lambda ws: self.edit(ws, "ontology/vocabularies/domain.json", lambda d: d.update(extends="ghost-vocab")),
            "unsupported schema keyword": lambda ws: self.edit(ws, concepts, lambda d: d.update(minimum=1)),
            "object additionalProperties": lambda ws: self.edit(ws, concepts, lambda d: d.update(additionalProperties={"type": "string"})),
            "unknown schema type": lambda ws: self.edit(ws, concepts, lambda d: d["properties"]["version"].update(type="integer")),
            "type mismatch": lambda ws: self.edit(ws, "ontology/concepts.json", lambda d: d["concepts"][0].update(synonyms="x", label=3)),
            "const mismatch": lambda ws: self.edit(ws, "ontology/concepts.json", lambda d: d.update(version="v0")),
            "id pattern": lambda ws: self.edit(ws, "ontology/vocabularies/domain.json", lambda d: d.update(concept="not a concept")),
            "missing required": lambda ws: self.edit(ws, "ontology/concepts.json", lambda d: d["concepts"][0].pop("definition")),
            "bad enum": lambda ws: self.edit(ws, "ontology/concepts.json", lambda d: d["concepts"][0]["certification"].update(status="approved")),
            "bad date": lambda ws: self.edit(ws, "ontology/known-issues.json", lambda d: d["issues"][0].update(review_by="2027-13-40")),
            "extra property": lambda ws: self.edit(ws, "ontology/known-issues.json", lambda d: d["issues"][0].update(extra=1)),
            "unreadable file": lambda ws: ws.path("ontology/known-issues.json").unlink(),
            "dangling concept refs": lambda ws: self.edit(ws, "ontology/concepts.json", lambda d: d["concepts"][0]["related"].append("Ghost")),
            "duplicate term": lambda ws: self.edit(ws, "ontology/vocabularies/domain.json", lambda d: d["terms"].append(dict(d["terms"][0]))),
            "unknown term ref": lambda ws: self.edit(ws, "ontology/vocabularies/domain.json", lambda d: d["terms"][0]["related"].append("ghost-term")),
            "vocabulary extends lacks base term": lambda ws: self.edit(ws, "ontology/vocabularies/domain.json", lambda d: d.update(extends="relationship-type")),
            "unmapped source": lambda ws: self.edit(ws, "ontology/concepts.json", lambda d: [c["mappings"].clear() for c in d["concepts"] if c["id"] == "Decision"]),
            "unresolved mapping path": lambda ws: self.edit(ws, "ontology/concepts.json", lambda d: d["concepts"][0]["mappings"][0].update(path="$.nothing[*].here")),
        })

    def test_source_may_not_escape(self):
        for source in ("../outside.json", "/etc/hosts"):
            with self.subTest(source):
                ws = self.ws()
                self.edit(ws, "ontology/concepts.json", lambda d: d["concepts"][0]["mappings"][0].update(source=source))
                self.compare(ws)

    def test_ontology_dir_apart_from_source_root(self):  # AC-007
        ws = self.ws()
        lonely = Path(tempfile.mkdtemp(prefix="ontology-alone-"))
        self.addCleanup(shutil.rmtree, lonely, True)
        shutil.copytree(ws.path("ontology"), lonely / "ontology")
        shutil.rmtree(ws.root / "ontology")
        self.compare(ws, source_root=ws.root, script_dir=lonely / "ontology")

    def test_alignments(self):
        good = {"vocabulary": "doap", "term_iri": "http://usefulinc.com/ns/doap#Project", "match": "close", "note": "n"}
        bad = {"match": dict(good, match="same"), "iri": dict(good, term_iri="not an iri"), "ftp": dict(good, term_iri="ftp://x.org/a"),
               "missing note": {k: v for k, v in good.items() if k != "note"}, "extra field": dict(good, weight=1), "good": good}

        def build(alignment):
            return lambda ws: self.edit(ws, "ontology/concepts.json", lambda d: next(c for c in d["concepts"] if c["id"] == "Project").update(alignments=[alignment]))

        self.run_cases({name: build(a) for name, a in bad.items()})


class GraphParity(ParityCase):
    """AC-R1 (b): negative fixtures of tests/test_ontology_graph.py and tests/test_ontology_axioms.py."""

    def test_every_edge_type_alone(self):
        types = json.loads((ROOT / "portfolio/relationships.json").read_text())["relationship_types"]
        for etype in types:
            with self.subTest(etype):
                ws = self.ws()
                self.edit(ws, "portfolio/relationships.json", lambda d: d.update(relationships=[edge("cka-lab", "kairos", etype)]))
                self.compare(ws, impact=("cka-lab", "kairos"))

    def test_impact_path_rules(self):
        cases = {
            "non-transitive edge ends the path": [("cka-lab", "kairos", "standardizes", "high"), ("kairos", "siqoq", "provides", "high")],
            "non-transitive last hop": [("cka-lab", "kairos", "provides", "high"), ("kairos", "siqoq", "standardizes", "high"), ("siqoq", "beluga", "provides", "high")],
            "reached both ways": [("cka-lab", "siqoq", "standardizes", "high"), ("cka-lab", "kairos", "provides", "high"),
                                  ("kairos", "siqoq", "provides", "high"), ("siqoq", "beluga", "provides", "high")],
            "weakest link": [("cka-lab", "kairos", "provides", "high"), ("kairos", "siqoq", "provides", "low"), ("cka-lab", "ldapium", "provides", "medium"),
                             ("cka-lab", "beluga", "provides", "low"), ("ldapium", "beluga", "provides", "medium")],
        }
        for name, edges in cases.items():
            with self.subTest(name):
                ws = self.ws()
                self.edit(ws, "portfolio/relationships.json", lambda d: d.update(relationships=[edge(s, t, ty, i) for s, t, ty, i in edges]))
                self.compare(ws, impact=("cka-lab", "kairos", "ldapium", "siqoq"))
                for level in ("low", "medium", "high"):
                    py = ws.graph("--impact", "cka-lab", "--min-impact", level, "--format", "json")
                    self.same(f"min-impact {level}", py, self.rust("impact", "cka-lab", "--min-impact", level, "--source-root", str(ws.root), "--format", "json"))

    def test_edge_findings(self):
        def add(**kw):
            base = {"source": "openforge", "target": "narwhal", "type": "standardizes", "impact": "low", "scope": "x"}
            return lambda ws: self.edit(ws, "portfolio/relationships.json", lambda d: d["relationships"].append({**base, **kw}))

        def missing_impact(ws):
            self.edit(ws, "portfolio/relationships.json", lambda d: d["relationships"].append(
                {"source": "openforge", "target": "narwhal", "type": "standardizes", "scope": "x"}))

        self.run_cases({
            "undefined edge type": add(type="bogus"),
            "unknown endpoint": add(target="ghost"),
            "unknown source and target": add(source="ghost-a", target="ghost-b"),
            "disallowed endpoint concept": lambda ws: self.relation(ws, "shared-contract", source_concepts=["Standard"]),
            "missing impact": missing_impact,
            "out-of-range impact": add(impact="critical"),
            "non-string impact": add(impact=3),
        })

    def test_unusable_graph_inputs(self):
        self.run_cases({
            "invalid relations file": lambda ws: self.edit(ws, "ontology/relations.json", lambda d: d["relations"][0].update(propagates_impact="sideways")),
            "missing registry file": lambda ws: ws.path("portfolio/relationships.json").unlink(),
            "relations schema keyword": lambda ws: self.edit(ws, "ontology/schemas/relations.schema.json", lambda d: d.update(minimum=1)),
        })

    def test_ownership_gaps_and_baseline(self):
        gap = "ownership-edge-gap:kubemetal->siqoq"
        entry = {"id": "ownership-edge-gap:openforge->narwhal", "rule": "ownership-edge-gap", "subject": "openforge->narwhal", "owner": "dasomel",
                 "reason": "x", "review_by": "2027-03-04"}

        def expire(d):
            next(i for i in d["issues"] if i["id"] == gap)["review_by"] = "2026-12-01"

        def add_edge(**kw):
            base = {"source": "openforge", "target": "narwhal", "type": "standardizes", "impact": "low", "scope": "x"}
            return lambda ws: self.edit(ws, "portfolio/relationships.json", lambda d: d["relationships"].append({**base, **kw}))

        self.run_cases({
            "without baseline": lambda ws: self.edit(ws, "ontology/known-issues.json", lambda d: d.update(issues=[])),
            "closing edge makes the entry stale": add_edge(source="siqoq", target="kubemetal", type="consumes"),
            "shared-contract does not close a gap": add_edge(source="kubemetal", target="siqoq", type="shared-contract"),
            "stale entry": lambda ws: self.edit(ws, "ontology/known-issues.json", lambda d: d["issues"].append(entry)),
            "expired entry": lambda ws: self.edit(ws, "ontology/known-issues.json", expire),
        })
        self.run_cases({"expired entry, before review": lambda ws: self.edit(ws, "ontology/known-issues.json", expire)}, today="2026-11-30")
        self.run_cases({"expiring entries": lambda ws: None}, today="2027-02-20")

    def test_definition_contradictions_stop_the_graph(self):
        cases = {
            "symmetric and asymmetric": lambda ws: self.relation(ws, "shared-contract", asymmetric=True),
            "symmetric impact": lambda ws: self.relation(ws, "consumes", symmetric=True, propagates_impact="reverse", inverse="consumes"),
            "inverse not mutual": lambda ws: self.relation(ws, "consumes", inverse="standardizes"),
            "self-inverse and asymmetric": lambda ws: self.relation(ws, "shared-contract", symmetric=False, asymmetric=True),
            "symmetric inverse": lambda ws: self.relation(ws, "shared-contract", inverse="consumes"),
            "self-inverse without symmetric warns": lambda ws: self.relation(ws, "standardizes", inverse="standardizes", asymmetric=False),
        }
        self.run_cases(cases)

        def stopped(ws):
            self.relation(ws, "shared-contract", asymmetric=True)
            self.set_edges(ws, [edge("cka-lab", "cka-lab", "consumes")])
        self.run_cases({"stopped before the data checks": stopped})

        def baselined_inconsistent(ws):
            self.relation(ws, "shared-contract", asymmetric=True)
            entry = {"id": "ontology-inconsistent:shared-contract:symmetric+asymmetric", "rule": "ontology-inconsistent",
                     "subject": "shared-contract:symmetric+asymmetric", "owner": "dasomel", "reason": "test", "review_by": "2027-03-04"}
            self.edit(ws, "ontology/known-issues.json", lambda d: d["issues"].append(entry))
        self.run_cases({"ontology-inconsistent cannot be baselined": baselined_inconsistent})

    def test_data_axioms(self):
        def axiom_baselined(ws):
            self.set_edges(ws, [edge("cka-lab", "cka-lab", "standardizes")])
            self.edit(ws, "ontology/known-issues.json", lambda d: d.update(issues=[
                {"id": "axiom-self-loop:standardizes:cka-lab", "rule": "axiom-self-loop", "subject": "standardizes:cka-lab", "owner": "dasomel",
                 "reason": "test", "review_by": "2027-03-04", "tracking": "https://github.com/dasomel/openforge/issues/210"}]))

        def two_cycle(ws):
            self.relation(ws, "consumes", asymmetric=False)
            self.set_edges(ws, [edge("kairos", "beluga", "consumes"), edge("beluga", "kairos", "consumes")])

        self.run_cases({
            "self-loop, asymmetric pair, 3-cycle": lambda ws: self.set_edges(ws, [
                edge("cka-lab", "cka-lab", "standardizes"),
                edge("openforge", "narwhal", "standardizes"), edge("narwhal", "openforge", "standardizes"),
                edge("kairos", "beluga", "depends-on"), edge("beluga", "ldapium", "depends-on"), edge("ldapium", "kairos", "depends-on")]),
            "transitive asymmetric pair is one finding": lambda ws: self.set_edges(ws, [edge("kairos", "beluga", "consumes"), edge("beluga", "kairos", "consumes")]),
            "transitive 2-cycle when not asymmetric": two_cycle,
            "cycles do not cross types": lambda ws: self.set_edges(ws, [
                edge("kairos", "beluga", "consumes"), edge("beluga", "ldapium", "provides"), edge("ldapium", "kairos", "consumes"),
                edge("narwhal", "kairos", "consumes"), edge("kairos", "openforge", "consumes")]),
            "axiom finding can be baselined": axiom_baselined,
            "derived provenance and asserted wins": lambda ws: self.set_edges(ws, [
                edge("kairos", "beluga", "consumes", "low"), edge("beluga", "kairos", "provides", "high"),
                edge("cka-lab", "ldapium", "shared-contract"),
                edge("openforge", "narwhal", "standardizes", "low"), edge("openforge", "narwhal", "standardizes", "high")]),
        }, impact=("cka-lab", "kairos", "beluga", "openforge"))


if __name__ == "__main__":
    unittest.main()
