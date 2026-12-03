#!/usr/bin/env python3
"""Check the typed portfolio relationship graph and answer impact queries (stdlib only, D11).

Builds the graph from portfolio/relationships.json edges plus capability-ownership owner->consumer pairs,
interprets edges with ontology/relations.json, and derives inverse edges instead of requiring them to be stored (D8).

Checks: undefined edge type, unknown endpoint project, disallowed endpoint concept, `ownership-edge-gap`.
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
from validate_ontology import OWNERSHIP, PROJECTS, RELATIONSHIPS, check_ownership_contradictions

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
        if ok:
            valid.append(edge)
    return valid


def derive_inverse_edges(valid: list[dict], relations: dict) -> list[dict]:
    """D8: inverse edges come from relations.json `inverse`; a stored edge that already says the same thing is not duplicated."""
    stored = {(e["source"], e["target"], e["type"]) for e in valid}
    derived = {}
    for edge in valid:
        inverse = relations[edge["type"]]["inverse"]
        key = (edge["target"], edge["source"], inverse)
        if key not in stored:
            derived[key] = {"source": key[0], "target": key[1], "type": inverse, "of": edge["type"], "impact": edge["impact"]}
    return [derived[k] for k in sorted(derived)]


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
    """D16: fewest hops to each project, ties broken by the strongest edge, then by path text; ranked strongest first."""
    hops: dict[str, list[tuple[str, str, str, int]]] = {}
    for e in valid:
        direction, rank = relations[e["type"]]["propagates_impact"], IMPACT_RANK.get(e.get("impact"), 1)
        if rank < min_rank:
            continue
        if direction in ("forward", "both"):
            hops.setdefault(e["source"], []).append((e["target"], e["type"], e["impact"], rank))
        if direction in ("reverse", "both"):
            hops.setdefault(e["target"], []).append((e["source"], e["type"], e["impact"], rank))
    best = {start: (0, ())}  # project -> (strongest rank on path, ((from, type, impact, to), ...))
    frontier, found = [start], []
    while frontier:
        layer: dict[str, tuple] = {}
        for node in frontier:
            strength, path = best[node]
            for to, etype, impact, rank in sorted(hops.get(node, [])):
                if to in best:
                    continue
                cand = (max(strength, rank), path + ((node, etype, impact, to),))
                if to not in layer or (-cand[0], cand[1]) < (-layer[to][0], layer[to][1]):
                    layer[to] = cand
        best.update(layer)
        frontier = sorted(layer)
        found += frontier
    rows = [{"project": p, "strongest": RANK_NAME[best[p][0]], "hops": len(best[p][1]),
             "path": [{"from": f, "type": t, "impact": i, "to": to} for f, t, i, to in best[p][1]]} for p in found]
    return sorted(rows, key=lambda r: (-IMPACT_RANK[r["strongest"]], r["hops"], r["project"]))


def check(root: Path, ontology_dir: Path, today) -> dict:
    data = load_inputs(root, ontology_dir)
    violations: list[Violation] = []
    valid = check_edges(data, violations)
    covered = check_ownership_gaps(data, valid, root, violations)
    result = apply_baseline(violations, [i for i in data["issues"] if i["rule"] in GRAPH_RULES], today)
    rules: dict[str, dict] = {}
    for bucket in ("new", "baselined"):
        for v in result[bucket]:
            rules.setdefault(v["rule"], {"new": 0, "baselined": 0})[bucket] += 1
    inverse = derive_inverse_edges(valid, data["relations"])
    info = informational(data, valid)
    info["ownership_pairs_reported_by_ownership_contradiction"] = covered
    ok = not (result["new"] or result["stale"] or result["expired"])
    return {"ok": ok, "today": today.isoformat(),
            "summary": {"projects": len(data["projects"]), "edges": len(data["edges"]), "inverse_edges": len(inverse),
                        "ownership_pairs": len(ownership_pairs(data["capabilities"]))},
            "rules": rules, **result, "informational": info, "inverse_edges": inverse}


def impact(root: Path, ontology_dir: Path, project: str, min_impact: str) -> dict:
    data = load_inputs(root, ontology_dir)
    if project not in data["projects"]:
        raise Unusable(f"unknown project '{project}' (not in {PROJECTS})")
    valid = check_edges(data, [])
    return {"project": project, "min_impact": min_impact,
            "affected": impact_paths(valid, data["relations"], project, IMPACT_RANK[min_impact])}


def render_check(result: dict) -> str:
    s = result["summary"]
    lines = [f"graph check: {'PASS' if result['ok'] else 'FAIL'} (today {result['today']})",
             f"projects={s['projects']} edges={s['edges']} inverse_edges={s['inverse_edges']} ownership_pairs={s['ownership_pairs']}",
             "findings per rule:"]
    lines += [f"  {rule}: new={c['new']} baselined={c['baselined']}" for rule, c in sorted(result["rules"].items())] or ["  (none)"]
    for title, bucket in (("NEW findings", "new"), ("baselined findings", "baselined")):
        if result[bucket]:
            lines.append(f"{title}:")
            lines += [f"  [{v['rule']}] {v['message']}  ({v['key']})" for v in result[bucket]]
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
        chain = result["project"] + "".join(f" -[{h['type']}:{h['impact']}]-> {h['to']}" for h in row["path"])
        lines.append(f"  {row['strongest']:<6} {row['project']}  hops={row['hops']}  {chain}")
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
