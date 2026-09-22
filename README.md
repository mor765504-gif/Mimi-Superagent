# AssistHub (RunCaiHub)

Personal AI secretary system. The current runtime direction is **Feishu/Lark → Hermes → AssistHub Lean Core**. AssistHub provides canonical business state, named tools, permissions, scheduling constraints, durable receipts, health data and external projections; it does not rebuild a second general-purpose agent framework.

## Start here

Read in this order:

1. [AGENTS.md](AGENTS.md) — repository authority, engineering discipline and release boundaries.
2. [docs/architecture/LEAN_CORE.md](docs/architecture/LEAN_CORE.md) — the single current architecture.
3. [docs/program/NEXT.md](docs/program/NEXT.md) — current execution queue and concrete blockers.
4. [docs/SERVER_STATE.md](docs/SERVER_STATE.md) — dated production observation. It is not a live status endpoint.

The original AH-001…AH-112 product requirements remain the complete scope baseline. Their original wording stays in [docs/v4-architecture/CAPABILITY_COVERAGE.md](docs/v4-architecture/CAPABILITY_COVERAGE.md). AH-037 RA opportunity monitoring is retired by user decision; the former ChatGPT-first runtime entry is superseded by Feishu → Hermes. Historical architecture documents do not override the current Lean Core.

## Current repository layout

| Path | Responsibility |
|---|---|
| `core/` | Single-writer SQLite Lean Core, named tools, jobs, usage ledger, backup/restore and MCP bridge |
| `adapters/` | Durable source spool, mapping, drain daemon and legacy health bridge |
| `deploy/` | Current deployment templates and Hermes persona source |
| `attendance/` | Attendance/Moodle pipeline imported into the monorepo with history |
| `infra/` | Network/VPN project imported into the monorepo; it keeps stricter local operating rules |
| `ops/` | Deterministic legacy ops probe |
| `bridge/`, `db/`, `vps/` | Compatibility code and dated historical/runtime material |
| `docs/` | Current architecture/program docs plus historical baselines |

As observed in [docs/SERVER_STATE.md](docs/SERVER_STATE.md) on 2026-09-22, the read-only Feishu → Hermes → Core chain was running for attendance, source health, system overview and AI-cost queries, while legacy services still depended on PostgreSQL. Re-observe production before making operational claims or changes.

## Engineering rule

This is a single-user system. Prefer one clear implementation path, one relevant validation pass and one concise delivery record. Preserve rollback, data integrity, permissions, receipts and secret handling; do not reproduce enterprise ceremony that adds no safety.

Historical material from 2026-09-14/16 is indexed under `docs/baseline/` and `docs/v4-architecture/`. It remains useful for provenance, evidence and reusable implementation ideas, but it is not the default construction plan.
