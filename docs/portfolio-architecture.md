# OpenForge OSS Portfolio Architecture

> Generated from `portfolio/projects.json` and `portfolio/relationships.json`.

## Ecosystem graph

```mermaid
flowchart TB
  subgraph Governance["Standards & Governance"]
    openforge["OpenForge\nportfolio-governance"]
  end
  subgraph Platform["Platform Engineering"]
    narwhal["Narwhal\nreference-implementation"]
    clusterdeck["ClusterDeck\noperations-client"]
  end
  subgraph AIData["AI / Data Platforms"]
    kubemetal["KubeMetal\nadopter"]
    beluga["Beluga\nadopter"]
    siqoq["Siqoq\nexperiment"]
  end
  subgraph Foundation["Runtime / Shared Services"]
    kube_ready_box["kube-ready-box\nenforcement-provider"]
    nfs_quota_agent["nfs-quota-agent\nservice-provider"]
    ldapium["ldapium\nservice-provider"]
  end
  subgraph DeveloperCommunity["Developer / Community"]
    egovframe_launcher["eGovFrame Launcher\ndeveloper-tool"]
    cka_lab["CKA Lab\nlab"]
    dasomel_github_io["dasomel.github.io\npresentation"]
    kairos["Kairos\nindependent-adopter"]
    oss_agent_toolkit["OSS Agent Toolkit\ndeveloper-tool"]
  end
  openforge -->|standardizes| narwhal
  openforge -->|standardizes| kubemetal
  openforge -->|standardizes| beluga
  openforge -->|standardizes| kube_ready_box
  openforge -->|standardizes| nfs_quota_agent
  openforge -->|standardizes| ldapium
  openforge -->|standardizes| clusterdeck
  openforge -->|standardizes| egovframe_launcher
  openforge -->|standardizes| siqoq
  openforge -->|standardizes| dasomel_github_io
  openforge -->|standardizes| oss_agent_toolkit
  narwhal -->|reference-implementation| openforge
  kubemetal -->|consumes| kube_ready_box
  narwhal -->|consumes| kube_ready_box
  kube_ready_box -->|provides| narwhal
  kube_ready_box -->|provides| kubemetal
  narwhal -->|consumes| nfs_quota_agent
  nfs_quota_agent -->|provides| narwhal
  narwhal -->|consumes| ldapium
  ldapium -->|provides| narwhal
  narwhal -->|shared-contract| kubemetal
  narwhal -->|shared-contract| beluga
  clusterdeck -->|consumes| narwhal
  dasomel_github_io -->|consumes| openforge
  oss_agent_toolkit -->|consumes| openforge
```

## Relationship semantics

| Type | Meaning |
|---|---|
| `standardizes` | OpenForge rule/contract is expected to influence the target |
| `reference-implementation` | project experience feeds a reusable OpenForge rule |
| `provides` | source exposes a capability consumed by target |
| `consumes` | source depends on or integrates a target capability |
| `control-surface` | source is an operational/user control surface for target |
| `shared-contract` | projects share a portable contract without hard runtime dependency |
| `security-impact` | changes may alter trust or authorization boundaries |

Relationship edges express engineering influence and integration intent, not necessarily build-time package dependencies.

## Relationship status

| Source | Type | Target | Status | Evidence |
|---|---|---|---|---|
| openforge | `standardizes` | narwhal | implemented | [link](https://github.com/dasomel/narwhal/blob/main/.agents/openforge-adoption.md) |
| openforge | `standardizes` | kubemetal | implemented | [link](https://github.com/dasomel/kubemetal/blob/main/.agents/openforge-adoption.md) |
| openforge | `standardizes` | beluga | implemented | [link](https://github.com/dasomel/beluga/blob/main/manager/.agents/openforge-adoption.md) |
| openforge | `standardizes` | kube-ready-box | implemented | [link](https://github.com/dasomel/kube-ready-box/blob/main/.agents/openforge-adoption.md) |
| openforge | `standardizes` | nfs-quota-agent | implemented | [link](https://github.com/dasomel/nfs-quota-agent/blob/main/.agents/openforge-adoption.md) |
| openforge | `standardizes` | ldapium | implemented | [link](https://github.com/dasomel/ldapium/blob/main/.agents/openforge-adoption.md) |
| openforge | `standardizes` | clusterdeck | proposed | - |
| openforge | `standardizes` | egovframe-launcher | implemented | [link](https://github.com/dasomel/egovframe-launcher/blob/main/.agents/openforge-adoption.md) |
| openforge | `standardizes` | siqoq | proposed | - |
| openforge | `standardizes` | dasomel-github-io | proposed | - |
| openforge | `standardizes` | oss-agent-toolkit | proposed | - |
| narwhal | `reference-implementation` | openforge | proposed | - |
| kubemetal | `consumes` | kube-ready-box | proposed | - |
| narwhal | `consumes` | kube-ready-box | proposed | - |
| kube-ready-box | `provides` | narwhal | proposed | - |
| kube-ready-box | `provides` | kubemetal | proposed | - |
| narwhal | `consumes` | nfs-quota-agent | implemented | [link](https://github.com/dasomel/narwhal/blob/main/scripts/cluster/05-nfs-quota-agent.sh) |
| nfs-quota-agent | `provides` | narwhal | implemented | [link](https://github.com/dasomel/narwhal/blob/main/scripts/cluster/05-nfs-quota-agent.sh) |
| narwhal | `consumes` | ldapium | proposed | - |
| ldapium | `provides` | narwhal | proposed | - |
| narwhal | `shared-contract` | kubemetal | proposed | - |
| narwhal | `shared-contract` | beluga | proposed | - |
| clusterdeck | `consumes` | narwhal | proposed | - |
| dasomel-github-io | `consumes` | openforge | proposed | - |
| oss-agent-toolkit | `consumes` | openforge | implemented | [link](https://github.com/dasomel/oss-agent-toolkit/blob/main/docs/openforge-contract.md) |

`implemented` and `tested` require evidence; `proposed` and `absent` edges carry none and must not be read as implemented.
