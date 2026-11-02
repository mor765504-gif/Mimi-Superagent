# Lean Core

Canonical backend for the personal secretary. The Core is intentionally small: one SQLite writer, durable ingest/receipts, jobs, backup/restore, named tools and usage/cost accounting.

Architecture authority: [../docs/architecture/LEAN_CORE.md](../docs/architecture/LEAN_CORE.md).

## Main modules

### Store / jobs / backup

- `assisthub_core/store.py` opens/migrates the database, enforces one active writer with a lock file, validates ingest envelopes, writes receipts and manages content-addressed blobs.
- Journal mode is selected by `journal_mode_for()`: WAL only on SQLite versions with the relevant WAL-reset fix, otherwise DELETE. Do not document WAL as unconditional.
- `jobs.py` leases work with `attempt_id`; stale attempts cannot complete/fail a newer lease.
- `backup.py` uses the SQLite backup API and manifests referenced blobs. A raw copy of a live DB is not a valid snapshot.

### Contracts

`assisthub_core/contracts.py` and the schema migrations define the shared ingest/tool/permission/usage contracts. Consumers import the shared contract; do not create a second public envelope for one adapter.

### Usage / cost

`assisthub_core/usage/` normalizes provider usage, applies versioned pricing, records idempotently by attempt ID and exposes `get_ai_cost`.

Unknown pricing remains `cost_status="unknown"` with no fake zero. Estimated pricing stays labelled estimated.

### Named tools

`assisthub_core/tools/` hosts the Core tool registry. At the 2026-09-23 freeze the MCP bridge exposes 31 named tools: reads (source health, system overview, AI cost, attendance, brief, tasks, waiting, schedule, actions, inbox, context) and commands for tasks, waiting items, events/planning, staged actions/approvals, source projection and the context registry. The per-tool list and schema history are in [../docs/areas/core.md](../docs/areas/core.md). Names without an implementation answer `unavailable` / `not_implemented`.

`mcp_server.py` is a thin stdio bridge for Hermes. It forwards named calls to the Core socket; it is not a direct database client.

`feishu.py` provides a defensive allowlist check in addition to Hermes gateway policy.

### Core server

`assisthub_core/server.py` owns one `Store` and exposes the Unix-socket protocol for ping, ingest, usage, health and named tools.

## Tests

```bash
cd core
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t .
```

Run the relevant subset for local changes. A contract/schema/persistence change warrants broader Core coverage; a documentation-only change does not.
