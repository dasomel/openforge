"""plan-branch-protection.sh against a stub `gh`; nothing here reaches GitHub."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "templates/scripts/plan-branch-protection.sh"
BASE = ["repository-check", "adr-validation", "supply-chain", "compliance-tests", "markdown"]
EXTRA = ["rust-quality", "portfolio-validation", "agent-contract"]

STUB = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

root = Path(os.environ["STUB_DIR"])
cfg = json.loads((root / "cfg.json").read_text())
args = sys.argv[1:]
with (root / "calls.log").open("a") as log:
    log.write(json.dumps(args) + "\n")
if "-X" in args:
    (root / "payload.json").write_text(sys.stdin.read())
elif args[1].endswith("/check-runs"):
    print("\n".join(cfg["checks"]))
elif args[1].endswith("/protection"):
    status, body, err = cfg["protection"]
    print(body)
    print(err, file=sys.stderr)
    sys.exit(status)
else:
    print("abc123")
"""

NOT_PROTECTED = [1, '{"message":"Branch not protected","status":"404"}',
                 "gh: Branch not protected (HTTP 404)"]


def protected(required):
    return [0, json.dumps({"required_status_checks": required}), ""]


class PlanBranchProtectionTest(unittest.TestCase):
    def run_script(self, checks, protection=NOT_PROTECTED, apply=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        gh = root / "gh"
        gh.write_text(STUB)
        gh.chmod(0o755)
        (root / "cfg.json").write_text(json.dumps({"checks": checks, "protection": protection}))
        env = dict(os.environ, STUB_DIR=str(root), PATH=f"{root}{os.pathsep}{os.environ['PATH']}")
        # /bin/bash is 3.2 on macOS, the oldest shell the template must support.
        command = ["/bin/bash", str(SCRIPT), "o/r", "main"] + (["--apply"] if apply else [])
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        payload = root / "payload.json"
        self.payload = json.loads(payload.read_text()) if payload.exists() else None
        self.calls = (root / "calls.log").read_text()
        return result

    def enforced(self):
        return [check["context"] for check in self.payload["required_status_checks"]["checks"]]

    def test_enforces_the_extra_gates_when_observed(self):
        result = self.run_script(BASE + EXTRA)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.enforced(), BASE + EXTRA)
        self.assertTrue(self.payload["required_status_checks"]["strict"])

    def test_repo_without_the_extra_gates_is_not_asked_for_them(self):
        result = self.run_script(BASE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.enforced(), BASE)
        for name in EXTRA:
            self.assertIn(f"- {name} (not observed", result.stdout)
            self.assertNotIn(f"? {name}", result.stdout)

    def test_substring_match_never_enforces_unobserved_contexts(self):
        result = self.run_script(["repository-check (ubuntu)", "rust-quality (ubuntu)"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("BLOCKED", result.stdout)
        self.assertIsNone(self.payload)

    def test_preserves_existing_contexts_and_app_bindings(self):
        existing = {
            "contexts": ["markdown", "manual-gate", "any-app", "legacy-only"],
            "checks": [
                {"context": "markdown", "app_id": 15368},
                {"context": "manual-gate", "app_id": 42},
                {"context": "any-app", "app_id": None},
            ],
        }
        result = self.run_script(BASE, protected(existing))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.payload["required_status_checks"]["checks"],
            [
                {"context": "markdown", "app_id": 15368},
                {"context": "manual-gate", "app_id": 42},
                {"context": "any-app", "app_id": -1},
                {"context": "legacy-only"},
            ] + [{"context": name} for name in BASE if name != "markdown"],
        )

    def test_protected_branch_without_status_checks_applies_the_plan(self):
        result = self.run_script(BASE, [0, "{}", ""])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.enforced(), BASE)

    def test_unreadable_protection_stops_the_apply(self):
        failures = {
            "no permission": [1, '{"message":"Not Found"}', "gh: Not Found (HTTP 404)"],
            "server error": [1, "", "gh: Server Error (HTTP 502)"],
            "no response": [1, "", "error connecting to api.github.com"],
            "not json": [0, "<html>", ""],
        }
        for label, protection in failures.items():
            with self.subTest(label):
                result = self.run_script(BASE, protection)
                self.assertNotEqual(result.returncode, 0)
                self.assertIsNone(self.payload)
                self.assertNotIn('"-X"', self.calls)

    def test_dry_run_never_mutates(self):
        result = self.run_script(BASE + EXTRA, apply=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Contexts to be enforced (8)", result.stdout)
        self.assertIsNone(self.payload)
        self.assertNotIn('"-X"', self.calls)


if __name__ == "__main__":
    unittest.main()
