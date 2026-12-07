# ADR-0016: Agent Skill Registry는 참조 Catalog로 운영하고 MCP는 보류

- Status: Accepted
- Date: 2026-12-07
- Supersedes: —
- Superseded by: —

[English](0016-agent-skill-registry.md) | 한국어

## Context

OpenForge는 Repository-local Skill(`.agents/skills/<name>/SKILL.md`, `docs/agent-skills.md`), Maturity/Evidence Gate(`.agents/skill-evals/<skill>.json`), Plugin 도입 표준(`docs/plugin-supply-chain.md`)을 이미 정의합니다. 부족한 것은 재사용 가능한 Skill을 Portfolio 전반에서 발견, Versioning, 공유, 설치, 갱신, 폐기(Revoke)하는 통제된 방법입니다. `SKILL.md`를 Repository 간에 복사하면 Drift와 Provenance 손실이 생기며, `docs/agent-skills.md`는 Skill마다 편집 가능한 Canonical Copy를 정확히 하나만 두도록 이미 요구합니다. 외부 Marketplace는 OpenForge의 Maturity, Pinning, Evidence, Permission 규칙을 강제하지 못합니다.

현재 모든 Project Skill은 `draft`입니다(`docs/agent-skills-portfolio-audit-2026-09.md`: "project skills remain `draft` until ... issue #54 produces the machine-readable evidence"). 따라서 지금 Trusted로 인정할 Skill은 없습니다.

Issue #167은 Registry와 선택적 MCP Interface를 제안합니다. 이는 설계 제안이며 어떤 것도 배포하도록 승인하지 않습니다. 이 ADR은 Phase 0만 다룹니다.

## Decision

- **D1 Source of Truth.** Skill은 소유 Repository에서 Canonical로 유지합니다. OpenForge는 참조 Catalog만 보관하며 `SKILL.md` 본문을 복사하지 않습니다. 각 Entry는 Repository, Path, Immutable Commit SHA, `SKILL.md`와 Skill Directory Tree의 `sha256`(Install-ready 표시 전에 Phase 1에서 정렬된 상대 경로, 파일 바이트, 실행 비트를 포함하는 Canonical Tree Digest 규칙을 확정해야 함), Version, Maturity, Scope, Owner, Evidence 참조를 기록합니다. Discovery 입력은 `portfolio/agent-audit.json`의 Repository별 `agent_skills` Inventory를 재사용합니다. Catalog는 새로운 Versioned Portfolio Artifact가 되며 잠정적으로 `portfolio/skill-catalog.json`, Schema `openforge-skill-catalog/v1`로 명명합니다. 이름만 여기서 정하고 구현은 Phase 1에서 합니다.
- **D2 Trust Model.** `docs/plugin-supply-chain.md`(Immutable Pin, Digest, Revision+Digest 기준 Quarantine/Denylist, Fail-closed Offline Trusted Catalog)와 `docs/agent-skills.md`의 Maturity(`draft`, `verified`, `stable`, `deprecated`)를 재사용합니다. Entry가 Trusted/Install-ready이려면 모두 충족해야 합니다: Maturity가 `verified` 또는 `stable`; Pin된 Revision에서 Evidence File이 Schema상 유효; 다시 계산한 Digest 일치; 해당 Revision/Digest가 폐기되지 않음. `draft` Entry는 발견은 가능하지만 Install-ready가 될 수 없습니다. "Reusable Domain Skill" 주장은 기존 승격 규칙(`docs/agent-skills.md:36`: 둘 이상의 Repository가 본질적으로 같은 절차 사용)을 따라야 합니다. Star 수, 작성자 신원, Marketplace Listing은 Trust Signal이 아닙니다.
- **D3 Ownership.** 소유 Repository가 Implementation과 Evidence를 소유합니다. OpenForge는 `portfolio/capability-ownership.json`의 `portfolio-engineering-governance` Capability에 따라 Catalog, Governance, Validation을 소유합니다. 폐기는 양쪽 모두 요청할 수 있고, 소유 Repository Maintainer 또는 OpenForge Maintainer가 승인하며, OpenForge가 Catalog에 Revision+Digest 기준으로 기록합니다. 폐기는 기록 시점에 효력이 생기며, 복구에는 새 Revision과 새 Evidence가 필요합니다.
- **D4 Distribution (Phase 2).** Install, Update, Rollback은 Pin된 Content를 Digest 검증과 함께 Repository-local `.agents/skills/`로 복사합니다. Floating Ref(`main`, 범위 지정)와 암묵적 Auto-update, 가져온 Content의 실행은 허용하지 않습니다. Offline Snapshot을 지원하며 Entry 누락이나 Digest 불일치 시 Fail closed합니다.
- **D5 MCP: 보류.** 실제 Consumer 수요가 입증된 경우에만 Phase 3에서 다룹니다. 입증이란 이름이 명시된 Consumer와 Use Case가 Issue에 기록되고 OpenForge Maintainer가 수락한 상태를 말합니다. 채택하는 경우: Read-only Discovery(list, search, get metadata)를 Install/Execute 승인과 분리하고, Discovery는 Skill Content를 실행하지 않으며, 로컬/오프라인에는 stdio를 먼저 사용하고, Streamable HTTP는 구체적인 Shared-registry 요구가 있을 때만 사용하며, Side Effect가 있는 Tool은 `docs/agent-execution-security.md`의 Capability/Approval 규칙을 따릅니다.
- **D6 Change 분류.** 이 ADR과 Index 행은 Class A입니다(`docs/change-management.md:94`). Phase 1 Catalog/Validation은 Catalog가 정보 제공용인 동안에만 Class B(`:100`)입니다. 즉 Entry와 Validation 결과를 나열하되 다른 Repository나 Tool이 강제하는 Install-ready Flag를 게시하지 않아야 합니다. 어떤 Consumer든 Install-ready를 강제하는 순간 Class D(`:122`)이며 먼저 Change Package가 필요합니다. Phase 2 Distribution은 실행 가능한 Agent Instruction을 Trust Boundary를 넘어 다른 Repository에 기록하므로 Class D(`:122`)이며 구현 전에 수락된 Change Package가 필요합니다(`:128`). Phase 3 MCP도 Class D입니다. 분류는 예상이며 변경마다 확인합니다.

