#!/usr/bin/env python3
"""Generate and validate OpenForge OSS portfolio views from canonical JSON data.

The portfolio registry is intentionally data-first. Markdown dashboards, Mermaid graphs,
and impact reports are generated artifacts and must not become independent sources of truth.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PROJECTS_PATH = ROOT / "portfolio" / "projects.json"
RELATIONSHIPS_PATH = ROOT / "portfolio" / "relationships.json"
MILESTONES_PATH = ROOT / "portfolio" / "milestones.json"
MAINTENANCE_PATH = ROOT / "portfolio" / "maintenance.json"
AGENT_AUDIT_PATH = ROOT / "portfolio" / "agent-audit.json"
STATUS_SCHEMA_PATH = ROOT / "portfolio" / "status.schema.json"
DASHBOARD_PATH = ROOT / "docs" / "portfolio-dashboard.md"
ARCHITECTURE_PATH = ROOT / "docs" / "portfolio-architecture.md"
IMPACT_PATH = ROOT / "docs" / "portfolio-impact.md"
DASHBOARD_JSON_PATH = ROOT / "portfolio" / "dashboard.json"
SECURITY_READINESS_DIR = ROOT / "portfolio" / "security-readiness"
EXTERNAL_CONTRIBUTIONS_PATH = ROOT / "portfolio" / "external-contributions.json"
EXTERNAL_CONTRIBUTIONS_CONTRACT = "openforge-external-contributions/v1"

ALLOWED_IMPACT = {"high", "medium", "low"}
# D1 (issue #203 AC6): an edge states how real it is. Only implemented/tested edges may cite evidence,
# so a proposed edge can never look implemented (non-goal: do not mark proposed relationships as implemented).
EVIDENCE_STATUSES = {"implemented", "tested"}

# Architecture groups are defined by canonical project category, not by project ID.
# This avoids maintaining a second repository inventory inside the renderer: adding a
# project with an existing category automatically places it, while an unknown or
# ambiguously-owned category fails registry validation before generated views can pass.
ARCHITECTURE_GROUPS: dict[str, dict[str, Any]] = {
    "Governance": {
        "label": "Standards & Governance",
        "categories": {"Standards & Blueprints"},
    },
    "Platform": {
        "label": "Platform Engineering",
        "categories": {"Internal Developer Platform", "Kubernetes Operations"},
    },
    "AIData": {
        "label": "AI / Data Platforms",
        "categories": {
            "Hybrid AI / MLOps",
            "Data Platform IaC",
            "Data Platform Management",
            "Physical AI / Edge AI",
        },
    },
    "Foundation": {
        "label": "Runtime / Shared Services",
        "categories": {
            "OS & VM Infrastructure",
            "Storage & Kubernetes Controllers",
            "Identity & Directory Service",
        },
    },
    "DeveloperCommunity": {
        "label": "Developer / Community",
        "categories": {
            "Developer Tooling",
            "Certification & Labs",
            "Community & Documentation",
            "Automation",
        },
    },
}


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path}: top-level JSON value must be an object")
    return value


def load_agent_audit(path: Path) -> dict[str, Any]:
    """Load portfolio/agent-audit.json, the fifth required dashboard input.

    Required like the other four registry inputs (projects/relationships/milestones/
    maintenance): a missing or unparseable file must fail the build loudly rather than let
    the dashboard silently ship an empty `agent_audit` block. A silently-empty audit block on
    the public dashboard is exactly the false-green failure class this repository exists to
    catch, so this raises instead of falling back to `{}`.
    """
    try:
        return load_json(path)
    except FileNotFoundError as exc:
        raise RuntimeError(f"required agent audit input missing: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"agent audit input is not valid JSON: {path}: {exc}") from exc


def project_map(projects_doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    projects = projects_doc.get("projects")
    if not isinstance(projects, list) or not projects:
        raise ValueError("portfolio/projects.json: projects must be a non-empty array")
    result: dict[str, dict[str, Any]] = {}
    repositories: set[str] = set()
    for item in projects:
        if not isinstance(item, dict):
            raise ValueError("portfolio/projects.json: every project must be an object")
        project_id = item.get("id")
        repository = item.get("repository")
        if not isinstance(project_id, str) or not project_id:
            raise ValueError("portfolio/projects.json: every project requires a non-empty id")
        if project_id in result:
            raise ValueError(f"duplicate project id: {project_id}")
        if not isinstance(repository, str) or repository.count("/") != 1:
            raise ValueError(f"{project_id}: invalid repository: {repository!r}")
        if repository in repositories:
            raise ValueError(f"duplicate repository: {repository}")
        repositories.add(repository)
        result[project_id] = item
    return result


def architecture_assignments(
    projects: dict[str, dict[str, Any]],
    groups: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, list[str]], list[str]]:
    """Assign every project to exactly one architecture group by category."""
    group_defs = ARCHITECTURE_GROUPS if groups is None else groups
    errors: list[str] = []
    category_owners: dict[str, list[str]] = defaultdict(list)
    assignments: dict[str, list[str]] = {group: [] for group in group_defs}

    for group, config in group_defs.items():
        label = config.get("label") if isinstance(config, dict) else None
        categories = config.get("categories") if isinstance(config, dict) else None
        if not isinstance(label, str) or not label:
            errors.append(f"architecture group {group!r}: label must be non-empty")
        if not isinstance(categories, (set, list, tuple)) or not categories:
            errors.append(f"architecture group {group!r}: categories must be non-empty")
            continue
        for category in categories:
            if not isinstance(category, str) or not category:
                errors.append(f"architecture group {group!r}: category must be non-empty string")
                continue
            category_owners[category].append(group)

    for category, owners in sorted(category_owners.items()):
        if len(owners) > 1:
            errors.append(
                f"architecture category {category!r} belongs to multiple groups: {', '.join(sorted(owners))}"
            )

    for project_id, project in projects.items():
        category = project.get("category")
        owners = category_owners.get(category, []) if isinstance(category, str) else []
        if not owners:
            errors.append(
                f"{project_id}: architecture category {category!r} is not assigned to any group"
            )
            continue
        if len(owners) > 1:
            errors.append(
                f"{project_id}: architecture category {category!r} maps to multiple groups: "
                + ", ".join(sorted(owners))
            )
            continue
        assignments[owners[0]].append(project_id)

    return assignments, errors


ADR_DIR = ROOT / "docs" / "adr"
ADR_FILENAME = re.compile(r"^\d{4}-.+(?<!-ko)\.md$")


def count_english_adrs(adr_dir: Path = ADR_DIR) -> int | None:
    """Count canonical (English) ADR files, or None when the directory is absent.

    `portfolio/projects.json` publishes `adr_count` straight to `dashboard.json` and on to the
    public page, so a hand-maintained number there drifts silently every time an ADR lands --
    it read 13 while 0001..0014 existed on disk. Counting the files makes the registry value
    checkable instead of merely asserted.
    """
    if not adr_dir.is_dir():
        return None
    return sum(1 for entry in adr_dir.iterdir() if entry.is_file() and ADR_FILENAME.match(entry.name))


def validate_registry(
    projects_doc: dict[str, Any], relationships_doc: dict[str, Any], milestones_doc: dict[str, Any]
) -> list[str]:
    errors: list[str] = []
    try:
        projects = project_map(projects_doc)
    except ValueError as exc:
        return [str(exc)]

    declared_adrs = projects_doc.get("portfolio", {}).get("adr_count")
    actual_adrs = count_english_adrs()
    if actual_adrs is not None and declared_adrs != actual_adrs:
        errors.append(
            f"portfolio.adr_count is {declared_adrs!r} but docs/adr/ holds {actual_adrs} canonical ADRs"
        )

    _, architecture_errors = architecture_assignments(projects)
    errors.extend(architecture_errors)

    allowed_statuses = set(milestones_doc.get("allowed_statuses", []))
    if not allowed_statuses:
        errors.append("portfolio/milestones.json: allowed_statuses must be non-empty")

    for project_id, project in projects.items():
        status = project.get("development_status")
        if status not in allowed_statuses:
            errors.append(f"{project_id}: unsupported development_status {status!r}")
        adoption = project.get("adoption_percent")
        if adoption is not None and not isinstance(adoption, (int, float)):
            errors.append(f"{project_id}: adoption_percent must be number or null")
        elif isinstance(adoption, (int, float)) and not 0 <= adoption <= 100:
            errors.append(f"{project_id}: adoption_percent out of range: {adoption}")

    errors.extend(status_evidence_link_errors(projects_doc))

    allowed_types = set(relationships_doc.get("relationship_types", []))
    allowed_relationship_statuses = set(relationships_doc.get("relationship_statuses", []))
    if not allowed_relationship_statuses:
        errors.append("portfolio/relationships.json: relationship_statuses must be non-empty")
    elif not EVIDENCE_STATUSES <= allowed_relationship_statuses:
        errors.append("portfolio/relationships.json: relationship_statuses must include implemented and tested")
    relationships = relationships_doc.get("relationships", [])
    if not isinstance(relationships, list):
        errors.append("portfolio/relationships.json: relationships must be an array")
        relationships = []

    for index, relation in enumerate(relationships):
        if not isinstance(relation, dict):
            errors.append(f"relationship[{index}] must be an object")
            continue
        source = relation.get("source")
        target = relation.get("target")
        relation_type = relation.get("type")
        impact = relation.get("impact")
        if source not in projects:
            errors.append(f"relationship[{index}]: unknown source {source!r}")
        if target not in projects:
            errors.append(f"relationship[{index}]: unknown target {target!r}")
        if relation_type not in allowed_types:
            errors.append(f"relationship[{index}]: unsupported type {relation_type!r}")
        if impact not in ALLOWED_IMPACT:
            errors.append(f"relationship[{index}]: unsupported impact {impact!r}")
        status = relation.get("status")
        evidence = relation.get("evidence")
        if not isinstance(status, str) or status not in allowed_relationship_statuses:
            errors.append(f"relationship[{index}]: unsupported status {status!r}")
        elif status in EVIDENCE_STATUSES:
            if not isinstance(evidence, str) or not evidence.startswith("https://"):
                errors.append(f"relationship[{index}]: status {status!r} requires https evidence, got {evidence!r}")
        elif "evidence" in relation:
            errors.append(f"relationship[{index}]: status {status!r} must not carry evidence")

    for standard in relationships_doc.get("standards", []):
        if not isinstance(standard, dict):
            errors.append("standards entries must be objects")
            continue
        source = standard.get("source")
        if source not in projects:
            errors.append(f"standard {standard.get('id')}: unknown source {source!r}")
        for affected in standard.get("affected_projects", []):
            project_id = affected.get("project") if isinstance(affected, dict) else None
            impact = affected.get("impact") if isinstance(affected, dict) else None
            if project_id not in projects:
                errors.append(f"standard {standard.get('id')}: unknown affected project {project_id!r}")
            if impact not in ALLOWED_IMPACT:
                errors.append(f"standard {standard.get('id')}: invalid impact {impact!r}")

    for milestone in milestones_doc.get("milestones", []):
        if not isinstance(milestone, dict):
            errors.append("milestone entries must be objects")
            continue
        status = milestone.get("status")
        if status not in allowed_statuses:
            errors.append(f"milestone {milestone.get('id')}: unsupported status {status!r}")
        for project_id in milestone.get("projects", {}):
            if project_id not in projects:
                errors.append(f"milestone {milestone.get('id')}: unknown project {project_id!r}")

    return errors


def fmt_percent(value: Any) -> str:
    return "—" if value is None else f"{float(value):.1f}%"


def fmt_optional_int(value: Any) -> str:
    """Render an int as-is; render `None` (not measured) as the same "—" used elsewhere for unknowns."""
    return "—" if value is None else str(value)


def fmt_short_revision(revision: Any) -> str:
    return "—" if not revision else f"`{str(revision)[:7]}`"


def repo_link(project: dict[str, Any]) -> str:
    return f"[{project['name']}](https://github.com/{project['repository']})"


EVIDENCE_FIELDS = ("ci", "security", "runtime")
VERIFICATION_FIELDS = ("unit", "integration", "runtime", "security")


# D-links-1 (issue #203 AC3): a status claim must point at verifiable GitHub evidence. `evidence.commit`
# must be a 7-40 hex SHA (fmt_revision builds a commit URL from it; the payload example uses 16 hex, so not
# forced to 40) and `evidence.workflow`, when present, must be an Actions run of the project's own
# repository: a run from another repo is not evidence for this project. Malformed/mismatched links are
# errors. A passing class without a run link is only a WARNING (unlinked_evidence_warnings): downstream
# owns that data and beluga publishes none yet. Escape hatch: promote the warning to an error once every
# status publishes `evidence.workflow`.
COMMIT_SHA = re.compile(r"^[0-9a-fA-F]{7,40}$")
# Host set mirrors status.schema.json and publish-project-status.yml (github.example.com = GHES-style host).
ACTIONS_RUN_URL = re.compile(r"^https://(?:github\.com|github\.example\.com)/([^/]+/[^/]+)/actions/runs/[0-9]+(/.*)?$")


def evidence_link_errors(evidence: Any, repository: str, label: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(evidence, dict):
        return [f"{label}: evidence must be an object"]
    commit = evidence.get("commit")
    if not isinstance(commit, str) or not COMMIT_SHA.match(commit):
        errors.append(f"{label}: evidence.commit must be a 7-40 character hex SHA, got {commit!r}")
    if "workflow" in evidence:
        workflow = evidence["workflow"]
        match = ACTIONS_RUN_URL.match(workflow) if isinstance(workflow, str) else None
        if not match:
            errors.append(f"{label}: evidence.workflow must be a https://github.com/<owner>/<repo>/actions/runs/<id> URL, got {workflow!r}")
        elif match.group(1).lower() != str(repository).lower():
            errors.append(f"{label}: evidence.workflow repository {match.group(1)!r} does not match project repository {repository!r}")
    return errors


def status_evidence_link_errors(projects_doc: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for project in projects_doc.get("projects", []):
        status = project.get("status")
        if isinstance(status, dict):
            errors.extend(evidence_link_errors(status.get("evidence"), project.get("repository", ""), project.get("id", "?")))
    return errors


def unlinked_evidence_warnings(projects_doc: dict[str, Any]) -> list[str]:
    """Non-fatal: projects claiming a passing evidence class without an `evidence.workflow` run link."""
    warnings: list[str] = []
    for project in projects_doc.get("projects", []):
        status = project.get("status")
        evidence = status.get("evidence") if isinstance(status, dict) else None
        if not isinstance(evidence, dict) or evidence.get("workflow"):
            continue
        claimed = [field for field in EVIDENCE_FIELDS if evidence.get(field) == "pass"]
        if claimed:
            warnings.append(f"{project.get('id', '?')}: passing evidence ({', '.join(claimed)}) has no evidence.workflow run link")
    return warnings


def fmt_revision(project: dict[str, Any]) -> str:
    """Short SHA for the last verified status update, linked to the commit when known."""
    status = project.get("status")
    revision = status.get("revision") if isinstance(status, dict) else None
    if not revision:
        return "—"
    evidence = status.get("evidence") if isinstance(status, dict) else None
    commit = evidence.get("commit") if isinstance(evidence, dict) else None
    if commit:
        cell = f"[`{revision}`](https://github.com/{project['repository']}/commit/{commit})"
        workflow = evidence.get("workflow")
        # Only render links that passed validation, so a bad URL never becomes a clickable claim.
        if isinstance(workflow, str) and ACTIONS_RUN_URL.match(workflow):
            cell += f" · [run]({workflow})"
        return cell
    return f"`{revision}`"


def fmt_evidence(project: dict[str, Any]) -> str:
    """Compact ci/security/runtime evidence summary; only fields actually present are shown."""
    status = project.get("status")
    evidence = status.get("evidence") if isinstance(status, dict) else None
    if not isinstance(evidence, dict):
        return "—"
    parts = [f"{field}: {evidence[field]}" for field in EVIDENCE_FIELDS if evidence.get(field)]
    return " · ".join(parts) if parts else "—"


def capability_verification_rows(project: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(project name, capability id, compact verification summary) rows for capabilities with recorded verification."""
    status = project.get("status")
    capabilities = status.get("capabilities") if isinstance(status, dict) else None
    if not isinstance(capabilities, dict):
        return []
    rows: list[tuple[str, str, str]] = []
    for capability_id, capability in capabilities.items():
        verification = capability.get("verification") if isinstance(capability, dict) else None
        if not isinstance(verification, dict):
            continue
        parts = [f"{field} {verification[field]}" for field in VERIFICATION_FIELDS if verification.get(field)]
        if parts:
            rows.append((project["name"], capability_id, " · ".join(parts)))
    return rows


