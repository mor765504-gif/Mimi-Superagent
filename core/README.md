# Lean Core

- `assisthub_core/contracts.py`, `assisthub_core/schema_v1.sql`: **controller-owned** shared contracts
  (ingest envelope/receipt, named tool envelope, permissions P0–P3, usage ledger, schema v1, config keys).
  Lanes import them; they never define a second public interface. Changes go through the controller.
- stdlib only, Python ≥ 3.9.
- Test: `cd core && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t .`

## Lane A: `store.py`, `jobs.py`, `backup.py`
- `store.Store(db_path, blob_dir)`: applies `schema_v1.sql` from zero, refuses to open a DB with a
  newer `schema_version`, sets WAL/foreign_keys/busy_timeout, and takes an exclusive `fcntl.flock`
  lock file (`<db_path>.lock`) — a second writer raises `WriterLockError`. `store.open_reader(path)`
  opens read-only (`mode=ro` URI) without the lock. `Store.ingest(envelope)` validates against
  `contracts`, is fenced by blob presence, and returns `accepted`/`duplicate`/`conflict`/`rejected`
  receipts inside a single `BEGIN IMMEDIATE` transaction serialized by an in-process lock (so
  concurrent threads never see `SQLITE_BUSY` or create duplicate rows). `Store.put_blob(bytes,
  media_type)` writes content-addressed files under the blob dir (temp file + fsync + rename).
- `jobs.py`: `enqueue`/`lease`/`complete`/`fail` against the `jobs` table. Leases carry a fresh
  `attempt_id`; `complete`/`fail` are fenced by `(job_id, attempt_id)` and raise
  `jobs.StaleAttemptError` if the lease has moved on. Expired leases are re-leasable. Failing at
  `max_attempts` moves the job to `failed` instead of re-queuing.
- `backup.py`: `snapshot(db_path, blob_dir, dest_dir)` uses the sqlite3 backup API (never copies a
  live `.db` file) and writes a manifest of every referenced blob sha256, copying just those blobs.
  `restore(snapshot_dir, target_db_path, target_blob_dir)` restores via the same backup API and
  returns `True` only if `PRAGMA integrity_check` passes and row counts match the manifest.

## `assisthub_core/usage/` — Usage / cost ledger (Lane C)

- `normalize.py`: raw provider usage block -> unpriced contracts usage record (DeepSeek shape + a
  generic OpenAI/Responses-style fallback + a byte-count estimate for when there is no usage block at all).
- `pricing.py`: versioned price table. Unlisted model/provider -> `cost_status="unknown"`,
  `cost_usd=None` (never 0). The DeepSeek price table is an **unverified TODO-CONFIRM placeholder**
  (see module docstring); every DeepSeek cost is therefore capped at `"estimated"`, never `"known"`,
  until the controller confirms the numbers.
- `ledger.py`: `record(conn_or_writer, usage)` — idempotent `INSERT OR IGNORE` by `attempt_id` against
  `usage_ledger`, or an append-only JSONL fallback sink when given a path/file-like writer instead of a
  `sqlite3.Connection`; `replay_jsonl(conn, path)` replays a JSONL file idempotently.
- `hooks.py`: `observe(call_fn, *, subsystem, provider, requested_model, sink)` — calls a model function,
  extracts usage from its `(result, meta)` return, prices and records it. Recording failures are logged
  and swallowed; `call_fn` failures propagate normally.
- `deepseek_adapter.py`: non-invasive wiring for `bridge/deepseek_bridge.py` (not modified) —
  `wrap(bridge, subsystem=..., sink=...)` returns a drop-in replacement for `DeepSeekBridge.open` that
  records usage from the Responses-shaped body the bridge already produces.
- `query.py`: `get_ai_cost(conn, since, until, group_by=None)` — a `contracts.make_tool_response`
  envelope with known/estimated cost totals summed separately and unknown-cost calls reported as a
  count (never folded into a total as 0), plus a coverage-gap note when any exist.

## Hermes-exposed tools (`assisthub_core/tools/`)

Three read-only P0 tools, each returning a `contracts.make_tool_response` envelope:

- `attendance.py` — `get_attendance`. `LegacyAttendanceAPI` is an HTTP GET to the existing
  assisthub-api `/v1/attendance` (transition source; base URL/token from env, HTTP call
  injected so tests use fakes). `CoreAttendance` is a stub for the not-yet-migrated Core
  tables and always reports `unknown` with a coverage gap.
- `source_health.py` — `get_source_health`. Maps `assisthub_ops` probe observations (an
  injected `reader()`, shaped like `store.PgStore.health_view()`) to a green/yellow/grey/red
  colour per AssistHub source. A stale or missing observation is yellow/grey, never green.
- `system_overview.py` — `get_system_overview`. Aggregates source health, the 3 tools'
  own availability, and pending counts; parent colour comes from CORE/IMPORTANT/OPTIONAL
  source tiers (a Lane B placeholder pending a controller-owned dependency registry).
- `feishu.py` — `is_allowed(open_id, allowlist_env, chat_type)`: pure allowlist guard,
  defense in depth in front of Hermes's own Feishu gateway allowlist. Denies on an empty
  env and denies every group chat; only a `p2p` (DM) chat_type can ever pass.
- `mcp_server.py` — `python -m assisthub_core.tools.mcp_server`: a stdlib-only MCP stdio
  server (newline-delimited JSON-RPC 2.0) exposing the 3 tools above to Hermes. See
  `hermes_config.sample.yaml` for the `mcp_servers:` snippet. Set `ASSISTHUB_MCP_FIXTURES`
  to a JSON file of `{tool_name: tool_response}` to run the server against canned
  responses instead of real backends (used by the subprocess round-trip tests).

Hermes mechanism notes (Hermes Agent v0.21.0, installed at `~/.hermes/hermes-agent`):
custom tools register via `mcp_servers:` (stdio or remote URL) in `~/.hermes/config.yaml`;
Feishu/Lark is a native gateway platform (websocket or webhook), with its own
`FEISHU_ALLOWED_USERS` / `FEISHU_GROUP_POLICY` allowlist in `~/.hermes/.env` that this
package's `is_allowed` duplicates defensively rather than relies on.
## `server.py` (Lane A): `CoreServer`/`serve`
`CoreServer(db_path, blob_dir, socket_path)` opens exactly one `Store` and a threaded
`AF_UNIX` server speaking `core_protocol.py` (ping/ingest/record_usage/report_health/tool,
the last two backed by `Store.report_health` and `tools.registry.call_tool` on a read-only
reader, same writer lock for everything else). `store.Store` now migrates `schema_v1.sql`
then `schema_v2.sql` atomically, from zero or from an existing v1 database. `serve(...)` /
`python -m assisthub_core.server` is the `SIGTERM`/`SIGINT`-aware entry point reading
`ASSISTHUB_DB_PATH`/`_BLOB_DIR`/`_CORE_SOCKET`.
