# Gemini fixture provenance and boundaries

All HTML here is independently authored **synthetic** data, not a captured live
Gemini response. No personal conversation, account, session or token is included.

- Official public-share URLs and snapshot semantics:
  https://support.google.com/gemini/answer/13743730?hl=en
- Firsthand DOM observations: Aiuanyu, Gemini to Markdown v0.9 (MIT),
  https://greasyfork.org/en/scripts/560007-gemini-to-markdown/code
  (`h1 strong`, `.chat-history share-turn-viewer`, `user-query`,
  `.model-response-text` / `.message-content`; source lines 139, 302, 361, 367
  inspected 2026-10-08). Only selector facts are used; no source code copied.

`public.html` models those rendered native elements with two synthetic turns.
`shell.html` models absent conversation bytes, not proof of private/deleted state.
`unknown.html` models unknown HTTP200 semantics. None establishes that an anonymous
initial GET currently contains those rendered elements. The author waits for DOM
mutation; pages requiring JS/internal RPC stay unavailable. Live availability OPEN.

HTTP 401/403/404/410/429 tests use actual local HTTP statuses, not invented Gemini
JSON codes. Google documents deletion but not the exact response shape here;
private/deleted/rate-limit HTTP200 payload coverage stays OPEN. Arbitrary payload
codes or user conversation text must never classify access or deletion.

Only the original HTML is offered, with text/html MIME. Canvas, uploaded images,
video, complete transcripts and script-only payloads are not extracted; there is
no claim of complete conversation/artifact coverage. Local HTTP uses a test-only
trusted transport AFTER real SecureFetcher address checks, leaving production
resolver, pinning, redirects, proxies and byte limits unchanged.
