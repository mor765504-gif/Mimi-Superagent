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

## 2026-10-09 semantic owner adaptation (offline only)

The semantic-* fixtures are newly self-authored negative shapes: login form,
metadata/iframe-only empty article, shell, explicit other og:url, unmatched
closing tag, unfinished trailing comment, and incomplete deletion message.
They are not live platform captures. Incomplete or malformed status messages
cannot establish deletion; unknown login/private/rate text stays unavailable.

The existing parser now requires explicit html/body closure, balanced non-void
markup and populated js_content outside form/button/select/textarea controls.
This is a bounded supported subset, not general browser DOM recovery or a
complete article/media guarantee; otherwise usable pages with optional omitted
closing tags or form-only content can refuse conservatively.

Optional HEAD rel=canonical / og:url fields are consistency assertions when
present. Synthetic matching/conflicting fixtures test their handling; no new
external research or claim that WeChat always emits these fields. Without a
claim, only the trusted requested canonical URL/source_id is bound; hidden IDs,
short/full alias equivalence and identity across redirects remain unproven.
Declared conflicting/invalid identity refuses after actual content parsing.

WeChatProvider.validate_original is class-declared and reads the actual bounded
final VerifiedStage through the existing parser, without HTTP/refetch, credential
access, metadata/stage mutation or deletion. The frozen host independently owns
representation/integrity/current-authority checks and cleanup at BOTH boundaries.
Supported changed content is allowed: this is not inspected-byte equality.

Pre-adopt negative fixtures use a trusted test host to replace the entry's stage
with another genuinely HTTP-fetched VerifiedStage, after host cleanup of its old
stage. This exercises the actual final bytes without a new product hash/lifecycle
protocol or a parser mutating its input. All HTTP headers come from the local
server; deliberately contradictory JSON/HTML header cases remain refusal tests,
not byte relabeling. Existing capability evidence and source copies are preserved.
All six HTML leaves remain INTEGRATION-GATED pending C1/fresh Luna; no live PASS.
Trusted expected identity is checked before a parsed whole-message deletion
category is carried: an explicit other canonical cannot declare the requested
article deleted. This ordering is exercised with matching/conflicting synthetic
message HEAD claims. Existing no-context parser calls keep their original API.

## P0 strict final-identity repair after fixed 047f (2026-10-09)

The earlier optional-claim statement describes the weaker fixed baseline. P0's
precision evidence showed that absence of a declaration admitted other-article
HTML after a redirect under the initial URL. Its old local13 PASS does NOT prove
the new stronger final-identity gate, and the semantic archive remains unchanged.

validate_original alone now invokes the leaf-private strict parser option:
nonempty actual HEAD og:url/rel=canonical declarations are required; EVERY claim
must normalize via existing _identity exactly to resolved canonical/source_id
BEFORE any deleted category. Absent/empty/malformed/conflicting/other-article/
unproved short-full alias claims refuse with exact unavailable. Initial locator
URL and SSRF-safe redirects are not actual final identity proof. No final-URL
metadata, shared redirect seam, alias resolver, JS ID/token mining or extra HTTP.
Resolve inspection keeps its prior weaker behavior; its HTML cannot be adopted
without the strict final-stage validator proof at both host boundaries.

Original article.html and all original HTML fixtures remain byte-identical. Its
no-claim shape is now a validator negative. NEW identity-article.html adds only a
clearly synthetic matching HEAD claim; identity-deleted.html similarly supports
the already-known complete deletion-message category after a matching claim.
They are a **test-supported subset**, NOT proof that current live WeChat pages emit
those fields or that such pages are currently available. Existing positive tests
requiring adoption now use the explicitly claimed synthetic fixture; pure parser
inspection tests can still use the original fixture. Unknown/private/rate prose
is unchanged unavailable, not a newly invented platform status.

New delta tests include actual local fixture HTTP redirects to different article
HTML with absent claims; both fetch and pre-adopt parse the real final staged
bytes. Trusted fixture host replaces a stage with another genuinely fetched
VerifiedStage when isolating the pre-RPC boundary; product parser never mutates
or deletes its stage. Matching claims with legitimate changed content remain
allowed; there is no exact resolve/fetch byte or full article guarantee.
No new live source research/auth/production was performed. C1 freeze/fresh Luna
DELTA remain pending; no whole identity/all-six integration/live success claim.
