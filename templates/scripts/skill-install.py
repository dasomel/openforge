#!/usr/bin/env python3
"""Controlled distribution of catalog-pinned agent skills (ADR-0016 D4, Phase 2 proof of concept).

Subcommands: plan, install, update, rollback, verify, snapshot. Nothing here runs automatically:
every write is an explicit maintainer command, `update` needs `--approve-commit <sha>`, and fetched
content is only ever written as data, never executed. Sources are `repository@commit` entries of the
local catalog (the trust root, reviewed through git); both digests are recomputed from the fetched
bytes before anything is written. Writes are confined to `<target>/.agents/skills/<name>/`,
`<target>/.agents/skills.lock.json` and `<target>/.agents/.skill-backup/<name>/`, staged under
`<target>/.agents/.staging-*` and published by rename.

Exit codes: 0 ok; 1 refused, failed, or `verify` found findings; 2 usage error, or `update` waiting
for `--approve-commit`. The permission disclosure is informational heuristics, not a safety verdict.
Digest, schema and evidence rules come from validate-skill-catalog.py, which loads audit-agent-skills.py
(keep the three scripts together).
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import io
import json
import os
import re
import secrets
import shutil
import stat
import sys
import tarfile
import tempfile
import unicodedata
from pathlib import Path

_spec = importlib.util.spec_from_file_location("validate_skill_catalog", Path(__file__).resolve().parent / "validate-skill-catalog.py")
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)
tree_digest, sha256_hex, evaluate_trusted = V.tree_digest, V.sha256_hex, V.evaluate_trusted

LOCK_SCHEMA = "openforge-skill-lock/v1"
SNAPSHOT_SCHEMA = "openforge-skill-snapshot/v1"
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SHA40 = re.compile(r"[0-9a-f]{40}")
SHA64 = re.compile(r"[0-9a-f]{64}")
PIN_FIELDS = ("repository", "path", "commit", "skill_md_sha256", "tree_sha256")
MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES = 1000, 8 << 20, 32 << 20
SCRIPT_SUFFIXES = {".sh", ".bash", ".zsh", ".py", ".js", ".ts", ".rb", ".pl", ".ps1", ".bat", ".cmd"}
NETWORK = re.compile(r"https?://|\b(?:curl|wget|nc|ssh|scp|ftp)\b", re.IGNORECASE)
CREDENTIAL = re.compile(r"api[_-]?key|secret|passw(?:or)?d|token|credential|private[_ -]?key|\.aws\b|\.ssh\b|\.env\b", re.IGNORECASE)
INFORMATIONAL = ("This disclosure is informational guidance from simple heuristics, not an authorization boundary "
                 "or a safety verdict (allowed-tools is not a security control, docs/agent-skills.md). Review the files.")


class Refused(Exception):
    """A controlled refusal: nothing was written."""


# Output may carry fetched text (e.g. SKILL.md allowed-tools) into the disclosure the operator
# reads before --yes, so it is escaped.
safe_text = V.safe_text


def say(text: str = "") -> None:
    print(safe_text(text))


# ---------------------------------------------------------------- catalog

def check_catalog(doc: object) -> dict:
    schema = V.load_json(V.SCHEMA)
    errors = V.check_schema(doc, schema, schema, "$")
    if not errors:
        # verified/stable without evidence stays loadable: the trust gate (not the loader) refuses it.
        errors = [e for e in V.check_semantics(doc) if "requires an evidence reference" not in e]
    if errors:
        raise Refused("catalog invalid: " + "; ".join(errors))
    return doc


def load_catalog(args: argparse.Namespace) -> dict:
    # The default path is relative to this script's location; a copied install may resolve it somewhere
    # unexpected, so always show which file is the trust root (docs/skill-distribution.md).
    path = Path(args.catalog or V.DEFAULT_PATH).resolve()
    say(f"Using catalog (trust root): {path}")
    return check_catalog(V.load_json(path))


def find_entry(doc: dict, skill_id: str) -> dict:
    for entry in doc["entries"]:
        if entry["id"] == skill_id:
            if not NAME.fullmatch(skill_name(entry)):
                raise Refused(f"{skill_id}: skill directory name is not a plain directory name")
            return entry
    raise Refused(f"{skill_id}: not in the catalog")


def skill_name(entry: dict) -> str:
    return entry["path"].split("/")[2]


def gate(entry: dict, allow_untrusted: bool) -> tuple[bool, str]:
    """D3: revoked is never overridable; untrusted needs the flag and is then recorded trusted=false."""
    revoked = entry.get("revoked")
    if revoked:
        raise Refused(f"{entry['id']}: revoked ({revoked['reason']}; {revoked['date']}; approver {revoked['approver']}); revocation has no override")
    trusted, reason = evaluate_trusted(entry)
    if not trusted and not allow_untrusted:
        raise Refused(f"{entry['id']}: not trusted ({reason}); --allow-untrusted installs it recorded as trusted: false")
    return trusted, reason


def check_evidence(source: "Source", entry: dict, trusted: bool, reason: str, allow_untrusted: bool) -> tuple[bool, str]:
    """A passing gate() is only the catalog's claim: trusted needs the evidence at the pinned commit too."""
    if not trusted:
        return trusted, reason
    if source.trees is not None:
        # A snapshot carries no evidence; the pin is immutable and the local catalog's review is the gate.
        say("Evidence content was not re-checked offline; trust relies on the review of the local catalog.")
        return trusted, f"{reason}; evidence not re-checked (offline snapshot)"
    try:
        raw = source.fetcher.read_file(entry["repository"], entry["commit"], entry["evidence"])
        problems = ["evidence not found at the pinned commit"] if raw is None else \
            V.evidence_errors(raw, skill_name(entry), entry["version"], entry["maturity"])
    except Exception as exc:  # fetcher output is untrusted; any failure leaves the evidence unverified
        problems = [f"evidence fetch failed: {exc}"]
    if not problems:
        return trusted, f"{reason}; evidence checked at the pinned commit"
    problem = V.one_line("; ".join(problems))
    if not allow_untrusted:
        raise Refused(f"{entry['id']}: not trusted ({problem}); --allow-untrusted installs it recorded as trusted: false")
    return False, problem


