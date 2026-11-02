# Xiaohongshu supported SSR subset — synthetic fixtures

Primary implementation reference inspected 2026-10-09:
https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/extractor/xiaohongshu.py
The original project's extractor reads the `window.__INITIAL_STATE__` assignment,
selects `note.noteDetailMap[URL id].note`, and reads `title`, `desc`, `imageList`
(`urlDefault`, `urlPre`) and `video.media.stream` lists (`masterUrl`, `backupUrls`).
Its declared routes are `/explore/<id>` and `/discovery/item/<id>`.
This leaf independently implements that grammar; no extractor code was copied,
installed, imported or run. No license/dependency change.

Additional original implementation documentation inspected:
https://github.com/ucmao/media-parser/blob/main/docs/parsers/xiaohongshu.md
It documents SSR state, standalone `undefined`, short-link redirects with
`xsec_token`, and ambiguous empty-note/404/risk outcomes. No bypass, cookie,
UA fallback, mobile schema, JS expression rewrites or API behavior was adopted.
The leaf supports JSON plus standalone undefined outside strings only; all other
JavaScript fails closed. Non-JSON Map/Set/Date markup remains unsupported.

All HTML/URL data here is synthetic. These are grammar specimens, not downloaded
platform HTML or assertions that today's platform accepts anonymous requests.
Private/deleted/rate/login page text is deliberately ambiguous test input, NOT
an invented native error API or a grounded category classifier. All return
`unavailable`. HTTP 401/403/404/410/429/5xx mapping comes from actual local wire
responses. There is no source-grounded distinct HTTP-200 private/deleted/rate
classification in this candidate. No private-readable representation is claimed.

The supported original is an identity-checked, readable SSR HTML note. Public
access describes the note actually disclosed by the anonymous page fetch, never
an inferred permission grant or a default for empty state. A title-only
preview shell is insufficient: description or recognized media is required. Identity is the exact
URL ID map entry; a conflicting optional noteId refuses. The final independently
fetched HTML must have a complete envelope and the same readable identity at
both host semantic gates. This does not prove content equality or full coverage.

Optional direct image .jpg/.jpeg/.png/.webp/.gif and video .mp4 URLs are advertised
only from the listed source fields. Core verifies actual fetched bytes. Opaque
CDN image transformations, extensionless media, playlists, separate audio,
originVideoKey URL synthesis, captions, auth-only and mobile-only payloads are
unsupported. The genuine HTML original remains available when optional media
cannot be recognized. Metadata export/JSON-as-text is never manufactured.
Media wire bytes in tests are synthetic signature fixtures; Core readback proves
byte preservation and current MIME policy, not real playback/image decoding.

A direct model URL with xsec_token is rejected by the frozen service URL policy.
A checked short-link redirect can privately retain its supplied parameters for
fetch/locator use. Missing required platform token simply fails; the leaf never
extracts credentials or manufactures a token. Snapshot 24h, locator 60min; trusted
host provider_expires_at and recognized epoch URL expiry can only shorten them.
