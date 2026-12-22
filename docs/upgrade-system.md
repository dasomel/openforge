# Portfolio Upgrade System

This page turns the [Upgrade and Compatibility Engineering](upgrade-compatibility.md) standard into a repeatable process across the portfolio. It answers three questions: what each repository runs today, what upstream still supports, and what to upgrade next and in which order.

## Where things live

| What | Where | Owner of truth |
| --- | --- | --- |
| Cross-repository index (versions, tested Kubernetes minors, declared ranges, gaps) | `portfolio/version-matrix.json` | this repository |
| Upstream lifecycle (Kubernetes minors, Go, Node, Python, Cilium, cert-manager, ...) | `upstream` in the same file | this repository, refreshed by hand |
| Checker | `templates/scripts/check-version-matrix.py` | this repository |
| Per-repository detailed matrix | narwhal `docs/common/compatibility-matrix.json`, nfs-quota-agent `hack/compatibility-matrix.json`, beluga `VERSIONS.md`, ldapium `docs/dependency-policy.md`, kube-ready-box `docs/build-inputs.md` | each repository |

The per-repository matrix stays authoritative for that repository. The portfolio matrix is an index that points at it and records only what a cross-repository decision needs. When the two disagree, fix the portfolio entry.

## Checks

- **Pull requests** (`ci.yml`): `check-version-matrix.py --warn-only` annotates findings and never fails the build.
- **Weekly** (`version-matrix-freshness.yml`, Monday 03:41 UTC): strict mode. Exit 1 when the matrix is invalid or a pinned version is past upstream EOL; exit 3 (not a failure) when there are only warnings.

| Finding | Level |
| --- | --- |
| Pinned Kubernetes minor, toolchain line or component line past upstream EOL | error |
| Project in `projects.json` with no matrix entry and no `excluded` reason | error |
| EOL within `eol_warning_days` (60) | warning |
| Tested-only Kubernetes minor past EOL or outside the support window (3 minors) | warning |
| Pinned Kubernetes behind the newest supported minor | warning |
| No declared supported Kubernetes range | warning |
| `as_of` older than `lifecycle_max_age_days` (45) | warning |

Run it locally with `python3 templates/scripts/check-version-matrix.py --now YYYY-MM-DD`.

## Cadence

1. **Weekly:** the freshness workflow runs; Dependabot opens PRs in each repository.
2. **Monthly:** refresh `upstream` (release pages, EOL dates) and `as_of`, then fold cooled Dependabot PRs per repository.
3. **On each Kubernetes minor release:** follow the Kubernetes minor procedure below. Start after the dependency cooling window (14 days), and after the first patch release for platform repositories.

## Cascade order

Upgrade in dependency order from `portfolio/relationships.json`, so a consumer never moves ahead of what it consumes:

1. `kube-ready-box` (base box and node runtime evidence)
2. `nfs-quota-agent`, `ldapium` (capabilities that narwhal consumes)
3. `narwhal` (platform; CNCF conformance submission)
4. `beluga`, `kubemetal`, `clusterdeck` (consumers and shared-contract repositories)
5. Independent: `egovframe-launcher`, `siqoq`, `dasomel-github-io`, `openforge` (toolchains only)

## Kubernetes minor procedure

1. Refresh `upstream.kubernetes` and the lines of every component that has its own Kubernetes support matrix (CNI, cert-manager, policy engines, GitOps, service mesh, CSI).
2. For each repository in cascade order, check every component's upstream support for the new minor. Record unsupported components in `gaps`; do not make the new minor the default while the CNI or another hard dependency is untested upstream unless a live trial covers it.
3. Update the repository's own matrix first, then its pins, then its tests. One minor at a time.
4. Run the repository's static checks, then a live trial where the repository installs clusters (narwhal `scripts/ops/upgrade-k8s.sh --preflight/--apply/--verify`).
5. For narwhal, run the conformance suite on the new minor before submitting it to CNCF; keep submitting the previous minor until then.
6. Update `portfolio/version-matrix.json` (`pinned`, `tested`, `declared_support`, `status`, `gaps`) in the same change set or right after.
7. Merges, tags and releases stay with the owner.

## Repository minimums

Every repository SHOULD have:

- a declared supported Kubernetes range when Kubernetes is applicable (for Helm charts, `kubeVersion` in `Chart.yaml`);
- tested minors that include the pinned or default minor, pinned explicitly (for example a kind node image), so a tool bump cannot change the tested version silently;
- Dependabot with a cooldown that matches the cooling policy:

```yaml
    cooldown:
      default-days: 14
```

## Status on 2026-12-15

- narwhal: Kubernetes 1.37.4 default prepared on a branch; live 1.36.8 -> 1.37.4 trial pending. Cilium 1.20 is not tested upstream on 1.37 and cert-manager 1.21 states support up to 1.36.
- egovframe-launcher: MySQL 8.0 and RabbitMQ 3.13 are past upstream support (errors); Go 1.26 reaches EOL in February 2027.
- nfs-quota-agent: CI lanes on Kubernetes 1.32 and 1.34 are past EOL; a 1.37 lane is prepared.
- ldapium, kube-ready-box, kubemetal, clusterdeck: no declared Kubernetes range.
- Dependabot cooldown is missing in nfs-quota-agent, kube-ready-box, clusterdeck, siqoq, dasomel-github-io and the openforge github-actions entry.
