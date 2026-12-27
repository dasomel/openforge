# OSS Portfolio Governance

[한국어](portfolio-governance-ko.md)

OpenForge manages the engineering state of the OSS portfolio as a reviewable, evidence-backed control plane. Individual repositories remain the source of truth for their own implementation; OpenForge records the **official cross-project portfolio state** after a status update is reviewed and merged.

## Source of truth

```text
portfolio/projects.json       project registry and curated development state
portfolio/relationships.json cross-project relationships and impact edges
portfolio/milestones.json     portfolio milestones and allowed lifecycle states
portfolio/status.schema.json  downstream status publication contract
```

Generated dashboards and diagrams are presentation views. They must not become independent sources of truth.

## State ownership

```text
Individual OSS repository
  owns implementation + tests + runtime/security evidence
             │
             │ verified completion/change
             ▼
openforge-project-status/v1
             │
             │ pull request
             ▼
OpenForge
  validates project identity, state transition,
  evidence references and cross-project impact
             │
             │ merge
             ▼
Official portfolio state
             │
             ├─ dashboard
             ├─ dependency/impact graph
             ├─ infographic/site data
             └─ downstream impact review
```

A code merge in a downstream repository is **not automatically equivalent to feature completion**. The repository should publish status only after the evidence class required for the capability has passed.

## Lifecycle

Allowed development states are:

`planned → designing → implementing → verifying → implemented → adopted`

Additional states:

- `maintenance` — feature development is not the current primary mode, but supported maintenance continues.
- `blocked` — progress is stopped by an explicit verified blocker.
- `deprecated` — capability/project remains visible for history but is no longer recommended.

`implemented` means the repository has implemented and verified the declared capability at its own boundary. `adopted` means a shared OpenForge standard or capability is integrated sufficiently for portfolio-level adoption claims.

## Status publication contract

A downstream repository publishes an `openforge-project-status/v1` payload after its required checks pass.

Minimum example:

```json
{
  "version": "openforge-project-status/v1",
  "project": "narwhal",
  "repository": "dasomel/narwhal",
  "revision": "v1.4.0",
  "updated_at": "2026-09-07",
  "development": {
    "status": "implemented",
    "milestone": "agent-execution-security",
    "progress_percent": 100
  },
  "capabilities": {
    "agent-execution-security": {
      "status": "implemented",
      "standard": "openforge/agent-execution-security",
      "verification": {
        "unit": "pass",
        "integration": "pass",
        "runtime": "pass",
        "security": "pass"
      }
    }
  },
  "evidence": {
    "issue": 155,
    "pull_request": 201,
    "commit": "abcdef0123456789",
    "ci": "pass",
    "security": "pass",
    "runtime": "pass"
  }
}
```

The schema permits repositories to report the evidence they actually have. It must not invent a stronger evidence class merely to obtain a green portfolio status.