MATURITY_LEVELS = ("draft", "verified", "stable", "deprecated", "unspecified")


def build_agent_audit_view(agent_audit_doc: dict[str, Any]) -> dict[str, Any]:
    """Normalize portfolio/agent-audit.json into the dashboard's additive `agent_audit` block.

    Honesty rule: `swallowed_failure_count` and `local_agent_ci_gate` are being added to
    per-repository records by concurrent lanes and are ABSENT from the checked-in matrix today.
    Absent must render as `null`, never as `0`/`false` -- `0` asserts "measured, none found"
    while the truth here is "not measured at this revision". A repository record that lacks the
    key contributes `null` to its own row; a summary field is `null` only when NO repository has
    the key, and otherwise sums just the repositories that do, alongside a `*_measured_repositories`
    count so a reader can tell partial coverage from full coverage. This mirrors the class of bug
    this repository exists to catch: a silently-invented zero is a false green.
    """
    repositories = agent_audit_doc.get("repositories", [])

    false_green_total = 0
    repos_with_false_green = 0
    canonical_skills_total = 0
    evidence_backed_total = 0
    error_total = 0
    maturity_totals = {level: 0 for level in MATURITY_LEVELS}
    swallowed_values: list[int] = []
    ci_gate_present_count = 0
    ci_gate_measured_count = 0
    repo_views = []

    for repo in repositories:
        findings = repo.get("false_green_findings", [])
        if findings:
            repos_with_false_green += 1
        false_green_total += len(findings)

        skills = repo.get("agent_skills", {})
        maturity_counts = skills.get("maturity_counts", {})
        canonical_skills_total += skills.get("canonical_count", 0)
        # D1: Derive rows and totals from evidence to avoid claimed-maturity false greens.
        # Cost: one canonical-skill scan per repo; revert if the audit schema replaces canonical.
        evidence_backed_count = sum(
            skill.get("maturity") in {"verified", "stable"}
            and skill.get("evidence_present") is True
            for skill in skills.get("canonical") or []
        )
        evidence_backed_total += evidence_backed_count
        error_total += skills.get("error_count", 0)
        for level in MATURITY_LEVELS:
            maturity_totals[level] += maturity_counts.get(level, 0)

        has_swallowed = "swallowed_failure_count" in repo
        swallowed_failure_count = repo.get("swallowed_failure_count") if has_swallowed else None
        if has_swallowed:
            swallowed_values.append(swallowed_failure_count or 0)

        has_ci_gate = "local_agent_ci_gate" in repo
        local_agent_ci_gate = repo.get("local_agent_ci_gate") if has_ci_gate else None
        if has_ci_gate:
            ci_gate_measured_count += 1
            # The value is an object -- {"configured": bool, "evidence", "reason"} -- and every
            # non-empty object is truthy, including one reporting `configured: false`. Testing the
            # object itself would count a repository whose gate was found and rejected (no
            # pull_request trigger, failure neutralized) as having a working gate: a false green
            # on the dashboard about false-green detection. Read the field.
            if isinstance(local_agent_ci_gate, dict):
                configured = local_agent_ci_gate.get("configured") is True
            else:
                configured = bool(local_agent_ci_gate)
            if configured:
                ci_gate_present_count += 1

        repo_views.append(
            {
                "repository": repo.get("repository"),
                "revision": repo.get("revision"),
                "false_green_findings": findings,
                "deterministic_controls": repo.get("deterministic_controls", {}),
                "agent_skills": {
                    "canonical_count": skills.get("canonical_count", 0),
                    "adapter_count": skills.get("adapter_count", 0),
                    "maturity_counts": maturity_counts,
                    "evidence_backed_mature_count": evidence_backed_count,
                    "error_count": skills.get("error_count", 0),
                    "warning_count": skills.get("warning_count", 0),
                },
                "swallowed_failure_count": swallowed_failure_count,
                "local_agent_ci_gate": local_agent_ci_gate,
            }
        )

    summary = {
        "repositories": len(repositories),
        "repositories_with_false_green": repos_with_false_green,
        "false_green_findings": false_green_total,
        "canonical_skills": canonical_skills_total,
        "skill_maturity": maturity_totals,
        "evidence_backed_mature_skills": evidence_backed_total,
        "skill_audit_errors": error_total,
        "swallowed_failure_findings": sum(swallowed_values) if swallowed_values else None,
        "swallowed_failure_findings_measured_repositories": len(swallowed_values),
        "repositories_with_local_ci_gate": ci_gate_present_count if ci_gate_measured_count else None,
        "local_ci_gate_measured_repositories": ci_gate_measured_count,
    }

    return {
        "schema": agent_audit_doc.get("schemaVersion"),
        "summary": summary,
        "repositories": repo_views,
    }


