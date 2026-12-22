#!/usr/bin/env python3
"""Validate the portfolio version matrix and flag upgrade work that is due.

Offline on purpose: it reads portfolio/version-matrix.json and portfolio/projects.json and
compares the recorded versions with the recorded upstream lifecycle. Refreshing the upstream
lifecycle is a reviewed edit to the JSON (docs/upgrade-system.md), not a network call here.

Exit codes (same contract as generate-portfolio.py --check-freshness):
  0  valid, nothing due
  1  invalid matrix, or a pinned version is past upstream EOL
  3  only warnings (EOL soon, tested-only EOL, stale lifecycle data, missing declarations)
--warn-only prints every finding as a GitHub ::warning annotation and exits 0 (for ci.yml).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MATRIX_PATH = ROOT / "portfolio" / "version-matrix.json"
PROJECTS_PATH = ROOT / "portfolio" / "projects.json"
VERSION = "openforge-version-matrix/v1"
MINOR_RE = re.compile(r"^(\d+)\.(\d+)")


def load(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def parse_date(value, where: str, errors: list[str]):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        errors.append(f"{where}: invalid date {value!r}")
        return None


def minor_of(value) -> str | None:
    if not isinstance(value, str):
        return None
    match = MINOR_RE.match(value.lstrip("v"))
    return f"{match.group(1)}.{match.group(2)}" if match else None


def minor_key(value: str) -> tuple[int, int]:
    major, minor = value.split(".")
    return int(major), int(minor)


def line_of(version: str, lines: dict) -> str | None:
    """Pick the lifecycle line a version belongs to: '1.26.11' -> '1.26', '22' -> '22'."""
    if not isinstance(version, str):
        return None
    candidate = version.lstrip("v").split(" ")[0]
    for name in sorted(lines, key=len, reverse=True):
        if candidate == name or candidate.startswith(name + "."):
            return name
    return None


class Findings:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []


def check(matrix: dict, project_ids: set[str], today: date) -> Findings:
    f = Findings()
    if matrix.get("version") != VERSION:
        f.errors.append(f"version must be {VERSION}")

    policy = matrix.get("policy") or {}
    warn_days = policy.get("eol_warning_days", 60)
    max_age = policy.get("lifecycle_max_age_days", 45)
    window = policy.get("kubernetes_support_window_minors", 3)
    for key in ("dependency_cooling_days", "kubernetes_support_window_minors", "eol_warning_days", "lifecycle_max_age_days"):
        if not isinstance(policy.get(key), int) or policy.get(key) <= 0:
            f.errors.append(f"policy.{key} must be a positive integer")

    as_of = parse_date(matrix.get("as_of"), "as_of", f.errors)
    if as_of and as_of > today:
        f.errors.append(f"as_of {as_of} is in the future")
    elif as_of and (today - as_of).days > max_age:
        f.warnings.append(
            f"upstream lifecycle data is {(today - as_of).days} days old (limit {max_age}); refresh it (docs/upgrade-system.md step 1)"
        )

    upstream = matrix.get("upstream") or {}
    k8s = upstream.get("kubernetes") or {}
    minors = k8s.get("minors") or {}
    if not minors:
        f.errors.append("upstream.kubernetes.minors must be a non-empty object")
    k8s_eol: dict[str, date] = {}
    for minor, info in minors.items():
        if minor_of(minor) != minor:
            f.errors.append(f"upstream.kubernetes.minors: bad minor key {minor!r}")
            continue
        eol = parse_date((info or {}).get("eol"), f"upstream.kubernetes.minors.{minor}.eol", f.errors)
        if eol:
            k8s_eol[minor] = eol
    supported = sorted((m for m, eol in k8s_eol.items() if eol > today), key=minor_key)
    in_window = set(supported[-window:]) if supported else set()
    newest = supported[-1] if supported else None

    components = upstream.get("components") or {}
    component_eol: dict[str, dict[str, date]] = {}
    for name, info in components.items():
        lines = (info or {}).get("lines") or {}
        for line, data in lines.items():
            if "eol" in (data or {}):
                eol = parse_date(data["eol"], f"upstream.components.{name}.lines.{line}.eol", f.errors)
                if eol:
                    component_eol.setdefault(name, {})[line] = eol

    def eol_status(label: str, eol: date, pinned: bool) -> None:
        if eol <= today:
            message = f"{label} is past upstream EOL ({eol})"
            (f.errors if pinned else f.warnings).append(message)
        elif eol - today <= timedelta(days=warn_days):
            f.warnings.append(f"{label} reaches upstream EOL on {eol} ({(eol - today).days} days)")

    entries = matrix.get("projects")
    if not isinstance(entries, list):
        f.errors.append("projects must be an array")
        entries = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get("project"), str):
            f.errors.append(f"projects[{index}] must be an object with a project id")
            continue
        project = entry["project"]
        if project not in project_ids:
            f.errors.append(f"projects[{index}] references unknown project {project!r}")
        if project in seen:
            f.errors.append(f"duplicate project {project}")
        seen.add(project)
        if "excluded" in entry:
            if not isinstance(entry["excluded"], str) or not entry["excluded"].strip():
                f.errors.append(f"{project}: excluded needs a reason")
            continue

        kube = entry.get("kubernetes")
        if not isinstance(kube, dict) or not isinstance(kube.get("applicable"), bool):
            f.errors.append(f"{project}: kubernetes.applicable must be true or false")
            kube = {"applicable": False}
        if kube["applicable"]:
            pinned_minor = kube.get("pinned_minor") or minor_of(kube.get("pinned"))
            if pinned_minor:
                if pinned_minor not in k8s_eol:
                    f.errors.append(f"{project}: pinned Kubernetes {pinned_minor} has no upstream lifecycle entry")
                else:
                    eol_status(f"{project}: pinned Kubernetes {pinned_minor}", k8s_eol[pinned_minor], pinned=True)
                if newest and minor_key(pinned_minor) < minor_key(newest):
                    f.warnings.append(f"{project}: pinned Kubernetes {pinned_minor} is behind the newest supported minor {newest}")
            for tested in kube.get("tested") or []:
                tested_minor = minor_of(tested)
                if tested_minor in k8s_eol and tested_minor not in in_window:
                    eol_status(f"{project}: tested Kubernetes {tested_minor}", k8s_eol[tested_minor], pinned=False)
                    if k8s_eol[tested_minor] > today:
                        f.warnings.append(f"{project}: tested Kubernetes {tested_minor} is outside the {window}-minor support window")
            declared = kube.get("declared_support")
            if declared is None:
                f.warnings.append(f"{project}: no declared supported Kubernetes range")
            elif not (isinstance(declared, list) and len(declared) == 2):
                f.errors.append(f"{project}: declared_support must be [min, max] (max may be null)")
            elif isinstance(declared[0], str) and declared[0] in k8s_eol and k8s_eol[declared[0]] <= today:
                f.warnings.append(f"{project}: declared minimum Kubernetes {declared[0]} is past upstream EOL")

        for group in ("toolchains", "components"):
            for name, version in (entry.get(group) or {}).items():
                lines = component_eol.get(name)
                if not lines:
                    continue
                line = line_of(version, lines)
                if line:
                    eol_status(f"{project}: {name} {line}", lines[line], pinned=True)

        if not isinstance(entry.get("gaps", []), list):
            f.errors.append(f"{project}: gaps must be an array")

    missing = sorted(project_ids - seen)
    if missing:
        f.errors.append("version matrix missing projects (add an entry or an excluded reason): " + ", ".join(missing))
    return f


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--matrix", type=Path, default=MATRIX_PATH)
    parser.add_argument("--projects", type=Path, default=PROJECTS_PATH)
    parser.add_argument("--now", type=date.fromisoformat, default=None, help="evaluate as of this date (YYYY-MM-DD)")
    parser.add_argument("--warn-only", action="store_true", help="annotate findings and exit 0")
    args = parser.parse_args(argv)

    today = args.now or date.today()
    project_ids = {p["id"] for p in load(args.projects).get("projects", []) if isinstance(p, dict) and p.get("id")}
    findings = check(load(args.matrix), project_ids, today)

    for message in findings.errors:
        print(f"::warning::{message}" if args.warn_only else f"ERROR: {message}")
    for message in findings.warnings:
        print(f"::warning::{message}" if args.warn_only else f"WARNING: {message}")
    print(f"version matrix checked as of {today}: errors={len(findings.errors)} warnings={len(findings.warnings)}")
    if args.warn_only:
        return 0
    if findings.errors:
        return 1
    return 3 if findings.warnings else 0


if __name__ == "__main__":
    sys.exit(main())