# ---------------------------------------------------------------- file trees

def check_path(path: object) -> str:
    if not isinstance(path, str) or not path or path.startswith("/") or any(c in path for c in "\\") or any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        raise Refused(f"unsafe path {path!r}")
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise Refused(f"unsafe path {path!r}")
    return path


def fold(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def check_files(files: object) -> dict[str, tuple[bool, bytes]]:
    if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
        raise Refused("skill tree is empty, malformed or has too many files")
    seen: set[str] = set()
    dirs: set[str] = set()
    total = 0
    for path, value in files.items():
        check_path(path)
        if not (isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], bool) and isinstance(value[1], bytes)):
            raise Refused(f"{path}: malformed file record")
        total += len(value[1])
        if len(value[1]) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
            raise Refused("skill tree exceeds the size limit")
        key = fold(path)
        if key in seen:
            raise Refused(f"{path}: case/unicode-colliding path")
        seen.add(key)
        parts = key.split("/")
        dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
    if seen & dirs:
        raise Refused("a path is both a file and a directory")
    return files


def check_digests(entry: dict, files: dict) -> dict[str, tuple[bool, bytes]]:
    check_files(files)
    if "SKILL.md" not in files:
        raise Refused(f"{entry['id']}: SKILL.md missing from the tree")
    if sha256_hex(files["SKILL.md"][1]) != entry["skill_md_sha256"]:
        raise Refused(f"{entry['id']}: skill_md_sha256 mismatch")
    if tree_digest(files) != entry["tree_sha256"]:
        raise Refused(f"{entry['id']}: tree_sha256 mismatch (modified, extra, missing file or exec bit)")
    return files


def fetch(fetcher: object, entry: dict) -> dict:
    directory = entry["path"].rsplit("/", 1)[0]
    try:
        files = fetcher.skill_files(entry["repository"], entry["commit"], directory)
    except Exception as exc:  # fetcher output is untrusted; any failure is a closed refusal
        raise Refused(f"{entry['id']}: fetch failed: {exc}") from exc
    return check_digests(entry, files)


def scan_tree(root: Path) -> tuple[dict[str, tuple[bool, bytes]], list[str]]:
    """Read an on-disk tree without following links; non-regular entries are reported, not read."""
    files: dict[str, tuple[bool, bytes]] = {}
    problems: list[str] = []

    def walk(directory: Path, prefix: str) -> None:
        with os.scandir(directory) as entries:
            for item in sorted(entries, key=lambda e: e.name):
                rel, mode = prefix + item.name, item.stat(follow_symlinks=False).st_mode
                if stat.S_ISDIR(mode):
                    walk(Path(item.path), rel + "/")
                elif stat.S_ISREG(mode):
                    fd = os.open(item.path, os.O_RDONLY | os.O_NOFOLLOW)
                    with os.fdopen(fd, "rb") as handle:
                        files[rel] = (bool(mode & 0o100), handle.read())
                else:
                    problems.append(f"symlink or non-regular file: {rel}")

    if root.is_symlink() or not root.is_dir():
        return files, [f"not a plain directory: {root.name}"]
    walk(root, "")
    return files, problems


def metadata(files: dict) -> dict:
    return {path: {"sha256": sha256_hex(data), "exec": ex} for path, (ex, data) in sorted(files.items())}


def diff_files(old: dict, new: dict) -> list[str]:
    """old: lock metadata {path: {sha256, exec}}; new: fetched {path: (exec, bytes)}."""
    lines = [f"added: {p}" for p in sorted(set(new) - set(old))]
    lines += [f"removed: {p}" for p in sorted(set(old) - set(new))]
    for path in sorted(set(old) & set(new)):
        if old[path]["sha256"] != sha256_hex(new[path][1]):
            lines.append(f"changed: {path}")
        if old[path]["exec"] != new[path][0]:
            lines.append(f"exec bit: {path} ({'x' if old[path]['exec'] else '-'} -> {'x' if new[path][0] else '-'})")
    return lines


