#!/usr/bin/env python3
"""Write model-drafted narratives into the narrative blocks of wiki project pages.

`openforge ontology export` owns the facts block of every page and copies the narrative
block unchanged. This script owns nothing else: it replaces a project page's narrative block
only while that block is still the export's placeholder or an earlier unreviewed draft, so
prose a person has reviewed (the draft line removed) is never overwritten.

Drafts come from `research.py --wiki-drafts` as `<project-id>.json` files:
{"project", "repository", "commit", "model", "text"}. Model text is untrusted: it is
sanitized and rejected when it could break the page structure.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

NARRATIVE_BEGIN = "<!-- BEGIN narrative -->"
NARRATIVE_END = "<!-- END narrative -->"
# Must match EMPTY_NARRATIVE in crates/openforge-ontology/src/wiki.rs.
EMPTY_NARRATIVE = (
    "_No narrative yet. A draft is proposed by the ontology research workflow and stays "
    "`proposed` until a person reviews it._"
)
DRAFT_PREFIX = "> **Draft (proposed):**"
MAX_CHARS = 6000
ID_PATTERN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")
COMMIT_PATTERN = re.compile(r"[0-9a-f]{7,40}")
MODEL_PATTERN = re.compile(r"[A-Za-z0-9._:@-]{1,100}")
REPOSITORY_PATTERN = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class DraftError(ValueError):
    """A draft or a page that cannot be used."""


def sanitize(text: str) -> str:
    """Return model text that is safe inside a narrative block, or raise DraftError."""
    if not isinstance(text, str):
        raise DraftError("draft text is not a string")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    if "<!--" in text or "-->" in text:
        raise DraftError("draft text holds an unterminated HTML comment")
    # Raw HTML would render on GitHub; the narrative is Markdown only.
    text = text.replace("<", "&lt;")
    lines = []
    for line in text.splitlines():
        line = line.rstrip()
        # The page already has `# Title` and `## Narrative`; keep the draft below them.
        heading = re.match(r"(#{1,2})\s+(.*)", line)
        if heading:
            line = "### " + heading.group(2)
        if line.startswith(DRAFT_PREFIX):
            raise DraftError("draft text imitates the draft line")
        lines.append(line)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not body:
        raise DraftError("draft text is empty")
    if len(body) > MAX_CHARS:
        raise DraftError(f"draft text is {len(body)} characters, over the {MAX_CHARS} limit")
    return body


def draft_line(repository: str, commit: str, model: str) -> str:
    return (
        f"{DRAFT_PREFIX} written by `{model}` from `{repository}` at commit `{commit[:12]}`. "
        "Not reviewed: check each claim against the evidence paths, then delete this line."
    )


def narrative_span(page: str, name: str) -> tuple[list[str], int, int]:
    lines = page.split("\n")
    begins = [i for i, line in enumerate(lines) if line.strip() == NARRATIVE_BEGIN]
    ends = [i for i, line in enumerate(lines) if line.strip() == NARRATIVE_END]
    if len(begins) != 1 or len(ends) != 1 or begins[0] > ends[0]:
        raise DraftError(f"{name}: the narrative block needs exactly one begin and one end marker")
    return lines, begins[0], ends[0]


def replaceable(body: str) -> bool:
    """True for the export's placeholder, an empty block, or an earlier unreviewed draft."""
    body = body.strip()
    return body in ("", EMPTY_NARRATIVE) or body.startswith(DRAFT_PREFIX)


def apply(page: str, name: str, block: str) -> str | None:
    """Return the page with its narrative replaced, or None when a person's text is there."""
    lines, begin, end = narrative_span(page, name)
    if not replaceable("\n".join(lines[begin + 1 : end])):
        return None
    return "\n".join(lines[: begin + 1] + ["", block, ""] + lines[end:])


def load_draft(path: Path) -> dict:
    try:
        draft = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DraftError(f"{path.name}: unreadable draft: {exc}") from exc
    if not isinstance(draft, dict):
        raise DraftError(f"{path.name}: a draft must be a JSON object")
    checks = {
        "project": ID_PATTERN,
        "repository": REPOSITORY_PATTERN,
        "commit": COMMIT_PATTERN,
        "model": MODEL_PATTERN,
    }
    for key, pattern in checks.items():
        value = draft.get(key)
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise DraftError(f"{path.name}: missing or invalid {key!r}")
    if draft["project"] != path.stem:
        raise DraftError(f"{path.name}: project {draft['project']!r} does not match the file name")
    return draft


def apply_drafts(wiki_dir: Path, drafts_dir: Path) -> dict:
    """Apply every draft; per-draft problems are reported, not fatal."""
    report = {"written": [], "kept": [], "rejected": []}
    for path in sorted(drafts_dir.glob("*.json")):
        try:
            draft = load_draft(path)
            page_path = wiki_dir / "projects" / f"{draft['project']}.md"
            if not page_path.is_file():
                raise DraftError(f"{path.name}: no page {page_path.name} in wiki/projects")
            block = draft_line(draft["repository"], draft["commit"], draft["model"])
            block += "\n\n" + sanitize(draft["text"])
            page = page_path.read_text(encoding="utf-8")
            updated = apply(page, f"wiki/projects/{page_path.name}", block)
        except DraftError as exc:
            report["rejected"].append(str(exc))
            continue
        if updated is None:
            report["kept"].append(draft["project"])
        elif updated != page:
            page_path.write_text(updated, encoding="utf-8")
            report["written"].append(draft["project"])
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wiki-dir", type=Path, default=Path("wiki"))
    parser.add_argument("--drafts-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if not (args.wiki_dir / "projects").is_dir():
        print(f"ERROR: {args.wiki_dir}/projects is not a directory", file=sys.stderr)
        return 2
    if not args.drafts_dir.is_dir():
        print(f"ERROR: {args.drafts_dir} is not a directory", file=sys.stderr)
        return 2
    report = apply_drafts(args.wiki_dir, args.drafts_dir)
    print(f"written: {', '.join(report['written']) or 'none'}")
    print(f"kept (reviewed text): {', '.join(report['kept']) or 'none'}")
    for reason in report["rejected"]:
        print(f"rejected: {reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
