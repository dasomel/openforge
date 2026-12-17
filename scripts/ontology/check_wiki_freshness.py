#!/usr/bin/env python3
"""Warn about wiki narratives that are waiting for review or have fallen behind their facts.

Facts blocks carry no dates (D43), so the dates come from git history: the commit that last
changed a page's narrative block and the commit that last changed its facts block, following
the first-parent line so a merged pull request counts as one change on the day it landed.
Uncommitted changes count as today. Offline: it reads the repository and the pages, nothing else.

Warnings, by the narrative block's state:
  draft     the block starts with the draft line and has not changed for more than
            --draft-max-age-days (default 14): nobody has reviewed the model's text
  reviewed  the facts block changed in a later commit than the narrative, or the
            narrative has not changed for more than --review-max-age-days (default 180)
  none      the export placeholder or an empty block: counted, never warned

Exit codes (same contract as check-version-matrix.py):
  0  nothing due
  1  unusable input: a page without one facts and one narrative block, or no full git history
  3  only warnings
--warn-only prints every finding as a GitHub ::warning annotation and exits 0 (for ci.yml).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wiki_narrative import DRAFT_PREFIX, EMPTY_NARRATIVE, NARRATIVE_BEGIN, NARRATIVE_END  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PAGE_DIRS = ("projects", "capabilities", "relations", "concepts")
FACTS_BEGIN = "<!-- BEGIN facts"
FACTS_END = "<!-- END facts -->"
DRAFT_MAX_AGE_DAYS = 14
REVIEW_MAX_AGE_DAYS = 180
ZERO_BLOB = "0" * 40


class HistoryError(RuntimeError):
    """The repository history cannot answer the question."""


def block(text: str | None, begin: str, end: str) -> str | None:
    """Text between exactly one begin line and one end line, normalized like the export; else None."""
    if text is None:
        return None
    lines = text.split("\n")
    begins = [i for i, line in enumerate(lines) if line.strip().startswith(begin)]
    ends = [i for i, line in enumerate(lines) if line.strip() == end]
    if len(begins) != 1 or len(ends) != 1 or begins[0] > ends[0]:
        return None
    return "\n".join(line.rstrip() for line in lines[begins[0] + 1 : ends[0]]).strip()


def blocks(text: str | None) -> tuple[str | None, str | None]:
    return block(text, FACTS_BEGIN, FACTS_END), block(text, NARRATIVE_BEGIN, NARRATIVE_END)


def narrative_state(body: str) -> str:
    if body in ("", EMPTY_NARRATIVE):
        return "none"
    return "draft" if body.startswith(DRAFT_PREFIX) else "reviewed"


@dataclass(frozen=True)
class Change:
    """When a block last changed: `order` ranks commits on the first-parent line (higher is newer)."""

    order: float
    day: date


@dataclass
class Findings:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=lambda: {"none": 0, "draft": 0, "reviewed": 0})


def git(repo: Path, *args: str, stdin: bytes | None = None) -> bytes:
    result = subprocess.run(["git", "-C", str(repo), *args], input=stdin, capture_output=True)
    if result.returncode != 0:
        raise HistoryError(f"git {' '.join(args)}: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def read_blobs(repo: Path, ids: set[str]) -> dict[str, str]:
    """Read blobs with one `git cat-file --batch` call."""
    ordered = sorted(ids)
    if not ordered:
        return {}
    out = git(repo, "cat-file", "--batch", stdin="".join(f"{i}\n" for i in ordered).encode())
    blobs, at = {}, 0
    for blob_id in ordered:
        newline = out.index(b"\n", at)
        header = out[at:newline].split()
        if len(header) != 3:
            raise HistoryError(f"cannot read blob {blob_id}")
        size = int(header[2])
        blobs[blob_id] = out[newline + 1 : newline + 1 + size].decode("utf-8", errors="replace")
        at = newline + 1 + size + 1
    return blobs


def history(repo: Path, pathspec: str) -> dict[str, list[tuple[int, date, str, str]]]:
    """Per repository-relative path: (order, day, old blob, new blob) for each first-parent commit, newest first."""
    if git(repo, "rev-parse", "--is-shallow-repository").strip() == b"true":
        raise HistoryError("the clone is shallow; fetch the full history (actions/checkout fetch-depth: 0)")
    if subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", "HEAD"], capture_output=True).returncode:
        return {}
    log = git(
        repo, "log", "--first-parent", "-m", "--no-renames", "--raw", "--no-abbrev",
        "--format=commit %ct", "HEAD", "--", pathspec,
    ).decode()
    entries: list[tuple[date, list[tuple[str, str, str]]]] = []
    for line in log.splitlines():
        if line.startswith("commit "):
            stamp = datetime.fromtimestamp(int(line.split()[1]), tz=timezone.utc).date()
            entries.append((stamp, []))
        elif line.startswith(":") and entries:
            meta, path = line.split("\t", 1)
            fields = meta.split()
            entries[-1][1].append((path, fields[2], fields[3]))
    per_path: dict[str, list[tuple[int, date, str, str]]] = {}
    for index, (day, files) in enumerate(entries):
        order = len(entries) - index
        for path, old, new in files:
            per_path.setdefault(path, []).append((order, day, old, new))
    return per_path


def last_change(events, blobs: dict[str, str], now: date, current: str, pick) -> Change | None:
    """When the block `pick` extracts last changed; a difference from HEAD counts as today."""
    committed = pick(blobs.get(events[0][3])) if events and events[0][3] != ZERO_BLOB else None
    if current != committed:
        return Change(float("inf"), now)
    for order, day, old, new in events:
        before = pick(blobs.get(old)) if old != ZERO_BLOB else None
        after = pick(blobs.get(new)) if new != ZERO_BLOB else None
        if before != after:
            return Change(order, day)
    return None


def pages(wiki_dir: Path) -> list[Path]:
    found = [wiki_dir / "index.md"] if (wiki_dir / "index.md").is_file() else []
    for name in PAGE_DIRS:
        found.extend(sorted((wiki_dir / name).glob("*.md")))
    return found


def check(wiki_dir: Path, now: date, draft_max_age: int = DRAFT_MAX_AGE_DAYS,
          review_max_age: int = REVIEW_MAX_AGE_DAYS) -> Findings:
    f = Findings()
    wiki_dir = wiki_dir.resolve()
    try:
        repo = Path(git(wiki_dir, "rev-parse", "--show-toplevel").decode().strip())
        relative = wiki_dir.relative_to(repo).as_posix()
        per_path = history(repo, relative if relative != "." else ".")
        wanted = {blob for events in per_path.values() for _, _, old, new in events for blob in (old, new)}
        blobs = read_blobs(repo, wanted - {ZERO_BLOB})
    except (HistoryError, ValueError, OSError) as exc:
        f.errors.append(f"cannot read the wiki history: {exc}")
        return f

    for page in pages(wiki_dir):
        name = page.relative_to(wiki_dir).as_posix()
        text = page.read_text(encoding="utf-8")
        facts, narrative = blocks(text)
        if facts is None or narrative is None:
            f.errors.append(f"{name}: needs exactly one facts block and one narrative block")
            continue
        state = narrative_state(narrative)
        f.counts[state] += 1
        if state == "none":
            continue
        events = per_path.get(page.relative_to(repo).as_posix(), [])
        narrative_changed = last_change(events, blobs, now, narrative, lambda t: blocks(t)[1])
        facts_changed = last_change(events, blobs, now, facts, lambda t: blocks(t)[0])
        narrative_changed = narrative_changed or Change(float("inf"), now)
        age = (now - narrative_changed.day).days
        if state == "draft":
            if age > draft_max_age:
                f.warnings.append(
                    f"{name}: the narrative draft has waited {age} days for review (limit {draft_max_age}); "
                    "check it against the evidence and delete the draft line, or replace it"
                )
            continue
        if facts_changed and facts_changed.order > narrative_changed.order:
            f.warnings.append(
                f"{name}: the facts changed on {facts_changed.day}, after the narrative was last edited on "
                f"{narrative_changed.day}; re-read the narrative against the facts and edit it"
            )
        if age > review_max_age:
            f.warnings.append(
                f"{name}: the narrative was last edited {age} days ago (limit {review_max_age}); "
                "re-read it and edit it, even if only its review line"
            )
    return f


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wiki-dir", type=Path, default=ROOT / "wiki")
    parser.add_argument("--now", type=date.fromisoformat, default=None, help="evaluate as of this date (YYYY-MM-DD)")
    parser.add_argument("--draft-max-age-days", type=int, default=DRAFT_MAX_AGE_DAYS)
    parser.add_argument("--review-max-age-days", type=int, default=REVIEW_MAX_AGE_DAYS)
    parser.add_argument("--warn-only", action="store_true", help="annotate findings and exit 0")
    args = parser.parse_args(argv)
    if args.draft_max_age_days < 0 or args.review_max_age_days < 0:
        parser.error("age limits must not be negative")

    today = args.now or datetime.now(timezone.utc).date()
    findings = check(args.wiki_dir, today, args.draft_max_age_days, args.review_max_age_days)

    for message in findings.errors:
        print(f"::warning::{message}" if args.warn_only else f"ERROR: {message}")
    for message in findings.warnings:
        print(f"::warning::{message}" if args.warn_only else f"WARNING: {message}")
    counts = findings.counts
    print(
        f"wiki freshness checked as of {today}: narratives reviewed={counts['reviewed']} draft={counts['draft']} "
        f"none={counts['none']}; errors={len(findings.errors)} warnings={len(findings.warnings)}"
    )
    if args.warn_only:
        return 0
    if findings.errors:
        return 1
    return 3 if findings.warnings else 0


if __name__ == "__main__":
    sys.exit(main())