SECURITY_READINESS_CONTRACT = "openforge-security-readiness-evidence/v1"
SECURITY_STATUS_KEYS = {"pass": "pass", "fail": "fail", "partial": "partial", "not-run": "not_run", "not-applicable": "not_applicable"}
SCORECARD_TOOL = "openssf-scorecard"


def security_overall(counts: dict[str, int]) -> str:
    """Worst-signal roll-up. `not-run` beside a measured signal is `partial`, never `pass`."""
    if counts["fail"]:
        return "fail"
    if counts["partial"] or (counts["pass"] and counts["not_run"]):
        return "partial"
    if counts["pass"]:
        return "pass"
    return "not-run" if counts["not_run"] else "not-applicable"


def utc_datetime(value: Any, where: str) -> str:
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(f"{where}: {value!r} is not ISO 8601") from exc
    if parsed.tzinfo is None:
        raise RuntimeError(f"{where}: {value!r} has no UTC offset")
    return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_scorecard_adapter() -> Any:
    """Load import-scorecard.py so the dashboard recomputes the adapter's digest instead of re-implementing it."""
    path = Path(__file__).with_name("import-scorecard.py")
    spec = importlib.util.spec_from_file_location("openforge_import_scorecard", path)
    if spec is None or spec.loader is None or not path.is_file():
        raise RuntimeError(f"{path} is required to verify the Scorecard evidence")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def security_scorecard_view(signal: dict[str, Any] | None, raw_path: Path, rel: str, repository: str) -> dict[str, Any]:
    """Scorecard facts for the dashboard, read from the raw upstream file and cross-checked.

    The raw `scorecard/<repo>.json` is the source of the score; the record only carries the
    normalized status. A record that claims Scorecard output but disagrees with (or lacks) the
    raw file fails the build instead of publishing a score nobody can trace.
    """
    view: dict[str, Any] = {"status": signal["status"] if signal else "not-run", "score": None, "tool_version": None, "observed_at": None, "commit": None}
    source = signal.get("source", {}) if signal else {}
    if source.get("tool") != SCORECARD_TOOL:
        if raw_path.exists():
            raise RuntimeError(f"{rel} exists but the record's scorecard signal is not sourced from {SCORECARD_TOOL}; re-run import-scorecard.py")
        return view
    if not raw_path.is_file():
        raise RuntimeError(f"scorecard signal cites {SCORECARD_TOOL} output but {rel} is missing")
    raw = load_json(raw_path)
    score, commit = raw.get("score"), (raw.get("repo") or {}).get("commit")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not -1 <= score <= 10:
        raise RuntimeError(f"{rel}: score {score!r} is outside -1..10")
    observed_at = utc_datetime(raw.get("date"), f"{rel}: date")
    version = (raw.get("scorecard") or {}).get("version")
    if observed_at != source.get("observed_at") or version != source.get("version") or not commit or commit not in source.get("ref", ""):
        raise RuntimeError(f"{rel} does not match the record's scorecard signal (date/version/commit); re-run import-scorecard.py")
    adapter = load_scorecard_adapter()
    try:
        digest = adapter.checks_digest(adapter.parse_scorecard(raw, repository))
    except ValueError as exc:
        raise RuntimeError(f"{rel}: {exc}") from exc
    if digest not in source.get("ref", ""):
        raise RuntimeError(f"{rel} does not match the record's scorecard signal (overall score or check scores/names changed, expected {digest}); re-run import-scorecard.py")
    view.update(score=None if score == -1 else score, tool_version=version, observed_at=observed_at, commit=commit)
    return view