def local_problems(rec: dict, files: dict, scan_problems: list[str]) -> list[str]:
    problems = list(scan_problems)
    meta = rec["files"]
    problems += [f"missing: {p}" for p in sorted(set(meta) - set(files))]
    problems += [f"extra: {p}" for p in sorted(set(files) - set(meta))]
    for path in sorted(set(meta) & set(files)):
        if meta[path]["sha256"] != sha256_hex(files[path][1]):
            problems.append(f"modified: {path}")
        elif meta[path]["exec"] != files[path][0]:
            problems.append(f"exec bit changed: {path}")
    if not problems and tree_digest(files) != rec["tree_sha256"]:
        problems.append("tree digest mismatch")
    return problems


# ---------------------------------------------------------------- disclosure and plan

def allowed_tools(skill_md: bytes) -> str | None:
    lines = skill_md.decode("utf-8", "replace").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    found: list[str] = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.startswith("allowed-tools:"):
            found = [line]
        elif found and line.startswith((" ", "\t", "- ")):
            found.append(line)
        else:
            if found:
                break
    return "\n".join(found) or None


def disclose(files: dict) -> None:
    say("Permission disclosure (informational):")
    tools = allowed_tools(files["SKILL.md"][1])
    say("  " + (tools.replace("\n", "\n  ") if tools else "allowed-tools: (not declared in SKILL.md frontmatter)"))
    executable = [p for p, (ex, _) in sorted(files.items()) if ex]
    scripts = [p for p, (_, d) in sorted(files.items()) if Path(p).suffix.lower() in SCRIPT_SUFFIXES or d.startswith(b"#!")]
    others = [p for p in sorted(files) if p != "SKILL.md"]
    say(f"  executable-bit files: {', '.join(executable) or 'none'}")
    say(f"  script-like files: {', '.join(scripts) or 'none'}")
    say(f"  files besides SKILL.md: {', '.join(others) or 'none'}")
    for label, pattern in (("network", NETWORK), ("credential/secret", CREDENTIAL)):
        hits = [p for p, (_, d) in sorted(files.items()) if pattern.search(d.decode("utf-8", "replace"))]
        say(f"  heuristic {label} references in: {', '.join(hits) or 'none found'}")
    say(f"  {INFORMATIONAL}")


def print_plan(entry: dict, files: dict, trusted: bool, reason: str) -> None:
    say(f"Skill {entry['id']} ({entry['repository']}@{entry['commit']})")
    say(f"  skill_md_sha256: {entry['skill_md_sha256']}")
    say(f"  tree_sha256: {entry['tree_sha256']}")
    say(f"  maturity: {entry['maturity']}; evidence: {entry['evidence']}")
    say(f"  informational evaluation: trusted={str(trusted).lower()} ({reason}); digests verified against the fetched bytes")
    say(f"Files to write under .agents/skills/{skill_name(entry)}/ ({len(files)}):")
    for path, (ex, data) in sorted(files.items()):
        say(f"  {path}  {len(data)} bytes  {'executable' if ex else 'regular'}")
    disclose(files)
    say("No .claude/skills adapter is written; add one by hand if your runtime needs it (docs/agent-skills.md).")


# ---------------------------------------------------------------- lock

def new_lock() -> dict:
    return {"schema_version": LOCK_SCHEMA, "skills": {}}


def check_record(name: str, rec: object, allow_previous: bool = True) -> None:
    where = f"lock skill {name!r}"
    if not isinstance(rec, dict):
        raise Refused(f"{where}: not an object")
    strings = ("id", "repository", "path", "version", "maturity", "trust_reason", "installed_at", "source")
    if any(not isinstance(rec.get(k), str) for k in strings) or not isinstance(rec.get("trusted"), bool):
        raise Refused(f"{where}: malformed fields")
    if not (isinstance(rec.get("commit"), str) and SHA40.fullmatch(rec["commit"])):
        raise Refused(f"{where}: commit must be a 40-hex SHA")
    if not all(isinstance(rec.get(k), str) and SHA64.fullmatch(rec[k]) for k in ("skill_md_sha256", "tree_sha256")):
        raise Refused(f"{where}: digests must be sha256 hex")
    files = rec.get("files")
    if not isinstance(files, dict) or not files:
        raise Refused(f"{where}: files metadata missing")
    for path, meta in files.items():
        check_path(path)
        if not (isinstance(meta, dict) and isinstance(meta.get("sha256"), str) and isinstance(meta.get("exec"), bool)):
            raise Refused(f"{where}: malformed file metadata")
    if allow_previous:
        previous = rec.get("previous")
        if previous is not None:
            check_record(name, previous, allow_previous=False)
    elif "previous" in rec:
        raise Refused(f"{where}: nested previous generation")


