# AssistHub (RunCaiHub)

> **当前状态入口：[Mimi 当前状态与工作入口](docs/program/NEXT.md)。** 先区分集成代码、已验收候选、部署记录与设计设想。UI26 的接受结论、Persona 的仓库/线上差异及上下文证据均在该页标识；旧报告不能直接覆盖后续结论。

Personal AI secretary system. The current runtime direction is **Feishu/Lark → Hermes → AssistHub Lean Core**. AssistHub provides canonical business state, named tools, permissions, scheduling constraints, durable receipts, health data and external projections; it does not rebuild a second general-purpose agent framework. The UI26 frontend lives in [mimi-ui-integration-lab](https://github.com/mor765504-gif/mimi-ui-integration-lab); its integration and acceptance references are indexed in the same current-state entry, not a separate backend.

## Start here

Read in this order:

1. [docs/program/NEXT.md](docs/program/NEXT.md): current state, version/evidence labels and workstream pointers.
2. [AGENTS.md](AGENTS.md): repository authority, engineering discipline and release boundaries.
3. [docs/architecture/REPOSITORY.md](docs/architecture/REPOSITORY.md): 仓库总控模型、板块归属与文档分层。
4. [docs/architecture/LEAN_CORE.md](docs/architecture/LEAN_CORE.md): the current architecture.
5. [docs/plans/README.md](docs/plans/README.md): 尚未落地的规划与待决事项，不作为已实现功能清单。
6. [docs/SERVER_STATE.md](docs/SERVER_STATE.md): dated production observations, not a live status endpoint.

The original AH-001…AH-112 product requirements remain the complete scope baseline. Their original wording stays in [docs/architecture/CAPABILITY_COVERAGE.md](docs/architecture/CAPABILITY_COVERAGE.md). AH-037 RA opportunity monitoring is retired by user decision; the former ChatGPT-first runtime entry is superseded by Feishu → Hermes. Historical architecture documents do not override the current Lean Core.

## Current repository layout

| Path | Responsibility |
|---|---|
| `core/` | Single-writer SQLite Lean Core, named tools, jobs, usage ledger, backup/restore and MCP bridge |
| `adapters/` | Durable source spool, mapping, drain daemon and legacy health bridge |
| `deploy/` | Current deployment templates and Hermes persona source |
| `attendance/` | Attendance/Moodle pipeline (formerly `assisthub-attendance`, deleted 2026-09-24) |
| `infra/` | Network/VPN project (formerly `runcaihub-infra`, deleted 2026-09-24); it keeps stricter local operating rules |
| `ops/` | Deterministic legacy ops probe |
| `sre/` | VPS operations: state mirror to branch `state/vps` (every minute), node self-test, drift against main; the 「维修利亚的秘秘」 ops agent |
| `bridge/`, `db/`, `vps/` | Compatibility code and dated historical/runtime material |
| `docs/architecture/`, `docs/program/` | Current architecture, repository model, product scope, state/evidence entry and execution pointers |
| `docs/plans/` | Plans not yet landed, pending decisions |
| `docs/history/` | Superseded architecture, baselines and dated observations (read-only) |

Historical observation only: [docs/SERVER_STATE.md](docs/SERVER_STATE.md) recorded the read-only Feishu → Hermes → Core chain on 2026-09-22 for attendance, source health, system overview and AI-cost queries, while legacy services still depended on PostgreSQL. This is not a current product-capability inventory. Follow NEXT for later accepted results and dated deployments; re-observe production before making operational claims or changes.

## Engineering rule

This is a single-user system. Prefer one clear implementation path, one relevant validation pass and one concise delivery record. Preserve rollback, data integrity, permissions, receipts and secret handling; do not reproduce enterprise ceremony that adds no safety.

Historical material from 2026-09-14/16 is indexed in [docs/history/](docs/history/README.md). It remains useful for provenance, evidence and reusable implementation ideas, but it is not the default construction plan.
