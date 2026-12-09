# Gmail and Drive readers

`python -m adapters.google_sources` reads recent Gmail and Drive activity into Core as
source events. It is **read-only**: it never marks mail read, labels, drafts or sends,
and it downloads no file contents.

| kind | key | what |
|---|---|---|
| `gmail` / `email` | message id | inbox mail from the last 3 days: sender, subject, Google's snippet, labels |
| `gmail` / `sent_thread` | `thread:<id>` | threads the user wrote in during the last 14 days, and whether the last message is still the user's (no reply yet) |
| `drive` / `file` | file id | files changed in the last 3 days: who changed them, whether they were shared with the user |

A re-run with nothing new is all duplicates; a changed label or a new edit is a new
version of the same key, and Core reads the latest.

Core turns these into the brief's 📧 邮件 and 📁 Drive sections and the `get_inbox`
tool for Hermes. Mail and Drive say "unknown" rather than "nothing" until the reader
has stored something.

Credentials: the same one-time consent as the calendar projection
(`adapters/gcal_projection/auth.py` asks for Calendar, Gmail and Drive together).
`ASSISTHUB_GOOGLE_CREDENTIALS` falls back to `ASSISTHUB_GCAL_CREDENTIALS`.

Deploy: `deploy/systemd/assisthub-google-sources.{service,timer}`, every 15 minutes.
`--dry-run` reads Google and prints counts without sending anything to Core.

## Near-real-time mail and university mail -> schedule

Hermes can still read Gmail and other Google Workspace data on demand. The mail watcher
(`python -m adapters.google_sources.watch`, unit
`assisthub-mail-watch.service`) polls Gmail history every 30 seconds and stores changed
mail. The watcher was stopped on 2026-09-23; reactivating it is a coordinator operation.
Google push notifications would need Pub/Sub and a Google-owned service account allowed
into the University organisation, while history polling needs neither.

Only mail from university senders (`uni_mail.UNI_SENDER_SUFFIXES`: University addresses and
the teaching platforms) is read in full by DeepSeek. The extraction prompt includes the
student's University University Malaysia, Sunway campus and +08:00 time zone, the classes
returned by Core, and the exchange context “Semester (Partner) Exchange Sem 1 2027 via
University Abroad Malaysia”. It may also include one short line of summaries from Core
`get_context`, capped at about 600 characters. Mail from other senders is stored as
metadata only and is never sent to the model.

Audience and time-zone rules in `uni_mail.SYSTEM`:

- Events at the Australian campuses Clayton, Caulfield, Parkville or Peninsula, and mail
  explicitly addressed to Australian-campus cohorts, are `for_user: "no"`.
- For other Australian-sender mail, MYT times or an ambiguous audience mean
  `for_user: "unsure"`.
- The specified online insurance-session acceptance is a narrow exception: a mandatory
  online session addressed to all exchange students, matching the student's exchange
  context, providing MYT times and having no Australian-campus audience restriction may
  be `yes`. MYT alone is insufficient, and an
  Australian in-person session in the same mail is still `no`.
- A time without a zone in mail from an Australian University unit is interpreted as
  Melbourne time and marked `unsure`. A time without a zone from a Malaysian sender
  remains Malaysia time (+08:00).

The first DeepSeek pass extracts dated deadlines, events, changes and cancellations. A
deadline without a date, an event without a usable time, or any item without evidence
quoted from the mail is dropped. Items earlier than the received timestamp are also
dropped. The model must resolve zones using the sender rules above; validation rejects
timestamps without an offset. When the first
pass returns at least one item, the existing `llm.py` client makes a second DeepSeek call
with the mail text and extracted items. It returns `keep`, `drop` or `fix` with a one-line
reason for each item. `drop` removes the item; a `fix` replaces it only if the corrected
item passes the same validation. If the two passes disagree about `for_user`, the item is
marked `unsure`. Both calls' usage is recorded in Core (`mail-reader` and
`mail-reader:check`).
An invalid corrected item leaves the original as `unsure`; incomplete or malformed
check decisions and failed model calls remain pending for retry, with no unchecked
extraction written. Pending ids survive restarts and advancing Gmail history.

Core's `sync_email_items` projects only `for_user: "yes"` deadlines and events:

- deadlines become tasks (`origin=email`); a later mail about the same deadline moves it;
  an assignment Moodle already has is left to Moodle, whose date is exact;
- events become SEMI_FIXED commitments (they reach the Google Calendar projection); an
  event already in the schedule under a similar title is not added again;
- `for_user: "unsure"` items create no task or event and are returned as `confirm` notices
  with title, time, evidence, subject and mail id for the user to decide;
- `for_user: "no"` items are discarded from projection. `change` and `cancellation` items
  remain notices for the user to confirm.

`sync_email_items` retains the numeric `notices` count and returns a separate `confirm`
list (including `mail_id`). Rendering these in `get_brief` still requires the coordinator
to update `core/assisthub_core/tools/brief.py`'s `mail_notices` and the email-extract row
reader to retain the source mail id. This package does not change the brief renderer or
retrospectively remove already-created calendar entries/tasks.

Within one watcher pass, only the newest message in a thread is read. It is skipped when
that thread's latest message id matches the one already recorded as read. `--backfill-since
YYYY-MM-DD` bounds the initial university-mail backfill inclusively by Malaysia calendar
date; metadata is filtered as well as the Gmail query so query-time-zone overlap cannot
include older mail. `--backfill-days N` remains supported; the two bounds are mutually
exclusive. The systemd unit requests `--backfill-since 2026-09-23`; only the template was
changed, and enabling/restarting it remains the coordinator's job. Previously read mail,
the latest read message per thread, and pending retries are tracked in
`ASSISTHUB_MAIL_STATE`; existing state files with only `read_ids` still work.

Offline synthetic replay and safety tests live under this adapter's owned directory:

```sh
PYTHONPATH=.:core PYTHONDONTWRITEBYTECODE=1 ~/.local/bin/python3.11 -m unittest discover -s adapters/google_sources/tests -t .
```

They use fake Gmail/model transports and a temporary schema-v14 Core database. Neither
the raw private mails nor their personal names, addresses, identifiers or links are test
fixtures. Run this suite in addition to `adapters/tests` and `core/tests`.