def read_lock(path: Path) -> dict:
    if not path.exists():
        return new_lock()
    doc = V.load_json(path)
    if not isinstance(doc, dict) or doc.get("schema_version") != LOCK_SCHEMA:
        raise Refused(f"{path}: unknown or missing lock schema_version (expected {LOCK_SCHEMA})")
    skills = doc.get("skills")
    if not isinstance(skills, dict) or set(doc) != {"schema_version", "skills"}:
        raise Refused(f"{path}: malformed lock")
    for name, rec in skills.items():
        if not NAME.fullmatch(name):
            raise Refused(f"{path}: invalid skill name {name!r}")
        check_record(name, rec)
    return doc


def _write_lock(lock_path: Path, doc: dict, tmp_dir: Path) -> None:
    tmp = tmp_dir / "skills.lock.json.new"
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, lock_path)


def make_record(entry: dict, files: dict, trusted: bool, reason: str, source: str, previous: dict | None) -> dict:
    return {
        "id": entry["id"], "repository": entry["repository"], "path": entry["path"], "commit": entry["commit"],
        "skill_md_sha256": entry["skill_md_sha256"], "tree_sha256": entry["tree_sha256"],
        "version": entry["version"], "maturity": entry["maturity"],
        "trusted": trusted, "trust_reason": reason,
        "installed_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": source, "files": metadata(files), "previous": previous,
    }


# ---------------------------------------------------------------- target filesystem

class Paths:
    def __init__(self, target: Path) -> None:
        self.target = target
        self.agents = target / ".agents"
        self.skills = self.agents / "skills"
        self.lock = self.agents / "skills.lock.json"
        self.backup_root = self.agents / ".skill-backup"

    def check(self) -> None:
        if not self.target.is_dir():
            raise Refused(f"target {self.target} is not a directory")
        for path in (self.agents, self.skills, self.backup_root):
            if path.is_symlink() or (path.exists() and not path.is_dir()):
                raise Refused(f"{path} must be a real directory, not a symlink or file")
        if self.lock.is_symlink() or (self.lock.exists() and not self.lock.is_file()):
            raise Refused(f"{self.lock} must be a regular file")

    def taken(self, name: str) -> bool:
        return self.skills.is_dir() and any(fold(e) == name for e in os.listdir(self.skills))

    def clean_stale(self) -> None:
        if not self.agents.is_dir():
            return
        stale = [i for i in sorted(self.agents.iterdir()) if i.name.startswith(".staging-")]
        for item in stale:  # refuse before deleting anything: old/ or oldbak/ may be the only copy of an installed tree
            if not item.is_symlink() and any(os.path.lexists(item / held) for held in ("old", "oldbak")):
                raise Refused(f"{item} holds a displaced skill tree (old/ or oldbak/) from an interrupted run; "
                              "recover it manually, then delete the directory; nothing was removed")
        for item in stale:
            if item.is_symlink() or not item.is_dir():
                item.unlink()
            else:
                shutil.rmtree(item)
            say(f"removed stale staging leftover {item.name} from an interrupted run")


def _write_tree(dest: Path, files: dict) -> None:
    dest.mkdir()
    for path, (ex, data) in sorted(files.items()):
        file = dest / path
        file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(file, 0o755 if ex else 0o644)


def publish(paths: Paths, name: str, files: dict, expected_tree: str, new_lock_doc: dict, *, replace: bool, backup: bool) -> None:
    """Stage, verify the staged bytes, then swap by rename; any failure restores the prior state exactly.

    replace: an installed tree exists and is displaced. backup: keep it as the one-generation backup
    (update); otherwise the backup is consumed and the displaced tree discarded (rollback).
    """
    undo: list = []
    created: list[Path] = []
    keep_stage = False
    dest, bak = paths.skills / name, paths.backup_root / name
    paths.check()
    for directory in (paths.agents, paths.skills) + ((paths.backup_root,) if backup else ()):
        if not directory.exists():
            directory.mkdir()
            created.append(directory)
    stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=paths.agents))
    try:
        _write_tree(stage / "new", files)
        staged, problems = scan_tree(stage / "new")
        if problems or tree_digest(staged) != expected_tree:
            raise Refused("staged tree does not match the verified digest; nothing published")
        if replace:
            os.rename(dest, stage / "old")
            undo.append(lambda: os.rename(stage / "old", dest))
        elif os.path.lexists(dest) or paths.taken(name):
            raise Refused(f"{dest} appeared during staging; refusing to overwrite")
        os.rename(stage / "new", dest)
        undo.append(lambda: os.rename(dest, stage / "new"))
        if os.path.lexists(bak):
            os.rename(bak, stage / "oldbak")
            undo.append(lambda: os.rename(stage / "oldbak", bak))
        if backup:
            os.rename(stage / "old", bak)
            undo.append(lambda: os.rename(bak, stage / "old"))
        _write_lock(paths.lock, new_lock_doc, stage)
    except BaseException as original:
        failures = []
        for step in reversed(undo):  # every step gets its own try: one failed step must not skip the rest
            try:
                step()
            except Exception as exc:
                failures.append(str(exc))
        if failures:
            keep_stage = True  # the staging dir may hold the only copy of a displaced tree: keep it
            kept = stage
            try:  # a .recovery-* name is never touched by clean_stale
                kept = paths.agents / f".recovery-{datetime.datetime.now(datetime.timezone.utc):%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"
                os.rename(stage, kept)
            except OSError:
                kept = stage
            raise OSError(f"publish failed ({original}) and the undo was incomplete ({'; '.join(failures)}); "
                          f"kept for manual recovery at {kept}") from original
        shutil.rmtree(stage, ignore_errors=True)
        for directory in reversed(created):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    finally:
        if not keep_stage:
            shutil.rmtree(stage, ignore_errors=True)


