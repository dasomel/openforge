"""Issue discovery (gh via the injected runner), prioritization, dependency ordering and eligibility."""
import json
import re

FIELDS = ("number,title,body,labels,createdAt,updatedAt,url,comments,reactionGroups,blockedBy,blocking,"
          "closedByPullRequestsReferences,assignees,author")
SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
TITLE_MARK = re.compile(r"\[(P[0-3])\]", re.I)
MARK_SEV = {"p0": "critical", "p1": "high", "p2": "medium", "p3": "low"}
SECURITY = re.compile(r"security|vulnerab|\bCVE-\d", re.I)
# R21: a title keyword alone only raises to high; critical needs a label (or [P0]) that a maintainer applied.
KEYWORD_SEV = [(SECURITY, "high"), (re.compile(r"crash|data loss", re.I), "high")]
SECURITY_LABELS = {"security", "vulnerability", "cve"}
DEP_BODY = re.compile(r"(?:blocked by|depends on)\s+((?:#\d+(?:\s*(?:,|and|&)\s*)?)+)", re.I)  # R12: "#1, #2 and #3"
IMPACT_CAP = 50
BRANCH_HEAD = re.compile(r"^(?:claude|orca-loop)/issue-(\d+)$")


class DiscoveryError(Exception):
    pass


def _nodes(value):
    if isinstance(value, dict):
        return value.get("nodes") or []
    return value or []


def _gh_json(runner, argv):
    res = runner.run(["gh", *argv], timeout=120)
    if res.code != 0:
        raise DiscoveryError(f"gh {' '.join(argv[:2])} failed ({res.code}): {res.out.strip()[:200]}")
    try:
        return json.loads(res.out)
    except ValueError as exc:
        raise DiscoveryError(f"gh returned invalid JSON: {exc}") from None


def body_deps(body):
    """R12: every #N after 'blocked by'/'depends on'; quoted (">") lines are someone else's text."""
    text = "\n".join(l for l in body.splitlines() if not l.lstrip().startswith(">"))
    return [int(n) for group in DEP_BODY.findall(text) for n in re.findall(r"#(\d+)", group)]


def normalize(repo, raw, pr_numbers):
    number = raw["number"]
    labels = [(l["name"] if isinstance(l, dict) else l).lower() for l in raw.get("labels") or []]
    reactions = sum((g.get("users") or {}).get("totalCount", 0) for g in raw.get("reactionGroups") or [])
    body = raw.get("body") or ""
    blocked_by = [n["number"] for n in _nodes(raw.get("blockedBy")) if str(n.get("state", "OPEN")).upper() != "CLOSED"]
    blocking = raw.get("blocking")
    blocks = blocking.get("totalCount", 0) if isinstance(blocking, dict) else len(blocking or [])
    return {
        "key": f"{repo}#{number}", "repo": repo, "number": number, "title": raw.get("title", ""), "body": body,
        "labels": labels, "created": raw.get("createdAt", ""), "updated": raw.get("updatedAt", ""),
        "url": raw.get("url", ""), "impact": min(IMPACT_CAP, reactions + len(raw.get("comments") or [])),
        "blocked_by": blocked_by, "body_deps": body_deps(body), "blocks": blocks,
        "has_pr": bool(raw.get("closedByPullRequestsReferences")) or number in pr_numbers,
        "assignees": [a.get("login", "") for a in raw.get("assignees") or []],
        "author": ((raw.get("author") or {}).get("login") or "").lower(),
    }


def fetch_repo(runner, repo):
    raw = _gh_json(runner, ["issue", "list", "-R", repo, "--state", "open", "--limit", "1000", "--json", FIELDS])
    # R13: 1000 is the documented ceiling; anything beyond it is invisible to the loop.
    prs = _gh_json(runner, ["pr", "list", "-R", repo, "--state", "open", "--limit", "1000", "--json",
                            "number,headRefName"])
    pr_numbers = {int(m.group(1)) for p in prs for m in [BRANCH_HEAD.match(p.get("headRefName", ""))] if m}
    issues = [normalize(repo, r, pr_numbers) for r in raw]
    open_numbers = {i["number"] for i in issues}
    for issue in issues:
        issue["body_deps"] = [n for n in issue["body_deps"] if n in open_numbers and n != issue["number"]]
    return issues


def discover(runner, repos):
    """-> (issues, errors). A failing repo is reported, never fatal for the others."""
    issues, errors = [], {}
    for repo in repos:
        try:
            issues.extend(fetch_repo(runner, repo))
        except DiscoveryError as exc:
            errors[repo] = str(exc)
    return issues, errors


