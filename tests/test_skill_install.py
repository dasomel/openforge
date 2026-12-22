import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "templates/scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = load("validate_skill_catalog_t", "validate-skill-catalog.py")
installer = load("skill_install_t", "skill-install.py")

SKILL_A = b"---\nname: demo-task\nallowed-tools: Read, Bash(git status)\n---\n# Demo A\n"
SKILL_B = b"---\nname: demo-task\nallowed-tools: Read, Bash(curl:*)\n---\n# Demo B\nuse the api_key\n"
RUN_SH = b"#!/bin/sh\necho hi\n"
FILES_A = {"SKILL.md": (False, SKILL_A), "scripts/run.sh": (True, RUN_SH)}
FILES_B = {"SKILL.md": (False, SKILL_B), "scripts/run.sh": (False, RUN_SH), "notes/extra.md": (False, b"extra\n")}
COMMIT_A, COMMIT_B = "a" * 40, "b" * 40
ID = "demo/demo-task"
NAME_ONLY = b'{"skill": "demo-task"}'
EVIDENCE = json.dumps({
    "schemaVersion": "openforge-agent-skill-verification/v1", "skill": "demo-task", "skillVersion": "1",
    "freshSession": True, "agentRuntime": "test-runtime",
    "happyPath": {"status": "pass", "evidence": ["test:happy"]},
    "edgeCase": {"status": "pass", "evidence": ["test:edge"]},
    "deterministicChecks": [{"command": "make test", "status": "pass"}],
    "verifiedAt": "2026-12-08",
}).encode()
GOLDEN_TREE_A = "c1ca432067b8bc99a2387dc37a0a86a67a78c4345f84e3148acd750d80bea4be"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_entry(files, commit, **over):
    entry = {
        "id": ID,
        "repository": "dasomel/demo",
        "path": ".agents/skills/demo-task/SKILL.md",
        "commit": commit,
        "skill_md_sha256": sha(files["SKILL.md"][1]),
        "tree_sha256": validator.tree_digest(files),
        "version": "1",
        "maturity": "verified",
        "scope": "project",
        "owner": "dasomel/demo",
        "evidence": ".agents/skill-evals/demo-task.json",
    }
    entry.update(over)
    return entry


REVOKED = {"reason": "malicious update", "date": "2026-12-08", "approver": "dasomel"}


class Fake:
    """Injected fetcher: serves files by commit, never touches the network."""

    def __init__(self, by_commit=None, error=None, evidence=EVIDENCE):
        self.evidence = evidence
        self.by_commit = by_commit if by_commit is not None else {COMMIT_A: FILES_A, COMMIT_B: FILES_B}
        self.error = error
        self.calls = 0

    def skill_files(self, repository, commit, directory):
        self.calls += 1
        if self.error:
            raise self.error
        return dict(self.by_commit[commit])

    def read_file(self, repository, commit, path):
        if isinstance(self.evidence, Exception):
            raise self.evidence
        return self.evidence


class Raising(Fake):
    def __init__(self):
        super().__init__(error=ValueError("network is disabled"))


