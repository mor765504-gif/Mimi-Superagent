# AssistHub Attendance Realtime Pipeline Design

**Date:** 2026-09-14
**Repository:** `mor765504-gif/assisthub-attendance`
**Status:** Approved in chat, with the review amendments in §11 (which take precedence over earlier sections).

## 1. Goal

Reduce the normal publication-to-query latency for attendance codes from the current polling chain (Moodle full sync every 15 minutes + extractor timer every 5 minutes) to an event-driven path:

- Moodle inline-image / forum-post attendance updates: normally visible in `/v1/attendance` within **2 minutes**.
- Linked Google Doc attendance updates: normally visible within **3 minutes**.
- Once an `attendance_assets` row is committed as `pending`, extraction should begin within **5 seconds P95** while the worker is healthy (Phase B; Phase A target is ≤ 60 s, see §11 A6).
- Query time remains deterministic with **zero model calls**.

This design must preserve the current persistent Moodle Playwright login, current evidence/provenance tables, DeepSeek two-read consensus, validator, API and rollback semantics.

## 2. Non-goals

This change does not:

- replace the existing 15-minute full Moodle assignment/course sync;
- add Redis, RabbitMQ, Kafka, Temporal, pg-boss, or a second durable queue;
- redesign `attendance_codes`, `attendance_posts`, or `attendance_assets`;
- make Gmail a source of truth;
- change DeepSeek consensus/validation rules;
- change `/v1/attendance` response semantics;
- add outbound messaging.

## 3. Existing architecture being preserved

Current capture already writes evidence to `attendance_posts` and `attendance_assets`. A fetched extractable asset is represented durably by:

```text
attendance_assets.fetch_status = 'fetched'
attendance_assets.extraction_status = 'pending'
```

The existing host extractor reads those rows and produces `attendance_codes`. Therefore `attendance_assets` remains both the evidence store and the durable processing queue. No additional queue table is introduced.

The current `run_once()` sequence remains the canonical work unit:

```text
linked document check
→ pending asset extraction
→ missing-row retry
→ notification outbox
```

## 4. Target architecture

```text
                         Moodle persistent Chromium context
                                      │
                    ┌─────────────────┴─────────────────┐
                    │                                   │
             Full Moodle sync                  Attendance watcher
                every 15m                          every 90s
                    │                                   │
          courses / assignments               cached attendance forums
                    │                          active/current discussions
                    └──────────────┬────────────────────┘
                                   ▼
                             Neon PostgreSQL
                           attendance_assets
                        durable pending work state
                                   │
                     transaction-commit PG NOTIFY
                                   ▼
                         Attendance extractor daemon
                    LISTEN + 60s recovery sweep + systemd
                                   │
                 ┌─────────────────┼─────────────────┐
                 ▼                 ▼                 ▼
             text parser       DOCX mapper      DeepSeek vision
                                                 2-read consensus
                 └─────────────────┼─────────────────┘
                                   ▼
                              validation
                                   ▼
                           attendance_codes
                                   ▼
                            /v1/attendance
```

## 5. Core design decisions

### 5.1 Durability and wakeup are separate

`attendance_assets` is the durable queue. PostgreSQL `NOTIFY` is only a wakeup hint. If a notification is lost, the pending row remains. The daemon performs a recovery sweep at least every 60 seconds and drains all pending work. A notification payload never contains business facts; it contains only the asset id or a fixed wake signal.

### 5.2 A wake drains the queue

Every wake executes the normal drain logic over all pending rows, so one later notification also recovers any earlier lost notification.

### 5.3 Same Moodle login, separate schedules

The existing persistent Chromium context is retained. The collector runs two logical loops with separate pages:

- `fullSyncLoop`: current 15-minute assignment/course ingestion.
- `attendanceWatchLoop`: 90-second attendance watcher.

No second browser profile or second Moodle login is created.

### 5.4 Fast watcher does not rescan the whole LMS

The watcher keeps an in-memory cache of attendance-relevant forum targets, refreshed every 30 minutes and whenever the course set changes. The 90-second loop scans cached forum targets and only opens a discussion when capture policy says it is needed.

### 5.5 Active-week recapture policy

```text
ATTENDANCE_WATCH_SECONDS=90
ATTENDANCE_WATCH_JITTER_SECONDS=15
ATTENDANCE_TARGET_REFRESH_MINUTES=30
ATTENDANCE_ACTIVE_RECAPTURE_SECONDS=90
ATTENDANCE_PREVIOUS_WEEK_RECAPTURE_MINUTES=15
ATTENDANCE_DOC_RECHECK_MINUTES=2
ATTENDANCE_RECOVERY_SWEEP_SECONDS=60
```

- unseen discussion: capture immediately;
- current teaching week: eligible for recapture after 90 seconds;
- previous week: eligible after 15 minutes;
- older/future known-week discussion: not actively recaptured;
- persistent/no-week attendance thread: eligible every 90 seconds;
- target discovery refresh: every 30 minutes.

### 5.6 Linked documents are watched independently of new Moodle posts

The daemon rechecks linked attendance documents every 2 minutes. Existing SHA-256 comparison remains authoritative: unchanged SHA → no new child assets and no model calls; changed SHA → map document order, create new `docx_image` asset versions, drain.

### 5.7 Single active extractor

All extractor entry points share a PostgreSQL advisory lock; a second `run` exits cleanly with `{'skipped': 'lock_busy'}`.

