# OSS 포트폴리오 Governance

[English](portfolio-governance.md)

OpenForge는 여러 OSS의 Engineering State를 **검토 가능하고 Evidence 기반인 Portfolio Control Plane**으로 관리합니다. 각 Repository는 자기 구현의 Source of Truth를 유지하고, OpenForge는 검증된 상태 변경 PR이 merge된 뒤 **공식 Cross-project Portfolio State**를 기록합니다.

## Source of Truth

```text
portfolio/projects.json       Project Registry / 현재 개발 상태
portfolio/relationships.json Cross-project Relationship / Impact Edge
portfolio/milestones.json     Portfolio Milestone / Lifecycle State
portfolio/status.schema.json  Downstream Status Publication Contract
```

Dashboard, Mermaid Graph, Infographic는 Presentation View이며 별도의 Source of Truth가 되어서는 안 됩니다.

## 상태 소유권

```text
개별 OSS Repository
  구현 + Test + Runtime/Security Evidence 소유
             │
             │ 검증된 완료/변경
             ▼
openforge-project-status/v1
             │
             │ Pull Request
             ▼
OpenForge
  Project Identity / State Transition /
  Evidence / Cross-project Impact 검증
             │
             │ Merge
             ▼
공식 Portfolio State
             │
             ├─ Dashboard
             ├─ Dependency / Impact Graph
             ├─ Infographic / Site Data
             └─ Downstream Impact Review
```

Downstream Repository에서 코드가 merge됐다는 사실만으로 Feature Complete라고 판단하지 않습니다. 해당 Capability에 필요한 Evidence Class가 통과한 뒤 Status를 게시해야 합니다.

## Lifecycle

기본 상태:

`planned → designing → implementing → verifying → implemented → adopted`

추가 상태:

- `maintenance` — 신규 기능 개발보다는 유지보수 중심
- `blocked` — 검증된 Blocker로 진행 중단
- `deprecated` — History를 유지하지만 더 이상 권장하지 않음

`implemented`는 해당 Repository Boundary에서 구현/검증이 완료되었다는 의미이고, `adopted`는 공통 OpenForge Standard/Capability가 Portfolio 차원의 Adoption Claim을 할 수 있을 정도로 통합된 상태를 의미합니다.

## Status Publication Contract

각 OSS는 검증이 끝나면 `openforge-project-status/v1` Payload를 생성합니다.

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

실제보다 높은 Evidence Class를 표시해서 Portfolio 상태를 Green으로 만들면 안 됩니다.