def build_security_readiness_view(directory: Path = SECURITY_READINESS_DIR, root: Path = ROOT) -> dict[str, Any] | None:
    """Additive dashboard block summarizing portfolio/security-readiness/*.json per repository.

    Returns None (key omitted) when no evidence exists, so repositories without the contract keep
    byte-identical output. Counts are derived from the signals, not copied from the record's
    summary; every entry links back to its source evidence file(s) by repo-relative path.
    """
    files = sorted(directory.glob("*.json")) if directory.is_dir() else []
    if not files:
        return None
    repositories: list[dict[str, Any]] = []
    sources: list[str] = []
    totals = {key: 0 for key in SECURITY_STATUS_KEYS.values()}
    overall_counts: Counter[str] = Counter()
    for path in files:
        rel = path.relative_to(root).as_posix()
        record = load_json(path)
        signals = record.get("signals")
        if record.get("schema_version") != SECURITY_READINESS_CONTRACT or not isinstance(record.get("repository"), str) or not isinstance(signals, list):
            raise RuntimeError(f"{rel}: not a {SECURITY_READINESS_CONTRACT} record")
        counts = {key: 0 for key in SECURITY_STATUS_KEYS.values()}
        for signal in signals:
            if not isinstance(signal, dict) or signal.get("status") not in SECURITY_STATUS_KEYS or not isinstance(signal.get("id"), str):
                raise RuntimeError(f"{rel}: malformed signal {signal!r}")
            counts[SECURITY_STATUS_KEYS[signal["status"]]] += 1
        raw_path = directory / "scorecard" / path.name
        raw_rel = raw_path.relative_to(root).as_posix()
        scorecard = security_scorecard_view(next((s for s in signals if s["id"] == "scorecard"), None), raw_path, raw_rel, record["repository"])
        overall = security_overall(counts)
        overall_counts[overall] += 1
        for key, value in counts.items():
            totals[key] += value
        sources.append(rel)
        if scorecard["tool_version"]:
            sources.append(raw_rel)
        repositories.append(
            {
                "repository": record["repository"],
                "revision": record.get("revision"),
                "observed_at": record.get("observed_at"),
                "overall": overall,
                "signal_counts": {"total": len(signals), **counts},
                "signal_status": {signal["id"]: signal["status"] for signal in signals},
                "scorecard": scorecard,
                "evidence": {"record": rel, "scorecard": raw_rel if scorecard["tool_version"] else None},
            }
        )
    return {
        "contract": SECURITY_READINESS_CONTRACT,
        "generated_from": sources,
        "summary": {
            "repositories": len(repositories),
            "overall": {key: overall_counts.get(key, 0) for key in ("pass", "partial", "fail", "not-run", "not-applicable")},
            "signals": {"total": sum(totals.values()), **totals},
        },
        "repositories": repositories,
    }


