#!/usr/bin/env python3
"""Mark reviewed ontology entries as certified, for a maintainer to run and commit.

Certification is a maintainer's semantic review (docs/ontology.md#certification): only a
maintainer moves an entry to `certified`, in a reviewed pull request, and no AI lane marks
anything certified. This script only does the typing. It never commits, pushes or opens a
pull request; the maintainer who runs it reviews the diff and opens the pull request.

It walks `ontology/concepts.json`, `ontology/relations.json` and
`ontology/vocabularies/*.json`, and sets `certification` to
`{status: certified, by, date, note}` on every `proposed` entry except:

  - entries on the hold list (HOLD below, or --hold), which stay `proposed`;
  - entries that are already `certified` or `deprecated`, which are left as they are.

Safety checks, all before anything is written:

  - `--by` is required and has no default; a bot or AI name is refused.
  - every hold entry must exist; a hold entry that is no longer `usage: reserved` stops the
    run, because it needs its own review first.
  - a `usage: reserved` entry that is not on the hold list stops the run.
  - the number of entries to certify must equal `--expect` (default 147, the count in the
    2026-12 review list). Use `--expect N` after the list changes.

Files are rewritten with the same layout the repository uses (2-space JSON, UTF-8, final
newline), so the diff touches only the certification fields. Regenerate the wiki afterwards
with `cargo run --locked -q -- ontology export` (the index and pages show certification).

Exit codes: 0 done (or dry run passed), 1 a check failed and nothing was written, 2 bad arguments.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Reserved relationship types: no edge in relationships.json uses them yet. Certify each one
# in the pull request that adds its first edge. Each appears twice: once in relations.json and
# once in the relationship-type vocabulary.
HOLD_IDS = ("depends-on", "implements", "control-surface", "security-impact")
HOLD = {("relations", i) for i in HOLD_IDS} | {("relationship-type", i) for i in HOLD_IDS}

DEFAULT_EXPECT = 147
BOT_NAME = re.compile(r"(\[bot\]|\bbot\b|claude|anthropic|copilot|codex|gpt|\bai\b|agent)", re.I)


class CheckFailed(Exception):
    pass


def load_sources(root: Path) -> list[tuple[Path, str, str, dict]]:
    """Return (path, source name, list key, parsed document) for every ontology file."""
    onto = root / "ontology"
    out = [
        (onto / "concepts.json", "concepts", "concepts"),
        (onto / "relations.json", "relations", "relations"),
    ]
    for path in sorted((onto / "vocabularies").glob("*.json")):
        out.append((path, path.stem, "terms"))
    docs = []
    for path, source, key in out:
        text = path.read_text(encoding="utf-8")
        doc = json.loads(text)
        if dump(doc) != text:
            raise CheckFailed(f"{path.relative_to(root)} is not in the repository's JSON layout; "
                              "rewriting it would change more than certification")
        if not isinstance(doc.get(key), list):
            raise CheckFailed(f"{path.relative_to(root)} has no `{key}` list")
        docs.append((path, source, key, doc))
    return docs


def dump(doc: dict) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def plan(docs, hold: set[tuple[str, str]]) -> tuple[list[tuple[str, str, dict]], list[str]]:
    """Return (entries to certify as (source, id, entry), notes) or raise CheckFailed."""
    targets, notes, problems = [], [], []
    seen = set()
    for _path, source, key, doc in docs:
        for entry in doc[key]:
            ref = (source, entry.get("id"))
            seen.add(ref)
            cert = entry.get("certification")
            if not isinstance(cert, dict):
                problems.append(f"{source}/{ref[1]}: no certification object")
                continue
            status = cert.get("status")
            reserved = entry.get("usage") == "reserved"
            if ref in hold:
                if not reserved:
                    problems.append(f"{source}/{ref[1]} is on the hold list but no longer "
                                    "`usage: reserved`; review it on its own, then drop it from the hold list")
                continue
            if status != "proposed":
                notes.append(f"skip {source}/{ref[1]}: already {status}")
                continue
            if reserved:
                problems.append(f"{source}/{ref[1]} is `usage: reserved` but not on the hold list")
                continue
            targets.append((source, ref[1], entry))
    for missing in sorted(hold - seen):
        problems.append(f"hold entry {missing[0]}/{missing[1]} not found")
    if problems:
        raise CheckFailed("\n".join(problems))
    return targets, notes


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--by", required=True, help="maintainer who reviewed the entries (GitHub login)")
    p.add_argument("--date", default=date.today().isoformat(), help="review date, YYYY-MM-DD (default today)")
    p.add_argument("--note", default=None, help="optional note stored on every certified entry")
    p.add_argument("--expect", type=int, default=DEFAULT_EXPECT,
                   help=f"number of entries that must be certified (default {DEFAULT_EXPECT})")
    p.add_argument("--hold", action="append", default=[], metavar="SOURCE/ID",
                   help="extra entry to keep proposed, e.g. domain/data (repeatable)")
    p.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    p.add_argument("--root", type=Path, default=ROOT, help="repository root (default: this checkout)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    by = args.by.strip()
    if not by:
        print("error: --by must name the maintainer", file=sys.stderr)
        return 2
    if BOT_NAME.search(by):
        print(f"error: --by {by!r} looks like a bot or AI; certification is a maintainer's review",
              file=sys.stderr)
        return 2
    try:
        when = date.fromisoformat(args.date).isoformat()
    except ValueError:
        print(f"error: --date {args.date!r} is not YYYY-MM-DD", file=sys.stderr)
        return 2
    hold = set(HOLD)
    for item in args.hold:
        source, sep, ident = item.partition("/")
        if not sep or not source or not ident:
            print(f"error: --hold {item!r} is not SOURCE/ID", file=sys.stderr)
            return 2
        hold.add((source, ident))

    try:
        docs = load_sources(args.root)
        # Extra --hold entries need not be reserved; only the built-in list is checked for that.
        targets, notes = plan(docs, {h for h in hold if h in HOLD})
        extra = hold - HOLD
        found = {(s, i) for s, i, _ in targets}
        for missing in sorted(extra - found):
            raise CheckFailed(f"--hold {missing[0]}/{missing[1]} is not a proposed entry")
        targets = [t for t in targets if (t[0], t[1]) not in extra]
    except CheckFailed as err:
        print(f"error: nothing written\n{err}", file=sys.stderr)
        return 1

    for line in notes:
        print(line)
    for source, ident, _ in targets:
        print(f"certify {source}/{ident}")
    print(f"{len(targets)} to certify, {len(hold)} held, by {by} on {when}")
    if len(targets) != args.expect:
        print(f"error: expected {args.expect} entries, found {len(targets)}; nothing written. "
              "Check the review list, then pass --expect.", file=sys.stderr)
        return 1
    if args.dry_run:
        print("dry run: nothing written")
        return 0

    for source, ident, entry in targets:
        entry["certification"] = {"status": "certified", "by": by, "date": when, "note": args.note}
    for path, _source, _key, doc in docs:
        text = dump(doc)
        if path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
    print("written. Next: cargo run --locked -q -- ontology export && cargo run --locked -q -- ontology validate")
    return 0


if __name__ == "__main__":
    sys.exit(main())
