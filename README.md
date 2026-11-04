# Mimi-Superagent

> **Public publication withdrawn (2026-11-03).** This repository is now private. The earlier publication did not sufficiently sanitize personal and operational information, including reachable Git history. Do not republish this repository or its imported history. See the [privacy withdrawal report](docs/PRIVACY-WITHDRAWAL.md).

**English** · [简体中文](README.zh-CN.md)

## Meet Mimi

[Native implementation and local verification](docs/guide/NATIVE-FRONTEND-PROGRESS.md) · [Feature inventory](docs/guide/FRONTEND-INVENTORY.md) · [Motion and layout inventory](docs/guide/FRONTEND-MOTION-INVENTORY.md)

[Illustrated product and technical overview](docs/guide/OVERVIEW.en.md) · [中文总览](docs/guide/OVERVIEW.zh-CN.md) · [Integration roadmap](docs/guide/INTEGRATION-PLAN.md)

![Mimi overview design preview](docs/guide/native-overview-zh.png)

Private integration: this is an illustrated guide and interface proposal, not a claim of full production acceptance. Open [the bilingual interactive preview](docs/guide/MIMI-PREVIEW.html) locally from a clone; GitHub shows HTML source.


Mimi (秘秘) is a personal agent project combining an AssistHub business backend, Hermes integrations, and a native HTML/CSS/JavaScript web interface. This repository preserves the paired backend and frontend source trees with their Git histories. It is private while publication privacy remediation remains incomplete.

The backend owns canonical state, permissions, jobs and receipts. The frontend connects through a trusted host to Core and Hermes. Hermes itself remains an external runtime dependency; this repository includes the project's extensions, patches and integration code.

## Repository map

| Path | Contents |
|---|---|
| [`backend/`](backend/) | Core, adapters, Hermes extensions, attendance, finance, infrastructure, deployment sources, tests and historical documentation |
| [`frontend/`](frontend/) | Native web UI, Python host adapters, contracts, tests and prior evidence |
| [`tools/superagent.py`](tools/superagent.py) | Common source, preparation, check and explicit launch commands |
| [`tools/superagent/`](tools/superagent/) | Two-source importer and original scaffold |
| [`sources.lock.json`](sources.lock.json) | Pinned source commits, tree identities and import provenance |
| [`docs/OPERATIONS.md`](docs/OPERATIONS.md) | Installation, configuration, startup, logs, backup, updates and rollback |
| [`docs/PUBLICATION.md`](docs/PUBLICATION.md) | Bilingual publication scope, validation and known limits |

## Quick start

Use macOS or Linux with Git, Python **3.11 or newer**, Node.js **24+** and npm. The basic frontend build uses Node's built-in tools and needs no npm packages. Install the Python dependencies into an isolated environment:

```sh
git clone https://github.com/mor765504-gif/Mimi-Superagent.git
cd Mimi-Superagent
python3 --version  # Must be 3.11+; select a newer interpreter if needed.
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-convergence.txt
.venv/bin/python tools/superagent.py sources
.venv/bin/python tools/superagent.py prepare
.venv/bin/python tools/superagent.py check
```

`prepare` creates `frontend/.local/backend -> ../../backend` and refuses conflicting existing paths. `check` runs the frontend registry build, frontend baseline tests, real SQLite/Core finance contract tests and the mandatory portable MCP gate (lifecycle, projection, groups, current authority and two synthetic-native browser journeys). Chrome is required: set `CHROME_BIN` or install Google Chrome/Chromium on PATH. It stops on failure; it is not the entire product test suite.

To reproduce only the MCP gate with a fresh local evidence directory:

```sh
.venv/bin/python tools/check_mcp_lifecycle.py --output "$PWD/.local/mcp-check-repro"
```

The selected Python runs every mandatory gate; nonzero status propagates to the existing root CI entry. Local logs stay in the evidence directory; `artifacts/` contains only the bounded synthetic summary/screenshots/source digests. External-source/native compatibility suites remain a separate configured scope.

Start a disposable local fixture in a separate terminal:

```sh
MIMI_STATE=$(mktemp -d /tmp/mimi-fixture.XXXXXX)
.venv/bin/python tools/superagent.py fixture --state-root "$MIMI_STATE"
```

Open [http://127.0.0.1:18260](http://127.0.0.1:18260). Stop with **Ctrl+C**. The fixture uses synthetic identities and external-service substitutes; protected APIs need its local test session. See the [operations guide](docs/OPERATIONS.md#local-fixture-and-test-session) for authentication and state handling. To automatically launch, probe and stop a temporary fixture:

```sh
.venv/bin/python tools/smoke_fixture.py
```

## Source provenance

| Component | Imported source commit |
|---|---|
| AssistHub backend | `90d1adc2e885c0a6f62f27a57f31347ccaca0320` |
| Mimi UI frontend | `bb351475eec57a0c4b0c72c74ff41acf2cf87722` |

Both complete source trees are preserved byte-for-byte at publication, including executable bits and symlinks. The import has both original commits as parents, retaining **1,840 backend commits and 268 frontend commits**. Unmerged branches and PR discussions remain in the original repositories; they were not silently merged into this baseline. The imported copy is self-contained; cloning it currently requires access to this private repository, but does not require separate access to the original source repositories.

```sh
.venv/bin/python tools/verify_sources.py
# Initial-publication equality check; later intentional product changes may differ:
.venv/bin/python tools/verify_sources.py --exact
```

## Runtime and validation scope

- The current host binds to loopback and validates Host/Origin. Public GitHub visibility does not create an internet-facing application.
- Real services need a trusted host factory, session verification, explicitly configured Hermes and provider bindings. `live` is an explicit binding entry, not an automatic production installer.
- The [root CI](.github/workflows/paired-source.yml) checks provenance, migration tools, the paired baseline and local fixture HTTP behavior. Imported workflows inside the two source directories are preserved as source; they are not automatically active root workflows.
- Complete product integration, real providers, customer workflows, public-domain hosting and production acceptance remain separate. Historical accepted evidence retains its original scope and date.

Start with the [English operations guide](docs/OPERATIONS.md) or [中文运维指南](docs/OPERATIONS.zh-CN.md). Existing backend status and dated deployments are indexed in [`backend/docs/program/NEXT.md`](backend/docs/program/NEXT.md); older plans and component READMEs can describe earlier stages.

## Licenses and contributions

Existing third-party LICENSE/NOTICE files are retained in their original directories. No new blanket license is applied to the combined repository; public visibility alone does not grant a new reuse license. Keep applicable component notices when redistributing.

For changes, use a feature branch/worktree and a pull request. Read [`AGENTS.md`](AGENTS.md) and the affected component rules. Keep credentials, browser sessions, private runtime databases and backups outside Git.
