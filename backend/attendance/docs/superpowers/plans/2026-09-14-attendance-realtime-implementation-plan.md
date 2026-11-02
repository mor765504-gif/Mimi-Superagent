# AssistHub Attendance Realtime Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert the current 15-minute capture + 5-minute extraction polling chain into a low-latency attendance watcher with PostgreSQL wakeups and a persistent extractor daemon, while keeping the existing Neon evidence model, DeepSeek consensus, query API, rollback path and full Moodle sync.

**Architecture:** `attendance_assets` remains the durable queue. The Moodle collector adds a fast attendance-only watcher and emits transaction-commit `pg_notify` wakeups for pending fetched assets. A long-running Python extractor listens for wakeups and also runs a 60-second recovery sweep; linked attendance documents are hash-checked every 2 minutes.

**Tech Stack:** Node.js, Playwright, `pg`, Python 3, psycopg 3, PostgreSQL/Neon, systemd, DeepSeek `deepseek-flash`.

**Spec:** `docs/superpowers/specs/2026-09-14-attendance-realtime-design.md` — its §11 review amendments (A1–A8) override anything below.

## Global Constraints

- Do not replace the existing 15-minute full Moodle sync.
- Reuse the existing persistent Playwright Chromium profile/session.
- No Redis, RabbitMQ, Kafka, Temporal, pg-boss, or new queue table. `attendance_assets` is the durable queue.
- Watcher 90 s ± 15 s jitter; target refresh 30 min; recovery sweep 60 s; linked-doc recheck 2 min.
- Query path makes zero model calls. DeepSeek consensus and validation unchanged.
- No destructive production migration or data deletion; no fabricated rows in production (A2).
- Every task is TDD-first and ends in a commit. One writer per file at a time.

## Phasing (A6)

```text
Phase A  T0 → T1 → T2 → T3 → T4 → T7a → T10 (Node+Python offline) → T11 → T12 (watcher cutover)
Phase B  T5 → T6 → T8 → T7 → T9 → T10 → T11 → T12 (daemon cutover) → T13
```

Phase B starts only after Phase A has soaked in production and latency is still insufficient.

---

### Task 0: Baseline, isolated worktree, spec installation

- [ ] Work on a non-main branch in an isolated worktree.
- [ ] Record `git rev-parse HEAD`; tree clean.
- [ ] Install spec + plan at the paths above.
- [ ] `node --test moodle/` passes.
- [ ] `cd extractor && python3 -m unittest discover -s tests -v` passes (DB-gated tests may skip).
- [ ] Commit `docs: specify realtime attendance pipeline`.

---

### Task 1: Realtime recapture policy (pure Node helpers)

**Files:** `moodle/attendance_helpers.mjs`, `moodle/attendance_helpers.test.mjs`

```js
export function attendanceRecaptureDelayMs({ weekHint, currentWeek, activeMs, previousMs })
export function shouldCaptureDiscussionRealtime({ weekHint, lastCapturedAt, now, currentWeek, activeMs, previousMs })
```

Rules:

```text
unseen discussion            → true
weekHint == null             → activeMs
weekHint == currentWeek      → activeMs
weekHint == currentWeek - 1  → previousMs
older/future known week      → never (null delay) unless unseen
```

- [ ] Failing tests: current week recaptured after 91 s but not after 30 s; no-week thread after 91 s; previous week after 16 min but not 5 min; week 5 in week 8 never.
- [ ] Implement; legacy `shouldCaptureDiscussion()` untouched.
- [ ] `node --test moodle/` passes; commit `feat: add realtime attendance recapture policy`.

---

### Task 2: Split target discovery from target scanning

**Files:** `moodle/attendance_capture.mjs`, create `moodle/attendance_capture.test.mjs`

```js
export function normalizeAttendanceTargets(targets)
export async function discoverAttendanceTargets(page, courses)
export async function captureAttendanceTargets(context, pool, targets, options = {})
export async function captureAttendance(context, pool, courses) // compatibility wrapper
```

Target: `{ courseCode, period, courseId, forumUrl, forumTitle }`.

