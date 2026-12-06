#!/usr/bin/env python3
"""Fail when a registry crate in Cargo.lock was published less than N days ago.

Exit codes: 0 clean, 1 offenders found, 3 network/API failure.
Only crates.io registry packages are checked; path and git sources are skipped.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
API = "https://crates.io/api/v1/crates/{name}/{version}"
USER_AGENT = "openforge-cooling-check (+https://github.com/dasomel/openforge)"
DELAY_SECONDS = 1.0


class NetworkError(Exception):
    pass


def parse_lock(text):
    """Return sorted (name, version) pairs of crates.io registry packages.

    Cargo.lock is machine-written TOML with flat `key = "value"` lines per
    [[package]] block, so a line parser avoids needing tomllib (Python 3.11+).
    """
    found = set()
    for block in re.split(r"^\[\[package\]\]\s*$", text, flags=re.M)[1:]:
        fields = dict(re.findall(r'^(name|version|source) = "([^"]*)"', block, flags=re.M))
        if fields.get("source") == REGISTRY:
            found.add((fields["name"], fields["version"]))
    return sorted(found)


def http_fetch(name, version):
    """Return the crates.io `created_at` string for one crate version."""
    request = urllib.request.Request(
        API.format(name=name, version=version),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)["version"]["created_at"]
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as exc:
        raise NetworkError(f"{name} {version}: {exc}") from exc


def published_date(created_at):
    return datetime.fromisoformat(created_at.replace("Z", "+00:00")).astimezone(timezone.utc).date()


def check(packages, today, min_age_days, fetch=http_fetch, cache=None, delay=DELAY_SECONDS):
    """Return offenders as dicts; `cache` maps "name@version" to created_at and is updated."""
    cache = {} if cache is None else cache
    offenders = []
    for name, version in packages:
        key = f"{name}@{version}"
        if key not in cache:
            if delay and cache.get("__fetched__"):
                time.sleep(delay)
            cache[key] = fetch(name, version)
            cache["__fetched__"] = True
        published = published_date(cache[key])
        age = (today - published).days
        if age < min_age_days:
            offenders.append(
                {"name": name, "version": version, "published": published.isoformat(), "age_days": age}
            )
    cache.pop("__fetched__", None)
    return offenders


def load_cache(path):
    if path and Path(path).is_file():
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return {}


def main(argv=None, fetch=http_fetch):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lockfile", default="Cargo.lock")
    parser.add_argument("--min-age-days", type=int, default=14)
    parser.add_argument("--today", type=date.fromisoformat, default=None, help="YYYY-MM-DD, default UTC today")
    parser.add_argument("--cache", help="JSON cache file for crates.io lookups")
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="NAME@VERSION",
        help="documented exception for one exact version (repeatable)",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)

    today = args.today or datetime.now(timezone.utc).date()
    packages = parse_lock(Path(args.lockfile).read_text(encoding="utf-8"))
    cache = load_cache(args.cache)
    try:
        offenders = check(packages, today, args.min_age_days, fetch=fetch, cache=cache)
        offenders = [o for o in offenders if f"{o['name']}@{o['version']}" not in args.allow]
    except NetworkError as exc:
        print(f"error: crates.io lookup failed: {exc}", file=sys.stderr)
        return 3
    finally:
        if args.cache:
            cache.pop("__fetched__", None)
            Path(args.cache).write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    if args.format == "json":
        print(json.dumps({"checked": len(packages), "offenders": offenders}, indent=2))
    elif offenders:
        print(f"{len(offenders)} crate version(s) younger than {args.min_age_days} days:")
        for o in offenders:
            print(f"  {o['name']} {o['version']} published {o['published']} ({o['age_days']}d old)")
    else:
        print(f"ok: {len(packages)} crates.io packages all at least {args.min_age_days} days old")
    return 1 if offenders else 0


if __name__ == "__main__":
    sys.exit(main())