```sql
SELECT pg_try_advisory_lock(hashtext('assisthub_attendance_extractor'));
```

### 5.8 DeepSeek failure must not stop capture

Retryable model failures leave the asset pending and set a daemon cooldown `60s → 300s → 900s → 1800s`. Text parsing and document discovery continue during cooldown; the daemon must not tight-loop.

## 6. Frozen interfaces

### Node / Moodle

```js
export async function discoverAttendanceTargets(page, courses)
// -> [{ courseCode, period, courseId, forumUrl, forumTitle }]

export async function captureAttendanceTargets(context, pool, targets, options = {})
// -> { courses, forums, discussions, posts, images, unreadable, newAssets, errors }
```

`captureAttendance(context, pool, courses)` remains as a compatibility wrapper.

`upsertAsset()` returns `{ id, isNew, extractionStatus, wakeRequested }`. If the resulting row is `fetch_status='fetched'` and `extraction_status='pending'`, the same transaction executes `SELECT pg_notify('assisthub_attendance_ready', $1)` with the asset id.

### Python / extractor

```python
def run_once(conn, vision, period='S2 2026', fetcher=fetch_docx,
             limit=25, now=None, doc_recheck_minutes=None) -> dict: ...

def run_exclusive_once(conn, vision, period='S2 2026', fetcher=fetch_docx,
                       limit=25, now=None, doc_recheck_minutes=None) -> dict: ...

def run_daemon(connect_fn, vision_factory, *, period, limit,
               channel='assisthub_attendance_ready',
               recovery_seconds=60, doc_recheck_minutes=2) -> None: ...
```

CLI gains `python -m attendance daemon`.

## 7. Systemd target state

`assisthub-attendance-extract.service` becomes `Type=simple`, `Restart=always`, `RestartSec=5s`, `ExecStart=... -m attendance daemon`, `WantedBy=multi-user.target`. The timer is retained during the first soak, then disabled.

## 8. Rollout

- **Release A (dual-safe):** deploy, keep timer, start daemon, advisory lock prevents duplicates, observe a real Moodle image publication and a linked-doc check.
- **Release B:** `systemctl disable --now assisthub-attendance-extract.timer` after soak.

## 9. Rollback

No schema rollback. Set `ATTENDANCE_WATCH_ENABLED=false` or restore collector files from the backup directory; restore the previous oneshot service + timer. Rows written by the new release remain valid and are not deleted.

## 10. Acceptance gates

| Gate | Requirement |
|---|---|
| RT-01 | New Moodle attendance image becomes an `attendance_assets` row within 120s P95. |
| RT-02 | New pending fetched asset begins extraction within 5s P95 when daemon is healthy. |
| RT-03 | Lost NOTIFY is recovered by 60s sweep. |
| RT-04 | Worker restart drains pending rows without duplicate code writes. |
| RT-05 | Identical repeated image causes zero additional DeepSeek reads after extraction. |
| RT-06 | Same locator with changed SHA creates a new asset version and preserves previous code history. |
| RT-07 | Unchanged linked DOCX causes zero DeepSeek reads. |
| RT-08 | Changed linked DOCX is visible through `/v1/attendance` within 3 minutes under healthy conditions. |
| RT-09 | DeepSeek outage does not stop Moodle capture; state remains pending/degraded, not “no code”. |
| RT-10 | `/v1/attendance` performs zero model calls. |
| RT-11 | Existing Node and Python offline tests remain green. |
| RT-12 | Existing DB tests remain green on the VPS throwaway schema. |

## 11. Review amendments (2026-09-14, take precedence)

- **A1 — Protected pages.** `closeStrayPages` currently keeps a single page and closes every blank page (and login pages once logged in). The watcher page starts blank and may sit on the login host when the session expires, so it would be closed by the full sync. Stray cleanup must skip a *set* of protected pages (full-sync page + watcher page).
- **A2 — No fabricated production rows.** Wakeup and restart-recovery acceptance (RT-02/03/04) are proven in the VPS throwaway schema (`deploy.sh db-test`). The runtime role has no DELETE, so test rows written to production could not be removed. Production only observes natural events.
- **A3 — Daemon connection liveness.** LISTEN and work use separate connections, both with TCP keepalives, against the direct (non-pooler) Neon host (the pooler does not support LISTEN). Each recovery sweep verifies the listen connection; any connection error exits the process so systemd restarts it.
- **A4 — Document check rows.** At a 2-minute cadence, inserting one `attendance_document_checks` row per unchanged check is ~720 rows/doc/day and the runtime role cannot prune. An unchanged-SHA check updates `checked_at` of the latest fetched row instead of inserting.
- **A5 — Every extractor entry point locks.** The CLI `run` command also goes through `run_exclusive_once`.
- **A6 — Phasing.** Phase A = watcher (T1–T4) + extractor timer at 1 minute: ≈ 3 min publication-to-query with ~half the change. Phase B (daemon, T5–T8) only after Phase A soak shows it is still needed.
- **A7 — No duplicate capture.** When `ATTENDANCE_WATCH_ENABLED` is on, the full sync no longer runs attendance capture at the end of `scrape()`; the watcher owns it. The watcher's course list is the latest scraped course list, falling back to the `courses` table before the first full sync completes.
- **A8 — Pool size.** The collector pg pool grows from 2 to 3 so the watcher never waits behind a full-sync snapshot transaction.
