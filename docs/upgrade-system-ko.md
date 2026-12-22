# 포트폴리오 업그레이드 체계

이 문서는 [Upgrade 및 Compatibility Engineering](upgrade-compatibility-ko.md) 표준을 포트폴리오 전체에서 반복할 수 있는 절차로 만든 것입니다. 각 저장소가 지금 무엇을 쓰는지, upstream이 무엇을 아직 지원하는지, 다음에 무엇을 어떤 순서로 올릴지를 답합니다.

## 위치

| 대상 | 위치 | 기준 |
| --- | --- | --- |
| 저장소 전체 색인 (버전, 테스트한 Kubernetes minor, 선언한 지원 범위, gap) | `portfolio/version-matrix.json` | 이 저장소 |
| Upstream lifecycle (Kubernetes minor, Go, Node, Python, Cilium, cert-manager 등) | 같은 파일의 `upstream` | 이 저장소, 수동 갱신 |
| 검사기 | `templates/scripts/check-version-matrix.py` | 이 저장소 |
| 저장소별 상세 matrix | narwhal `docs/common/compatibility-matrix.json`, nfs-quota-agent `hack/compatibility-matrix.json`, beluga `VERSIONS.md`, ldapium `docs/dependency-policy.md`, kube-ready-box `docs/build-inputs.md` | 각 저장소 |

저장소별 matrix가 그 저장소의 기준입니다. 포트폴리오 matrix는 그것을 가리키는 색인이고, 저장소 간 결정에 필요한 내용만 담습니다. 둘이 다르면 포트폴리오 항목을 고칩니다.

## 검사

- **Pull request** (`ci.yml`): `check-version-matrix.py --warn-only`가 annotation만 남기고 빌드를 실패시키지 않습니다.
- **매주** (`version-matrix-freshness.yml`, 월요일 03:41 UTC): strict 모드. matrix가 잘못됐거나 고정 버전이 upstream EOL을 지나면 exit 1, 경고만 있으면 exit 3(실패 아님)입니다.

| 발견 사항 | 수준 |
| --- | --- |
| 고정한 Kubernetes minor, toolchain line, component line이 upstream EOL을 지남 | error |
| `projects.json`에 있는데 matrix 항목도 `excluded` 사유도 없음 | error |
| `eol_warning_days`(60일) 안에 EOL | warning |
| 테스트만 하는 Kubernetes minor가 EOL이거나 지원 창(3개 minor) 밖 | warning |
| 고정 Kubernetes가 최신 지원 minor보다 뒤처짐 | warning |
| 지원 Kubernetes 범위 선언 없음 | warning |
| `as_of`가 `lifecycle_max_age_days`(45일)보다 오래됨 | warning |

로컬 실행: `python3 templates/scripts/check-version-matrix.py --now YYYY-MM-DD`.

## 주기

1. **매주:** freshness workflow가 돌고, 각 저장소에서 Dependabot이 PR을 엽니다.
2. **매월:** `upstream`(릴리스 페이지, EOL 날짜)과 `as_of`를 갱신하고, cooling이 끝난 Dependabot PR을 저장소별로 묶습니다.
3. **Kubernetes minor 릴리스마다:** 아래 Kubernetes minor 절차를 따릅니다. dependency cooling(14일)이 지난 뒤, 플랫폼 저장소는 첫 patch 릴리스 뒤에 시작합니다.

## 업그레이드 순서

`portfolio/relationships.json`의 의존 순서대로 올려서, 소비하는 쪽이 제공하는 쪽보다 앞서지 않게 합니다.

1. `kube-ready-box` (기본 box, 노드 runtime 증적)
2. `nfs-quota-agent`, `ldapium` (narwhal이 쓰는 기능)
3. `narwhal` (플랫폼, CNCF conformance 제출)
4. `beluga`, `kubemetal`, `clusterdeck` (소비자, shared-contract 저장소)
5. 독립: `egovframe-launcher`, `siqoq`, `dasomel-github-io`, `openforge` (toolchain만)

## Kubernetes minor 절차

1. `upstream.kubernetes`와, 자체 Kubernetes 지원 matrix가 있는 모든 component(CNI, cert-manager, policy engine, GitOps, service mesh, CSI)의 line을 갱신합니다.
2. 순서대로 저장소마다 새 minor에 대한 각 component의 upstream 지원을 확인합니다. 지원하지 않는 component는 `gaps`에 적고, CNI 같은 필수 의존성이 upstream에서 테스트되지 않았으면 live trial로 확인하기 전까지 새 minor를 기본값으로 삼지 않습니다.
3. 저장소 자체 matrix를 먼저 고치고, 그다음 pin, 그다음 테스트를 고칩니다. 한 번에 minor 하나씩.
4. 저장소의 정적 검사를 돌리고, 클러스터를 설치하는 저장소는 live trial을 합니다 (narwhal `scripts/ops/upgrade-k8s.sh --preflight/--apply/--verify`).
5. narwhal은 새 minor로 conformance를 돌린 뒤에 CNCF에 제출하고, 그 전까지는 이전 minor를 제출합니다.
6. 같은 변경이나 바로 뒤에 `portfolio/version-matrix.json`(`pinned`, `tested`, `declared_support`, `status`, `gaps`)을 갱신합니다.
7. 머지, 태그, 릴리스는 owner가 합니다.

## 저장소 최소 요건

각 저장소는 다음을 갖추는 것이 좋습니다(SHOULD).

- Kubernetes가 해당되면 선언한 지원 범위 (Helm chart는 `Chart.yaml`의 `kubeVersion`)
- 고정 또는 기본 minor를 포함하는 테스트 minor, 명시적 고정 (예: kind node image) — 도구 버전이 바뀌어도 테스트 버전이 몰래 바뀌지 않게
- cooling 정책과 맞는 Dependabot cooldown:

```yaml
    cooldown:
      default-days: 14
```

## 2026-12-15 현황

- narwhal: Kubernetes 1.37.4 기본값을 branch에 준비함. 1.36.8 -> 1.37.4 live trial 대기. Cilium 1.20은 upstream에서 1.37 미검증, cert-manager 1.21은 1.36까지만 지원 명시.
- egovframe-launcher: MySQL 8.0, RabbitMQ 3.13이 upstream 지원 종료(error). Go 1.26은 2027년 2월 EOL.
- nfs-quota-agent: Kubernetes 1.32, 1.34 CI lane이 EOL. 1.37 lane 준비됨.
- ldapium, kube-ready-box, kubemetal, clusterdeck: Kubernetes 지원 범위 선언 없음.
- Dependabot cooldown 없음: nfs-quota-agent, kube-ready-box, clusterdeck, siqoq, dasomel-github-io, openforge의 github-actions 항목.
