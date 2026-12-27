# 변경 기록

프로젝트의 주요 변경 사항을 기록합니다.

## [Unreleased]

- 보안: `publish-project-status.yml`의 `build` 작업에 Actions Cache 접근 권한을 주지 않아(`cache-mode: none`) third-party 빌드 코드가 호출 저장소의 Cache를 오염시킬 수 없음. Token이 없는 새 `resolve` 작업이 그 코드가 실행되기 전에 OpenForge Commit과 Artifact 이름을 정하고, `publish`는 Checkout 전에 Artifact를 내려받음. Input, Secret, Permission, 게시 결과는 그대로이며, 호출자는 고정 값을 올리면 적용됨 (#203).
- `oss-agent-toolkit` 등록(Developer Tooling, `developer-tool`): 레지스트리, 유지보수, 버전 매트릭스 항목과 OpenForge의 `standardizes` 간선(제안됨), 읽기 전용 MCP 서버의 `consumes` 간선(구현됨)을 추가. 어휘 변경은 없으며 대시보드와 위키를 다시 생성
- 보안: `publish-project-status.yml`이 `OPENFORGE_STATUS_TOKEN`을 third-party 빌드 코드에 노출하지 않음. `cargo`는 Token 없는 `build` 작업에서 실행하고, 별도 `publish` 작업이 게시 대상 경로에만 Patch를 적용하고, Workflow 자체 Commit의 게시 스크립트를 실행하며 Token은 마지막 Step에만 전달. PR 본문은 빌드에서 온 멘션과 Issue 참조를 무력화하고 60000바이트로 제한. Input·Secret·Permission은 그대로이며, 이전 SHA를 고정한 호출자는 고정 값을 올릴 때까지 노출 상태 유지 (#203).
- pstack(MIT, Lauren Tan)을 정리한 영/한 Engineering Judgment 가이드(아홉 가지 원칙, 증거 보강, Orchestrator 가이드) 추가. 강제되지 않으며 측정된 효과는 아직 없음
- `publish-project-status.yml`과 `refresh-agent-audit.yml`이 실행마다 새 PR을 만들지 않고 열린 자동화 PR을 갱신 (`scripts/publish-automation-pr.py`, Fast-forward만 사용하며 Bot이 아닌 Commit이 있는 PR은 그대로 둠). 이전 SHA를 고정한 호출자는 고정 값을 올릴 때까지 기존 동작 유지 (#203).
- Skill catalog: `verified`/`stable` 항목은 `--verify-remote`와 online `skill-install.py` plan/install/update/snapshot에서 유효한 evidence 내용(`audit-agent-skills.py` 규칙)이 있어야 함. CI는 모든 `main` push와 catalog, 스키마, validator, auditor를 바꾸는 pull request에서 `--verify-remote`를 실행. offline snapshot 설치는 이 catalog 리뷰에 의존하며 그 사실을 출력(#167)
- `scripts/ontology/certify_terms.py` 추가: 유지보수자가 검토한 온톨로지 항목을 certified로 표시할 때 실행(`--by` 필수, 예약 관계 유형 보류 목록, `--expect` 개수 확인, `--dry-run`), 커밋은 하지 않음. 레지스트리 테스트는 모든 항목이 proposed로 남기를 요구하지 않고, 누가·언제를 적은 certified 항목을 허용
- `AGENTS.md`(`CLAUDE.md`가 가져옴)가 포트폴리오 질문에는 `wiki/index.md`를 먼저 읽고, 사실 블록은 손으로 고치지 말고 JSON과 `ontology export`로 바꾸도록 안내
- `scripts/ontology/check_wiki_freshness.py` 추가: 위키 설명·사실 블록의 날짜를 first-parent git 기록에서 가져와, 초안 설명이 14일 넘게 기다리거나, 검토된 설명 뒤에 사실이 바뀌거나, 검토된 설명이 180일 동안 그대로이면 경고함(D45). `portfolio-validation` CI 작업이 전체 기록을 받아 warn-only로 실행
- 온톨로지 리서치 워크플로가 위키 설명 초안을 쓸 수 있음(`propose_wiki`): `scripts/ontology/wiki_narrative.py`가 `wiki/projects/`의 비었거나 아직 초안인 설명 블록에 표시된 초안을 쓰고, API Key가 없는 별도 작업이 `ontology export --check` 뒤 draft PR을 엶(D44). 리서치 실행기는 어휘를 포함한 온톨로지 전체를 넘기고, 저장소마다 ADR·용어집·API 설명을 최대 3개 읽고, Models API에 `line` 필드가 없으면 id로 모델을 고르고, 토큰 한도를 올리고, 거절·실패는 멈추지 않고 기록함(종합 단계가 실패해도 보고서와 초안은 남음). 초안의 코드는 그대로 두고 링크·이미지는 빼며, 쓰기 작업은 빌드 전에 바뀐 파일을 확인함. `docs/ontology-research(-ko).md`도 이에 맞게 다시 씀
- 생성된 포트폴리오 위키를 `wiki/`에 커밋(53페이지, 한/영 README 포함)하고 `rust-quality` CI 작업에 `ontology export --check` 추가. 레지스트리나 온톨로지를 바꾸면 같은 변경에서 위키도 다시 생성해야 함. 자동 상태 PR은 `publish-project-status.yml`이 다시 생성
- `openforge ontology export [--out <dir>] [--check]` 추가: 온톨로지, 그래프, 영향 질의로 포트폴리오 위키 페이지(프로젝트, capability, 관계 유형, 개념마다 한 페이지와 `index.md`)를 생성. 각 페이지의 설명 블록은 내보내기가 덮어쓰지 않음(D43)
- 포트폴리오 버전 matrix(`portfolio/version-matrix.json`), 오프라인 검사기 `templates/scripts/check-version-matrix.py`(`ci.yml`은 warn-only, 매주 도는 `version-matrix-freshness.yml`은 strict), 한/영 [포트폴리오 업그레이드 체계](docs/upgrade-system-ko.md) 절차 추가
- 의존성 (2026-12 갱신): 14일 cooling과 MSRV 1.85 범위 안에서 `Cargo.lock` minor/patch 갱신 (anyhow 1.0.105, clap 4.6.10, http 1.6.0, hyper 1.13.0, cc 1.12.0 등), Actions 고정 버전 `anthropics/claude-code-action` v1.0.291, `ontology-research.yml`의 `actions/upload-artifact` v7.0.2, `actions/setup-go` v7.1.0
- Cargo.lock cooling 검사: 만료된 `--allow`는 해당 버전이 아직 최소 기간 미만일 때만 실패하고, 기간을 채운 뒤에는 경고만 출력. `pin-project-lite 0.2.19` 예외는 2026-12-16까지 유지
- `Cargo.lock` 커밋, Rust 빌드·테스트 `--locked` 적용, 14일 cooldown의 Dependabot `cargo` 항목, lockfile release-age cooling을 검사하는 `scripts/check-cargo-cooling.py` 추가
- 실험적·비규범 Agent Harness 평가 Dataset, 중립적 Comparison CLI, Test, 영/한 Pilot Protocol 추가
- 위험 등급 기반 Change Package와 Requirement, Acceptance Scenario, Task Traceability, Verification Plan, Short-lived Lifecycle 기준 추가
- OpenForge 표준 및 템플릿 초기 구성
