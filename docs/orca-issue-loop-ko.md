# ORCA 이슈 루프: Claude 중심 OSS 개발 루프

상태: Draft, Class C(로컬 worktree에 쓰기 권한을 가진 코딩 에이전트를 실행하는 로컬 자동화). 활성화 전 검토한다. 루프는 merge, 이슈 close, 배포를 하지 않으며 downstream 표준·템플릿은 변경하지 않는다.

목표: ORCA(Orca 앱의 `orca` CLI)로 `portfolio/projects.json` 저장소들의 열린 GitHub 이슈를 계속 처리한다. 발견, 우선순위화, worker 에이전트의 옵션 평가와 권장안 문서화, 구현, 테스트, 검증 후 다음 이슈로 넘어간다.

## 설정과 사용

Python 3(표준 라이브러리만), `gh`, `orca`, 사용할 에이전트 CLI(`codex`, `agy`, `claude`, `copilot`)가 필요하다. 각 저장소는 Orca에 등록되어야 한다(표시 이름 또는 디렉터리 이름으로 매칭하며 `repo_map`으로 재정의). 진입점은 `scripts/orca-loop/orca-loop.py`이고 `scripts/orca-loop/config.example.json`을 복사해 `--config`로 지정한다. 상태는 `${XDG_STATE_HOME:-~/.local/state}/openforge/orca-loop/`에 저장된다(`--state-dir`로 변경).

```sh
python3 scripts/orca-loop/orca-loop.py models          # 후보·쿼터·현재 선택(읽기 전용)
python3 scripts/orca-loop/orca-loop.py plan            # 순위 큐와 제외 사유(읽기 전용)
python3 scripts/orca-loop/orca-loop.py tick --dry-run  # 다음 tick이 할 일 표시, 변경 없음
python3 scripts/orca-loop/orca-loop.py run --interval 60   # 포그라운드 루프, 또는:
python3 scripts/orca-loop/orca-loop.py install-automation  # Orca가 15분마다 `tick` 실행(아래 참고)
python3 scripts/orca-loop/orca-loop.py status | reset-model <agent[/model]> | unblock <owner/repo#N>
```

tick 동작: 각 `tick`은 짧은 한 단계만 수행하고 종료한다(D2). 에이전트·테스트 실행은 분리된 프로세스(별도 세션, 로그 파일, 종료 코드 파일)이며 pid와 함께 상태에 기록되므로, 재시작 후 새 프로세스의 tick도 상태만 읽어 폴링한다. Orca는 precheck가 `tick --precheck`인 automation으로 tick을 예약한다. precheck는 항상 비정상 종료(`--dry-run`일 때도)하므로 Orca가 에이전트 실행을 소모하지 않는다. `install-automation`은 automation을 이 체크아웃에 `--workspace path:<checkout>`으로 연결하고(`--repo` 대상은 실행마다 새 worktree를 만든다), `gh`·`agy`·`codex`가 로그인 PATH에 있도록 precheck를 `zsh -lc '<command>'`로 감싸며, 멱등적이다: 이름이 `orca-loop`인 automation이 이미 있으면 거부한다(먼저 `uninstall-automation`). `run`과 `tick`은 tick마다 예외를 잡아 `tick_error` 이벤트를 기록하고 `run`은 계속, `tick`은 exit 1로 종료하며, `run`은 tick 사이에 최소 1초 대기한다.

