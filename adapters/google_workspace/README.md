# Google Workspace for Hermes

`python -m adapters.google_workspace` is an MCP stdio server Hermes starts (a
`mcp_servers:` entry in `~/.hermes/config.yaml`). Hermes's own model decides what to read:
it searches the whole mailbox, opens mail, threads and attachments, searches and reads
Drive files, and lists events on every calendar -- live, on demand, like ChatGPT's Google
connectors. Nothing is pre-summarised or restricted to a sender list.

| tool | what |
|---|---|
| `gmail_search` | Gmail search syntax over the whole mailbox |
| `gmail_read` / `gmail_thread` | full text, attachment list |
| `gmail_attachment` | text of a PDF / Word / text / .ics attachment (needs `pdftotext` for PDF) |
| `gmail_draft` | a draft, optionally a threaded reply; never sends |
| `gmail_send_draft` | sends only with `user_confirmed=true` after the user said so |
| `gmail_modify` | read/unread, archive, star, important; nothing is deleted |
| `drive_search` / `drive_read` | own, shared and shared-drive files; Docs/Slides/Sheets/PDF/Word as text |
| `calendar_events` | events on every calendar the user has |

Credentials: `ASSISTHUB_GOOGLE_CREDENTIALS`, the same one-time consent as the calendar
projection (Calendar, Gmail modify, Drive). On the server Hermes has its own copy,
`/home/hermes/.hermes/google-credentials.json` (hermes 0600).