def render_security_readiness(view: dict[str, Any]) -> list[str]:
    lines = [
        "",
        "## Security readiness",
        "",
        "> Normalized from `portfolio/security-readiness/*.json`; upstream tools (OpenSSF Scorecard, ...) remain the "
        "source of the checks. Not a compliance or certification claim. See [Security Readiness Evidence](security-readiness-evidence.md).",
        "",
        "| Repository | Overall | pass · fail · partial · not-run · n/a | Scorecard | Source evidence |",
        "|---|---|---|---|---|",
    ]
    for repo in view["repositories"]:
        counts, scorecard, evidence = repo["signal_counts"], repo["scorecard"], repo["evidence"]
        if scorecard["score"] is None:
            score = scorecard["status"]
        else:
            score = f"{scorecard['score']:g}/10 ({scorecard['observed_at'][:10]}, {fmt_short_revision(scorecard['commit'])})"
        links = [f"[record](../{evidence['record']})"] + ([f"[scorecard](../{evidence['scorecard']})"] if evidence["scorecard"] else [])
        lines.append(
            f"| {repo['repository']} | **{repo['overall']}** | {counts['pass']} · {counts['fail']} · {counts['partial']} · "
            f"{counts['not_run']} · {counts['not_applicable']} | {score} | {' · '.join(links)} |"
        )
    return lines


def build_external_contributions_view(path: Path = EXTERNAL_CONTRIBUTIONS_PATH, root: Path = ROOT) -> dict[str, Any] | None:
    """Additive dashboard block summarizing portfolio/external-contributions.json.

    Returns None (key omitted) when the registry does not exist, so repositories without it keep
    byte-identical output. Full validation lives in validate-external-contributions.py (CI); this
    only refuses input that is not the contract. State is a snapshot as of `observed_at`.
    """
    if not path.is_file():
        return None
    rel = path.relative_to(root).as_posix()
    record = load_json(path)
    entries = record.get("entries")
    if record.get("schema_version") != EXTERNAL_CONTRIBUTIONS_CONTRACT or not isinstance(entries, list) or not isinstance(record.get("observed_at"), str):
        raise RuntimeError(f"{rel}: not a {EXTERNAL_CONTRIBUTIONS_CONTRACT} record")
    required = ("id", "repository", "kind", "number", "url", "contributors", "contribution_type", "summary", "state", "observed_at")
    for entry in entries:
        if not isinstance(entry, dict) or any(key not in entry for key in required):
            raise RuntimeError(f"{rel}: malformed entry {entry!r}")
    view_entries = [
        {key: entry[key] for key in (*required, "outcome") if key in entry}
        for entry in sorted(entries, key=lambda e: (e["repository"], e["number"]))
    ]

    def count(key: str) -> dict[str, int]:
        return dict(sorted(Counter(entry[key] for entry in view_entries).items()))

    return {
        "contract": EXTERNAL_CONTRIBUTIONS_CONTRACT,
        "generated_from": [rel],
        "observed_at": record["observed_at"],
        "summary": {
            "entries": len(view_entries),
            "contributors": len({h.lower() for entry in view_entries for h in entry["contributors"]}),
            "by_state": count("state"),
            "by_type": count("contribution_type"),
            "by_repository": count("repository"),
        },
        "entries": view_entries,
    }


def render_external_contributions(view: dict[str, Any]) -> list[str]:
    summary = view["summary"]
    lines = [
        "",
        "## External contributions",
        "",
        f"> Public discussions by external (non-owner, non-bot) GitHub accounts, from `{view['generated_from'][0]}`. "
        f"State is a snapshot as of {view['observed_at']}; re-check the thread for the current state. "
        "GitHub handles only. See [External Contributions](external-contributions.md).",
        "",
        f"- Threads: **{summary['entries']}** from **{summary['contributors']}** contributors",
        "- By state: " + " · ".join(f"{key} {value}" for key, value in summary["by_state"].items()),
        "- By type: " + " · ".join(f"{key} {value}" for key, value in summary["by_type"].items()),
        "",
        "| Thread | Contributors | Type | State | Summary |",
        "|---|---|---|---|---|",
    ]
    for entry in view["entries"]:
        thread = f"[{entry['repository']}#{entry['number']}]({entry['url']})"
        handles = ", ".join(f"[{h}](https://github.com/{h})" for h in entry["contributors"])
        text = entry["summary"] + (f" — outcome: {entry['outcome']}" if entry.get("outcome") else "")
        # Free text must stay inside one table cell.
        text = " ".join(text.split()).replace("|", "\\|")
        lines.append(f"| {thread} | {handles} | `{entry['contribution_type']}` | **{entry['state']}** | {text} |")
    return lines


