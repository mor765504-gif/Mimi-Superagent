# assisthub-attendance

An attendance-code extraction sub-pipeline for AssistHub. It adds to the existing Moodle ingestion; it does not replace it.
Moodle login, the 15-minute full sync, Neon and the Secretary API are all reused.
Realtime design and plan: `docs/superpowers/specs/2026-09-14-attendance-realtime-design.md`, `docs/superpowers/plans/2026-09-14-attendance-realtime-implementation-plan.md` (Phase A is live in this code).

```
assisthub-moodle (one persistent Playwright session)
  ├─ full sync page            courses + assignments, every 15 min
  └─ attendance_watch.mjs      own page, every 90 s ± 15 s
       forum targets cached (rediscovered every 30 min or when courses change)
       current week / no-week threads reopened every 90 s, previous week every 15 min, older never
       └─ attendance_capture.mjs  open the original Moodle post → text/tables/links + image bytes
         │   (Gmail is not a source of truth)
         ▼
Neon: attendance_posts / attendance_assets (evidence, sha256, provenance; pending rows are the work queue)
         │   pg_notify('assisthub_attendance_ready', asset_id) on commit (wake hint for Phase B daemon)
         ▼
assisthub-attendance-extract.timer (host, every 1 min)
  ├─ moodle_text   → text_parser (no model)
  ├─ moodle_image  → vision gate (see below) → DeepSeek deepseek-flash, two-read consensus + tiebreak
  └─ linked_document → Google Doc export DOCX → word/document.xml document order
                      "Week N" heading ↔ following image (never imageN.png) → vision
         ▼
validate.py (character uncertainty / week-date cross-check / structural validation) → attendance_codes
         ▼
get_my_attendance_codes(week)  ← GET /v1/attendance?week=N, /v1/secretary/brief.attendance
         (deterministic lookup, model_calls = 0)
```

## Layout

| Path | Contents |
|---|---|
| `moodle/` | Production collector (baseline commit a70bdc7) + `attendance_helpers.mjs` / `attendance_capture.mjs` / `attendance_watch.mjs` |
| `migrations/012_attendance_codes.sql` | Idempotent migration; seeds the S2 2026 teaching weeks and the student's classes |
| `migrations/014_s2_2026_sem_break.sql` | Moves S2 2026 weeks 9-12 past the 21-27 Sep mid-semester break |
| `extractor/attendance/` | `docx_map` `documents` `vision` `transport` `validate` `text_parser` `pipeline` `query` |
| `api/attendance_api.py` | Wraps the pinned API release and adds `/v1/attendance` |
| `deploy/` | `deploy.sh`, systemd units |

## Status semantics

`not_published` · `candidate_found` · `resource_unreadable` · `extraction_ambiguous` · `group_unknown` · `code_verified`

- An image that can't be downloaded or a DOCX without access → `resource_unreadable`, never "no code".
- Vision output containing `?`, confidence below 0.99, or dates in the image that contradict the heading week → `ambiguous`; the code is not shown as your code.
- No class mapping → returns every candidate group with `needs_group_mapping=true`; it never guesses.

## When an image is read by the model (vision gate)

Everything up to the model call is program logic and costs no tokens: the collector keeps only attendance-looking posts and content images, post text and tables go through `text_parser`, and DOCX images are mapped to weeks by headings. A pending image then goes to the model **unless** one of these rules applies (`pipeline.vision_skip_reason`):

1. `same_image_already_read`: identical bytes for the same course and week were already read to a final result.
2. `past_week`: `week_hint` is before the current teaching week.
3. `post_text_has_my_code`: the text of the same post already gave every one of my classes (`student_class_map`) a verified code for that week.

A skipped image is set to `superseded` with `extraction_error='skipped:<rule>'` and an audit row in `attendance_extraction_runs`. Images with no week hint, and replaced images from the same post (test J), are still read.

## Student classes (student_class_map)

