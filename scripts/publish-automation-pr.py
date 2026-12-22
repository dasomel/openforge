#!/usr/bin/env python3
"""Publish generated changes as one automation PR: update the open one, else open a new one (#203).

Run inside a checkout of the base branch whose working tree already holds the generated
files. The configured `git config user.email` is the bot identity. `PUSH_REMOTE` (default
`origin`) is where branches are fetched from and pushed to; it may carry a token, so it is
read from the environment and never printed.

An update is a commit with parents (PR head, checked-out base) and the tree of "base plus
this run's change": the push is a fast-forward and the PR merges cleanly again. Nothing is
force-pushed, closed or deleted.

Exit status: 0 done or nothing to do; 3 the new branch was pushed but `gh pr create`
failed; anything else is an error.

Reusable-workflow callers pin the workflow by SHA but run this file from main, so keep the
command line backward compatible.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

BASE_BRANCH = "main"
PR_CREATE_FAILED = 3


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True)
    if result.returncode != 0:
        # Only the subcommand: the arguments may contain the token-bearing remote URL.
        sys.exit(f"git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def newest_open_pr(repo: str, prefix: str, suffix: str) -> tuple[int, str] | None:
    """Newest open same-repository PR whose head is `prefix` plus a run suffix shaped like `suffix`."""
    result = subprocess.run(
        ["gh", "pr", "list", "--repo", repo, "--base", BASE_BRANCH, "--state", "open",
         "--limit", "1000", "--json", "number,headRefName,isCrossRepository"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        sys.exit(f"gh pr list failed, not publishing: {result.stderr.strip()}")
    # Exact match on the whole name: project ids can be prefixes of one another.
    pattern = re.escape(prefix) + r"-\d+" * len(suffix.split("-"))
    matches = [
        (pr["number"], pr["headRefName"])
        for pr in json.loads(result.stdout)
        if not pr["isCrossRepository"] and re.fullmatch(pattern, pr["headRefName"])
    ]
    return max(matches, default=None)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, help="owner/name that holds the PR")
    parser.add_argument("--prefix", required=True, help="branch name without the run suffix")
    parser.add_argument("--suffix", required=True, help="numeric run suffix, e.g. 123 or 123-1")
    parser.add_argument("--title", required=True)
    parser.add_argument("--message", required=True, help="commit message")
    parser.add_argument("--body-file", required=True)
    parser.add_argument("paths", nargs="+", help="generated paths to commit")
    args = parser.parse_args()
    remote = os.environ.get("PUSH_REMOTE") or "origin"

    git("add", "--", *args.paths)
    if not git("diff", "--cached", "--name-only"):
        print("No change to publish.")
        return 0

    bot = git("config", "user.email")
    base = git("rev-parse", "HEAD")
    tree = git("write-tree")
    existing = newest_open_pr(args.repo, args.prefix, args.suffix)

    if existing:
        number, branch = existing
        # A shallow checkout cannot list the branch's own commits or connect its history.
        if git("rev-parse", "--is-shallow-repository") == "true":
            git("fetch", "--quiet", "--unshallow", remote, BASE_BRANCH)
        git("fetch", "--quiet", remote, f"refs/heads/{branch}")
        head = git("rev-parse", "FETCH_HEAD")
        emails = git("log", "--format=%ae%n%ce", f"{base}..{head}").split()
        if any(email != bot for email in emails):
            print(f"::warning::PR #{number} ({branch}) has commits not made by {bot}; "
                  "leaving it untouched and opening a new PR.")
        elif git("rev-parse", f"{head}^{{tree}}") == tree:
            print(f"PR #{number} is already up to date.")
            return 0
        else:
            commit = git("commit-tree", tree, "-p", head, "-p", base, "-m", args.message)
            git("push", "--quiet", remote, f"{commit}:refs/heads/{branch}")
            subprocess.run(
                ["gh", "pr", "edit", str(number), "--repo", args.repo, "--body-file", args.body_file],
                check=True,
            )
            print(f"Updated PR #{number} ({branch}).")
            return 0

    branch = f"{args.prefix}-{args.suffix}"
    commit = git("commit-tree", tree, "-p", base, "-m", args.message)
    git("push", "--quiet", remote, f"{commit}:refs/heads/{branch}")
    created = subprocess.run(
        ["gh", "pr", "create", "--repo", args.repo, "--base", BASE_BRANCH, "--head", branch,
         "--title", args.title, "--body-file", args.body_file]
    )
    return 0 if created.returncode == 0 else PR_CREATE_FAILED


if __name__ == "__main__":
    sys.exit(main())