def has_proposal(runner, repo, number, branch=None):
    """Dedupe: any PR (any state) from claude/issue-N (claude-issue-worker), orca-loop/issue-N or our recorded branch."""
    heads = [f"claude/issue-{number}", f"orca-loop/issue-{number}"] + ([branch] if branch else [])
    for head in heads:
        if _gh_json(runner, ["pr", "list", "-R", repo, "--state", "all", "--head", head, "--json", "number"]):
            return True
    return False


def issue_closed(runner, repo, number):
    """R19: the cached list may be minutes old; confirm right before spending a worktree and an agent run."""
    data = _gh_json(runner, ["issue", "view", str(number), "-R", repo, "--json", "state"])
    return str(data.get("state", "OPEN")).upper() == "CLOSED"


def resolve_login(runner, cfg, state):
    """F7: configured login, else the cached/`gh api user` one; None when unknown (assignments then count as others)."""
    if cfg["login"]:
        return cfg["login"]
    if not state.get("login"):
        res = runner.run(["gh", "api", "user", "-q", ".login"], timeout=60)
        state["login"] = res.out.strip() if res.code == 0 and res.out.strip() else None
    return state["login"]


def severity(issue, cfg):
    """Highest of label map, [P0..P3] title marker and keyword hints; default medium."""
    found = set()
    for sev, names in cfg["severity_labels"].items():
        if issue["labels"] and {n.lower() for n in names} & set(issue["labels"]):
            found.add(sev)
    for mark in TITLE_MARK.findall(issue["title"]):
        found.add(MARK_SEV[mark.lower()])
    for pattern, sev in KEYWORD_SEV:
        if pattern.search(issue["title"]):
            found.add(sev)
    return min(found, key=SEV_RANK.get) if found else "medium"


def is_security(issue):
    return bool(SECURITY_LABELS & set(issue["labels"])) or bool(SECURITY.search(issue["title"]))


def rank_key(issue):
    return (SEV_RANK[issue["severity"]], 0 if issue["security"] else 1, -issue["blocks"], -issue["impact"],
            issue["created"])


def trusted(issue, cfg, login):
    """F8: the issue text becomes agent input, so only trusted authors or maintainer-labelled issues pass."""
    authors = cfg["trusted_authors"] if cfg["trusted_authors"] is not None else [login]
    if issue["author"] and issue["author"] in {a.lower() for a in authors if a}:
        return True
    return bool({t.lower() for t in cfg["trust_labels"]} & set(issue["labels"]))


def build_queue(issues, cfg, states, now, login=None):
    """-> (ranked eligible issues, [(issue, reason)] skipped). `states` = state['issues']; `login` = our GitHub login."""
    login = login or cfg["login"]
    skip_labels = {s.lower() for s in cfg["skip_labels"]}
    queue, skipped = [], []
    for issue in issues:
        issue["severity"] = severity(issue, cfg)
        issue["security"] = is_security(issue)
        st = states.get(issue["key"], {})
        status = st.get("status")
        reason = None
        changed = "updated" in st and st["updated"] != issue["updated"]  # R14: new activity re-opens the question
        if status in ("in_progress", "validating", "done") or (status in ("has_pr", "failed", "skipped") and not changed):
            reason = status
        elif status == "queued" and st.get("retry_after", 0) > now:
            reason = "retry backoff"
        elif not trusted(issue, cfg, login):
            reason = "untrusted author"
        elif status == "blocked" and st.get("updated") == issue["updated"] and \
                now - st.get("blocked_at", 0) < cfg["blocked_recheck_hours"] * 3600:
            reason = "blocked: " + str(st.get("reason", "worker-reported"))
        elif skip_labels & set(issue["labels"]):
            reason = "skip label: " + ",".join(sorted(skip_labels & set(issue["labels"])))
        elif issue["has_pr"]:
            reason = "has_pr"
        elif issue["blocked_by"] or issue["body_deps"]:
            reason = "blocked by open dependency: " + ",".join(f"#{n}" for n in issue["blocked_by"] + issue["body_deps"])
        elif cfg["skip_assigned_to_others"] and any(a and a != login for a in issue["assignees"]):
            reason = "assigned to others"
        (skipped if reason else queue).append((issue, reason) if reason else issue)
    queue.sort(key=rank_key)
    return queue, skipped