def confirm(args: argparse.Namespace) -> None:
    if args.yes:
        return
    if sys.stdin.isatty() and input("Proceed with the install shown above? [y/N] ").strip().lower() == "y":
        return
    raise Refused("confirmation required: review the disclosure above, then re-run with --yes")


# ---------------------------------------------------------------- snapshot

def raw_dir(root: Path) -> dict[str, bytes]:
    raw: dict[str, bytes] = {}
    total = 0

    def walk(directory: Path, prefix: str) -> None:
        with os.scandir(directory) as entries:
            for item in entries:
                mode = item.stat(follow_symlinks=False).st_mode
                if stat.S_ISDIR(mode):
                    walk(Path(item.path), prefix + item.name + "/")
                elif stat.S_ISREG(mode):
                    nonlocal total
                    size = item.stat(follow_symlinks=False).st_size
                    total += size
                    if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES or len(raw) >= MAX_FILES + 2:
                        raise Refused("snapshot exceeds the size limit")  # checked before reading
                    raw[prefix + item.name] = Path(item.path).read_bytes()
                else:
                    raise Refused(f"snapshot contains a symlink or non-regular file: {prefix + item.name}")

    if root.is_symlink() or not root.is_dir():
        raise Refused(f"snapshot {root} is not a plain directory")
    walk(root, "")
    return raw


def raw_tar(path: Path) -> dict[str, bytes]:
    raw: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(path, "r:") as tar:  # members are read into memory; nothing is extracted to disk
            for member in tar:
                name = member.name.rstrip("/")
                check_path(name)
                if member.isdir():
                    continue
                if not member.isreg():
                    raise Refused(f"snapshot tar member {name!r} is a link or special file")
                if name in raw or member.size > MAX_FILE_BYTES:
                    raise Refused(f"snapshot tar member {name!r} is duplicated or too large")
                total += member.size
                if len(raw) >= MAX_FILES + 2 or total > MAX_TOTAL_BYTES:
                    raise Refused("snapshot exceeds the size limit")
                raw[name] = tar.extractfile(member).read()
    except tarfile.TarError as exc:
        raise Refused(f"snapshot is not a readable plain tar: {exc}") from exc
    return raw


def read_snapshot(path: Path) -> tuple[dict, dict[str, dict]]:
    """Fail closed on any disagreement; returns (catalog subset, {id: verified files})."""
    raw = raw_dir(path) if path.is_dir() else raw_tar(path)
    for name in raw:
        check_path(name)
    try:
        catalog = check_catalog(json.loads(raw["catalog.json"]))
        manifest = json.loads(raw["manifest.json"])
    except (KeyError, ValueError) as exc:
        raise Refused(f"snapshot catalog.json/manifest.json missing or unreadable: {exc}") from exc
    if not (isinstance(manifest, dict) and manifest.get("schema_version") == SNAPSHOT_SCHEMA and isinstance(manifest.get("entries"), list)):
        raise Refused(f"snapshot manifest must declare {SNAPSHOT_SCHEMA}")
    by_id = {e["id"]: e for e in catalog["entries"]}
    manifest_ids = [m.get("id") for m in manifest["entries"] if isinstance(m, dict)]
    if sorted(manifest_ids) != sorted(by_id):
        raise Refused("snapshot manifest and catalog list different skills")
    trees: dict[str, dict] = {}
    claimed = {"catalog.json", "manifest.json"}
    for item in manifest["entries"]:
        entry = by_id[item["id"]]
        if any(item.get(k) != entry[k] for k in ("commit", "skill_md_sha256", "tree_sha256")) or not isinstance(item.get("files"), dict):
            raise Refused(f"{item['id']}: manifest disagrees with the snapshot catalog")
        prefix = f"skills/{entry['id']}/"
        actual = {n[len(prefix):] for n in raw if n.startswith(prefix)}
        if actual != set(item["files"]):
            raise Refused(f"{entry['id']}: snapshot files differ from the manifest (missing or unlisted file)")
        files = {}
        for rel, meta in item["files"].items():
            if not (isinstance(meta, dict) and isinstance(meta.get("exec"), bool)) or sha256_hex(raw[prefix + rel]) != meta.get("sha256"):
                raise Refused(f"{entry['id']}: {rel} does not match the manifest")
            files[rel] = (meta["exec"], raw[prefix + rel])
        trees[entry["id"]] = check_digests(entry, files)
        claimed.update(prefix + rel for rel in files)
    stray = sorted(set(raw) - claimed)
    if stray:
        raise Refused(f"snapshot contains unlisted paths: {', '.join(stray[:5])}")
    return catalog, trees


