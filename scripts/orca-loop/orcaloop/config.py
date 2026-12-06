"""Defaults and config loading. No model ids live here: models come from `orca agent models`."""
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]

DEFAULTS = {
    "repos": None,  # None -> portfolio/projects.json projects[].repository
    "repo_map": {},  # "owner/name" -> Orca repo selector (id:..., name:..., path:...)
    "base_refs": {},  # "owner/name" -> --base-branch ref; absent = Orca default
    "login": None,  # GitHub login whose assignments are ours; None -> `gh api user` (F7)
    # F8 trust gate: issue text is prompt input for an unattended agent, so only these authors/labels are processed.
    "trusted_authors": None,  # None -> [resolved login]
    "trust_labels": ["ai-ready"],  # a maintainer-applied label vouches for the issue
    "skip_assigned_to_others": True,
    "agent_preference": ["codex", "antigravity", "copilot", "claude"],
    "deny_models": ["orchestrator", r"^auto$"],  # regexes on model id/label; legacy is filtered by description
    "min_remaining": 0.10,
    "max_attempts": 3,
    "max_transient": 10,  # R6: transient failures are bounded separately and never count as attempts
    "transient_cooldown_s": 900,  # R6: >=3 consecutive transient failures on one agent group
    "light_model_patterns": [r"easier tasks", r"simpler tasks", r"affordable", r"\bflash\b", r"\bhaiku\b",
                             r"\bmini\b", r"\blite\b"],  # F6: regexes on model label/description
    "discovery_ttl_s": 600,
    "blocked_recheck_hours": 24,
    "backoff_base_s": 1800,
    "backoff_max_s": 21600,
    "transient_backoff_s": 300,
    "agent_timeout_s": 5400,
    "test_timeout_s": 1800,
    "publish": "local",  # D4: "local" or "draft-pr"
    "skip_labels": ["wontfix", "duplicate", "invalid", "question", "needs-info", "blocked", "on-hold",
                    "discussion", "proposal"],
    "severity_labels": {
        "critical": ["critical", "p0", "sev0", "sev1", "severity:critical", "security", "vulnerability", "cve"],
        "high": ["p1", "high", "severity:high", "bug", "regression", "data-loss"],
        "medium": ["p2", "medium", "enhancement", "feature"],
        "low": ["p3", "low", "documentation", "docs", "chore", "good first issue"],
    },
    # Placeholders: {model} {effort} {agent_model} (= model-effort) {prompt} {cwd} {git_common_dir}. Overridable per
    # agent. F2: a linked worktree commits into the main repo's .git, so agents need that dir writable too.
    # Trade-off (docs): claude bypassPermissions / agy --dangerously-skip-permissions run unprompted; codex is
    # sandboxed to the worktree + git dir but has network access. Run only on trusted repos and issue authors.
    "agent_commands": {
        "codex": ["codex", "exec", "-m", "{model}", "-c", "model_reasoning_effort={effort}",
                  "--sandbox", "workspace-write", "--add-dir", "{git_common_dir}",
                  "-c", "sandbox_workspace_write.network_access=true", "--cd", "{cwd}", "{prompt}"],
        "antigravity": ["agy", "-p", "{prompt}", "--model", "{agent_model}", "--add-dir", "{cwd}",
                        "--dangerously-skip-permissions"],
        "claude": ["claude", "-p", "{prompt}", "--model", "{model}", "--effort", "{effort}",
                   "--permission-mode", "bypassPermissions", "--add-dir", "{git_common_dir}",
                   "--output-format", "json"],
        "copilot": ["copilot", "-p", "{prompt}", "--model", "{model}", "--allow-all-tools",
                    "--add-dir", "{git_common_dir}"],
    },
    "test_commands": {},  # "owner/name" -> argv list; else detected (D5)
    "claude_snapshot_glob": "~/.claude/hud/cache/stdin.*.json",
    "claude_snapshot_max_age_s": 900,
    "codex_session_globs": ["$CODEX_HOME/sessions", "~/Library/Application Support/orca/codex-accounts/*/home/sessions",
                            "~/.codex/sessions"],
}


def load(path=None):
    cfg = json.loads(json.dumps(DEFAULTS))
    if path:
        user = json.loads(Path(path).read_text())
        for key, value in user.items():
            if key.startswith("_"):
                continue
            if key not in DEFAULTS:
                raise ValueError(f"unknown config key: {key}")
            if isinstance(value, dict) and isinstance(cfg[key], dict):
                cfg[key].update(value)
            else:
                cfg[key] = value
    return cfg


def repos(cfg):
    if cfg["repos"]:
        return list(cfg["repos"])
    data = json.loads((REPO_ROOT / "portfolio" / "projects.json").read_text())
    return [p["repository"] for p in data["projects"]]
