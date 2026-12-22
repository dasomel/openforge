# Skill Catalog (informational)

English | [한국어](skill-catalog-ko.md)

`portfolio/skill-catalog.json` (schema `schemas/skill-catalog-v1.schema.json`, `openforge-skill-catalog/v1`) lists reusable agent skills that live in other repositories. It implements Phase 1 of [ADR-0016](adr/0016-agent-skill-registry.md). It is a reference catalog: it never copies a `SKILL.md` body, and each skill keeps exactly one canonical copy in its owning repository (`docs/agent-skills.md`).

## Informational only (Class B)

The catalog and its validator report entries and validation results. No field is an install-ready flag, and no repository or tool may enforce the catalog's `trusted` evaluation. Once any consumer enforces it, the change is Class D and needs a Change Package first (ADR-0016 D6). Installing, updating, rolling back and verifying skills from the catalog is the Phase 2 proof of concept in [Skill Distribution](skill-distribution.md); the catalog itself stays informational.

## Entry fields

`id` (`<repo>/<skill>`), `repository`, `path` (`.agents/skills/<name>/SKILL.md`), `commit` (immutable 40-hex SHA; branches and tags are rejected), `skill_md_sha256`, `tree_sha256`, `version`, `maturity` (`draft`, `verified`, `stable`, `deprecated`, as in `docs/agent-skills.md`), `scope`, `owner`, `evidence` (`.agents/skill-evals/<skill>.json` at the pinned commit, or `null`), optional `license`, optional `revoked` (`reason`, `date`, `approver`). Entries are sorted by `id`. Values are copied from the skill's frontmatter at the pinned commit, never invented; entries are updated by hand and never automatically.

## Canonical tree digest

`tree_sha256` covers every file under the skill directory. Sort relative POSIX paths by UTF-8 bytes; for each file emit the line `<path>\0<x|->\0<sha256 hex of the file bytes>\n`, where `x` means git mode `100755` and `-` means `100644`; the digest is the sha256 hex of the concatenated lines. Symlinks, submodules, and other file types are rejected. `skill_md_sha256` is the sha256 of `SKILL.md` alone. Reproduce a digest with `python3 templates/scripts/validate-skill-catalog.py --compute <owner/repo> <commit> <path-to-SKILL.md>`.

## Validation

- Offline (default; CI runs it on every push and pull request; no network): schema shape, 40-hex pins, duplicate or mismatched ids, `verified`/`stable` without evidence, and the informational evaluation. `python3 templates/scripts/validate-skill-catalog.py`
- Remote (needs `gh` and network; opt-in locally, and CI runs it on every push to `main` and on pull requests that change the catalog, its schema, this validator or `audit-agent-skills.py`; a failure blocks a merge only where the CI job `portfolio-validation` is a required check): `--verify-remote` re-fetches each skill at its pinned commit, recomputes both digests, and checks that the evidence file exists and names the skill. For a non-revoked `verified`/`stable` entry the evidence must also pass the content rule of `audit-agent-skills.py` (schema version, matching `skillVersion`, `freshSession: true`, runtime, passing happy path and edge/failure case with references, passing deterministic checks, `verifiedAt`), use non-empty strings for references and commands, and be at most 1 MiB; the commands are not resolved or executed. At most 10 evidence errors are listed per entry, plus a count. Any mismatch, invalid evidence, or fetch failure fails closed.

The evaluation `trusted` is true only when maturity is `verified` or `stable`, evidence is present, and the entry is not revoked. It does not assert that digests match or that the evidence file is valid at the pinned commit (the remote check does both). Treat it as information, not authorization.
