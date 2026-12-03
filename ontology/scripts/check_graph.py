#!/usr/bin/env python3
"""Check the typed portfolio relationship graph and answer impact queries (stdlib only, D11).

Builds the graph from portfolio/relationships.json edges plus capability-ownership owner->consumer pairs,
interprets edges with ontology/relations.json, and derives inverse edges instead of requiring them to be stored (D8).

First the relation definitions are checked for self-contradiction (`ontology-inconsistent`); if they fail, no data check runs (A1).
Checks: undefined edge type, unknown endpoint project, disallowed endpoint concept, missing/invalid impact, `ownership-edge-gap`,
and the axiom rules `axiom-self-loop`, `axiom-asymmetry`, `axiom-transitive-cycle` (A2).
Derived inverse/symmetric edges carry `derived`, `via` and `premises`; an asserted edge that says the same fact wins (A3).
Informational only: edges without an ownership counterpart, isolated projects.
`--impact <project>` lists the projects reachable through impact-propagating edges instead of checking.

Exit 0 = clean (or fully baselined) / query answered, 1 = failure, 2 = unusable input.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ontology_common import (
    GRAPH_RULES, ONTOLOGY_DIR, Violation, add_common_args, apply_baseline, load_json,
    parse_today, schema_definition_errors, schema_errors,
)
from validate_ontology import OWNERSHIP, PROJECTS, RELATIONSHIPS, check_ownership_contradictions, check_relation_axioms

IMPACT_RANK = {"low": 1, "medium": 2, "high": 3}
RANK_NAME = {rank: name for name, rank in IMPACT_RANK.items()}
PROJECT_CONCEPT = "Project"  # every endpoint listed in projects.json is a Project (concepts.json)


class Unusable(Exception):
    pass


def load_inputs(root: Path, ontology_dir: Path) -> dict:
    try:
        relations_doc = load_json(ontology_dir / "relations.json")
        schema = load_json(ontology_dir / "schemas/relations.schema.json")
        projects = [p["id"] for p in load_json(root / PROJECTS)["projects"]]
        edges = load_json(root / RELATIONSHIPS)["relationships"]
        capabilities = load_json(root / OWNERSHIP)["capabilities"]
        issues = load_json(ontology_dir / "known-issues.json")["issues"]
        availability = load_json(ontology_dir / "vocabularies/capability-availability.json")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Unusable(f"cannot read graph inputs: {exc}") from exc
    problems = schema_definition_errors(schema) or schema_errors(relations_doc, schema)
    if problems:
        raise Unusable("ontology/relations.json is invalid: " + "; ".join(f"{p} {m}" for p, m in problems))
    return {"relations": {r["id"]: r for r in relations_doc["relations"]}, "projects": projects, "edges": edges,
            "capabilities": capabilities, "issues": issues, "availability": availability}


def edge_label(edge: dict) -> str:
    return f"{edge.get('source')}->{edge.get('target')}:{edge.get('type')}"


def check_edges(data: dict, out: list[Violation]) -> list[dict]:
    """Return the edges that are fully valid; report the others (AC-006)."""
    projects, valid = set(data["projects"]), []
    for edge in data["edges"]:
        label, rel, ok = edge_label(edge), data["relations"].get(edge.get("type")), True
        if rel is None:
            out.append(Violation("edge-type-undefined", label, f"relationships.json edge {label}: type '{edge.get('type')}' is not defined in ontology/relations.json"))
            continue
        for side in ("source", "target"):
            if edge.get(side) not in projects:
                ok = False
                out.append(Violation("edge-endpoint-unknown", f"{label}:{edge.get(side)}", f"relationships.json edge {label}: {side} '{edge.get(side)}' is not in {PROJECTS}"))
            elif PROJECT_CONCEPT not in rel[f"{side}_concepts"]:
                ok = False
                out.append(Violation("edge-endpoint-concept", f"{label}:{side}", f"relationships.json edge {label}: {side} is a {PROJECT_CONCEPT} but '{edge['type']}' allows only {rel[f'{side}_concepts']}"))
        if edge.get("impact") not in IMPACT_RANK:
            ok = False
            out.append(Violation("edge-impact-invalid", f"{edge.get('source')}-{edge.get('type')}->{edge.get('target')}",
                                 f"relationships.json edge {label}: impact {edge.get('impact')!r} is missing or not one of {'|'.join(RANK_NAME[r] for r in sorted(RANK_NAME, reverse=True))}"))
        if ok:
            valid.append(edge)
    return valid


def derive_inverse_edges(valid: list[dict], relations: dict) -> tuple[list[dict], int]:
    """D8/D25: inverse edges come from relations.json `inverse`. Returns (derived edges, number suppressed).

    A derived edge names the relation type whose axiom fired (`via`) and the asserted edges it follows from (`premises`).
    A stored edge that already states the same fact wins (ADR-0002 of utopia: asserted beats derived): the derived edge is dropped and counted.
    Several premises for one derived edge keep the strongest impact, so the result does not depend on file order.
    """
    stored = {(e["source"], e["target"], e["type"]) for e in valid}
    derived: dict[tuple, dict] = {}
    suppressed: set[tuple] = set()
    for edge in valid:
        key = (edge["target"], edge["source"], relations[edge["type"]]["inverse"])
        if key in stored:
            suppressed.add(key)
            continue
        row = derived.setdefault(key, {"source": key[0], "target": key[1], "type": key[2], "derived": True, "via": edge["type"],
                                       "premises": [], "impact": edge["impact"]})
        row["premises"] = sorted({*row["premises"], edge_label(edge)})
        if IMPACT_RANK[edge["impact"]] > IMPACT_RANK[row["impact"]]:
            row["impact"] = edge["impact"]
    return [derived[k] for k in sorted(derived)], len(suppressed)


def check_axioms(valid: list[dict], relations: dict, out: list[Violation]) -> None:
    """A2 (D26): data against the declared axioms. Each group is reported once, in sorted order, over asserted edges only.

    A self-loop is reported by `axiom-self-loop` alone: the cycle search ignores it, and an asymmetric pair of two nodes is not
    reported again as a 2-cycle, so one fault is one finding.
    """
    by_type: dict[str, list[dict]] = {}
    for edge in valid:
        by_type.setdefault(edge["type"], []).append(edge)
    for etype in sorted(by_type):
        rel, edges = relations[etype], by_type[etype]
        pairs = {(e["source"], e["target"]) for e in edges}
        if rel.get("irreflexive"):
            for node in sorted({s for s, t in pairs if s == t}):
                out.append(Violation("axiom-self-loop", f"{etype}:{node}", f"relationships.json: {node} has a '{etype}' edge to itself but '{etype}' is irreflexive"))
        asymmetric_pairs = set()
        if rel.get("asymmetric"):
            asymmetric_pairs = {(s, t) for s, t in pairs if s < t and (t, s) in pairs}
            for a, b in sorted(asymmetric_pairs):
                out.append(Violation("axiom-asymmetry", f"{etype}:{a}<->{b}", f"relationships.json: both {a}->{b} and {b}->{a} exist as '{etype}' but '{etype}' is asymmetric"))
        if rel["transitive"]:
            graph: dict[str, list[str]] = {}
            for s, t in sorted(pairs):
                if s != t:
                    graph.setdefault(s, []).append(t)
            reach = {node: reachable(graph, node) for node in graph}
            seen: set[str] = set()
            for node in sorted(graph):  # a strongly connected group: every member reaches every other
                group = sorted(n for n in reach[node] if n in reach and node in reach[n]) if node in reach[node] else []
                if not group or node in seen:
                    continue
                seen.update(group)
                if len(group) == 2 and tuple(group) in asymmetric_pairs:
                    continue
                out.append(Violation("axiom-transitive-cycle", f"{etype}:{','.join(group)}",
                                     f"relationships.json: '{etype}' is transitive but {', '.join(group)} form a cycle of '{etype}' edges"))


def reachable(graph: dict[str, list[str]], start: str) -> set[str]:
    """Nodes reachable from `start` by one or more edges (depth-first, iterative)."""
    found: set[str] = set()
    stack = list(graph.get(start, []))
    while stack:
        node = stack.pop()
        if node not in found:
            found.add(node)
            stack.extend(graph.get(node, []))
    return found


def ownership_pairs(capabilities: list[dict]) -> dict[tuple[str, str], str]:
    return {(c["owner"], consumer): c["id"] for c in capabilities for consumer in c["consumers"]}


def check_ownership_gaps(data: dict, valid: list[dict], root: Path, out: list[Violation]) -> list[str]:
    """D17: an owner->consumer pair needs an edge, in either direction, whose type has implies_dependency.

    Pairs the Phase 1 `ownership-contradiction` rule already reports are skipped (D18, no double report) and returned.
    """
    relations = data["relations"]
    linked = {frozenset((e["source"], e["target"])) for e in valid if relations[e["type"]]["implies_dependency"]}
    contradictions: list[Violation] = []
    check_ownership_contradictions(root, {"capability-availability": data["availability"]}, contradictions)
    covered = {tuple(reversed(v.subject.split(":")[0].split("->"))) for v in contradictions}  # `consumer->owner` -> (owner, consumer)
    known = set(data["projects"])
    skipped = []
    for (owner, consumer), capability in sorted(ownership_pairs(data["capabilities"]).items()):
        if owner not in known or consumer not in known or frozenset((owner, consumer)) in linked:
            continue  # unknown ids are the validator's `dangling-project`
        if (owner, consumer) in covered:
            skipped.append(f"{owner}->{consumer}")
            continue
        types = sorted(e["type"] for e in valid if {e["source"], e["target"]} == {owner, consumer})
        seen = f"only {', '.join(types)} (does not imply dependency)" if types else "no edge of any type"
        out.append(Violation("ownership-edge-gap", f"{owner}->{consumer}",
                             f"{OWNERSHIP}: {consumer} is a consumer of {owner}'s capability {capability} but {RELATIONSHIPS} has {seen} between them"))
    return skipped


def informational(data: dict, valid: list[dict]) -> dict:
    pairs = {frozenset(p) for p in ownership_pairs(data["capabilities"])}
    in_edges = {p for e in data["edges"] for p in (e.get("source"), e.get("target"))}
    in_ownership = {p for pair in pairs for p in pair}
    return {
        "edges_without_ownership": sorted(edge_label(e) for e in valid if frozenset((e["source"], e["target"])) not in pairs),
        "isolated_projects": sorted(set(data["projects"]) - in_edges - in_ownership),
    }


def impact_paths(valid: list[dict], relations: dict, start: str, min_rank: int) -> list[dict]:
    """D21/D22: path strength is the weakest edge on the path; only transitive edges may be followed by another hop.

    A non-transitive propagating edge is allowed only as the last hop of a path. Per project the chosen path has the
    highest D21 strength, then the fewest hops (D22), then the smallest path text. Rows: strength desc, hops, name.
    Optimal substructure fails for (strength, hops), so search per strength threshold: the first (highest) threshold at
    which a project is reachable is its strength, and a breadth-first search over edges >= threshold gives its fewest hops.
    """
    stored = {(e["source"], e["target"], e["type"]) for e in valid}
    flows: list[tuple[str, str, str, str, int, bool, bool]] = []  # (from, to, type, impact, rank, transitive, derived)
    for e in valid:
        rel, rank = relations[e["type"]], IMPACT_RANK.get(e.get("impact"), 1)
        if rank < min_rank:
            continue
        if rel["propagates_impact"] in ("forward", "both"):
            flows.append((e["source"], e["target"], e["type"], e["impact"], rank, rel["transitive"], False))
        if rel["propagates_impact"] in ("reverse", "both"):  # against the stored direction: a derived hop unless the inverse is asserted (A3)
            flows.append((e["target"], e["source"], e["type"], e["impact"], rank, rel["transitive"], (e["target"], e["source"], rel["inverse"]) not in stored))
    chosen: dict[str, tuple] = {}
    for threshold in range(max(IMPACT_RANK.values()), min_rank - 1, -1):
        out: dict[str, list[tuple]] = {}
        for f in sorted(flows):
            if f[4] >= threshold:
                out.setdefault(f[0], []).append(f)
        expandable = {start: ()}  # reached through transitive edges only, so a further hop is allowed
        frontier, final = [start], {}
        while frontier:
            layer: dict[str, tuple] = {}
            for node in frontier:
                for f in out.get(node, []):
                    path = expandable[node] + ((f[0], f[2], f[3], f[1], f[6]),)
                    if f[5]:
                        if f[1] not in expandable and (f[1] not in layer or path < layer[f[1]]):
                            layer[f[1]] = path
                    elif f[1] not in final or (len(path), path) < (len(final[f[1]]), final[f[1]]):
                        final[f[1]] = path  # D22: a non-transitive edge ends the path
            expandable.update(layer)
            frontier = sorted(layer)
        for project, path in sorted(final.items()):  # an expandable path may be shorter than the non-transitive one
            if project in expandable and len(expandable[project]) <= len(path):
                path = expandable[project]
            final[project] = path
        for project, path in expandable.items():
            final.setdefault(project, path)
        for project, path in final.items():
            if project != start and project not in chosen:
                chosen[project] = path
    rows = [{"project": p, "strength": RANK_NAME[min(IMPACT_RANK[h[2]] for h in path)], "hops": len(path),
             "path": [{"from": f, "type": t, "impact": i, "to": to, "derived": d} for f, t, i, to, d in path]} for p, path in chosen.items()]
    return sorted(rows, key=lambda r: (-IMPACT_RANK[r["strength"]], r["hops"], r["project"]))


def inconsistent_result(data: dict, errors: list[Violation], today) -> dict:
    """A1: the relation definitions contradict themselves, so no data check runs; the findings cannot be baselined."""
    result = apply_baseline(errors, [], today)
    s = data
    return {"ok": False, "today": today.isoformat(), "stopped": "ontology-inconsistent",
            "summary": {"projects": len(s["projects"]), "edges": len(s["edges"]), "inverse_edges": 0, "derived_suppressed": 0, "ownership_pairs": 0},
            "rules": {"ontology-inconsistent": {"new": len(errors), "baselined": 0}}, **result,
            "informational": {"edges_without_ownership": [], "isolated_projects": [], "ownership_pairs_reported_by_ownership_contradiction": []},
            "inverse_edges": []}


def check(root: Path, ontology_dir: Path, today) -> dict:
    data = load_inputs(root, ontology_dir)
    errors, _ = check_relation_axioms(data["relations"])
    if errors:
        return inconsistent_result(data, errors, today)
    violations: list[Violation] = []
    valid = check_edges(data, violations)
    check_axioms(valid, data["relations"], violations)
    covered = check_ownership_gaps(data, valid, root, violations)
    result = apply_baseline(violations, [i for i in data["issues"] if i["rule"] in GRAPH_RULES], today)
    rules: dict[str, dict] = {}
    for bucket in ("new", "baselined"):
        for v in result[bucket]:
            rules.setdefault(v["rule"], {"new": 0, "baselined": 0})[bucket] += 1
    inverse, suppressed = derive_inverse_edges(valid, data["relations"])
    info = informational(data, valid)
    info["ownership_pairs_reported_by_ownership_contradiction"] = covered
    ok = not (result["new"] or result["stale"] or result["expired"])
    return {"ok": ok, "today": today.isoformat(),
            "summary": {"projects": len(data["projects"]), "edges": len(data["edges"]), "inverse_edges": len(inverse),
                        "derived_suppressed": suppressed, "ownership_pairs": len(ownership_pairs(data["capabilities"]))},
            "rules": rules, **result, "informational": info, "inverse_edges": inverse}


def impact(root: Path, ontology_dir: Path, project: str, min_impact: str) -> dict:
    data = load_inputs(root, ontology_dir)
    errors, _ = check_relation_axioms(data["relations"])
    if errors:
        raise Unusable("ontology-inconsistent: " + "; ".join(v.message for v in errors))
    if project not in data["projects"]:
        raise Unusable(f"unknown project '{project}' (not in {PROJECTS})")
    valid = check_edges(data, [])
    return {"project": project, "min_impact": min_impact,
            "affected": impact_paths(valid, data["relations"], project, IMPACT_RANK[min_impact])}


def render_check(result: dict) -> str:
    s = result["summary"]
    lines = [f"graph check: {'PASS' if result['ok'] else 'FAIL'} (today {result['today']})"]
    if result.get("stopped"):
        lines.append(f"stopped before the data checks: {result['stopped']}")
    lines += [f"projects={s['projects']} edges={s['edges']} inverse_edges={s['inverse_edges']} derived_suppressed={s['derived_suppressed']} ownership_pairs={s['ownership_pairs']}",
              "findings per rule:"]
    lines += [f"  {rule}: new={c['new']} baselined={c['baselined']}" for rule, c in sorted(result["rules"].items())] or ["  (none)"]
    for title, bucket in (("NEW findings", "new"), ("baselined findings", "baselined")):
        if result[bucket]:
            lines.append(f"{title}:")
            lines += [f"  [{v['rule']}] {v['message']}  ({v['key']})\n      remedy: {v['remedy']} - {v['hint']}" for v in result[bucket]]
    for title, bucket in (("STALE baseline entries (no longer reproduce)", "stale"), ("EXPIRED baseline entries (review_by passed)", "expired"),
                          ("warning: baseline entries expiring soon", "expiring")):
        if result[bucket]:
            lines.append(f"{title}:")
            lines += [f"  {e['id']} owner={e['owner']} review_by={e['review_by']}" for e in result[bucket]]
    info = result["informational"]
    for title, key in (("info: edges without an ownership counterpart", "edges_without_ownership"), ("info: isolated projects", "isolated_projects"),
                       ("info: gap pairs already reported as ownership-contradiction", "ownership_pairs_reported_by_ownership_contradiction")):
        if info[key]:
            lines.append(f"{title}: {', '.join(info[key])}")
    return "\n".join(lines)


def render_impact(result: dict) -> str:
    lines = [f"impact of a change in {result['project']} (min-impact {result['min_impact']}): {len(result['affected'])} project(s)"]
    for row in result["affected"]:
        chain = result["project"] + "".join(f" -[{h['type']}:{h['impact']}{'*' if h['derived'] else ''}]-> {h['to']}" for h in row["path"])
        lines.append(f"  {row['strength']:<6} {row['project']}  hops={row['hops']}  {chain}")
    if any(h["derived"] for row in result["affected"] for h in row["path"]):
        lines.append("  * = derived hop: followed against the stored edge direction (inverse of an asserted edge, nothing asserted for it)")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_common_args(parser)
    parser.add_argument("--impact", metavar="PROJECT", help="list projects affected by a change in PROJECT instead of running the checks")
    parser.add_argument("--min-impact", choices=tuple(IMPACT_RANK), help="with --impact: skip edges below this impact (default: low)")
    args = parser.parse_args(argv)
    if args.min_impact and not args.impact:
        parser.error("--min-impact needs --impact")
    try:
        today = parse_today(args.today)
    except ValueError:
        parser.error("--today must be YYYY-MM-DD")
    root = args.source_root.resolve()
    try:
        if args.impact:
            result = impact(root, ONTOLOGY_DIR, args.impact, args.min_impact or "low")
        else:
            result = check(root, ONTOLOGY_DIR, today)
    except Unusable as exc:
        print(f"graph check: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(render_impact(result) if args.impact else render_check(result))
    return 0 if args.impact or result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
