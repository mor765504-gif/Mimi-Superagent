<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/guide/assets/mimi-logo-dark.png" />
    <img src="docs/guide/assets/mimi-logo-light.png" alt="Mimi" width="160" />
  </picture>
</p>

<h1 align="center">Mimi · 秘秘</h1>

<p align="center"><strong>Your work. Your agents. Your control.</strong></p>

<p align="center">
  A personal superagent for research, work, and everyday life.
</p>

<p align="center">
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Alpha_01-Developer_Preview-8B5CF6?style=flat-square" alt="Alpha 01 · Developer Preview" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2563EB?style=flat-square" alt="MIT License" /></a>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <a href="README.zh-Hant.md">繁體中文</a> · <strong>English</strong> ·
  <a href="docs/guide/OVERVIEW.en.md">Documentation</a> ·
  <a href="https://github.com/mor765504-gif/MGRS">MGRS</a>
</p>

Mimi is a personal agent harness designed to turn your intentions into coordinated work. It brings conversation, research, knowledge, tools, and collaborating agents into a single workspace.

Give Mimi a goal. Follow the work as it unfolds, change direction when needed, and review the results and their evidence. Keep control over the decisions that matter.

## One workspace, from question to execution

| Capability | What it is designed for |
| --- | --- |
| **Research** | Explore questions, search and read sources, analyze documents, and trace findings to evidence. |
| **Agent Workshop** | Delegate complex tasks to collaborating agents, coordinate their work, follow progress, and intervene when needed. |
| **Computer Use** | Extend agent workflows into browsers and remote computing environments when tools and APIs are insufficient. |
| **Library & Memory** | Bring documents, conversations, and relevant working context together so work can continue across sessions. |
| **Generative UI (GenUI)** | Present interactive results, previews, and approval controls directly within the conversation and workspace. |
| **Skills & Connections** | Extend Mimi through reusable skills, MCP tools, and configured external services. |
| **Native experience** | Bring the workspace to macOS and iOS, with the same emphasis on continuity and control. |

These capabilities define the Alpha 01 scope. Availability varies with the build, device, configured services, and permissions.

## Built for work that continues

Complex work rarely ends with a single answer. Mimi is designed around persistent task state, coordinated execution, and the ability to inspect or redirect ongoing work.

The architecture brings together a shared workspace, a central Core for task and authority state, an agent runtime, and tool and remote-execution interfaces. Mimi manages its own pinned runtime, without requiring a separately operated Hermes service.

## Governance is part of the runtime

[MGRS (Mimi Governed Runtime Standard)](https://github.com/mor765504-gif/MGRS) is a governance framework developed alongside Mimi to address a fundamental question: how should agents act on behalf of people?

Its design principles include:

- **Explicit authority:** consequential actions remain subject to defined permission and approval boundaries.
- **Human intervention:** users can revise instructions and redirect ongoing work.
- **Accountable execution:** task state, results, and execution receipts make outcomes inspectable.
- **Meaningful completion:** completion should be supported by evidence, with partial results and failures represented explicitly.

MGRS is published as an independent specification. Mimi is the product in which these principles are being put into practice.

## Alpha 01

The first client targets are macOS and iOS. Alpha 01 is a developer preview undergoing integration and acceptance testing; a final installer and TestFlight distribution have not yet been confirmed.

- [Product guide](docs/guide/OVERVIEW.en.md)
- [macOS setup and configuration](docs/OPERATIONS.md#macos-mimi-preparation)
- [Release status and known limitations](docs/PUBLICATION.md)
- [Privacy and data controls](docs/PRIVACY-WITHDRAWAL.md)

## License & acknowledgements

Mimi uses Hermes as its runtime foundation. Project-owned original material is licensed under the [MIT License](LICENSE). Third-party components retain their respective licenses and [notices](NOTICE.md).
