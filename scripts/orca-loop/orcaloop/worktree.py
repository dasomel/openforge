"""Orca repo selectors and worktrees: lookup, idempotent create, and the per-worktree git facts the loop needs."""
import json
import os
import re


def _result(res):
    """Parsed `result` of an orca --json call, or {} when the call failed or printed something unexpected."""
    if res.code != 0:
        return {}
    try:
        return json.loads(res.out).get("result") or {}
    except (ValueError, AttributeError):
        return {}


def repo_selectors(runner, cfg, repos):
    """owner/name -> Orca repo selector via config repo_map, else displayName/dir name match (git repos only)."""
    known = _result(runner.run(["orca", "repo", "list", "--json"], timeout=60)).get("repos", [])
    out = {}
    for repo in repos:
        name = repo.split("/", 1)[1].lower()
        if repo in cfg["repo_map"]:
            out[repo] = cfg["repo_map"][repo]
            continue
        for r in known:
            if r.get("kind") == "git" and name in (r.get("displayName", "").lower(), os.path.basename(r["path"]).lower()):
                out[repo] = f"id:{r['id']}"
                break
    return out


def worktree_name(issue):
    return f"orca-loop-{issue['repo'].split('/', 1)[1]}-{issue['number']}"


def _paths(value):
    """Every string stored under a 'path' key anywhere in a reference match."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "path" and isinstance(item, str):
                yield item
            else:
                yield from _paths(item)
    elif isinstance(value, list):
        for item in value:
            yield from _paths(item)


def linked_workspaces(runner, issue, own_paths=()):
    """True when Orca already links a workspace that is NOT the loop's own worktree (R2)."""
    matches = _result(runner.run(["orca", "reference", "find", issue["url"], "--json"], timeout=60)).get("matches", [])
    name, own = worktree_name(issue), set(own_paths)
    for match in matches:
        paths = list(_paths(match))
        if not paths or not any(p in own or os.path.basename(p.rstrip("/")) == name for p in paths):
            return True
    return False


def find_worktree(runner, issue, selector):
    """R2: an existing worktree named orca-loop-<repo>-<N> is reused instead of creating a second one."""
    # Orca suffixes -2, -3... when the name or branch is taken (measured live), so accept that suffix too.
    name = re.compile(re.escape(worktree_name(issue)) + r"(?:-\d+)?$")
    rows = _result(runner.run(["orca", "worktree", "list", "--repo", selector, "--limit", "1000", "--json"],
                              timeout=60)).get("worktrees", [])
    for row in rows:
        base = os.path.basename(str(row.get("path", "")).rstrip("/"))
        if name.match(str(row.get("displayName") or "")) or name.match(base):
            return {"path": row["path"], "branch": str(row.get("branch", "")).replace("refs/heads/", "")}
    return None


def create_worktree(runner, cfg, issue, selector):
    """-> {path, branch}. Only the Orca call: the caller persists the record BEFORE prepare_worktree (R7)."""
    existing = find_worktree(runner, issue, selector)
    if existing:
        return existing
    argv = ["orca", "worktree", "create", "--repo", selector, "--name", worktree_name(issue), "--no-parent",
            "--setup", "skip", "--issue", str(issue["number"]), "--json"]
    if issue["repo"] in cfg["base_refs"]:
        argv[-1:-1] = ["--base-branch", cfg["base_refs"][issue["repo"]]]
    res = runner.run(argv, timeout=300)
    wt = _result(res).get("worktree")
    if not wt:
        raise RuntimeError(f"orca worktree create failed ({res.code}): {res.out.strip()[:200]}")
    return {"path": wt["path"], "branch": wt.get("branch", "").replace("refs/heads/", "")}


def _git(runner, path, *args):
    res = runner.run(["git", "-C", path, *args])
    if res.code != 0 or not res.out.strip():
        raise RuntimeError(f"git {' '.join(args)} failed in {path} ({res.code}): {res.out.strip()[:200]}")
    return res.out.strip()


def prepare_worktree(runner, wt):
    """Fill base_sha and git_common_dir (F2) and keep .orca-loop/ out of git. Idempotent; raises RuntimeError."""
    wt["base_sha"] = wt.get("base_sha") or _git(runner, wt["path"], "rev-parse", "HEAD")
    wt["git_common_dir"] = _git(runner, wt["path"], "rev-parse", "--path-format=absolute", "--git-common-dir")
    exclude = _git(runner, wt["path"], "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
    with open(exclude, "a") as handle:
        handle.write("\n.orca-loop/\n")
