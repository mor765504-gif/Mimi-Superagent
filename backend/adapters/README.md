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

## Retained integration boundaries

Spool exhaustion and failed durable writes are degraded outcomes. Release queued data only after durable Core acknowledgment. Preserve the Node source, Moodle Docker copy and interoperability fixture together. Tick synchronization and usage imports remain idempotent, with estimated prices labelled. Legacy usage/health bridges remain until producers report directly and rollback consumers are resolved.

Google writes keep stable event identities and readback. Report phone edits/deletions as drift, with explicit adoption before overwrite. Apple Calendar is a display consumer. Turning sent threads into waiting items requires user agreement. Follow-up drafts do not imply send authority. Google MCP account identity follows its configured `HERMES_HOME`; a new account cannot inherit another account's token. The recorded approval decision permits reads and read/archive/star/label changes without a card, while send/reply/trash and calendar create/delete require approval. Bulk label operations retain preview-before-apply, at most 5000 messages and denied TRASH/SPAM. Trash queries remain limited to 500 messages. Keep denied Drive upload/download/share/delete boundaries. See component contracts and the [dated Google record](../docs/history/guidance-20261111/nested/original/docs/areas/google.md) for original scope and deployment distinctions.

Lark means the international service (`FEISHU_DOMAIN=lark`). Status-card delivery, server send success and phone receipt require separate evidence. Share intake preserves original snapshots and signed-download boundaries, with user confirmation before proposals enter Core. AI daily remains an independent profile. Persona authority is [card.json](../deploy/hermes/persona/card.json), with profile/runtime/provenance inputs. Generated SOUL is built, while ROLE carries local duties. Persona text cannot supply business facts or tool authority. Consult the persona-coach skill and NEXT's dated live/source differences before bundle changes. The [secretary archive](../docs/history/guidance-20261111/nested/original/docs/areas/secretary.md) retains historical production and rollback records.
