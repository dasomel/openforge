#!/usr/bin/env python3
"""Fail when a registry crate in Cargo.lock was published less than N days ago.

Exit codes: 0 clean, 1 offenders, an HTTP error status from crates.io, a bad
timestamp, an unused --allow or an expired --allow whose version is still too
young, 3 transport failure (no HTTP response). An expired --allow whose version
has since reached the minimum age only warns, so it can be removed at leisure.
Only crates.io registry packages are checked; path and git sources are skipped.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
API = "https://crates.io/api/v1/crates/{name}/{version}"
USER_AGENT = "openforge-cooling-check (+https://github.com/dasomel/openforge)"
DELAY_SECONDS = 1.0
BACKOFF_SECONDS = 2.0
MAX_RETRIES = 3
TIMESTAMP = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})$"
)


class NetworkError(Exception):
    """Transport failure with no HTTP response (DNS, connection, timeout)."""


class HttpStatusError(Exception):
    """crates.io answered with an HTTP error status."""

    def __init__(self, name, version, status):
        super().__init__(f"{name} {version}: HTTP {status}")
        self.status = status


class TimestampError(Exception):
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
    except urllib.error.HTTPError as exc:
        raise HttpStatusError(name, version, exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NetworkError(f"{name} {version}: {exc}") from exc
    except (KeyError, ValueError, TypeError) as exc:
        raise TimestampError(f"{name} {version}: unexpected crates.io response: {exc!r}") from exc


def fetch_with_retry(fetch, name, version, backoff=BACKOFF_SECONDS):
    """Retry HTTP 429 with exponential backoff; any other status is final."""
    for attempt in range(MAX_RETRIES + 1):
        try:
            return fetch(name, version)
        except HttpStatusError as exc:
            if exc.status != 429 or attempt == MAX_RETRIES:
                raise
            time.sleep(backoff * 2**attempt)


def published_date(created_at):
    """Parse ISO-8601 (any fractional length, Z or +HH:MM offset) to a UTC date.

    Hand-parsed because datetime.fromisoformat only accepts these shapes on 3.11+.
    """
    match = TIMESTAMP.match(created_at) if isinstance(created_at, str) else None
    if not match:
        raise TimestampError(f"unparseable timestamp {created_at!r}")
    year, month, day, hour, minute, second, _fraction, offset = match.groups()
    try:
        moment = datetime(int(year), int(month), int(day), int(hour), int(minute), int(second))
    except ValueError as exc:
        raise TimestampError(f"invalid timestamp {created_at!r}: {exc}") from exc
    if offset != "Z":
        sign = -1 if offset[0] == "-" else 1
        digits = offset[1:].replace(":", "")
        moment -= sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    return moment.date()


def check(packages, today, min_age_days, fetch=http_fetch, cache=None, delay=DELAY_SECONDS, backoff=BACKOFF_SECONDS):
    """Return offenders as dicts; `cache` maps "name@version" to created_at and is updated."""
    cache = {} if cache is None else cache
    offenders = []
    for name, version in packages:
        key = f"{name}@{version}"
        if key not in cache:
            if delay and cache.get("__fetched__"):
                time.sleep(delay)
            cache[key] = fetch_with_retry(fetch, name, version, backoff)
            cache["__fetched__"] = True
        try:
            published = published_date(cache[key])
        except TimestampError as exc:
            raise TimestampError(f"{key}: {exc}") from exc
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


def parse_allow(value):
    """Parse NAME@VERSION:YYYY-MM-DD into ("NAME@VERSION", expiry date)."""
    key, _, expiry = value.rpartition(":")
    if "@" not in key:
        raise argparse.ArgumentTypeError(f"{value!r}: expected NAME@VERSION:YYYY-MM-DD")
    try:
        return key, date.fromisoformat(expiry)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r}: expected NAME@VERSION:YYYY-MM-DD") from None


def main(argv=None, fetch=http_fetch, delay=DELAY_SECONDS, backoff=BACKOFF_SECONDS):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lockfile", default="Cargo.lock")
    parser.add_argument("--min-age-days", type=int, default=14)
    parser.add_argument("--today", type=date.fromisoformat, default=None, help="YYYY-MM-DD, default UTC today")
    parser.add_argument("--cache", help="JSON cache file for crates.io lookups")
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        type=parse_allow,
        metavar="NAME@VERSION:YYYY-MM-DD",
        help="documented exception for one exact version, valid through the expiry date (repeatable)",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)

    today = args.today or datetime.now(timezone.utc).date()
    packages = parse_lock(Path(args.lockfile).read_text(encoding="utf-8"))
    cache = load_cache(args.cache)
    locked = {f"{n}@{v}" for n, v in packages}
    problems = []
    warnings = []
    allowed = set()
    expired = {}
    for key, expiry in args.allow:
        if key not in locked:
            problems.append(f"unused allowance {key}: no such locked package")
        elif today > expiry:
            expired[key] = expiry
        else:
            allowed.add(key)
    try:
        offenders = check(packages, today, args.min_age_days, fetch=fetch, cache=cache, delay=delay, backoff=backoff)
        too_young = {f"{o['name']}@{o['version']}" for o in offenders}
        offenders = [o for o in offenders if f"{o['name']}@{o['version']}" not in allowed]
    except NetworkError as exc:
        print(f"error: crates.io lookup failed: {exc}", file=sys.stderr)
        return 3
    except (HttpStatusError, TimestampError) as exc:
        print(f"error: crates.io check failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if args.cache:
            cache.pop("__fetched__", None)
            Path(args.cache).write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    for key, expiry in sorted(expired.items()):
        if key in too_young:
            problems.append(f"expired allowance {key}: expired {expiry.isoformat()}")
        else:
            warnings.append(
                f"expired allowance {key}: expired {expiry.isoformat()}, but the version is now at least "
                f"{args.min_age_days} days old; remove it"
            )

    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)

    if args.format == "json":
        print(json.dumps({"checked": len(packages), "offenders": offenders}, indent=2))
    elif offenders:
        print(f"{len(offenders)} crate version(s) younger than {args.min_age_days} days:")
        for o in offenders:
            print(f"  {o['name']} {o['version']} published {o['published']} ({o['age_days']}d old)")
    else:
        print(f"ok: {len(packages)} crates.io packages all at least {args.min_age_days} days old")
    return 1 if offenders or problems else 0


if __name__ == "__main__":
    sys.exit(main())