Options: `{ page, now, currentWeek, lastCaptured, shouldCapture, debugDir }` — `page` reuses a caller-owned page (the watcher's protected page) instead of opening and closing one; `shouldCapture` injects the recapture policy (the wrapper passes the legacy policy).

- [ ] Failing tests for `normalizeAttendanceTargets` (dedupe by forumUrl, drops incomplete targets, stable order).
- [ ] Discovery visits course pages and picks announcement/attendance/news forums (else first 3). Scanning starts from cached `forumUrl` and never revisits course landing pages.
- [ ] Wrapper = one discovery + one scan with legacy policy.
- [ ] Tests pass; commit `refactor: split attendance target discovery from capture`.

---

### Task 3: Independent 90-second attendance watcher loop

**Files:** create `moodle/attendance_watch.mjs`, `moodle/attendance_watch.test.mjs`; modify `moodle/collector.mjs`, `moodle/compose.yaml`, `moodle/Dockerfile`, `moodle/attendance_helpers.mjs` (A1 protected pages)

```js
export async function runAttendanceWatchLoop({ context, pool, page, getCourses, signal, healthSink, deps })
```

Environment defaults:

```text
ATTENDANCE_WATCH_ENABLED=true
ATTENDANCE_WATCH_SECONDS=90
ATTENDANCE_WATCH_JITTER_SECONDS=15
ATTENDANCE_TARGET_REFRESH_MINUTES=30
ATTENDANCE_ACTIVE_RECAPTURE_SECONDS=90
ATTENDANCE_PREVIOUS_WEEK_RECAPTURE_MINUTES=15
```

- [ ] Deterministic tests with injected `sleep`, `now`, `random`, `discover`, `capture`, `ensureSession`: first pass discovers and captures; second pass within 30 min reuses targets; refresh after 30 min; course-set change forces discovery; jitter within ±15 s; logged-out pass does not discover or capture; a thrown pass does not stop the loop; abort stops it.
- [ ] Collector: full-sync page and watcher page are both protected from stray cleanup (A1); `closeStrayPages` takes a protected set.
- [ ] Watcher session check: if the watcher page is not on a Moodle host, navigate it to the courses URL; if still not on Moodle, report `login_required` and skip the pass (the full sync owns login health).
- [ ] When the watcher is enabled the full sync skips end-of-scrape capture (A7). `getCourses` = latest scraped courses, else the `courses` table.
- [ ] Shutdown: SIGTERM/SIGINT aborts the watcher, closes context, ends pool.
- [ ] `/data/health.json` keeps top-level `status` and `at` (Docker healthcheck) and adds an `attendance_watch` block.
- [ ] Pool max 3 (A8). Compose adds watcher env; `MOODLE_SYNC_MINUTES` stays 15. Dockerfile copies `attendance_watch.mjs`.
- [ ] Tests pass; commit `feat: run low-latency Moodle attendance watcher`.

---

### Task 4: PostgreSQL wakeups for durable pending assets

**Files:** `moodle/attendance_capture.mjs`, `moodle/attendance_capture.test.mjs`

- [ ] Fake-client tests: new fetched pending asset → one `pg_notify`; existing extracted → none; unreadable → none; `resource_unreadable` → `pending` → one.
- [ ] `RETURNING id, (xmax = 0) AS inserted, fetch_status, extraction_status`.
- [ ] `SELECT pg_notify('assisthub_attendance_ready', $1)` in the same transaction (delivered on COMMIT) when fetched + pending.
- [ ] Return `{ id, isNew, extractionStatus, wakeRequested }`.
- [ ] Tests pass; commit `feat: notify attendance worker after pending asset commit`.

---

### Task 7a (Phase A): Extractor timer every minute

**Files:** `deploy/systemd/assisthub-attendance-extract.timer`, `README.md`

- [ ] `OnUnitActiveSec=1min` (oneshot service cannot overlap itself). `ATTENDANCE_DOC_RECHECK_MINUTES` stays at its current value until A4 lands.
- [ ] Commit `ops: run attendance extraction every minute`.

---

### Task 5 (Phase B): Exclusive extractor execution and daemon CLI

**Files:** `extractor/attendance/pipeline.py`, create `extractor/attendance/daemon.py`, `extractor/attendance/__main__.py`, tests

- [ ] DB test: second connection gets `{'skipped': 'lock_busy'}` while the first holds `hashtext('assisthub_attendance_extractor')`.
- [ ] Daemon tests with fake `wait_for_wakeup` / `run_once_fn`: runs on notify; runs after recovery timeout; one wake drains all; initial drain at startup.
- [ ] `run_exclusive_once()` acquires/releases the session advisory lock in `finally`. CLI `run` uses it too (A5).
- [ ] LISTEN on a dedicated connection; work on a separate connection; keepalives; liveness check per sweep; exit on connection error (A3).
- [ ] `python -m attendance daemon` with `ATTENDANCE_RECOVERY_SWEEP_SECONDS`, `ATTENDANCE_DOC_RECHECK_MINUTES`, `ATTENDANCE_MAX_ASSETS_PER_RUN`.
- [ ] Commit `feat: add persistent attendance extractor daemon`.

### Task 6 (Phase B): Realtime-safe linked-document checks

- [ ] Unchanged SHA: zero new `docx_image` versions, zero vision calls, latest check row's `checked_at` updated instead of a new row (A4).
- [ ] Changed SHA: new `docx_image` row pending, old same-locator row superseded.
- [ ] `run_once(..., doc_recheck_minutes=...)` threaded explicitly; legacy env default kept.
- [ ] Commit `feat: recheck attendance documents on realtime cadence`.

### Task 7 (Phase B): systemd daemon

- [ ] Service `Type=simple`, `Restart=always`, `RestartSec=5s`, `ExecStart=... -m attendance daemon`, `WantedBy=multi-user.target`; preserve user, env files, hardening.
- [ ] Timer described as transition trigger; `deploy.sh extractor` enables service + timer; `bash -n deploy/deploy.sh`.
- [ ] Commit `ops: run attendance extractor as supervised daemon`.

### Task 8 (Phase B): Model cooldown

- [ ] Tests with injected clock: 60 → 300 → 900 → 1800 s; success resets; notifications during cooldown only set a dirty flag.
- [ ] Assets stay pending; `model_quota_exhausted` does not burn attempts.
- [ ] Commit `fix: back off attendance vision when provider is blocked`.

### Task 9 (Phase B): Worker health

- [ ] Daemon logs one JSON line per drain: `trigger, started_at, finished_at, summary, model_cooldown_seconds`; no bytes, URLs with credentials or keys.
- [ ] Commit `obs: expose realtime attendance worker health`.

---

### Task 10: Integration verification

- [ ] `node --test moodle/`; `python3 -m unittest discover -s tests -v`.
- [ ] `node --check` on every changed `.mjs`; `python3 -m py_compile extractor/attendance/*.py`; `bash -n deploy/deploy.sh`.
- [ ] Query path never imports vision/transport.
- [ ] Diff review: no new queue, second profile, or read-path model calls.

### Task 11: VPS preflight

- [ ] `deploy/deploy.sh release`; `deploy/deploy.sh db-test` green (throwaway schema; wakeup/recovery acceptance for Phase B lives here, A2).
- [ ] Capture `systemctl cat` of current service/timer and the Moodle backup path for rollback. Never print secret files.
- [ ] **Ask the user before production cutover.**

### Task 12: Production cutover and acceptance

- [ ] `deploy/deploy.sh moodle`; container healthy; login preserved; logs show watcher passes ≈ every 90 s without assignment scraping.
- [ ] Phase A: `deploy/deploy.sh extractor` installs the 1-minute timer.
- [ ] Phase B: daemon active; timer active (waiting).
- [ ] Observe natural events only (A2); `/health` 200; `/v1/attendance?week=<current>` semantics unchanged.
- [ ] Roll back immediately on any gate failure; never delete new rows.

### Task 13: Soak and timer retirement (Phase B)

- [ ] Evidence: no duplicate DeepSeek reads, no lost pending rows, watcher stays logged in, full sync still succeeds, stable CPU/memory, unchanged docs cause no model calls.
- [ ] `systemctl disable --now assisthub-attendance-extract.timer`; service stays active.
- [ ] README steady state; final whole-branch review against RT-01…RT-12.
