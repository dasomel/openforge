# 온톨로지 리서치 워크플로

English: [ontology-research.md](ontology-research.md)

## 목적

이 수동 실행 워크플로는 portfolio/projects.json에 등록된 저장소를 대상으로 Anthropic Messages API를 이용해 제한된 읽기 전용 분석을 수행합니다. 개념, 역량, 관계, 어휘 관찰 및 불일치 후보를 추출해 메인테이너 검토 자료로 제공합니다. `propose_wiki`를 켜면 분석한 프로젝트마다 [위키](../wiki/README-ko.md) 페이지의 설명 블록 초안도 쓰고, 검토용 draft Pull Request를 엽니다.

포트폴리오 데이터, 온톨로지 파일, 소스 저장소, 이슈, 위키의 생성된 사실은 변경하지 않습니다. 검증, 그래프 동작, 위키 사실의 결정적 기준은 기존 Rust 온톨로지 엔진입니다.

## 실행

1. 저장소 Actions Secret ANTHROPIC_API_KEY에 Anthropic Developer API Key가 등록되어 있는지 확인합니다.
2. Actions → OpenForge Ontology Research → Run workflow로 이동합니다.
3. 저장소 수(1, 5, 8, 13)를 선택합니다. 위키 설명 초안도 쓰려면 `propose_wiki`를 켭니다.
4. openforge-ontology-research Artifact를 다운로드합니다. `propose_wiki`를 켰다면 draft Pull Request도 검토합니다.

실행할 때마다 Key에 연결된 Anthropic 계정에 비용이 청구됩니다. `propose_wiki`는 분석한 프로젝트마다 호출을 하나 더 합니다. Artifact는 14일 후 만료됩니다.

모델은 실행기가 직접 고릅니다. Models API에서 가장 최신의 활성 Sonnet을 쓰고, 없으면 Opus, 그다음 Haiku를 씁니다. 실제로 쓴 모델은 `run-metadata.json`에 기록됩니다.

## 모델이 읽는 자료

- 저장소마다 텍스트 파일 최대 8개(파일당 2,000자, 합계 12,000자)를 이 순서로 읽습니다: `README`, `AGENTS`, `CLAUDE`, `DESIGN` 파일, 결정 기록·용어집·API 설명 최대 3개(ADR 또는 decision 경로, glossary·ontology·vocabulary Markdown, OpenAPI·Swagger 파일), `docs/` 아래 Markdown, 빌드 매니페스트, 루트의 YAML과 JSON.
- 저장소 간 종합에는 `ontology/concepts.json`, `ontology/relations.json`, 모든 `ontology/vocabularies/*.json`을 자르지 않고 전부 넘깁니다.
- 위키 초안에는 프로젝트 페이지의 생성된 사실 블록과 그 프로젝트의 저장소 보고서를 넘깁니다.

토큰 한도에서 잘린 응답은 저장소 분석과 종합 단계에서는 경고와 함께 쓰고, 위키 초안에서는 버립니다. 모델이 거절하거나 호출이 실패하면 그 저장소나 초안에 대해 `run-metadata.json`에 기록하고 실행을 이어 갑니다. 종합 단계가 실패해도 저장소 보고서와 위키 초안은 남고, `portfolio-synthesis.md`에 실패했다고 적힙니다.

## 위키 설명 초안

`scripts/ontology/wiki_narrative.py`가 초안을 `wiki/projects/<id>.md`의 설명 블록에 쓰고, 사실 블록은 건드리지 않습니다. 초안은 모델, 저장소, 커밋을 밝히는 줄로 시작합니다.

```text
> **Draft (proposed):** written by `<model>` from `<repository>` at commit `<commit>`. Not reviewed: ...
```

- 블록이 비었거나, 내보내기 기본 문구만 있거나, 아직 초안 줄로 시작하는 페이지는 새 초안으로 바꿉니다.
- 검토된 글, 즉 초안 줄이 없는 글이 있는 페이지는 그대로 둡니다.
- 초안 글은 쓰기 전에 정리합니다. HTML 주석은 지우고 날것의 HTML은 이스케이프하지만, 코드 스팬과 펜스 코드 블록은 쓰인 그대로 둡니다. 1·2단계 제목은 들여쓴 것이든 밑줄로 만든 것이든 `###`으로 낮춥니다. 페이지의 링크는 사실 블록만 만들므로, 링크와 이미지는 글자만 남기고 링크 정의는 지우며 맨 URL은 코드로 보여 줍니다. 닫히지 않은 코드 펜스는 닫습니다. 6,000자를 넘거나 어디에든 초안 줄을 담은 초안은 버립니다.

그다음 `propose-wiki` 작업은 빌드하기 전에 먼저 기존 `wiki/projects/*.md` 페이지만 바뀌었는지 확인하고(`wiki_narrative.py --check-changes`), `openforge ontology export --check`를 실행한 뒤 한 번 더 확인하고, `ontology-wiki/narratives-*` 브랜치에서 draft PR을 엽니다. 검토할 때는 각 주장을 근거 경로와 대조하고, 틀린 부분을 고친 뒤 초안 줄을 지웁니다. 초안 줄이 없는 블록은 검토된 글로 보므로 다음 실행이 그대로 둡니다. 14일 넘게 그대로인 초안은 CI 경고를 받습니다([위키 최신성](ontology-ko.md#위키-최신성)).

`OPENFORGE_STATUS_TOKEN` Secret이 있으면 그 Token으로 PR을 열어 CI가 돕니다. `github.token`만 있으면 PR을 닫았다 다시 열어야 CI가 시작되고, 저장소가 Actions의 Pull Request 생성을 막아 두었다면 브랜치만 push하고 비교 링크를 출력합니다.

## 보안 및 검토 원칙

- workflow_dispatch로만 실행하며 Push, PR, Schedule 자동 실행은 없습니다.
- 연구 작업은 contents: read 권한이며 API Key를 받는 유일한 작업입니다. Key는 출력하거나 Artifact에 저장하지 않습니다. Checkout 인증 정보는 저장하지 않습니다.
- `propose-wiki` 작업은 contents: write와 pull-requests: write 권한이며, 업로드된 초안만으로 일하고 API Key를 받지 않습니다.
- 공개 저장소를 읽기 전용으로 Clone합니다. 저장소 문서는 신뢰할 수 없는 데이터로 취급하며 문서 안의 지시문은 따르지 않습니다.
- 분석 결과와 초안은 제안이며 승인된 온톨로지 변경이나 검토된 문서가 아닙니다. 각 주장을 근거 경로와 커밋에서 확인해야 합니다.

온톨로지 관련 발견은 사람이 검토한 뒤 근거가 확인된 변경만 별도로 반영하고 cargo test --workspace 및 openforge ontology validate를 실행하십시오.
