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
