# Google Calendar projection

Writes Core's schedule (timed commitments and all-day work, the next 14 days) onto a dedicated secondary Google Calendar, so it shows up on the phone. Google is a projection: Core stays the source of truth.

## Rules
- **Own calendar, own events only.** Scope is `calendar.app.created`: the app can create its own secondary calendar and manage events there. It cannot see or change any other calendar. Every event also carries a private `assisthub_key`.
- **Idempotent.** A Google event id is derived from its key, so a retried insert finds the event instead of duplicating it. Day plans are keyed by task and local date; pieces on the same date are combined. An unchanged plan causes no churn. WORK_BLOCKs are not projected; owned future legacy projections are removed by the existing cleanup.
- **Readback.** After every write, the title, start and end are compared with what was sent. A mismatch is reported, not counted as success.
- **Phone edits win.** Before any update or delete, the event's etag is compared with the one recorded at the last write. An event edited or deleted on the phone is reported as drift and left alone. It is never overwritten and never copied into Core. `--adopt KEY` takes ownership back when the user says so.
- **History stays.** Past events are not deleted when they leave the window. An all-day plan on today or a future date is removed when moved or completed; dates use UTC+8 and Google's exclusive next-day end.

## One-time authorization (the user runs it)

1. In Google Cloud: create a project, enable **Google Calendar API**, create an OAuth client of type **Desktop app**, add your account as a test user, and download the JSON.
2. Copy it to the server as `/etc/assisthub-core/gcal-client.json` (root, 0600).
3. Run `start`, open the printed link and agree. The browser then lands on a `localhost:1` page that does not load; that is expected.
   ```bash
   cd /opt/assisthub-lean/current && sudo PYTHONPATH=core:. python3 -m adapters.gcal_projection.auth start --client-secret /etc/assisthub-core/gcal-client.json --pending /root/gcal-pending.json
   ```
4. Run `finish` and paste the full address from the browser. The input is not echoed. It durably records the exchanged credentials in the private pending file, writes the credentials (0600) and creates the calendar "秘书（AssistHub）", then prints `ASSISTHUB_GCAL_CALENDAR_ID=...`.
   ```bash
   cd /opt/assisthub-lean/current && sudo PYTHONPATH=core:. python3 -m adapters.gcal_projection.auth finish --pending /root/gcal-pending.json --out /etc/assisthub-core/gcal-credentials.json
   ```
5. Put that id in `/etc/assisthub-core/gcal.env` (see `deploy/systemd/gcal.env.example`). Make the credentials readable by the service with `chgrp assisthub` and `chmod 640`.

### Recover authorization

Keep the original pending and credential paths. `finish` resumes a saved token exchange
without asking for the OAuth URL again. A definite calendar rejection or a token-refresh
failure before creation can resume with the same command. Each explicit invocation makes
one attempt. Pending files without a deadline retain that absence. Any explicitly supplied
original `expires_at` is preserved and enforced for new effects.

A definite OAuth rejection is saved as `oauth_rejected`. Run `finish` again and supply the
corrected redirected URL/code at the hidden prompt. Lost exchange responses and interrupted
exchanges remain `exchange_unknown` and require reconciliation. An unusable successful OAuth
response is recorded separately as `exchange_invalid`, with its reason and any received
refresh credential retained privately. Those outcomes remain fenced from automatic replay.

An interrupted creation, timeout, ambiguous HTTP response or malformed success response
leaves a durable `calendar_unknown` receipt. Ordinary `finish` stops there. After identifying
the intended existing calendar, supply its exact ID explicitly using the same files.

```bash
sudo PYTHONPATH=core:. python3 -m adapters.gcal_projection.auth finish --pending /root/gcal-pending.json --out /etc/assisthub-core/gcal-credentials.json --existing-calendar-id 'CALENDAR_ID'
```

Recovery authenticates with the original bound OAuth client/refresh credential and reads only
the supplied calendar and its calendar-list entry. The credential output path and client,
secret, refresh token, token endpoint and granted scope set must match the saved binding.
Readback requires the matching ID, owner access, a secondary calendar, the original name
`秘书（AssistHub）` and timezone `Asia/Kuala_Lumpur`. Read failures and mismatches retain the
unknown receipt. Both target readback endpoints accept `calendar.app.created`. Google defines
that scope for app-created secondary calendars. [Calendar metadata](https://developers.google.com/workspace/calendar/api/v3/reference/calendars/get), [calendar-list entry](https://developers.google.com/workspace/calendar/api/v3/reference/calendarList/get), [scope definitions](https://developers.google.com/workspace/calendar/api/auth)

Successful resolution records the selected calendar separately and retains the original
unknown attempt and original deadline when present. Read-only resolution remains available
after expiry. The original create effect remains unknown. Retrying a completed receipt returns
its saved ID. A locally observed expiry before the POST is recorded as `not_sent`, retaining
its original deadline and attempt history.

Pending remains 0600 after completion and contains secret material and attempt history.
Writes use atomic replacement, file and directory fsync, and adjacent 0600 `.lock` files to
serialize local invocations. Preserve those files through recovery. `start` protects an
existing receipt from overwrite. Expired and unresolved receipts remain available for
reconciliation, with their original authority unchanged.

## Run
```bash
# preview: reads Core and the state file, sends nothing
PYTHONPATH=core:. python3 -m adapters.gcal_projection
# one real pass
PYTHONPATH=core:. python3 -m adapters.gcal_projection --apply
```
The timer `assisthub-gcal-projection.timer` runs `--apply` every 15 minutes once enabled.