def render_dashboard(
    projects_doc: dict[str, Any],
    milestones_doc: dict[str, Any],
    agent_audit_doc: dict[str, Any],
    security_readiness: dict[str, Any] | None = None,
    external_contributions: dict[str, Any] | None = None,
) -> str:
    projects = list(project_map(projects_doc).values())
    portfolio = projects_doc.get("portfolio", {})
    status_counts = Counter(project.get("development_status", "unknown") for project in projects)
    measured = [p for p in projects if p.get("adoption_percent") is not None]
    measured_sorted = sorted(measured, key=lambda p: (-float(p["adoption_percent"]), p["name"].lower()))

    lines = [
        "# OpenForge OSS Portfolio Dashboard",
        "",
        "> Generated from `portfolio/*.json`. Do not hand-edit measured or relationship state in this document.",
        "",
        "## Portfolio pulse",
        "",
        f"- Projects: **{len(projects)}**",
        f"- Engineering metrics: **{portfolio.get('standard_metrics', '—')}**",
        f"- OpenForge standard maturity: **{fmt_percent(portfolio.get('standard_maturity_percent'))}**",
        f"- Portfolio adoption: **{fmt_percent(portfolio.get('adoption_percent'))}**",
        f"- Adoption target: **{fmt_percent(portfolio.get('adoption_target_percent'))}**",
        f"- ADRs: **{portfolio.get('adr_count', '—')}**",
        f"- Active projects: **{status_counts.get('active', 0)}**",
        "",
        "## Development board",
        "",
        "| Project | Role | Development | OpenForge adoption | Domains | Verified revision | Evidence (ci · security · runtime) |",
        "|---|---|---|---:|---|---|---|",
    ]
    for project in projects:
        lines.append(
            f"| {repo_link(project)} | `{project['role']}` | **{project['development_status']}** | "
            f"{fmt_percent(project.get('adoption_percent'))} | {', '.join(project.get('domains', []))} | "
            f"{fmt_revision(project)} | {fmt_evidence(project)} |"
        )

    lines += ["", "## Capability verification", ""]
    verification_rows = [row for project in projects for row in capability_verification_rows(project)]
    if verification_rows:
        lines += [
            "| Project | Capability | Verification (unit · integration · runtime · security) |",
            "|---|---|---|",
        ]
        for project_name, capability_id, summary in verification_rows:
            lines.append(f"| {project_name} | `{capability_id}` | {summary} |")
    else:
        lines.append("No project-level capability verification records are currently registered.")

    lines += ["", "## Adoption snapshot", ""]
    if measured_sorted:
        lines += [
            "| Project | Adoption |",
            "|---|---:|",
        ]
        for project in measured_sorted:
            lines.append(f"| {project['name']} | {fmt_percent(project['adoption_percent'])} |")
    else:
        lines.append("No project-level adoption measurements are currently registered.")

    lines += ["", "## Current milestones", "", "| Milestone | Status | Progress |", "|---|---|---|"]
    for milestone in milestones_doc.get("milestones", []):
        if "current" in milestone and "target" in milestone:
            progress = f"{milestone['current']}{milestone.get('unit', '')} / {milestone['target']}{milestone.get('unit', '')}"
        else:
            states = milestone.get("projects", {})
            progress = ", ".join(f"{key}: {value}" for key, value in states.items()) or "—"
        lines.append(f"| {milestone['name']} | **{milestone['status']}** | {progress} |")

    agent_audit = build_agent_audit_view(agent_audit_doc)
    audit_summary = agent_audit["summary"]
    lines += [
        "",
        "## Agent engineering audit",
        "",
        # A zero here is reproducible for the detector's current semantics, not proof that every
        # validation path is fail-closed. Issue #73 recorded the exact misreading: `owner exists`
        # was reported as clean for a repository whose Markdown validator emitted real errors
        # behind `|| true`. Say so next to the number rather than in a document nobody opens.
        "> Counts what the revision-bound audit can observe. A zero false-green count means no "
        "finding matched the detector's current rules at that revision; it is not proof that "
        "every validation path fails closed. A `—` means the control was not measured at that "
        "revision, which is different from measured and clean.",
        "",
        f"- Audited repositories: **{audit_summary['repositories']}**",
        f"- Repositories with false-green findings: **{audit_summary['repositories_with_false_green']}**",
        f"- False-green findings (total): **{audit_summary['false_green_findings']}**",
        f"- Canonical agent skills: **{audit_summary['canonical_skills']}**",
        f"- Evidence-backed mature skills: **{audit_summary['evidence_backed_mature_skills']}**",
        f"- Skill audit errors: **{audit_summary['skill_audit_errors']}**",
        # `null` here means "not measured at this revision", not "measured, zero found" -- see
        # build_agent_audit_view's honesty rule.
        f"- Swallowed-failure findings: **{fmt_optional_int(audit_summary['swallowed_failure_findings'])}** "
        f"(measured in {audit_summary['swallowed_failure_findings_measured_repositories']} of {audit_summary['repositories']} repositories)",
        f"- Repositories with a local agent CI gate: **{fmt_optional_int(audit_summary['repositories_with_local_ci_gate'])}** "
        f"(measured in {audit_summary['local_ci_gate_measured_repositories']} of {audit_summary['repositories']} repositories)",
        "",
        "| Repository | Revision | False-green findings | Canonical skills | Evidence-backed verified+stable skills | Skill audit errors |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for repo in agent_audit["repositories"]:
        verified_stable = repo["agent_skills"]["evidence_backed_mature_count"]
        lines.append(
            f"| {repo['repository']} | {fmt_short_revision(repo['revision'])} | "
            f"{len(repo['false_green_findings'])} | {repo['agent_skills']['canonical_count']} | "
            f"{verified_stable} | {repo['agent_skills']['error_count']} |"
        )

    if security_readiness is not None:
        lines += render_security_readiness(security_readiness)

    if external_contributions is not None:
        lines += render_external_contributions(external_contributions)

    lines += [
        "",
        "## Status publication workflow",
        "",
        "```text",
        "Project change merged",
        "        ↓",
        "project CI + required verification",
        "        ↓",
        "openforge-project-status/v1 payload",
        "        ↓",
        "PR to OpenForge portfolio registry",
        "        ↓",
        "portfolio validation + impact review",
        "        ↓",
        "merge = official portfolio state change",
        "        ↓",
        "dashboard / graph / infographic regeneration",
        "```",
        "",
        "See [Portfolio Governance](portfolio-governance.md), [Architecture Graph](portfolio-architecture.md), and [Impact Graph](portfolio-impact.md).",
        "",
    ]
    return "\n".join(lines)


def render_architecture(projects_doc: dict[str, Any], relationships_doc: dict[str, Any]) -> str:
    projects = project_map(projects_doc)
    assignments, errors = architecture_assignments(projects)
    if errors:
        raise ValueError("invalid architecture grouping: " + "; ".join(errors))

    lines = [
        "# OpenForge OSS Portfolio Architecture",
        "",
        "> Generated from `portfolio/projects.json` and `portfolio/relationships.json`.",
        "",
        "## Ecosystem graph",
        "",
        "```mermaid",
        "flowchart TB",
    ]

    for group, config in ARCHITECTURE_GROUPS.items():
        lines.append(f"  subgraph {group}[\"{config['label']}\"]")
        for project_id in assignments[group]:
            project = projects[project_id]
            label = project["name"].replace('"', "'")
            lines.append(f"    {project_id.replace('-', '_')}[\"{label}\\n{project['role']}\"]")
        lines.append("  end")

    important_types = {
        "standardizes",
        "provides",
        "consumes",
        "control-surface",
        "shared-contract",
        "reference-implementation",
    }
    seen: set[tuple[str, str, str]] = set()
    for relation in relationships_doc.get("relationships", []):
        if relation.get("type") not in important_types:
            continue
        key = (relation["source"], relation["target"], relation["type"])
        if key in seen:
            continue
        seen.add(key)
        source = relation["source"].replace("-", "_")
        target = relation["target"].replace("-", "_")
        relation_type = relation["type"]
        lines.append(f"  {source} -->|{relation_type}| {target}")

    lines += [
        "```",
        "",
        "## Relationship semantics",
        "",
        "| Type | Meaning |",
        "|---|---|",
        "| `standardizes` | OpenForge rule/contract is expected to influence the target |",
        "| `reference-implementation` | project experience feeds a reusable OpenForge rule |",
        "| `provides` | source exposes a capability consumed by target |",
        "| `consumes` | source depends on or integrates a target capability |",
        "| `control-surface` | source is an operational/user control surface for target |",
        "| `shared-contract` | projects share a portable contract without hard runtime dependency |",
        "| `security-impact` | changes may alter trust or authorization boundaries |",
        "",
        "Relationship edges express engineering influence and integration intent, not necessarily build-time package dependencies.",
        "",
        "## Relationship status",
        "",
        "| Source | Type | Target | Status | Evidence |",
        "|---|---|---|---|---|",
    ]
    for relation in relationships_doc.get("relationships", []):
        evidence = f"[link]({relation['evidence']})" if relation.get("evidence") else "-"
        lines.append(
            f"| {relation['source']} | `{relation['type']}` | {relation['target']} | {relation['status']} | {evidence} |"
        )
    lines += [
        "",
        "`implemented` and `tested` require evidence; `proposed` and `absent` edges carry none and must not be read as implemented.",
        "",
    ]
    return "\n".join(lines)


def render_impact(projects_doc: dict[str, Any], relationships_doc: dict[str, Any]) -> str:
    projects = project_map(projects_doc)
    incoming: dict[str, list[dict[str, Any]]] = defaultdict(list)
    outgoing: dict[str, list[dict[str, Any]]] = defaultdict(list)
    weights = {"high": 3, "medium": 2, "low": 1}
    scores: dict[str, int] = defaultdict(int)

    for relation in relationships_doc.get("relationships", []):
        incoming[relation["target"]].append(relation)
        outgoing[relation["source"]].append(relation)
        scores[relation["source"]] += weights[relation["impact"]]
        scores[relation["target"]] += weights[relation["impact"]]

    ranked = sorted(projects, key=lambda project_id: (-scores[project_id], project_id))
    lines = [
        "# OpenForge OSS Dependency & Impact Intelligence",
        "",
        "> Generated impact view. Scores are graph-weighted coordination indicators, not product quality scores.",
        "",
        "## Cross-project influence ranking",
        "",
        "| Project | Impact score | Incoming edges | Outgoing edges |",
        "|---|---:|---:|---:|",
    ]
    for project_id in ranked:
        project = projects[project_id]
        lines.append(
            f"| {project['name']} | {scores[project_id]} | {len(incoming[project_id])} | {len(outgoing[project_id])} |"
        )

    lines += ["", "## Standards blast radius", ""]
    for standard in relationships_doc.get("standards", []):
        lines += [
            f"### `{standard['id']}`",
            "",
            "```mermaid",
            "flowchart LR",
            f"  standard[\"{standard['id']}\"]",
        ]
        for affected in standard.get("affected_projects", []):
            project_id = affected["project"]
            node = project_id.replace("-", "_")
            label = projects[project_id]["name"]
            lines.append(f"  {node}[\"{label}\\n{affected['impact'].upper()}\"]")
            lines.append(f"  standard -->|{affected['impact']}| {node}")
        lines += ["```", ""]

    lines += [
        "## Change-impact rule",
        "",
        "A change to a standard or provider should trigger review of directly related `high` impact projects first, then transitive or `medium` relationships. `low` relationships are advisory unless the changed scope explicitly touches them.",
        "",
        "OpenForge does not mark downstream implementation complete automatically. The affected repository owns implementation and verification; completion is published back through a status PR.",
        "",
    ]
    return "\n".join(lines)


def render_dashboard_json(
    projects_doc: dict[str, Any],
    relationships_doc: dict[str, Any],
    milestones_doc: dict[str, Any],
    maintenance_doc: dict[str, Any],
    agent_audit_doc: dict[str, Any],
    security_readiness: dict[str, Any] | None = None,
    external_contributions: dict[str, Any] | None = None,
) -> str:
    projects = project_map(projects_doc)
    weights = {"high": 3, "medium": 2, "low": 1}
    impact_scores = {project_id: 0 for project_id in projects}
    for relation in relationships_doc.get("relationships", []):
        weight = weights[relation["impact"]]
        impact_scores[relation["source"]] += weight
        impact_scores[relation["target"]] += weight
    maintenance_entries = {
        item["project"]: item
        for item in maintenance_doc.get("projects", [])
        if isinstance(item, dict) and item.get("project") in projects
    }
    maintenance_summary = {
        "owned_projects": sum(
            1 for item in maintenance_entries.values() if item.get("maintenance_status") == "owned"
        ),
        "unowned_projects": sum(
            1 for item in maintenance_entries.values() if item.get("maintenance_status") == "unowned"
        ),
        "high_blast_radius_projects": sum(
            1 for item in maintenance_entries.values() if item.get("blast_radius") == "high"
        ),
        "exit_path_review_required": sum(
            1 for item in maintenance_entries.values() if item.get("exit_path_status") == "review-required"
        ),
        "review_cadence_default": maintenance_doc.get("review_cadence_default"),
    }
    output = {
        "version": "openforge-dashboard/v1",
        "generated_from": [
            "portfolio/projects.json",
            "portfolio/relationships.json",
            "portfolio/milestones.json",
            "portfolio/maintenance.json",
            "portfolio/agent-audit.json",
        ],
        "updated_at": max(filter(None, [projects_doc.get("updated_at"), maintenance_doc.get("updated_at")])),
        "portfolio": projects_doc.get("portfolio", {}),
        "maintenance": {
            "summary": maintenance_summary,
            "projects": maintenance_doc.get("projects", []),
        },
        "projects": [
            dict(project, impact_score=impact_scores[project_id], maintenance=maintenance_entries.get(project_id))
            for project_id, project in projects.items()
        ],
        "relationships": relationships_doc.get("relationships", []),
        "standards": relationships_doc.get("standards", []),
        "milestones": milestones_doc.get("milestones", []),
        # Additive fifth input (D1 in the agent-audit dashboard work order): unknown top-level
        # keys are ignored by the downstream consumer, so this does not require a version bump.
        "agent_audit": build_agent_audit_view(agent_audit_doc),
    }
    # Additive sixth input (issue #146): omitted entirely when no security-readiness evidence
    # exists, so downstream consumers and `openforge-dashboard/v1` are unchanged.
    if security_readiness is not None:
        output["security_readiness"] = security_readiness
    # Additive seventh input: omitted when portfolio/external-contributions.json is absent.
    if external_contributions is not None:
        output["external_contributions"] = external_contributions
    return json.dumps(output, ensure_ascii=False, indent=2) + "\n"


def validate_status_payload(
    path: Path, projects_doc: dict[str, Any], milestones_doc: dict[str, Any]
) -> list[str]:
    payload = load_json(path)
    errors: list[str] = []
    projects = project_map(projects_doc)
    allowed_statuses = set(milestones_doc.get("allowed_statuses", []))
    required = {"version", "project", "repository", "revision", "updated_at", "development", "evidence"}
    missing = sorted(required - payload.keys())
    if missing:
        errors.append(f"status payload missing required fields: {', '.join(missing)}")
    if payload.get("version") != "openforge-project-status/v1":
        errors.append("status payload version must be openforge-project-status/v1")
    project_id = payload.get("project")
    if project_id not in projects:
        errors.append(f"status payload references unknown project {project_id!r}")
    elif payload.get("repository") != projects[project_id]["repository"]:
        errors.append(
            f"status payload repository mismatch for {project_id}: expected {projects[project_id]['repository']!r}"
        )
    development = payload.get("development")
    if not isinstance(development, dict):
        errors.append("development must be an object")
    elif development.get("status") not in allowed_statuses:
        errors.append(f"unsupported development status: {development.get('status')!r}")
    evidence = payload.get("evidence")
    if not isinstance(evidence, dict) or not evidence.get("commit"):
        errors.append("evidence.commit is required")
    else:
        repository = projects[project_id]["repository"] if project_id in projects else payload.get("repository", "")
        errors.extend(evidence_link_errors(evidence, repository, "status payload"))
    return errors


def generated_files(
    projects_doc: dict[str, Any],
    relationships_doc: dict[str, Any],
    milestones_doc: dict[str, Any],
    maintenance_doc: dict[str, Any],
    agent_audit_doc: dict[str, Any],
) -> dict[Path, str]:
    security_readiness = build_security_readiness_view()
    external_contributions = build_external_contributions_view()
    return {
        DASHBOARD_PATH: render_dashboard(projects_doc, milestones_doc, agent_audit_doc, security_readiness, external_contributions),
        ARCHITECTURE_PATH: render_architecture(projects_doc, relationships_doc),
        IMPACT_PATH: render_impact(projects_doc, relationships_doc),
        DASHBOARD_JSON_PATH: render_dashboard_json(
            projects_doc, relationships_doc, milestones_doc, maintenance_doc, agent_audit_doc, security_readiness, external_contributions
        ),
    }


# D-freshness-1: evidence is stale once its observation is older than STALE_AFTER_DAYS (one quarter).
# Reason: no documented refresh cadence exists (docs/portfolio-governance.md, security readiness,
# publish-project-status.yml are event-driven), so the bound is a policy choice, not a measurement.
# Cost: a quiet repository must re-publish status/readiness at least quarterly. Escape hatch: pass
# stale_after_days/warn_days to stale_evidence(); never edit dates to silence a finding.
# Mirrors the ontology baseline's 14-day expiry warning (crates/openforge-ontology/src/common.rs).
STALE_AFTER_DAYS = 90
FRESHNESS_WARN_DAYS = 14


def _observation_date(value: Any) -> dt.date:
    """Parse a date or UTC-offset datetime evidence timestamp to a UTC calendar date."""
    if not isinstance(value, str) or not value:
        raise ValueError("missing")
    if len(value) == 10:
        return dt.date.fromisoformat(value)
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("no UTC offset")
    return parsed.astimezone(dt.timezone.utc).date()


def stale_evidence(
    projects_doc: dict[str, Any],
    security_records: list[tuple[str, dict[str, Any]]],
    today: dt.date,
    stale_after_days: int = STALE_AFTER_DAYS,
    warn_days: int = FRESHNESS_WARN_DAYS,
) -> list[dict[str, Any]]:
    """Pure freshness check with injected `today` (never reads the wall clock).

    Observations: projects[].status.updated_at and security readiness observed_at. Projects without a
    status block have no evidence to age. Levels: stale (age > stale_after_days), expiring (within
    warn_days of going stale), invalid (missing, unparseable, or dated after `today`).
    """
    candidates: list[tuple[str, str, Any]] = []
    for project in projects_doc.get("projects", []):
        status = project.get("status")
        if isinstance(status, dict):
            candidates.append((f"project:{project.get('id')}", "status.updated_at", status.get("updated_at")))
    for rel, record in security_records:
        candidates.append((f"security:{rel}", "observed_at", record.get("observed_at")))
    findings: list[dict[str, Any]] = []
    for subject, field, value in candidates:
        finding = {"subject": subject, "field": field, "observed": value, "age_days": None}
        try:
            age = (today - _observation_date(value)).days
        except ValueError as exc:
            findings.append({**finding, "level": "invalid", "detail": str(exc)})
            continue
        finding["age_days"] = age
        if age < 0:
            findings.append({**finding, "level": "invalid", "detail": "observed after today"})
        elif age > stale_after_days:
            findings.append({**finding, "level": "stale"})
        elif stale_after_days - age <= warn_days:
            findings.append({**finding, "level": "expiring"})
    return findings


def freshness_exit_code(findings: list[dict[str, Any]], warn_only: bool = False) -> int:
    # warn_only downgrades only clock-driven levels; an invalid date is a deterministic
    # registry defect and fails even in PR CI.
    levels = {finding["level"] for finding in findings}
    if "invalid" in levels:
        return 1
    if warn_only:
        return 0
    if "stale" in levels:
        return 1
    return 3 if "expiring" in levels else 0


def run_freshness_check(today: dt.date, warn_only: bool) -> int:
    projects_doc = load_json(PROJECTS_PATH)
    files = sorted(SECURITY_READINESS_DIR.glob("*.json")) if SECURITY_READINESS_DIR.is_dir() else []
    records = [(path.relative_to(ROOT).as_posix(), load_json(path)) for path in files]
    findings = stale_evidence(projects_doc, records, today)
    annotate = os.environ.get("GITHUB_ACTIONS") == "true"
    for finding in findings:
        level = finding["level"]
        age = "" if finding["age_days"] is None else f" age={finding['age_days']}d"
        detail = f" ({finding['detail']})" if "detail" in finding else ""
        line = f"{level.upper()}: {finding['subject']} {finding['field']}={finding['observed']!r}{age}{detail}"
        print(line)
        if annotate:
            failing = level == "invalid" or (level == "stale" and not warn_only)
            print(f"::{'error' if failing else 'warning'}::{line}")
    if not findings:
        print(f"Evidence freshness: PASS (today={today.isoformat()}, stale after {STALE_AFTER_DAYS}d)")
    return freshness_exit_code(findings, warn_only)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if generated outputs are stale")
    parser.add_argument("--validate-only", action="store_true", help="validate registry without writing outputs")
    parser.add_argument("--validate-status", type=Path, help="validate one project status publication payload")
    parser.add_argument("--check-freshness", action="store_true", help="age-check status/security evidence (exit 1 stale, 3 expiring only)")
    parser.add_argument("--today", type=dt.date.fromisoformat, help="override today (YYYY-MM-DD) for --check-freshness")
    parser.add_argument("--warn-only", action="store_true", help="with --check-freshness: report findings as warnings, always exit 0")
    args = parser.parse_args()
    if args.check_freshness and (args.check or args.validate_only or args.validate_status):
        parser.error("--check-freshness cannot be combined with --check, --validate-only or --validate-status")

    if args.check_freshness:
        return run_freshness_check(args.today or dt.datetime.now(dt.timezone.utc).date(), args.warn_only)

    projects_doc = load_json(PROJECTS_PATH)
    relationships_doc = load_json(RELATIONSHIPS_PATH)
    milestones_doc = load_json(MILESTONES_PATH)
    maintenance_doc = load_json(MAINTENANCE_PATH)
    # Required like the four inputs above (D4): a missing/unparseable audit fails the build
    # loudly instead of silently rendering an empty `agent_audit` block on the public dashboard.
    try:
        agent_audit_doc = load_agent_audit(AGENT_AUDIT_PATH)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    errors = validate_registry(projects_doc, relationships_doc, milestones_doc)
    if args.validate_status:
        errors.extend(validate_status_payload(args.validate_status, projects_doc, milestones_doc))
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    for warning in unlinked_evidence_warnings(projects_doc):
        print(f"WARNING: {warning}")
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::warning::{warning}")
    if args.validate_only or args.validate_status:
        print("Portfolio registry validation: PASS")
        return 0

    try:
        outputs = generated_files(projects_doc, relationships_doc, milestones_doc, maintenance_doc, agent_audit_doc)
    except (RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    stale: list[Path] = []
    for path, content in outputs.items():
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                stale.append(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            print(f"generated {path.relative_to(ROOT)}")

    if stale:
        for path in stale:
            print(f"STALE: {path.relative_to(ROOT)}", file=sys.stderr)
        print("Run: python3 templates/scripts/generate-portfolio.py", file=sys.stderr)
        return 1
    if args.check:
        print("Portfolio generated outputs: up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
