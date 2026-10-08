# ChatGPT leaf fixtures

All pages and URL/status cases are synthetic. No live share, user session,
credential, signed acquisition URL or copyrighted third-party implementation was
copied. Pages use the existing read-only `adapters.tests.share_intake_fixtures`
builder and its invented mixed conversation.

- `modern.html`: React Flight loaderData routes/share.* serverResponse.data,
  mapping messages selected by linear_conversation IDs.
- `legacy.html`: __NEXT_DATA__ props.pageProps.serverResponse.data with inline
  linear_conversation message nodes.
- `deleted.html`, `private.html`: existing modern serverResponse.type=error shape.
- `empty.html`, `malformed.html`: no visible conversation / invalid page structure.
- `cases.json`: canonical alias and HTTP deleted/private/access-denied/rate-limit
  cases, plus the actual original HTML representation and unavailable exports.

Original HTML retains the embedded conversation. Visible text/Markdown parsing
reuses share_intake.extractor; hidden reasoning, system/tool messages and model
context are excluded from that visible conversion. Attachments are named by the
existing converter; their bytes are not acquired. No platform JSON/Markdown/media
endpoint is fabricated. Fixtures prove local shapes, not current provider access.