MGW3681 T3 · BTW3201 T5 · MGM3782 T3 · MKW1120 T10 (S2 2026)

## Common commands

```bash
node --test moodle/                                   # discovery/image-filter tests
cd extractor && python3 -m unittest discover -s tests # offline tests (DB tests are skipped)
deploy/deploy.sh release && deploy/deploy.sh db-test  # PostgreSQL tests in a throwaway schema on the VPS
deploy/deploy.sh all
```

On the VPS:

```bash
cd /opt/assisthub/attendance/current/extractor
runuser -u assisthub -- /opt/assisthub/intelligence-eval/venv/bin/python \
  /opt/assisthub/intelligence-production/current/deploy/run_with_env.py /etc/runcaihub/secrets/neon-app.env -- \
  /opt/assisthub/intelligence-eval/venv/bin/python -m attendance query --week 8
```

## Rollback

- Collector: copy the files back from `/opt/assisthub/moodle/backups/attendance-*/`, then `docker compose build && up -d`
  (or set `ATTENDANCE_WATCH_ENABLED=false` to fall back to capture after each 15-minute full sync; `ATTENDANCE_CAPTURE_ENABLED=false` disables capture entirely).
  `/data/health.json` → `attendance_watch` shows the watcher's last pass.
- API: delete `/etc/systemd/system/assisthub-api.service.d/zz-attendance.conf` → `daemon-reload` → `restart assisthub-api`.
- Extraction: `systemctl disable --now assisthub-attendance-extract.timer`.
- The tables are additive only and do not change any existing table.

## Notifications

`attendance_notifications` is a deduplicated outbox. It only records a new verified code for your class this week, a change to an already verified code, or a failure that needs your action.
AssistHub currently has no outbound push channel (the WhatsApp collector is read-only), so notifications appear in the brief/API and no messages are sent.

## Moodle resource reads

The current Hermes → Core MCP → `adapters/moodle_gateway` → Node gateway path
uses `read_moodle(object_ref, freshness="current")` for a catalogued `resource`
module. Its named resource route reuses the controlled pluginfile/CDN binary
transport, including authentication, DNS/address pinning, redirect allowlists
and credential-free CDN requests. HTML resource wrappers also fetch their
published same-origin pluginfile links. Folder/forum reads still enumerate
attachments; assignment bundles retain their existing download behavior.

Core adopts verified originals before extracting PDF text with the existing
`pypdf==6.14.2` runtime dependency (`adapters/secretary_school/requirements.txt`).
`data.text` and `data.extracted_files[].pages` contain text with one-based physical
page numbers and original evidence. Cached reads preserve that same result.
Login/403 errors retain the specific cause in the error message. Blank, encrypted,
malformed or unsupported files and extraction budgets remain explicit partial
results; no OCR or provider call runs. A credential-free parser process limits
each PDF to 15 seconds of wall time and 10 CPU seconds (plus 512 MiB of address
space on production Linux). Output is bounded to 500 pages and 60,000 characters.
Original download limits remain unchanged. Parser exhaustion retains the
original and reports `pdf_parse_budget_exceeded`.

DOCX resources (including some catalogued past assessment files) use the same
isolated worker and text budget. `extracted_files[].paragraphs` contains body
and table text with document paragraph numbers; DOCX has no reliable physical
page numbers without rendering. Main XML is capped at 16 MiB, DTDs are refused,
and extra header/footer/footnote parts are reported as unextracted. No archive
is unpacked to disk, no external reference is followed, and no new dependency
or provider is required.

## Compatibility and evidence constraints

Retain PostgreSQL and `/v1/attendance` compatibility while Core and other callers rely on them. Retirement requires consumer migration, observable replacement health and a viable rollback. Update class mappings and teaching-week seeds for a new class or term. Verified codes, resource-unreadable results and ambiguous extraction retain their distinct meanings. Historical deployment and external-document failures remain in the [dated area record](../docs/history/guidance-20261111/nested/original/docs/areas/attendance.md).
