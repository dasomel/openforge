#!/usr/bin/env python3
"""Validate the OpenForge ontology and the registry values it maps (stdlib only, D11).

1. ontology files against ontology/schemas/*.schema.json (D12: the schemas are the checks)
2. cross references inside the ontology (concepts, vocabularies, mappings)
3. every mapped registry value against its vocabulary; dangling project ids; Decision ids
4. vocabulary parity with the registry (R3') and a few cross-registry contradictions
5. relation axiom self-consistency (`ontology-inconsistent`, never baselinable)
6. the known-issue baseline: new violation, stale entry or expired entry fails (R5, R5')

Exit 0 = clean (or fully baselined), 1 = failure, 2 = unusable input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from ontology_common import (
    GRAPH_RULES, ONTOLOGY_DIR, REMEDIES, Hit, Violation, add_common_args, apply_baseline, load_json,
    parse_today, resolve_json_path, resolve_mapping, schema_definition_errors, schema_errors, source_escapes,
)

OWN_PROJECT = "openforge"  # D9: ADRs under docs/adr/ belong to this project id
ADR_FILENAME = re.compile(r"^\d{4}-.+(?<!-ko)\.md$")  # same English-file rule as generate-portfolio.py (R8'); duplicated on purpose (D1)
STANDARD_ID = re.compile(r"^adr-(\d{4})-.+$")
# Registry files the cross-registry rules read directly. Each must also be a declared mapping source.
PROJECTS, OWNERSHIP, RELATIONSHIPS = "portfolio/projects.json", "portfolio/capability-ownership.json", "portfolio/relationships.json"
ADR_DIR = "docs/adr"


def vocab_terms(vocabularies: dict) -> dict[str, set[str]]:
    return {vid: {t["id"] for t in v["terms"]} for vid, v in vocabularies.items()}


def label(hit: Hit) -> str:
    """Stable human label for a hit's owner: `a->b` for edges, else the nearest id."""
    p = hit.parent if isinstance(hit.parent, dict) else {}
    if isinstance(p.get("target"), str):
        return f"{p.get('source') or hit.ctx}->{p['target']}"
    return hit.ctx or ""


# D14: capability-ownership.json policy.allowed_relationships mixes relationship and availability terms; it is mapped but not validated.
def check_ontology_files(ontology_dir: Path, out: list[Violation]):
    """Schema-validate the ontology's own files. Returns (concepts, vocabularies, issues) or None if unusable."""
    schemas = ontology_dir / "schemas"
    loaded = {}
    checked_schemas: set[str] = set()
    plan = [("concepts.json", "concepts.schema.json")] + [
        (f"vocabularies/{p.name}", "vocabulary.schema.json") for p in sorted((ontology_dir / "vocabularies").glob("*.json"))
    ] + [("relations.json", "relations.schema.json"), ("known-issues.json", "known-issues.schema.json")]
    for rel, schema_name in plan:
        try:
            doc = load_json(ontology_dir / rel)
            schema = load_json(schemas / schema_name)
        except (OSError, ValueError) as exc:
            out.append(Violation("schema", rel, f"ontology/{rel}: cannot load: {exc}"))
            continue
        definition = schema_definition_errors(schema)
        if schema_name not in checked_schemas:
            checked_schemas.add(schema_name)
            for path, message in definition:
                out.append(Violation("schema", f"schemas/{schema_name}:{path}", f"ontology/schemas/{schema_name} {path}: {message}"))
        if definition:
            continue
        for path, message in schema_errors(doc, schema):
            out.append(Violation("schema", f"{rel}:{path}", f"ontology/{rel} {path}: {message}"))
        loaded[rel] = doc
    if any(v.rule == "schema" for v in out):
        return None
    vocabularies = {v["id"]: v for rel, v in loaded.items() if rel.startswith("vocabularies/")}
    return ({c["id"]: c for c in loaded["concepts.json"]["concepts"]}, vocabularies,
            loaded["known-issues.json"]["issues"], {r["id"]: r for r in loaded["relations.json"]["relations"]})


