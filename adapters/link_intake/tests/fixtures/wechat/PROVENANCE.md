# WeChat leaf fixture provenance

All local HTML and HTTP responses are authored synthetic fixtures, not captures
of live WeChat pages. Synthetic article identity, content, URLs, images and time
carry no claim about an actual public article. No account/session/credentials.
No upstream implementation is copied; parser uses Python stdlib HTMLParser.

Bounded author-maintained shape references consulted 2026-10-08:

- [huige-opc/butterfly-article-dl, fetch_article.py](https://github.com/huige-opc/butterfly-article-dl/blob/master/fetch_article.py):
  article container, heading class, create_time decimal timestamp, image data-src.
- [DIYgod/RSSHub, lib/setup.test.ts](https://github.com/DIYgod/RSSHub/blob/master/lib/setup.test.ts):
  author-maintained **mock**, not live evidence: meta author/og:title,
  js_content (often visibility:hidden), image CDN and wx_fmt, ct timestamp,
  whole-page deletion wording and verification title/description/js_verify.
  This grounds only narrow shape handling, not current platform availability.

Exact downloaded source copies stay private in dispatch scratch `sources/`;
source observations are floating upstream versions bound to those copies.

article.html recreates those structural cues using independently authored content.
The two unknown_*_wording fixtures deliberately lack primary evidence of a
platform status shape. They MUST stay unavailable, never private/rate_limited.
No invented API error codes or hidden data/private-chat payloads are supported.
HTTP 401/403/404/410/429/503 tests use actual local HTTP statuses, not payload codes.

Representation coverage: raw article HTML (text/html), recognized body image
URLs (PNG/JPEG/GIF/WebP hints subject to Core byte verification). No video/audio
extraction or iframe playback claim. Unsupported image hints are omitted without
losing the HTML original. The full page is preserved; not converted to Markdown
or mislabeled text. Service refetches candidates; it is not a persisted resolve
snapshot or an assurance that a changing upstream page stays identical.
Live articles, current HTTP200 private/rate pages, account-only content,
media availability, and real host authority/domain integrations remain OPEN.
