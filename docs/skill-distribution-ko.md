# Skill 배포 (Phase 2 개념 증명)

[English](skill-distribution.md) | 한국어

`templates/scripts/skill-install.py`는 [Skill Catalog](skill-catalog-ko.md)에 pin된 skill을 하나의 대상 repository에 설치, 업데이트, 롤백, 검증합니다. [ADR-0016](adr/0016-agent-skill-registry.md)의 Phase 2(D4)를 Class D 변경(D6)으로 구현합니다. 유지보수자가 직접 실행하는 CLI이며, 어떤 것도 자동으로 호출하지 않고, CI가 쓰기 권한으로 실행하지 않으며, 병합해도 어디에도 설치되지 않습니다. Python 3 표준 라이브러리만 사용하고, 기본 fetcher는 `repository@commit`의 읽기 endpoint에 `gh`를 씁니다. Digest, 스키마, evidence 규칙을 `validate-skill-catalog.py`에서 import하고 이 스크립트는 `audit-agent-skills.py`를 불러오므로 세 스크립트(와 validator가 기대하는 경로의 `schemas/skill-catalog-v1.schema.json`)를 함께 복사합니다.

## 신뢰 모델

- 신뢰 기준점: 로컬 catalog 파일(`--catalog`, 기본값은 이 repository의 `portfolio/skill-catalog.json`)이며 진본성은 git 리뷰가 보증합니다. 도구는 catalog를 네트워크로 가져오지 않습니다. 서명과 attestation은 구현하지 않았습니다(후속).
- Catalog의 `repository@commit` pin만 가져옵니다. 두 digest(`skill_md_sha256`, `tree_sha256`, [정규 tree digest](skill-catalog-ko.md))를 가져온 바이트로 다시 계산한 뒤에야 쓰고, 게시 직전에 staging된 바이트로 다시 계산합니다.
- 가져온 내용은 데이터입니다. 실행하지 않으며 skill의 hook이나 스크립트도 실행하지 않습니다.
- 신뢰하지 않는 입력: catalog, fetcher 응답, snapshot, 대상 파일시스템.

## 명령

복사 설치: 기본 `--catalog`는 스크립트 위치 기준(`<repo>/portfolio/skill-catalog.json`)으로 해석되므로, 스크립트를 `<repo>/scripts/` 같은 다른 구조로 복사하면 저장소 밖을 가리킬 수 있습니다. 복사 설치에서는 항상 `--catalog`를 명시하세요. 모든 명령은 사용 중인 카탈로그의 절대 경로를 출력하므로 잘못된 기본값을 확인할 수 있습니다.

모든 명령은 `--target DIR`(기본값 `.`)과 `--catalog FILE`을 받습니다.

| 명령 | 효과 |
|---|---|
| `plan --id <repo>/<skill>` | 읽기 전용. repository, commit, digest, maturity, evidence, 참고용 trusted 평가, 쓸 파일(경로, 크기, 실행 비트), 권한 공개를 출력합니다. 설치가 거부될 경우 종료 코드 1. |
| `install --id ... --yes` | 공개 내용을 보여준 뒤 `.agents/skills/<name>/`에 설치합니다. `--yes`(또는 대화형 `y`)가 필요합니다. |
| `update --id ... [--approve-commit <sha>]` | 설치된 skill을 catalog가 현재 pin한 commit으로 옮깁니다. 이전/새 commit과 digest, 파일 단위 diff(추가/삭제/변경, 실행 비트 변경), 권한 공개를 출력합니다. 새 commit과 같은 `--approve-commit`이 없으면 dry run(종료 코드 2)입니다. |
| `rollback --id ...` | `.agents/.skill-backup/<name>/`의 직전 세대를 lock과 대조해 다시 검증한 뒤 복원합니다. |
| `verify` | 읽기 전용. 설치된 skill을 lock과 다시 해시하고 현재 catalog로 재평가합니다. |
| `snapshot --id ... --out DIR\|FILE.tar` | 오프라인용 catalog 부분집합, pin된 tree, manifest를 내보냅니다. |

옵션: `--allow-untrusted`(plan, install, update, snapshot), `--from-snapshot PATH`(plan, install, update). 종료 코드: `0` 성공, `1` 거부/실패/`verify` 발견, `2` 사용법 오류 또는 `update` 승인 대기.