def check_references(concepts: dict, vocabularies: dict, out: list[Violation]):
    def bad(subject, message):
        out.append(Violation("ontology-ref", subject, message))

    for cid, concept in concepts.items():
        for field in ("broader", "narrower", "related"):
            for ref in concept[field]:
                if ref not in concepts:
                    bad(f"{cid}.{field}:{ref}", f"concept {cid}: {field} refers to unknown concept '{ref}'")
        for mapping in concept["mappings"]:
            vocab = mapping.get("vocabulary")
            if vocab and vocab not in vocabularies:
                bad(f"{cid}.mapping:{vocab}", f"concept {cid}: mapping {mapping['source']} {mapping['path']} names unknown vocabulary '{vocab}'")
            if mapping.get("parity") and not vocab:
                bad(f"{cid}.parity:{mapping['path']}", f"concept {cid}: parity mapping {mapping['path']} needs a vocabulary")
    for vid, vocab in vocabularies.items():
        if vocab["concept"] not in concepts:
            bad(f"{vid}.concept:{vocab['concept']}", f"vocabulary {vid}: concept '{vocab['concept']}' is not defined")
        if vocab.get("extends") and vocab["extends"] not in vocabularies:
            bad(f"{vid}.extends:{vocab['extends']}", f"vocabulary {vid}: extends unknown vocabulary '{vocab['extends']}'")
        seen = set()
        for term in vocab["terms"]:
            if term["id"] in seen:
                bad(f"{vid}.duplicate:{term['id']}", f"vocabulary {vid}: duplicate term '{term['id']}'")
            seen.add(term["id"])
        for term in vocab["terms"]:
            for field in ("broader", "related"):
                for ref in term[field]:
                    if ref not in seen:
                        bad(f"{vid}.{term['id']}.{field}:{ref}", f"vocabulary {vid}: term '{term['id']}' {field} refers to unknown term '{ref}'")


def check_relations(concepts: dict, vocabularies: dict, relations: dict, out: list[Violation]):
    """Phase 2: relations.json must equal the relationship-type vocabulary (ids and usage) and name real concepts."""
    vocab = {t["id"]: t for t in vocabularies.get("relationship-type", {"terms": []})["terms"]}
    for rid in sorted(set(relations) - set(vocab)):
        out.append(Violation("relations-parity", f"{rid}:missing-from-vocabulary", f"relations.json type '{rid}' is not a term of vocabulary 'relationship-type'"))
    for rid in sorted(set(vocab) - set(relations)):
        out.append(Violation("relations-parity", f"{rid}:missing-from-relations", f"vocabulary 'relationship-type' term '{rid}' has no entry in relations.json"))
    for rid, rel in sorted(relations.items()):
        if rid in vocab and rel["usage"] != vocab[rid].get("usage"):
            out.append(Violation("relations-parity", f"{rid}:usage", f"relations.json '{rid}' usage={rel['usage']} but vocabulary says {vocab[rid].get('usage')}"))
        for field in ("source_concepts", "target_concepts"):
            for ref in rel[field]:
                if ref not in concepts:
                    out.append(Violation("ontology-ref", f"relations.{rid}.{field}:{ref}", f"relations.json {rid}: {field} refers to unknown concept '{ref}'"))


def check_relation_axioms(relations: dict) -> tuple[list[Violation], list[Violation]]:
    """A1 (D24): a contradictory ontology makes every data finding suspect, so these run before any data check. Returns (errors, warnings).

    Only flags that exist are checked: there is no functional-style flag today, so `transitive` + functional is not tested (add it with the flag).
    """
    # Definition-consistency idea from deeplethe/utopia (Apache-2.0): ideas reimplemented, no code copied; see docs/ontology.md "Influences and attribution".
    errors: list[Violation] = []
    warnings: list[Violation] = []

    def bad(rid, what, message):
        errors.append(Violation("ontology-inconsistent", f"{rid}:{what}", f"relations.json {rid}: {message}"))

    for rid, rel in sorted(relations.items()):
        symmetric, asymmetric, inverse = rel["symmetric"], rel.get("asymmetric", False), rel["inverse"]
        if symmetric and asymmetric:
            bad(rid, "symmetric+asymmetric", "is both symmetric and asymmetric")
        if symmetric and inverse != rid:
            bad(rid, "symmetric-inverse", f"is symmetric but its inverse is '{inverse}', not itself")
        if symmetric and rel["propagates_impact"] != "both":
            bad(rid, "symmetric-impact", f"is symmetric but propagates_impact is '{rel['propagates_impact']}', not 'both'")
        if inverse == rid and not symmetric:
            warnings.append(Violation("self-inverse-not-symmetric", rid, f"relations.json {rid}: its inverse names itself but it is not symmetric; set `symmetric` or name a real inverse"))
        if inverse == rid and asymmetric and not symmetric:  # symmetric+asymmetric already reported this type
            bad(rid, "self-inverse+asymmetric", "is its own inverse and asymmetric")
        if inverse != rid and inverse in relations and relations[inverse]["inverse"] != rid:
            bad(rid, "inverse-not-mutual", f"names '{inverse}' as inverse but '{inverse}' names '{relations[inverse]['inverse']}'")
    return errors, warnings


