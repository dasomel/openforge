# 포트폴리오 온톨로지

English: [ontology.md](ontology.md)

온톨로지는 OpenForge 포트폴리오 레지스트리에 공통된 의미를 부여합니다. 어떤 개념이 있는지, 각 필드가 어떤 값을 가질 수 있는지, 각 값이 무엇을 뜻하는지, 레지스트리 필드가 어떤 개념에 대응하는지를 정의합니다. `ontology/`에 자체 데이터, 스키마, 검증기를 갖춘 독립 영역으로 존재하며 CI에서 검증됩니다.

상태: Phase 1(어휘, 스키마 검증, 베이스라인)은 구현되었습니다. Phase 2-4는 로드맵이며 **아직 구현되지 않았습니다**(아래 참조). 추적: [#207](https://github.com/dasomel/openforge/issues/207).

## 목적과 경계

- 포트폴리오 수준의 의미에 대한 단일 진실 공급원은 OpenForge입니다. 온톨로지는 `portfolio/*.json`을 읽기만 하며 다시 쓰지 않습니다.
- 의미와 연결만 관리합니다. 하위 저장소는 자체 도메인 모델을 유지합니다. 예를 들어 kubemetal의 용어집 엔터티는 병합하지 않습니다.
- RDF/OWL, JSON-LD, 그래프 데이터베이스가 아니라 JSON과 JSON Schema를 사용합니다.
- Concept, Mapping, Relationship, 사람의 Certification 개념은 NVIDIA Auto Ontology에서 차용했습니다. Metric과 Lineage는 보류했습니다.

## 파일

| 경로 | 역할 |
|------|------|
| `ontology/concepts.json` | 정의, 연결, 매핑, 인증 상태를 가진 개념 목록 |
| `ontology/vocabularies/*.json` | 값 집합별 통제 어휘. 각 용어에 정의 포함 |
| `ontology/known-issues.json` | 현재 허용된 위반의 베이스라인 |
| `ontology/schemas/*.schema.json` | 세 가지 파일 종류의 공개 계약 |
| `ontology/scripts/validate_ontology.py` | 검증기(표준 라이브러리만 사용). 공용 도우미는 `ontology_common.py` |
| `tests/test_ontology.py` | 테스트. 기대값은 요구사항에서 손으로 도출 |

스크립트는 `templates/scripts/`를 import하지 않습니다. 레지스트리 파일은 개념 매핑에 선언된 경로로만, `--source-root`(기본값: 저장소 루트) 기준으로 읽습니다.

## 모델

| 개념 | 의미 | 대응하는 레지스트리 데이터 |
|------|------|--------------------------|
| Project | 포트폴리오의 저장소 | `projects.json` `id`, `repository` |
| Capability | 소유자가 하나인 프로젝트 간 능력 | `capability-ownership.json` |
| CapabilityAvailability | `peer`, `unavailable`, `not-applicable`. 관계 유형이 아님 | beluga `status.proposed_relationships[].type` |
| Domain | 자유 형식 주제 태그 | `projects.json` `domains[]` |
| Role | 프로젝트가 맡는 역할 | `projects.json` `role` |
| PortfolioArchetype | 포트폴리오 분류 | `projects.json` `archetype` |
| DesignArchetype | DESIGN.md의 제품 UI 아키타입 | `templates/portfolio.example.yml` `archetype`, `audit-portfolio.py`의 `VALID_ARCHETYPES` |
| Category | 주제 영역 그룹 | `projects.json` `category` |
| Relationship | 유형이 있는 방향성 간선 | `relationships.json` `relationships[]` |
| RelationshipType | 간선의 종류 | `relationships.json` `relationship_types` |
| Standard | 이름이 있는 OpenForge 표준 | `projects.json` `status`의 capability `standard` |
| Decision | ADR. id는 `<project>:ADR-<NNNN>` | `docs/adr/`, `relationships.json` `standards[]` |
| SecuritySignal | 보안 준비도 증거의 한 범주 | `portfolio/security-readiness/*.json` |
| SecurityFinding | 신호 안의 관찰 항목 | 동일 |
| LegacyEvidence | 목록화된 기존 증거 | `legacy-evidence-catalog.json` |
| ExternalContribution | 기록된 외부 기여 | `external-contributions.json` |
| Milestone | 포트폴리오 마일스톤 | `milestones.json` |
| MilestoneStatus | 마일스톤별, 프로젝트별 생애주기 상태 | `milestones.json` |
| ProjectStatus | 프로젝트의 개발 상태 | `projects.json` `development_status` |
| Maintainer | 프로젝트 유지보수 책임자 | `maintenance.json` |

`archetype`은 서로 다른 두 개념인 PortfolioArchetype과 DesignArchetype을 가리킵니다(D4). 같은 것이 아니므로 대부분의 프로젝트에서 값이 다릅니다.

## 매핑

매핑은 `{source, path, meaning}`이며, 선택 필드를 더하면 검사가 됩니다.

- `vocabulary`: 찾은 모든 값은 해당 어휘의 용어여야 합니다.
- `references`: `project` 값은 `projects.json`에 존재해야 하고, `decision` 값(`adr-NNNN-slug`)은 `<source>:ADR-NNNN`으로 해석됩니다.
- `parity`: 레지스트리의 값 집합과 어휘가 양방향으로 같아야 합니다.
- `kind`: `json`(기본, JSONPath 유사 부분집합: `name`, `[*]`, `*`, `{keys}`), `yaml-key`(단순 `key: value` 줄 파싱), `python-set`(모듈 변수에 대입된 리터럴 집합), `adr-dir`.

## 인증

모든 개념과 용어는 `certification: {status, by, date, note}`를 가집니다. 모두 `proposed`와 `by: null`로 시작합니다. 유지보수자만 검토된 풀 리퀘스트에서 `certified`로 바꿀 수 있으며, AI 작업은 어떤 것도 certified로 표시하지 않습니다. 검증기는 상태별 개수를 보고하고 `proposed`로는 실패하지 않습니다. 다만 `by`와 `date` 없는 `certified`는 실패합니다. 여기서 인증은 소프트웨어 검증이 아니라 의미 검토를 뜻합니다.

## 용어 추가 방법

1. 값이 실제로 존재하는지 확인합니다. 레지스트리 파일에 있거나, 같은 풀 리퀘스트에서 레지스트리를 변경해야 합니다.
2. `ontology/vocabularies/<어휘>.json`에 프로젝트가 실제로 쓰는 방식에 근거한 `definition`, `certification.status: "proposed"`, `by: null`로 용어를 추가합니다. 동의어, `broader`, `related` 연결은 온톨로지 안의 제안일 뿐이므로 이에 맞춰 레지스트리 값을 고치지 않습니다.
3. 관계 유형이면 `usage`도 지정합니다. `relationships.json`이 쓰면 `active`, 아니면 `reserved`입니다.
4. `python3 ontology/scripts/validate_ontology.py`와 `python3 -m unittest discover -s tests`를 실행합니다.

어휘에 없는 새 레지스트리 값은 CI에서 `unknown-term`으로 실패합니다. 집합이 같아야 하는 어휘(관계 유형, 마일스톤 상태, 프로젝트 상태, 디자인 아키타입)는 어느 쪽으로든 어긋나면 실패합니다.

## 베이스라인 정책

`ontology/known-issues.json`은 당분간 허용하는 현재 위반 목록입니다. 각 항목은 `id`(`rule:subject`와 동일), `rule`, `subject`, `owner`, `reason`, `review_by`, 선택 `tracking` 링크를 가집니다.

- CI는 새 위반, **stale** 항목(더 이상 재현되지 않음), **expired** 항목(`review_by`가 오늘 이전)에서 실패합니다. stale과 expired는 따로 보고합니다.
- `review_by`까지 14일 이내인 항목은 경고만 냅니다.
- `--today YYYY-MM-DD`로 시스템 날짜를 대체해 결과를 재현할 수 있습니다.
- 위반을 고치면 같은 풀 리퀘스트에서 항목을 삭제합니다. `review_by` 연장에는 사유가 필요합니다.

현재 베이스라인(5개 항목, owner `dasomel`, `review_by` 2027-03-04): `vocabulary-leak` 3개(beluga가 `peer`, `unavailable`, `not-applicable`을 관계 유형으로 사용)와 `ownership-contradiction` 2개(beluga가 kubemetal과 nfs-quota-agent의 capability 소비자로 등록되어 있으나 해당 프로젝트에 `unavailable`, `not-applicable`을 선언).

## 분리 기준

다음 중 하나라도 해당하면 `ontology/`를 별도 저장소로 옮깁니다. OpenForge 밖의 프로젝트가 사용한다, 다른 조직이나 유지보수자가 재사용한다, OpenForge와 독립된 릴리스 주기가 필요하다, API/SDK/MCP 서버가 필요하다. 이동은 디렉터리 이동과 `--source-root`뿐이며, `tests/test_ontology.py`는 이미 `ontology/`만 복사한 곳에서 검증기를 실행합니다.

## 결정

| ID | 결정 | 이유 | 비용 | 탈출구 |
|----|------|------|------|--------|
| D1 | portfolio 스크립트를 import하지 않는 별도 `ontology/` 영역 | 분리 가능, 독립된 의미 체계 | 작은 도우미 중복(예: `ADR_FILENAME`) | 기준 충족 시 분리 |
| D2 | JSON + JSON Schema 2020-12, RDF/OWL/JSON-LD 미사용 | `schemas/`와 일치, RDF 소비자 없음 | 표준 추론 불가 | 소비자가 생기면 Phase 4에서 JSON-LD 내보내기 |
| D3 | 레지스트리 값을 고치지 않고 동의어와 broader 연결만 기록 | 대시보드와 하위 계약 안정 유지 | 중복 도메인이 데이터에 남음 | 인증 후 별도 PR에서 도메인 병합 |
| D4 | `archetype`은 두 개념: PortfolioArchetype, DesignArchetype | 이름만 같은 서로 다른 개념 | 없음 | 필드 이름 변경은 Change Package로만 |
| D5' | `MilestoneProjectStatus` 어휘(`milestone-project-status`) = `allowed_statuses` + `design-adopted`. 레지스트리 변경 없음(D5 대체) | `allowed_statuses`는 `development_status`와 `status.schema.json`도 제어 | 어휘 하나 추가 | 나중에 용어 폐기 |
| D6 | capability availability는 관계 유형이 아닌 별도 어휘 | beluga를 건드리지 않고 범주 오류 교정 | beluga의 leak은 베이스라인에 남음 | beluga가 해당 용어를 availability 필드로 이동 |
| D7 | `review_by` 만료가 있는 known-issue 베이스라인 | 기존 부채는 CI를 막지 않고 새 부채는 잡음 | 주기적 검토 필요 | `review_by` 단축 |
| D8 | 역방향 간선은 저장하지 않고 도출(Phase 2) | 역방향 수동 관리 제거 | 없음 | 없음 |
| D9 | Decision id `<project>:ADR-<NNNN>` | 번호 변경 없이 저장소 간 충돌 해결 | 없음 | 없음 |
| D10 | 인증은 사람만 수행, `proposed`는 CI를 실패시키지 않음 | 막지 않으면서 검토 단계 확보 | 인증이 뒤처질 수 있음 | 없음 |
| D11 | 검증기는 표준 라이브러리만 사용 | CI 작업이 아무것도 설치하지 않음, 분리 시 의존성 불필요 | JSON Schema 부분집합을 직접 구현 | CI에 의존성 설치 단계가 생기면 `jsonschema`로 전환 |
| D12 | 검증기가 JSON Schema 부분집합을 해석하므로 스키마가 곧 검사(D11 보완) | 스키마와 검증기가 어긋날 수 없음. 해석기가 무시하는 키워드는 테스트가 실패시킴 | 부분집합만 지원 | 나중에 전체 라이브러리 사용 |
| D13 | 매핑이 검사를 주도(`vocabulary`, `references`, `parity`, `kind`), 어휘에 `extends`와 `usage` 추가 | 검증 대상에 대한 단일 선언 | 매핑 문법 학습 | 없음 |
| D14 | `capability-ownership.json`의 `policy.allowed_relationships`는 매핑만 하고 검증하지 않음 | 관계, availability, 소유 용어가 섞여 있음 | 목록 하나는 미검증 | ownership-role 어휘 추가 |
| D15 | 베이스라인 키는 `rule:subject`, 항목 `id`는 이와 같아야 함. 검증기가 도출한 위반만 베이스라인에 포함 | 순서 변경에 안정적. ownership-edge gap은 Phase 2 | subject를 정규형으로 유지해야 함 | 없음 |

## 로드맵 (아직 구현되지 않음)

- **Phase 2: 유형 있는 관계 그래프.** 관계 의미(방향, 역방향, 대칭, 전이, `propagates_impact`), `check_graph.py`, ownership과 관계 간 gap 검사, `--min-impact`를 포함한 `--impact <project>`, 간선이 없는 owner-consumer 쌍의 베이스라인 항목. 관계 용어는 이미 `usage: active|reserved`를 가집니다.
- **Phase 3: 증거와 계보.** 구체적인 질문이 정해질 때만 시작합니다.
- **Phase 4: AI/MCP 의미 질의.** 소비자가 생길 때만 시작합니다.
