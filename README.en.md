<p align="center">
  <img src="docs/guide/assets/mimi-logo-light.png" alt="Mimi" width="160" />
</p>

<h1 align="center">Mimi · 秘秘</h1>

<p align="center"><strong>Your work. Your agents. Your control.</strong></p>

<p align="center">
  A personal superagent for research, work, and everyday life.
</p>

<p align="center">
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Alpha_01-Release_Candidate-8B5CF6?style=flat-square" alt="Alpha 01 · Release Candidate" /></a>
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Target-macOS_%7C_iOS-64748B?style=flat-square" alt="Target macOS and iOS" /></a>
</p>

<p align="center">
  <a href="https://github.com/mor765504-gif/MGRS"><img src="https://img.shields.io/badge/Governance-MGRS-2563EB?style=flat-square" alt="MGRS" /></a>
  <a href="docs/guide/OVERVIEW.en.md"><img src="https://img.shields.io/badge/Docs-Available-16A34A?style=flat-square" alt="Documentation" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2563EB?style=flat-square" alt="MIT License" /></a>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <a href="README.zh-Hant.md">繁體中文</a> · <strong>English</strong> ·
  <a href="docs/guide/OVERVIEW.en.md">Documentation</a> ·
  <a href="https://github.com/mor765504-gif/MGRS">MGRS</a>
</p>

Mimi is a personal agent harness designed to turn your intentions into coordinated work. It brings conversation, research, knowledge, tools, and collaborating agents into a single workspace.

Give Mimi a goal. Follow the work as it unfolds, change direction when needed, and review the results and their evidence. Keep control over the decisions that matter.

## Quick start · CLI installation

The current source-based setup is for authorized developers and testers. From the reviewed, paired source export directory, run the following commands. Python 3.11–3.13, venv, pip, network access, and a fresh private installation directory are required.

```sh
export MIMI_SOURCE="$(pwd -P)"
export MIMI_HOME="$HOME/Mimi-Web"
export MIMI_STATE_ROOT="$MIMI_HOME/state"

"$MIMI_SOURCE/mac/setup_runtime.sh" "$MIMI_SOURCE" "" python3
export PYTHONPATH="$MIMI_SOURCE/backend:$MIMI_SOURCE/backend/core"
```

Start the local workspace:

```sh
"$MIMI_HOME/runtime/bin/python3" -m deploy.mimi_cli.mimi_harness start \
  --state-root "$MIMI_STATE_ROOT" \
  --frontend-root "$MIMI_SOURCE/frontend" \
  --config "$MIMI_HOME/config.json" --port 18260
```

Open the local setup URL printed in the terminal and configure your provider and sign-in as described in the [command-line Web guide](docs/OPERATIONS.md). After saving, stop with Ctrl+C and repeat the start command.

Once the provider is configured, you can also chat directly in the terminal (reuse the environment variables above and keep CLI sessions in a separate directory):

```sh
"$MIMI_HOME/runtime/bin/python3" -m deploy.mimi_cli.chat_cli \
  --config "$MIMI_HOME/config.json" \
  --state-root "$MIMI_HOME/cli-state"
```

Local macOS builds and test results have been recorded. These source entry points are for the RC stage; final installation acceptance of the latest candidate remains pending, and no public one-command package is available. Do not reinitialize an existing installation. Terminal chat does not establish that all workspace capabilities are exposed through the CLI. [CLI documentation](backend/deploy/mimi_cli/README.md) · [Known limitations](docs/PUBLICATION.md)

## Why Mimi exists

Mimi began with a practical problem: a crowded calendar, scattered emails and documents, and projects spread across applications. An assistant that only answers questions still leaves its user coordinating the work.

Imagine asking Mimi to organize the coming week. It can look for invitations, identify conflicts, and suggest alternatives. If Friday's meeting moves online, you should be able to say so in the main conversation. Agents reading emails and arranging the schedule should continue with the updated plan. You decide whether rescheduling emails are sent, calendar entries are changed, or private material may be read.