- 신뢰 게이트(보안): 이슈 본문은 에이전트 입력이 되므로 작성자가 `trusted_authors`(기본: `gh api user -q .login`으로 확인해 상태에 캐시한 GitHub 로그인)에 있거나 `trust_labels`(기본 `ai-ready`; 라벨 부여에는 저장소 triage 권한이 필요하므로 관리자의 보증이다) 라벨이 있는 이슈만 처리한다. 나머지는 `plan`/`tick --dry-run`에서 `untrusted author`로 표시되고 매 발견마다 다시 평가하며 상태에 저장하지 않는다. 로그인을 확인할 수 없으면 라벨 외에는 아무도 신뢰하지 않는다. 프롬프트 인젝션 위험을 줄일 뿐 없애지는 못한다(신뢰한 작성자도 악성 텍스트를 붙여 넣을 수 있다).
- 우선순위: 라벨, `[P0]`-`[P3]` 제목 표기, 키워드로 심각도(critical > high > medium > low; 제목의 "security"·"crash" 같은 키워드만으로는 high까지만 올라가며 critical은 라벨이나 `[P0]`이 필요)를 정하고, 같은 심각도에서는 보안, 다른 이슈를 많이 막는 이슈, 반응/댓글 수, 오래된 순이다. 열린 `blockedBy`, `blocked by #1, #2 and #3` / `depends on #N` 줄(인용 `>` 줄은 무시)이 있으면 차단되고, skip 라벨·기존 PR(`claude/issue-N`, `orca-loop/issue-N`, 기록된 worktree 브랜치 head)·다른 쪽에 연결된 Orca workspace(루프 자신의 worktree는 무시하고 재사용)·다른 담당자(설정되었거나 확인된 로그인은 "다른 사람"이 아님)는 건너뛴다. `has_pr`, `skipped`, `failed` 이슈는 `updatedAt`이 바뀌면 다시 평가한다. 목록 조회는 `--limit 1000`이며 그 이상은 보이지 않는다. 선택된 이슈는 worktree를 만들기 전에 `gh issue view`로 다시 조회해 닫혔으면 건너뛰고, 목록 조회가 실패한 저장소는 마지막 캐시를 유지한다. 매 선택마다 재발견하므로 새 critical 이슈는 현재 이슈가 끝난 뒤 가장 먼저 처리되며, 진행 중인 이슈는 중단하지 않는다.
- 호출마다 모델 선택: 모델은 `orca agent models`에서 가져오고(코드에 ID 없음) 거부/legacy 모델은 제외하며, 비Claude 모델이 Claude보다 먼저(Claude는 마지막 대안) 선택된다. 각 그룹 안에서 경량 모델(`light_model_patterns`, 예: "easier tasks", flash, mini)은 critical/high 이슈에서는 고성능 모델 뒤, low 이슈에서는 앞에 온다. 쿼터는 읽기 전용으로 조회하고(`agy usage`, 최신 codex 세션의 rate-limit 스냅샷과 리셋이 아직 남은 마지막 `usage_limit` 오류, 선택적 Claude statusline 스냅샷; 키체인·OAuth 접근 없음) 알 수 없으면 적격으로 보고 실패 시 반응적으로 처리한다.
- 오류: quota(모델 그룹을 리셋까지 쿨다운, 시도 횟수에 미포함), transient(`transient_backoff_s`부터 지수 백오프, `max_attempts`에는 포함되지 않고 별도로 `max_transient`(기본 10)로 제한. 같은 에이전트 그룹에서 3회 연속이면 그 그룹을 `transient_cooldown_s` 동안 쿨다운. 사라진 프로세스도 transient), auth/config(에이전트 또는 모델을 `reset-model`까지 비활성화, 미포함). 에이전트가 읽은 코드·로그를 그대로 출력하므로 출력의 끝부분(마지막 60줄/6000자)만 오류 형태의 문구로 분류한다. exit 0은 끝부분에 `AGY_ERROR`/`ERROR:` 줄이 없으면 성공이다(`agy`는 쿼터 오류도 exit 0으로 보고). `claude --output-format json` 출력은 마지막 JSON 객체로 읽는다. 리셋 시각은 epoch, ISO, 상대("in 2 hours"), 시계("3pm"), 날짜("Jan 1st, 2027 9:18 AM") 형식을 해석하며 이미 지난 리셋은 알 수 없음으로 보고 지수 백오프한다.
- 일시정지(D3): 적격 모델이 하나도 없으면 알려진 가장 이른 리셋까지(없으면 30분~6시간 지수 백오프) 일시정지를 저장하고 그동안 아무 모델도 호출하지 않으며, 이후 같은 이슈를 이어서 처리한다.
- 검증(D5): worker는 스키마에 맞는 `.orca-loop/result.json`(옵션, 근거가 있는 선택안, 테스트)을 작성해야 한다. 루프는 새 커밋 1개 이상과 깨끗한 작업 트리를 확인한 뒤 저장소 테스트 명령(설정 또는 자동 감지)을 직접 다시 실행한다. 테스트 명령이 없으면 성공이 아니라 `partial`로 기록한다.
- 재시작 안전성: worktree 생성 직후와 프로세스 spawn 직후(시퀀스 번호 먼저)에 상태를 저장하고, 실행 전에 이전 `.orca-loop/result.json`과 실행 파일을 삭제하며, 신호는 pid와 시작 시각이 일치할 때만 보내고(TERM 후 10초 뒤 KILL), spawn 실패는 횟수에 포함되는 실패 시도이며, 손상된 `state.json`은 `state.json.corrupt-<ts>`로 옮기고 `history.jsonl`에서 done/has_pr를 복원한다. worktree 생성 실패는 해당 이슈만 백오프하고 다음 이슈로 진행하며, 선택 중 gh/orca/git 오류는 tick이 죽는 대신 루프 전체를 백오프한다.
- 기록: `state.json`(이슈 상태, 모델/effort/분류/로그 경로가 있는 시도, 선택한 해법, 테스트 결과, 사용 횟수)과 추가 전용 `history.jsonl`.

## 영향과 경계