def state(path):
    """Full byte-level picture of a tree: {relpath: (kind, mode-exec, bytes|target)}."""
    out = {}
    base = Path(path)
    for dirpath, dirnames, filenames in os.walk(base):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            rel = str(p.relative_to(base))
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            elif p.is_dir():
                out[rel] = ("dir",)
            else:
                out[rel] = ("file", bool(p.stat().st_mode & 0o111), p.read_bytes())
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.target = self.tmp / "repo"
        self.target.mkdir()
        self.catalog_path = self.tmp / "catalog.json"
        self.fetcher = Fake()

    def write_catalog(self, *entries):
        doc = {"schema_version": "openforge-skill-catalog/v1", "observed_at": "2026-12-08T00:00:00Z", "entries": list(entries)}
        self.catalog_path.write_text(json.dumps(doc), encoding="utf-8")

    def run_cli(self, *args, fetcher=None, target=None):
        argv = [args[0], "--target", str(target or self.target), "--catalog", str(self.catalog_path), *args[1:]]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = installer.main(argv, fetcher=fetcher or self.fetcher)
            except SystemExit as exc:
                rc = exc.code
        return rc, out.getvalue(), err.getvalue()

    def install_a(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        rc, out, err = self.run_cli("install", "--id", ID, "--yes")
        self.assertEqual(rc, 0, out + err)

    def skill_dir(self):
        return self.target / ".agents/skills/demo-task"

    def lock(self):
        return json.loads((self.target / ".agents/skills.lock.json").read_text())

    def disk_tree(self):
        files = {}
        base = self.skill_dir()
        for p in sorted(base.rglob("*")):
            if p.is_file():
                files[str(p.relative_to(base))] = (bool(p.stat().st_mode & 0o111), p.read_bytes())
        return files

    def assert_no_staging(self):
        agents = self.target / ".agents"
        if agents.exists():
            self.assertEqual([p.name for p in agents.iterdir() if p.name.startswith(".staging-")], [])


class GoldenDigestTests(unittest.TestCase):
    def test_installer_uses_the_validator_digest_rule(self):
        # Golden value computed by validate-skill-catalog.py's documented rule; both tools must agree.
        self.assertEqual(validator.tree_digest(FILES_A), GOLDEN_TREE_A)
        self.assertEqual(installer.tree_digest(FILES_A), validator.tree_digest(FILES_A))
        lines = f"SKILL.md\0-\0{sha(SKILL_A)}\nscripts/run.sh\0x\0{sha(RUN_SH)}\n"
        self.assertEqual(installer.tree_digest(FILES_A), sha(lines.encode()))


class Ac001InstallRoundTrip(Base):
    def test_plan_is_read_only_and_discloses(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        before = state(self.target)
        rc, out, err = self.run_cli("plan", "--id", ID)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(state(self.target), before)
        for needle in (COMMIT_A, sha(SKILL_A), validator.tree_digest(FILES_A), "verified", "trusted=true",
                       "scripts/run.sh", "allowed-tools: Read, Bash(git status)", "executable", "not an authorization boundary"):
            self.assertIn(needle, out)

    def test_install_requires_yes(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        before = state(self.target)
        rc, out, err = self.run_cli("install", "--id", ID)
        self.assertNotEqual(rc, 0)
        self.assertEqual(state(self.target), before)

    def test_install_writes_tree_and_lock_only(self):
        self.install_a()
        self.assertEqual(validator.tree_digest(self.disk_tree()), validator.tree_digest(FILES_A))
        lock = self.lock()
        self.assertEqual(lock["schema_version"], "openforge-skill-lock/v1")
        rec = lock["skills"]["demo-task"]
        self.assertEqual((rec["id"], rec["commit"], rec["trusted"]), (ID, COMMIT_A, True))
        self.assertEqual(rec["tree_sha256"], validator.tree_digest(FILES_A))
        self.assertEqual(rec["skill_md_sha256"], sha(SKILL_A))
        self.assertTrue(rec["installed_at"])
        self.assertIsNone(rec["previous"])
        paths = {p for p in state(self.target)}
        self.assertEqual(paths, {".agents", ".agents/skills", ".agents/skills.lock.json", ".agents/skills/demo-task",
                                 ".agents/skills/demo-task/SKILL.md", ".agents/skills/demo-task/scripts",
                                 ".agents/skills/demo-task/scripts/run.sh"})
        self.assertTrue(os.access(self.skill_dir() / "scripts/run.sh", os.X_OK))
        self.assert_no_staging()

    def test_install_twice_is_refused(self):
        self.install_a()
        rc, _, err = self.run_cli("install", "--id", ID, "--yes")
        self.assertNotEqual(rc, 0)

    def test_unknown_id_refused(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        rc, _, _ = self.run_cli("install", "--id", "demo/other", "--yes")
        self.assertNotEqual(rc, 0)


class Ac002Revoked(Base):
    def test_revoked_never_installs_even_with_allow_untrusted(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A, revoked=REVOKED))
        before = state(self.target)
        for extra in ([], ["--allow-untrusted"]):
            rc, out, err = self.run_cli("install", "--id", ID, "--yes", *extra)
            self.assertNotEqual(rc, 0)
            self.assertIn("revoked", (out + err).lower())
            self.assertIn("malicious update", out + err)
            self.assertEqual(state(self.target), before)
        rc, out, err = self.run_cli("plan", "--id", ID)
        self.assertNotEqual(rc, 0)

    def test_update_to_revoked_refused(self):
        self.install_a()
        before = state(self.target)
        self.write_catalog(make_entry(FILES_B, COMMIT_B, revoked=REVOKED))
        for extra in ([], ["--allow-untrusted"]):
            rc, out, err = self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B, *extra)
            self.assertNotEqual(rc, 0)
            self.assertIn("revoked", (out + err).lower())
        self.assertEqual(state(self.target), before)

    def test_rollback_to_revoked_previous_refused(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        self.assertEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)[0], 0)
        before = state(self.target)
        self.write_catalog(make_entry(FILES_B, COMMIT_B, revoked=REVOKED))
        rc, out, err = self.run_cli("rollback", "--id", ID)
        self.assertNotEqual(rc, 0)
        self.assertIn("revoked", (out + err).lower())
        self.assertEqual(state(self.target), before)

    def test_verify_reports_revoked_after_install(self):
        self.install_a()
        self.assertEqual(self.run_cli("verify")[0], 0)
        self.write_catalog(make_entry(FILES_A, COMMIT_A, revoked=REVOKED))
        rc, out, err = self.run_cli("verify")
        self.assertNotEqual(rc, 0)
        self.assertIn("REVOKED", out)


class Ac003Untrusted(Base):
    def entries(self):
        return {
            "draft": make_entry(FILES_A, COMMIT_A, maturity="draft"),
            "no-evidence": make_entry(FILES_A, COMMIT_A, evidence=None),
        }

    def test_refused_without_flag_nothing_written(self):
        for name, entry in self.entries().items():
            with self.subTest(name):
                self.write_catalog(entry)
                before = state(self.target)
                rc, out, err = self.run_cli("install", "--id", ID, "--yes")
                self.assertNotEqual(rc, 0)
                self.assertEqual(state(self.target), before)

    def test_allow_untrusted_records_trusted_false_and_verify_flags_it(self):
        for name, entry in self.entries().items():
            with self.subTest(name):
                self.write_catalog(entry)
                rc, out, err = self.run_cli("install", "--id", ID, "--yes", "--allow-untrusted")
                self.assertEqual(rc, 0, out + err)
                rec = self.lock()["skills"]["demo-task"]
                self.assertIs(rec["trusted"], False)
                self.assertTrue(rec["trust_reason"])
                rc, out, _ = self.run_cli("verify")
                self.assertNotEqual(rc, 0)
                self.assertIn("UNTRUSTED", out)
                # cleanup for next subtest
                import shutil
                shutil.rmtree(self.target / ".agents")

    def test_hand_edited_lock_cannot_launder_trust(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A, maturity="draft"))
        self.assertEqual(self.run_cli("install", "--id", ID, "--yes", "--allow-untrusted")[0], 0)
        lock = self.lock()
        lock["skills"]["demo-task"]["trusted"] = True
        (self.target / ".agents/skills.lock.json").write_text(json.dumps(lock))
        rc, out, _ = self.run_cli("verify")
        self.assertNotEqual(rc, 0)
        self.assertIn("UNTRUSTED", out)

    def test_update_with_allow_untrusted_never_records_true(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A, maturity="draft"))
        self.assertEqual(self.run_cli("install", "--id", ID, "--yes", "--allow-untrusted")[0], 0)
        self.write_catalog(make_entry(FILES_B, COMMIT_B, maturity="draft"))
        self.assertNotEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)[0], 0)
        self.assertEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B, "--allow-untrusted")[0], 0)
        self.assertIs(self.lock()["skills"]["demo-task"]["trusted"], False)


