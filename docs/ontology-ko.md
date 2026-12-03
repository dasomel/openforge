# 포트폴리오 온톨로지

English: [ontology.md](ontology.md)

온톨로지는 OpenForge 포트폴리오 레지스트리에 공통된 의미를 부여합니다. 어떤 개념이 있는지, 각 필드가 어떤 값을 가질 수 있는지, 각 값이 무엇을 뜻하는지, 레지스트리 필드가 어떤 개념에 대응하는지를 정의합니다. `ontology/`에 자체 데이터, 스키마, 검증기를 갖춘 독립 영역으로 존재하며 CI에서 검증됩니다.

상태: Phase 1(어휘, 스키마 검증, 베이스라인)과 Phase 2(관계 의미, 그래프 검사, 영향 질의)는 구현되었습니다. Phase 3-4는 로드맵이며 **아직 구현되지 않았습니다**(아래 참조). 추적: [#207](https://github.com/dasomel/openforge/issues/207).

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
| `ontology/relations.json` | 관계 유형별 의미(방향, 역방향, 영향) |
| `ontology/known-issues.json` | 현재 허용된 위반의 베이스라인 |
| `ontology/schemas/*.schema.json` | 네 가지 파일 종류의 공개 계약 |
| `ontology/scripts/validate_ontology.py` | 검증기(표준 라이브러리만 사용). 공용 도우미는 `ontology_common.py` |
| `ontology/scripts/check_graph.py` | 그래프 검사와 `--impact` 질의(표준 라이브러리만 사용) |
| `tests/test_ontology.py`, `tests/test_ontology_graph.py` | 테스트. 기대값은 요구사항에서 손으로 도출 |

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

## 관계 의미

`ontology/relations.json`(스키마 `relations.schema.json`)은 각 관계 유형의 의미를 정의합니다. `relationship-type` 어휘의 용어와 정확히 같은 목록이어야 하며 `usage`도 같아야 합니다. 어긋나면 `relations-parity`로 실패합니다. 모든 항목은 `proposed`이고, 끝점은 항상 Project입니다.

| 유형 | 방향(source에서 target) | 역방향 | 영향이 닿는 쪽 | 대칭 | 전이 | 의존으로 계산 | usage |
|------|--------------------------|--------|----------------|------|------|----------------|-------|
| `consumes` | source가 target이 제공하는 capability를 사용 | `provides` | source(reverse) | 아니오 | 예 | 예 | active |
| `provides` | source가 target이 소비하는 capability를 제공 | `consumes` | target(forward) | 아니오 | 예 | 예 | active |
| `standardizes` | source가 target에 영향을 줄 규칙을 발행 | `standardized-by` | target(forward) | 아니오 | 아니오 | 예 | active |
| `reference-implementation` | source의 경험이 target 표준의 재사용 규칙이 됨 | `has-reference-implementation` | target(forward) | 아니오 | 아니오 | 아니오 | active |
| `shared-contract` | 강한 의존 없이 이식 가능한 계약을 공유 | `shared-contract` | 양쪽 | 예 | 아니오 | 아니오 | active |
| `depends-on` | 빌드/런타임의 강한 의존 | `required-by` | source(reverse) | 아니오 | 예 | 예 | reserved |
| `implements` | source가 target이 정의한 것을 구현 | `implemented-by` | source(reverse) | 아니오 | 아니오 | 예 | reserved |
| `security-impact` | source 변경이 target의 신뢰 경계를 바꿀 수 있음 | `security-impacted-by` | target(forward) | 아니오 | 아니오 | 아니오 | reserved |
| `control-surface` | source가 target의 제어 화면 | `controlled-via` | source(reverse) | 아니오 | 아니오 | 예 | reserved |

의미는 23개 간선의 `scope` 문구에 근거합니다. 예를 들어 `provides`와 `consumes`는 같은 관계를 양 끝에서 본 것이므로(`narwhal consumes ldapium`과 `ldapium provides narwhal`은 모두 "ldapium의 capability를 narwhal이 사용") 영향은 항상 제공자에서 소비자로 흐릅니다. `propagates_impact`는 `none|forward|reverse|both`입니다. `transitive`는 해당 유형의 간선 뒤로 영향 경로가 이어질 수 있는지를 정합니다(D22).

## 그래프 검사

`python3 ontology/scripts/check_graph.py`(`--format json`, `--today`, `--source-root` 지원)는 `relationships.json`의 간선과 `capability-ownership.json`의 owner-consumer 쌍으로 그래프를 만듭니다. 역방향 간선은 저장하지 않고 `inverse`에서 도출하며 JSON 출력의 `inverse_edges`에 나타납니다.

| 규칙 | 실패 조건 |
|------|-----------|
| `edge-type-undefined` | 간선 유형이 `relations.json`에 없음 |
| `edge-endpoint-unknown` | 간선 끝점이 `projects.json`에 없음 |
| `edge-endpoint-concept` | 끝점의 개념(Project)이 해당 유형에서 허용되지 않음 |
| `edge-impact-invalid` | 엣지의 `impact`가 없거나 high|medium|low가 아님 (역방향 파생과 영향 조회에서 제외됨) |
| `ownership-edge-gap` | capability 소비자가 owner와 의존으로 계산되는 유형의 간선(방향 무관)을 갖지 않음(D17) |

정보용(실패하지 않음): ownership 대응이 없는 간선, 고립된 프로젝트(간선도 ownership 쌍도 없음), 그리고 `validate_ontology.py`가 이미 `ownership-contradiction`으로 보고하는 gap 쌍(중복 보고 안 함, D18). 베이스라인은 Phase 1과 같고, `check_graph.py`와 `validate_ontology.py`는 각자의 규칙만 베이스라인으로 다룹니다(D19). 종료 코드: 0 정상, 1 실패, 2 사용할 수 없는 입력.

## 영향 질의

`python3 ontology/scripts/check_graph.py --impact narwhal [--min-impact low|medium|high]`는 `narwhal`의 변경이 영향 전파 간선을 선언된 방향으로 따라 도달하는 프로젝트를 나열합니다. 각 행은 경로와 그 강도, 즉 경로에서 가장 약한 간선의 영향을 보여줍니다. 사슬은 가장 약한 고리만큼만 강하기 때문입니다(D21). `--min-impact`(기본 `low`, 모든 간선)보다 약한 간선은 건너뛰므로 더 약한 간선을 포함한 경로는 제외됩니다. 간선 뒤로 경로가 이어지려면 그 유형이 `transitive`여야 하며, 비전이 간선은 마지막 홉으로만 나타날 수 있습니다(D22). 프로젝트는 한 번만, 강도가 가장 높고 그다음 홉 수가 가장 적은 유효 경로로 보고하며, 행은 강도, 홉 수, 이름 순입니다. 알 수 없는 프로젝트는 종료 코드 2입니다. ownership 쌍은 영향 값이 없어 참여하지 않습니다.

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

현재 베이스라인(9개 항목, owner `dasomel`, `review_by` 2027-03-04, 추적 #207): `vocabulary-leak` 3개(beluga가 `peer`, `unavailable`, `not-applicable`을 관계 유형으로 사용)와 `ownership-contradiction` 2개(beluga가 kubemetal과 nfs-quota-agent의 capability 소비자로 등록되어 있으나 해당 프로젝트에 `unavailable`, `not-applicable`을 선언), `ownership-edge-gap` 4개(`kube-ready-box->beluga`, `ldapium->beluga`, `kubemetal->siqoq`는 어떤 유형의 간선도 없음, `narwhal->kubemetal`은 `shared-contract`뿐).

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
| D8 | 역방향 간선은 저장하지 않고 도출(Phase 2에서 구현) | 역방향 수동 관리 제거 | 없음 | 없음 |
| D9 | Decision id `<project>:ADR-<NNNN>` | 번호 변경 없이 저장소 간 충돌 해결 | 없음 | 없음 |
| D10 | 인증은 사람만 수행, `proposed`는 CI를 실패시키지 않음 | 막지 않으면서 검토 단계 확보 | 인증이 뒤처질 수 있음 | 없음 |
| D11 | 검증기는 표준 라이브러리만 사용 | CI 작업이 아무것도 설치하지 않음, 분리 시 의존성 불필요 | JSON Schema 부분집합을 직접 구현 | CI에 의존성 설치 단계가 생기면 `jsonschema`로 전환 |
| D12 | 검증기가 JSON Schema 부분집합을 해석하므로 스키마가 곧 검사(D11 보완) | 스키마와 검증기가 어긋날 수 없음. 해석기가 무시하는 키워드는 테스트가 실패시킴 | 부분집합만 지원 | 나중에 전체 라이브러리 사용 |
| D13 | 매핑이 검사를 주도(`vocabulary`, `references`, `parity`, `kind`), 어휘에 `extends`와 `usage` 추가 | 검증 대상에 대한 단일 선언 | 매핑 문법 학습 | 없음 |
| D14 | `capability-ownership.json`의 `policy.allowed_relationships`는 매핑만 하고 검증하지 않음 | 관계, availability, 소유 용어가 섞여 있음 | 목록 하나는 미검증 | ownership-role 어휘 추가 |
| D15 | 베이스라인 키는 `rule:subject`, 항목 `id`는 이와 같아야 함. 검증기가 도출한 위반만 베이스라인에 포함 | 순서 변경에 안정적. ownership-edge gap은 Phase 2 | subject를 정규형으로 유지해야 함 | 없음 |
| D16 | `--impact`는 각 프로젝트를 한 번만, D21 강도가 가장 높고 그다음 홉 수(D22)가 가장 적은 유효 경로로 보고하고 동률은 경로 문자열로 정함. 순위는 강도, 홉 수, 이름 | 직접 원인이 먼저 보이고, 강한 경로가 약한 지름길 뒤에 숨지 않으며 출력이 결정적 | 더 긴 강한 경로가 더 짧은 약한 경로를 가릴 수 있음 | `--max-hops` 추가 |
| D17 | `ownership-edge-gap`은 `implies_dependency`인 유형(`standardizes`, `consumes`, `provides`, `depends-on`, `implements`, `control-surface`)만 계산. `shared-contract`, `reference-implementation`, `security-impact`는 제외 | shared contract는 정의상 의존이 아니므로 소비자 주장을 뒷받침할 수 없음 | "아무 간선"보다 엄격: 간선이 전혀 없는 5쌍 대신 gap 4개(D18 참조) | `relations.json`의 플래그 변경 |
| D18 | 이미 `ownership-contradiction`으로 보고된 쌍은 gap으로 다시 보고하지 않음 | 원인 하나에 발견 하나(소비자가 `unavailable`/`not-applicable` 선언) | 두 쌍(`kubemetal->beluga`, `nfs-quota-agent->beluga`)은 `check_graph.py`에서 정보용으로만 표시 | 건너뛰기 제거 |
| D19 | `known-issues.json`은 한 파일 유지. `ontology_common.py`의 `GRAPH_RULES`가 항목을 나누고 각 스크립트는 자신의 규칙만 베이스라인으로 다룸 | 소유자가 검토할 베이스라인이 하나. 다른 도구에서 stale이 생기지 않음 | 새 그래프 규칙은 `GRAPH_RULES`에 추가해야 함 | 파일 분리 |
| D20 | `propagates_impact`는 `none|forward|reverse|both`. ownership 쌍은 영향 간선이 아님 | 순회에 방향이 필요. ownership 쌍에는 영향 값이 없음 | 없음 | 없음 |
| D21 | 경로 영향은 경로 위 간선 영향의 최솟값. `--min-impact`와 순위가 이 값을 사용 | 사슬은 가장 약한 고리만큼만 강함. 이전의 최댓값은 `low` 꼬리를 `high`로 보이게 함 | 약한 간선 하나를 지나면 나머지가 강해도 낮게 순위 매겨짐 | 간선별 영향 표시(경로에 이미 있음) |
| D22 | 다중 홉 전파는 `transitive: true` 유형만 통과. 비전이 간선은 마지막 홉으로만 허용. 유효 경로 중 D21 강도가 가장 높고 홉 수가 가장 적은 것을 선택 | narwhal 변경이 OpenForge가 `standardizes`하는 모든 프로젝트로 퍼지면 안 됨. 참조 구현이 바뀌어도 표준은 바뀌지 않음 | 도달 범위가 줄어듦. 전이로 읽어야 할 관계를 놓치면 프로젝트가 빠져 보임 | `relations.json`의 `transitive` 변경 |
| D23 | `reference-implementation`은 정방향(참조 구현에서 OpenForge로) 전파하며 비전이 | 참조 구현의 변경은 규칙 검토를 촉발할 수 있으나 규칙 자체를 바꾸지 않음. 표준에서 구현으로의 흐름은 이미 `standardizes`가 담당 | `--impact narwhal`에서 OpenForge는 하드 파손이 아닌 검토 촉발로 나타남 | `propagates_impact` 변경 |

## 로드맵 (Phase 2 구현됨, Phase 3-4는 아직 구현되지 않음)

- **Phase 2: 유형 있는 관계 그래프.** 구현됨: 위의 관계 의미, 그래프 검사, 영향 질의 참고.
- **Phase 3: 증거와 계보.** 구체적인 질문이 정해질 때만 시작합니다.
- **Phase 4: AI/MCP 의미 질의.** 소비자가 생길 때만 시작합니다.