## Alternatives Considered

- Skill을 OpenForge 호스팅 Store로 복사: 단일 Canonical Copy 원칙에 어긋나고 Drift를 만들어 채택하지 않습니다.
- 외부 공개 Marketplace를 Source of Truth로 사용: Pinning, Evidence, Permission 정책을 강제할 수 없어 채택하지 않습니다.
- MCP Server를 먼저 구축: 입증된 Consumer가 없고 Discovery Semantics는 Catalog Schema가 먼저 정해야 하므로 채택하지 않습니다.
- Catalog 없이 Repository별 Skill만 유지(현재 상태 유지): Discovery와 Revocation 문제가 남아 채택하지 않습니다. 단 Phase 1에서 재사용 수요가 없으면 Fallback이 됩니다.

## Rationale

참조 Catalog는 유지해야 할 두 번째 Copy 없이 Discovery와 Revocation을 추가하고, 이미 존재하는 통제(Supply-chain Pinning, Maturity, Evidence Schema)를 재사용합니다. MCP를 보류하면 Consumer가 생기기 전에 Transport와 Authorization Surface를 확정하지 않아도 되며, Discovery를 Read-only로 유지하면 Listing이 Execution Path가 되는 것을 막습니다.

## Consequences

### Positive

- Skill당 Canonical Copy가 하나이며 Provenance는 Revision과 Digest에 묶입니다.
- Trust를 평판이 아닌 Script로 검증할 수 있습니다.
- Revocation은 Repository별 수색이 아니라 Catalog 기록이 됩니다.

### Negative / Trade-offs

- 현재 모든 Skill이 `draft`이므로 Phase 1 MVP는 Skill을 나열하지만 Evidence가 생기기 전까지 Install-ready로 표시하지 않습니다(Issue #54).
- 소유자가 Skill을 이동하면 Catalog Entry가 낡습니다. Phase 1 Validation이 해석 불가능한 Pin을 탐지해야 합니다.
- Phase 2는 작업 시작 전에 Change Package와 Security Review가 필요합니다.

## Affected Standards, Templates, Projects

- `docs/agent-skills.md`, `docs/plugin-supply-chain.md`, `docs/agent-execution-security.md`, `docs/change-management.md`
- `portfolio/agent-audit.json`(입력), `portfolio/capability-ownership.json`
- 향후: `portfolio/skill-catalog.json`, 해당 Schema, `templates/scripts/` 아래 Validation Script
- 후보 Owner: `dasomel/narwhal`(`.agents/skills/narwhal-verification`), `dasomel/nfs-quota-agent`(`.agents/skills/nfs-quota-verification`)

## Migration / Adoption

지금은 Migration이 없으며 Downstream Repository 변경도 없습니다. Phase 1 Acceptance Check(#167 기준과 대응):

1. Schema와 예시가 기존 Source-owned Skill을 내용 복제 없이 참조합니다.
2. 결정적 Validator가 형식 오류, Floating Ref, 폐기됨, Digest 불일치, Evidence 없는 Trusted Entry를 각각 Negative Test와 함께 거부합니다.
3. 실제 Skill 두 개 이상(위 후보)을 Revision에 묶인 Provenance와 함께 찾고, 조회하고, 가져올 수 있습니다. 유효한 Evidence가 없으면 `draft`로 표시하며 Install-ready가 아닙니다.
4. `draft` 이상의 Maturity는 Metadata만이 아니라 Fresh-session 및 Failure-path Evidence가 있을 때만 인정합니다.

Phase 2와 3은 별도의 Change Package를 가집니다. Phase 2 Negative Test(신뢰할 수 없거나 폐기된 Skill은 Trusted로 설치 불가)와 Phase 3의 Read-only Discovery 대 Install 분리 Test는 #167의 미완료 기준으로 남습니다.

## Evidence and References

- Issue/PR: dasomel/openforge#167 (관련: #54, #72, #3)
- Research/Reference: `docs/agent-skills-portfolio-audit-2026-09.md`
- Adoption Record: 없음 (Phase 0)
- Related ADRs: ADR-0004, ADR-0009, ADR-0010, ADR-0013, ADR-0015