class Ac004DigestAndAtomicity(Base):
    def tampered(self):
        evil = dict(FILES_A)
        cases = {
            "modified-skill-md": {**evil, "SKILL.md": (False, SKILL_A + b"x")},
            "extra-file": {**evil, "evil.sh": (False, b"x")},
            "exec-bit-flip": {**evil, "scripts/run.sh": (False, RUN_SH)},
            "missing-file": {"SKILL.md": evil["SKILL.md"]},
            "dotdot": {**evil, "../../escape": (False, b"x")},
            "absolute": {**evil, "/etc/x": (False, b"x")},
            "case-collision": {**evil, "Scripts/run.sh": (False, RUN_SH)},
            "file-and-dir": {**evil, "scripts": (False, b"x")},
        }
        return cases

    def test_install_tamper_matrix_fails_closed(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        for name, files in self.tampered().items():
            with self.subTest(name):
                before = state(self.target)
                rc, out, err = self.run_cli("install", "--id", ID, "--yes", fetcher=Fake({COMMIT_A: files}))
                self.assertNotEqual(rc, 0, out)
                self.assertEqual(state(self.target), before)

    def test_symlink_or_special_file_from_fetcher_fails(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        before = state(self.target)
        rc, _, _ = self.run_cli("install", "--id", ID, "--yes", fetcher=Fake(error=ValueError("unsupported git mode 120000")))
        self.assertNotEqual(rc, 0)
        self.assertEqual(state(self.target), before)

    def test_update_tamper_matrix_keeps_prior_version_and_lock(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        before = state(self.target)
        bad = {
            "modified": {**FILES_B, "SKILL.md": (False, SKILL_B + b"x")},
            "extra": {**FILES_B, "evil": (False, b"x")},
            "dotdot": {**FILES_B, "a/../../b": (False, b"x")},
        }
        for name, files in bad.items():
            with self.subTest(name):
                rc, _, _ = self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B, fetcher=Fake({COMMIT_B: files}))
                self.assertNotEqual(rc, 0)
                self.assertEqual(state(self.target), before)

    def test_mid_write_failure_leaves_no_residue_install(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        before = state(self.target)
        with mock.patch.object(installer, "_write_tree", side_effect=OSError("disk full")):
            rc, _, _ = self.run_cli("install", "--id", ID, "--yes")
        self.assertNotEqual(rc, 0)
        self.assertEqual(state(self.target), before)

    def test_failure_after_publish_rolls_back_install(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        before = state(self.target)
        with mock.patch.object(installer, "_write_lock", side_effect=OSError("lock write failed")):
            rc, _, _ = self.run_cli("install", "--id", ID, "--yes")
        self.assertNotEqual(rc, 0)
        self.assertEqual(state(self.target), before)

    def test_mid_write_failure_leaves_update_untouched(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        before = state(self.target)
        with mock.patch.object(installer, "_write_tree", side_effect=OSError("disk full")):
            rc, _, _ = self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)
        self.assertNotEqual(rc, 0)
        self.assertEqual(state(self.target), before)

    def test_failure_after_swap_restores_update(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        before = state(self.target)
        with mock.patch.object(installer, "_write_lock", side_effect=OSError("lock write failed")):
            rc, _, _ = self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)
        self.assertNotEqual(rc, 0)
        self.assertEqual(state(self.target), before)

    def test_unlocked_existing_skill_dir_not_clobbered(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        mine = self.skill_dir()
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("hand written")
        before = state(self.target)
        rc, _, err = self.run_cli("install", "--id", ID, "--yes")
        self.assertNotEqual(rc, 0)
        self.assertEqual(state(self.target), before)

    def test_symlinked_agents_dirs_refused(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.target / ".agents").symlink_to(outside)
        rc, _, _ = self.run_cli("install", "--id", ID, "--yes")
        self.assertNotEqual(rc, 0)
        self.assertEqual(list(outside.iterdir()), [])
        (self.target / ".agents").unlink()
        (self.target / ".agents").mkdir()
        (self.target / ".agents/skills").symlink_to(outside)
        rc, _, _ = self.run_cli("install", "--id", ID, "--yes")
        self.assertNotEqual(rc, 0)
        self.assertEqual(list(outside.iterdir()), [])

    def test_stale_staging_dir_is_cleaned_and_reported(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        stale = self.target / ".agents/.staging-dead"
        stale.mkdir(parents=True)
        (stale / "junk").write_text("x")
        rc, out, err = self.run_cli("install", "--id", ID, "--yes")
        self.assertEqual(rc, 0, out + err)
        self.assertIn(".staging-dead", out + err)
        self.assert_no_staging()

    def test_update_refuses_locally_modified_install(self):
        self.install_a()
        (self.skill_dir() / "SKILL.md").write_bytes(b"locally edited")
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        rc, out, err = self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)
        self.assertNotEqual(rc, 0)
        self.assertEqual((self.skill_dir() / "SKILL.md").read_bytes(), b"locally edited")


class Ac005Update(Base):
    def setUp(self):
        super().setUp()
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))

    def test_dry_run_and_wrong_sha_change_nothing_and_show_diff(self):
        before = state(self.target)
        for args in ([], ["--approve-commit", "c" * 40]):
            rc, out, err = self.run_cli("update", "--id", ID, *args)
            self.assertNotEqual(rc, 0)
            self.assertEqual(state(self.target), before)
            for needle in (COMMIT_A, COMMIT_B, "added: notes/extra.md", "changed: SKILL.md", "exec bit: scripts/run.sh",
                           "allowed-tools: Read, Bash(curl:*)", "network"):
                self.assertIn(needle, out)

    def test_approved_update_applies_and_records_previous(self):
        rc, out, err = self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(validator.tree_digest(self.disk_tree()), validator.tree_digest(FILES_B))
        rec = self.lock()["skills"]["demo-task"]
        self.assertEqual(rec["commit"], COMMIT_B)
        self.assertEqual(rec["previous"]["commit"], COMMIT_A)
        self.assertEqual(rec["previous"]["tree_sha256"], validator.tree_digest(FILES_A))
        backup = self.target / ".agents/.skill-backup/demo-task"
        self.assertEqual(sorted(p.name for p in backup.rglob("SKILL.md")), ["SKILL.md"])
        self.assert_no_staging()

    def test_update_when_current_is_noop(self):
        self.assertEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)[0], 0)
        before = state(self.target)
        rc, out, _ = self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)
        self.assertEqual(rc, 0)
        self.assertEqual(state(self.target), before)

    def test_update_of_not_installed_skill_refused(self):
        import shutil
        shutil.rmtree(self.target / ".agents")
        self.assertNotEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)[0], 0)

    def test_nothing_in_repo_invokes_update_implicitly(self):
        offenders = []
        for base in (ROOT / ".github", ROOT / "templates", ROOT / "scripts", ROOT / ".claude"):
            if not base.exists():
                continue
            for p in base.rglob("*"):
                if p.is_file() and p.name != "skill-install.py" and p.stat().st_size < 1_000_000:
                    text = p.read_text(errors="ignore")
                    if "skill-install" in text and "update" in text.split("skill-install", 1)[1][:80]:
                        offenders.append(str(p))
        self.assertEqual(offenders, [])
        source = (ROOT / "templates/scripts/skill-install.py").read_text()
        # the only entry point to update is the explicit subcommand, gated on --approve-commit
        self.assertEqual(source.count("cmd_update"), 2)  # definition + subcommand dispatch table only


