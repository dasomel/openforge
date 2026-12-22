#!/usr/bin/env python3
"""Validate the OpenForge skill catalog (informational reference catalog, ADR-0016 Phase 1).

Offline (default, what CI runs): schema shape, immutable 40-hex pins, duplicate/mismatched ids,
evidence rules, and an informational `trusted` evaluation. Online (`--verify-remote`): re-fetch the
skill at the pinned commit through `gh` and compare SKILL.md and tree digests; any mismatch or
fetch failure is a hard error (fail closed). The evaluation is information only: no field in the
catalog is an install-ready flag and nothing may enforce it (Class B, ADR-0016 D6).

Canonical tree digest (D1): every regular file under the skill directory, relative POSIX paths
sorted by UTF-8 bytes; one line per file `<path>\\0<x|->\\0<sha256 hex of bytes>\\n` where the
middle field is `x` when the git mode is 100755 and `-` for 100644; the digest is the sha256 hex
of the concatenated lines. Symlinks, submodules and any other file type are rejected.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "schemas" / "skill-catalog-v1.schema.json"
DEFAULT_PATH = ROOT / "portfolio" / "skill-catalog.json"
TRUSTED_MATURITY = {"verified", "stable"}
SHA40 = re.compile(r"[0-9a-f]{40}")
EVIDENCE_NAME = re.compile(r"\.agents/skill-evals/([a-z0-9]+(?:-[a-z0-9]+)*)\.json")
MAX_EVIDENCE_BYTES = 1 << 20
MAX_EVIDENCE_ERRORS = 10
# C0/C1 controls (keeping \n and \t), DEL, line/paragraph separators and bidi overrides.
_UNSAFE_OUTPUT = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]")

# The evidence content rule lives in the auditor; its dataclasses need the module in sys.modules.
_spec = importlib.util.spec_from_file_location("openforge_audit_agent_skills", Path(__file__).resolve().parent / "audit-agent-skills.py")
AUDIT = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = AUDIT
_spec.loader.exec_module(AUDIT)


def safe_text(text: str) -> str:
    """Escape bytes that could rewrite, hide or reorder what a terminal shows."""
    return _UNSAFE_OUTPUT.sub(lambda m: f"\\x{ord(m.group()):02x}" if ord(m.group()) < 0x100 else f"\\u{ord(m.group()):04x}", text)


def one_line(text: str) -> str:
    """For messages carrying fetched text: no new line, and no `##[` (GitHub runners match it mid-line)."""
    return safe_text(text).replace("\n", "\\n").replace("##[", "#\\x23[")


def load_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read JSON {path}: {exc}") from exc


# ---------------------------------------------------------------- digests

def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tree_digest(files: dict[str, tuple[bool, bytes]]) -> str:
    """Canonical digest of {relative posix path: (executable, bytes)}; input order is irrelevant."""
    lines = []
    for path in sorted(files, key=lambda p: p.encode("utf-8")):
        parts = path.split("/")
        if not path or path.startswith("/") or any(p in ("", ".", "..") for p in parts) or "\0" in path or "\n" in path:
            raise ValueError(f"invalid relative path in skill tree: {path!r}")
        executable, content = files[path]
        lines.append(f"{path}\0{'x' if executable else '-'}\0{sha256_hex(content)}\n")
    return sha256_hex("".join(lines).encode("utf-8"))


# ---------------------------------------------------------------- remote (gh)

def gh_api(endpoint: str) -> object:
    result = subprocess.run(["gh", "api", endpoint], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ValueError(f"gh api {endpoint} failed: {result.stderr.strip() or result.stdout.strip()}")
    return json.loads(result.stdout)


class GhFetcher:
    """Reads content at an immutable commit. Tests inject a fake with the same two methods."""

    def __init__(self) -> None:
        self._trees: dict[tuple[str, str], list[dict]] = {}

    def _tree(self, repository: str, commit: str) -> list[dict]:
        key = (repository, commit)
        if key not in self._trees:
            doc = gh_api(f"repos/{repository}/git/trees/{commit}?recursive=1")
            if doc.get("truncated"):
                raise ValueError(f"{repository}@{commit}: git tree listing truncated")
            self._trees[key] = doc["tree"]
        return self._trees[key]

    def _blob(self, repository: str, sha: str) -> bytes:
        # The blob sha comes from the fetched tree, not the catalog; re-check before it reaches an API path.
        if not SHA40.fullmatch(sha):
            raise ValueError(f"{repository}: tree returned a non-hex blob sha {sha!r}")
        return base64.b64decode(gh_api(f"repos/{repository}/git/blobs/{sha}")["content"])

    def skill_files(self, repository: str, commit: str, directory: str) -> dict[str, tuple[bool, bytes]]:
        files: dict[str, tuple[bool, bytes]] = {}
        for node in self._tree(repository, commit):
            if not node["path"].startswith(directory + "/") or node["type"] == "tree":
                continue
            if node["mode"] not in ("100644", "100755"):
                raise ValueError(f"{node['path']}: unsupported git mode {node['mode']} (symlink/submodule not allowed in a skill tree)")
            files[node["path"][len(directory) + 1:]] = (node["mode"] == "100755", self._blob(repository, node["sha"]))
        return files

    def read_file(self, repository: str, commit: str, path: str) -> bytes | None:
        for node in self._tree(repository, commit):
            if node["path"] == path and node["type"] == "blob":
                return self._blob(repository, node["sha"])
        return None


# ---------------------------------------------------------------- schema

def type_ok(value: object, name: str) -> bool:
    return {
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "null": value is None,
        "boolean": isinstance(value, bool),
    }[name]


def check_schema(value: object, schema: dict, root: dict, path: str) -> list[str]:
    """Evaluate the JSON Schema keyword subset the contract uses (stdlib only)."""
    if "$ref" in schema:
        node = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            node = node[part]
        return check_schema(value, node, root, path)
    if "const" in schema:
        return [] if value == schema["const"] else [f"{path}: must equal {schema['const']!r}"]
    if "enum" in schema:
        return [] if value in schema["enum"] else [f"{path}: {value!r} not in {schema['enum']}"]
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(type_ok(value, n) for n in names):
            return [f"{path}: must be {' or '.join(names)}"]
    errors: list[str] = []
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}: must not be empty")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
    elif isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: needs at least {schema['minItems']} item(s)")
        for index, item in enumerate(value):
            if "items" in schema:
                errors.extend(check_schema(item, schema["items"], root, f"{path}[{index}]"))
    elif isinstance(value, dict):
        properties = schema.get("properties", {})
        errors.extend(f"{path}: missing required {key}" for key in schema.get("required", []) if key not in value)
        for key, child in value.items():
            if key in properties:
                errors.extend(check_schema(child, properties[key], root, f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property {key}")
    return errors


# ---------------------------------------------------------------- semantics

def evaluate_trusted(entry: dict) -> tuple[bool, str]:
    """Informational only. Digest match is the online half and is not assumed here."""
    if entry.get("revoked"):
        return False, "revoked"
    if entry["maturity"] not in TRUSTED_MATURITY:
        return False, f"maturity {entry['maturity']} is not verified or stable"
    if not entry.get("evidence"):
        return False, "no evidence reference"
    return True, "maturity and evidence present"


def check_semantics(doc: dict) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(doc["entries"]):
        where = f"entries[{index}] ({entry['id']})"
        if entry["id"] in seen:
            errors.append(f"{where}: duplicate id")
        seen.add(entry["id"])
        repo_name = entry["repository"].split("/")[1]
        skill = entry["path"].split("/")[2]
        if entry["id"] != f"{repo_name}/{skill}":
            errors.append(f"{where}: id must equal {repo_name}/{skill} (repository name / skill directory)")
        if entry["maturity"] in TRUSTED_MATURITY and not entry["evidence"]:
            errors.append(f"{where}: maturity {entry['maturity']} requires an evidence reference (never metadata alone)")
        match = EVIDENCE_NAME.fullmatch(entry["evidence"] or "")
        if entry["evidence"] and (not match or match.group(1) != skill):
            errors.append(f"{where}: evidence must be .agents/skill-evals/{skill}.json")
    ids = [e["id"] for e in doc["entries"]]
    if ids != sorted(ids):
        errors.append("entries must be sorted by id")
    return errors


def validate(doc: object) -> list[str]:
    schema = load_json(SCHEMA)
    errors = check_schema(doc, schema, schema, "$")
    return errors or check_semantics(doc)


def evidence_errors(raw: bytes, skill: str, version: str, maturity: str) -> list[str]:
    """Why these untrusted evidence bytes cannot back the entry (empty list: they can).

    verified/stable must satisfy the auditor's rule; other maturities only have to name the skill.
    """
    if len(raw) > MAX_EVIDENCE_BYTES:
        return [f"evidence record exceeds {MAX_EVIDENCE_BYTES} bytes"]
    try:
        record = json.loads(raw.decode("utf-8"))
        if not isinstance(record, dict) or record.get("skill") != skill:
            return ["evidence record does not name this skill"]
        if maturity not in TRUSTED_MATURITY:
            return []
        findings = AUDIT.evidence_record_findings(record, "evidence", skill, version, maturity, None)
        errors = [f"evidence {f.code}: {f.message}" for f in findings if f.severity == "error"]
        if len(errors) > MAX_EVIDENCE_ERRORS:
            errors[MAX_EVIDENCE_ERRORS:] = [f"and {len(errors) - MAX_EVIDENCE_ERRORS} more evidence error(s)"]
        if errors:
            return errors
        # The auditor stringifies references and commands (null passes as "None"); remote input must be typed.
        references = record["happyPath"]["evidence"] + record["edgeCase"]["evidence"]
        references += [check["command"] for check in record["deterministicChecks"]]
        if not all(isinstance(item, str) and item.strip() for item in references):
            return ["evidence references and commands must be non-empty strings"]
    except (ValueError, RecursionError) as exc:  # bad UTF-8/JSON, huge integers, hostile nesting
        return [f"evidence record is unreadable: {type(exc).__name__}"]
    return []


def verify_remote(doc: dict, fetcher: object) -> list[str]:
    """Fail closed: any fetch error, missing file, digest mismatch or unreadable evidence is an error."""
    errors: list[str] = []
    for entry in doc["entries"]:
        where = f"{entry['id']}@{entry['commit'][:12]}"
        directory = entry["path"].rsplit("/", 1)[0]
        try:
            files = fetcher.skill_files(entry["repository"], entry["commit"], directory)
            if "SKILL.md" not in files:
                errors.append(f"{where}: SKILL.md not found at the pinned commit")
                continue
            if sha256_hex(files["SKILL.md"][1]) != entry["skill_md_sha256"]:
                errors.append(f"{where}: skill_md_sha256 mismatch")
            if tree_digest(files) != entry["tree_sha256"]:
                errors.append(f"{where}: tree_sha256 mismatch")
            if entry["evidence"]:
                raw = fetcher.read_file(entry["repository"], entry["commit"], entry["evidence"])
                if raw is None:
                    errors.append(f"{where}: evidence {entry['evidence']} not found at the pinned commit")
                else:
                    maturity = "revoked" if entry.get("revoked") else entry["maturity"]  # revoked: name check only
                    problems = evidence_errors(raw, directory.rsplit("/", 1)[1], entry["version"], maturity)
                    errors.extend(f"{where}: {problem}" for problem in problems)
        except (ValueError, KeyError, OSError) as exc:  # json.JSONDecodeError is a ValueError
            errors.append(f"{where}: {exc}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path", nargs="?", type=Path, default=DEFAULT_PATH, help="default: portfolio/skill-catalog.json")
    parser.add_argument("--verify-remote", action="store_true", help="re-fetch each pinned skill via gh and check digests (needs network)")
    parser.add_argument("--compute", nargs=3, metavar=("REPO", "COMMIT", "SKILL_MD_PATH"), help="print skill_md_sha256 and tree_sha256 for a skill at a commit; edit the catalog by hand")
    args = parser.parse_args()
    try:
        if args.compute:
            repository, commit, path = args.compute
            files = GhFetcher().skill_files(repository, commit, path.rsplit("/", 1)[0])
            print(json.dumps({"skill_md_sha256": sha256_hex(files["SKILL.md"][1]), "tree_sha256": tree_digest(files)}, indent=2))
            return 0
        doc = load_json(args.path)
        errors = validate(doc)
        if not errors and args.verify_remote:
            errors = verify_remote(doc, GhFetcher())
    except (ValueError, KeyError) as exc:
        errors = [str(exc)]
    if errors:
        print("\n".join(one_line(f"ERROR: {args.path}: {error}") for error in errors), file=sys.stderr)
        return 1
    digest_state = "digests verified remotely" if args.verify_remote else "digests not checked offline"
    for entry in doc["entries"]:
        trusted, reason = evaluate_trusted(entry)
        print(f"{entry['id']}@{entry['commit'][:12]} maturity={entry['maturity']} informational-trusted={str(trusted).lower()} ({reason}; {digest_state})")
    mode = "offline + remote digests" if args.verify_remote else "offline"
    print(f"Skill catalog valid ({mode}; informational, not an install-ready signal): {args.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