def check_certification(concepts: dict, vocabularies: dict, relations: dict, out: list[Violation]) -> dict:
    """R11: count by status; never fail on `proposed`. A `certified` entry must say who and when."""
    counts = {"concepts": {}, "terms": {}, "relations": {}}
    items = [("concepts", cid, c["certification"]) for cid, c in concepts.items()]
    items += [("terms", f"{vid}/{t['id']}", t["certification"]) for vid, v in vocabularies.items() for t in v["terms"]]
    items += [("relations", rid, r["certification"]) for rid, r in relations.items()]
    for scope, name, cert in items:
        counts[scope][cert["status"]] = counts[scope].get(cert["status"], 0) + 1
        if cert["status"] == "certified" and not (cert["by"] and cert.get("date")):
            out.append(Violation("certification", f"{scope}:{name}", f"{scope[:-1]} {name} is certified without `by` and `date`"))
    return counts


# D13: mappings drive the checks. `vocabulary` validates values, `references` validates ids, `parity` compares sets,
# `kind` selects the reader (json | yaml-key | python-set | adr-dir). Vocabulary `extends`/`usage` are checked the same way.
def check_mappings(root: Path, concepts: dict, vocabularies: dict, out: list[Violation]) -> dict:
    terms = vocab_terms(vocabularies)
    mapped_sources = {m["source"] for c in concepts.values() for m in c["mappings"]}
    for needed in (PROJECTS, OWNERSHIP, RELATIONSHIPS, ADR_DIR):
        if needed not in mapped_sources:
            out.append(Violation("ontology-ref", f"unmapped-source:{needed}", f"{needed} is read by a rule but no concept mapping declares it"))
    decisions: dict[str, list[str]] = {"resolved": [], "unverified": []}
    project_ids = set()
    try:
        project_ids = {p["id"] for p in load_json(root / PROJECTS)["projects"]}
    except (OSError, ValueError, KeyError) as exc:
        out.append(Violation("mapping-source-missing", PROJECTS, f"{PROJECTS}: cannot read project ids: {exc}"))
    own_adrs = {f"{OWN_PROJECT}:ADR-{p.name[:4]}" for p in sorted((root / ADR_DIR).glob("*.md")) if ADR_FILENAME.match(p.name)}

    for cid, concept in sorted(concepts.items()):
        for mapping in concept["mappings"]:
            where = f"{cid} mapping {mapping['source']} {mapping['path']}"
            if source_escapes(root, mapping["source"]):
                out.append(Violation("mapping-source-escape", f"{cid}:{mapping['source']}", f"{where}: source must be a relative path inside --source-root"))
                continue
            hits, missing, files = resolve_mapping(root, mapping)
            if not files:
                out.append(Violation("mapping-source-missing", f"{cid}:{mapping['source']}", f"{where}: source not found"))
                continue
            if not hits and missing:
                out.append(Violation("mapping-unresolved", f"{cid}:{mapping['source']}:{mapping['path']}", f"{where}: path matches nothing"))
            vocab, refs = mapping.get("vocabulary"), mapping.get("references")
            if vocab not in terms:  # unknown vocabulary is already an ontology-ref violation; skip the value checks
                vocab = None
            if vocab and mapping.get("parity"):
                registry = {h.value for h in hits if isinstance(h.value, str)}
                for term in sorted(registry - terms[vocab]):
                    out.append(Violation("vocab-parity", f"{vocab}:{term}:missing-from-ontology", f"{mapping['source']} {mapping['path']}: '{term}' is in the registry but not in vocabulary '{vocab}'"))
                for term in sorted(terms[vocab] - registry):
                    out.append(Violation("vocab-parity", f"{vocab}:{term}:missing-from-registry", f"vocabulary '{vocab}' term '{term}' is not in {mapping['source']} {mapping['path']}"))
            elif vocab:
                for hit in hits:
                    if isinstance(hit.value, str) and hit.value not in terms[vocab]:
                        out.append(unknown_term(hit, vocab, terms))
            for hit in hits:
                if refs == "project" and isinstance(hit.value, str) and hit.value not in project_ids:
                    out.append(Violation("dangling-project", f"{label(hit)}:{hit.value}", f"{hit.path}: project '{hit.value}' is not in {PROJECTS}"))
                if refs == "decision":
                    check_decision(hit, own_adrs, decisions, out)
    return {"openforge_adrs": len(own_adrs), "resolved": len(decisions["resolved"]), "unverified_external": len(decisions["unverified"])}


