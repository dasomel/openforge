"""Tests for ontology/scripts/check_graph.py (Phase 2: AC-005, AC-006, AC-007, R6, R6', R7, R7', R5').

Expected values come from the requirements or are derived by hand from portfolio/relationships.json and
portfolio/capability-ownership.json (see the comments), never from running the script under test.
"""
import json
import subprocess
import sys
import tempfile
import shutil
import unittest
from pathlib import Path

from test_ontology import ONTOLOGY, ROOT, Workspace

SCRIPT = "ontology/scripts/check_graph.py"
GAP_KEYS = [
    "ownership-edge-gap:kube-ready-box->beluga",
    "ownership-edge-gap:kubemetal->siqoq",
    "ownership-edge-gap:ldapium->beluga",
    "ownership-edge-gap:narwhal->kubemetal",
]
ACTIVE = {"consumes", "provides", "reference-implementation", "shared-contract", "standardizes"}


class GraphWorkspace(Workspace):
    def graph(self, *args, source_root=None, script_dir=None):
        script = (script_dir or self.root / "ontology") / "scripts/check_graph.py"
        cmd = [sys.executable, str(script), "--source-root", str(source_root or self.root), *args]
        return subprocess.run(cmd, capture_output=True, text=True)

    def graph_json(self, *args, **kw):
        proc = self.graph("--format", "json", *args, **kw)
        return proc.returncode, json.loads(proc.stdout)

    def impact(self, project, *args):
        code, result = self.graph_json("--impact", project, *args)
        assert code == 0, result
        return [(r["project"], r["strength"], r["hops"], [h["type"] for h in r["path"]]) for r in result["affected"]]

    def only_edge(self, edge_type, source="cka-lab", target="kairos"):
        self.edit_json("portfolio/relationships.json", lambda d: d.update(
            relationships=[{"source": source, "target": target, "type": edge_type, "impact": "medium", "scope": "test"}]))