### 신뢰 gate

- Revoke된 항목은 install, update, snapshot, rollback 모두 항상 거부되며 override가 없습니다.
- 참고용 평가를 통과하지 못한 항목(maturity `draft`/`deprecated`, evidence 없음)은 `--allow-untrusted` 없이는 거부됩니다. 허용하면 `install`과 `update`는 lock에 `trusted: false`와 사유를 기록하고 `verify`는 계속 `UNTRUSTED`를 보고합니다. `trusted: true`는 평가를 통과하고, 가져올 때 digest가 일치하며, online 출처에서는 pin된 commit의 evidence가 [remote evidence 검사](skill-catalog-ko.md#검증)를 통과한 경우에만 기록됩니다. 도구 안에는 기록을 trusted로 올리는 경로가 없고, `verify`는 lock을 믿지 않고 catalog로 trust를 다시 계산합니다.
- Online에서 `plan`, `install`, `update`, `snapshot`은 이 evidence를 읽습니다. 없거나 유효하지 않거나 읽을 수 없으면 `--allow-untrusted` 없이는 거부합니다. 이 flag를 쓰면 `install`과 `update`는 `trusted: false`로 기록하지만, `snapshot`은 snapshot에 기록이 남지 않으므로 `WARNING`만 출력합니다. 그 snapshot의 오프라인 설치는 로컬 catalog만으로 신뢰를 판단하므로 `trusted: true`가 기록될 수 있습니다. `trust_reason`은 `evidence checked at the pinned commit` 또는 `evidence not re-checked (offline snapshot)`로 끝나며, 이전 기록에는 둘 다 없습니다. Snapshot에는 evidence가 없으므로 `--from-snapshot`을 쓰는 `plan`, `install`, `update`는 다시 검사하지 않고 그 사실을 출력합니다. 신뢰는 로컬 catalog의 리뷰에 의존합니다. 이 repository의 CI는 [remote 검사](skill-catalog-ko.md#검증)로 catalog를 확인하지만, merge를 막는 것은 `portfolio-validation` job이 required check인 경우뿐입니다. 다른 `--catalog`를 쓰면 자체 `--verify-remote` gate가 필요합니다. `rollback`과 `verify`는 evidence를 다시 읽지 않고 설치 시점에 기록한 판단에 의존하며, 이 검사 이전에 기록된 항목은 evidence를 검사하지 않은 것입니다.
- 업데이트는 암묵적으로 일어나지 않으며, revoke 단위는 catalog 항목(`id`)입니다. Revoke된 항목은 그 id의 모든 commit을 막습니다.

### 권한 공개

`plan`, `install`, `update`가 보여줍니다: SKILL.md frontmatter의 `allowed-tools` 원문, 실행 비트/스크립트 유사 파일, SKILL.md 외 파일, 네트워크/자격 증명 참조 휴리스틱. 이는 참고용 안내이며 권한 경계나 안전 판정이 아닙니다(`allowed-tools`는 보안 통제가 아님, [Agent Skills](agent-skills-ko.md) 참고). 통제 수단은 파일을 읽은 사람이 입력하는 `--yes`입니다. `.claude/skills` adapter는 쓰지 않으며, 런타임이 필요로 하면 직접 추가합니다.

### 파일시스템 안전

Symlink, 일반 파일이 아닌 항목, 절대 경로나 `..` 경로, 대소문자/Unicode 충돌 경로, 파일이자 디렉터리인 경로, 과대한 tree는 거부합니다. Lock에 기록되지 않은 기존 `.agents/skills/<name>/`은 덮어쓰지 않습니다(단일 정본 규칙). `.agents`, `.agents/skills`, `.agents/.skill-backup`은 symlink가 아닌 실제 디렉터리여야 합니다. 쓰기는 같은 파일시스템의 `.agents/.staging-*`에서 준비한 뒤 rename으로 게시하며, 실패하면 이전 상태로 되돌립니다. 중단된 실행이 남긴 staging 디렉터리는 다음 쓰기 명령이 삭제하고 알립니다. 복원 자체가 실패하면 staging 디렉터리를 `.agents/.recovery-<UTC 시각>-<rand>`로 이름을 바꾸고(원본 tree는 `old/`에 있음) 오류 메시지에 그 경로를 표시하며, 이후 어떤 실행도 이를 삭제하지 않습니다. 수동으로 복구한 뒤 삭제하세요. `old/`나 `oldbak/`를 담은 `.staging-*` 디렉터리는 자동 삭제하지 않고 쓰기 명령이 거부합니다. 잔여 위험은 마지막 rename을 노리는 동시 로컬 공격자이므로 신뢰할 수 있는 checkout에서 실행하세요.

## Lockfile

`.agents/skills.lock.json`, `schema_version: openforge-skill-lock/v1`(다른 버전은 거부). `skills`는 skill 디렉터리 이름을 `id`, `repository`, `commit`, `skill_md_sha256`, `tree_sha256`, `version`, `maturity`, `trusted`, `trust_reason`, `installed_at`, `source`(`gh` 또는 `snapshot`), `files`(`path -> {sha256, exec}`), `previous`(`previous`가 없는 같은 레코드 또는 `null`)로 매핑합니다. Lock은 skill과 함께 commit합니다. `.agents/.skill-backup/`은 `.gitignore`에 추가하세요. 도구는 안내만 출력하고 `.gitignore`를 수정하지 않습니다. 한 세대만 보관하며 더 긴 이력은 git이 담당합니다.

## 오프라인 snapshot

`snapshot`은 `catalog.json`, `manifest.json`(`openforge-skill-snapshot/v1`, 파일별 sha256과 실행 비트), `skills/<id>/...`를 디렉터리 또는 `.tar`로 씁니다. `--from-snapshot`은 snapshot만 읽고(fetcher 미사용), tar 멤버를 메모리에서만 읽으며, 누락/추가 파일, link나 특수 멤버, digest 불일치, manifest와 catalog 불일치에서 fail closed합니다. Snapshot은 무결성만 검사하며 인증되지 않습니다. Snapshot을 고쳐 쓸 수 있는 사람은 그 안의 catalog도 고칠 수 있으므로 snapshot은 신뢰를 제공하지 않습니다. 신뢰 평가, revoke, `--approve-commit` pin은 항상 로컬 catalog(`--catalog`, 기본값 `portfolio/skill-catalog.json`)에서 오며, snapshot은 바이트만 제공합니다. Snapshot의 catalog 부분집합은 pin된 내용(commit과 digest)에서 로컬 catalog와 일치해야 하고 아니면 fail closed합니다. `rollback`이 복원하는 직전 세대는 현재 catalog가 보증하지 않으므로 "현재 catalog에 pin되지 않음"으로 보고하고, catalog가 정확히 그 내용을 여전히 pin하고 평가를 통과하지 않는 한 `trusted: false`로 기록하며, `verify`는 UNPINNED로 보고합니다. `verify`는 lock 키가 catalog의 skill 이름과 다른 경우도 보고합니다.

## Revoke 운영 절차

1. 리뷰된 변경으로 catalog 항목에 `revoked`(`reason`, `date`, `approver`)를 기록합니다.
2. 각 사용 repository에서 `skill-install.py verify`를 실행합니다. `REVOKED`(해당 시 `UNPINNED`/`DIGEST-DRIFT`/`UNTRUSTED`)를 종료 코드 1로 보고합니다.
3. `.agents/skills/<name>/`과 lock 항목(및 backup 디렉터리)을 직접 제거하거나 revoke되지 않은 새 pin으로 `update`합니다. Revoke된 항목으로의 install, update, rollback은 거부됩니다.

## 배포와 호환성

추가만 하는 변경입니다: 새 스크립트, 테스트, 문서, 그리고 선택적인 downstream lock 파일. Downstream 도입은 repository별 별도 유지보수자 결정입니다. 도구를 제거하려면 PR을 revert하고, skill별로는 `rollback` 또는 디렉터리와 lock 항목 삭제를 사용합니다. Catalog 스키마 버전이 바뀌면 도구가 명확히 실패합니다. 범위 밖: 서명/attestation, `.claude/skills` adapter, MCP 탐색(Phase 3), 자동 또는 예약 업데이트.
