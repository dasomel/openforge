import copy
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "templates" / "scripts" / "check-version-matrix.py"
spec = importlib.util.spec_from_file_location("check_version_matrix", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

TODAY = date(2026, 12, 15)
BASE = {
    "version": "openforge-version-matrix/v1",
    "as_of": "2026-12-15",
    "policy": {
        "dependency_cooling_days": 14,
        "kubernetes_support_window_minors": 3,
        "eol_warning_days": 60,
        "lifecycle_max_age_days": 45,
    },
    "upstream": {
        "kubernetes": {
            "minors": {
                "1.34": {"eol": "2026-10-27"},
                "1.35": {"eol": "2027-02-28"},
                "1.36": {"eol": "2027-06-28"},
                "1.37": {"eol": "2027-10-28"},
            }
        },
        "components": {
            "go": {"lines": {"1.26": {"eol": "2027-02-11"}, "1.27": {"eol": "2027-08-11"}}},
            "mysql": {"lines": {"8.0": {"eol": "2026-04-30"}}},
        },
    },
    "projects": [
        {
            "project": "alpha",
            "kubernetes": {"applicable": True, "pinned": "1.37.4", "tested": ["1.37"], "declared_support": ["1.35", "1.37"]},
            "toolchains": {"go": "1.27.5"},
        },
        {"project": "beta", "kubernetes": {"applicable": False}},
        {"project": "gamma", "excluded": "not surveyed yet"},
    ],
}
IDS = {"alpha", "beta", "gamma"}


def run(matrix, now=TODAY, ids=IDS):
    return module.check(matrix, ids, now)


class VersionMatrixTests(unittest.TestCase):
    def test_clean_matrix_has_no_findings(self):
        findings = run(copy.deepcopy(BASE))
        self.assertEqual(findings.errors, [])
        self.assertEqual(findings.warnings, [])

    def test_pinned_kubernetes_past_eol_is_an_error(self):
        matrix = copy.deepcopy(BASE)
        matrix["projects"][0]["kubernetes"]["pinned"] = "1.34.13"
        findings = run(matrix)
        self.assertTrue(any("pinned Kubernetes 1.34 is past upstream EOL" in e for e in findings.errors))
        self.assertTrue(any("behind the newest supported minor 1.37" in w for w in findings.warnings))

    def test_tested_only_eol_minor_is_a_warning(self):
        matrix = copy.deepcopy(BASE)
        matrix["projects"][0]["kubernetes"]["tested"] = ["1.34", "1.37"]
        findings = run(matrix)
        self.assertEqual(findings.errors, [])
        self.assertTrue(any("tested Kubernetes 1.34 is past upstream EOL" in w for w in findings.warnings))

    def test_eol_within_warning_window(self):
        matrix = copy.deepcopy(BASE)
        matrix["projects"][0]["toolchains"]["go"] = "1.26.11"
        findings = run(matrix)
        self.assertEqual(findings.errors, [])
        self.assertTrue(any("go 1.26 reaches upstream EOL on 2027-02-11" in w for w in findings.warnings))
        later = run(matrix, now=date(2027, 2, 12))
        self.assertTrue(any("go 1.26 is past upstream EOL" in e for e in later.errors))

    def test_component_past_eol_is_an_error(self):
        matrix = copy.deepcopy(BASE)
        matrix["projects"][1]["components"] = {"mysql": "8.0"}
        findings = run(matrix)
        self.assertTrue(any("mysql 8.0 is past upstream EOL" in e for e in findings.errors))

    def test_missing_project_and_unknown_project(self):
        matrix = copy.deepcopy(BASE)
        matrix["projects"] = matrix["projects"][:2] + [{"project": "zeta", "kubernetes": {"applicable": False}}]
        findings = run(matrix)
        self.assertTrue(any("unknown project 'zeta'" in e for e in findings.errors))
        self.assertTrue(any("missing projects" in e and "gamma" in e for e in findings.errors))

    def test_missing_declared_range_warns(self):
        matrix = copy.deepcopy(BASE)
        matrix["projects"][0]["kubernetes"]["declared_support"] = None
        findings = run(matrix)
        self.assertTrue(any("no declared supported Kubernetes range" in w for w in findings.warnings))

    def test_stale_lifecycle_data_warns(self):
        findings = run(copy.deepcopy(BASE), now=date(2027, 2, 1))
        self.assertTrue(any("lifecycle data is 48 days old" in w for w in findings.warnings))

    def test_future_as_of_and_bad_version_are_errors(self):
        matrix = copy.deepcopy(BASE)
        matrix["version"] = "v0"
        matrix["as_of"] = "2027-01-01"
        findings = run(matrix)
        self.assertTrue(any("version must be" in e for e in findings.errors))
        self.assertTrue(any("in the future" in e for e in findings.errors))

    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects.json"
            projects.write_text(json.dumps({"projects": [{"id": i} for i in sorted(IDS)]}), encoding="utf-8")
            matrix_path = Path(tmp) / "matrix.json"

            def exit_code(matrix, *extra):
                matrix_path.write_text(json.dumps(matrix), encoding="utf-8")
                with redirect_stdout(io.StringIO()):
                    return module.main(["--matrix", str(matrix_path), "--projects", str(projects), "--now", "2026-12-15", *extra])

            self.assertEqual(exit_code(copy.deepcopy(BASE)), 0)
            warn = copy.deepcopy(BASE)
            warn["projects"][0]["kubernetes"]["declared_support"] = None
            self.assertEqual(exit_code(warn), 3)
            bad = copy.deepcopy(BASE)
            bad["projects"][1]["components"] = {"mysql": "8.0"}
            self.assertEqual(exit_code(bad), 1)
            self.assertEqual(exit_code(bad, "--warn-only"), 0)

    def test_repository_matrix_is_valid_structurally(self):
        matrix = json.loads((SCRIPT.parents[2] / "portfolio" / "version-matrix.json").read_text(encoding="utf-8"))
        projects = json.loads((SCRIPT.parents[2] / "portfolio" / "projects.json").read_text(encoding="utf-8"))
        ids = {p["id"] for p in projects["projects"]}
        findings = module.check(matrix, ids, date.fromisoformat(matrix["as_of"]))
        structural = [e for e in findings.errors if "past upstream EOL" not in e]
        self.assertEqual(structural, [])


if __name__ == "__main__":
    unittest.main()