[The product philosophy (Chinese)](https://github.com/mor765504-gif/MGRS/blob/main/docs/MIMI-OVERVIEW.md)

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
| **Persona** | Adapt interaction and expression preferences separately from authoritative facts and task state. |
| **Calendar, Goals & Routines** | Organize schedules, tasks, outstanding matters and recurring work; follow long-term goals. |
| **Specialized workspaces** | Support workflows for meeting records, financial material, and organizational collaboration. |

These capabilities define the Alpha 01 scope. Availability varies with the build, device, configured services, and permissions.

## Different tasks, one workspace

**Research.** Researchers set questions and standards. Mimi helps retrieve and read primary sources, organize materials, and check evidence. The aim is to trace the support for a conclusion, not simply return more links. [Search strategy](https://github.com/mor765504-gif/MGRS/blob/main/docs/006-search-strategy.md)

**Agent Workshop.** Multiple agents work toward a shared objective. The Workshop exposes tasks, dependencies, workers, artifacts, and acceptance state. Updated instructions should reach affected workers without needlessly repeating valid work.

**Everyday life.** Mimi aims to connect the email, calendars, knowledge bases, and professional software people already use. Shopping, mobility, and delivery are further directions. Availability depends on interfaces, regions, and authorization; users can retain the final action for consequential steps, including payment.

## Built for work that continues

Complex work rarely ends with a single answer. Mimi is designed around persistent task state, coordinated execution, and the ability to inspect or redirect ongoing work.

The architecture brings together a shared workspace, a central Core for task and authority state, an agent runtime, and tool and remote-execution interfaces. Mimi manages its own pinned runtime, without requiring a separately operated Hermes service.

| Layer | Responsibility |
| --- | --- |
| Workspace | Conversation, Workshop, Library, and execution views |
| Persona | Personalized interaction and expression |
| Core | Identity, memory, tasks, authority, and durable state |
| Agent runtime | Model calls, tool use, and collaborative execution |
| Tools & Remote | Skills, MCP, browsers, and remote environments |
| GenUI | Structured results, previews, and interactive presentation |

Persona shapes how an assistant interacts; Core maintains traceable facts and state. Durable memory should remain distinct from temporary task context. When conversations, agents, or models change, work should resume from authoritative state where possible.

[Architecture](https://github.com/mor765504-gif/MGRS/blob/main/docs/002-architecture.md) · [Context and memory](https://github.com/mor765504-gif/MGRS/blob/main/docs/003-context-and-memory.md)

## Governance is part of the runtime

[MGRS (Mimi Governed Runtime Standard)](https://github.com/mor765504-gif/MGRS) is a governance framework developed alongside Mimi to address a fundamental question: how should agents act on behalf of people?

Its design principles include:

- **Explicit authority:** consequential actions remain subject to defined permission and approval boundaries.
- **Human intervention:** users can revise instructions and redirect ongoing work.
- **Accountable execution:** task state, results, and execution receipts make outcomes inspectable.
- **Meaningful completion:** completion should be supported by evidence, with partial results and failures represented explicitly.

MGRS is published as an independent specification. Mimi is the product in which these principles are being put into practice.

[Six-part MGRS specification](https://github.com/mor765504-gif/MGRS/blob/main/MGRS.md) · [Governance principles](https://github.com/mor765504-gif/MGRS/blob/main/spec/01-purpose-and-boundaries.md#mgrs-1) · [Open discussion](https://github.com/mor765504-gif/MGRS/blob/main/docs/OPEN-QUESTIONS.md)

## Models, deployment, and privacy

Mimi supports user-configured model services. The macOS preparation guide lists OpenAI, OpenRouter, Anthropic, DeepSeek, and Google as provider options. The product design supports deployment on user-managed devices and working directories. Selected material may be sent to configured external models or tools. Confidential computing and zero-access inference are separate technical goals; neither is claimed to have been achieved.

[Model and deployment configuration](docs/OPERATIONS.md) · [Privacy and data controls](docs/PRIVACY-WITHDRAWAL.md)

## Alpha 01

The first client targets are macOS and iOS. Alpha 01 is in the Release Candidate (RC) stage, with local macOS ARM64 builds and multiple rounds of testing recorded. Acceptance of the final paired candidate and iOS TestFlight distribution remain to be confirmed.

### Recorded verification results

| Test scope | Recorded outcome |
| --- | ---: |
| Engineering and orchestration | 238 passed |
| Plugin Gateway | 80 passed |
| Plugin Host | 50 passed, 2 skipped |
| Frontend | 75 passed |
| macOS | 29 passed |
| MCP lifecycle | 9/9 passed |
| Paired-source verification | PASS |
| T0=C0 live-model execution loop | PASS |
| Local macOS ARM64 build and signature verification | PASS |

These are the local verification results recorded in the [Alpha 01 draft release and receipts](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/untagged-6a39adbe4381d841a799) for November 28, 2026, tied to canonical source `fa831a6a` and paired release source `346b3143`. Later candidates have additional acceptance artifacts. The macOS build is ad hoc signed and not notarized. These results do not establish full feature, live external-service, or final installation acceptance of the latest RC.

- [Feature inventory](docs/guide/FRONTEND-INVENTORY.md): source-level capability index and historical verification boundaries
- [Product philosophy (Chinese)](https://github.com/mor765504-gif/MGRS/blob/main/docs/MIMI-OVERVIEW.md): origins, trust, and deployment philosophy
- [Product guide](docs/guide/OVERVIEW.en.md)
- [macOS setup and configuration](docs/OPERATIONS.md#macos-mimi-preparation)
- [Release status and known limitations](docs/PUBLICATION.md)
- [Privacy and data controls](docs/PRIVACY-WITHDRAWAL.md)

## License & acknowledgements

Mimi uses Hermes as its runtime foundation. Project-owned original material is licensed under the [MIT License](LICENSE). Third-party components retain their respective licenses and [notices](NOTICE.md).
