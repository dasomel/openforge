# 온톨로지 리서치 워크플로

English: [ontology-research.md](ontology-research.md)

## 목적

이 수동 실행 워크플로는 portfolio/projects.json에 등록된 저장소를 대상으로 Anthropic Messages API를 이용해 제한된 읽기 전용 분석을 수행합니다. 개념, 역량, 관계, 어휘 관찰 및 불일치 후보를 추출해 메인테이너 검토 자료로 제공합니다.

포트폴리오 데이터, 온톨로지 파일, 소스 저장소, 이슈, 풀 리퀘스트 또는 브랜치는 변경하지 않습니다. 검증과 그래프 동작의 결정적 기준은 기존 Rust 온톨로지 엔진입니다.

## 실행

1. 저장소 Actions Secret ANTHROPIC_API_KEY에 Anthropic Developer API Key가 등록되어 있는지 확인합니다.
2. Actions → OpenForge Ontology Research → Run workflow로 이동합니다.
3. 저장소 수(13, 8, 5)를 선택하고 API Workspace에서 사용할 수 있는 Anthropic 모델 ID를 입력합니다.
4. openforge-ontology-research Artifact를 다운로드합니다.

기본 모델은 claude-sonnet-4-5-20250929이며 Artifact는 14일 후 만료됩니다.

## 보안 및 검토 원칙

- workflow_dispatch로만 실행하며 Push, PR, Schedule 자동 실행은 없습니다.
- GitHub 권한은 contents: read이며 Checkout 인증 정보는 저장하지 않습니다.
- 공개 저장소를 읽기 전용으로 Clone합니다. API Key는 분석 단계에만 주입하며 출력하거나 Artifact에 저장하지 않습니다.
- 저장소 문서는 신뢰할 수 없는 데이터로 취급하며 문서 안의 지시문은 따르지 않습니다.
- 분석 결과는 제안이며 승인된 온톨로지 변경이 아닙니다. 각 주장을 근거 경로와 커밋에서 확인해야 합니다.
- 포트폴리오, 온톨로지, 이슈, 풀 리퀘스트 또는 소스 저장소를 변경하지 않습니다.

사람이 검토한 뒤 근거가 확인된 변경만 별도 반영하고 cargo test --workspace 및 openforge ontology validate를 실행하십시오.
