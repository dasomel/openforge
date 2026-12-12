import importlib.util
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check-cargo-cooling.py"
spec = importlib.util.spec_from_file_location("cargo_cooling", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

REG = module.REGISTRY
LOCK = f"""version = 4

[[package]]
name = "old-crate"
version = "1.0.0"
source = "{REG}"
checksum = "aa"

[[package]]
name = "fresh-crate"
version = "2.0.0"
source = "{REG}"
checksum = "bb"

[[package]]
name = "local-path"
version = "0.1.0"

[[package]]
name = "from-git"
version = "0.2.0"
source = "git+https://example.com/x.git#abc"
"""
CLEAN_LOCK = LOCK.replace('name = "fresh-crate"', 'name = "old-crate2"')
TODAY = date(2026, 12, 6)
DATES = {
    "old-crate": "2026-01-01T00:00:00.000000+00:00",
    "old-crate2": "2026-11-22T00:00:00Z",  # exactly 14 days: allowed
    "fresh-crate": "2026-12-01T10:00:00+00:00",
}
calls = []


def fake_fetch(name, version):
    calls.append(name)
    return DATES[name]


def failing_fetch(name, version):
    raise module.NetworkError(f"{name} {version}: unreachable")


class CoolingTests(unittest.TestCase):
    def setUp(self):
        calls.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def lock(self, text):
        path = self.dir / "Cargo.lock"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def run_main(self, text, fetch, *extra):
        argv = ["--lockfile", self.lock(text), "--today", TODAY.isoformat(), *extra]
        return module.main(argv, fetch=fetch, delay=0, backoff=0)

    def test_parse_skips_path_and_git_sources(self):
        self.assertEqual(
            module.parse_lock(LOCK), [("fresh-crate", "2.0.0"), ("old-crate", "1.0.0")]
        )

    def test_clean_lockfile_exits_zero_and_skips_path_dependency(self):
        self.assertEqual(self.run_main(CLEAN_LOCK, fake_fetch, "--cache", str(self.dir / "c.json")), 0)
        self.assertNotIn("local-path", calls)
        self.assertNotIn("from-git", calls)

    def test_offender_exits_one_and_is_listed(self):
        offenders = module.check(
            module.parse_lock(LOCK), TODAY, 14, fetch=fake_fetch, delay=0
        )
        self.assertEqual(
            offenders,
            [{"name": "fresh-crate", "version": "2.0.0", "published": "2026-12-01", "age_days": 5}],
        )
        self.assertEqual(self.run_main(LOCK, fake_fetch), 1)

    def test_allow_exempts_exact_version_only(self):
        self.assertEqual(self.run_main(LOCK, fake_fetch, "--allow", "fresh-crate@2.0.0:2027-01-01"), 0)
        self.assertEqual(self.run_main(LOCK, fake_fetch, "--allow", "fresh-crate@9.9.9:2027-01-01"), 1)

    def test_json_format_reports_offenders(self):
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.run_main(LOCK, fake_fetch, "--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out.getvalue())["offenders"][0]["name"], "fresh-crate")

    def test_network_error_exits_three(self):
        self.assertEqual(self.run_main(LOCK, failing_fetch), 3)

    def test_cache_avoids_refetch(self):
        cache = self.dir / "c.json"
        self.run_main(CLEAN_LOCK, fake_fetch, "--cache", str(cache))
        first = len(calls)
        self.assertEqual(first, 2)
        self.assertNotIn("__fetched__", json.loads(cache.read_text()))
        self.assertEqual(self.run_main(CLEAN_LOCK, failing_fetch, "--cache", str(cache)), 0)

    def test_allow_requires_expiry_format(self):
        with self.assertRaises(SystemExit):
            self.run_main(LOCK, fake_fetch, "--allow", "fresh-crate@2.0.0")

    def test_allow_valid_through_expiry_date(self):
        self.assertEqual(self.run_main(LOCK, fake_fetch, "--allow", "fresh-crate@2.0.0:2026-12-06"), 0)

    def test_expired_allowance_fails(self):
        self.assertEqual(self.run_main(LOCK, fake_fetch, "--allow", "fresh-crate@2.0.0:2026-12-05"), 1)

    def test_expired_allowance_for_matured_version_only_warns(self):
        import contextlib
        import io

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = self.run_main(CLEAN_LOCK, fake_fetch, "--allow", "old-crate2@2.0.0:2026-12-05")
        self.assertEqual(code, 0)
        self.assertIn("warning: expired allowance old-crate2@2.0.0", err.getvalue())
        self.assertIn("remove it", err.getvalue())

    def test_unused_allowance_fails(self):
        self.assertEqual(self.run_main(CLEAN_LOCK, fake_fetch, "--allow", "ghost@1.0.0:2027-01-01"), 1)

    def test_two_versions_of_one_crate_are_both_checked(self):
        lock = f"""[[package]]
name = "dup"
version = "1.0.0"
source = "{REG}"

[[package]]
name = "dup"
version = "1.1.0"
source = "{REG}"
"""
        dates = {"1.0.0": "2026-01-01T00:00:00Z", "1.1.0": "2026-12-05T00:00:00Z"}
        seen = []

        def fetch(name, version):
            seen.append(version)
            return dates[version]

        self.assertEqual(self.run_main(lock, fetch), 1)
        self.assertEqual(sorted(seen), ["1.0.0", "1.1.0"])
        offenders = module.check(module.parse_lock(lock), TODAY, 14, fetch=fetch, delay=0)
        self.assertEqual([(o["name"], o["version"]) for o in offenders], [("dup", "1.1.0")])

    def test_http_4xx_exits_one(self):
        for status in (403, 404, 429):
            def fetch(name, version, status=status):
                raise module.HttpStatusError(name, version, status)

            with self.subTest(status=status):
                self.assertEqual(self.run_main(CLEAN_LOCK, fetch), 1)

    def test_429_recovers_after_retry(self):
        attempts = []

        def fetch(name, version):
            attempts.append(name)
            if len(attempts) == 1:
                raise module.HttpStatusError(name, version, 429)
            return "2026-01-01T00:00:00Z"

        self.assertEqual(self.run_main(CLEAN_LOCK, fetch), 0)
        self.assertEqual(len(attempts), 3)  # one retry plus the second crate

    def test_429_gives_up_after_max_retries(self):
        attempts = []

        def fetch(name, version):
            attempts.append(name)
            raise module.HttpStatusError(name, version, 429)

        self.assertEqual(self.run_main(CLEAN_LOCK, fetch), 1)
        self.assertEqual(len(attempts), module.MAX_RETRIES + 1)

    def test_transport_error_exits_three_not_http(self):
        self.assertEqual(self.run_main(LOCK, failing_fetch), 3)

    def test_fractional_second_timestamps_of_any_length(self):
        for stamp in (
            "2026-01-02T03:04:05Z",
            "2026-01-02T03:04:05.1Z",
            "2026-01-02T03:04:05.123Z",
            "2026-01-02T03:04:05.123456789+00:00",
        ):
            with self.subTest(stamp=stamp):
                self.assertEqual(module.published_date(stamp), date(2026, 1, 2))

    def test_offset_converts_to_utc_date(self):
        self.assertEqual(module.published_date("2026-01-02T01:00:00.5+03:00"), date(2026, 1, 1))

    def test_bad_timestamp_exits_one(self):
        self.assertEqual(self.run_main(CLEAN_LOCK, lambda n, v: "yesterday"), 1)


if __name__ == "__main__":
    unittest.main()
