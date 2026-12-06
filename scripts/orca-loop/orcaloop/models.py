"""Model discovery (orca), read-only quota probes, and candidate selection. No model ids hardcoded."""
import glob
import json
import os
import re
from datetime import datetime, timezone

from .classify import parse_reset

# Tail window when scanning a codex session log for the last rate_limits snapshot.
TAIL_BYTES = 1_000_000


def _orca_json(runner, argv):
    res = runner.run(["orca", *argv, "--json"], timeout=120)
    if res.code != 0:
        raise RuntimeError(f"orca {' '.join(argv)} failed ({res.code}): {res.out.strip()[:200]}")
    return json.loads(res.out)["result"]


def installed_agents(runner):
    return [a["id"] for a in _orca_json(runner, ["agent", "installed"])["agents"]]


def discover_models(runner, cfg):
    """Candidates from `orca agent models` for installed agents in preference order (D3: Claude last)."""
    deny = [re.compile(p, re.I) for p in cfg["deny_models"]]
    light = [re.compile(p, re.I) for p in cfg["light_model_patterns"]]
    installed = installed_agents(runner)
    found = []
    for agent in cfg["agent_preference"]:
        if agent not in installed:
            continue
        for m in _orca_json(runner, ["agent", "models", "--agent", agent]).get("models", []):
            text = f"{m['id']} {m.get('label', '')}"
            if "legacy" in (m.get("description") or "").lower() or any(p.search(m["id"]) or p.search(text) for p in deny):
                continue
            efforts = [e["value"] for e in m.get("efforts") or []]
            blurb = f"{m.get('label', '')} {m.get('description') or ''}"
            found.append({"agent": agent, "id": m["id"], "label": m.get("label", m["id"]), "efforts": efforts,
                          "light": any(p.search(blurb) for p in light),
                          "default_effort": m.get("defaultEffort"), "is_default": bool(m.get("isDefault")),
                          "claude": agent == "claude" or "claude" in text.lower()})
    return found


def effort_for(cand, severity):
    want = "high" if severity in ("critical", "high") else "medium"
    if want in cand["efforts"]:
        return want
    return cand["default_effort"] or (cand["efforts"][0] if cand["efforts"] else None)


def group_key(cand, quotas):
    """Cooldown scope: an antigravity quota group, else the whole agent account."""
    if cand["agent"] == "antigravity":
        label = cand["label"].lower()
        for name, info in quotas.get("antigravity", {}).items():
            if label in info["members"]:
                return f"antigravity/{name}"
        return f"antigravity/{cand['id']}"
    return cand["agent"]


def _iso(stamp):
    parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()


def probe_antigravity(runner):
    res = runner.run(["agy", "usage", "--json"], timeout=60)
    if res.code != 0:
        return {}
    try:
        groups = json.loads(res.out)["command"]["data"]["groups"]
    except (ValueError, KeyError, TypeError):
        return {}
    out = {}
    for g in groups:
        buckets = [b for b in g.get("buckets", []) if "remaining_fraction" in b]
        if not buckets:
            continue
        binding = min(buckets, key=lambda b: b["remaining_fraction"])
        desc = g.get("description", "").split(":", 1)[-1]
        out[g["name"]] = {"remaining": binding["remaining_fraction"], "reset": _iso(binding["reset_time"]),
                          "members": [m.strip().lower() for m in desc.split(",")]}
    return out


def _expand(pattern):
    return glob.glob(os.path.expandvars(os.path.expanduser(pattern)))


def _usage_limit_event(lines, now):
    """F5: last task_complete whose error says usage_limit with a reset still ahead -> remaining 0 until then."""
    for line in reversed(lines):
        if "task_complete" not in line or "usage_limit" not in line:
            continue
        try:
            payload = json.loads(line).get("payload") or {}
        except (ValueError, AttributeError):
            continue
        error = payload.get("error") or {}
        if payload.get("type") != "task_complete" or not isinstance(error, dict) \
                or "usage_limit" not in json.dumps(error.get("codex_error_info")):
            continue
        reset = parse_reset(str(error.get("message") or ""), now)
        return {"remaining": 0.0, "reset": reset} if reset and reset > now else None
    return None


