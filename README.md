<p align="center">
  <img src="frontend/web/assets/mimi/default.png" alt="Mimi" width="132" />
</p>

<h1 align="center">Mimi · 秘秘</h1>

<p align="center"><strong>Your personal agent, on your terms.</strong></p>

<p align="center">
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Mimi-Alpha_01-8B5CF6?style=flat-square" alt="Mimi Alpha 01" /></a>
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Status-Developer_Preview-F59E0B?style=flat-square" alt="Developer preview" /></a>
  <a href="https://github.com/mor765504-gif/MGRS"><img src="https://img.shields.io/badge/Governance-MGRS-2563EB?style=flat-square" alt="MGRS governance" /></a>
</p>

<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a> ·
  <a href="docs/guide/OVERVIEW.en.md">Product guide</a> ·
  <a href="docs/PUBLICATION.md">Release status</a>
</p>

Mimi is a self-owned personal agent harness for research, everyday work, and long-running tasks. It brings conversations, materials, tools, and collaborating agents into one workspace, with its own pinned Hermes runtime and Core.

Tell Mimi what you want to accomplish. It can use the available tools and organize the work around your goal. You should be able to change your instructions while work is in progress, decide which actions need your approval, and return to inspect the result and its evidence.

The idea is simple: **delegate the work without giving up control of it.** The agent should reduce the coordination you have to do, while keeping consequential decisions and the boundaries of its authority in your hands.

## What we are building

The Alpha 01 development scope brings together the following product areas. Availability and verification vary across candidate versions, providers, devices, and permissions.

| Area | Purpose |
| --- | --- |
| <img src="frontend/web/assets/mimi/search.png" alt="" width="36" /> **Conversation & research** | Search, read sources, work with materials, and trace answers to their evidence. |
| <img src="frontend/web/assets/mimi/workshop.png" alt="" width="36" /> **Agent Workshop** | Delegate and coordinate work across agents, follow execution, intervene, and review results. |
| <img src="frontend/web/assets/mimi/lit.png" alt="" width="36" /> **Library & memory** | Keep conversations, documents, and working context accessible within the user's permission boundaries. |
| **Computer Use & remote work** | Work with browser and remote environments when a task requires more than an API call. |
| **GenUI & native clients** | Present interactive results, previews, and approvals within the workspace; macOS and iOS are the Alpha client targets. |
| <img src="frontend/web/assets/mimi/report.png" alt="" width="36" /> **Skills & connections** | Extend the workspace with reusable skills and MCP integrations, subject to configuration and authorization. |

## Governance by design

[MGRS (Mimi Governed Runtime Standard)](https://github.com/mor765504-gif/MGRS) grew out of the practical problems encountered while building Mimi: what an agent is authorized to do, how changes to instructions reach ongoing work, how multiple agents share responsibility, and what counts as completion.

Mimi aims to make these principles part of the runtime through explicit approval boundaries, persistent task state, privacy controls, and inspectable execution receipts. MGRS is also an independent public governance discussion; its specification is not a claim that every design has already been implemented or validated in Mimi.

## Developer preview · Alpha 01

> Alpha 01 is in integration and acceptance, not a finished release. The development scope is frozen; source integration, installation, external-service verification, and production acceptance remain distinct. There is no accepted final installer or confirmed TestFlight distribution in this repository.

The default branch is the private release-source baseline, not necessarily the latest development candidate. Earlier checks establish only the versions and workflows actually tested. See [current limitations and publication boundaries](docs/PUBLICATION.md), [source promotion](docs/SOURCE-PROMOTION.md), and the [development repository](https://github.com/mor765504-gif/assisthub).

## Getting started

For authorized developers and testers, read the [macOS arm64 preparation guide](docs/OPERATIONS.md#macos-mimi-preparation). It covers configuration, first launch, provider setup, updates, backup, and recovery. Mimi starts its own pinned Hermes runtime; a separate Hermes service is not required.

This is preparation guidance, not a download or installation recommendation for a production-ready release. Configured models and tools may receive selected material; review the [data and privacy notes](docs/PRIVACY-WITHDRAWAL.md) before use.

## Documentation

- [01 · Product guide](docs/guide/OVERVIEW.en.md): the workspace and its principal workflows
- [02 · Governance / MGRS](https://github.com/mor765504-gif/MGRS): principles, specification, and open questions
- [03 · Installation & operations](docs/OPERATIONS.md): configuration and maintenance
- [04 · Publication & known limitations](docs/PUBLICATION.md): evidence, release status, and data boundaries
- [05 · Source promotion](docs/SOURCE-PROMOTION.md): fixed source mapping and release engineering
- [06 · Engineering guide](AGENTS.md): repository and verification conventions

## Development & acknowledgments

[assisthub](https://github.com/mor765504-gif/assisthub) is the development and integration repository. Mimi-Superagent receives reviewed, fixed source snapshots for release and maintenance; implementation fixes belong upstream before promotion.

Mimi builds on Hermes and draws on the broader agent ecosystem, including DeepSeek Harness. Project-owned original material is licensed under [MIT](LICENSE); third-party components retain their own terms and [notices](NOTICE.md).

The original repository and its imported history remain private. Any public source distribution requires a separately reviewed, sanitized export with independent history. MGRS's public specification is separate from that source distribution.
