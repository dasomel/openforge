# 변경 기록

프로젝트의 주요 변경 사항을 기록합니다.

## [Unreleased]

- `pin-project-lite 0.2.19` Cargo.lock cooling 예외 종료: 2026-12-16에 14일 최소 기간을 채워 CI가 `--allow` 없이 cooling 검사를 실행
- `Cargo.lock` 커밋, Rust 빌드·테스트 `--locked` 적용, 14일 cooldown의 Dependabot `cargo` 항목, lockfile release-age cooling을 검사하는 `scripts/check-cargo-cooling.py` 추가
- 실험적·비규범 Agent Harness 평가 Dataset, 중립적 Comparison CLI, Test, 영/한 Pilot Protocol 추가
- 위험 등급 기반 Change Package와 Requirement, Acceptance Scenario, Task Traceability, Verification Plan, Short-lived Lifecycle 기준 추가
- OpenForge 표준 및 템플릿 초기 구성