def unknown_term(hit: Hit, vocab: str, terms: dict[str, set[str]]) -> Violation:
    owner = label(hit)
    home = sorted(v for v, t in terms.items() if v != vocab and hit.value in t)
    prefix = f"{owner}:" if owner else ""
    if home and vocab == "relationship-type":  # D6: availability terms used as relationship types
        return Violation("vocabulary-leak", f"{prefix}{hit.value}", f"{hit.path}: '{hit.value}' is a term of vocabulary '{home[0]}', not of '{vocab}'")
    return Violation("unknown-term", f"{prefix}{vocab}={hit.value}", f"{hit.path}: '{hit.value}' is not a term of vocabulary '{vocab}'")


def check_decision(hit: Hit, own_adrs: set[str], decisions: dict, out: list[Violation]):
    """R8/R8': `adr-NNNN-slug` -> `<source>:ADR-NNNN`. Only this repository's ADRs are verifiable locally."""
    match = STANDARD_ID.match(str(hit.value))
    source = hit.parent.get("source", OWN_PROJECT) if isinstance(hit.parent, dict) else OWN_PROJECT
    if not match:
        out.append(Violation("decision-unresolved", f"{hit.value}", f"{hit.path}: '{hit.value}' is not of the form adr-<NNNN>-<slug>"))
        return
    decision = f"{source}:ADR-{match.group(1)}"
    if source != OWN_PROJECT:
        decisions["unverified"].append(decision)
    elif decision in own_adrs:
        decisions["resolved"].append(decision)
    else:
        out.append(Violation("decision-unresolved", decision, f"{hit.path}: {decision} has no English file in {ADR_DIR}/"))


def check_extends_and_usage(root: Path, vocabularies: dict, out: list[Violation]):
    for vid, vocab in sorted(vocabularies.items()):
        if vocab.get("extends") in vocabularies:  # unknown `extends` is an ontology-ref violation
            base = {t["id"] for t in vocabularies[vocab["extends"]]["terms"]}
            for term in sorted(base - {t["id"] for t in vocab["terms"]}):
                out.append(Violation("vocab-extends", f"{vid}:{term}", f"vocabulary {vid} extends {vocab['extends']} but lacks '{term}'"))
        if vocab["concept"] != "RelationshipType":
            continue
        try:  # D13: `usage` must be honest about whether the registry uses the type
            used = {h.value for h in resolve_json_path(load_json(root / RELATIONSHIPS), "$.relationships[*].type")[0]}
        except (OSError, ValueError):
            continue
        for term in vocab["terms"]:
            usage = term.get("usage")
            if usage is None:
                out.append(Violation("usage-mismatch", f"{vid}:{term['id']}", f"relationship type '{term['id']}' needs usage active|reserved"))
            elif (usage == "active") != (term["id"] in used):
                out.append(Violation("usage-mismatch", f"{vid}:{term['id']}", f"relationship type '{term['id']}' is usage={usage} but {'is' if term['id'] in used else 'is not'} used in {RELATIONSHIPS}"))


def check_ownership_contradictions(root: Path, vocabularies: dict, out: list[Violation]):
    """A project that consumes a capability must not declare the owner peer/unavailable/not-applicable."""
    try:
        projects = load_json(root / PROJECTS)["projects"]
        capabilities = load_json(root / OWNERSHIP)["capabilities"]
    except (OSError, ValueError, KeyError):
        return
    availability = {t["id"] for t in vocabularies.get("capability-availability", {"terms": []})["terms"]}
    for project in projects:
        for rel in (project.get("status") or {}).get("proposed_relationships", []):
            if rel.get("type") not in availability:
                continue
            for cap in capabilities:
                if cap["owner"] == rel["target"] and project["id"] in cap["consumers"]:
                    out.append(Violation("ownership-contradiction", f"{project['id']}->{rel['target']}:{rel['type']}",
                                         f"{PROJECTS}: {project['id']} declares '{rel['type']}' for {rel['target']} but {OWNERSHIP} lists it as a consumer of {cap['id']}"))


