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
