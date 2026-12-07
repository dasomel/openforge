# ADR-0016: Agent Skill Registry as a Reference Catalog, MCP Deferred

- Status: Accepted
- Date: 2026-12-07
- Supersedes: —
- Superseded by: —

English | [한국어](0016-agent-skill-registry-ko.md)

## Context

OpenForge standardizes repository-local skills at `.agents/skills/<name>/SKILL.md` (`docs/agent-skills.md`), maturity and evidence gates (`.agents/skill-evals/<skill>.json`), and plugin intake (`docs/plugin-supply-chain.md`). Missing is a governed way to discover, version, share, install, update, and revoke reusable skills across the portfolio. Copying `SKILL.md` between repositories causes drift and provenance loss; `docs/agent-skills.md` already requires exactly one canonical editable copy per skill. A third-party marketplace would not enforce OpenForge's maturity, pinning, evidence, or permission rules.

Every project skill is currently `draft` (`docs/agent-skills-portfolio-audit-2026-09.md`: "project skills remain `draft` until ... issue #54 produces the machine-readable evidence"), so no existing skill qualifies as trusted today.

Issue #167 proposes a registry and an optional MCP interface. It is a design proposal, not authorization to deploy anything. This ADR covers Phase 0 only.

## Decision

- **D1 Source of truth.** Skills stay canonical in the owning repository. OpenForge holds only a catalog of references and never copies `SKILL.md` bodies. Each entry records: repository, path, immutable commit SHA, `sha256` of `SKILL.md` and of the skill directory tree (Phase 1 must fix a canonical tree-digest rule — sorted relative paths, file bytes, executable bit — before any entry is marked install-ready), version, maturity, scope, owner, and the evidence reference. Discovery input is the existing per-repository `agent_skills` inventory in `portfolio/agent-audit.json`. The catalog becomes a new versioned portfolio artifact, provisionally `portfolio/skill-catalog.json` with schema `openforge-skill-catalog/v1`. It is named here and implemented in Phase 1, not now.
- **D2 Trust model.** Reuse `docs/plugin-supply-chain.md` (immutable pin, digest, quarantine/denylist keyed on revision and digest, offline trusted catalog that fails closed) and the maturity states in `docs/agent-skills.md` (`draft`, `verified`, `stable`, `deprecated`). An entry is trusted and install-ready only if all hold: maturity is `verified` or `stable`; the evidence file is schema-valid at the pinned revision; recomputed digests match; the revision/digest is not revoked. `draft` entries are discoverable but never install-ready. A "reusable domain skill" claim requires the existing promotion rule (`docs/agent-skills.md:36`: at least two repositories use essentially the same procedure). Stars, creator identity, and marketplace listings are not trust signals.
- **D3 Ownership.** The owning repository owns implementation and evidence. OpenForge owns catalog, governance, and validation, under the `portfolio-engineering-governance` capability in `portfolio/capability-ownership.json`. Either party may request revocation; the owning repository's maintainers or the OpenForge maintainers may approve it, and OpenForge records it in the catalog keyed on revision and digest. Revocation takes effect when recorded; reinstatement requires a new revision and fresh evidence.
- **D4 Distribution (Phase 2).** Install, update, and rollback copy pinned content into repository-local `.agents/skills/` with digest verification. No floating refs (`main`, ranges), no implicit auto-update, no execution of fetched content. An offline snapshot is supported and fails closed on a missing entry or digest mismatch.
- **D5 MCP: deferred.** Phase 3 only on demonstrated consumer demand: a named consumer and use case recorded in an issue and accepted by the OpenForge maintainers. If adopted: read-only discovery (list, search, get metadata) is separate from any install or execute authorization; discovery never executes skill content; stdio first for local/offline use; streamable HTTP only against a concrete shared-registry requirement; any side-effecting tool follows the capability and approval rules in `docs/agent-execution-security.md`.
- **D6 Change classification.** This ADR and its index rows are Class A (`docs/change-management.md:94`). Phase 1 catalog and validation: Class B (`:100`) only while the catalog is informational: it lists entries and validation results but publishes no install-ready flag that another repository or tool enforces. Once any consumer enforces install-ready, the change is Class D (`:122`) and needs a Change Package first. Phase 2 distribution writes executable agent instructions into other repositories across a trust boundary: Class D (`:122`) and requires an accepted Change Package before implementation (`:128`); Phase 3 MCP is likewise Class D. Classes are an expectation, to be confirmed per change.

## Alternatives considered

- Copy skills into an OpenForge-hosted store: rejected; violates single canonical copy, causes drift.
- External public marketplace as source of truth: rejected; cannot enforce pinning, evidence, or permission policy.
- Build the MCP server first: rejected; no demonstrated consumer, and discovery semantics should be fixed by the catalog schema first.
- Per-repository skills only, no catalog (keep current behavior): rejected; leaves discovery and revocation unsolved, but remains the fallback if Phase 1 shows no reuse.

## Rationale

A reference catalog adds discovery and revocation without a second copy to maintain, and reuses controls that already exist (supply-chain pinning, maturity, evidence schema). Deferring MCP avoids committing to a transport and an authorization surface before there is a consumer; keeping discovery read-only prevents a listing from becoming an execution path.

## Consequences

### Positive

- One canonical copy per skill; provenance is revision- and digest-bound.
- Trust is checkable by a script, not by reputation.
- Revocation is a catalog record, not a per-repository hunt.

### Negative / trade-offs

- Because all skills are currently `draft`, the Phase 1 MVP will list them but mark none install-ready until evidence exists (issue #54).
- Catalog entries go stale when owners move a skill; Phase 1 validation must detect unresolvable pins.
- Phase 2 needs a Change Package and security review before any work starts.

## Affected standards, templates, and projects

- `docs/agent-skills.md`, `docs/plugin-supply-chain.md`, `docs/agent-execution-security.md`, `docs/change-management.md`
- `portfolio/agent-audit.json` (input), `portfolio/capability-ownership.json`
- Future: `portfolio/skill-catalog.json`, its schema, and a validation script under `templates/scripts/`
- Candidate owners: `dasomel/narwhal` (`.agents/skills/narwhal-verification`), `dasomel/nfs-quota-agent` (`.agents/skills/nfs-quota-verification`)

## Migration / adoption

No migration now; no downstream repository changes. Phase 1 acceptance checks (mapping to #167 criteria):

1. Schema and examples reference existing source-owned skills without duplicating content.
2. A deterministic validator rejects malformed, floating-ref, revoked, digest-mismatched, and evidence-less trusted entries, each with a negative test.
3. At least two real skills (the candidates above) are findable, inspectable, and retrievable with revision-bound provenance, listed as `draft` and not install-ready unless valid evidence exists.
4. Maturity above `draft` is accepted only with fresh-session and failure-path evidence, never metadata alone.

Phases 2 and 3 get their own Change Package; the Phase 2 negative test (untrusted or revoked skill cannot be installed as trusted) and the Phase 3 read-only-versus-install separation test remain open #167 criteria.

## Evidence and references

- Issue/PR: dasomel/openforge#167 (related: #54, #72, #3)
- Research/reference: `docs/agent-skills-portfolio-audit-2026-09.md`
- Adoption record: none (Phase 0)
- Related ADRs: ADR-0004, ADR-0009, ADR-0010, ADR-0013, ADR-0015