- 소스/런타임/빌드/릴리스: `scripts/orca-loop/`의 표준 라이브러리 전용 스크립트와 `tests/`의 orca-loop 테스트만 추가하며 Rust, 템플릿, workflow, portfolio 데이터는 변경하지 않는다.
- 게시(D4): 기본값은 `local`이며 worker는 Orca worktree 브랜치에 커밋만 하고 push하지 않는다. `publish: "draft-pr"`는 선택 사항이며 이때만 push와 `Related to #N`이 포함된 `gh pr create --draft`를 허용한다. worker에게 merge, 이슈 close/라벨 변경, 배포, CI·자격 증명 변경을 금지하도록 지시하지만 프롬프트 규칙은 강제 sandbox가 아니다.
- 보안: 이슈 본문은 신뢰할 수 없는 데이터로 표시해 전달하고 위 신뢰 게이트로 걸러낸다. 에이전트는 설정된 명령 템플릿의 권한으로 무인 실행된다. 기본값의 트레이드오프: 연결된 worktree는 메인 저장소의 git 디렉터리에 커밋하므로 템플릿이 `{git_common_dir}`(`git rev-parse --git-common-dir`)를 쓰기 가능으로 추가한다. `codex`는 네트워크가 허용된 `--sandbox workspace-write`, `claude`는 `--permission-mode bypassPermissions`(`acceptEdits`는 헤드리스에서 Bash를 거부해 테스트를 실행할 수 없다), `agy`는 `--dangerously-skip-permissions`로 실행되므로 사실상 사용자 권한의 무제한 셸 접근이다. 신뢰하는 머신·저장소·이슈 작성자에서만 실행하고, 더 엄격한 sandbox가 필요하면 `agent_commands` 템플릿을 조이되 차단되는 실행이 늘어남을 감수한다.
- 오프라인/downstream: 선택적 로컬 도구이며 기본 CI 작업이나 downstream 템플릿 변경은 없다.

## 수용 기준과 증거

- [x] `python3 -m unittest tests.test_orca_loop tests.test_orca_loop_fixes`: 38 + 51개 테스트 OK, 완전 오프라인(가짜 runner·시계. 첫 모듈은 우선순위, 중복 방지, 쿼터/Claude 대체, 일시정지/재개, 재시작, 분류, 검증, 이슈 3개 end to end, 두 번째 모듈은 fix round 1 항목별 회귀 테스트: 신뢰 게이트, 끝부분 분류, 날짜형 리셋, codex usage-limit 이벤트, 경량 모델 순서, 로그인 확인, 저장 시점, PID 안전성, transient 정책, 손상 상태 복구, install-automation argv). 공유 fake는 `tests/orca_loop_support.py`에 있다.
- [x] 저장소 Python 테스트(`python3 -m unittest discover -s tests`): 480개 OK. agent-skills strict·instruction-debt 감사 0 findings.
- [x] 실제 호스트에서 읽기 전용 `models`, `plan`, `tick --dry-run`이 실제 `orca`, `agy`, `gh`, codex 세션 출력을 파싱함(codex 쿼터는 기록된 리셋까지 소진으로 표시, 이슈 309개 대기·2개 untrusted author로 제외).
- [x] 실제 E2E(2026-12-07, 실제 Orca worktree·헤드리스 에이전트·git·루프 테스트, `gh`만 합성된 저위험 이슈 하나로 대체, `local` 게시): codex가 실제 `usage limit … try again at Jan 1st, 2027 9:18 AM`으로 실패해 해당 리셋 시각과 함께 `quota`로 분류되고 쿨다운됨. 같은 이슈가 antigravity `gemini-4-neon`으로 넘어가 선택지 3개와 선택 근거를 기록하고 커밋함. 루프가 테스트를 직접 재실행(`validated: full`, exit 0)하고 `done` 처리. 두 번째 실행에서는 codex를 사전에 건너뜀(`codex/gpt-6-luna:low-quota`).
- [x] 실제 재시작: 에이전트 실행 중 루프 프로세스를 SIGKILL. 분리 실행된 에이전트는 유지되고, 새 프로세스가 같은 run을 이어 폴링(에이전트 `launched` 이벤트 정확히 1회)해 `done`으로 완료.
- [ ] Claude를 포함한 모든 후보 소진 시 일시정지와 리셋 후 자동 재개를 실제로 관찰(오프라인 테스트로만 검증).
- [ ] `install-automation`(`--workspace`, `zsh -lc` precheck)으로 Orca automation을 만들고 예약된 precheck tick 실행을 확인. 아직 실제로 실행하지 않음.
- [ ] 이슈별 실제 에이전트 비용/쿼터 소모 기록. 증거가 없으면 알 수 없음으로 둔다.

## 위험과 롤백

무인 에이전트는 원치 않는 로컬 커밋이나 높은 비용의 세션을 만들 수 있으므로 `agent_timeout_s`, `max_attempts`, 쿼터 임계값으로 제한한다. 쿼터 조회는 최선 노력이며 오래되었거나 알 수 없을 수 있다. Orca automation CLI 동작은 한 버전의 실측 출력에 기반한다. 호스트가 중단되면 진행 중이던 실행 하나만 잃고 이는 transient 실패로 감지되어 재시도된다. 롤백은 `uninstall-automation`(또는 `run` 중지) 후 상태 디렉터리와 `orca-loop-<repo>-<N>` 이름의 Orca worktree를 삭제한다. `local` 모드는 원격 상태를 만들지 않는다.
