# AssistHub (RunCaiHub)

Personal AI secretary system. The current runtime direction is **Feishu/Lark → Hermes → AssistHub Lean Core**. AssistHub provides canonical business state, named tools, permissions, scheduling constraints, durable receipts, health data and external projections; it does not rebuild a second general-purpose agent framework.

## Start here

Read in this order:

1. [AGENTS.md](AGENTS.md) — repository authority, engineering discipline and release boundaries.
2. [docs/architecture/REPOSITORY.md](docs/architecture/REPOSITORY.md) — 仓库总控模型：main 是总控，worktree 是施工现场，板块划分，文档分层，最低权限默认值。
3. [docs/architecture/LEAN_CORE.md](docs/architecture/LEAN_CORE.md) — the single current architecture.
4. [docs/program/NEXT.md](docs/program/NEXT.md) — current execution queue and concrete blockers.
5. [docs/plans/README.md](docs/plans/README.md) — 尚未落地的规划与待决事项。
6. [docs/SERVER_STATE.md](docs/SERVER_STATE.md) — dated production observation. It is not a live status endpoint.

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
| `docs/architecture/`, `docs/program/` | Current architecture, repository model, product scope, execution queue |
| `docs/plans/` | Plans not yet landed, pending decisions |
| `docs/history/` | Superseded architecture, baselines and dated observations (read-only) |

As observed in [docs/SERVER_STATE.md](docs/SERVER_STATE.md) on 2026-09-22, the read-only Feishu → Hermes → Core chain was running for attendance, source health, system overview and AI-cost queries, while legacy services still depended on PostgreSQL. Re-observe production before making operational claims or changes.

## Engineering rule

This is a single-user system. Prefer one clear implementation path, one relevant validation pass and one concise delivery record. Preserve rollback, data integrity, permissions, receipts and secret handling; do not reproduce enterprise ceremony that adds no safety.

Historical material from 2026-09-14/16 is indexed in [docs/history/](docs/history/README.md). It remains useful for provenance, evidence and reusable implementation ideas, but it is not the default construction plan.