`evidence.issue` and `evidence.pull_request` are tracking links, not revision-bound evidence: when a status payload omits the key, `templates/scripts/apply-portfolio-status.py` keeps the previously recorded value (#203); an explicit value in the payload, including `null` for a deliberate unlink, wins.

## Status PR policy

Recommended title:

```text
chore(portfolio): update <project> development status
```

The PR should contain:

1. project and revision;
2. lifecycle transition;
3. changed capabilities/standards;
4. issue/PR/commit evidence;
5. CI/security/runtime verification class;
6. relationship changes, if any;
7. expected cross-project impact.

The status PR updates the canonical registry and regenerates the dashboard outputs. **Merging the PR is the official portfolio state transition.**

## Automation model

Downstream repositories may automate status publication after a release, milestone, or explicitly named verification workflow succeeds.

Automation should use a dedicated GitHub App or narrowly scoped fine-grained credential that can create a branch/PR in `dasomel/openforge`. Do not distribute broad owner credentials or reuse unrestricted maintainer tokens.

The automation boundary is deliberately two-step:

```text
repository CI verifies capability
        ↓
status publisher proposes OpenForge PR
        ↓
OpenForge CI validates registry + generated views
        ↓
maintainer/allowed automation merges
```

A downstream workflow should not silently rewrite `main` in OpenForge.

`publish-project-status.yml` and `refresh-agent-audit.yml` keep one open automation PR per project (or per audit refresh): a later run updates the newest one with a fast-forward commit and a new body, and opens a new PR when none is open or the branch carries commits not made by the bot. After someone clicks "Update branch" or adds a commit, the next run therefore opens a new PR. The proposal is rebuilt from `main`, so unmerged content from earlier proposals is not carried over, and an older run does not replace a newer run's commit on an open PR (a run that changed only the PR body, or whose PR is no longer open, is not remembered). They never force-push, close PRs (existing duplicates stay open) or delete branches.

`publish-project-status.yml` keeps `OPENFORGE_STATUS_TOKEN` away from third-party build code (#203). A `resolve` job, which runs no third-party code, checks the caller identity and picks the OpenForge commit (the head of `main`) and the artifact name before anything else runs. The `build` job, which runs `cargo`, has no token and no Actions cache access (`cache-mode: none`, so it cannot poison a cache that the caller's other workflows restore), and hands over only the content of a one-day artifact: a patch and the status report. The `publish` job runs no `cargo`, downloads the artifact before any checkout, checks out the commit that `resolve` picked, accepts the patch only for `portfolio/projects.json`, `portfolio/dashboard.json`, the three generated `docs/portfolio-*.md` files and `wiki/` (regular non-executable files; under `wiki/` only `.md` pages whose names use ASCII letters, digits and `-`, and no `CLAUDE.md`, `AGENTS.md`, `GEMINI.md` or `SKILL.md`), and gives the token to its last step alone. The publisher script comes from the reusable workflow's own commit (`job.workflow_sha`), so a caller's pin fixes the code that receives the token; the job fails if that value is not a full commit SHA. The PR body header comes from the workflow inputs, the status report from the artifact has `@` mentions and issue references broken, and a body over 60000 bytes fails the run. The artifact's content is still produced by unprivileged code, so review the status PR before merging.

## Evidence classes

Portfolio state distinguishes the same evidence classes used by OpenForge engineering standards:

- unit/stub/mocked
- integration
- real runtime/cluster/device/filesystem
- static analysis/lint
- security/policy
- build/package

A lower-level evidence class must not be presented as proof of a higher-level runtime property.

### Status claim links

Each status claim maps to verifiable GitHub evidence, and `generate-portfolio.py` validates the mapping.

| Claim | Link | Source |
| --- | --- | --- |
| Verified revision | commit URL | `status.revision` rendered against `status.evidence.commit` |
| ci / security / runtime result | Actions run URL | `status.evidence.workflow` |

- `evidence.commit` must be a 7-40 character hex SHA (error).
- `evidence.workflow`, when present, must be a `https://github.com/<owner>/<repo>/actions/runs/<id>` URL and its `<owner>/<repo>` must equal the project's `repository` case-insensitively; a run from another repository is not evidence for this project (error). The same rules apply to `--validate-status` payloads.
- A passing `ci`, `security`, or `runtime` value without `evidence.workflow` prints a `WARNING:` line (and a `::warning::` annotation under GitHub Actions) but does not fail validation: the data is downstream-owned and not every project publishes a run link yet. Promote it to an error once all do.
- The dashboard shows the run next to the commit link as `[run](...)`.

## Relationship and impact model

Relationships have typed semantics such as:

- `standardizes`
- `reference-implementation`
- `implements`
- `depends-on`
- `consumes`
- `provides`
- `shared-contract`
- `security-impact`
- `control-surface`

Each edge also has `high`, `medium`, or `low` coordination impact. Impact indicates review priority when the source changes; it is not a quality score.

## Relationship status

Each edge states whether the relationship is real, using the `relationship_statuses` vocabulary in `portfolio/relationships.json`:

- `implemented`: the integration or adoption exists in the repositories; `evidence` (an `https://` link to the artifact) is required.
- `tested`: implemented and exercised by a test or CI run; `evidence` links that test or run and is required.
- `proposed`: intended or not yet verified; no `evidence` is allowed, and it must not be read as implemented.
- `absent`: explicitly recorded as not existing; no `evidence` is allowed.

`status` is required on every edge and `generate-portfolio.py --validate-only` rejects a missing or unknown status, or evidence rules that do not match. The schema stays `openforge-relationships/v1` because every consumer lives in this repository and is updated together. The Rust ontology crate reads edges loosely and ignores the new fields.

## Change impact

A durable OpenForge standard change should be checked against `portfolio/relationships.json` before merge. High-impact targets are reviewed first, then medium and low relationships as relevant.

Example:

```text
ADR-0013 / Agent Execution Security
        │
        ├─ HIGH → Narwhal
        ├─ HIGH → KubeMetal
        ├─ MED  → Beluga
        └─ MED  → kube-ready-box
```

OpenForge may identify the blast radius, but it does not automatically mark downstream implementation complete. Each affected repository must perform its own implementation/verification and publish the result back.

## Schema and vocabulary reference

Each controlled vocabulary has one source of truth; this table lists the values and links to the section that defines their meaning ([Lifecycle](#lifecycle), [Evidence classes](#evidence-classes), [Relationship and impact model](#relationship-and-impact-model), [Relationship status](#relationship-status), [Evidence freshness](#evidence-freshness)). `tests/test_portfolio_vocabulary_docs.py` reads the values from the sources and fails if either language of this document omits one.

| Vocabulary | Values | Defined in |
| --- | --- | --- |
| `development.status`, project `development_status` | `planned`, `designing`, `implementing`, `verifying`, `implemented`, `adopted`, `active`, `maintenance`, `blocked`, `deprecated` | `portfolio/status.schema.json`, `portfolio/milestones.json` `allowed_statuses` |
| `capabilities.*.status` | `planned`, `designing`, `implementing`, `verifying`, `implemented`, `adopted`, `blocked`, `deprecated` | `portfolio/status.schema.json` |
| `evidence.ci` | `pass`, `fail`, `partial`, `not-run` | `portfolio/status.schema.json` |
| `evidence.security`, `evidence.runtime`, `capabilities.*.verification.*` | `pass`, `fail`, `partial`, `not-run`, `not-applicable` | `portfolio/status.schema.json` |
| `capabilities.*.verification` keys | `unit`, `integration`, `runtime`, `security` | `VERIFICATION_FIELDS` in `templates/scripts/generate-portfolio.py` |
| `relationship_types` | `standardizes`, `reference-implementation`, `implements`, `depends-on`, `consumes`, `provides`, `shared-contract`, `security-impact`, `control-surface` | `portfolio/relationships.json` |
| `relationship_statuses` | `implemented`, `tested`, `proposed`, `absent` | `portfolio/relationships.json` |
| impact | `high`, `medium`, `low` | `ALLOWED_IMPACT` in `templates/scripts/generate-portfolio.py` |
| freshness level | `stale`, `expiring`, `invalid` | `stale_evidence()` in `templates/scripts/generate-portfolio.py` |

`active` is a project-level development state accepted by the schema and the registry; it is not a capability status. A fresh observation produces no freshness finding, so `fresh` is not a level the generator emits. The full machine-readable contract is `portfolio/status.schema.json`.

## Dashboard generation

```bash
python3 templates/scripts/generate-portfolio.py
python3 templates/scripts/generate-portfolio.py --validate-only
python3 templates/scripts/generate-portfolio.py --check
```

`--check` is intended for CI once generated outputs are committed. `--validate-status <file>` validates the core repository/project/state/evidence identity of a downstream payload; the JSON Schema remains the full machine-readable contract.

## Downstream consumers

`portfolio/dashboard.json` is fetched outside this repository. `dasomel.github.io` pulls it on a schedule via `.github/workflows/sync-openforge-portfolio.yml`, validates `version` and a non-empty `projects[]`, and renders it on the public `/oss` portfolio page. `version: openforge-dashboard/v1` and the `projects[]` shape are therefore a compatibility contract with that consumer, not an internal representation detail; changing `version` requires a coordinated migration on the consumer side.

`portfolio/agent-audit.json` (the per-repository false-green, deterministic-control, and agent-skill-maturity audit) is a fifth `dashboard.json` input, folded into an additive top-level `agent_audit` key by `render_dashboard_json`/`build_agent_audit_view`. It does not change `version`: the consumer parses the payload structurally and ignores unknown top-level keys, so an added key is backward compatible while a version bump would not be. `agent_audit.repositories[]` mirrors the checked-in audit order (already priority-sorted). Two fields — `swallowed_failure_count` and `local_agent_ci_gate` — are still landing on the audit matrix and are absent from some or all repository records today; the dashboard renders that absence as `null`, never as `0`/`false`, because `0` asserts "measured, none found" while the truth is "not measured at this revision". The matching `agent_audit.summary` fields (`swallowed_failure_findings`, `repositories_with_local_ci_gate`) sum only the repositories that actually carry the key and are themselves `null` when no repository does; `swallowed_failure_findings_measured_repositories` and `local_ci_gate_measured_repositories` report how many repositories contributed, so a reader can tell partial coverage from full coverage. `portfolio/agent-audit.json` is a required input like the other four: a missing or unparseable file fails the generator loudly rather than shipping an empty `agent_audit` block.

## Evidence freshness

Evidence that is never refreshed silently turns into a stale claim. `generate-portfolio.py --check-freshness` ages the observation timestamps and reports them against a fixed policy.

| Evidence | Field | Source |
| --- | --- | --- |
| Project status | `status.updated_at` (date) | `portfolio/projects.json` |
| Security readiness | `observed_at` (UTC datetime, compared by UTC date) | `portfolio/security-readiness/*.json` |

Historical records (`portfolio/legacy-evidence-catalog.json` `evidence_date`) and the registry-level `updated_at` are deliberately not aged; they describe the past or the file, not a current claim. Projects without a `status` block have no evidence to age.

- **Stale**: older than `STALE_AFTER_DAYS` (90 days, one quarter). No refresh cadence is documented elsewhere, so this is a policy choice; change the constant (with its D-comment) rather than editing dates.
- **Expiring**: within `FRESHNESS_WARN_DAYS` (14 days) of going stale, mirroring the ontology baseline's 14-day expiry warning.
- **Invalid**: missing, unparseable, timezone-less datetime, or dated in the future. Treated like stale (a finding, never a crash).

Exit codes: `0` fresh, `3` only expiring, `1` any stale or invalid. `--today YYYY-MM-DD` injects the date for reproducible runs; `--warn-only` reports findings (as `::warning::` annotations under GitHub Actions) and exits `0` unless an observation is invalid (an invalid date is a registry defect, not clock drift, so it still exits `1`). `--check-freshness` cannot be combined with `--check` or `--validate-only`. `--validate-only` and `--check` never read the clock.

Enforcement: `.github/workflows/ci.yml` runs `--warn-only` so wall-clock age cannot turn unrelated pull requests red. `.github/workflows/portfolio-freshness.yml` runs the strict check weekly (Monday 03:23 UTC) and on manual dispatch with `contents: read` only; a stale or invalid observation fails that run. Follow-up requiring owner approval: opening an issue or PR on failure needs write permissions and is not granted here.
