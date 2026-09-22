# Source adapters (Lane D)

Durable spool between the existing collectors (WhatsApp/Baileys, Moodle/Playwright,
attendance extractor) and Lane A's Core `ingest(envelope) -> receipt`. Nothing here
talks to Postgres, Core's socket, or the network — collectors keep writing Postgres
exactly as before; the spool append is an additional, flag-guarded step.

## Layout
- `spool/` — Python durable file spool. `FileSpool(root, source).append(envelope)`
  writes one file per envelope (temp + fsync + atomic rename + dir fsync) under
  `<root>/<source>/`. `.drain(submit)` submits oldest-first against an injected
  `submit(envelope) -> receipt` callable, releases files whose receipt status is in
  `contracts.SPOOL_RELEASABLE`, moves `rejected` receipts to `<source>/dead-letter/`,
  and stops (keeping the file) on any exception or timeout from `submit` — one retry
  owner, no reordering. `append()` raises `SpoolFull` (never silently drops) past
  `max_files`/`max_bytes`. `.status()` reports queued count, dead-letter count, oldest
  file age, and the last drain error, for `get_source_health` later.
- `spool-node/spool.mjs` — Node equivalent, append-only (draining is always done by
  the Python side). Writes the *same* on-disk format (`*.json`, temp+fsync+rename+dir
  fsync) so a Node collector and the Python drainer can share one spool directory.
  `canonicalJson()`/`contentHash()` reproduce `contracts.canonical_json`/
  `content_hash` byte-for-byte; `adapters/tests/test_spool_node_hashes.py` is the
  cross-language proof (skips cleanly if `node` is not on `PATH`).
- `mapping/` — pure functions from each collector's existing row/item shape (the
  params actually bound in its `INSERT`, not the raw scrape) to a contract-valid
  envelope. Field assumptions are documented as comments in each module, next to the
  INSERT they were derived from:
  - `whatsapp.py` — `wa_messages` INSERT in `vps/opt-assisthub/collector/collector.mjs`.
  - `moodle.py` — `assignments` INSERT in the reference `moodle/collector.mjs`.
  - `attendance.py` — `attendance_codes` INSERT in the reference
    `extractor/attendance/pipeline.py`.
- `tests/` — everything above, plus an interop test that appends via the Node module
  and drains via the Python `FileSpool` to prove the two share one format.

## Collector integration
`vps/opt-assisthub/collector/collector.mjs` gained one flag-guarded block: if
`ASSISTHUB_SPOOL_DIR` is set, `storeMessage()` also builds an envelope (via
`spool-node`'s `makeEnvelope`) and appends it to the spool after its existing
Postgres commit. Unset (the default), behaviour is unchanged. The Moodle/attendance
collectors are read-only reference code in a separate repo and were not modified;
their spool integration is future work for whoever owns that repo.

- `drain/` — `python -m adapters.drain` daemon: discovers `ASSISTHUB_SPOOL_DIR`
  subdirectories in `contracts.SOURCES`, drains each via `CoreClient(
  ASSISTHUB_CORE_SOCKET).ingest`, jittered/capped backoff on Core failure (reset on a
  clean cycle), one flock'd drainer per root, atomic `<root>/drain_status.json` for
  the future `get_source_health`. `--once` for cron (exit 2 = Core problem); SIGTERM/
  SIGINT drain cleanly. Template unit: `deploy/systemd/assisthub-drain.service`. Each
  reachable cycle also `report_health`s per-source + `drain` totals (rule in
  `daemon.py`'s docstring; failures there are logged, never block draining).
- `ops_bridge/` — `python -m adapters.ops_bridge --once` maps legacy Postgres
  `ops_health` rows to `report_health` observations (`--dsn-env`, DSN never logged).
  Template units: `deploy/systemd/assisthub-ops-bridge.{service,timer}`.

## Running the tests
```
cd core && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t .
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest discover -s adapters -t .
```
