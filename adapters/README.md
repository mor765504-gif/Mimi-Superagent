# Source adapters

Adapters sit between existing collectors/ops and the Lean Core. They preserve source-specific acquisition logic while standardizing durable ingest and health reporting.

Architecture authority: [../docs/architecture/LEAN_CORE.md](../docs/architecture/LEAN_CORE.md).

## Durable spool

- `spool/`: Python file spool. Append is temp + fsync + atomic rename; drain is oldest-first. Accepted/duplicate receipts release files; rejected items go to dead-letter; Core/network errors retain queued data.
- `spool-node/spool.mjs`: Node append implementation using the same on-disk envelope and content-hash rules.
- `drain/`: one flock-protected drainer per root, submitting through the Core socket with bounded backoff.
- `mapping/`: source-specific mapping from the existing collector write shape to the shared ingest envelope.
- `ops_bridge/`: compatibility bridge from legacy PostgreSQL ops observations into Core health. Keep it until the legacy health producer is replaced.
- `usage_bridge/`: copies existing model-usage records into Core's usage ledger: legacy PostgreSQL `ai_model_usage` rows (one per call) and Hermes `session_model_usage` growth (crash-safe deltas). Deterministic attempt_ids make re-runs no-ops. Keep until the producers report to Core directly.
- `secretary_tick/`: periodic upkeep over the Core socket — project Moodle deadlines into tasks (`sync_source_tasks`), then re-plan (`plan_schedule`). Both are idempotent and decided by Core.
- `google_sources/`: read-only Gmail and Drive readers (recent inbox, threads awaiting a reply, files others changed) into Core source events every 15 minutes. See its README.
- `gcal_projection/`: projects Core's schedule onto a dedicated Google Calendar (writes only to its own calendar, idempotent ids, readback, phone edits reported as drift and never overwritten). See its README for the one-time authorization.
- `lark_status/`: renders Core's system overview as Lark status cards (current card updated in place, deduplicated degradation/recovery pushes). See its README.
- `ai_daily/`: the separate 「AI日报」 Lark bot: pushes 橘鸦AI早报's headlines once a day and serves its issues to that bot's own Hermes profile over MCP. Outside Core. See its README.
- `share_intake/`: a ChatGPT share link the user sends → Markdown snapshot with a signed download link → one DeepSeek pass → proposals the user confirms → existing Core commands (plus the new context registry). See its README.

## Monorepo collector integration

The repository now contains the imported Attendance/Moodle pipeline under `attendance/`. Production status is separate from source layout; see the dated [../docs/SERVER_STATE.md](../docs/SERVER_STATE.md).

As of that recorded state:
- Moodle and attendance were feeding the Lean Core spool.
- WhatsApp was intentionally disabled; its source path must not be described as healthy merely because adapter code exists.
- Legacy PostgreSQL writes still coexist for compatibility.

### Moodle Docker copy

`adapters/spool-node/spool.mjs` is the hand-maintained Node source. `attendance/moodle/lean_spool.mjs` is copied into the Moodle Docker build context and must be synchronized with its fixture when the source changes. Do not edit the copy independently.

## Tests

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest discover -s adapters -t .
```

When the shared Node spool source changes, also run the Moodle copy/interop tests that cover the affected format. Unchanged sources do not require repeated full-repository checks.