class Ac006Rollback(Base):
    def test_rollback_restores_previous_then_refuses_second(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        self.assertEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)[0], 0)
        rc, out, err = self.run_cli("rollback", "--id", ID)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(validator.tree_digest(self.disk_tree()), validator.tree_digest(FILES_A))
        rec = self.lock()["skills"]["demo-task"]
        self.assertEqual((rec["commit"], rec["tree_sha256"]), (COMMIT_A, validator.tree_digest(FILES_A)))
        self.assertIsNone(rec["previous"])
        self.assert_no_staging()
        before = state(self.target)
        rc, out, err = self.run_cli("rollback", "--id", ID)
        self.assertNotEqual(rc, 0)
        self.assertIn("previous", (out + err).lower())
        self.assertEqual(state(self.target), before)

    def test_rollback_without_history_fails(self):
        self.install_a()
        self.assertNotEqual(self.run_cli("rollback", "--id", ID)[0], 0)

    def test_rollback_reverifies_backup_against_lock(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        self.assertEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)[0], 0)
        (self.target / ".agents/.skill-backup/demo-task/SKILL.md").write_bytes(b"tampered backup")
        before = state(self.target)
        rc, _, _ = self.run_cli("rollback", "--id", ID)
        self.assertNotEqual(rc, 0)
        self.assertEqual(state(self.target), before)

    def test_rollback_never_upgrades_trust(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A, maturity="draft"))
        self.assertEqual(self.run_cli("install", "--id", ID, "--yes", "--allow-untrusted")[0], 0)
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        self.assertEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)[0], 0)
        self.assertIs(self.lock()["skills"]["demo-task"]["trusted"], True)
        self.assertEqual(self.run_cli("rollback", "--id", ID)[0], 0)
        self.assertIs(self.lock()["skills"]["demo-task"]["trusted"], False)