def cmd_snapshot(args, fetcher, out) -> int:
    source = Source(args, fetcher, out)
    doc = source.catalog
    entries = []
    for skill_id in args.id:
        entry = find_entry(doc, skill_id)
        trusted, reason = gate(entry, args.allow_untrusted)
        trusted, reason = check_evidence(source, entry, trusted, reason, args.allow_untrusted)
        if not trusted:
            print(V.one_line(f"WARNING: {entry['id']}: not trusted ({reason}); the snapshot does not record this, "
                             "and an offline install decides trust from the local catalog alone"), file=sys.stderr)
        entries.append(entry)
    entries.sort(key=lambda e: e["id"])
    dest = Path(args.out)
    if os.path.lexists(dest):
        raise Refused(f"{dest} already exists; refusing to overwrite")
    trees = {e["id"]: fetch(fetcher, e) for e in entries}
    manifest = {"schema_version": SNAPSHOT_SCHEMA, "entries": [
        {"id": e["id"], "commit": e["commit"], "skill_md_sha256": e["skill_md_sha256"], "tree_sha256": e["tree_sha256"],
         "files": metadata(trees[e["id"]])} for e in entries]}
    members: dict[str, tuple[bool, bytes]] = {
        "catalog.json": (False, (json.dumps({**doc, "entries": entries}, indent=2, sort_keys=True) + "\n").encode()),
        "manifest.json": (False, (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()),
    }
    for e in entries:
        members.update({f"skills/{e['id']}/{rel}": value for rel, value in trees[e["id"]].items()})
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.suffix == ".tar":
        fd, tmp = tempfile.mkstemp(prefix=".snapshot-", suffix=".tar", dir=dest.parent)
        try:
            with os.fdopen(fd, "wb") as handle, tarfile.open(fileobj=handle, mode="w") as tar:
                for name, (ex, data) in sorted(members.items()):
                    info = tarfile.TarInfo(name)
                    info.size, info.mode, info.mtime = len(data), 0o755 if ex else 0o644, 0
                    tar.addfile(info, io.BytesIO(data))
            os.rename(tmp, dest)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    else:
        tmp = Path(tempfile.mkdtemp(prefix=".snapshot-", dir=dest.parent))
        try:
            _write_tree(tmp / "snapshot", members)
            os.rename(tmp / "snapshot", dest)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    say(f"Snapshot of {len(entries)} skill(s) written to {dest}.")
    say("A snapshot is integrity-checked against its own manifest and catalog, not authenticated; trust comes from the catalog you review.")
    return 0


class Source:
    """Where verified skill bytes come from: the injected fetcher, or a verified snapshot (offline)."""

    def __init__(self, args, fetcher, out) -> None:
        self.fetcher, self.trees = fetcher, None
        # D-4: the trust root is always the LOCAL catalog (--catalog or the default); a snapshot supplies
        # bytes only, and its catalog subset must agree with the local one on the pinned content.
        self.catalog = load_catalog(args)
        if getattr(args, "from_snapshot", None):
            snapshot_catalog, self.trees = read_snapshot(Path(args.from_snapshot))
            say("Source: offline snapshot. It is integrity-checked, not authenticated; the fetcher is not used.")
            local = {e["id"]: e for e in self.catalog["entries"]}
            for entry in snapshot_catalog["entries"]:
                if entry["id"] in local and any(local[entry["id"]][k] != entry[k] for k in PIN_FIELDS):
                    raise Refused(f"{entry['id']}: snapshot catalog disagrees with the local catalog on the pinned content (stale or foreign snapshot)")

    def files(self, entry: dict) -> dict:
        if self.trees is None:
            return fetch(self.fetcher, entry)
        if entry["id"] not in self.trees:
            raise Refused(f"{entry['id']}: not in the snapshot")
        return check_digests(entry, self.trees[entry["id"]])

    @property
    def label(self) -> str:
        return "snapshot" if self.trees is not None else "gh"


# ---------------------------------------------------------------- commands

def cmd_plan(args, fetcher, out) -> int:
    source = Source(args, fetcher, out)
    entry = find_entry(source.catalog, args.id)
    trusted, reason = gate(entry, args.allow_untrusted)
    paths = Paths(Path(args.target))
    paths.check()
    if paths.taken(skill_name(entry)) and skill_name(entry) not in read_lock(paths.lock)["skills"]:
        raise Refused(f"{paths.skills / skill_name(entry)} exists and is not recorded in the lock; refusing to overwrite")
    trusted, reason = check_evidence(source, entry, trusted, reason, args.allow_untrusted)
    print_plan(entry, source.files(entry), trusted, reason)
    say("Plan only: nothing was written.")
    return 0


def cmd_install(args, fetcher, out) -> int:
    source = Source(args, fetcher, out)
    entry = find_entry(source.catalog, args.id)
    trusted, reason = gate(entry, args.allow_untrusted)
    name, paths = skill_name(entry), Paths(Path(args.target))
    paths.check()
    lock = read_lock(paths.lock)
    if name in lock["skills"]:
        raise Refused(f"{name} is already installed (commit {lock['skills'][name]['commit'][:12]}); use update")
    if paths.taken(name):
        raise Refused(f"{paths.skills / name} exists and is not recorded in the lock; refusing to overwrite a source-owned skill")
    files = source.files(entry)
    trusted, reason = check_evidence(source, entry, trusted, reason, args.allow_untrusted)
    print_plan(entry, files, trusted, reason)
    confirm(args)
    paths.clean_stale()
    lock["skills"][name] = make_record(entry, files, trusted, reason, source.label, None)
    publish(paths, name, files, entry["tree_sha256"], lock, replace=False, backup=False)
    say(f"Installed {entry['id']}@{entry['commit'][:12]} (trusted={str(trusted).lower()}) into {paths.skills / name}.")
    say("Advice: add .agents/.skill-backup/ to .gitignore (this tool never edits it); commit skills.lock.json with the skill.")
    return 0


def installed_record(paths: Paths, lock: dict, entry: dict) -> tuple[str, dict, dict]:
    name = skill_name(entry)
    rec = lock["skills"].get(name)
    if rec is None or rec["id"] != entry["id"]:
        raise Refused(f"{entry['id']} is not installed through this tool")
    files, problems = scan_tree(paths.skills / name)
    found = local_problems(rec, files, problems)
    if found:
        raise Refused(f"{name} differs from the lock ({'; '.join(found[:3])}); run verify and resolve it first")
    return name, rec, files


def cmd_update(args, fetcher, out) -> int:
    source = Source(args, fetcher, out)
    entry = find_entry(source.catalog, args.id)
    trusted, reason = gate(entry, args.allow_untrusted)
    paths = Paths(Path(args.target))
    paths.check()
    lock = read_lock(paths.lock)
    name, rec, _ = installed_record(paths, lock, entry)
    if entry["commit"] == rec["commit"]:
        if entry["tree_sha256"] != rec["tree_sha256"]:
            raise Refused(f"{entry['id']}: the catalog changed digests for the already installed immutable commit; investigate")
        say(f"{entry['id']} is already at the catalog commit {entry['commit'][:12]}; nothing to do.")
        return 0
    files = source.files(entry)
    trusted, reason = check_evidence(source, entry, trusted, reason, args.allow_untrusted)
    say(f"Update {entry['id']}: {rec['commit']} -> {entry['commit']}")
    say(f"  tree_sha256: {rec['tree_sha256']} -> {entry['tree_sha256']}")
    say("File changes:")
    for line in diff_files(rec["files"], files) or ["(none)"]:
        say(f"  {line}")
    print_plan(entry, files, trusted, reason)
    if args.approve_commit != entry["commit"]:
        say(f"Dry run: nothing was changed. Review the diff, then re-run with --approve-commit {entry['commit']}")
        return 2
    paths.clean_stale()
    previous = {k: v for k, v in rec.items() if k != "previous"}
    lock["skills"][name] = make_record(entry, files, trusted, reason, source.label, previous)
    publish(paths, name, files, entry["tree_sha256"], lock, replace=True, backup=True)
    say(f"Updated {entry['id']} to {entry['commit'][:12]}; previous generation kept for rollback.")
    return 0


def cmd_rollback(args, fetcher, out) -> int:
    doc = load_catalog(args)
    entry = find_entry(doc, args.id)
    if entry.get("revoked"):
        gate(entry, True)  # raises: revoked has no override
    paths = Paths(Path(args.target))
    paths.check()
    lock = read_lock(paths.lock)
    name, rec, _ = installed_record(paths, lock, entry)
    previous = rec["previous"]
    if previous is None:
        raise Refused(f"{name}: no previous generation to roll back to")
    backup_files, problems = scan_tree(paths.backup_root / name)
    if problems or local_problems(previous, backup_files, []) or "SKILL.md" not in backup_files \
            or sha256_hex(backup_files["SKILL.md"][1]) != previous["skill_md_sha256"]:
        raise Refused(f"{name}: backup does not match the previous generation recorded in the lock; refusing")
    check_files(backup_files)
    paths.clean_stale()
    # The previous generation is trusted by the lock only; the current catalog does not vouch for it unless it
    # still pins exactly that content and passes the evaluation.
    pinned = all(entry[k] == previous[k] for k in PIN_FIELDS if k in previous) and not entry.get("revoked")
    now_trusted, now_reason = evaluate_trusted(entry)
    trusted_now = pinned and now_trusted and previous["trusted"]
    reason = previous["trust_reason"] if trusted_now else ("previous generation, not pinned by the current catalog" if not pinned else now_reason if not now_trusted else previous["trust_reason"])
    restored = dict(previous, previous=None, trusted=trusted_now, trust_reason=reason)
    lock["skills"][name] = restored
    publish(paths, name, backup_files, previous["tree_sha256"], lock, replace=True, backup=False)
    say(f"Rolled {name} back to {previous['commit'][:12]} (trusted={str(trusted_now).lower()}); no previous generation remains.")
    if not pinned:
        say("Note: this is the previous generation, not pinned by the current catalog; verify will report it as UNPINNED.")
    return 0


def cmd_verify(args, fetcher, out) -> int:
    doc = load_catalog(args)
    paths = Paths(Path(args.target))
    paths.check()
    lock = read_lock(paths.lock)
    if not lock["skills"]:
        say("No skills recorded in the lock; nothing to verify.")
        return 0
    entries = {e["id"]: e for e in doc["entries"]}
    findings: list[tuple[str, str, str]] = []
    for name, rec in sorted(lock["skills"].items()):
        files, problems = scan_tree(paths.skills / name)
        findings += [(name, "LOCAL-MODIFIED", p) for p in local_problems(rec, files, problems)]
        entry = entries.get(rec["id"])
        if entry is None:
            findings.append((name, "UNPINNED", "no longer listed in the catalog"))
            continue
        if name != skill_name(entry):
            findings.append((name, "LOCK-KEY", f"lock key and directory {name!r} differ from the catalog skill name {skill_name(entry)!r}"))
        if entry.get("revoked"):
            findings.append((name, "REVOKED", f"{entry['revoked']['reason']} ({entry['revoked']['date']})"))
        if entry["commit"] != rec["commit"]:
            findings.append((name, "UNPINNED", f"catalog pins {entry['commit'][:12]}, installed {rec['commit'][:12]}"))
        elif any(entry[k] != rec[k] for k in ("skill_md_sha256", "tree_sha256")):
            findings.append((name, "DIGEST-DRIFT", "catalog digests differ from the lock at the same commit"))
        trusted, reason = evaluate_trusted(entry)
        if not entry.get("revoked") and (not rec["trusted"] or not trusted):
            findings.append((name, "UNTRUSTED", reason if not trusted else rec["trust_reason"]))
    for name, code, detail in findings:
        say(f"{code} {name}: {detail}")
    say(f"verify: {len(lock['skills'])} skill(s) checked, {len(findings)} finding(s).")
    return 1 if findings else 0


# ---------------------------------------------------------------- cli

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--target", default=".", help="target repository root (default: current directory)")
    common.add_argument("--catalog", type=Path, help="catalog file, the trust root for trust, revocation and pins (default: this repo's portfolio/skill-catalog.json); with --from-snapshot the snapshot supplies bytes only and must agree with it")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_: str, *, untrusted=False, snapshot=False, many=False) -> argparse.ArgumentParser:
        p = sub.add_parser(name, parents=[common], help=help_)
        if many:
            p.add_argument("--id", action="append", required=True, help="catalog id (repeatable)")
        elif name != "verify":
            p.add_argument("--id", required=True, help="catalog id, <repo>/<skill>")
        if untrusted:
            p.add_argument("--allow-untrusted", action="store_true", help="allow a skill that fails the trusted evaluation; install/update record trusted: false, snapshot only warns (never overrides revocation)")
        if snapshot:
            p.add_argument("--from-snapshot", metavar="PATH", help="read only from this snapshot directory or .tar (offline, fails closed)")
        return p

    add("plan", "show what an install would do and why it may be refused (read-only)", untrusted=True, snapshot=True)
    add("install", "install a catalog-pinned skill", untrusted=True, snapshot=True).add_argument("--yes", action="store_true", help="confirm after reviewing the disclosure")
    add("update", "move an installed skill to the catalog's current pin", untrusted=True, snapshot=True).add_argument("--approve-commit", metavar="SHA", help="the new commit you reviewed; without it, a dry run")
    add("rollback", "restore the previous generation from the local backup")
    add("verify", "re-check installed skills against the lock and the current catalog (read-only)")
    add("snapshot", "export pinned skills for offline install", untrusted=True, many=True).add_argument("--out", required=True, help="new directory, or a path ending in .tar")
    return parser


def main(argv: list[str] | None = None, fetcher: object | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = {"plan": cmd_plan, "install": cmd_install, "update": cmd_update, "rollback": cmd_rollback, "verify": cmd_verify, "snapshot": cmd_snapshot}[args.command]
    try:
        return handler(args, fetcher or V.GhFetcher(), sys.stdout)
    except Refused as exc:
        print(safe_text(f"REFUSED: {exc}"), file=sys.stderr)
    except (ValueError, OSError, KeyError) as exc:
        print(safe_text(f"ERROR: {exc}"), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