def probe_codex(cfg, now):
    files = []
    for pattern in cfg["codex_session_globs"]:
        for root in _expand(pattern):
            files.extend(glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True))
    if not files:
        return None
    newest = max(files, key=os.path.getmtime)
    with open(newest, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        handle.seek(max(0, handle.tell() - TAIL_BYTES))
        lines = handle.read().decode("utf-8", "replace").splitlines()
    exhausted = _usage_limit_event(lines, now)  # F5: the proactive signal: a past run already hit the limit
    if exhausted:
        return exhausted
    for line in reversed(lines):
        if '"rate_limits":{' not in line:
            continue
        try:
            limits = json.loads(line)["payload"]["rate_limits"]
        except (ValueError, KeyError, TypeError):
            continue
        windows = [limits[k] for k in ("primary", "secondary") if isinstance(limits.get(k), dict)]
        windows = [w for w in windows if w.get("resets_at", 0) > now]  # a past reset means the window rolled over
        if limits.get("rate_limit_reached_type") and windows:
            binding = max(windows, key=lambda w: w["used_percent"])
            return {"remaining": 0.0, "reset": binding["resets_at"]}
        if not windows:
            return None
        binding = max(windows, key=lambda w: w["used_percent"])
        return {"remaining": 1 - binding["used_percent"] / 100, "reset": binding["resets_at"]}
    return None


def probe_claude(cfg, now):
    """Statusline snapshot only; never touches keychain/OAuth. Stale or missing -> unknown."""
    files = _expand(cfg["claude_snapshot_glob"])
    if not files:
        return None
    newest = max(files, key=os.path.getmtime)
    if now - os.path.getmtime(newest) > cfg["claude_snapshot_max_age_s"]:
        return None
    try:
        with open(newest) as handle:
            limits = json.load(handle)["rate_limits"]
    except (ValueError, KeyError, TypeError):
        return None
    windows = [limits[k] for k in ("five_hour", "seven_day") if isinstance(limits.get(k), dict)]
    windows = [w for w in windows if w.get("resets_at", 0) > now]
    if not windows:
        return None
    binding = max(windows, key=lambda w: w["used_percentage"])
    return {"remaining": 1 - binding["used_percentage"] / 100, "reset": binding["resets_at"]}


def probe_quota(runner, cfg, agents, now):
    """-> {agent: info|None, 'antigravity': {group: info}}. Unknown quota stays absent (= eligible)."""
    quotas = {}
    if "antigravity" in agents:
        quotas["antigravity"] = probe_antigravity(runner)
    if "codex" in agents:
        quotas["codex"] = probe_codex(cfg, now)
    if "claude" in agents:
        quotas["claude"] = probe_claude(cfg, now)
    return quotas


def quota_for(cand, quotas):
    if cand["agent"] == "antigravity":
        return quotas.get("antigravity", {}).get(group_key(cand, quotas).split("/", 1)[1])
    return quotas.get(cand["agent"])


def select(cands, quotas, mstate, cfg, severity, now):
    """-> (chosen|None, verdicts, earliest_reset|None). Non-Claude first, Claude last (D3)."""
    pref = {a: i for i, a in enumerate(cfg["agent_preference"])}

    def weight(c):  # F6: spend light models on low issues and keep them behind capable ones for critical/high
        if severity in ("critical", "high"):
            return 1 if c["light"] else 0
        return (0 if c["light"] else 1) if severity == "low" else 0

    def order(c):
        info = quota_for(c, quotas)
        rem = info["remaining"] if info else 0.5
        return (c["claude"], weight(c), pref.get(c["agent"], 99), not c["is_default"], -rem)

    verdicts, resets, chosen = [], [], None
    for cand in sorted(cands, key=order):
        key, info = group_key(cand, quotas), quota_for(cand, quotas)
        disabled = mstate.get(cand["agent"], {}).get("disabled") or mstate.get(f"{cand['agent']}/{cand['id']}", {}).get("disabled")
        cooldown = mstate.get(key, {}).get("until", 0)
        reason = None
        if disabled:
            reason = "disabled"
        elif cooldown > now:
            reason = "cooldown"
            resets.append(cooldown)
        elif info and info["remaining"] < cfg["min_remaining"]:
            reason = "low-quota"
            resets.append(info["reset"])
        verdicts.append((cand, reason))
        if reason is None and chosen is None:
            chosen = dict(cand, effort=effort_for(cand, severity), group=key)
    return chosen, verdicts, (min(resets) if resets else None)


def probe_reset(runner, cfg, group, now):
    """Reset epoch of an exhausted quota group from a fresh probe, else None (caller backs off)."""
    agent, _, name = group.partition("/")
    quotas = probe_quota(runner, cfg, {agent}, now)
    info = quotas.get("antigravity", {}).get(name) if name else quotas.get(agent)
    return info["reset"] if info and info["remaining"] < cfg["min_remaining"] and info["reset"] > now else None
