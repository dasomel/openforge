# 포트폴리오 온톨로지

English: [ontology.md](ontology.md)

온톨로지는 OpenForge 포트폴리오 레지스트리에 공통된 의미를 부여합니다. 어떤 개념이 있는지, 각 필드가 어떤 값을 가질 수 있는지, 각 값이 무엇을 뜻하는지, 레지스트리 필드가 어떤 개념에 대응하는지를 정의합니다. `ontology/`에 자체 데이터와 스키마를 갖춘 독립 영역으로 존재하며, Rust 엔진(`crates/openforge-ontology`)이 CI에서 검증합니다.

상태: Phase 1(어휘, 스키마 검증, 베이스라인), Phase 2(관계 의미, 그래프 검사, 영향 질의), 그리고 공리 작업(관계 공리, 데이터 공리 규칙, 파생 간선 출처, 조치 힌트, 외부 정렬)은 구현되었습니다. Phase 3-4는 로드맵이며 **아직 구현되지 않았습니다**(아래 참조). 추적: [#207](https://github.com/dasomel/openforge/issues/207), [#210](https://github.com/dasomel/openforge/issues/210).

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
| `crates/openforge-ontology/src/` | 엔진: 검증기, 그래프 검사, 영향 질의, 위키 내보내기(`wiki.rs`). `common.rs`에 스키마 해석기, 매핑 리더, 베이스라인 |
| `crates/openforge-ontology/tests/` | 테스트(`rules.rs`, `mutations.rs`, `registry.rs`, `cli.rs`, `wiki.rs`). 기대값은 요구사항에서 손으로 도출 |

엔진은 루트 `openforge` 크레이트에 의존하지 않습니다. 레지스트리 파일은 개념 매핑에 선언된 경로로만, `--source-root`(기본값: 현재 디렉터리) 기준으로 읽습니다.

## 모델

| 개념 | 의미 | 대응하는 레지스트리 데이터 |
|------|------|--------------------------|
| Project | 포트폴리오의 저장소 | `projects.json` `id`, `repository` |
| Capability | 소유자가 하나인 프로젝트 간 능력 | `capability-ownership.json` |
| CapabilityAvailability | `peer`, `unavailable`, `not-applicable`. 관계 유형이 아님 | beluga `status.proposed_relationships[].type` |
| Domain | 통제 어휘에 있는 주제 태그 | `projects.json` `domains[]` |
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
| `implements` | source가 target이 공개한 계약을 따르고 직접 구현함 | `implemented-by` | source(reverse) | 아니오 | 아니오 | 예 | reserved |
| `security-impact` | source 변경이 target의 신뢰 경계를 바꿀 수 있음 | `security-impacted-by` | target(forward) | 아니오 | 아니오 | 아니오 | reserved |
| `control-surface` | source가 사람이 target의 상태를 보거나 바꾸는 UI, CLI, 콘솔 | `controlled-via` | source(reverse) | 아니오 | 아니오 | 예 | reserved |

의미는 23개 간선의 `scope` 문구에 근거합니다. 예를 들어 `provides`와 `consumes`는 같은 관계를 양 끝에서 본 것이므로(`narwhal consumes ldapium`과 `ldapium provides narwhal`은 모두 "ldapium의 capability를 narwhal이 사용") 영향은 항상 제공자에서 소비자로 흐릅니다. `propagates_impact`는 `none|forward|reverse|both`입니다. `transitive`는 해당 유형의 간선 뒤로 영향 경로가 이어질 수 있는지를 정합니다(D22).

## 그래프 검사

`openforge ontology graph`(`--format json`, `--today`, `--source-root` 지원)는 `relationships.json`의 간선과 `capability-ownership.json`의 owner-consumer 쌍으로 그래프를 만듭니다. 역방향 간선은 저장하지 않고 `inverse`에서 도출하며 JSON 출력의 `inverse_edges`에 나타납니다.

| 규칙 | 실패 조건 |
|------|-----------|
| `edge-type-undefined` | 간선 유형이 `relations.json`에 없음 |
| `edge-endpoint-unknown` | 간선 끝점이 `projects.json`에 없음 |
| `edge-endpoint-concept` | 끝점의 개념(Project)이 해당 유형에서 허용되지 않음 |
| `edge-impact-invalid` | 엣지의 `impact`가 없거나 high|medium|low가 아님 (역방향 파생과 영향 조회에서 제외됨) |
| `ownership-edge-gap` | capability 소비자가 owner와 의존으로 계산되는 유형의 간선(방향 무관)을 갖지 않음(D17) |
| `axiom-self-loop`, `axiom-asymmetry`, `axiom-transitive-cycle` | 간선이 선언된 관계 공리를 어김(관계 공리 참조) |

정보용(실패하지 않음): ownership 대응이 없는 간선, 고립된 프로젝트(간선도 ownership 쌍도 없음), 그리고 `openforge ontology validate`가 이미 `ownership-contradiction`으로 보고하는 gap 쌍(중복 보고 안 함, D18). 베이스라인은 Phase 1과 같고, `graph`와 `validate`는 각자의 규칙만 베이스라인으로 다룹니다(D19). 종료 코드: 0 정상, 1 실패, 2 사용할 수 없는 입력.

## 영향 질의

`openforge ontology impact narwhal [--min-impact low|medium|high]`는 `narwhal`의 변경이 영향 전파 간선을 선언된 방향으로 따라 도달하는 프로젝트를 나열합니다. 각 행은 경로와 그 강도, 즉 경로에서 가장 약한 간선의 영향을 보여줍니다. 사슬은 가장 약한 고리만큼만 강하기 때문입니다(D21). `--min-impact`(기본 `low`, 모든 간선)보다 약한 간선은 건너뛰므로 더 약한 간선을 포함한 경로는 제외됩니다. 간선 뒤로 경로가 이어지려면 그 유형이 `transitive`여야 하며, 비전이 간선은 마지막 홉으로만 나타날 수 있습니다(D22). 프로젝트는 한 번만, 강도가 가장 높고 그다음 홉 수가 가장 적은 유효 경로로 보고하며, 행은 강도, 홉 수, 이름 순입니다. 알 수 없는 프로젝트는 종료 코드 2입니다. ownership 쌍은 영향 값이 없어 참여하지 않습니다.

## 위키 내보내기

`openforge ontology export [--out <dir>] [--check]`는 포트폴리오 위키를 씁니다. 에이전트나 사람이 JSON 파일 대신 읽는 Markdown 페이지입니다(D43). `--out` 기본값은 `<source-root>/wiki`입니다. 프로젝트(`projects/`), capability(`capabilities/`), 관계 유형(`relations/`), 개념(`concepts/`)마다 한 페이지씩 만들고, 전체 목록과 한 줄 요약, 인증 수를 담은 `index.md`를 더합니다.

각 페이지에는 YAML 머리말(`id`, `kind`, 개념과 관계 유형의 `certification`, 생성에 쓴 `sources`)과 두 블록이 있습니다.

- **사실**(`<!-- BEGIN facts ... -->`와 `<!-- END facts -->` 사이): 레지스트리, `graph`(`via`와 `premises`를 가진 선언 간선과 파생 간선), `impact`(CLI와 같은 사슬 표기의 영향받는 프로젝트)에서 생성합니다. 손으로 고치지 않으며 다음 내보내기가 덮어씁니다.
- **설명**(`<!-- BEGIN narrative -->`와 `<!-- END narrative -->` 사이): 사람이 쓴 글과 LLM 초안. `export`는 기존 페이지에서 그대로 복사하므로(줄 끝 공백만 제거) 다음 내보내기가 지우지 않습니다. 설명 표식이 정확히 한 쌍이 아닌 페이지는 사용할 수 없는 입력입니다(종료 코드 2).

사실 블록에는 날짜, 커밋 해시, 자주 바뀌는 레지스트리 필드(`status`, `adoption_percent`)를 넣지 않습니다. 그래서 페이지는 온톨로지, 간선, 소유 관계, 또는 안정적인 프로젝트 필드(이름, 저장소, 범주, 아키타입, 역할, 개발 상태, 도메인)가 바뀔 때만 바뀝니다. `--check`는 아무것도 쓰지 않고, 바뀔 페이지가 있으면 목록과 함께 종료 코드 1을 냅니다. 네 페이지 디렉터리 안에서 대응 항목이 없는 `.md` 파일은 stale로 보고하며(두 모드 모두 종료 코드 1) 지우지 않습니다. `--out` 아래 그 밖의 파일(README 등)은 건드리지 않습니다. 평범한 파일 이름(`[A-Za-z0-9._-]`, `.`로 시작하지 않음)이 될 수 없는 id는 사용할 수 없는 입력입니다. 종료 코드: 0 기록 또는 최신, 1 차이 또는 stale 페이지, 2 사용할 수 없는 입력(`ontology-inconsistent` 중단 포함).

생성된 위키는 [`wiki/`](../wiki/README-ko.md)에 커밋하며, `AGENTS.md`(`CLAUDE.md`가 가져옴)는 에이전트가 포트폴리오 질문에 `wiki/index.md`를 먼저 읽도록 안내합니다. CI(`rust-quality`)가 `ontology graph` 다음에 `ontology export --check`를 실행하므로, `portfolio/`나 `ontology/`를 바꾸는 변경은 같은 변경에서 위키를 다시 생성해야 합니다. 자동 상태 PR은 `publish-project-status.yml`이 이 일을 합니다. `development_status`가 바뀌면 프로젝트 페이지와 `index.md`가 바뀌기 때문입니다.

[온톨로지 리서치 워크플로](ontology-research-ko.md)가 프로젝트 페이지의 설명 초안을 쓸 수 있습니다(D44). 초안은 `> **Draft (proposed):**` 줄로 시작하고 draft Pull Request로 올라옵니다. 검토자가 근거와 대조한 뒤 그 줄을 지웁니다. 다음 실행은 비었거나, 내보내기 기본 문구만 있거나, 아직 초안 줄로 시작하는 블록만 바꾸므로 검토된 글은 덮어쓰지 않습니다.

### 위키 최신성

`scripts/ontology/check_wiki_freshness.py`는 사람이 봐야 할 설명 블록을 경고합니다(D45). 사실 블록에는 날짜가 없으므로, 각 블록을 마지막으로 바꾼 first-parent 커밋의 날짜를 씁니다. 머지된 Pull Request는 머지된 날로 세고, 커밋하지 않은 변경은 오늘로 셉니다. 줄 끝 공백만 바뀐 것은 변경으로 세지 않습니다.

| 설명 블록 | 경고 |
|---|---|
| 초안 줄로 시작 | 14일(`--draft-max-age-days`)이 넘도록 바뀌지 않음: 초안이 검토를 기다림 |
| 검토된 글(초안 줄 없음) | 사실 블록이 설명보다 나중 커밋에서 바뀜: 바뀐 사실에 비춰 설명을 다시 읽어야 함 |
| 검토된 글(초안 줄 없음) | 180일(`--review-max-age-days`)이 넘도록 바뀌지 않음: 다시 읽어야 함 |
| 비었거나 내보내기 기본 문구 | 없음. 요약에서 개수만 셈 |

설명 블록 안을 조금이라도 고치면 그 블록의 경고가 사라집니다. 글이 여전히 맞으면 `Reviewed 2026-12-17.` 같은 마지막 줄을 갱신합니다. 리서치 워크플로가 새 초안을 쓰면 초안 기간도 다시 셉니다. `check-version-matrix.py`처럼 파일만 읽고(여기서는 git 기록도 읽음), `--now YYYY-MM-DD`를 받으며, 할 일이 없으면 0, 경고만 있으면 3, 사용할 수 없는 입력이면 1로 끝납니다. 사용할 수 없는 입력은 사실 블록과 설명 블록이 정확히 하나씩이 아닌 페이지나 shallow clone입니다. `portfolio-validation` CI 작업이 전체 기록을 받아 `--warn-only`로 실행하므로, 결과는 annotation일 뿐 Pull Request를 실패시키지 않습니다.

## 관계 공리

`relations.json`은 유형마다 `symmetric`, `transitive` 옆에 선택적 불리언 공리 둘을 선언할 수 있습니다. `asymmetric`(A->B가 있으면 B->A는 없음)과 `irreflexive`(프로젝트가 자기 자신으로 가는 간선이 없음)입니다. 없으면 `false`입니다.

| 유형 | `irreflexive` | `asymmetric` | 이유 |
|------|---------------|--------------|------|
| `consumes`, `provides` | 예 | 예 | 한 관계를 양 끝에서 본 것. 서로 소비하면 의존 루프이며 10개 간선 중 해당 쌍이 없음 |
| `standardizes` | 예 | 예 | `note`에 채택자가 되돌려 표준화하지 않는다고 명시. 10개 간선 중 역방향 없음 |
| `reference-implementation` | 예 | 예 | 반대 흐름은 이미 `standardizes`. 1개 간선에 역방향 없음 |
| `depends-on`, `implements` | 예 | 예 | reserved, 간선 없음. 서로 강하게 의존하거나 구현하면 의미상 순환 |
| `shared-contract` | 예 | 아니오 | 정의상 대칭이라 비대칭은 모순. 자기 자신과의 계약은 의미 없음 |
| `control-surface`, `security-impact` | 예 | 아니오 | reserved, 간선 없음. 두 프로젝트가 서로 제어하거나 영향을 주는 것은 가능하므로 주장하지 않음(D28) |

값은 간선의 `scope`와 `note` 문구에서 가져왔고, 선언하기 전에 `relationships.json`에 대해 측정했습니다. 현재 데이터는 어느 공리도 어기지 않으므로 베이스라인 항목을 추가하지 않았습니다(D28).

**정의 검사.** `openforge ontology validate`는 먼저 정의끼리 모순되지 않는지 확인합니다. 모순된 온톨로지는 모든 데이터 발견을 의심스럽게 만들므로, 실패는 규칙 `ontology-inconsistent`이며 베이스라인할 수 없고, `graph`는 데이터 검사 전에 멈춥니다(`impact`는 종료 코드 2)(D24).

| subject | 실패 조건 |
|---------|-----------|
| `<유형>:symmetric+asymmetric` | 두 플래그가 모두 true |
| `<유형>:symmetric-impact` | `symmetric`인데 `propagates_impact`가 `both`가 아님 |
| `<유형>:self-inverse+asymmetric` | inverse가 자기 자신이고 `asymmetric` |
| `<유형>:inverse-not-mutual` | inverse가 정의된 유형인데 그 유형의 inverse가 이 유형이 아님 |

inverse가 자기 자신인데 `symmetric`이 아닌 유형은 경고(`self-inverse-not-symmetric`, `warnings`에 표시, 종료 코드 불변)일 뿐이며 `symmetric`을 지정하면 됩니다. `transitive`와 함수형 플래그의 모순은 그런 플래그가 없으므로 검사하지 않습니다. 플래그를 추가할 때 검사도 함께 추가합니다.

## 데이터 공리 규칙

`graph`는 단언된(asserted) 간선을 선언된 공리와 대조합니다. 각 규칙은 그룹당 하나씩, 정렬된 순서로, 베이스라인할 수 있는 정규형 subject로 보고합니다(D26).

| 규칙 | subject | 발생 조건 |
|------|---------|-----------|
| `axiom-self-loop` | `<유형>:<프로젝트>` | `irreflexive` 유형에서 source와 target이 같음 |
| `axiom-asymmetry` | `<유형>:<a><-><b>`(a < b) | `asymmetric` 유형에서 `a->b`와 `b->a`가 모두 있음 |
| `axiom-transitive-cycle` | `<유형>:<구성원, 정렬>` | 한 `transitive` 유형의 간선으로 강연결 그룹이 순환을 이룸(깊이 우선 도달 검사) |

결함 하나에 발견 하나입니다. 자기 루프는 순환으로 다시 보고하지 않고, 비대칭 쌍은 2-순환으로 다시 보고하지 않습니다. 순환은 유형별이며 다른 유형의 간선은 순환을 닫지 못합니다.

## 파생 간선 출처

역방향과 대칭 간선은 이전처럼 저장하지 않고 도출합니다(D8). `inverse_edges`의 파생 간선은 이제 `derived: true`, `via`(공리가 적용된 관계 유형), `premises`(근거가 된 단언 간선, `source->target:type` 형식)를 가집니다. 같은 사실을 단언한 간선이 이미 있으면 파생 간선은 버려지고 `summary.derived_suppressed`로 집계됩니다. 단언이 이깁니다. 현재 레지스트리에서는 후보 23개 중 8개(`consumes`/`provides` 쌍)가 억제되고 15개가 남습니다. 한 파생 간선의 근거가 여럿이면 가장 강한 영향을 유지합니다(D25). `--impact`는 저장된 간선 방향의 반대로 따라간 홉 중 역방향이 단언되지 않은 것을 `derived: true`(텍스트에서는 `*`)로 표시합니다.

## 조치 힌트

모든 규칙은 보통 어디서 고치는지 선언하며, 각 발견에 텍스트와 JSON으로 `remedy`와 `hint`가 표시됩니다.

- `fix-data`: 레지스트리가 틀림(예: `axiom-self-loop`, `ownership-edge-gap`)
- `fix-ontology`: 온톨로지 정의가 틀림(예: `ontology-inconsistent`)
- `either`: 어느 쪽이 맞는지 판단(예: `axiom-asymmetry`는 두 간선이 모두 실제일 수 있어 공리가 틀릴 수 있음)

표는 `crates/openforge-ontology/src/common.rs`의 `REMEDIES`에 있으며, 항목이 없는 규칙이 있으면 테스트가 실패합니다(D27).

## 외부 정렬

개념은 `alignments[]`를 가질 수 있습니다: `{vocabulary, term_iri, match, note}`. `vocabulary`는 외부 어휘의 이름표(`doap`, `prov-o`)이며 `ontology/vocabularies/`의 id가 아닙니다. `term_iri`는 `http(s)` IRI여야 하고, `match`는 `exact|close|broader|narrower|related`로 개념 쪽에서 읽습니다(`broader`는 외부 용어가 개념보다 넓다는 뜻). `note`는 이유를 적습니다. 아무것도 내려받지 않으며 형식은 스키마가 검사합니다. 모든 정렬은 다른 것과 같이 `proposed`입니다(D29).

| 개념 | 용어 | match |
|------|------|-------|
| Project | `http://usefulinc.com/ns/doap#Project` | close |
| Project | `https://schema.org/SoftwareSourceCode` | related |
| Maintainer | `http://xmlns.com/foaf/0.1/Agent`, `http://www.w3.org/ns/prov#Agent` | broader |
| Decision, LegacyEvidence, SecurityFinding | `http://www.w3.org/ns/prov#Entity` | broader |
| Standard | `http://purl.org/dc/terms/Standard` | close |
| SecuritySignal | `http://www.w3.org/ns/earl#TestResult` | close |

## 영향과 출처 표기

공리 작업은 [deeplethe/utopia](https://github.com/deeplethe/utopia)의 아이디어를 받아들였습니다. 라이선스는 Apache-2.0으로 OpenForge의 Apache-2.0과 호환됩니다. 아이디어는 다시 구현했으며(처음에는 표준 라이브러리 Python, 지금은 Rust) **utopia 코드와 온톨로지 팩 데이터는 복사하지 않았습니다**(schema.org 데이터는 CC BY-SA 3.0이라 가져오지 않습니다). 받아들인 아이디어: 데이터를 보기 전에 온톨로지 자체의 일관성 검사(정의 모순), 결정적 그룹화를 갖춘 데이터 공리 검사, 단언된 사실이 파생 사실을 이기는 `via`/`premises`를 가진 파생 사실, 수정이 데이터 쪽인지 온톨로지 쪽인지 알려주는 조치 힌트.

## 보류된 설계 (Phase 3)

구현하지 않았으며, 이후 변경의 출발점으로 기록합니다.

- **이중 시간(bitemporal) 모델.** 사실은 `valid_from`/`valid_to`(현실에서 참인 기간)와 `recorded_at`(레지스트리가 안 시점), 그리고 `supersedes`를 가집니다. 정정은 추가 전용입니다. 틀린 사실은 제자리에서 고치지 않고 닫은 뒤 대체합니다.
- **후보 용어 흐름.** `unknown-term`으로 실패한 값을 후보로 모읍니다. 유지보수자는 후보를 횟수가 있는 플래그로 기각할 수 있으며, 용어나 공리로 자동 승격되는 것은 없습니다.

## 인증

모든 개념과 용어는 `certification: {status, by, date, note}`를 가집니다. 모두 `proposed`와 `by: null`로 시작합니다. 유지보수자만 검토된 풀 리퀘스트에서 `certified`로 바꿀 수 있으며, AI 작업은 어떤 것도 certified로 표시하지 않습니다. 검증기는 상태별 개수를 보고하고 `proposed`로는 실패하지 않습니다. 다만 `by`와 `date` 없는 `certified`는 실패합니다. 여기서 인증은 소프트웨어 검증이 아니라 의미 검토를 뜻합니다.

`scripts/ontology/certify_terms.py`는 항목을 검토한 유지보수자 대신 입력만 해 주며, 커밋이나 풀 리퀘스트는 만들지 않습니다. `--by <login>`이 필수이고(기본값 없음, 봇·AI 이름은 거부), `--date`(기본 오늘)를 받습니다. 보류 목록(예약 관계 유형 4개, `relations.json`과 `relationship-type` 어휘에 각각)과 `--hold SOURCE/ID`로 준 항목은 `proposed`로 두고, 이미 인증된 항목은 건너뛰며, 대상 개수가 `--expect`(기본 147, 2026-12 검토 목록)와 같을 때만 씁니다. `--dry-run`은 목록만 출력합니다. 실행 뒤 `cargo run --locked -q -- ontology export`를 돌리고 풀 리퀘스트를 엽니다.

```sh
python3 scripts/ontology/certify_terms.py --by <login> --dry-run
python3 scripts/ontology/certify_terms.py --by <login>
cargo run --locked -q -- ontology export
cargo run --locked -q -- ontology validate
```

## 용어 추가 방법

1. 값이 실제로 존재하는지 확인합니다. 레지스트리 파일에 있거나, 같은 풀 리퀘스트에서 레지스트리를 변경해야 합니다.
2. `ontology/vocabularies/<어휘>.json`에 프로젝트가 실제로 쓰는 방식에 근거한 `definition`, `certification.status: "proposed"`, `by: null`로 용어를 추가합니다. 동의어, `broader`, `related` 연결은 온톨로지 안의 제안일 뿐이므로 이에 맞춰 레지스트리 값을 고치지 않습니다.
3. 관계 유형이면 `usage`도 지정합니다. `relationships.json`이 쓰면 `active`, 아니면 `reserved`입니다.
4. `cargo run -q -- ontology validate`와 `cargo test -p openforge-ontology`를 실행합니다.

어휘에 없는 새 레지스트리 값은 CI에서 `unknown-term`으로 실패합니다. 집합이 같아야 하는 어휘(관계 유형, 마일스톤 상태, 프로젝트 상태, 디자인 아키타입)는 어느 쪽으로든 어긋나면 실패합니다.

## 베이스라인 정책

`ontology/known-issues.json`은 당분간 허용하는 현재 위반 목록입니다. 각 항목은 `id`(`rule:subject`와 동일), `rule`, `subject`, `owner`, `reason`, `review_by`, 선택 `tracking` 링크를 가집니다.

- CI는 새 위반, **stale** 항목(더 이상 재현되지 않음), **expired** 항목(`review_by`가 오늘 이전)에서 실패합니다. stale과 expired는 따로 보고합니다.
- `review_by`까지 14일 이내인 항목은 경고만 냅니다.
- `--today YYYY-MM-DD`로 시스템 날짜를 대체해 결과를 재현할 수 있습니다.
- 위반을 고치면 같은 풀 리퀘스트에서 항목을 삭제합니다. `review_by` 연장에는 사유가 필요합니다.

현재 베이스라인(9개 항목, owner `dasomel`, `review_by` 2027-03-04, 추적 #207): `vocabulary-leak` 3개(beluga가 `peer`, `unavailable`, `not-applicable`을 관계 유형으로 사용)와 `ownership-contradiction` 2개(beluga가 kubemetal과 nfs-quota-agent의 capability 소비자로 등록되어 있으나 해당 프로젝트에 `unavailable`, `not-applicable`을 선언), `ownership-edge-gap` 4개(`kube-ready-box->beluga`, `ldapium->beluga`, `kubemetal->siqoq`는 어떤 유형의 간선도 없음, `narwhal->kubemetal`은 `shared-contract`뿐).

## 분리 기준

다음 중 하나라도 해당하면 `ontology/`를 별도 저장소로 옮깁니다. OpenForge 밖의 프로젝트가 사용한다, 다른 조직이나 유지보수자가 재사용한다, OpenForge와 독립된 릴리스 주기가 필요하다, API/SDK/MCP 서버가 필요하다. 이동은 디렉터리 이동과 `--source-root`, `--ontology-dir`뿐이며, `crates/openforge-ontology/tests/cli.rs`는 이미 온톨로지 디렉터리를 레지스트리와 떼어 놓고 엔진을 실행합니다.

## 엔진

Rust가 유일한 온톨로지 엔진입니다. 라이브러리 `crates/openforge-ontology`와 CLI 그룹 `openforge ontology validate|graph|impact <project> [--min-impact low|medium|high]|export [--out <dir>] [--check]`입니다(D37, D43). 파일만 읽습니다(네트워크 없음). `export`는 위키 페이지도 씁니다.

```bash
cargo run -q -- ontology validate --today 2026-12-04 --format json
cargo run -q -- ontology graph
cargo run -q -- ontology impact narwhal --min-impact medium
cargo run -q -- ontology export --check
```

플래그: `--source-root`(기본값: 현재 디렉터리), `--today YYYY-MM-DD`, `--format text|json`, `--ontology-dir`(기본값 `<source-root>/ontology`, D34). 종료 코드: 0 = 통과 또는 질의 응답, 1 = 위반, 2 = 사용법 오류 또는 사용할 수 없는 입력(`impact`에서 `ontology-inconsistent`로 멈추는 경우 포함). JSON 출력은 결정적입니다. 키는 정렬되고 목록은 엔진이 정렬합니다(D38). CI는 `rust-quality` 작업에서 clippy 뒤, `cargo test` 앞에 `validate`와 `graph`를 실행합니다(D41).

유효한 데이터에서 도달할 수 없는 동작은 폐기된 Python 스크립트와 문구만 다릅니다. 메시지는 값을 JSON으로 인용하고, 파싱 오류는 `serde_json`이 냅니다(D38). `pattern`은 `regex-automata`, 소스 glob은 `globset`을 씁니다(D39). Python 소스를 읽는 유일한 리더는 `python-set` 매핑 종류로, `templates/scripts/audit-portfolio.py`의 `VALID_ARCHETYPES`를 읽습니다(D40).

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
| D11 | **D37로 대체됨.** 검증기는 표준 라이브러리만 사용 | CI 작업이 아무것도 설치하지 않음, 분리 시 의존성 불필요 | JSON Schema 부분집합을 직접 구현 | CI에 의존성 설치 단계가 생기면 `jsonschema`로 전환 |
| D12 | 엔진이 JSON Schema 부분집합을 해석하므로 스키마가 곧 검사(D11 보완. 해석기는 이제 Rust, 패턴은 D39) | 스키마와 검증기가 어긋날 수 없음. 해석기가 무시하는 키워드는 테스트가 실패시킴 | 부분집합만 지원 | 나중에 전체 라이브러리 사용 |
| D13 | 매핑이 검사를 주도(`vocabulary`, `references`, `parity`, `kind`), 어휘에 `extends`와 `usage` 추가 | 검증 대상에 대한 단일 선언 | 매핑 문법 학습 | 없음 |
| D14 | `capability-ownership.json`의 `policy.allowed_relationships`는 매핑만 하고 검증하지 않음 | 관계, availability, 소유 용어가 섞여 있음 | 목록 하나는 미검증 | ownership-role 어휘 추가 |
| D15 | 베이스라인 키는 `rule:subject`, 항목 `id`는 이와 같아야 함. 검증기가 도출한 위반만 베이스라인에 포함 | 순서 변경에 안정적. ownership-edge gap은 Phase 2 | subject를 정규형으로 유지해야 함 | 없음 |
| D16 | `--impact`는 각 프로젝트를 한 번만, D21 강도가 가장 높고 그다음 홉 수(D22)가 가장 적은 유효 경로로 보고하고 동률은 경로 문자열로 정함. 순위는 강도, 홉 수, 이름 | 직접 원인이 먼저 보이고, 강한 경로가 약한 지름길 뒤에 숨지 않으며 출력이 결정적 | 더 긴 강한 경로가 더 짧은 약한 경로를 가릴 수 있음 | `--max-hops` 추가 |
| D17 | `ownership-edge-gap`은 `implies_dependency`인 유형(`standardizes`, `consumes`, `provides`, `depends-on`, `implements`, `control-surface`)만 계산. `shared-contract`, `reference-implementation`, `security-impact`는 제외 | shared contract는 정의상 의존이 아니므로 소비자 주장을 뒷받침할 수 없음 | "아무 간선"보다 엄격: 간선이 전혀 없는 5쌍 대신 gap 4개(D18 참조) | `relations.json`의 플래그 변경 |
| D18 | 이미 `ownership-contradiction`으로 보고된 쌍은 gap으로 다시 보고하지 않음 | 원인 하나에 발견 하나(소비자가 `unavailable`/`not-applicable` 선언) | 두 쌍(`kubemetal->beluga`, `nfs-quota-agent->beluga`)은 `graph`에서 정보용으로만 표시 | 건너뛰기 제거 |
| D19 | `known-issues.json`은 한 파일 유지. `common.rs`의 `GRAPH_RULES`가 항목을 나누고 각 명령은 자신의 규칙만 베이스라인으로 다룸 | 소유자가 검토할 베이스라인이 하나. 다른 도구에서 stale이 생기지 않음 | 새 그래프 규칙은 `GRAPH_RULES`에 추가해야 함 | 파일 분리 |
| D20 | `propagates_impact`는 `none|forward|reverse|both`. ownership 쌍은 영향 간선이 아님 | 순회에 방향이 필요. ownership 쌍에는 영향 값이 없음 | 없음 | 없음 |
| D21 | 경로 영향은 경로 위 간선 영향의 최솟값. `--min-impact`와 순위가 이 값을 사용 | 사슬은 가장 약한 고리만큼만 강함. 이전의 최댓값은 `low` 꼬리를 `high`로 보이게 함 | 약한 간선 하나를 지나면 나머지가 강해도 낮게 순위 매겨짐 | 간선별 영향 표시(경로에 이미 있음) |
| D22 | 다중 홉 전파는 `transitive: true` 유형만 통과. 비전이 간선은 마지막 홉으로만 허용. 유효 경로 중 D21 강도가 가장 높고 홉 수가 가장 적은 것을 선택 | narwhal 변경이 OpenForge가 `standardizes`하는 모든 프로젝트로 퍼지면 안 됨. 참조 구현이 바뀌어도 표준은 바뀌지 않음 | 도달 범위가 줄어듦. 전이로 읽어야 할 관계를 놓치면 프로젝트가 빠져 보임 | `relations.json`의 `transitive` 변경 |
| D23 | `reference-implementation`은 정방향(참조 구현에서 OpenForge로) 전파하며 비전이 | 참조 구현의 변경은 규칙 검토를 촉발할 수 있으나 규칙 자체를 바꾸지 않음. 표준에서 구현으로의 흐름은 이미 `standardizes`가 담당 | `--impact narwhal`에서 OpenForge는 하드 파손이 아닌 검토 촉발로 나타남 | `propagates_impact` 변경 |
| D24 | 관계 정의의 자기 모순을 먼저 검사(`ontology-inconsistent`). 실패는 베이스라인 불가이며 `graph`를 데이터 검사 전에, `impact`를 종료 코드 2로 중단. `symmetric`이 아닌 자기 역방향 유형은 실패가 아닌 경고 | 모순된 온톨로지는 모든 데이터 발견을 의심스럽게 만듦 | 정의 오류가 고쳐질 때까지 데이터 발견이 가려짐 | 규칙의 베이스라인 허용 |
| D25 | 파생 간선은 `derived`, `via`, `premises`를 가짐(`via`와 중복되는 `of`는 대체). 단언 간선이 이기며 `derived_suppressed`로 집계. 근거가 여럿이면 가장 강한 영향 유지. `--impact`가 파생 홉 표시 | 모든 파생 사실의 출처. 중복 사실 없음. 파일 순서와 무관한 출력 | `of`를 쓰던 JSON 소비자는 `via`를 읽어야 함(아직 없음) | 두 필드 모두 유지 |
| D26 | 데이터 공리 규칙은 단언 간선에 대해 실행하며 그룹당 한 건, 정렬된 정규형 subject. 자기 루프는 순환이 아니고 비대칭 쌍은 2-순환이 아님 | 결함 하나에 발견 하나. 안정적인 베이스라인 키 | 비대칭 전이 유형의 두 노드 루프는 `axiom-asymmetry`로만 나타남 | 둘 다 보고 |
| D27 | 각 규칙은 `REMEDIES`에 `remedy`(`fix-data`, `fix-ontology`, `either`)와 힌트를 가지며 모든 발견에 표시 | 어느 쪽을 고칠지 알 수 있음. utopia ADR-0017 | 새 규칙은 항목을 추가해야 함(테스트가 강제) | 없음 |
| D28 | 9개 유형 모두 `irreflexive`. `asymmetric`은 `consumes`, `provides`, `standardizes`, `reference-implementation`, `depends-on`, `implements`. `control-surface`, `security-impact`, `shared-contract`는 선언하지 않음. 정책: 공리가 틀렸음을 보여 주는 위반은 베이스라인이 아니라 공리를 선언하지 않는 것으로 처리 | 값은 간선의 의미를 따르며 측정함: 현재 위반 없음, 베이스라인 항목 없음 | reserved 유형은 데이터가 아닌 의미로 선언 | `relations.json`의 플래그 변경 |
| D29 | 개념의 `alignments[]`: 5단계 `match`, `http(s)` IRI만, 모두 `proposed`. 방어 가능한 정렬만, 네트워크 조회 없음, 용어 데이터 미수입 | 의존성이나 라이선스 문제 없이 널리 쓰이는 어휘와 연결 | 일부 개념은 정렬되지 않음 | 검토된 변경에서 정렬 추가 |
| D30 | **D37로 일부 대체됨(병행 실행은 끝났고 Rust가 유일한 엔진).** Rust 이식을 병행 실행으로 진행: 새 워크스페이스 멤버 `crates/openforge-ontology`(lib), 루트 `[workspace]`의 `default-members`에 둘 다 나열, 루트 패키지가 크레이트를 path 의존성으로 사용, `cargo run -- ontology ...`가 동작하도록 `default-run = "openforge"`. PR-R2까지 Python이 기준 | 분리 가능한 크레이트, 단일 바이너리 배포, 타입 계약, Phase 4의 기반. 병행 실행으로 삭제 전에 이식을 증명. `default-members`로 기존 `cargo test`·`clippy` CI 명령이 크레이트를 포함 | PR-R2까지 두 구현을 맞춰야 함. 크레이트는 루트 크레이트에 의존하지 않아 분리는 디렉터리 이동 | 멤버와 CLI 그룹을 제거. Python은 그대로 |
| D31 | **D38로 대체됨.** 크레이트는 자체 JSON 모델(`value.rs`)을 가짐: 삽입 순서 dict, Python `repr()`, `json.dumps(indent=2, sort_keys=True)` 형식. 타입 구조체는 `Relation`뿐. serde 미사용, 새 의존성 없음 | 바이트 동일 출력에는 dict 순서와 메시지에 나오는 Python `repr`가 필요. `serde_json::Value`는 키를 정렬하고 `preserve_order`는 루트 크레이트에 `indexmap`을 끌어들임 | `serde_json`보다 코드가 많음. 데이터 계약은 타입 시스템이 아니라 스키마 해석기가 강제 | PR-R2로 동등성 제약이 사라지면 고정 형태를 serde 구조체로 이전 |
| D32 | **D37로 대체됨.** 동등성 방법: unittest가 같은 `--today`로 두 엔진을 실제 데이터와 Python 테스트의 픽스처에 실행하고 종료 코드 일치와 stdout 바이트 일치(JSON, text)를 요구. 테스트는 옵트인(`OPENFORGE_ONTOLOGY_PARITY=1`, `rust-quality` CI 단계가 설정)이라 기본 `unittest discover`는 빠르게 유지되고, 변수를 설정했을 때 `cargo`가 없으면 건너뛰지 않고 실패 | Python 출력이 명세이고, 어느 엔진 작성자에도 의존하지 않는 증거는 diff뿐 | CI 시간 약 1분. 케이스마다 두 엔진 실행 | PR-R2 이후 더 작은 스모크 집합 유지 |
| D33 | **D39, D40으로 대체됨.** 트리에 regex 크레이트가 없어 `pattern`은 작은 백트래킹 매처(리터럴, 문자 클래스, `\d \w \s`, 앵커, `? * + {n,m}`)로, `Path.glob`은 `* ? [...]` 세그먼트로 제한, `python-set` 리더는 문자열 리터럴로 된 `NAME = {...}`/`[...]`/`(...)`만 파싱. 범위 밖은 조용히 통과하지 않고 오류로 실패(fail closed) | 새 외부 크레이트(공급망 검토) 없음. 현재 스키마와 매핑은 이 부분집합이면 충분 | 새 스키마 패턴이나 매핑 형식에는 매처 확장이 필요할 수 있음 | 의존성 검토를 통과하면 `regex` 추가 |
| D34 | `--source-root` 기본값은 현재 디렉터리, `--ontology-dir` 기본값은 `<source-root>/ontology`(Python은 둘 다 스크립트 위치에서 유도). `ontology`가 `assess`, `compare`, `calibrate`, `baseline`과 함께 서브커맨드 이름이 됨 | 바이너리에는 스크립트 위치가 없음. 저장소 루트가 일반적인 작업 디렉터리 | 이름이 `ontology`인 디렉터리는 이제 `openforge assess ontology`로 평가해야 함 | `--source-root`와 `--ontology-dir`을 명시 |
| D35 | **D37로 대체됨.** Python 스크립트와 알려진 차이(유효한 데이터에서는 도달 불가): JSON 파싱 오류 문구는 Python 3.10 기준(더 새로운 Python은 일부 다르게 표기), Python 트레이스백(크래시)은 stderr 메시지와 종료 코드 1, 256단계보다 깊게 중첩된 JSON(D36)은 정상 파싱 실패(`schema` 발견, 종료 코드 1)이며 Python은 `RecursionError`를 내므로 둘 다 종료 코드 1로 실패하지만 출력은 같지 않고 게이트도 이를 다루지 않음, 해석할 수 없는 `$ref`는 크래시 대신 `schema` 발견, `\d`는 ASCII 숫자만, `repr()`은 근사한 출력 가능 판정(`value.rs`의 `printable`)을 써서 Python이 `\x`/`\u`/`\U`로 이스케이프하는 코드 포인트(U+0378 같은 미할당, U+FFFE 같은 비문자, U+E0001 같은 astral 비출력)를 그대로 출력하므로 해당 문자열이 든 메시지가 다르게 출력됨, `Path.glob`의 `**` 미지원, `python-set` 소스는 전체 파싱 대신 리터럴 리더로 읽음 | 크래시 동작이나 Python 문법 전체를 맞춰도 얻는 것이 없음. 게이트가 유효한 데이터와 Python 테스트가 닿는 모든 동작을 덮음 | 잘못된 입력은 문구가 조금 다를 수 있음 | 게이트에 케이스를 추가한 뒤 코드를 확장 |
| D36 | JSON 파서는 컨테이너 중첩을 제한(폐기된 `value.rs`에서는 256단계, D42 이후 128단계). 더 깊은 입력은 잘못된 JSON처럼 실패(`Maximum nesting depth exceeded`, `schema` 발견, 종료 코드 1) | 파서가 재귀형이라 `[` 5000개 중첩에서 스택이 넘쳐 종료 코드 134와 출력 없음 | 유효한 온톨로지 데이터는 몇 단계만 중첩. 256단계보다 깊은 정상 입력은 거부됨 | `MAX_DEPTH`를 올리거나 파서를 명시적 스택으로 이전 |
| D37 | Rust가 유일한 온톨로지 엔진: `ontology/` 아래 Python 스크립트, Python 온톨로지 테스트, 동등성 게이트를 삭제. 모든 Python 테스트 케이스는 `crates/openforge-ontology/tests/`(`rules.rs`, `mutations.rs`, `registry.rs`, `cli.rs`)에 `cargo test` 대응물이 있음. D11, D30(병행 실행), D32를 대체 | 동등성 게이트가 `main`에서 통과함(R1). 엔진 둘은 유지 비용이 두 배이고, 동등성 제약이 자체 JSON 모델과 regex 에뮬레이션(D31, D33)을 강제했음 | Rust 툴체인 없이는 온톨로지를 실행할 수 없음 | git 이력에서 스크립트 복원 |
| D38 | 출력은 평범한 `serde_json`: 보고서는 serde 구조체이고 `serde_json::Value`를 거쳐 `to_string_pretty`로 출력하므로 키가 정렬되며(`BTreeMap`) 목록은 엔진이 정렬. 메시지의 값은 Python `repr`이 아닌 JSON(`"x"`)으로 인용. D31과 D35의 바이트 동등성 부분을 대체 | Python 바이트 동등성이 자체 JSON 모델과 `repr` 에뮬레이션(약 740줄)의 유일한 이유였음 | 메시지 문구가 Python 스크립트와 다름. JSON 소비자는 같은 키와 형태를 봄 | 필요 없음 |
| D39 | `pattern`은 `regex-automata`(`meta::Regex`, 검색 의미, `$`는 끝에서만 일치)로, `source` glob은 `globset`(`*`는 `/`를 넘지 않음, `**` 동작)으로 실행. 둘 다 크레이트의 직접 의존성이며 루트 크레이트의 `globset`을 통해 이미 트리에 있으므로 `cargo tree`에 새 크레이트가 없음. 잘못된 패턴이나 glob은 발견 또는 없는 소스로 처리하고 조용히 통과하지 않음. D33(매처, glob)을 대체 | 자체 매처와 glob은 regex 크레이트를 쓸 수 없던 동안에만 필요했음 | 스키마 패턴의 `\d`, `\s`가 유니코드를 인식 | 스키마를 ASCII 클래스로 고정 |
| D40 | `python-set` 매핑 종류는 최소 리더(약 35줄)를 유지: 최상위 `NAME = {...}`, `[...]`, `(...)`의 평범한 문자열 리터럴과 `#` 주석. 그 외는 오류. `templates/scripts/audit-portfolio.py`의 `VALID_ARCHETYPES`를 읽으며 이 파일은 Python으로 남음 | 매핑은 온톨로지와 감사 스크립트 사이의 parity 검사임. 의존성 트리에 Python 파서가 없음 | 그 파일에 새 리터럴 형태(f-string, 계산된 멤버)가 생기면 리더 확장이 필요하며 크게 실패함 | 집합을 데이터 파일로 이동 |
| D41 | CI는 `rust-quality` 작업(이미 빌드함)에서 clippy 뒤, `cargo test` 앞에 `cargo run -q -- ontology validate`와 `ontology graph`를 실행. `portfolio-validation` 작업은 Python 전용으로 유지 | 작업당 툴체인 하나, 빌드 공유 | 온톨로지 검사가 fmt와 clippy를 기다림 | 단계를 별도 작업으로 이동 |
| D42 | D36의 중첩 제한은 `serde_json`의 재귀 제한(128단계). 더 깊은 입력은 로드 오류(`recursion limit exceeded`), `schema` 발견, 종료 코드 1. D36의 256 제한을 대체 | 파서가 라이브러리 것임. 중첩 `[` 5000개도 스택을 넘치게 하지 못함(테스트가 검증) | 유효한 온톨로지 데이터는 몇 단계만 중첩됨. 128을 넘는 정당한 입력은 거부됨 | 필요 없음 |
| D43 | `openforge ontology export`가 포트폴리오 위키(기본 `wiki/`)를 씀. 프로젝트, capability, 관계 유형, 개념마다 Markdown 페이지 하나와 `index.md`. 각 페이지는 생성되는 사실 블록과 `export`가 그대로 복사하는 설명 블록으로 나뉨. 사실에는 날짜, 커밋 해시, 자주 바뀌는 레지스트리 필드를 넣지 않음. `--check`는 쓰지 않고 차이가 있으면 종료 코드 1. stale 페이지는 보고만 하고 지우지 않음 | 에이전트와 사람이 JSON 파일 대신 작은 페이지 몇 개만 읽음. 엔진이 사실의 유일한 출처로 남고 LLM이나 사람은 설명만 쓰므로 생성된 사실과 검토된 글이 서로를 덮어쓰지 않음. 결정적 출력이라 CI 차이 검사가 가능 | CI가 검사하게 되면 레지스트리나 온톨로지를 바꾼 변경에서 위키도 다시 생성해야 함. stale 페이지는 손으로 지워야 함 | 사실 블록을 없애고 페이지를 손으로 쓰는 문서로 유지 |
| D44 | 온톨로지 리서치 워크플로가 요청 시(`propose_wiki`) 프로젝트 설명 초안을 씀. `scripts/ontology/wiki_narrative.py`는 비었거나, 기본 문구만 있거나, 아직 초안인 설명 블록에만 초안을 쓰고, 모델·저장소·커밋을 밝힌 `Draft (proposed)` 줄로 표시함. API Key가 없는 별도 작업이 `ontology export --check` 뒤 draft Pull Request를 엶 | 빈 페이지 대신 검토할 첫 초안이 생김. 표시 줄이 검토 전 모델 글과 검토된 글을 나누므로 다시 실행해도 검토자의 작업을 지우지 않고 초안만 갱신함. 쓰기 작업은 API Key를 갖지 않고, 사실은 계속 생성됨 | 검토자가 초안 줄을 지워야 하며, 지우지 않으면 다음 실행이 수정을 덮어씀. 실행마다 API 사용료가 듦 | `propose_wiki`를 쓰지 않음. 설명 블록은 쓰인 그대로 남음 |
| D45 | `scripts/ontology/check_wiki_freshness.py`는 초안 설명이 14일 넘게 그대로이거나, 검토된 설명이 마지막 사실 변경보다 오래됐거나, 180일 넘게 그대로이면 경고함. 날짜는 first-parent git 기록에서 가져오고, CI는 warn-only로 실행함 | 사실 블록에 날짜를 넣지 않으면서도(D43) 어떤 글이 낡았을 수 있는지 알 수 있음. 초안이 검토된 것처럼 오래 남지 않음. 저장된 날짜가 아닌 커밋 순서를 쓰므로 관리할 값이 없고 어긋나지 않음 | CI가 전체 기록을 받아야 함. 여전히 맞는 설명도 경고를 없애려면 검토 줄 같은 작은 수정이 필요함 | 옵션으로 기준을 늘리거나 CI 단계를 뺌 |

## 로드맵 (Phase 2와 공리 작업 구현됨, Phase 3-4는 아직 구현되지 않음)

- **Phase 2: 유형 있는 관계 그래프.** 구현됨: 위의 관계 의미, 그래프 검사, 영향 질의 참고.
- **Phase 3: 증거와 계보.** 구체적인 질문이 정해질 때만 시작합니다. 보류된 설계: 이중 시간 모델과 후보 용어 흐름(보류된 설계 참조).
- **Phase 4: AI/MCP 의미 질의.** 소비자가 생길 때만 시작합니다. 첫 소비자는 위키입니다. `export`(D43)가 에이전트가 읽을 생성 페이지를 만듭니다. 그 이상의 질의는 시작하지 않았습니다.
