"""Classify an agent/test run from exit code + combined output, and parse reset times."""
import json
import re
from datetime import datetime, timedelta, timezone

# F3: only the TAIL is classified. Agents echo code and logs they read, so earlier lines prove nothing; phrases
# must be error-shaped (a bare "quota" or "network" in a diff is not an incident).
TAIL_LINES, TAIL_CHARS = 60, 6000
QUOTA = re.compile(r"usage limit|rate.?limit(?:ed| exceeded| reached| hit)|quota exceeded|exceeded (?:your |the )?quota|"
                   r"RESOURCE_EXHAUSTED|(?:http|status|error)[ :]*429\b|429 too many|hit your limit|limit reached|"
                   r"credit balance (?:is )?too low|usage_limit_reached|out of credits", re.I)
AUTH = re.compile(r"not logged in|(?:run|use|type) /login|401 unauthori[sz]ed|(?:http|status|error)[ :]*401\b|"
                  r"invalid api key|authentication (?:failed|required|error)|invalid model selection|model not found|"
                  r"unknown model|model\b.{0,60}does not exist|command not found|"
                  r"no such file or directory: ?'?(?:codex|agy|claude|copilot)", re.I)
TRANSIENT = re.compile(r"timed out|timeout after|ETIMEDOUT|(?:http|status|error)[ :]*5\d\d\b|\b529\b|overloaded|"
                       r"ECONNRESET|network error|connection reset|temporarily unavailable|bad gateway|"
                       r"service unavailable", re.I)
# Exit 0 can still hide an error (agy prints AGY_ERROR and exits 0): only explicit provider markers count then.
SOFT_ERROR = re.compile(r"^\s*(?:AGY_ERROR\b.*|ERROR:.*)$", re.M)
UNITS = {"d": 86400, "h": 3600, "m": 60, "s": 1}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"], 1)}
DATED = re.compile(r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
                   r"[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4}),?\s+(\d{1,2}):(\d{2})\s*([ap]m)", re.I)


def tail_of(output):
    return "\n".join(output.splitlines()[-TAIL_LINES:])[-TAIL_CHARS:]


def _claude_json(tail):
    """Last JSON object of `claude --output-format json` output -> (is_error, result text) or None."""
    for line in reversed(tail.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict) and ("is_error" in data or data.get("type") == "result"):
                return bool(data.get("is_error")), str(data.get("result") or "")
    return None


def parse_reset(text, now):
    """Epoch of the quota reset mentioned in text, else None. Local clock for bare times."""
    m = re.search(r"\|(\d{10})\b", text)
    if m:
        return float(m.group(1))
    m = re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?", text)
    if m:
        stamp = m.group(0).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(stamp)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    m = DATED.search(text)  # F4: "Jan 1st, 2027 9:18 AM" (codex), local time
    if m:
        hour = int(m.group(4)) % 12 + (12 if m.group(6).lower() == "pm" else 0)
        try:
            return datetime(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)), hour, int(m.group(5))).timestamp()
        except ValueError:
            pass
    m = re.search(r"(?:try again |retry |resets? )?(?:in|after) ((?:\d+\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|"
                  r"seconds?|secs?|s)\b[\s,and]*)+)", text, re.I)
    if m:
        total = sum(int(n) * UNITS[u[0].lower()] for n, u in re.findall(r"(\d+)\s*([a-z]+)", m.group(1)))
        if total:
            return now + total
    m = re.search(r"(?:resets?|try again at|available at)\s+(\d{1,2})(?::(\d{2}))?\s*([ap]m)", text, re.I)
    if m:
        hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
        due = datetime.fromtimestamp(now).replace(hour=hour, minute=int(m.group(2) or 0), second=0, microsecond=0)
        if due.timestamp() <= now:
            due += timedelta(days=1)
        return due.timestamp()
    return None


def classify(code, output, now):
    """-> (kind, reset_epoch|None). kind: success | quota | transient | auth_config | failed."""
    tail = tail_of(output)
    parsed = _claude_json(tail)
    if parsed:
        is_error, text = parsed
        if code == 0 and not is_error:
            return "success", None
        tail = text or tail
    elif code == 0:
        tail = "\n".join(m.group(0) for m in SOFT_ERROR.finditer(tail))
        if not tail:
            return "success", None
    if QUOTA.search(tail):
        return "quota", parse_reset(tail, now)
    if code == 127 or AUTH.search(tail):
        return "auth_config", None
    if code == 124 or TRANSIENT.search(tail):
        return "transient", None
    return "failed", None
