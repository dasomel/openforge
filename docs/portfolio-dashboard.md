# OpenForge OSS Portfolio Dashboard

> Generated from `portfolio/*.json`. Do not hand-edit measured or relationship state in this document.

## Portfolio pulse

- Projects: **14**
- Engineering metrics: **35**
- OpenForge standard maturity: **96.9%**
- Portfolio adoption: **61.6%**
- Adoption target: **70.0%**
- ADRs: **16**
- Active projects: **12**

## Development board

| Project | Role | Development | OpenForge adoption | Domains | Verified revision | Evidence (ci · security · runtime) |
|---|---|---|---:|---|---|---|
| [OpenForge](https://github.com/dasomel/openforge) | `portfolio-governance` | **active** | — | standards, governance, security, compliance, portfolio | — | — |
| [Narwhal](https://github.com/dasomel/narwhal) | `reference-implementation` | **active** | 81.8% | kubernetes, platform-engineering, gitops, ai-agent, portal, operations | [`ba8382f3099dffc40847f028303ad2e1ddaf2442`](https://github.com/dasomel/narwhal/commit/ba8382f3099dffc40847f028303ad2e1ddaf2442) · [run](https://github.com/dasomel/narwhal/actions/runs/50722300144) | ci: pass |
| [KubeMetal](https://github.com/dasomel/kubemetal) | `adopter` | **active** | 95.8% | kubernetes, local-ai, mlops, agent, remediation | [`44931433ea92ed9a92ea4a01d81d51d131d4a76a`](https://github.com/dasomel/kubemetal/commit/44931433ea92ed9a92ea4a01d81d51d131d4a76a) · [run](https://github.com/dasomel/kubemetal/actions/runs/41843998452) | ci: pass |
| [Beluga](https://github.com/dasomel/beluga) | `adopter` | **active** | — | kubernetes, data-platform, operations-agent, management, ui | [`9def2dd838ea03d7489d2785b021c2eace2b99b6`](https://github.com/dasomel/beluga/commit/9def2dd838ea03d7489d2785b021c2eace2b99b6) | ci: pass · security: pass · runtime: not-run |
| [kube-ready-box](https://github.com/dasomel/kube-ready-box) | `enforcement-provider` | **active** | 87.1% | kubernetes, runtime, sandbox, security, evidence | [`1b7c87bf48b9150f5ff7b5e655436b13984340b0`](https://github.com/dasomel/kube-ready-box/commit/1b7c87bf48b9150f5ff7b5e655436b13984340b0) · [run](https://github.com/dasomel/kube-ready-box/actions/runs/50329004321) | ci: pass |
| [nfs-quota-agent](https://github.com/dasomel/nfs-quota-agent) | `service-provider` | **active** | 81.8% | kubernetes, storage, quota, controller | — | — |
| [ldapium](https://github.com/dasomel/ldapium) | `service-provider` | **active** | 89.7% | identity, ldap, admin | [`0bfe765102f309d43bb22cded35b7d46ad368677`](https://github.com/dasomel/ldapium/commit/0bfe765102f309d43bb22cded35b7d46ad368677) · [run](https://github.com/dasomel/ldapium/actions/runs/41843989718) | ci: pass |
| [ClusterDeck](https://github.com/dasomel/clusterdeck) | `operations-client` | **active** | 82.4% | kubernetes, desktop, operations, ui | [`5f26e91306aff795537c8ad028bcb8891b0039c0`](https://github.com/dasomel/clusterdeck/commit/5f26e91306aff795537c8ad028bcb8891b0039c0) · [run](https://github.com/dasomel/clusterdeck/actions/runs/51201794231) | ci: pass |
| [eGovFrame Launcher](https://github.com/dasomel/egovframe-launcher) | `developer-tool` | **active** | — | developer-experience, egovframe | — | — |
| [Siqoq](https://github.com/dasomel/siqoq) | `experiment` | **active** | — | physical-ai, edge-ai, simulation, ai-agent | — | — |
| [CKA Lab](https://github.com/dasomel/cka-lab) | `lab` | **maintenance** | — | kubernetes, education, lab | — | — |
| [dasomel.github.io](https://github.com/dasomel/dasomel.github.io) | `presentation` | **active** | — | documentation, community, portfolio | — | — |
| [Kairos](https://github.com/dasomel/kairos) | `independent-adopter` | **maintenance** | — | automation | — | — |
| [OSS Agent Toolkit](https://github.com/dasomel/oss-agent-toolkit) | `developer-tool` | **active** | — | developer-experience, portfolio | — | — |

## Capability verification

| Project | Capability | Verification (unit · integration · runtime · security) |
|---|---|---|
| Beluga | `compliance-baseline` | unit pass · integration not-run · runtime not-applicable · security pass |
| Beluga | `stream-iceberg` | unit pass · integration not-run · runtime not-run · security not-run |
| Beluga | `policy-compiler-seam` | unit pass · integration not-run · runtime not-run · security not-run |
| Beluga | `policy-compiler` | unit pass · integration not-run · runtime not-run · security pass |
| kube-ready-box | `license-gate` | unit pass · runtime not-run · security not-run |
| kube-ready-box | `node-network` | unit pass · runtime not-run · security not-applicable |
| kube-ready-box | `node-observability` | unit pass · runtime not-run · security not-applicable |
| kube-ready-box | `node-readiness` | unit pass · runtime not-run · security not-applicable |
| kube-ready-box | `node-storage` | unit pass · runtime not-run · security not-applicable |
| kube-ready-box | `node-time` | unit pass · runtime not-run · security not-applicable |
| kube-ready-box | `rust-verifier` | unit pass · runtime not-run · security not-applicable |
| kube-ready-box | `workload-security` | unit pass · runtime not-run · security not-run |

## Adoption snapshot

| Project | Adoption |
|---|---:|
| KubeMetal | 95.8% |
| ldapium | 89.7% |
| kube-ready-box | 87.1% |
| ClusterDeck | 82.4% |
| Narwhal | 81.8% |
| nfs-quota-agent | 81.8% |

## Current milestones

| Milestone | Status | Progress |
|---|---|---|
| Portfolio Adoption M2 | **implementing** | 61.6% / 70.0% |
| Agent Execution Security Rollout | **implementing** | narwhal: design-adopted, kubemetal: design-adopted, beluga: design-adopted, kube-ready-box: design-adopted |
| OSS Portfolio Control Plane | **implementing** | openforge: implementing |

## Agent engineering audit

> Counts what the revision-bound audit can observe. A zero false-green count means no finding matched the detector's current rules at that revision; it is not proof that every validation path fails closed. A `—` means the control was not measured at that revision, which is different from measured and clean.

- Audited repositories: **9**
- Repositories with false-green findings: **7**
- False-green findings (total): **7**
- Canonical agent skills: **21**
- Evidence-backed mature skills: **12**
- Skill audit errors: **0**
- Swallowed-failure findings: **0** (measured in 9 of 9 repositories)
- Repositories with a local agent CI gate: **2** (measured in 9 of 9 repositories)

| Repository | Revision | False-green findings | Canonical skills | Evidence-backed verified+stable skills | Skill audit errors |
|---|---|---:|---:|---:|---:|
| dasomel/narwhal | `9b9972f` | 0 | 4 | 3 | 0 |
| dasomel/beluga | `eade250` | 1 | 2 | 2 | 0 |
| dasomel/kubemetal | `d8dba5b` | 1 | 1 | 1 | 0 |
| dasomel/clusterdeck | `2177022` | 1 | 1 | 1 | 0 |
| dasomel/ldapium | `f1cd468` | 1 | 1 | 1 | 0 |
| dasomel/nfs-quota-agent | `e1548b5` | 1 | 1 | 1 | 0 |
| dasomel/egovframe-launcher | `284d013` | 1 | 1 | 1 | 0 |
| dasomel/kube-ready-box | `3e7c428` | 0 | 9 | 1 | 0 |
| dasomel/siqoq | `6edac62` | 1 | 1 | 1 | 0 |

## Security readiness

> Normalized from `portfolio/security-readiness/*.json`; upstream tools (OpenSSF Scorecard, ...) remain the source of the checks. Not a compliance or certification claim. See [Security Readiness Evidence](security-readiness-evidence.md).

| Repository | Overall | pass · fail · partial · not-run · n/a | Scorecard | Source evidence |
|---|---|---|---|---|
| dasomel/clusterdeck | **fail** | 2 · 3 · 1 · 0 · 0 | 3.6/10 (2026-10-15, `2f25ed7`) | [record](../portfolio/security-readiness/clusterdeck.json) · [scorecard](../portfolio/security-readiness/scorecard/clusterdeck.json) |
| dasomel/kubemetal | **fail** | 2 · 2 · 2 · 0 · 0 | 3.5/10 (2026-10-15, `a7acdba`) | [record](../portfolio/security-readiness/kubemetal.json) · [scorecard](../portfolio/security-readiness/scorecard/kubemetal.json) |
| dasomel/narwhal | **fail** | 2 · 3 · 1 · 0 · 0 | 6.5/10 (2026-11-25, `acbd2bc`) | [record](../portfolio/security-readiness/narwhal.json) · [scorecard](../portfolio/security-readiness/scorecard/narwhal.json) |

## External contributions

> Public discussions by external (non-owner, non-bot) GitHub accounts, from `portfolio/external-contributions.json`. State is a snapshot as of 2026-11-01T23:15:01Z; re-check the thread for the current state. GitHub handles only. See [External Contributions](external-contributions.md).

- Threads: **7** from **7** contributors
- By state: closed 2 · merged 1 · open 4
- By type: bug-report 1 · design 1 · design-review 2 · docs 1 · proposal 1 · support-offer 1

| Thread | Contributors | Type | State | Summary |
|---|---|---|---|---|
| [dasomel/kube-ready-box#79](https://github.com/dasomel/kube-ready-box/issues/79) | [Evantage-WS](https://github.com/Evantage-WS) | `bug-report` | **closed** | 26.04 box dracut loop on VirtualBox, macOS 27, M4 — outcome: Reproduced and fixed: VirtualBox ARM64 boxes ship on an NVMe controller (kube-ready-box#80); reporter confirmed the login prompt |
| [dasomel/kubemetal#84](https://github.com/dasomel/kubemetal/issues/84) | [Lulzx](https://github.com/Lulzx) | `support-offer` | **open** | CuMetal maintainer offered support when issues are reported |
| [dasomel/narwhal#4](https://github.com/dasomel/narwhal/pull/4) | [iamroseyoung](https://github.com/iamroseyoung) | `docs` | **merged** | Staged verification guide (docs/evaluation) with stage-0 static validation |
| [dasomel/narwhal#73](https://github.com/dasomel/narwhal/issues/73) | [23A91A6183](https://github.com/23A91A6183), [Aliipou](https://github.com/Aliipou) | `proposal` | **open** | Agent identity / MCP tool authorization: PDP-PEP separation, spend-once grants, signed evidence log |
| [dasomel/narwhal#155](https://github.com/dasomel/narwhal/issues/155) | [ozereray](https://github.com/ozereray) | `design-review` | **open** | Tool authorization, approval and execution evidence reviewed from the contributor's own project perspective |
| [dasomel/narwhal#372](https://github.com/dasomel/narwhal/issues/372) | [ozereray](https://github.com/ozereray) | `design-review` | **open** | Roadmap issue for agent/MCP tool authorization, approval and execution evidence, reviewed from the contributor's own project perspective |
| [dasomel/openforge#128](https://github.com/dasomel/openforge/issues/128) | [saniya-malik](https://github.com/saniya-malik) | `design` | **closed** | Figma dashboard/infographic reference design for the portfolio control plane — outcome: Reflected in the live portfolio dashboard |

## Status publication workflow

```text
Project change merged
        ↓
project CI + required verification
        ↓
openforge-project-status/v1 payload
        ↓
PR to OpenForge portfolio registry
        ↓
portfolio validation + impact review
        ↓
merge = official portfolio state change
        ↓
dashboard / graph / infographic regeneration
```

See [Portfolio Governance](portfolio-governance.md), [Architecture Graph](portfolio-architecture.md), and [Impact Graph](portfolio-impact.md).
