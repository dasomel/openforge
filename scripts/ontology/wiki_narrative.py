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
import subprocess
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


FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
ATX_TOP_HEADING = re.compile(r" {0,3}#{1,2}(?:[ \t]+(.*?))?[ \t]*")
SETEXT_UNDERLINE = re.compile(r" {0,3}(?:=+|-+)[ \t]*")
NOT_A_PARAGRAPH = re.compile(r" {0,3}(?:[-*+>|]|\d+[.)])(?:\s|$)")
REFERENCE_DEFINITION = re.compile(r" {0,3}\[[^\]]+\]:")
CODE_SPAN_PLACEHOLDER = re.compile(r"\x00(\d+)\x00")
IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
BARE_URL = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]`'\"\x00]*[^\s<>()\[\]`'\"\x00.,;:!?]")


def code_spans(line: str) -> list[tuple[bool, str]]:
    """Split a line into (is_code, text) parts on backtick code spans."""
    parts, plain_start, at = [], 0, 0
    while (opening := re.compile(r"`+").search(line, at)) is not None:
        run = opening.group(0)
        closing = re.compile(r"(?<!`)" + run + r"(?!`)").search(line, opening.end())
        if closing is None:
            # An unmatched backtick run is literal text.
            at = opening.end()
            continue
        parts.append((False, line[plain_start : opening.start()]))
        parts.append((True, line[opening.start() : closing.end()]))
        plain_start = at = closing.end()
    parts.append((False, line[plain_start:]))
    return parts


def clean_prose(line: str) -> str:
    """Neutralize links, images and raw HTML in one prose line; code spans stay as written."""
    spans: list[str] = []
    masked = ""
    for is_code, part in code_spans(line):
        if is_code:
            spans.append(part)
            masked += f"\x00{len(spans) - 1}\x00"
        else:
            masked += part
    # The page links only what the facts block links; drafts carry no links or images.
    masked = IMAGE.sub(lambda m: m.group(1), masked)
    masked = LINK.sub(lambda m: m.group(1), masked)
    # Raw HTML would render on GitHub; the narrative is Markdown only.
    masked = masked.replace("<", "&lt;")
    # GitHub turns bare URLs into links; show them as code instead.
    masked = BARE_URL.sub(lambda m: f"`{m.group(0)}`", masked)
    return CODE_SPAN_PLACEHOLDER.sub(lambda m: spans[int(m.group(1))], masked)


def sanitize(text: str) -> str:
    """Return model text that is safe inside a narrative block, or raise DraftError."""
    if not isinstance(text, str):
        raise DraftError("draft text is not a string")
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    # Markers are HTML comments; no comment may survive, but a bare `-->` is just an arrow.
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    if "<!--" in text:
        raise DraftError("draft text holds an unterminated HTML comment")
    lines: list[str] = []
    fence = None
    paragraph = False  # the last line is plain paragraph text, so an underline makes it a heading
    for line in text.split("\n"):
        line = line.rstrip()
        if fence is not None:
            paragraph = False
            lines.append(line)
            closing = FENCE.match(line)
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence) \
                    and not line.strip().strip(fence[0]):
                fence = None
            continue
        opening = FENCE.match(line)
        if opening:
            fence, paragraph = opening.group(1), False
            lines.append(line)
            continue
        if REFERENCE_DEFINITION.match(line):
            continue
        # The page already has `# Title` and `## Narrative`; keep the draft below them.
        heading = ATX_TOP_HEADING.fullmatch(line)
        if heading:
            if heading.group(1):
                lines.append("### " + clean_prose(heading.group(1)))
            paragraph = False
            continue
        if paragraph and SETEXT_UNDERLINE.fullmatch(line):
            lines[-1] = "### " + lines[-1].strip()
            paragraph = False
            continue
        paragraph = bool(line.strip()) and not NOT_A_PARAGRAPH.match(line) \
            and not line.lstrip().startswith("#")
        lines.append(clean_prose(line))
    if fence is not None:
        # An open fence would swallow the end marker and everything below it on GitHub.
        lines.append(fence)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    # The draft line is what marks a block as unreviewed. Anywhere else, even indented or in
    # code, it could make reviewed text look unreviewed once the real draft line is deleted.
    # Checked on the cleaned text, so removed comments or links cannot assemble one.
    if DRAFT_PREFIX in body:
        raise DraftError("draft text imitates the draft line")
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


ALLOWED_CHANGE = re.compile(r"wiki/projects/[A-Za-z0-9_-][A-Za-z0-9._-]*\.md")


def disallowed_changes(status: str) -> list[str]:
    """Entries of `git status --porcelain=v1 -z` other than a modified project page.

    Applying drafts only rewrites existing `wiki/projects/<id>.md` pages, so anything else
    (a new, deleted, staged or renamed file, or a path outside that directory) means a bug.
    """
    entries = status.split("\0")
    bad, at = [], 0
    while at < len(entries):
        entry = entries[at]
        at += 1
        if not entry:
            continue
        code, path = entry[:2], entry[3:]
        if code[0] in "RC" and at < len(entries):
            bad.append(f"{entry} <- {entries[at]}")
            at += 1
        elif code != " M" or not ALLOWED_CHANGE.fullmatch(path) or ".." in path:
            bad.append(entry)
    return bad


def check_changes(repo: Path) -> int:
    status = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        cwd=repo, capture_output=True, text=True, check=True,
    ).stdout
    bad = disallowed_changes(status)
    for entry in bad:
        print(f"ERROR: unexpected change: {entry}", file=sys.stderr)
    if bad:
        print("ERROR: applying drafts may change only existing wiki/projects/*.md pages", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wiki-dir", type=Path, default=Path("wiki"))
    parser.add_argument("--drafts-dir", type=Path)
    parser.add_argument("--check-changes", action="store_true",
                        help="fail unless the only working-tree changes are modified wiki/projects/*.md pages")
    parser.add_argument("--repo", type=Path, default=Path("."), help="repository for --check-changes")
    args = parser.parse_args(argv)
    if args.check_changes:
        return check_changes(args.repo)
    if args.drafts_dir is None:
        parser.error("--drafts-dir is required unless --check-changes is given")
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
