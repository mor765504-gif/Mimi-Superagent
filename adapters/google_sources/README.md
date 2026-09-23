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

## Near-real-time mail and university mail -> schedule (disabled)

Superseded 2026-09-23: Hermes reads Gmail, Drive, Calendar, Docs, Sheets and Contacts
on demand through its own bundled `google-workspace` skill (the model searches and opens
what it needs, the way ChatGPT's Google connectors work). The batch watcher below is kept as code but not deployed; the
289 mails it read before it was stopped stay in Core as `email_extract` and are applied
by `sync_email_items` in the secretary tick.


`python -m adapters.google_sources.watch` (unit `assisthub-mail-watch.service`, always
running) asks Gmail every 30 seconds what changed since the last history id and stores
changed mail at once. Google's push notifications would need Pub/Sub and a Google-owned
service account allowed into the Monash organisation; polling the history is one cheap
call per 30 seconds and needs neither.

New mail from university senders (`uni_mail.UNI_SENDER_SUFFIXES`: Monash addresses and
the teaching platforms) is read in full by DeepSeek, which lists dated items: deadlines,
events, changes and cancellations. Items without an offset, without a day, or without a
quoted sentence are dropped. They are stored as `gmail` / `email_extract`, the call's
usage goes into Core's ledger, and Core's `sync_email_items` then:

- turns deadlines into tasks (`origin=email`); a later mail about the same deadline moves
  it; an assignment Moodle already has is left to Moodle, whose date is exact;
- turns events into SEMI_FIXED commitments (they reach the Google Calendar projection);
  one already in the schedule under a similar title is not added again;
- never applies changes or cancellations: the brief lists them for the user to confirm.

On start the watcher backfills the last 90 days of university mail, skipping mail it
has already read (the ids are in `ASSISTHUB_MAIL_STATE`). Mail from other senders is
stored as metadata only and never sent to the model.
