"""Shared, stdlib-only helpers for the OpenForge ontology scripts.

Self-contained on purpose (D1, D11): nothing here imports from templates/scripts/ or
needs a third-party package, so the whole `ontology/` directory can be moved to its own
repository and pointed at a registry with `--source-root`.
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import os
import re
from pathlib import Path

ONTOLOGY_DIR = Path(__file__).resolve().parents[1]
EXPIRY_WARNING_DAYS = 14  # R5': entries this close to review_by warn instead of fail
# Rules reported by check_graph.py. known-issues.json is shared, so each script baselines only its own rules (D19).
GRAPH_RULES = {"edge-type-undefined", "edge-endpoint-unknown", "edge-endpoint-concept", "edge-impact-invalid", "ownership-edge-gap",
               "axiom-self-loop", "axiom-asymmetry", "axiom-transitive-cycle"}

# A4 (D27): every rule says where its fix usually lives, so a reader does not have to guess whether to edit data or the ontology.
# `fix-data` = the registry is wrong, `fix-ontology` = the ontology definition is wrong, `either` = decide which side is right.
# tests/test_ontology_axioms.py fails when a rule raised by a script has no entry here.
REMEDIES = {
    "schema": ("fix-ontology", "an ontology file or schema breaks its JSON Schema; correct the named path"),
    "ontology-ref": ("fix-ontology", "an ontology reference points at nothing; fix the id or add the target"),
    "relations-parity": ("fix-ontology", "relations.json and the relationship-type vocabulary disagree; align ids and usage"),
    "certification": ("fix-ontology", "a certified entry needs `by` and `date`, or go back to proposed"),
    "ontology-inconsistent": ("fix-ontology", "relations.json contradicts itself; resolve the flags before any data check can be trusted"),
    "self-inverse-not-symmetric": ("fix-ontology", "an inverse that names itself is `symmetric`; set the flag or name a real inverse"),
    "baseline-key": ("fix-ontology", "known-issues.json id must be unique and equal rule:subject; this rule cannot be baselined"),
    "vocab-extends": ("fix-ontology", "an extending vocabulary must keep every base term"),
    "mapping-source-escape": ("fix-ontology", "a mapping source must be a relative path inside --source-root"),
    "mapping-source-missing": ("either", "the mapped file moved or the mapping is stale; fix whichever is wrong"),
    "mapping-unresolved": ("either", "the mapped path matches nothing; the registry shape changed or the mapping is stale"),
    "vocab-parity": ("either", "registry values and the vocabulary differ; add the missing term or remove the stale one"),
    "unknown-term": ("either", "a registry value is not in its vocabulary; add the term or correct the value"),
    "usage-mismatch": ("either", "a relationship type's usage does not match the registry; fix usage or the edges"),
    "dangling-project": ("fix-data", "the registry names a project that does not exist; fix the id"),
    "decision-unresolved": ("fix-data", "the decision id has no ADR file; fix the id or add the ADR"),
    "vocabulary-leak": ("fix-data", "a term of another vocabulary sits in the relationship type slot; move it in the source payload"),
    "ownership-contradiction": ("fix-data", "the consumer list and the consumer's own declaration disagree; the owner decides which is right"),
    "edge-type-undefined": ("either", "an edge uses a type relations.json does not define; define the type or fix the edge"),
    "edge-endpoint-unknown": ("fix-data", "an edge endpoint is not in projects.json; fix the id"),
    "edge-endpoint-concept": ("either", "the endpoint concept is not allowed for this type; fix the edge or widen the type"),
    "edge-impact-invalid": ("fix-data", "set impact to high, medium or low on the edge"),
    "ownership-edge-gap": ("fix-data", "add a dependency edge or drop the consumer claim; the owner decides"),
    "axiom-self-loop": ("fix-data", "an edge points a project at itself; remove it or retarget it"),
    "axiom-asymmetry": ("either", "both directions of an asymmetric type exist; drop one edge, or if both are real the axiom is wrong"),
    "axiom-transitive-cycle": ("either", "a transitive type forms a cycle; break the cycle in the data, or fix the axiom if cycles are legitimate"),
}

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--source-root",
        type=Path,
        default=ONTOLOGY_DIR.parent,
        help="directory that mapping `source` paths are relative to (default: repository root)",
    )
    parser.add_argument("--today", help="YYYY-MM-DD used for baseline expiry (default: system date)")
    parser.add_argument("--format", choices=("text", "json"), default="text")


def parse_today(value: str | None) -> dt.date:
    return dt.date.fromisoformat(value) if value else dt.date.today()


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# JSON Schema subset (D12): the schemas in ontology/schemas/ ARE the checks.
# ---------------------------------------------------------------------------

ANNOTATIONS = {"$schema", "$id", "title", "description", "$defs"}
SUPPORTED_KEYWORDS = ANNOTATIONS | {
    "type", "required", "properties", "additionalProperties", "items",
    "enum", "const", "pattern", "minLength", "minItems", "format", "$ref",
}
_TYPES = {"string": str, "array": list, "object": dict, "boolean": bool, "null": type(None)}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def unsupported_keywords(schema, path: str = "$") -> list[str]:
    """Keywords the interpreter below would silently ignore; a test keeps this empty."""
    found: list[str] = []
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key in ("properties", "$defs"):
                for name, sub in value.items():
                    found += unsupported_keywords(sub, f"{path}.{key}.{name}")
            elif key == "items" or (key == "additionalProperties" and isinstance(value, dict)):
                found += unsupported_keywords(value, f"{path}.{key}")
            elif key not in SUPPORTED_KEYWORDS:
                found.append(f"{path}.{key}")
    return found


def schema_definition_errors(schema, path: str = "$") -> list[tuple[str, str]]:
    """Fail closed: anything schema_errors() could not enforce (D12) is an error, not a silent no-op."""
    if not isinstance(schema, dict):
        return [(path, "schema must be an object")]
    errors: list[tuple[str, str]] = []
    for key, value in schema.items():
        if key not in SUPPORTED_KEYWORDS:
            errors.append((f"{path}.{key}", f"unsupported schema keyword '{key}'"))
        elif key in ("properties", "$defs"):
            if isinstance(value, dict):
                for name, sub in value.items():
                    errors += schema_definition_errors(sub, f"{path}.{key}.{name}")
            else:
                errors.append((f"{path}.{key}", f"'{key}' must be an object"))
        elif key == "items":
            errors += schema_definition_errors(value, f"{path}.items")
        elif key == "additionalProperties" and not isinstance(value, bool):
            errors.append((f"{path}.{key}", "only boolean 'additionalProperties' is supported"))
        elif key == "type":
            for name in value if isinstance(value, list) else [value]:
                if name not in _TYPES:
                    errors.append((f"{path}.type", f"unsupported schema type '{name}'"))
    return errors


def _is_date(value) -> bool:
    if not isinstance(value, str) or not _DATE.match(value):
        return False
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def schema_errors(instance, schema: dict, root: dict | None = None, path: str = "$") -> list[tuple[str, str]]:
    root = root or schema
    if "$ref" in schema:
        target = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        return schema_errors(instance, target, root, path)
    errors: list[tuple[str, str]] = []
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(isinstance(instance, _TYPES[n]) for n in names):
            return [(path, f"expected {'/'.join(names)}, got {type(instance).__name__}")]
    if "const" in schema and instance != schema["const"]:
        errors.append((path, f"must equal {schema['const']!r}"))
    if "enum" in schema and instance not in schema["enum"]:
        errors.append((path, f"{instance!r} is not one of {schema['enum']}"))
    if isinstance(instance, str):
        if len(instance) < schema.get("minLength", 0):
            errors.append((path, "must not be empty"))
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append((path, f"{instance!r} does not match {schema['pattern']}"))
        if schema.get("format") == "date" and not _is_date(instance):
            errors.append((path, f"{instance!r} is not a YYYY-MM-DD date"))
    if isinstance(instance, list):
        if len(instance) < schema.get("minItems", 0):
            errors.append((path, f"needs at least {schema['minItems']} item(s)"))
        if "items" in schema:
            for index, item in enumerate(instance):
                errors += schema_errors(item, schema["items"], root, f"{path}[{index}]")
    if isinstance(instance, dict):
        for name in schema.get("required", []):
            if name not in instance:
                errors.append((path, f"missing required property '{name}'"))
        props = schema.get("properties", {})
        for name, value in instance.items():
            if name in props:
                errors += schema_errors(value, props[name], root, f"{path}.{name}")
            elif schema.get("additionalProperties") is False:
                errors.append((path, f"unexpected property '{name}'"))
    return errors


# ---------------------------------------------------------------------------
# Mapping path resolution
# ---------------------------------------------------------------------------


class Hit:
    """One value found by a mapping: where, what, its container and the nearest `id`."""

    __slots__ = ("path", "value", "parent", "ctx")

    def __init__(self, path, value, parent, ctx):
        self.path, self.value, self.parent, self.ctx = path, value, parent, ctx


def _tokens(path: str) -> list[str]:
    return [t for t in path.replace("[*]", ".[*]").split(".") if t and t != "$"]


def resolve_json_path(doc, path: str) -> tuple[list[Hit], int]:
    """JSONPath-like subset: `name`, `[*]` (list items), `*` (dict values), `{keys}` (dict keys).

    Returns (hits, missing) where `missing` counts steps that found no such key/container.
    """
    nodes = [Hit("$", doc, None, None)]
    missing = 0
    for token in _tokens(path):
        nxt: list[Hit] = []
        for node in nodes:
            value = node.value
            if token == "[*]":
                if not isinstance(value, list):
                    missing += 1
                    continue
                for index, item in enumerate(value):
                    ctx = item["id"] if isinstance(item, dict) and isinstance(item.get("id"), str) else node.ctx
                    nxt.append(Hit(f"{node.path}[{index}]", item, value, ctx))
            elif token in ("*", "{keys}"):
                if not isinstance(value, dict):
                    missing += 1
                    continue
                for key, item in value.items():
                    ctx = f"{node.ctx}.{key}" if node.ctx else key
                    nxt.append(Hit(f"{node.path}.{key}", key if token == "{keys}" else item, value, ctx))
            else:
                if not isinstance(value, dict) or token not in value:
                    missing += 1
                    continue
                item = value[token]
                ctx = item["id"] if isinstance(item, dict) and isinstance(item.get("id"), str) else node.ctx
                nxt.append(Hit(f"{node.path}.{token}", item, value, ctx))
        nodes = nxt
    return nodes, missing


def source_escapes(root: Path, source: str) -> bool:
    """True when a mapping `source` is absolute or resolves outside `root` (e.g. via `..`)."""
    if Path(source).is_absolute():
        return True
    base = os.path.realpath(root)
    return os.path.commonpath([base, os.path.realpath(os.path.join(base, source))]) != base


def source_files(root: Path, source: str) -> list[Path]:
    if any(ch in source for ch in "*?["):
        return sorted(p for p in root.glob(source) if p.is_file())
    target = root / source
    return [target] if target.exists() else []


def resolve_mapping(root: Path, mapping: dict) -> tuple[list[Hit], int, int]:
    """Resolve one concept mapping against the registry. Returns (hits, missing, files_found)."""
    kind = mapping.get("kind", "json")
    files = source_files(root, mapping["source"])
    hits: list[Hit] = []
    missing = 0
    for file in files:
        rel = file.relative_to(root).as_posix()
        if kind == "json":
            found, miss = resolve_json_path(load_json(file), mapping["path"])
            hits += [Hit(f"{rel}:{h.path}", h.value, h.parent, h.ctx) for h in found]
            missing += miss
        elif kind == "yaml-key":  # simple `key: value` line parse; no YAML dependency (D11)
            key_re = re.compile(rf"^\s*(?:-\s+)?{re.escape(mapping['path'])}:\s*(.*?)\s*$")
            id_re = re.compile(r"^\s*(?:-\s+)?id:\s*(\S+)\s*$")
            ctx = None
            for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
                if id_match := id_re.match(line):
                    ctx = id_match.group(1).strip("\"'")
                if key_match := key_re.match(line):
                    hits.append(Hit(f"{rel}:line {number}", key_match.group(1).split(" #")[0].strip("\"' "), None, ctx))
        elif kind == "python-set":
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == mapping["path"] for t in node.targets):
                    hits += [Hit(f"{rel}:{mapping['path']}", v, None, None) for v in sorted(ast.literal_eval(node.value))]
                    break
            else:
                missing += 1
        elif kind == "adr-dir":
            hits += [Hit(f"{rel}/{p.name}", p.name, None, None) for p in sorted(file.iterdir()) if p.is_file()]
    return hits, missing, len(files)


# ---------------------------------------------------------------------------
# Violations and baseline
# ---------------------------------------------------------------------------


class Violation:
    def __init__(self, rule: str, subject: str, message: str):
        self.rule, self.subject, self.message = rule, subject, message

    @property
    def key(self) -> str:  # R5': stable key = rule + canonical subject
        return f"{self.rule}:{self.subject}"


def apply_baseline(violations: list[Violation], issues: list[dict], today: dt.date) -> dict:
    """Classify violations against the baseline. Pure function of its inputs (R5', D15).

    D15: the baseline key is `rule:subject`; an entry id must equal it, so entries survive reordering and re-indexing.
    """
    by_key: dict[str, list[Violation]] = {}
    for violation in violations:
        by_key.setdefault(violation.key, []).append(violation)
    issue_keys = {f"{i['rule']}:{i['subject']}" for i in issues}
    out = {"new": [], "baselined": [], "stale": [], "expired": [], "expiring": []}
    for key in sorted(by_key):
        bucket = "baselined" if key in issue_keys else "new"
        for violation in by_key[key]:
            remedy, hint = REMEDIES.get(violation.rule, ("either", "no remedy declared for this rule"))
            out[bucket].append({"key": key, "rule": violation.rule, "subject": violation.subject, "message": violation.message,
                                "remedy": remedy, "hint": hint})
    for issue in sorted(issues, key=lambda i: i["id"]):
        key = f"{issue['rule']}:{issue['subject']}"
        review_by = dt.date.fromisoformat(issue["review_by"])
        entry = {"id": issue["id"], "key": key, "owner": issue["owner"], "review_by": issue["review_by"]}
        if key not in by_key:
            out["stale"].append(entry)
        if review_by < today:
            out["expired"].append(entry)
        elif (review_by - today).days <= EXPIRY_WARNING_DAYS:
            out["expiring"].append(entry)
    return out