class GraphTests(unittest.TestCase):
    def ws(self):
        return GraphWorkspace(self)

    def keys(self, result, bucket="new"):
        return sorted(v["key"] for v in result[bucket])

    # --- current registry ---------------------------------------------------------
    def test_current_registry_passes_with_exact_gap_baseline(self):
        # Hand-derived. 18 owner->consumer pairs (9 + 1 + 0 + 2 + 2 + 2 + 2). Pairs with a dependency-implying edge:
        #   openforge->9 adopters (standardizes), kube-ready-box->narwhal (provides), ldapium->narwhal (provides), nfs-quota-agent->narwhal (provides).
        # Gaps: kube-ready-box->beluga, ldapium->beluga, kubemetal->siqoq: no edge of any type.
        #       narwhal->kubemetal: only shared-contract, which does not imply dependency (D17).
        # kubemetal->beluga and nfs-quota-agent->beluga also lack an edge, but beluga declares 'unavailable'/'not-applicable' for them,
        # which the Phase 1 ownership-contradiction rule already reports (D18), so they are not reported twice.
        proc = subprocess.run([sys.executable, str(ONTOLOGY / "scripts/check_graph.py"), "--format", "json"], capture_output=True, text=True)
        result = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(self.keys(result, "baselined"), GAP_KEYS)
        self.assertEqual((result["new"], result["stale"], result["expired"]), ([], [], []))
        self.assertEqual(result["summary"]["ownership_pairs"], 18)
        self.assertEqual(result["summary"]["edges"], 23)
        info = result["informational"]
        self.assertEqual(info["isolated_projects"], ["cka-lab", "kairos"])
        self.assertEqual(info["ownership_pairs_reported_by_ownership_contradiction"], ["kubemetal->beluga", "nfs-quota-agent->beluga"])
        # Edges whose project pair is neither owner->consumer in capability-ownership.json.
        self.assertEqual(info["edges_without_ownership"], [
            "clusterdeck->narwhal:consumes", "dasomel-github-io->openforge:consumes", "kube-ready-box->kubemetal:provides",
            "kubemetal->kube-ready-box:consumes", "narwhal->beluga:shared-contract", "openforge->dasomel-github-io:standardizes"])

    def test_text_output_and_validator_ignores_graph_baseline_entries(self):
        proc = subprocess.run([sys.executable, str(ONTOLOGY / "scripts/check_graph.py")], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("ownership-edge-gap: new=0 baselined=4", proc.stdout)
        validator = subprocess.run([sys.executable, str(ONTOLOGY / "scripts/validate_ontology.py")], capture_output=True, text=True)
        self.assertEqual(validator.returncode, 0, validator.stdout)  # graph entries are not "stale" for the validator
        self.assertNotIn("ownership-edge-gap", validator.stdout)

    # --- R6: relation semantics -----------------------------------------------------
    def test_relations_cover_every_type_with_the_required_semantics(self):
        relations = json.loads((ONTOLOGY / "relations.json").read_text())["relations"]
        registry = json.loads((ROOT / "portfolio/relationships.json").read_text())["relationship_types"]
        self.assertEqual(sorted(r["id"] for r in relations), sorted(registry))
        self.assertEqual({r["id"] for r in relations if r["usage"] == "active"}, ACTIVE)
        self.assertEqual({r["id"] for r in relations if r["symmetric"]}, {"shared-contract"})
        for r in relations:
            self.assertEqual(r["certification"], {"status": "proposed", "by": None, "date": None, "note": None}, r["id"])
            self.assertTrue(r["direction"] and r["inverse"], r["id"])
            self.assertEqual((r["source_concepts"], r["target_concepts"]), (["Project"], ["Project"]), r["id"])

    def test_active_types_direction_and_inverse(self):
        # id -> (inverse label, impact reaches target when source changes, impact reaches source when target changes)
        expected = {
            "consumes": ("provides", False, True),  # a consumer is affected by its provider
            "provides": ("consumes", True, False),
            "standardizes": ("standardized-by", True, False),
            "reference-implementation": ("has-reference-implementation", True, False),
            "shared-contract": ("shared-contract", True, True),
        }
        self.assertEqual(set(expected), ACTIVE)
        for edge_type, (inverse, forward, backward) in expected.items():
            with self.subTest(edge_type):
                ws = self.ws()
                ws.only_edge(edge_type)
                _, result = ws.graph_json()
                self.assertEqual(result["inverse_edges"], [{"source": "kairos", "target": "cka-lab", "type": inverse, "derived": True, "via": edge_type,
                                                          "premises": [f"cka-lab->kairos:{edge_type}"], "impact": "medium"}])
                self.assertEqual([p for p, *_ in ws.impact("cka-lab")], ["kairos"] if forward else [])
                self.assertEqual([p for p, *_ in ws.impact("kairos")], ["cka-lab"] if backward else [])

    def test_reserved_types_direction(self):
        expected = {"depends-on": (False, True), "implements": (False, True), "security-impact": (True, False), "control-surface": (False, True)}
        self.assertEqual(set(expected) | ACTIVE, set(json.loads((ROOT / "portfolio/relationships.json").read_text())["relationship_types"]))
        for edge_type, (forward, backward) in expected.items():
            with self.subTest(edge_type):
                ws = self.ws()
                ws.only_edge(edge_type)
                self.assertEqual([p for p, *_ in ws.impact("cka-lab")], ["kairos"] if forward else [])
                self.assertEqual([p for p, *_ in ws.impact("kairos")], ["cka-lab"] if backward else [])

    def test_shared_contract_is_symmetric_on_the_real_registry(self):
        # relationships.json stores narwhal -> kubemetal (shared-contract) only; the reverse is derived, not stored.
        _, result = self.ws().graph_json()
        self.assertIn({"source": "kubemetal", "target": "narwhal", "type": "shared-contract", "derived": True, "via": "shared-contract",
                       "premises": ["narwhal->kubemetal:shared-contract"], "impact": "medium"}, result["inverse_edges"])
        row = next(r for r in self.ws().impact("kubemetal") if r[0] == "narwhal")
        self.assertEqual(row, ("narwhal", "medium", 1, ["shared-contract"]))

    # --- AC-005 / R7' / D21 / D22 -----------------------------------------------------
    # Hand derivation from portfolio/relationships.json. Impact flows: forward types (standardizes, provides, reference-implementation)
    # source->target, reverse types (consumes) target->source, shared-contract both ways. Transitive types: consumes, provides (and the
    # reserved depends-on). Non-transitive (shared-contract, standardizes, reference-implementation) may only be the LAST hop (D22).
    #
    # --impact narwhal. Flows out of narwhal:
    #   narwhal reference-implementation -> openforge (high, non-transitive)  => openforge, high, 1 hop; the path ends there, so
    #       openforge's `standardizes` edges (to 10 adopters) and `consumes` by dasomel-github-io are NOT followed.
    #   narwhal shared-contract kubemetal / beluga (medium, non-transitive)    => kubemetal, beluga: medium, 1 hop; they end there.
    #   clusterdeck consumes narwhal (low, transitive, reverse)               => clusterdeck: low, 1 hop; clusterdeck has no outgoing flow.
    #   kube-ready-box/nfs-quota-agent/ldapium `provides` narwhal and narwhal `consumes` them: impact flows INTO narwhal, not out.
    # Ranking: strength desc, hops asc, name. Result: 4 projects.
    NARWHAL_ALL = [
        ("openforge", "high", 1, ["reference-implementation"]),
        ("beluga", "medium", 1, ["shared-contract"]),
        ("kubemetal", "medium", 1, ["shared-contract"]),
        ("clusterdeck", "low", 1, ["consumes"]),
    ]

    def test_impact_of_narwhal_matches_the_hand_derivation(self):
        ws = self.ws()
        self.assertEqual(ws.impact("narwhal"), self.NARWHAL_ALL)
        _, result = ws.graph_json("--impact", "narwhal")
        by_project = {r["project"]: r["path"] for r in result["affected"]}
        self.assertEqual(by_project["clusterdeck"], [{"from": "narwhal", "to": "clusterdeck", "type": "consumes", "impact": "low", "derived": True}])
        for unreachable in ("cka-lab", "kairos", "narwhal", "siqoq", "kube-ready-box", "dasomel-github-io"):
            self.assertNotIn(unreachable, by_project)

    def test_impact_of_kubemetal_matches_the_hand_derivation(self):
        # Flows out of kubemetal: only `narwhal shared-contract kubemetal` (medium, both ways) gives kubemetal -> narwhal.
        # kubemetal consumes kube-ready-box (impact flows INTO kubemetal) and openforge standardizes kubemetal (INTO kubemetal).
        # narwhal is reached through a non-transitive edge, so the path ends there: openforge, beluga, clusterdeck are NOT reached.
        # Result: narwhal, medium, 1 hop. (The old output listed 10 projects, labelled `high` through low-edge chains.)
        self.assertEqual(self.ws().impact("kubemetal"), [("narwhal", "medium", 1, ["shared-contract"])])

    def test_impact_text_output_names_the_path(self):
        proc = self.ws().graph("--impact", "narwhal")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("narwhal -[reference-implementation:high]-> openforge", proc.stdout)
        self.assertNotIn("siqoq", proc.stdout)

    def set_edges(self, ws, *edges):
        ws.edit_json("portfolio/relationships.json", lambda d: d.update(
            relationships=[{"source": s, "target": t, "type": ty, "impact": i, "scope": "test"} for s, t, ty, i in edges]))

    def test_non_transitive_edge_cannot_be_followed_by_another_hop(self):
        ws = self.ws()
        # cka-lab standardizes kairos (non-transitive), kairos provides siqoq (transitive): the path would need a hop after standardizes.
        self.set_edges(ws, ("cka-lab", "kairos", "standardizes", "high"), ("kairos", "siqoq", "provides", "high"))
        self.assertEqual(ws.impact("cka-lab"), [("kairos", "high", 1, ["standardizes"])])
        # A non-transitive edge as the LAST hop is allowed: cka-lab provides kairos (T), kairos standardizes siqoq (NT, last), siqoq provides beluga (not reachable).
        self.set_edges(ws, ("cka-lab", "kairos", "provides", "high"), ("kairos", "siqoq", "standardizes", "high"), ("siqoq", "beluga", "provides", "high"))
        self.assertEqual(ws.impact("cka-lab"), [("kairos", "high", 1, ["provides"]), ("siqoq", "high", 2, ["provides", "standardizes"])])
        # Reached both ways: siqoq directly through a non-transitive edge and through a transitive chain, then onward to beluga.
        self.set_edges(ws, ("cka-lab", "siqoq", "standardizes", "high"), ("cka-lab", "kairos", "provides", "high"),
                       ("kairos", "siqoq", "provides", "high"), ("siqoq", "beluga", "provides", "high"))
        self.assertEqual(ws.impact("cka-lab"), [("kairos", "high", 1, ["provides"]), ("siqoq", "high", 1, ["standardizes"]), ("beluga", "high", 3, ["provides", "provides", "provides"])])

    def test_weakest_link_drives_strength_ranking_and_min_impact(self):
        ws = self.ws()
        # All `provides` (forward, transitive) so every path is allowed; strength is the minimum edge impact (D21).
        #   cka-lab -> kairos high            => kairos: high, 1
        #   cka-lab -> ldapium medium         => ldapium: medium, 1
        #   kairos -> siqoq low               => siqoq via high,low = min low: low, 2
        #   cka-lab -> beluga low (direct), ldapium -> beluga medium
        #                                     => beluga: direct is low/1 hop; via ldapium is min(medium, medium) = medium/2 hops.
        #                                        D22 picks the higher strength first: medium, 2 hops.
        # Ranking: strength desc, hops asc, name => kairos, ldapium, beluga, siqoq.
        self.set_edges(ws, ("cka-lab", "kairos", "provides", "high"), ("kairos", "siqoq", "provides", "low"),
                       ("cka-lab", "ldapium", "provides", "medium"), ("cka-lab", "beluga", "provides", "low"), ("ldapium", "beluga", "provides", "medium"))
        self.assertEqual(ws.impact("cka-lab"), [
            ("kairos", "high", 1, ["provides"]), ("ldapium", "medium", 1, ["provides"]),
            ("beluga", "medium", 2, ["provides", "provides"]), ("siqoq", "low", 2, ["provides", "provides"])])
        # --min-impact medium: a path containing the low edge is excluded (siqoq); beluga keeps its medium path.
        self.assertEqual([r[:3] for r in ws.impact("cka-lab", "--min-impact", "medium")], [("kairos", "high", 1), ("ldapium", "medium", 1), ("beluga", "medium", 2)])
        # --min-impact high: only the all-high path remains.
        self.assertEqual(ws.impact("cka-lab", "--min-impact", "high"), [("kairos", "high", 1, ["provides"])])

    def test_min_impact_filters_real_registry_paths(self):
        ws = self.ws()
        # narwhal: clusterdeck is reached only through a low edge, so it is dropped at medium; at high only openforge (high) remains.
        self.assertEqual(ws.impact("narwhal", "--min-impact", "medium"), self.NARWHAL_ALL[:3])
        self.assertEqual(ws.impact("narwhal", "--min-impact", "high"), self.NARWHAL_ALL[:1])
        self.assertEqual(ws.impact("narwhal", "--min-impact", "low"), self.NARWHAL_ALL)

    def test_impact_usage_errors_exit_2(self):
        ws = self.ws()
        self.assertEqual(ws.graph("--impact", "ghost").returncode, 2)
        self.assertEqual(ws.graph("--min-impact", "high").returncode, 2)

    # --- AC-006 ----------------------------------------------------------------------
    def add_edge(self, ws, **edge):
        base = {"source": "openforge", "target": "narwhal", "type": "standardizes", "impact": "low", "scope": "x"}
        ws.edit_json("portfolio/relationships.json", lambda d: d["relationships"].append({**base, **edge}))

    def test_undefined_edge_type_fails(self):
        ws = self.ws()
        self.add_edge(ws, type="bogus")
        code, result = ws.graph_json()
        self.assertEqual((code, self.keys(result)), (1, ["edge-type-undefined:openforge->narwhal:bogus"]))

    def test_unknown_endpoint_fails(self):
        ws = self.ws()
        self.add_edge(ws, target="ghost")
        code, result = ws.graph_json()
        self.assertEqual((code, self.keys(result)), (1, ["edge-endpoint-unknown:openforge->ghost:standardizes:ghost"]))

    def test_disallowed_endpoint_concept_fails(self):
        ws = self.ws()
        ws.edit_json("ontology/relations.json", lambda d: next(r for r in d["relations"] if r["id"] == "shared-contract").update(source_concepts=["Standard"]))
        code, result = ws.graph_json()
        self.assertEqual(code, 1)
        self.assertEqual(self.keys(result), ["edge-endpoint-concept:narwhal->beluga:shared-contract:source", "edge-endpoint-concept:narwhal->kubemetal:shared-contract:source"])

    def assert_impact_invalid(self, **edge):
        ws = self.ws()
        base = {"source": "openforge", "target": "narwhal", "type": "standardizes", "scope": "x"}
        ws.edit_json("portfolio/relationships.json", lambda d: d["relationships"].append({**base, **edge}))
        subject = "openforge-standardizes->narwhal"
        proc = ws.graph()
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn(f"edge-impact-invalid:{subject}", proc.stdout)
        code, result = ws.graph_json()
        self.assertEqual(code, 1)
        self.assertIn(f"edge-impact-invalid:{subject}", self.keys(result))
        self.assertTrue(all(e["impact"] in ("high", "medium", "low") for e in result["inverse_edges"]))
        self.assertEqual(ws.graph("--impact", "openforge").returncode, 0)

    def test_edge_with_missing_impact_is_reported(self):
        self.assert_impact_invalid()

    def test_edge_with_out_of_range_impact_is_reported(self):
        self.assert_impact_invalid(impact="critical")

    def test_invalid_relations_file_is_unusable_input(self):
        ws = self.ws()
        ws.edit_json("ontology/relations.json", lambda d: d["relations"][0].update(propagates_impact="sideways"))
        self.assertEqual(ws.graph().returncode, 2)

    # --- ownership gaps and baseline (R5') -------------------------------------------
    def test_without_baseline_exactly_the_gaps_are_new(self):
        ws = self.ws()
        ws.edit_json("ontology/known-issues.json", lambda d: d.update(issues=[]))
        code, result = ws.graph_json()
        self.assertEqual((code, self.keys(result)), (1, GAP_KEYS))
        messages = {v["key"]: v["message"] for v in result["new"]}
        self.assertIn("only shared-contract", messages["ownership-edge-gap:narwhal->kubemetal"])
        self.assertIn("no edge of any type", messages["ownership-edge-gap:kubemetal->siqoq"])

    def test_adding_a_dependency_edge_closes_a_gap_and_makes_its_entry_stale(self):
        ws = self.ws()
        self.add_edge(ws, source="siqoq", target="kubemetal", type="consumes")
        code, result = ws.graph_json()
        self.assertEqual(code, 1)
        self.assertEqual([e["id"] for e in result["stale"]], ["ownership-edge-gap:kubemetal->siqoq"])
        self.assertEqual(result["expired"], [])
        self.assertNotIn("ownership-edge-gap:kubemetal->siqoq", self.keys(result, "baselined"))

    def test_a_shared_contract_edge_alone_does_not_close_a_gap(self):
        ws = self.ws()
        self.add_edge(ws, source="kubemetal", target="siqoq", type="shared-contract")
        code, result = ws.graph_json()
        self.assertEqual((code, self.keys(result, "baselined")), (0, GAP_KEYS))

    def test_stale_baseline_entry_fails(self):
        ws = self.ws()
        entry = {"id": "ownership-edge-gap:openforge->narwhal", "rule": "ownership-edge-gap", "subject": "openforge->narwhal", "owner": "dasomel", "reason": "x", "review_by": "2027-03-04"}
        ws.edit_json("ontology/known-issues.json", lambda d: d["issues"].append(entry))
        code, result = ws.graph_json()
        self.assertEqual((code, [e["id"] for e in result["stale"]], result["expired"]), (1, ["ownership-edge-gap:openforge->narwhal"], []))

    def test_expired_baseline_entry_fails_while_it_reproduces(self):
        ws = self.ws()
        ws.edit_json("ontology/known-issues.json", lambda d: next(i for i in d["issues"] if i["id"] == GAP_KEYS[1]).update(review_by="2026-12-01"))
        code, result = ws.graph_json("--today", "2026-12-04")
        self.assertEqual((code, [e["key"] for e in result["expired"]], result["stale"]), (1, [GAP_KEYS[1]], []))
        code, result = ws.graph_json("--today", "2026-11-30")
        self.assertEqual((code, result["expired"]), (0, []))

    def test_expiring_entry_only_warns(self):
        code, result = self.ws().graph_json("--today", "2027-02-20")  # 12 days before review_by 2027-03-04
        self.assertEqual((code, len(result["expiring"])), (0, 4))

    # --- R9 / AC-007 / determinism ----------------------------------------------------
    def test_json_output_is_deterministic(self):
        ws = self.ws()
        for args in ([], ["--impact", "narwhal"]):
            first, second = ws.graph("--format", "json", *args), ws.graph("--format", "json", *args)
            self.assertEqual(first.stdout, second.stdout)
            self.assertEqual(first.stdout, json.dumps(json.loads(first.stdout), indent=2, sort_keys=True) + "\n")

    def test_standalone_copy_runs_with_source_root(self):
        registry = GraphWorkspace(self)  # registry copy (its own ontology copy is not used)
        standalone = Path(tempfile.mkdtemp(prefix="ontology-standalone-"))
        self.addCleanup(shutil.rmtree, standalone, True)
        shutil.copytree(ONTOLOGY, standalone / "ontology", ignore=shutil.ignore_patterns("__pycache__"))
        proc = registry.graph(source_root=registry.root, script_dir=standalone / "ontology")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = registry.graph("--impact", "narwhal", source_root=registry.root, script_dir=standalone / "ontology")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("openforge", proc.stdout)
        validator = registry.run(source_root=registry.root, script_dir=standalone / "ontology")
        self.assertEqual(validator.returncode, 0, validator.stdout)

    # --- parity (R3' for relations) ---------------------------------------------------
    def relations_parity(self, edit):
        ws = self.ws()
        ws.edit_json("ontology/relations.json", edit)
        code, result = ws.run_json()
        self.assertEqual(code, 1)
        return sorted(v["key"] for v in result["new"] if v["rule"] == "relations-parity")

    def test_relations_missing_a_vocabulary_term_fails(self):
        keys = self.relations_parity(lambda d: d.update(relations=[r for r in d["relations"] if r["id"] != "provides"]))
        self.assertEqual(keys, ["relations-parity:provides:missing-from-relations"])

    def test_relations_with_an_extra_type_fails(self):
        def edit(d):
            d["relations"].append({**d["relations"][0], "id": "bogus"})
        self.assertEqual(self.relations_parity(edit), ["relations-parity:bogus:missing-from-vocabulary"])

    def test_relations_usage_must_match_the_vocabulary(self):
        keys = self.relations_parity(lambda d: next(r for r in d["relations"] if r["id"] == "depends-on").update(usage="active"))
        self.assertEqual(keys, ["relations-parity:depends-on:usage"])


if __name__ == "__main__":
    unittest.main()