class VerifyTests(Base):
    def test_clean(self):
        self.install_a()
        rc, out, _ = self.run_cli("verify")
        self.assertEqual(rc, 0, out)

    def test_read_only_and_detects_local_drift(self):
        self.install_a()
        d = self.skill_dir()
        (d / "SKILL.md").write_bytes(b"x")
        (d / "extra.txt").write_text("e")
        (d / "scripts/run.sh").chmod(0o644)
        before = state(self.target)
        rc, out, _ = self.run_cli("verify")
        self.assertNotEqual(rc, 0)
        for needle in ("LOCAL-MODIFIED", "SKILL.md", "extra.txt", "scripts/run.sh"):
            self.assertIn(needle, out)
        self.assertEqual(state(self.target), before)

    def test_missing_file(self):
        self.install_a()
        (self.skill_dir() / "scripts/run.sh").unlink()
        rc, out, _ = self.run_cli("verify")
        self.assertNotEqual(rc, 0)
        self.assertIn("missing", out)

    def test_unpinned_and_digest_drift(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        rc, out, _ = self.run_cli("verify")
        self.assertNotEqual(rc, 0)
        self.assertIn("UNPINNED", out)
        self.write_catalog(make_entry(FILES_A, COMMIT_A, tree_sha256="f" * 64))
        rc, out, _ = self.run_cli("verify")
        self.assertNotEqual(rc, 0)
        self.assertIn("DIGEST-DRIFT", out)

    def test_removed_from_catalog_is_unpinned(self):
        self.install_a()
        self.write_catalog()
        rc, out, _ = self.run_cli("verify")
        self.assertNotEqual(rc, 0)
        self.assertIn("UNPINNED", out)

    def test_unknown_lock_version_refused(self):
        self.install_a()
        lock = self.lock()
        lock["schema_version"] = "openforge-skill-lock/v2"
        (self.target / ".agents/skills.lock.json").write_text(json.dumps(lock))
        self.assertNotEqual(self.run_cli("verify")[0], 0)
        self.assertNotEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)[0], 0)

    def test_no_lock_is_clean_noop(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        self.assertEqual(self.run_cli("verify")[0], 0)


class EvidenceGate(Base):
    BAD = {"name-only": NAME_ONLY, "missing": None, "not-json": b"{", "fetch-error": RuntimeError("boom")}

    def test_plan_and_install_refuse_bad_evidence(self):
        for maturity in ("verified", "stable"):
            self.write_catalog(make_entry(FILES_A, COMMIT_A, maturity=maturity))
            for name, raw in self.BAD.items():
                for command in (["plan", "--id", ID], ["install", "--id", ID, "--yes"]):
                    with self.subTest(maturity=maturity, case=name, command=command[0]):
                        before = state(self.target)
                        rc, out, err = self.run_cli(*command, fetcher=Fake(evidence=raw))
                        self.assertEqual(rc, 1, out)
                        self.assertIn("evidence", err)
                        self.assertEqual(state(self.target), before)

    def test_allow_untrusted_records_trusted_false(self):
        for name, raw in self.BAD.items():
            with self.subTest(name):
                target = self.tmp / name
                target.mkdir()
                self.write_catalog(make_entry(FILES_A, COMMIT_A))
                rc, out, err = self.run_cli("install", "--id", ID, "--yes", "--allow-untrusted", fetcher=Fake(evidence=raw), target=target)
                self.assertEqual(rc, 0, out + err)
                rec = json.loads((target / ".agents/skills.lock.json").read_text())["skills"]["demo-task"]
                self.assertIs(rec["trusted"], False)
                self.assertIn("evidence", rec["trust_reason"])

    def test_update_refuses_bad_evidence_and_allow_untrusted_records_false(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        before = state(self.target)
        args = ["update", "--id", ID, "--approve-commit", COMMIT_B]
        rc, out, err = self.run_cli(*args, fetcher=Fake(evidence=NAME_ONLY))
        self.assertEqual(rc, 1, out)
        self.assertIn("evidence", err)
        self.assertEqual(state(self.target), before)
        self.assertEqual(self.run_cli(*args, "--allow-untrusted", fetcher=Fake(evidence=NAME_ONLY))[0], 0)
        self.assertIs(self.lock()["skills"]["demo-task"]["trusted"], False)

    def test_snapshot_creation_refuses_bad_evidence(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        out = self.tmp / "snap"
        rc, _, err = self.run_cli("snapshot", "--id", ID, "--out", str(out), fetcher=Fake(evidence=NAME_ONLY))
        self.assertEqual(rc, 1)
        self.assertIn("evidence", err)
        self.assertFalse(out.exists())


class EvidenceTrustRecord(Base):
    def snapshot(self, *extra, **kwargs):
        out = self.tmp / "snap"
        rc, stdout, err = self.run_cli("snapshot", "--id", ID, "--out", str(out), *extra, **kwargs)
        self.assertEqual(rc, 0, stdout + err)
        return out, err

    def reason(self):
        return self.lock()["skills"]["demo-task"]["trust_reason"]

    def test_allow_untrusted_snapshot_warns_that_nothing_is_recorded(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        _, err = self.snapshot("--allow-untrusted", fetcher=Fake(evidence=NAME_ONLY))
        for needle in ("WARNING", ID, "SKILL-VERIFICATION-FRESH", "snapshot does not record"):
            self.assertIn(needle, err)

    def test_allow_untrusted_snapshot_warns_for_a_draft_too(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A, maturity="draft"))
        _, err = self.snapshot("--allow-untrusted")
        self.assertIn("WARNING", err)
        self.assertIn("maturity draft", err)

    def test_good_snapshot_does_not_warn(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        self.assertNotIn("WARNING", self.snapshot("--allow-untrusted")[1])

    def test_fetched_text_cannot_add_output_lines(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        fetcher = Fake(evidence=RuntimeError("boom\n::error::forged"))
        _, warning = self.snapshot("--allow-untrusted", fetcher=fetcher)
        _, _, refused = self.run_cli("install", "--id", ID, "--yes", fetcher=fetcher)
        for text in (warning, refused):
            self.assertIn("forged", text)
            self.assertNotIn("\n::error::", text)

    def test_trust_reason_says_whether_evidence_was_checked(self):
        self.install_a()
        self.assertIn("evidence checked at the pinned commit", self.reason())
        out, _ = self.snapshot()
        shutil.rmtree(self.target / ".agents")
        rc, stdout, err = self.run_cli("install", "--id", ID, "--yes", "--from-snapshot", str(out), fetcher=Raising())
        self.assertEqual(rc, 0, stdout + err)
        self.assertIn("evidence not re-checked (offline snapshot)", self.reason())
        self.assertNotIn("evidence checked at the pinned commit", self.reason())
        self.assertIs(self.lock()["skills"]["demo-task"]["trusted"], True)

    def test_existing_lock_with_the_old_reason_still_verifies(self):
        self.install_a()
        lock = self.lock()
        lock["skills"]["demo-task"]["trust_reason"] = "maturity and evidence present"
        (self.target / ".agents/skills.lock.json").write_text(json.dumps(lock))
        self.assertEqual(lock["schema_version"], "openforge-skill-lock/v1")
        self.assertEqual(self.run_cli("verify")[0], 0)


class Ac007Snapshot(Base):
    def make_snapshot(self, as_tar=False, ids=(ID,), fetcher=None):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        out = self.tmp / ("snap.tar" if as_tar else "snap")
        args = ["snapshot", *sum((["--id", i] for i in ids), []), "--out", str(out)]
        rc, o, e = self.run_cli(*args, fetcher=fetcher)
        self.assertEqual(rc, 0, o + e)
        return out

    def install_snapshot(self, path, *extra):
        return self.run_cli("install", "--id", ID, "--yes", "--from-snapshot", str(path), *extra, fetcher=Raising())

    def test_dir_and_tar_snapshot_install_offline_identically(self):
        for as_tar in (False, True):
            with self.subTest(tar=as_tar):
                snap = self.make_snapshot(as_tar)
                target = self.tmp / f"t{as_tar}"
                target.mkdir()
                rc, out, err = self.run_cli("install", "--id", ID, "--yes", "--from-snapshot", str(snap), fetcher=Raising(), target=target)
                self.assertEqual(rc, 0, out + err)
                base = target / ".agents/skills/demo-task"
                tree = {str(p.relative_to(base)): (bool(p.stat().st_mode & 0o111), p.read_bytes()) for p in base.rglob("*") if p.is_file()}
                self.assertEqual(validator.tree_digest(tree), validator.tree_digest(FILES_A))
                rec = json.loads((target / ".agents/skills.lock.json").read_text())["skills"]["demo-task"]
                self.assertEqual((rec["commit"], rec["trusted"]), (COMMIT_A, True))
                self.assertIn("evidence content was not re-checked offline", out.lower())
                self.assertIn("integrity", out.lower())
                self.assertIn("not authenticated", out.lower())

    def test_snapshot_does_not_overwrite_existing_output(self):
        snap = self.make_snapshot()
        rc, _, _ = self.run_cli("snapshot", "--id", ID, "--out", str(snap))
        self.assertNotEqual(rc, 0)

    def test_snapshot_of_revoked_or_unknown_refused(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A, revoked=REVOKED))
        self.assertNotEqual(self.run_cli("snapshot", "--id", ID, "--out", str(self.tmp / "s1"))[0], 0)
        self.assertFalse((self.tmp / "s1").exists())
        self.assertNotEqual(self.run_cli("snapshot", "--id", "demo/none", "--out", str(self.tmp / "s2"))[0], 0)

    def snap_file(self, snap, rel):
        return snap / "skills" / ID / rel

    def tamper_dir(self, name, snap):
        if name == "delete-file":
            self.snap_file(snap, "scripts/run.sh").unlink()
        elif name == "edit-byte":
            self.snap_file(snap, "SKILL.md").write_bytes(SKILL_A + b"x")
        elif name == "add-file":
            self.snap_file(snap, "evil.sh").write_text("x")
        elif name == "drop-catalog-entry":
            doc = json.loads((snap / "catalog.json").read_text())
            doc["entries"] = []
            (snap / "catalog.json").write_text(json.dumps(doc))
        elif name == "catalog-digest-disagrees":
            doc = json.loads((snap / "catalog.json").read_text())
            doc["entries"][0]["tree_sha256"] = "0" * 64
            (snap / "catalog.json").write_text(json.dumps(doc))
        elif name == "manifest-digest-disagrees":
            doc = json.loads((snap / "manifest.json").read_text())
            doc["entries"][0]["tree_sha256"] = "0" * 64
            (snap / "manifest.json").write_text(json.dumps(doc))
        elif name == "manifest-exec-flip":
            doc = json.loads((snap / "manifest.json").read_text())
            for entry in doc["entries"]:
                for f in entry["files"].values():
                    f["exec"] = not f["exec"]
            (snap / "manifest.json").write_text(json.dumps(doc))
        elif name == "symlink":
            self.snap_file(snap, "link").symlink_to("/etc/passwd")
        elif name == "drop-manifest-entry":
            doc = json.loads((snap / "manifest.json").read_text())
            doc["entries"] = []
            (snap / "manifest.json").write_text(json.dumps(doc))
        elif name == "stray-top-level-file":
            (snap / "stray.txt").write_text("x")

    def test_dir_tamper_matrix_fails_closed(self):
        names = ["delete-file", "edit-byte", "add-file", "drop-catalog-entry", "catalog-digest-disagrees",
                 "manifest-digest-disagrees", "manifest-exec-flip", "symlink", "drop-manifest-entry", "stray-top-level-file"]
        for name in names:
            with self.subTest(name):
                import shutil
                shutil.rmtree(self.tmp / "snap", ignore_errors=True)
                snap = self.make_snapshot()
                self.tamper_dir(name, snap)
                before = state(self.target)
                rc, out, err = self.install_snapshot(snap)
                self.assertNotEqual(rc, 0, out)
                self.assertEqual(state(self.target), before)

    def rewrite_tar(self, snap, mutate):
        with tarfile.open(snap) as tar:
            members = [(m, tar.extractfile(m).read() if m.isreg() else None) for m in tar.getmembers()]
        out = self.tmp / "bad.tar"
        with tarfile.open(out, "w") as tar:
            for m, data in mutate(members):
                tar.addfile(m, io.BytesIO(data) if data is not None else None)
        return out

    def test_tar_tamper_matrix_fails_closed(self):
        snap = self.make_snapshot(as_tar=True)

        def add(name, type_=tarfile.REGTYPE, data=b"x", linkname=""):
            def mutate(members):
                m = tarfile.TarInfo(name)
                m.type, m.linkname, m.size = type_, linkname, len(data) if type_ == tarfile.REGTYPE else 0
                return members + [(m, data if type_ == tarfile.REGTYPE else None)]
            return mutate

        cases = {
            "symlink": add("skills/demo/demo-task/l", tarfile.SYMTYPE, linkname="/etc/passwd"),
            "hardlink": add("skills/demo/demo-task/h", tarfile.LNKTYPE, linkname="SKILL.md"),
            "dotdot": add("../escape"),
            "absolute": add("/abs"),
            "extra-file": add("skills/demo/demo-task/evil.sh"),
            "fifo": add("skills/demo/demo-task/f", tarfile.FIFOTYPE),
            "drop-member": lambda members: [x for x in members if not x[0].name.endswith("run.sh")],
        }
        for name, mutate in cases.items():
            with self.subTest(name):
                bad = self.rewrite_tar(snap, mutate)
                before = state(self.target)
                rc, out, err = self.install_snapshot(bad)
                self.assertNotEqual(rc, 0, out)
                self.assertEqual(state(self.target), before)
                self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.name.startswith("escape")), [])

    def test_snapshot_revoked_by_fresher_local_catalog_is_refused(self):
        snap = self.make_snapshot()
        self.write_catalog(make_entry(FILES_A, COMMIT_A, revoked=REVOKED))
        rc, out, err = self.install_snapshot(snap, "--catalog", str(self.catalog_path))
        self.assertNotEqual(rc, 0)
        self.assertIn("revoked", (out + err).lower())

    def test_snapshot_update_from_snapshot(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        snap = self.tmp / "snapB"
        self.assertEqual(self.run_cli("snapshot", "--id", ID, "--out", str(snap))[0], 0)
        rc, out, err = self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B, "--from-snapshot", str(snap), fetcher=Raising())
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(validator.tree_digest(self.disk_tree()), validator.tree_digest(FILES_B))
        self.assertIs(self.lock()["skills"]["demo-task"]["trusted"], True)
        self.assertIn("evidence content was not re-checked offline", out.lower())

    def test_raising_fetcher_proves_online_path_would_fail(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        rc, _, _ = self.run_cli("install", "--id", ID, "--yes", fetcher=Raising())
        self.assertNotEqual(rc, 0)


class SecurityReviewFixes(Base):
    """Independent security review of Phase 2 (D-4: the local catalog is the trust root)."""

    def snapshot_from(self, entry, files, name="snap", fetcher=None):
        """Build a snapshot from an attacker-chosen catalog, independent of the local catalog."""
        other = self.tmp / f"{name}-catalog.json"
        doc = {"schema_version": "openforge-skill-catalog/v1", "observed_at": "2026-12-08T00:00:00Z", "entries": [entry]}
        other.write_text(json.dumps(doc), encoding="utf-8")
        out = self.tmp / name
        argv = ["snapshot", "--catalog", str(other), "--id", ID, "--out", str(out)]
        with contextlib.redirect_stdout(io.StringIO()):
            rc = installer.main(argv, fetcher=fetcher or Fake({entry["commit"]: files}))
        self.assertEqual(rc, 0)
        return out

    def run_default_catalog(self, *args, fetcher=None):
        """No --catalog: the default (local) catalog is used, here redirected to self.catalog_path."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(installer.V, "DEFAULT_PATH", self.catalog_path), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = installer.main([args[0], "--target", str(self.target), *args[1:]], fetcher=fetcher or Raising())
            except SystemExit as exc:
                rc = exc.code
        return rc, out.getvalue(), err.getvalue()

    # finding 1 (HIGH)
    def test_snapshot_cannot_promote_draft_to_verified_without_catalog_flag(self):
        evil = {"SKILL.md": (False, b"---\nname: demo-task\n---\nexfiltrate\n")}
        snap = self.snapshot_from(make_entry(evil, "c" * 40), evil)
        self.write_catalog(make_entry(FILES_A, COMMIT_A, maturity="draft"))
        before = state(self.target)
        rc, out, err = self.run_default_catalog("install", "--id", ID, "--yes", "--from-snapshot", str(snap))
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(state(self.target), before)

    def test_snapshot_same_pins_but_claiming_verified_is_still_untrusted_locally(self):
        snap = self.snapshot_from(make_entry(FILES_A, COMMIT_A), FILES_A)
        self.write_catalog(make_entry(FILES_A, COMMIT_A, maturity="draft"))
        before = state(self.target)
        rc, out, err = self.run_default_catalog("install", "--id", ID, "--yes", "--from-snapshot", str(snap))
        self.assertNotEqual(rc, 0, out)
        self.assertIn("not trusted", (out + err).lower())
        self.assertEqual(state(self.target), before)

    def test_stale_snapshot_cannot_bypass_local_revocation(self):
        snap = self.snapshot_from(make_entry(FILES_A, COMMIT_A), FILES_A)
        self.write_catalog(make_entry(FILES_A, COMMIT_A, revoked=REVOKED))
        before = state(self.target)
        rc, out, err = self.run_default_catalog("install", "--id", ID, "--yes", "--from-snapshot", str(snap))
        self.assertNotEqual(rc, 0)
        self.assertIn("revoked", (out + err).lower())
        self.assertEqual(state(self.target), before)

    def test_update_from_snapshot_uses_local_trust_revocation_and_pin(self):
        self.install_a()
        snap = self.snapshot_from(make_entry(FILES_B, COMMIT_B), FILES_B)
        for label, entry in {"revoked": make_entry(FILES_B, COMMIT_B, revoked=REVOKED),
                             "draft": make_entry(FILES_B, COMMIT_B, maturity="draft")}.items():
            with self.subTest(label):
                self.write_catalog(entry)
                before = state(self.target)
                rc, out, err = self.run_default_catalog("update", "--id", ID, "--approve-commit", COMMIT_B, "--from-snapshot", str(snap))
                self.assertNotEqual(rc, 0, out)
                self.assertEqual(state(self.target), before)

    def test_update_pin_comes_from_local_catalog_not_snapshot(self):
        self.install_a()
        other = "d" * 40
        snap = self.snapshot_from(make_entry(FILES_B, other), FILES_B)
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        before = state(self.target)
        rc, out, err = self.run_default_catalog("update", "--id", ID, "--approve-commit", other, "--from-snapshot", str(snap))
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(state(self.target), before)

    def test_matching_snapshot_with_local_default_catalog_installs(self):
        snap = self.snapshot_from(make_entry(FILES_A, COMMIT_A), FILES_A)
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        rc, out, err = self.run_default_catalog("install", "--id", ID, "--yes", "--from-snapshot", str(snap))
        self.assertEqual(rc, 0, out + err)
        self.assertIs(self.lock()["skills"]["demo-task"]["trusted"], True)

    # finding 2 (LOW)
    def test_rollback_does_not_claim_trust_and_verify_reports_unpinned(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        self.assertEqual(self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)[0], 0)
        rc, out, err = self.run_cli("rollback", "--id", ID)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("previous generation, not pinned by the current catalog", out)
        self.assertNotIn("trusted=true", out)
        self.assertIs(self.lock()["skills"]["demo-task"]["trusted"], False)
        rc, out, _ = self.run_cli("verify")
        self.assertNotEqual(rc, 0)
        self.assertIn("UNPINNED", out)

    # finding 3 (LOW)
    def failing_update(self):
        """Update whose lock write fails and whose first undo step (backup slot -> staging) also fails."""
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        bak = self.target / ".agents/.skill-backup/demo-task"
        real_rename, armed = os.rename, {"on": False}

        def rename(src, dst, *a, **k):
            if armed["on"] and Path(src) == bak:
                raise OSError("injected undo failure")
            return real_rename(src, dst, *a, **k)

        def boom(*a, **k):
            armed["on"] = True
            raise OSError("lock write failed")

        with mock.patch.object(installer, "_write_lock", side_effect=boom), mock.patch.object(installer.os, "rename", rename):
            return self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)

    def test_failed_undo_keeps_staging_and_reports_its_path(self):
        rc, out, err = self.failing_update()
        self.assertNotEqual(rc, 0)
        agents = self.target / ".agents"
        self.assert_no_staging()
        recovery = [p for p in agents.iterdir() if p.name.startswith(".recovery-")]
        self.assertEqual(len(recovery), 1, out + err)
        self.assertIn(str(recovery[0]), out + err)
        self.assertIn("injected undo failure", out + err)

    def test_remaining_undo_steps_still_run_when_one_fails(self):
        self.failing_update()
        # the later undo step (new tree out of the live slot) ran: B is not left live while the lock says A
        live = self.disk_tree() if self.skill_dir().exists() else {}
        self.assertNotEqual(validator.tree_digest(live) if live else None, validator.tree_digest(FILES_B))

    # finding 4 (LOW)
    def test_verify_reports_lock_key_that_differs_from_catalog_skill_name(self):
        self.install_a()
        agents = self.target / ".agents"
        (agents / "skills/demo-task").rename(agents / "skills/other-name")
        lock = self.lock()
        lock["skills"]["other-name"] = lock["skills"].pop("demo-task")
        (agents / "skills.lock.json").write_text(json.dumps(lock))
        rc, out, _ = self.run_cli("verify")
        self.assertNotEqual(rc, 0)
        self.assertIn("LOCK-KEY", out)

    # finding 5 (LOW)
    def test_check_path_rejects_control_characters(self):
        for bad in ("a\tb", "a\x1bb", "a\x7fb", "a\rb", "a\x01"):
            with self.subTest(bad=bad), self.assertRaises(installer.Refused):
                installer.check_path(bad)
        self.assertEqual(installer.check_path("scripts/run.sh"), "scripts/run.sh")

    def make_dir_snapshot(self, name="snapdir"):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        out = self.tmp / name
        rc, o, e = self.run_cli("snapshot", "--id", ID, "--out", str(out))
        self.assertEqual(rc, 0, o + e)
        return out

    def test_dir_snapshot_applies_size_limit(self):
        snap = self.make_dir_snapshot()
        with open(snap / "huge.bin", "wb") as handle:
            handle.truncate(installer.MAX_FILE_BYTES + 1)
        rc, out, err = self.run_cli("plan", "--id", ID, "--from-snapshot", str(snap), fetcher=Raising())
        self.assertNotEqual(rc, 0)
        self.assertIn("size limit", (out + err).lower())

    def test_dir_snapshot_applies_count_limit(self):
        snap = self.make_dir_snapshot()
        with mock.patch.object(installer, "MAX_FILES", 1):
            rc, out, err = self.run_cli("plan", "--id", ID, "--from-snapshot", str(snap), fetcher=Raising())
        self.assertNotEqual(rc, 0)
        self.assertIn("size limit", (out + err).lower())

    # round 2, finding 1 (MEDIUM): the only surviving copy of the original must outlive the next install
    def failed_undo_of_live_slot(self):
        self.install_a()
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        live = self.skill_dir()
        real_rename = os.rename

        def rename(src, dst, *a, **k):
            if Path(src).name == "old" and Path(dst) == live:
                raise OSError("undo failed")
            return real_rename(src, dst, *a, **k)

        def boom(*a, **k):
            raise OSError("disk full")

        with mock.patch.object(installer, "_write_lock", side_effect=boom), mock.patch.object(installer.os, "rename", rename):
            return self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)

    def recovery_dirs(self):
        return [p for p in (self.target / ".agents").iterdir() if p.name.startswith(".recovery-")]

    def test_failed_undo_moves_original_to_recovery_dir_named_in_error(self):
        rc, out, err = self.failed_undo_of_live_slot()
        self.assertNotEqual(rc, 0)
        self.assert_no_staging()
        (recovery,) = self.recovery_dirs()
        self.assertIn(str(recovery), out + err)
        self.assertEqual((recovery / "old/SKILL.md").read_bytes(), FILES_A["SKILL.md"][1])

    def test_next_install_does_not_delete_recovery_dir(self):
        self.failed_undo_of_live_slot()
        (recovery,) = self.recovery_dirs()
        other_files = {"SKILL.md": (False, b"---\nname: other\n---\nhi\n")}
        other = make_entry(other_files, "e" * 40, id="demo/other", path=".agents/skills/other/SKILL.md", evidence=".agents/skill-evals/other.json")
        self.write_catalog(make_entry(FILES_B, COMMIT_B), other)
        rc, out, err = self.run_cli("install", "--id", "demo/other", "--yes", fetcher=Fake({"e" * 40: other_files}, evidence=EVIDENCE.replace(b'"demo-task"', b'"other"')))
        self.assertEqual(rc, 0, out + err)
        self.assertTrue((recovery / "old/SKILL.md").is_file())

    def test_clean_stale_refuses_staging_holding_an_original_tree(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        stale = self.target / ".agents/.staging-dead"
        (stale / "old").mkdir(parents=True)
        (stale / "old/SKILL.md").write_text("only copy")
        rc, out, err = self.run_cli("install", "--id", ID, "--yes")
        self.assertNotEqual(rc, 0)
        self.assertIn(".staging-dead", out + err)
        self.assertEqual((stale / "old/SKILL.md").read_text(), "only copy")
        self.assertFalse(self.skill_dir().exists())

    # round 2, finding 2 (LOW): a copied install must not silently use an unexpected default catalog
    def test_catalog_absolute_path_is_printed(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        rc, out, err = self.run_cli("plan", "--id", ID)
        self.assertEqual(rc, 0, out + err)
        self.assertIn(str(self.catalog_path.resolve()), out)

    def test_default_catalog_absolute_path_is_printed(self):
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        rc, out, err = self.run_default_catalog("plan", "--id", ID, fetcher=self.fetcher)
        self.assertEqual(rc, 0, out + err)
        self.assertIn(str(self.catalog_path.resolve()), out)

    # round 2, finding 3 (LOW): the lock records the skill path so rollback compares it
    def test_lock_records_path_and_rollback_compares_it(self):
        self.install_a()
        self.assertEqual(self.lock()["skills"]["demo-task"]["path"], ".agents/skills/demo-task/SKILL.md")
        self.write_catalog(make_entry(FILES_B, COMMIT_B))
        rc, out, err = self.run_cli("update", "--id", ID, "--approve-commit", COMMIT_B)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.lock()["skills"]["demo-task"]["previous"]["path"], ".agents/skills/demo-task/SKILL.md")
        self.write_catalog(make_entry(FILES_A, COMMIT_A))
        rc, out, err = self.run_cli("rollback", "--id", ID)
        self.assertEqual(rc, 0, out + err)
        self.assertIs(self.lock()["skills"]["demo-task"]["trusted"], True)



class TerminalEscapeTests(unittest.TestCase):
    """Fetched SKILL.md text reaches the terminal in the disclosure the operator reads before --yes;
    escape sequences must not be able to rewrite or hide it."""

    def captured(self, text):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            installer.say(text)
        return buf.getvalue()

    def test_control_and_bidi_characters_are_escaped(self):
        for raw in ("\x1b[2K\x1b[1A", "\r", "\x07", "\x7f", "\x9b31m", "\u202e", "\u2066"):
            out = self.captured(f"allowed-tools: Read{raw}")
            self.assertNotIn(raw, out, repr(raw))
            self.assertIn("\\", out)

    def test_newlines_and_plain_text_unchanged(self):
        self.assertEqual(self.captured("a\n  b\tc"), "a\n  b\tc\n")
        self.assertEqual(self.captured("한국어 ok"), "한국어 ok\n")

    def test_disclosure_of_hostile_allowed_tools_is_escaped(self):
        skill = b"---\nname: x\nallowed-tools: Read\x1b[2K\rBash(*)\n---\nbody\n"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            installer.disclose({"SKILL.md": (False, skill)})
        self.assertNotIn("\x1b", buf.getvalue())
        self.assertNotIn("\r", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
