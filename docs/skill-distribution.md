# Skill Distribution (Phase 2 proof of concept)

English | [한국어](skill-distribution-ko.md)

`templates/scripts/skill-install.py` installs, updates, rolls back, and verifies skills pinned in the [Skill Catalog](skill-catalog.md) inside one target repository. It implements Phase 2 of [ADR-0016](adr/0016-agent-skill-registry.md) (D4) as a Class D change (D6). It is a maintainer-run CLI: nothing calls it automatically, no CI job runs it with write access, and merging it installs nothing anywhere. Python 3 standard library only; the default fetcher uses `gh` for read endpoints of `repository@commit`. It imports the digest, schema and evidence rules from `validate-skill-catalog.py`, which loads `audit-agent-skills.py`, so copy the three scripts (and `schemas/skill-catalog-v1.schema.json` at the path the validator expects) together.

## Trust model

- Trust root: the local catalog file (`--catalog`, default this repository's `portfolio/skill-catalog.json`), whose authenticity is git review. The tool never fetches the catalog. Signing and attestation are not implemented (follow-up).
- Only `repository@commit` pins from the catalog are fetched. Both digests (`skill_md_sha256`, `tree_sha256`, the [canonical tree digest](skill-catalog.md)) are recomputed from the fetched bytes before anything is written, and again from the staged bytes before publishing.
- Fetched content is data. It is never executed, and no hook or script from a skill runs.
- Untrusted inputs: the catalog, the fetcher response, a snapshot, and the target filesystem.

## Commands

All commands accept `--target DIR` (default `.`) and `--catalog FILE`.

| Command | Effect |
|---|---|
| `plan --id <repo>/<skill>` | Read-only. Prints repository, commit, digests, maturity, evidence, the informational trusted evaluation, files to write (path, size, exec bit) and the permission disclosure. Exit 1 if an install would be refused. |
| `install --id ... --yes` | Installs into `.agents/skills/<name>/` after disclosure. Needs `--yes` (or an interactive `y`). |
| `update --id ... [--approve-commit <sha>]` | Moves an installed skill to the commit the catalog pins now. Prints old/new commit and digests, a file-level diff (added/removed/changed, exec-bit changes) and the disclosure. Without `--approve-commit` equal to the new commit it is a dry run (exit 2). |
| `rollback --id ...` | Restores the one previous generation from `.agents/.skill-backup/<name>/` after re-verifying it against the lock. |
| `verify` | Read-only. Re-hashes installed skills against the lock and re-evaluates each against the current catalog. |
| `snapshot --id ... --out DIR\|FILE.tar` | Exports catalog subset, pinned trees and a manifest for offline use. |

Options: `--allow-untrusted` (plan, install, update, snapshot), `--from-snapshot PATH` (plan, install, update). Exit codes: `0` ok; `1` refused, failed, or `verify` findings; `2` usage error or `update` awaiting approval.

### Trust gate

- A revoked entry is always refused for install, update, snapshot and rollback; there is no override.
- An entry failing the informational evaluation (maturity `draft`/`deprecated`, no evidence) is refused unless `--allow-untrusted`; `install` and `update` then record `trusted: false` with the reason and `verify` keeps reporting `UNTRUSTED`. `trusted: true` is recorded only when the evaluation passes, the digests matched at fetch, and, for online sources, the evidence at the pinned commit passes the [remote evidence check](skill-catalog.md#validation). Nothing in the tool upgrades a record to trusted, and `verify` recomputes trust from the catalog rather than believing the lock.
- Online, `plan`, `install`, `update` and `snapshot` read that evidence. If it is missing, invalid or unreadable they refuse, unless `--allow-untrusted`: `install` and `update` then record `trusted: false`, while `snapshot` only prints a `WARNING`, because the snapshot does not record it. An offline install from that snapshot decides trust from the local catalog alone and can record `trusted: true`. `trust_reason` ends with `evidence checked at the pinned commit` or `evidence not re-checked (offline snapshot)`; older records have neither. A snapshot does not carry evidence, so `plan`, `install` and `update` with `--from-snapshot` do not re-check it (they say so): trust relies on the review of the local catalog. This repository's CI checks its catalog with the [remote check](skill-catalog.md#validation); that blocks a merge only where the `portfolio-validation` job is a required check. A different `--catalog` needs its own `--verify-remote` gate. `rollback` and `verify` do not re-read evidence; they rely on the decision recorded at install time, and records written before this check were not evidence-checked.
- Update is never implicit and the revocation granularity is the catalog entry (`id`): a revoked entry blocks every commit of that id.

### Permission disclosure

Shown by `plan`, `install` and `update`: `allowed-tools` verbatim from the SKILL.md frontmatter, executable-bit and script-like files, files besides SKILL.md, and heuristic network/credential references. This is informational guidance, not an authorization boundary or a safety verdict (`allowed-tools` is not a security control, see [Agent Skills](agent-skills.md)); the human `--yes` after reading the files is the control. The tool writes no `.claude/skills` adapter; add one by hand if your runtime needs it.

### Filesystem safety

Symlinks, non-regular files, absolute or `..` paths, case/Unicode-colliding paths, a path used as both file and directory, and oversize trees are rejected. An existing `.agents/skills/<name>/` not recorded in the lock is never overwritten (single canonical copy rule). `.agents`, `.agents/skills` and `.agents/.skill-backup` must be real directories, not symlinks. Writes are staged in `.agents/.staging-*` on the same filesystem and published by rename; any failure restores the previous state, and a leftover staging directory from a killed run is removed and reported by the next write command. If restoring itself fails, the staging directory is renamed to `.agents/.recovery-<UTC time>-<rand>` (it holds the original tree under `old/`), the error names it, and no later run deletes it; recover from it by hand, then remove it. A `.staging-*` directory that still holds `old/` or `oldbak/` is never auto-deleted: the write command refuses instead. A residual risk is a concurrent local attacker racing the final renames; run it on a trusted checkout.

## Lockfile

`.agents/skills.lock.json`, `schema_version: openforge-skill-lock/v1` (any other version is refused). `skills` maps the skill directory name to `id`, `repository`, `commit`, `skill_md_sha256`, `tree_sha256`, `version`, `maturity`, `trusted`, `trust_reason`, `installed_at`, `source` (`gh` or `snapshot`), `files` (`path -> {sha256, exec}`) and `previous` (the same record without `previous`, or `null`). Commit the lock with the skill. Add `.agents/.skill-backup/` to `.gitignore`; the tool prints this advice and never edits `.gitignore`. Only one generation is kept; git is the longer history.

## Offline snapshot

`snapshot` writes `catalog.json`, `manifest.json` (`openforge-skill-snapshot/v1`, per-file sha256 and exec bit) and `skills/<id>/...`, as a directory or `.tar`. `--from-snapshot` reads only the snapshot (the fetcher is not used), keeps tar members in memory, and fails closed on a missing or extra file, link or special member, digest mismatch, or manifest/catalog disagreement. A snapshot is integrity-checked, not authenticated: anyone who can rewrite the snapshot can rewrite its catalog, so the snapshot never supplies trust. Trust evaluation, revocation and the `--approve-commit` pin always come from the local catalog (`--catalog`, default `portfolio/skill-catalog.json`); the snapshot supplies bytes only, and its catalog subset must agree with the local catalog on the pinned content (commit and digests) or the run fails closed. `rollback` restores the lock's previous generation, which the current catalog does not vouch for: it is reported as not pinned by the current catalog, recorded `trusted: false` unless the catalog still pins exactly that content and passes, and `verify` reports it as UNPINNED. `verify` also reports a lock key that differs from the catalog's skill name.

## Revocation runbook

1. Record `revoked` (`reason`, `date`, `approver`) on the catalog entry through a reviewed change.
2. In each consuming repository run `skill-install.py verify`; it reports `REVOKED` (and `UNPINNED`/`DIGEST-DRIFT`/`UNTRUSTED` where relevant) with exit 1.
3. Remove `.agents/skills/<name>/` and its lock entry (and the backup directory) by hand, or `update` to a new non-revoked pin; install, update and rollback to a revoked entry are refused.

## Rollout and compatibility

Additive only: a new script, tests, docs, and an optional downstream lock file. Downstream adoption is a separate per-repository maintainer decision. Revert the PR to remove the tool; per skill, `rollback` or delete the directory and lock entry. If the catalog schema version changes, the tool fails loudly. Not covered: signing/attestation, `.claude/skills` adapters, MCP discovery (Phase 3), automatic or scheduled update.

Copied installs: the default `--catalog` resolves relative to the script's location (`<repo>/portfolio/skill-catalog.json`), which is outside the repository when the scripts are copied into another layout such as `<repo>/scripts/`. Always pass `--catalog` explicitly in copied installs; every command prints the absolute path of the catalog in use so a wrong default is visible.
