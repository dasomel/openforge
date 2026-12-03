"""Tests for the axiom work (#210): A1 definition contradictions, A2 data-axiom rules, A3 derived provenance, A4 remedies, A5 alignments.

Expected values come from the requirements or are derived by hand (see the comments), never from running the code under test.
"""
import json
import re
import unittest

from test_ontology import ONTOLOGY, ROOT
from test_ontology_graph import GraphWorkspace
import ontology_common as common  # noqa: E402  (test_ontology put the scripts on sys.path)


def edge(source, target, etype, impact="medium"):
    return {"source": source, "target": target, "type": etype, "impact": impact, "scope": "test"}


class AxiomTests(unittest.TestCase):
    def ws(self):
        return GraphWorkspace(self)

    def keys(self, result, bucket="new"):
        return sorted(v["key"] for v in result[bucket])

    def set_edges(self, ws, edges):
        """Replace the edges; the ownership pairs go too, so `ownership-edge-gap` does not drown the axiom findings."""
        ws.edit_json("portfolio/relationships.json", lambda d: d.update(relationships=edges))
        ws.edit_json("portfolio/capability-ownership.json", lambda d: d.update(capabilities=[]))
        ws.edit_json("ontology/known-issues.json", lambda d: d.update(issues=[]))  # their baselined gaps would be stale now

    def set_relation(self, ws, rid, **fields):
        def edit(d):
            next(r for r in d["relations"] if r["id"] == rid).update(fields)
        ws.edit_json("ontology/relations.json", edit)

    # --- A1 ------------------------------------------------------------------------
    def test_symmetric_and_asymmetric_fails_validator_and_stops_graph_check(self):  # AC-A1
        ws = self.ws()
        self.set_relation(ws, "shared-contract", asymmetric=True)
        code, result = ws.run_json()
        self.assertEqual(code, 1)
        self.assertIn("ontology-inconsistent:shared-contract:symmetric+asymmetric", self.keys(result))
        # An edge that would break an axiom must not be reported: the graph check stops before the data checks.
        self.set_edges(ws, [edge("cka-lab", "cka-lab", "consumes")])
        code, graph = ws.graph_json()
        self.assertEqual(code, 1)
        self.assertEqual(graph["stopped"], "ontology-inconsistent")
        self.assertEqual(list(graph["rules"]), ["ontology-inconsistent"])
        self.assertEqual(ws.graph("--impact", "cka-lab").returncode, 2)

    def test_each_definition_contradiction_is_reported(self):
        cases = {
            "symmetric-impact": ("consumes", dict(symmetric=True, propagates_impact="reverse", inverse="consumes")),
            "inverse-not-mutual": ("consumes", dict(inverse="standardizes")),  # standardizes names standardized-by, not consumes
            "self-inverse+asymmetric": ("shared-contract", dict(symmetric=False, asymmetric=True)),
        }
        for what, (rid, fields) in cases.items():
            with self.subTest(what):
                ws = self.ws()
                self.set_relation(ws, rid, **fields)
                code, result = ws.run_json()
                self.assertEqual(code, 1)
                self.assertIn(f"ontology-inconsistent:{rid}:{what}", self.keys(result))

    def test_symmetric_relation_must_be_its_own_inverse(self):
        ws = self.ws()
        self.set_relation(ws, "shared-contract", inverse="consumes")
        code, result = ws.run_json()
        self.assertEqual(code, 1)
        self.assertIn("ontology-inconsistent:shared-contract:symmetric-inverse", self.keys(result))

    def test_symmetric_self_inverse_asymmetric_is_reported_once(self):
        ws = self.ws()
        self.set_relation(ws, "shared-contract", asymmetric=True)  # symmetric and self-inverse already
        code, result = ws.run_json()
        mine = [k for k in self.keys(result) if k.startswith("ontology-inconsistent:shared-contract:")]
        self.assertEqual(code, 1)
        self.assertEqual(mine, ["ontology-inconsistent:shared-contract:symmetric+asymmetric"])

    def test_self_inverse_without_symmetric_is_a_warning_not_a_failure(self):
        ws = self.ws()
        self.set_relation(ws, "standardizes", inverse="standardizes", asymmetric=False)
        code, result = ws.run_json()
        self.assertEqual(code, 0, result)
        self.assertEqual([(w["rule"], w["subject"], w["remedy"]) for w in result["warnings"]], [("self-inverse-not-symmetric", "standardizes", "fix-ontology")])

    def test_ontology_inconsistent_cannot_be_baselined(self):
        ws = self.ws()
        self.set_relation(ws, "shared-contract", asymmetric=True)
        entry = {"id": "ontology-inconsistent:shared-contract:symmetric+asymmetric", "rule": "ontology-inconsistent", "subject": "shared-contract:symmetric+asymmetric",
                 "owner": "dasomel", "reason": "test", "review_by": "2027-03-04"}
        ws.edit_json("ontology/known-issues.json", lambda d: d["issues"].append(entry))
        code, result = ws.run_json()
        self.assertEqual(code, 1)
        self.assertIn("baseline-key:" + entry["id"], self.keys(result))

    def test_current_relations_are_consistent_and_axioms_are_grounded(self):
        relations = {r["id"]: r for r in json.loads((ONTOLOGY / "relations.json").read_text())["relations"]}
        # Every type is irreflexive; asymmetric where the reverse edge would contradict the meaning (scope text of the 23 edges, docs D28).
        self.assertTrue(all(r["irreflexive"] for r in relations.values()))
        self.assertEqual({k for k, r in relations.items() if r["asymmetric"]},
                         {"consumes", "provides", "standardizes", "reference-implementation", "depends-on", "implements"})
        proc = self.ws().run("--format", "json")
        self.assertEqual(json.loads(proc.stdout)["warnings"], [])

    # --- A2 ------------------------------------------------------------------------
    def test_self_loop_asymmetric_pair_and_transitive_cycle_each_fire(self):  # AC-A2
        ws = self.ws()
        self.set_edges(ws, [
            edge("cka-lab", "cka-lab", "standardizes"),  # self-loop
            edge("openforge", "narwhal", "standardizes"), edge("narwhal", "openforge", "standardizes"),  # asymmetric pair
            edge("kairos", "beluga", "depends-on"), edge("beluga", "ldapium", "depends-on"), edge("ldapium", "kairos", "depends-on"),  # 3-cycle
        ])
        code, result = ws.graph_json()
        self.assertEqual(code, 1)
        # Hand-derived: one finding per group. The 2-node pair is not also a cycle (standardizes is not transitive anyway),
        # and the self-loop is not a cycle (D26).
        self.assertEqual(self.keys(result), [
            "axiom-asymmetry:standardizes:narwhal<->openforge",
            "axiom-self-loop:standardizes:cka-lab",
            "axiom-transitive-cycle:depends-on:beluga,kairos,ldapium",
        ])
        self.assertEqual(self.keys(ws.graph_json()[1]), self.keys(result))

    def test_transitive_asymmetric_pair_is_one_finding_not_two(self):
        ws = self.ws()
        self.set_edges(ws, [edge("kairos", "beluga", "consumes"), edge("beluga", "kairos", "consumes")])
        _, result = ws.graph_json()
        self.assertEqual(self.keys(result), ["axiom-asymmetry:consumes:beluga<->kairos"])

    def test_transitive_two_cycle_fires_when_the_type_is_not_asymmetric(self):
        ws = self.ws()
        self.set_relation(ws, "consumes", asymmetric=False)
        self.set_edges(ws, [edge("kairos", "beluga", "consumes"), edge("beluga", "kairos", "consumes")])
        _, result = ws.graph_json()
        self.assertEqual(self.keys(result), ["axiom-transitive-cycle:consumes:beluga,kairos"])

    def test_cycles_do_not_cross_types_and_non_cycles_are_clean(self):
        ws = self.ws()
        # consumes A->B, provides B->C, consumes C->A is not a cycle of one type; a chain is not a cycle either.
        self.set_edges(ws, [edge("kairos", "beluga", "consumes"), edge("beluga", "ldapium", "provides"), edge("ldapium", "kairos", "consumes"),
                            edge("narwhal", "kairos", "consumes"), edge("kairos", "openforge", "consumes")])
        code, result = ws.graph_json()
        self.assertEqual((code, self.keys(result)), (0, []))

    def test_axiom_findings_can_be_baselined(self):
        ws = self.ws()
        self.set_edges(ws, [edge("cka-lab", "cka-lab", "standardizes")])
        ws.edit_json("ontology/known-issues.json", lambda d: d.update(issues=[
            {"id": "axiom-self-loop:standardizes:cka-lab", "rule": "axiom-self-loop", "subject": "standardizes:cka-lab", "owner": "dasomel",
             "reason": "test", "review_by": "2027-03-04", "tracking": "https://github.com/dasomel/openforge/issues/210"}]))
        code, result = ws.graph_json()
        self.assertEqual((code, self.keys(result, "baselined")), (0, ["axiom-self-loop:standardizes:cka-lab"]))
        _, validated = ws.run_json()
        self.assertEqual([e for e in validated["stale"] if e["id"].startswith("axiom-")], [])  # the validator ignores graph-rule entries (D19)

    def test_current_data_has_no_axiom_violation_and_no_axiom_baseline(self):  # AC-A6
        # Hand-checked against relationships.json: no self-loop; no type has both A->B and B->A; consumes edges
        # kubemetal/narwhal->kube-ready-box, narwhal->nfs-quota-agent/ldapium, clusterdeck->narwhal, dasomel-github-io->openforge form no cycle;
        # provides edges kube-ready-box/nfs-quota-agent/ldapium->narwhal/kubemetal form no cycle.
        code, result = self.ws().graph_json()
        self.assertEqual(code, 0)
        self.assertFalse([r for r in result["rules"] if r.startswith("axiom-")])
        issues = json.loads((ONTOLOGY / "known-issues.json").read_text())["issues"]
        self.assertFalse([i for i in issues if i["rule"].startswith("axiom-")])

    # --- A3 ------------------------------------------------------------------------
    def test_derived_edges_carry_via_and_premises_and_asserted_wins(self):  # AC-A3
        ws = self.ws()
        self.set_edges(ws, [
            edge("kairos", "beluga", "consumes", "low"),    # derives beluga provides kairos
            edge("beluga", "kairos", "provides", "high"),   # asserted: suppresses the derived edge above, and derives kairos consumes beluga (also asserted)
            edge("cka-lab", "ldapium", "shared-contract"),  # derives ldapium shared-contract cka-lab
            edge("openforge", "narwhal", "standardizes", "low"),
            edge("openforge", "narwhal", "standardizes", "high"),  # same fact twice: one derived edge, both premises, strongest impact
        ])
        code, result = ws.graph_json()
        self.assertEqual(code, 0, result)
        # Candidates: provides(beluga->kairos) -> consumes(kairos->beluga) asserted, suppressed; consumes(kairos->beluga) -> provides(beluga->kairos) asserted, suppressed.
        self.assertEqual(result["summary"]["derived_suppressed"], 2)
        self.assertEqual(result["inverse_edges"], [
            {"source": "ldapium", "target": "cka-lab", "type": "shared-contract", "derived": True, "via": "shared-contract",
             "premises": ["cka-lab->ldapium:shared-contract"], "impact": "medium"},
            {"source": "narwhal", "target": "openforge", "type": "standardized-by", "derived": True, "via": "standardizes",
             "premises": ["openforge->narwhal:standardizes"], "impact": "high"},
        ])
        self.assertEqual(result["summary"]["inverse_edges"], 2)

    def test_current_registry_suppresses_eight_derived_edges(self):
        # 6 consumes + 4 provides edges; the 4 provides and 4 of the 6 consumes edges have their inverse asserted
        # (kubemetal/narwhal<->kube-ready-box, narwhal<->nfs-quota-agent, narwhal<->ldapium) -> 8 suppressed.
        # clusterdeck->narwhal and dasomel-github-io->openforge consumes, 10 standardizes, 1 reference-implementation, 2 shared-contract -> 15 derived.
        _, result = self.ws().graph_json()
        self.assertEqual((result["summary"]["derived_suppressed"], result["summary"]["inverse_edges"]), (8, 15))
        self.assertTrue(all(e["derived"] and e["premises"] and e["via"] for e in result["inverse_edges"]))

    def test_impact_marks_derived_hops(self):
        ws = self.ws()
        # narwhal -> clusterdeck follows `clusterdeck consumes narwhal` backwards; nothing asserts `narwhal provides clusterdeck`: derived.
        code, result = ws.graph_json("--impact", "narwhal")
        hops = {r["project"]: [h["derived"] for h in r["path"]] for r in result["affected"]}
        self.assertEqual(hops["clusterdeck"], [True])
        self.assertEqual(hops["openforge"], [False])  # reference-implementation is followed in its stored direction
        # kube-ready-box -> narwhal: provides is asserted in that direction, so the reverse reading of `narwhal consumes` is not derived.
        _, result = ws.graph_json("--impact", "kube-ready-box")
        row = next(r for r in result["affected"] if r["project"] == "narwhal")
        self.assertEqual([h["derived"] for h in row["path"]], [False])
        self.assertIn("*", ws.graph("--impact", "narwhal").stdout)

    # --- A4 ------------------------------------------------------------------------
    def test_every_rule_in_the_scripts_has_a_remedy(self):  # AC-A4
        raised = set()
        for name in ("validate_ontology.py", "check_graph.py"):
            raised |= set(re.findall(r'Violation\(\s*"([a-z-]+)"', (ONTOLOGY / "scripts" / name).read_text()))
        self.assertIn("axiom-asymmetry", raised)
        self.assertEqual(sorted(raised - set(common.REMEDIES)), [])
        self.assertEqual(sorted(set(common.REMEDIES) - raised), [])
        for rule, (remedy, hint) in common.REMEDIES.items():
            self.assertIn(remedy, ("fix-data", "fix-ontology", "either"), rule)
            self.assertTrue(hint, rule)

    def test_findings_and_text_output_show_the_remedy(self):
        ws = self.ws()
        self.set_edges(ws, [edge("cka-lab", "cka-lab", "standardizes")])
        _, result = ws.graph_json()
        self.assertEqual([(v["rule"], v["remedy"]) for v in result["new"]], [("axiom-self-loop", "fix-data")])
        self.assertTrue(all(v["hint"] for v in result["new"]))
        self.assertIn("remedy: fix-data", ws.graph().stdout)

    def test_graph_output_is_deterministic(self):
        ws = self.ws()
        self.assertEqual(ws.graph("--format", "json").stdout, ws.graph("--format", "json").stdout)

    # --- A5 ------------------------------------------------------------------------
    def concept(self, d, cid="Project"):
        return next(c for c in d["concepts"] if c["id"] == cid)

    def test_bad_alignment_fails(self):  # AC-A5
        good = {"vocabulary": "doap", "term_iri": "http://usefulinc.com/ns/doap#Project", "match": "close", "note": "n"}
        bad = {"match": dict(good, match="same"), "iri": dict(good, term_iri="not an iri"), "ftp": dict(good, term_iri="ftp://x.org/a"),
               "missing note": {k: v for k, v in good.items() if k != "note"}, "extra field": dict(good, weight=1)}
        for name, alignment in bad.items():
            with self.subTest(name):
                ws = self.ws()
                ws.edit_json("ontology/concepts.json", lambda d: self.concept(d).update(alignments=[alignment]))
                code, result = ws.run_json()
                self.assertEqual(code, 1)
                self.assertTrue(any(v["rule"] == "schema" and "alignments" in v["key"] for v in result["new"]), result["new"])
        ws = self.ws()
        ws.edit_json("ontology/concepts.json", lambda d: self.concept(d).update(alignments=[good]))
        self.assertEqual(ws.run().returncode, 0)

    def test_every_alignment_is_defensible_and_proposed(self):
        concepts = json.loads((ONTOLOGY / "concepts.json").read_text())["concepts"]
        found = {c["id"]: [(a["vocabulary"], a["term_iri"], a["match"]) for a in c["alignments"]] for c in concepts if "alignments" in c}
        self.assertEqual(found, {
            "Project": [("doap", "http://usefulinc.com/ns/doap#Project", "close"), ("schema.org", "https://schema.org/SoftwareSourceCode", "related")],
            "Maintainer": [("foaf", "http://xmlns.com/foaf/0.1/Agent", "broader"), ("prov-o", "http://www.w3.org/ns/prov#Agent", "broader")],
            "Decision": [("prov-o", "http://www.w3.org/ns/prov#Entity", "broader")],
            "LegacyEvidence": [("prov-o", "http://www.w3.org/ns/prov#Entity", "broader")],
            "SecurityFinding": [("prov-o", "http://www.w3.org/ns/prov#Entity", "broader")],
            "Standard": [("dcterms", "http://purl.org/dc/terms/Standard", "close")],
        })
        for c in concepts:
            self.assertEqual(c["certification"]["status"], "proposed", c["id"])

    def test_schemas_use_only_supported_keywords(self):
        for name in ("concepts", "relations"):
            schema = json.loads((ONTOLOGY / f"schemas/{name}.schema.json").read_text())
            self.assertEqual(common.unsupported_keywords(schema), [])
            self.assertEqual(common.schema_definition_errors(schema), [])


if __name__ == "__main__":
    unittest.main()
