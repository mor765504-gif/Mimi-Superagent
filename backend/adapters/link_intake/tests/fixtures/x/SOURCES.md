# X fixture provenance and deliberately bounded representations

All data and media here are synthetic. No live platform responses, sessions,
credentials or personal posts were captured. Native shapes were inspected on
2026-10-08 in these bounded primary implementation sources:

- https://raw.githubusercontent.com/vercel/react-tweet/main/packages/react-tweet/src/api/fetch-tweet.ts
  identifies the public syndication endpoint, TweetTombstone and empty-object
  cases. Its anonymous response is a public embed, not an authorized private API.
- https://raw.githubusercontent.com/vercel/react-tweet/main/packages/react-tweet/src/api/types/tweet.ts
- https://raw.githubusercontent.com/vercel/react-tweet/main/packages/react-tweet/src/api/types/media.ts
- https://raw.githubusercontent.com/vercel/react-tweet/main/packages/react-tweet/src/api/types/photo.ts
- https://raw.githubusercontent.com/vercel/react-tweet/main/packages/react-tweet/src/api/types/video.ts
- https://github.com/osolmaz/janitr/blob/main/docs/SYNDICATION_API.md
  is the author's implementation documentation for the anonymous `token=0`
  endpoint form, with an abbreviated Tweet example. This query value is a public
  endpoint marker, not a credential. Its continuing availability is unverified.
  The react-tweet client instead computes an ID-derived public marker. We do not
  activate guest tokens, bearer credentials, cookies or bypass protected posts.

No source code was copied or dependency added. The X official historical oEmbed
documentation URL currently redirects to an overview; no native oEmbed/error
shape was invented from that redirect.

Current compatibility check on 2026-10-11 used the official documentation at
https://docs.x.com/x-for-websites/oembed-api and normal public assets loaded by
https://platform.twitter.com/widgets.js. The documented https://publish.x.com/oembed
endpoint requires no authentication. It returned a matching NASA post URL,
author and nonempty public blockquote for post 679115718072393729, including when
requested by the canonical `/i/status/<id>` URL, while the legacy syndication
request returned HTTP 400. The current widget additionally constructs dynamic
request fields; these were not simulated to bypass that result.

Only an observed legacy HTTP 400 permits this official oEmbed fallback. HTTP
401/403/429 never tries it. Its exact JSON response bytes are an application/json
original, with the public body and matching post/author identity checked again
before Core adoption. This representation does not establish image or MP4
acquisition. The added oEmbed test responses remain synthetic.

`public.json` tests mediaDetails photo and progressive MP4 video_info. `photos.json`
and `video.json` test the other documented top-level shapes. These fixtures omit
unconsumed optional metadata and do not claim to be full platform captures.
`mixed.json` keeps a photo while reporting unsupported HLS/unknown attachments.
`text_only.json` is unsupported for byte acquisition: JSON diagnostics cannot be
labelled text/plain or HTML. The post text is bounded resolution metadata only.
Quoted posts, threads, HLS/DASH, subtitles, cards, Spaces, articles and login-only
content are outside this leaf's byte representations.

`private.json` is the native empty-object shape under a hypothetical protected
post scenario. `deleted.json` is the native generic TweetTombstone shape under a
hypothetical deleted post scenario. Neither payload proves its named cause, so
both must yield unavailable, never private/deleted or a fabricated HTTP code.
`rate_limit.json` is a synthetic error-string input, not an established HTTP200
syndication rate-limit shape; it also remains unavailable. `unknown.json` tests
that untrusted reason/http_status fields cannot promote classification.
There is therefore NO proven native HTTP200 private/deleted/rate classification.
Actual 401/403/404/410/429 responses are served by the local test server and keep
the existing SecureFetcher/registry/service mapping.

The 2x2 JPEG, PNG, GIF and WebP are valid synthetic images generated once using an existing
local Pillow installation, which is not a product/test dependency. `video.mp4`
is a synthetic ISO-BMFF ftyp/mdat signature fixture; byte streaming, Core signature
checking, digest/adoption and readback are tested, but playback/codec validation
is NOT established. No MIME expansion or JSON material adoption is involved.

The tests use a host-injected exact-URL trusted transport to a loopback HTTP
server after SecureFetcher checks public DNS. Production uses its existing
PinnedHTTPTransport, with no local mapping, redirects/proxies/cookies or policy
change. Supported media URLs must be HTTPS on the exact X media CDN hosts.