def validate(root: Path, ontology_dir: Path, today) -> dict:
    violations: list[Violation] = []
    loaded = check_ontology_files(ontology_dir, violations)
    warnings: list[Violation] = []
    base = {"concepts": 0, "vocabularies": 0, "terms": 0}
    summary = {**base, "certification": {}, "decisions": {}}
    issues: list[dict] = []
    if loaded:
        concepts, vocabularies, issues, relations = loaded
        summary.update(concepts=len(concepts), vocabularies=len(vocabularies), terms=sum(len(v["terms"]) for v in vocabularies.values()))
        check_references(concepts, vocabularies, violations)
        check_relations(concepts, vocabularies, relations, violations)
        axiom_errors, warnings = check_relation_axioms(relations)
        violations += axiom_errors
        summary["certification"] = check_certification(concepts, vocabularies, relations, violations)
        summary["decisions"] = check_mappings(root, concepts, vocabularies, violations)
        check_extends_and_usage(root, vocabularies, violations)
        check_ownership_contradictions(root, vocabularies, violations)
        seen = set()
        for issue in issues:
            key = f"{issue['rule']}:{issue['subject']}"
            if issue["id"] != key or key in seen:
                violations.append(Violation("baseline-key", issue["id"], f"known-issues entry '{issue['id']}' must be unique and equal rule:subject ('{key}')"))
            seen.add(key)
            if issue["rule"] == "ontology-inconsistent":
                violations.append(Violation("baseline-key", issue["id"], f"known-issues entry '{issue['id']}': ontology-inconsistent cannot be baselined, fix relations.json"))
    result = apply_baseline(violations, [i for i in issues if i["rule"] not in GRAPH_RULES], today)
    rules: dict[str, dict] = {}
    for bucket in ("new", "baselined"):
        for v in result[bucket]:
            rules.setdefault(v["rule"], {"new": 0, "baselined": 0})[bucket] += 1
    ok = not (result["new"] or result["stale"] or result["expired"])
    warning_rows = [{"rule": w.rule, "subject": w.subject, "message": w.message, "remedy": REMEDIES[w.rule][0], "hint": REMEDIES[w.rule][1]} for w in warnings]
    return {"ok": ok, "today": today.isoformat(), "summary": summary, "rules": rules, **result, "warnings": warning_rows}


def render_text(result: dict) -> str:
    s = result["summary"]
    lines = [f"ontology validation: {'PASS' if result['ok'] else 'FAIL'} (today {result['today']})",
             f"concepts={s['concepts']} vocabularies={s['vocabularies']} terms={s['terms']}",
             f"certification: {json.dumps(s['certification'], sort_keys=True)}",
             f"decisions: {json.dumps(s['decisions'], sort_keys=True)}", "violations per rule:"]
    lines += [f"  {rule}: new={c['new']} baselined={c['baselined']}" for rule, c in sorted(result["rules"].items())] or ["  (none)"]
    for title, bucket in (("NEW violations", "new"), ("baselined violations", "baselined")):
        if result[bucket]:
            lines.append(f"{title}:")
            lines += [f"  [{v['rule']}] {v['message']}  ({v['key']})\n      remedy: {v['remedy']} - {v['hint']}" for v in result[bucket]]
    if result["warnings"]:
        lines.append("warnings (do not fail):")
        lines += [f"  [{w['rule']}] {w['message']}\n      remedy: {w['remedy']} - {w['hint']}" for w in result["warnings"]]
    for title, bucket in (("STALE baseline entries (no longer reproduce)", "stale"), ("EXPIRED baseline entries (review_by passed)", "expired"),
                          ("warning: baseline entries expiring soon", "expiring")):
        if result[bucket]:
            lines.append(f"{title}:")
            lines += [f"  {e['id']} owner={e['owner']} review_by={e['review_by']}" for e in result[bucket]]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_common_args(parser)
    args = parser.parse_args(argv)
    try:
        today = parse_today(args.today)
    except ValueError:
        parser.error("--today must be YYYY-MM-DD")
    result = validate(args.source_root.resolve(), ONTOLOGY_DIR, today)
    print(json.dumps(result, indent=2, sort_keys=True) if args.format == "json" else render_text(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