Evidence는 Revision에 귀속됩니다. `templates/scripts/apply-portfolio-status.py`는 Payload의 `revision`이 Registry에 기록된 이전 `status.revision`과 다를 경우, 이전 Status에는 있었지만 새 Payload에 없는 `security`/`runtime` Evidence와 Capability를 `not-run`으로 명시적으로 낮춥니다 — 조용히 삭제(#106/#108)하거나 이전 Revision의 값을 그대로 이어받지(#107) 않습니다. 같은 Revision을 다시 게시하는 경우에는 이 강등 로직이 적용되지 않고 Payload 값이 그대로 반영됩니다. `.github/workflows/publish-project-status.yml`은 이 값을 신선하게 검증했을 때만 채우도록 선택적 `security_evidence`/`runtime_evidence` Input을 제공하며, 비워두면 Payload에서 생략되어 Revision이 바뀔 때 위 강등 로직의 대상이 됩니다. `evidence.issue`/`evidence.pull_request`는 Revision에 귀속되지 않는 추적 링크이므로 Payload에 키가 없으면 이전 값을 유지하고(#203), Payload가 값을 명시하면(`null` 포함, 의도적 unlink) 그 값이 우선합니다.

## Status PR 정책

권장 제목:

```text
chore(portfolio): update <project> development status
```

PR에는 다음을 포함합니다.

1. Project / Revision
2. Lifecycle Transition
3. 변경된 Capability / Standard
4. Issue / PR / Commit Evidence
5. CI / Security / Runtime Verification Class
6. 필요한 경우 Relationship 변경
7. 예상 Cross-project Impact

**Status PR merge가 공식 Portfolio State Transition입니다.**

## 자동화 모델

Downstream Repository는 Release, Milestone, 명시적인 Verification Workflow 성공 이후 Status Publication을 자동화할 수 있습니다.

Cross-repository PR 생성에는 `dasomel/openforge`에 Branch/PR을 생성하는 데 필요한 최소 권한만 가진 GitHub App 또는 Fine-grained Credential을 사용해야 합니다. Broad Owner/Maintainer Token을 배포하지 않습니다.

```text
Repository CI가 Capability 검증
        ↓
Status Publisher가 OpenForge PR 제안
        ↓
OpenForge CI가 Registry / Contract 검증
        ↓
Maintainer 또는 허용된 Automation이 Merge
```

Downstream Workflow가 OpenForge `main`을 직접 수정하지 않습니다.

`publish-project-status.yml`과 `refresh-agent-audit.yml`은 프로젝트별(또는 Audit Refresh별)로 열린 자동화 PR을 하나로 유지합니다. 이후 실행은 가장 최신 PR을 Fast-forward Commit과 새 본문으로 갱신하고, 열린 PR이 없거나 Branch에 Bot이 만들지 않은 Commit이 있으면 새 PR을 엽니다. 따라서 누군가 "Update branch"를 누르거나 Commit을 추가하면 다음 실행은 새 PR을 엽니다. 제안은 `main`에서 다시 만들기 때문에 이전 제안의 병합되지 않은 내용은 이어받지 않으며, 더 오래된 실행은 열린 PR에 더 새로운 실행이 남긴 Commit을 덮어쓰지 않습니다(PR 본문만 바꾼 실행이나 PR이 이미 닫히거나 병합된 실행은 기억하지 않습니다). Force-push, PR 자동 종료(기존 중복 PR은 열린 채로 남음), Branch 삭제는 하지 않습니다.

`publish-project-status.yml`은 `OPENFORGE_STATUS_TOKEN`을 third-party 빌드 코드와 분리합니다(#203). Third-party 코드를 실행하지 않는 `resolve` 작업이 먼저 호출자를 확인하고 OpenForge Commit(`main`의 Head)과 Artifact 이름을 정합니다. `cargo`를 실행하는 `build` 작업에는 Token과 Actions Cache 접근 권한이 없어(`cache-mode: none`, 호출자의 다른 Workflow가 복원하는 Cache를 오염시킬 수 없음), 1일 보관 Artifact의 내용(Patch와 상태 보고서)만 넘깁니다. `publish` 작업은 `cargo`를 실행하지 않고, Checkout 전에 Artifact를 내려받고, `resolve`가 정한 Commit을 Checkout하며, `portfolio/projects.json`, `portfolio/dashboard.json`, 생성되는 `docs/portfolio-*.md` 3개, `wiki/`에 대한 Patch만(실행 권한이 없는 일반 파일. `wiki/` 아래는 ASCII 영문자·숫자·`-`로 된 이름의 `.md` 페이지만 허용하며 `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `SKILL.md`는 제외) 받아들이고, Token은 마지막 Step에만 전달합니다. 게시 스크립트는 재사용 Workflow 자체의 Commit(`job.workflow_sha`)에서 가져오므로 호출자의 pin이 Token을 받는 코드를 고정하며, 이 값이 전체 Commit SHA가 아니면 작업이 실패합니다. PR 본문 머리말은 Workflow Input으로 만들고, Artifact에서 온 상태 보고서는 `@` 멘션과 Issue 참조를 끊으며, 본문이 60000바이트를 넘으면 실행이 실패합니다. Artifact 내용은 여전히 권한 없는 코드가 만든 것이므로 병합 전에 상태 PR을 검토해야 합니다.

## Evidence Class

- Unit / Stub / Mock
- Integration
- 실제 Runtime / Cluster / Device / Filesystem
- Static Analysis / Lint
- Security / Policy
- Build / Package

낮은 Evidence Class가 높은 Runtime Property를 증명한다고 표현하지 않습니다.

### Status Claim 링크

각 Status Claim은 검증 가능한 GitHub Evidence에 연결되며, `generate-portfolio.py`가 이 매핑을 검증합니다.

| Claim | 링크 | 출처 |
| --- | --- | --- |
| 검증된 Revision | Commit URL | `status.revision`을 `status.evidence.commit`에 연결해 렌더링 |
| ci / security / runtime 결과 | Actions Run URL | `status.evidence.workflow` |

- `evidence.commit`은 7-40자 16진수 SHA여야 합니다 (오류).
- `evidence.workflow`가 있으면 `https://github.com/<owner>/<repo>/actions/runs/<id>` URL이어야 하고 `<owner>/<repo>`가 프로젝트 `repository`와 (대소문자 무시) 같아야 합니다. 다른 저장소의 Run은 이 프로젝트의 Evidence가 아닙니다 (오류). `--validate-status` Payload에도 같은 규칙이 적용됩니다.
- `ci`, `security`, `runtime`이 pass인데 `evidence.workflow`가 없으면 `WARNING:` 줄(GitHub Actions에서는 `::warning::` Annotation)을 출력하지만 검증은 실패하지 않습니다. 데이터는 Downstream 소유이며 모든 프로젝트가 Run 링크를 게시하는 것은 아니기 때문입니다. 모두 게시하면 오류로 승격합니다.
- 대시보드는 Commit 링크 옆에 `[run](...)`으로 Run을 표시합니다.

## Relationship / Impact Model

주요 Relationship Type:

- `standardizes`
- `reference-implementation`
- `implements`
- `depends-on`
- `consumes`
- `provides`
- `shared-contract`
- `security-impact`
- `control-surface`

각 Edge에는 `high`, `medium`, `low` Impact를 기록합니다. 이는 품질 점수가 아니라 Change Review Priority입니다.

## Relationship Status

각 Edge는 `portfolio/relationships.json`의 `relationship_statuses` 어휘로 실제 존재 여부를 기록합니다.

- `implemented`: Repository에 통합/채택이 존재합니다. `evidence`(산출물로 연결되는 `https://` 링크)가 필수입니다.
- `tested`: 구현되었고 테스트 또는 CI 실행으로 검증됩니다. 해당 테스트/실행을 가리키는 `evidence`가 필수입니다.
- `proposed`: 의도했거나 아직 검증되지 않은 관계입니다. `evidence`를 둘 수 없으며 구현된 것으로 해석하면 안 됩니다.
- `absent`: 존재하지 않음을 명시적으로 기록합니다. `evidence`를 둘 수 없습니다.

모든 Edge에 `status`가 필수이며 `generate-portfolio.py --validate-only`는 누락/미지원 Status와 Evidence 규칙 위반을 거부합니다. 모든 Consumer가 이 Repository에 있고 함께 갱신되므로 Schema는 `openforge-relationships/v1`을 유지합니다. Rust Ontology Crate는 Edge를 느슨하게 읽으며 새 필드를 무시합니다.

## Change Impact

```text
ADR-0013 / Agent Execution Security
        │
        ├─ HIGH → Narwhal
        ├─ HIGH → KubeMetal
        ├─ MED  → Beluga
        └─ MED  → kube-ready-box
```

OpenForge는 Blast Radius를 식별하지만 Downstream Implementation Complete를 자동 판정하지 않습니다. 각 Repository가 구현/검증 후 다시 Status PR을 게시합니다.

## 스키마 및 어휘 레퍼런스

통제 어휘마다 Source of Truth는 하나이며, 이 표는 값과 의미를 정의한 섹션([Lifecycle](#lifecycle), [Evidence Class](#evidence-class), [Relationship / Impact Model](#relationship--impact-model), [Relationship Status](#relationship-status), [Evidence 최신성(Freshness)](#evidence-최신성freshness))을 연결합니다. `tests/test_portfolio_vocabulary_docs.py`가 원본에서 값을 읽어, 이 문서의 어느 언어 판이든 값이 빠지면 실패합니다.

| 어휘 | 값 | 정의 위치 |
| --- | --- | --- |
| `development.status`, 프로젝트 `development_status` | `planned`, `designing`, `implementing`, `verifying`, `implemented`, `adopted`, `active`, `maintenance`, `blocked`, `deprecated` | `portfolio/status.schema.json`, `portfolio/milestones.json` `allowed_statuses` |
| `capabilities.*.status` | `planned`, `designing`, `implementing`, `verifying`, `implemented`, `adopted`, `blocked`, `deprecated` | `portfolio/status.schema.json` |
| `evidence.ci` | `pass`, `fail`, `partial`, `not-run` | `portfolio/status.schema.json` |
| `evidence.security`, `evidence.runtime`, `capabilities.*.verification.*` | `pass`, `fail`, `partial`, `not-run`, `not-applicable` | `portfolio/status.schema.json` |
| `capabilities.*.verification` 키 | `unit`, `integration`, `runtime`, `security` | `VERIFICATION_FIELDS` in `templates/scripts/generate-portfolio.py` |
| `relationship_types` | `standardizes`, `reference-implementation`, `implements`, `depends-on`, `consumes`, `provides`, `shared-contract`, `security-impact`, `control-surface` | `portfolio/relationships.json` |
| `relationship_statuses` | `implemented`, `tested`, `proposed`, `absent` | `portfolio/relationships.json` |
| impact | `high`, `medium`, `low` | `ALLOWED_IMPACT` in `templates/scripts/generate-portfolio.py` |
| freshness level | `stale`, `expiring`, `invalid` | `stale_evidence()` in `templates/scripts/generate-portfolio.py` |

`active`는 스키마와 registry가 허용하는 프로젝트 수준 개발 상태이며 capability status가 아닙니다. 최신 관측은 freshness finding을 만들지 않으므로 `fresh`는 generator가 내보내는 level이 아닙니다. 전체 기계 판독 계약은 `portfolio/status.schema.json`입니다.

## Dashboard Tooling

```bash
python3 templates/scripts/generate-portfolio.py
python3 templates/scripts/generate-portfolio.py --validate-only
python3 templates/scripts/generate-portfolio.py --check
python3 templates/scripts/generate-portfolio.py --validate-status <payload.json>
python3 templates/scripts/apply-portfolio-status.py <payload.json> --report <report.md>
```

`--report <path>`는 Revision 변화, Dimension별 Evidence 변경, `not-run`으로 강등된 Evidence/Capability, 그리고 새 Revision에서 이전 값과 동일하게 반복된 Claim(리뷰어 재검증 필요, #107 신호)을 담은 Markdown 변경 보고서를 생성합니다. `.github/workflows/publish-project-status.yml`과 `templates/workflows/publish-openforge-status.yml` 모두 이 보고서를 생성해 `gh pr create --body-file`의 PR 본문에 포함시킵니다.

`templates/workflows/publish-openforge-status.yml`은 각 OSS가 자기 Status를 OpenForge PR로 게시하기 위한 재사용 가능한 Workflow Baseline입니다.

## Downstream Consumer

`portfolio/dashboard.json`은 이 Repository 외부에서 소비됩니다. `dasomel.github.io`는 `.github/workflows/sync-openforge-portfolio.yml`을 통해 이 파일을 주기적으로 fetch하고 `version`과 비어있지 않은 `projects[]`를 검증한 뒤 공개 `/oss` Portfolio Page에 렌더링합니다. 따라서 `version: openforge-dashboard/v1`과 `projects[]` 구조는 내부 표현이 아니라 이 Consumer와의 Compatibility Contract이며, `version`을 변경하려면 Consumer 측의 Migration을 함께 조율해야 합니다.

`portfolio/agent-audit.json`(Repository별 False-green Finding, Deterministic Control, Agent Skill Maturity 감사 결과)은 `dashboard.json`의 다섯 번째 입력이며, `render_dashboard_json`/`build_agent_audit_view`가 이를 최상위 `agent_audit` 키로 추가(Additive)합니다. `version`은 변경하지 않습니다 — Consumer는 Payload를 구조적으로 파싱하고 알 수 없는 최상위 키는 무시하므로, 키 추가는 하위 호환이지만 `version` 변경은 그렇지 않습니다. `agent_audit.repositories[]`는 체크인된 감사 파일의 순서(이미 우선순위로 정렬됨)를 그대로 따릅니다. `swallowed_failure_count`와 `local_agent_ci_gate` 두 필드는 아직 감사 매트릭스에 반영되는 중이라 현재 일부 또는 전체 Repository 레코드에 없을 수 있습니다 — Dashboard는 이 부재를 `0`/`false`가 아니라 `null`로 렌더링합니다. `0`은 "측정했고 없음"을 의미하지만 실제 의미는 "이 Revision에서 아직 측정하지 않음"이기 때문입니다. 대응하는 `agent_audit.summary` 필드(`swallowed_failure_findings`, `repositories_with_local_ci_gate`)는 실제로 해당 키를 가진 Repository만 합산하며, 아무 Repository도 갖고 있지 않으면 그 자체가 `null`입니다. `swallowed_failure_findings_measured_repositories`와 `local_ci_gate_measured_repositories`는 몇 개의 Repository가 합산에 기여했는지 보고하여, 부분 측정과 전체 측정을 구분할 수 있게 합니다. `portfolio/agent-audit.json`은 나머지 네 입력과 동일하게 필수 입력이며, 누락되거나 파싱 불가능하면 빈 `agent_audit` 블록을 만드는 대신 생성기가 크게 실패합니다.

## Evidence 최신성(Freshness)

갱신되지 않는 Evidence는 조용히 오래된 Claim이 됩니다. `generate-portfolio.py --check-freshness`는 관측 시각 필드의 경과 일수를 고정된 정책에 따라 보고합니다.

| Evidence | 필드 | 출처 |
| --- | --- | --- |
| Project Status | `status.updated_at` (날짜) | `portfolio/projects.json` |
| Security Readiness | `observed_at` (UTC datetime, UTC 날짜로 비교) | `portfolio/security-readiness/*.json` |

과거 기록(`portfolio/legacy-evidence-catalog.json`의 `evidence_date`)과 Registry 수준 `updated_at`은 현재 Claim이 아니라 과거 또는 파일 자체를 설명하므로 의도적으로 검사하지 않습니다. `status` 블록이 없는 Project는 검사할 Evidence가 없습니다.

- **Stale**: `STALE_AFTER_DAYS`(90일, 1분기)보다 오래됨. 다른 곳에 문서화된 갱신 주기가 없으므로 정책적 선택이며, 날짜를 고치지 말고 상수(D-주석 포함)를 변경합니다.
- **Expiring**: Stale까지 `FRESHNESS_WARN_DAYS`(14일) 이내. Ontology Baseline의 14일 만료 경고와 동일합니다.
- **Invalid**: 누락, 파싱 불가, 시간대 없는 datetime, 미래 날짜. Stale과 동일하게 취급하며(Crash가 아닌 Finding) 처리합니다.

Exit Code: `0` 최신, `3` Expiring만 존재, `1` Stale 또는 Invalid 존재. `--today YYYY-MM-DD`로 날짜를 주입해 재현 가능하게 실행하고, `--warn-only`는 Finding을 보고(GitHub Actions에서는 `::warning::`)하되 Invalid 관측이 없으면 `0`으로 종료합니다(Invalid 날짜는 시간 경과가 아닌 레지스트리 결함이므로 이 경우에도 `1`). `--check-freshness`는 `--check`, `--validate-only`와 함께 쓸 수 없습니다. `--validate-only`와 `--check`는 시계를 읽지 않습니다.

적용: `.github/workflows/ci.yml`은 `--warn-only`로 실행하여 시간 경과가 무관한 Pull Request를 실패시키지 않게 합니다. `.github/workflows/portfolio-freshness.yml`은 `contents: read` 권한만으로 매주(월요일 03:23 UTC) 및 수동 실행 시 엄격 모드로 검사하며, Stale 또는 Invalid 관측이 있으면 해당 실행이 실패합니다. Owner 승인이 필요한 후속 과제: 실패 시 Issue/PR 생성은 쓰기 권한이 필요하므로 여기서는 부여하지 않습니다.
