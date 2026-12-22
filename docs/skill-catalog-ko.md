# Skill Catalog (참고용)

[English](skill-catalog.md) | 한국어

`portfolio/skill-catalog.json`(스키마 `schemas/skill-catalog-v1.schema.json`, `openforge-skill-catalog/v1`)은 다른 repository에 있는 재사용 가능한 agent skill의 목록입니다. [ADR-0016](adr/0016-agent-skill-registry-ko.md)의 Phase 1을 구현합니다. 참조 catalog이며 `SKILL.md` 본문을 복사하지 않습니다. 각 skill은 소유 repository에 정확히 하나의 canonical 사본만 둡니다(`docs/agent-skills-ko.md`).

## 참고용 전용 (Class B)

Catalog와 validator는 항목과 검증 결과만 보고합니다. 어떤 필드도 install-ready flag가 아니며, 어떤 repository나 도구도 catalog의 `trusted` 평가를 강제해서는 안 됩니다. 소비자가 이를 강제하는 순간 Class D가 되어 Change Package가 먼저 필요합니다(ADR-0016 D6). Catalog에서의 설치, 업데이트, 롤백, 검증은 [Skill 배포](skill-distribution-ko.md)의 Phase 2 개념 증명이며 catalog 자체는 참고용으로 유지됩니다.

## 항목 필드

`id`(`<repo>/<skill>`), `repository`, `path`(`.agents/skills/<name>/SKILL.md`), `commit`(불변 40자 hex SHA, branch/tag 거부), `skill_md_sha256`, `tree_sha256`, `version`, `maturity`(`draft`, `verified`, `stable`, `deprecated`; `docs/agent-skills-ko.md` 기준), `scope`, `owner`, `evidence`(pin된 commit의 `.agents/skill-evals/<skill>.json` 또는 `null`), 선택 `license`, 선택 `revoked`(`reason`, `date`, `approver`). 항목은 `id` 순으로 정렬합니다. 값은 pin된 commit의 skill frontmatter에서 가져오며 임의로 만들지 않습니다. 항목은 수동으로만 갱신하고 자동 갱신하지 않습니다.

## Canonical tree digest

`tree_sha256`은 skill 디렉터리 아래 모든 파일을 대상으로 합니다. 상대 POSIX 경로를 UTF-8 바이트 순으로 정렬하고, 파일마다 `<path>\0<x|->\0<파일 바이트의 sha256 hex>\n` 한 줄을 만듭니다. `x`는 git mode `100755`, `-`는 `100644`입니다. digest는 이어 붙인 줄 전체의 sha256 hex입니다. Symlink, submodule 등 다른 파일 유형은 거부합니다. `skill_md_sha256`은 `SKILL.md` 하나의 sha256입니다. 재현: `python3 templates/scripts/validate-skill-catalog.py --compute <owner/repo> <commit> <SKILL.md 경로>`.

## 검증

- Offline(기본값, CI가 모든 push와 pull request에서 실행, 네트워크 없음): 스키마 형태, 40자 hex pin, 중복 또는 불일치 id, evidence 없는 `verified`/`stable`, 참고용 평가. `python3 templates/scripts/validate-skill-catalog.py`
- Remote(`gh`와 네트워크 필요; 로컬에서는 선택, CI는 모든 `main` push와, catalog, 스키마, 이 validator, `audit-agent-skills.py`를 바꾸는 pull request에서 실행; 실패가 merge를 막는 것은 CI job `portfolio-validation`이 required check인 경우뿐): `--verify-remote`는 pin된 commit에서 각 skill을 다시 가져와 두 digest를 재계산하고 evidence 파일이 존재하며 해당 skill을 가리키는지 확인합니다. Revoke되지 않은 `verified`/`stable` 항목의 evidence는 `audit-agent-skills.py`의 내용 규칙(스키마 버전, 일치하는 `skillVersion`, `freshSession: true`, runtime, 참조를 갖춘 통과 상태의 happy path와 edge/failure case, 통과한 deterministic check, `verifiedAt`)도 통과해야 하고, 참조와 명령은 비어 있지 않은 문자열이어야 하며, 1 MiB 이하여야 합니다. 명령은 해석하거나 실행하지 않습니다. evidence 오류는 항목당 최대 10개와 나머지 개수를 표시합니다. 불일치, 유효하지 않은 evidence, fetch 실패는 fail closed입니다.

평가값 `trusted`는 maturity가 `verified` 또는 `stable`이고, evidence가 있고, revoke되지 않았을 때만 true입니다. Digest 일치나 pin된 commit에서 evidence 파일의 유효성은 보증하지 않습니다(둘 다 remote 검사가 확인합니다). 참고 정보로만 취급하며 승인 근거로 쓰지 않습니다.
