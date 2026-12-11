# OpenForge Maturity Assessment

OpenForge Maturity Assessment measures OSS and platform engineering maturity using **reproducible rules and observable evidence**.

The deterministic assessment does not depend on an AI model, external SaaS, or subjective scoring. The Rust-based OpenForge CLI calculates scores and PASS/FAIL results. With the same input and the same versioned ruleset, the result should be reproducible.

## Goals

- Evaluate repository and platform evidence with executable code rather than a documentation checklist.
- Report a 0-100 score, grade, maturity level, category scores, rule IDs and evidence.
- Keep rules in versioned rulesets.
- Support CI quality thresholds with `--fail-under`.
- Evolve from repository evidence to execution evidence and runtime evidence.
- Keep AI optional and use it only to **analyze an already generated assessment result**.

## Usage

```bash
openforge assess .
openforge assess . --format json --output openforge-assessment.json
openforge assess . --fail-under 70
```

The legacy form without the subcommand (`openforge .`) remains supported and accepts the same options.

## Evidence layers

### L1 — Repository Evidence

The MVP evaluates repository artifacts and configuration, including documentation, governance, security policy, dependency automation, CI/test/lint references, release automation, Kubernetes packaging, probes, resource policy, network isolation, disruption protection and observability configuration.

### L2 — Execution Evidence

Opt-in with `--run-execution`. Trusted built-in probes verify that declared controls actually work: build, test and lint for Rust (`EXE-RUST-*`) and Go (`EXE-GO-*`) projects. Without the flag, execution findings are reported as `SKIP` and excluded from the score. See [Execution Evidence](execution-evidence.md). Further probes, such as Helm rendering, Kubernetes manifest validation, SBOM generation, vulnerability scanning and reproducibility checks, are not implemented yet.

### L3 — Runtime Evidence

Opt-in with `--runtime` (optionally `--kube-context` and `--namespace`). Read-only Kubernetes rules `RT-001`–`RT-036` cover workload availability, probes and resources, PDB and NetworkPolicy coverage, effective RBAC and Pod security risks, scheduling and resource pressure, autoscaling and rollout health, storage and CSI, certificate expiry, backup/restore and post-restore probes, observability, GitOps drift and deprecated APIs. Without the flag, runtime findings are reported as `SKIP` (`RT-000` stands in for the core node and workload checks) and excluded from the score. See [Kubernetes Runtime Assessment](runtime-assessment-ko.md) (Korean) for the rule list.

Repository maturity and runtime maturity should remain separate dimensions where mixing them would hide evidence boundaries.

## Maturity levels

| Score | Grade | Level |
| ---: | :---: | --- |
| 90-100 | A | L5 Optimizing |
| 80-89.9 | B | L4 Resilient |
| 70-79.9 | C | L3 Production |
| 55-69.9 | D/E | L2 Managed |
| 35-54.9 | E | L1 Repeatable |
| 0-34.9 | E | L0 Initial |

These levels are not certification. They describe the engineering evidence observed by a specific OpenForge ruleset version.

## Evidence-first principle

A declared artifact is weaker evidence than an executed or runtime-verified control. The rule model should evolve toward the following evidence strength:

```text
Declared < Configured < Executed < Runtime Verified
```

The objective is to discourage checklist gaming and make improvements verifiable.

## AI-assisted result analysis

AI is not required for OpenForge assessment.

```text
Repository / Runtime
        ↓
OpenForge Rust Scanner
        ↓
Evidence + Rule Engine
        ↓
Deterministic Score
        ↓
openforge-assessment.json
        ↓ optional
AI-assisted Result Analysis
```

AI may explain results, analyze impact, prioritize remediation, propose follow-up verification, review likely applicability/false-positive concerns, interpret trends, and suggest improvements to OpenForge rules.

AI must not change scores, change PASS/FAIL results, invent evidence, or generate a replacement maturity score.

A provider-neutral analysis prompt is available at [`../prompts/detailed-assessment.md`](../prompts/detailed-assessment.md).

A future optional provider interface can support flows such as:

```bash
openforge analyze openforge-assessment.json --provider openai
openforge analyze openforge-assessment.json --provider anthropic
openforge analyze openforge-assessment.json --provider gemini
openforge analyze openforge-assessment.json --provider ollama
```

Provider integration should remain optional. The default assessment must require no API key or network access.

## Project profiles and applicability

A single rule set cannot accurately require identical controls from every project archetype. Built-in `--profile` presets (`production`, `kubernetes-platform`, `repository`, `oss-library`) and `--policy` files with time-bounded waivers are implemented; see [Assessment Profiles](assessment-profiles.md) and [Assessment Policy](assessment-policy.md). Further profiles may include desktop application, web service, Kubernetes operator/controller, platform portal, infrastructure/IaC, and data/AI platform.

Profile-aware applicability and machine-readable waivers should be deterministic inputs to the rule engine rather than AI scoring decisions.

## Output formats

Current targets:

- terminal text
- JSON

Planned formats:

- SARIF
- Markdown
- HTML
- GitHub Job Summary

All formats must derive from the same assessment model.

## Non-goals

OpenForge Maturity Assessment is not intended to provide official certification, create simplistic project rankings, promote a specific vendor, rely on AI-generated scoring, or reward adding files solely to gain points.
