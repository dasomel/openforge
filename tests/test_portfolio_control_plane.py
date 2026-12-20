import datetime as dt
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "templates" / "scripts" / "generate-portfolio.py"
SPEC = importlib.util.spec_from_file_location("openforge_portfolio", SCRIPT)
assert SPEC and SPEC.loader
portfolio = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(portfolio)


class PortfolioControlPlaneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.projects = portfolio.load_json(ROOT / "portfolio" / "projects.json")
        cls.relationships = portfolio.load_json(ROOT / "portfolio" / "relationships.json")
        cls.milestones = portfolio.load_json(ROOT / "portfolio" / "milestones.json")
        cls.maintenance = portfolio.load_json(ROOT / "portfolio" / "maintenance.json")
        cls.agent_audit = portfolio.load_agent_audit(ROOT / "portfolio" / "agent-audit.json")

    def test_registry_is_valid(self):
        self.assertEqual(
            [],
            portfolio.validate_registry(self.projects, self.relationships, self.milestones),
        )

    def test_status_example_is_valid(self):
        path = ROOT / "templates" / "portfolio" / "status.example.json"
        self.assertEqual(
            [],
            portfolio.validate_status_payload(path, self.projects, self.milestones),
        )

    def test_unknown_relationship_target_fails_closed(self):
        relationships = json.loads(json.dumps(self.relationships))
        relationships["relationships"].append(
            {
                "source": "openforge",
                "target": "does-not-exist",
                "type": "standardizes",
                "impact": "high",
                "scope": "test",
            }
        )
        errors = portfolio.validate_registry(self.projects, relationships, self.milestones)
        self.assertTrue(any("unknown target" in error for error in errors))

    def _relationships_with_first_edge(self, **changes):
        relationships = json.loads(json.dumps(self.relationships))
        edge = relationships["relationships"][0]
        for key, value in changes.items():
            if value is None:
                edge.pop(key, None)
            else:
                edge[key] = value
        return relationships

    def test_every_relationship_states_status_and_evidence(self):
        allowed = set(self.relationships["relationship_statuses"])
        self.assertEqual({"implemented", "tested", "proposed", "absent"}, allowed)
        for edge in self.relationships["relationships"]:
            self.assertIn(edge.get("status"), allowed)
            if edge["status"] in {"implemented", "tested"}:
                self.assertTrue(edge["evidence"].startswith("https://"))
            else:
                self.assertNotIn("evidence", edge)

    def test_relationship_without_status_fails_closed(self):
        relationships = self._relationships_with_first_edge(status=None, evidence=None)
        errors = portfolio.validate_registry(self.projects, relationships, self.milestones)
        self.assertTrue(any("unsupported status" in error for error in errors))

    def test_relationship_with_unknown_status_fails_closed(self):
        relationships = self._relationships_with_first_edge(status="done")
        errors = portfolio.validate_registry(self.projects, relationships, self.milestones)
        self.assertTrue(any("unsupported status" in error for error in errors))

    def test_relationship_with_non_string_status_fails_closed(self):
        for status in (["implemented"], {"s": 1}, 1):
            relationships = self._relationships_with_first_edge(status=status)
            errors = portfolio.validate_registry(self.projects, relationships, self.milestones)
            self.assertTrue(any("unsupported status" in error for error in errors), status)

    def test_implemented_or_tested_relationship_requires_https_evidence(self):
        for status in ("implemented", "tested"):
            for evidence in (None, "", "http://example.com/x", "not a url"):
                relationships = self._relationships_with_first_edge(status=status, evidence=evidence)
                errors = portfolio.validate_registry(self.projects, relationships, self.milestones)
                self.assertTrue(any("requires https evidence" in error for error in errors), (status, evidence))

    def test_proposed_or_absent_relationship_cannot_carry_evidence(self):
        for status in ("proposed", "absent"):
            relationships = self._relationships_with_first_edge(status=status, evidence="https://example.com/x")
            errors = portfolio.validate_registry(self.projects, relationships, self.milestones)
            self.assertTrue(any("must not carry evidence" in error for error in errors), status)

    def test_relationship_status_vocabulary_is_required(self):
        relationships = json.loads(json.dumps(self.relationships))
        del relationships["relationship_statuses"]
        errors = portfolio.validate_registry(self.projects, relationships, self.milestones)
        self.assertTrue(any("relationship_statuses" in error for error in errors))

    def test_architecture_renders_relationship_status_and_evidence(self):
        architecture = portfolio.render_architecture(self.projects, self.relationships)
        self.assertIn("## Relationship status", architecture)
        implemented = next(e for e in self.relationships["relationships"] if e["status"] == "implemented")
        self.assertIn(implemented["evidence"], architecture)
        self.assertIn("| proposed |", architecture)

    def test_new_project_with_unknown_architecture_category_fails_closed(self):
        projects = json.loads(json.dumps(self.projects))
        projects["projects"].append(
            {
                "id": "future-project",
                "repository": "dasomel/future-project",
                "name": "Future Project",
                "category": "Unregistered Architecture Category",
                "archetype": "Experiment",
                "development_status": "active",
                "adoption_percent": None,
                "role": "experiment",
                "domains": ["test"],
            }
        )
        errors = portfolio.validate_registry(projects, self.relationships, self.milestones)
        self.assertTrue(any("not assigned to any group" in error for error in errors))

    def test_architecture_category_cannot_belong_to_multiple_groups(self):
        projects = portfolio.project_map(self.projects)
        groups = {
            key: {
                "label": value["label"],
                "categories": set(value["categories"]),
            }
            for key, value in portfolio.ARCHITECTURE_GROUPS.items()
        }
        groups["Platform"]["categories"].add("Developer Tooling")
        _, errors = portfolio.architecture_assignments(projects, groups)
        self.assertTrue(any("belongs to multiple groups" in error for error in errors))
        self.assertTrue(any("egovframe-launcher" in error and "multiple groups" in error for error in errors))

    def test_status_repository_identity_mismatch_is_rejected(self):
        example = portfolio.load_json(ROOT / "templates" / "portfolio" / "status.example.json")
        example["repository"] = "someone/else"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "status.json"
            path.write_text(json.dumps(example), encoding="utf-8")
            errors = portfolio.validate_status_payload(path, self.projects, self.milestones)
        self.assertTrue(any("repository mismatch" in error for error in errors))

    def test_dashboard_and_graph_renderers_have_expected_sections(self):
        dashboard = portfolio.render_dashboard(self.projects, self.milestones, self.agent_audit)
        architecture = portfolio.render_architecture(self.projects, self.relationships)
        impact = portfolio.render_impact(self.projects, self.relationships)
        self.assertIn("OpenForge OSS Portfolio Dashboard", dashboard)
        self.assertIn("[Narwhal](https://github.com/dasomel/narwhal)", dashboard)
        self.assertNotIn("narwhal-portal", dashboard)
        self.assertNotIn("beluga-manager", dashboard)
        self.assertIn("flowchart TB", architecture)
        self.assertIn('siqoq["Siqoq\\nexperiment"]', architecture)
        self.assertIn("adr-0013-agent-execution-security", impact)

    @staticmethod
    def _dashboard_evidence_fixture():
        """A small synthetic projects doc exercising the dashboard's revision/evidence/
        capability-verification rendering, independent of live portfolio/projects.json
        values (which change via automated portfolio-status/* PRs)."""
        return {
            "projects": [
                {
                    "id": "proj-with-evidence",
                    "repository": "acme/proj-with-evidence",
                    "name": "Proj With Evidence",
                    "development_status": "active",
                    "adoption_percent": None,
                    "role": "adopter",
                    "domains": ["testing"],
                    "status": {
                        "revision": "abc1234",
                        "evidence": {
                            "commit": "abc1234def5678901234567890123456789abcd",
                            "ci": "pass",
                            "security": "pass",
                            "runtime": "partial",
                        },
                        "capabilities": {
                            "sample-capability": {
                                "verification": {
                                    "unit": "pass",
                                    "integration": "pass",
                                    "runtime": "pass",
                                    "security": "pass",
                                },
                            },
                        },
                    },
                },
                {
                    "id": "proj-without-status",
                    "repository": "acme/proj-without-status",
                    "name": "Proj Without Status",
                    "development_status": "active",
                    "adoption_percent": None,
                    "role": "portfolio-governance",
                    "domains": ["standards", "governance"],
                },
            ],
        }

    def test_dashboard_exposes_revision_evidence_and_capability_verification(self):
        projects_doc = self._dashboard_evidence_fixture()
        dashboard = portfolio.render_dashboard(
            projects_doc, {"milestones": []}, {"repositories": []}
        )
        fixture_projects = portfolio.project_map(projects_doc)
        with_evidence = fixture_projects["proj-with-evidence"]
        without_status = fixture_projects["proj-without-status"]

        # A project with a recorded status/evidence gets a linked short-SHA revision
        # and a compact ci/security/runtime evidence summary.
        commit = with_evidence["status"]["evidence"]["commit"]
        revision = with_evidence["status"]["revision"]
        self.assertIn(
            f"[`{revision}`](https://github.com/{with_evidence['repository']}/commit/{commit})",
            dashboard,
        )
        self.assertIn(portfolio.fmt_revision(with_evidence), dashboard)
        self.assertIn(portfolio.fmt_evidence(with_evidence), dashboard)
        self.assertIn("ci: pass · security: pass · runtime: partial", dashboard)

        # Per-capability verification is rendered as a compact unit/integration/runtime/security summary.
        [(name, capability_id, summary)] = portfolio.capability_verification_rows(with_evidence)
        self.assertIn(f"| {name} | `{capability_id}` | {summary} |", dashboard)
        self.assertIn(
            "| Proj With Evidence | `sample-capability` | "
            "unit pass · integration pass · runtime pass · security pass |",
            dashboard,
        )

        # A project with no recorded status/evidence renders "—" rather than inventing a value.
        self.assertEqual(portfolio.fmt_revision(without_status), "—")
        self.assertEqual(portfolio.fmt_evidence(without_status), "—")
        self.assertIn(
            f"| {portfolio.repo_link(without_status)} | `{without_status['role']}` | "
            f"**{without_status['development_status']}** | "
            f"{portfolio.fmt_percent(without_status.get('adoption_percent'))} | "
            f"{', '.join(without_status['domains'])} | — | — |",
            dashboard,
        )

    def test_fmt_revision_and_evidence_render_dash_when_absent(self):
        self.assertEqual(portfolio.fmt_revision({"repository": "org/repo"}), "—")
        self.assertEqual(portfolio.fmt_evidence({"repository": "org/repo"}), "—")
        self.assertEqual(portfolio.capability_verification_rows({"name": "X"}), [])

    def test_fmt_revision_without_commit_is_unlinked(self):
        project = {"repository": "org/repo", "status": {"revision": "abc1234"}}
        self.assertEqual(portfolio.fmt_revision(project), "`abc1234`")

    # -- agent_audit dashboard input (issue #39) --------------------------------------------

    @staticmethod
    def _agent_audit_fixture(repo_overrides=None):
        """A small synthetic agent-audit.json doc, shaped like portfolio/agent-audit.json."""
        repo_a = {
            "repository": "dasomel/repo-a",
            "revision": "a" * 40,
            "false_green_findings": ["stub test marked passing"],
            "deterministic_controls": {"formatting": True, "lint": True, "tests": False},
            "agent_skills": {
                "canonical_count": 2,
                "canonical": [
                    {"maturity": "draft", "evidence_present": False},
                    {"maturity": "verified", "evidence_present": True},
                ],
                "adapter_count": 1,
                "maturity_counts": {"draft": 1, "verified": 1, "stable": 0, "deprecated": 0, "unspecified": 0},
                "evidence_backed_mature_count": 1,
                "error_count": 1,
                "warning_count": 2,
            },
        }
        repo_b = {
            "repository": "dasomel/repo-b",
            "revision": "b" * 40,
            "false_green_findings": [],
            "deterministic_controls": {"formatting": True, "lint": True, "tests": True},
            "agent_skills": {
                "canonical_count": 1,
                "canonical": [{"maturity": "stable", "evidence_present": True}],
                "adapter_count": 0,
                "maturity_counts": {"draft": 0, "verified": 0, "stable": 1, "deprecated": 0, "unspecified": 0},
                "evidence_backed_mature_count": 1,
                "error_count": 0,
                "warning_count": 0,
            },
        }
        if repo_overrides:
            repo_a.update(repo_overrides.get("repo_a", {}))
            repo_b.update(repo_overrides.get("repo_b", {}))
        return {
            "schemaVersion": "openforge-agent-audit-matrix/v1",
            "priority_repositories": ["dasomel/repo-a", "dasomel/repo-b"],
            "repositories": [repo_a, repo_b],
        }

    def test_agent_audit_summary_matches_synthetic_fixture(self):
        view = portfolio.build_agent_audit_view(self._agent_audit_fixture())
        self.assertEqual(view["schema"], "openforge-agent-audit-matrix/v1")
        self.assertEqual(
            view["summary"],
            {
                "repositories": 2,
                "repositories_with_false_green": 1,
                "false_green_findings": 1,
                "canonical_skills": 3,
                "skill_maturity": {"draft": 1, "verified": 1, "stable": 1, "deprecated": 0, "unspecified": 0},
                "evidence_backed_mature_skills": 2,
                "skill_audit_errors": 1,
                "swallowed_failure_findings": None,
                "swallowed_failure_findings_measured_repositories": 0,
                "repositories_with_local_ci_gate": None,
                "local_ci_gate_measured_repositories": 0,
            },
        )
        self.assertEqual(
            [repo["repository"] for repo in view["repositories"]],
            ["dasomel/repo-a", "dasomel/repo-b"],
        )

    def test_dashboard_counts_only_evidence_backed_mature_skills(self):
        fixture = self._agent_audit_fixture()
        skills = fixture["repositories"][0]["agent_skills"]
        skills["canonical"] = [
            {"maturity": "draft", "evidence_present": True},
            {"maturity": "verified", "evidence_present": False},
        ]
        skills["evidence_backed_mature_count"] = 0
        fixture["repositories"][1]["agent_skills"]["canonical"] = [
            {"maturity": "stable", "evidence_present": True},
        ]
        dashboard = portfolio.render_dashboard(self.projects, self.milestones, fixture)
        rows = [line for line in dashboard.splitlines() if line.startswith("| dasomel/repo-")]
        counts = [int(row.split("|")[5].strip()) for row in rows]
        self.assertEqual(counts, [0, 1])
        self.assertIn("| Evidence-backed verified+stable skills |", dashboard)
        summary = portfolio.build_agent_audit_view(fixture)["summary"]
        self.assertEqual(summary["evidence_backed_mature_skills"], sum(counts))

    def test_repository_without_swallowed_failure_count_yields_null_not_zero(self):
        view = portfolio.build_agent_audit_view(self._agent_audit_fixture())
        for repo in view["repositories"]:
            self.assertIsNone(repo["swallowed_failure_count"])
        self.assertIsNone(view["summary"]["swallowed_failure_findings"])
        self.assertEqual(view["summary"]["swallowed_failure_findings_measured_repositories"], 0)

    def test_summary_sums_only_measured_repositories_and_reports_coverage(self):
        fixture = self._agent_audit_fixture()
        fixture["repositories"][0]["swallowed_failure_count"] = 3
        # repo-b deliberately left without the key: still unmeasured at this revision.
        view = portfolio.build_agent_audit_view(fixture)
        self.assertEqual(view["summary"]["swallowed_failure_findings"], 3)
        self.assertEqual(view["summary"]["swallowed_failure_findings_measured_repositories"], 1)
        self.assertEqual(view["repositories"][0]["swallowed_failure_count"], 3)
        self.assertIsNone(view["repositories"][1]["swallowed_failure_count"])

        gate = {"configured": True, "evidence": ".github/workflows/agent-contract-gate.yml", "reason": "gate-detected"}
        fixture["repositories"][1]["local_agent_ci_gate"] = gate
        view = portfolio.build_agent_audit_view(fixture)
        self.assertEqual(view["summary"]["repositories_with_local_ci_gate"], 1)
        self.assertEqual(view["summary"]["local_ci_gate_measured_repositories"], 1)
        self.assertIsNone(view["repositories"][0]["local_agent_ci_gate"])
        self.assertEqual(view["repositories"][1]["local_agent_ci_gate"], gate)

    def test_unconfigured_local_ci_gate_is_measured_but_not_counted(self):
        """A gate that was found and rejected must not count as a working gate.

        `local_agent_ci_gate` is an object, and every non-empty object is truthy -- including
        `{"configured": false}`, which is what the central audit emits for a workflow with no
        `pull_request` trigger or with its failure neutralized. Counting the object rather than
        its `configured` field would report a false green about false-green detection.
        """
        fixture = self._agent_audit_fixture()
        fixture["repositories"][0]["local_agent_ci_gate"] = {
            "configured": False,
            "evidence": ".github/workflows/ci.yml",
            "reason": "failure-neutralized",
        }
        fixture["repositories"][1]["local_agent_ci_gate"] = {
            "configured": True,
            "evidence": ".github/workflows/agent-contract-gate.yml",
            "reason": "gate-detected",
        }
        view = portfolio.build_agent_audit_view(fixture)
        self.assertEqual(view["summary"]["local_ci_gate_measured_repositories"], 2)
        self.assertEqual(view["summary"]["repositories_with_local_ci_gate"], 1)

    def test_declared_adr_count_matches_the_files_on_disk(self):
        """`adr_count` is published to the public dashboard, so it must be checkable.

        It was maintained by hand and read 13 while `docs/adr/` held 0001..0014. Counting the
        canonical files turns the next drift into a failing build instead of a wrong number on
        a public page.
        """
        self.assertEqual(
            self.projects["portfolio"]["adr_count"],
            portfolio.count_english_adrs(),
        )

    def test_adr_count_mismatch_is_a_registry_error(self):
        drifted = json.loads(json.dumps(self.projects))
        drifted["portfolio"]["adr_count"] = portfolio.count_english_adrs() + 1
        errors = portfolio.validate_registry(drifted, self.relationships, self.milestones)
        self.assertTrue(any("adr_count" in error for error in errors), errors)

    def test_dashboard_json_version_and_generated_from(self):
        output = json.loads(
            portfolio.render_dashboard_json(
                self.projects, self.relationships, self.milestones, self.maintenance, self.agent_audit
            )
        )
        self.assertEqual(output["version"], "openforge-dashboard/v1")
        self.assertEqual(
            output["generated_from"],
            [
                "portfolio/projects.json",
                "portfolio/relationships.json",
                "portfolio/milestones.json",
                "portfolio/maintenance.json",
                "portfolio/agent-audit.json",
            ],
        )
        self.assertIn("agent_audit", output)

    def test_missing_agent_audit_input_fails_loudly(self):
        with self.assertRaises(RuntimeError):
            portfolio.load_agent_audit(ROOT / "portfolio" / "does-not-exist.json")

    def test_unparseable_agent_audit_input_fails_loudly(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agent-audit.json"
            path.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                portfolio.load_agent_audit(path)

    def test_checked_in_dashboard_json_round_trips(self):
        regenerated = portfolio.render_dashboard_json(
            self.projects,
            self.relationships,
            self.milestones,
            self.maintenance,
            self.agent_audit,
            portfolio.build_security_readiness_view(),
            portfolio.build_external_contributions_view(),
        )
        checked_in = (ROOT / "portfolio" / "dashboard.json").read_text(encoding="utf-8")
        self.assertEqual(checked_in, regenerated)


class EvidenceFreshnessTests(unittest.TestCase):
    TODAY = dt.date(2026, 12, 7)

    @staticmethod
    def doc(updated_at):
        return {"projects": [{"id": "p", "status": {"updated_at": updated_at}}]}

    def levels(self, updated_at, records=()):
        return [f["level"] for f in portfolio.stale_evidence(self.doc(updated_at), list(records), self.TODAY)]

    def test_boundaries(self):
        day = lambda age: (self.TODAY - dt.timedelta(days=age)).isoformat()
        self.assertEqual([], self.levels(day(75)))
        self.assertEqual(["expiring"], self.levels(day(76)))
        self.assertEqual(["expiring"], self.levels(day(90)))
        self.assertEqual(["stale"], self.levels(day(91)))
        self.assertEqual([], self.levels(self.TODAY.isoformat()))

    def test_invalid_dates_are_findings_not_crashes(self):
        for bad in (None, "", "yesterday", "2026-13-40", 20261101, "2999-01-01", "2026-11-01T00:00:00"):
            self.assertEqual(["invalid"], self.levels(bad), bad)

    def test_project_without_status_is_not_aged(self):
        self.assertEqual([], portfolio.stale_evidence({"projects": [{"id": "p"}]}, [], self.TODAY))

    def test_security_datetime_uses_utc_date(self):
        old = [("a.json", {"observed_at": "2026-09-01T23:30:00-05:00"})]  # 2026-09-02 UTC, age 96
        fresh = [("b.json", {"observed_at": "2026-12-01T00:00:00Z"})]
        findings = portfolio.stale_evidence({"projects": []}, old + fresh, self.TODAY)
        self.assertEqual([("security:a.json", "stale", 96)], [(f["subject"], f["level"], f["age_days"]) for f in findings])

    def test_custom_thresholds(self):
        findings = portfolio.stale_evidence(self.doc("2026-12-01"), [], self.TODAY, stale_after_days=3, warn_days=0)
        self.assertEqual(["stale"], [f["level"] for f in findings])

    def test_exit_codes(self):
        self.assertEqual(0, portfolio.freshness_exit_code([]))
        self.assertEqual(3, portfolio.freshness_exit_code([{"level": "expiring"}]))
        self.assertEqual(1, portfolio.freshness_exit_code([{"level": "expiring"}, {"level": "stale"}]))
        self.assertEqual(1, portfolio.freshness_exit_code([{"level": "invalid"}]))

    def test_warn_only_downgrades_clock_driven_levels_but_not_invalid(self):
        # stale/expiring depend on the wall clock; invalid is a deterministic registry defect.
        self.assertEqual(0, portfolio.freshness_exit_code([{"level": "stale"}, {"level": "expiring"}], warn_only=True))
        self.assertEqual(1, portfolio.freshness_exit_code([{"level": "invalid"}], warn_only=True))

    def test_cli_check_freshness_is_exclusive_with_other_modes(self):
        for other in ("--check", "--validate-only"):
            self.assertEqual(2, self.run_cli(other).returncode, other)

    def run_cli(self, *args, env=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--check-freshness", *args],
            capture_output=True, text=True, cwd=ROOT, env={**os.environ, **(env or {})},
        )

    @staticmethod
    def newest_checked_in_observation():
        # Status publishes date their own observation, so a pinned "today" turns every later
        # publish into an "observed after today" failure; anchor on the registry's own newest date.
        projects = portfolio.load_json(portfolio.PROJECTS_PATH)
        values = [p["status"]["updated_at"] for p in projects["projects"] if isinstance(p.get("status"), dict)]
        values += [portfolio.load_json(path).get("observed_at") for path in sorted(portfolio.SECURITY_READINESS_DIR.glob("*.json"))]
        return max(portfolio._observation_date(value) for value in values)

    def test_cli_checked_in_registry(self):
        fresh = self.run_cli("--today", self.newest_checked_in_observation().isoformat())
        self.assertEqual(0, fresh.returncode, fresh.stdout)
        stale = self.run_cli("--today", "2027-06-01")
        self.assertEqual(1, stale.returncode)
        self.assertIn("STALE: security:portfolio/security-readiness/kubemetal.json", stale.stdout)

    def test_cli_expiring_only_and_warn_only(self):
        expiring = self.run_cli("--today", "2026-12-31")  # oldest observations (2026-10-15/16) are 76-77 days old
        self.assertEqual(3, expiring.returncode, expiring.stdout)
        self.assertIn("EXPIRING: security:portfolio/security-readiness/kubemetal.json", expiring.stdout)
        warn = self.run_cli("--today", "2027-06-01", "--warn-only", env={"GITHUB_ACTIONS": "true"})
        self.assertEqual(0, warn.returncode)
        self.assertIn("::warning::STALE:", warn.stdout)
        strict = self.run_cli("--today", "2027-06-01", env={"GITHUB_ACTIONS": "true"})
        self.assertIn("::error::STALE:", strict.stdout)

    def test_cli_rejects_bad_today(self):
        self.assertEqual(2, self.run_cli("--today", "not-a-date").returncode)

    def test_validate_and_check_are_wall_clock_independent(self):
        # --check regenerates outputs; it must not consult the clock, so freshness cannot leak into it.
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertEqual(1, source.count("datetime.now("))


if __name__ == "__main__":
    unittest.main()


class StatusEvidenceLinkTests(unittest.TestCase):
    SHA = "c9ea9ec5f3ce2170bb6b3b698fc82c5ec3857c7e"
    RUN = "https://github.com/dasomel/narwhal/actions/runs/123"

    @classmethod
    def doc(cls, **evidence):
        evidence = {"commit": cls.SHA, **evidence}
        project = {"id": "narwhal", "name": "Narwhal", "repository": "dasomel/narwhal",
                   "status": {"revision": cls.SHA[:7], "evidence": evidence}}
        return {"projects": [project]}

    def errors(self, **evidence):
        return portfolio.status_evidence_link_errors(self.doc(**evidence))

    def test_valid_links_pass(self):
        self.assertEqual([], self.errors(ci="pass", workflow=self.RUN))
        self.assertEqual([], self.errors(commit="0123456789abcdef"))
        self.assertEqual([], self.errors(workflow=self.RUN.replace("dasomel/narwhal", "DaSomel/Narwhal")))

    def test_publisher_host_set_matches_schema(self):
        # The publisher and status.schema.json accept github.example.com (GHES-style host); validation must too.
        self.assertEqual([], self.errors(workflow=self.RUN.replace("github.com", "github.example.com")))

    def test_publisher_rejects_non_hex_revision_early(self):
        workflow = (ROOT / ".github/workflows/publish-project-status.yml").read_text(encoding="utf-8")
        self.assertIn("re.fullmatch(r'[0-9a-fA-F]{7,40}', revision)", workflow)

    def test_bad_commit_is_error(self):
        for bad in ("not-a-sha", "abc12", "g" * 40, "a" * 41, "", None, 123):
            self.assertTrue(self.errors(commit=bad), bad)

    def test_workflow_from_other_repo_is_error(self):
        errors = self.errors(workflow="https://github.com/dasomel/other/actions/runs/1")
        self.assertTrue(any("repository" in e for e in errors), errors)

    def test_non_actions_workflow_is_error(self):
        for bad in ("https://github.com/dasomel/narwhal/pull/1", "http://github.com/dasomel/narwhal/actions/runs/1",
                    "https://example.com/dasomel/narwhal/actions/runs/1", "https://github.com/dasomel/narwhal/actions/runs/x", 5):
            self.assertTrue(self.errors(workflow=bad), bad)

    def test_registry_validation_surfaces_link_errors(self):
        doc = self.doc(workflow="https://github.com/x/y/actions/runs/1")
        errors = portfolio.validate_registry(doc, {}, {})
        self.assertTrue(any("evidence.workflow" in e for e in errors), errors)

    def test_unlinked_pass_claim_warns_but_is_not_error(self):
        doc = self.doc(ci="pass", security="pass", runtime="not-run")
        self.assertEqual([], portfolio.status_evidence_link_errors(doc))
        warnings = portfolio.unlinked_evidence_warnings(doc)
        self.assertEqual(1, len(warnings))
        self.assertIn("narwhal", warnings[0])
        self.assertIn("ci, security", warnings[0])
        self.assertEqual([], portfolio.unlinked_evidence_warnings(self.doc(ci="pass", workflow=self.RUN)))
        self.assertEqual([], portfolio.unlinked_evidence_warnings(self.doc(runtime="not-run")))

    def test_render_links_run_next_to_commit(self):
        project = self.doc(ci="pass", workflow=self.RUN)["projects"][0]
        cell = portfolio.fmt_revision(project)
        self.assertIn(f"/commit/{self.SHA})", cell)
        self.assertIn(f"[run]({self.RUN})", cell)
        project["status"]["evidence"].pop("workflow")
        self.assertNotIn("[run]", portfolio.fmt_revision(project))

    def test_status_payload_applies_same_rules(self):
        payload = {"version": "openforge-project-status/v1", "project": "narwhal", "repository": "dasomel/narwhal",
                   "revision": "c9ea9ec", "updated_at": "2026-12-01", "development": {"status": "active"},
                   "evidence": {"commit": "zzz", "workflow": "https://github.com/dasomel/other/actions/runs/1"}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.json"
            path.write_text(json.dumps(payload))
            errors = portfolio.validate_status_payload(path, self.doc(), {"allowed_statuses": ["active"]})
        self.assertTrue(any("evidence.commit" in e for e in errors), errors)
        self.assertTrue(any("repository" in e for e in errors), errors)
