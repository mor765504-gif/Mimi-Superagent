# LINK12 X / Reddit content package (D014)

Base: content package `906a53b2288f0522a787aec8968caaa0a5fc24b2`.
Owner: content worker, existing `codex/link12-content-20261013` worktree.
WeChat/XHS and all shared files remain read-only. No push, merge, deployment,
account, personal cookie, browser, FFmpeg or paid API was used.

## Source and actual upstream reuse

X capture mode defaults to the official anonymous oEmbed JSON endpoint directly.
It transfers the actual inspected JSON stage through SecureFetcher.bind_capture,
then derives full paragraphs from the original HTML; resolution title remains
only bounded metadata. `host_ctx.x_content_source='syndication'` optionally selects
the existing native tweet-result source when that source can return structured
full text. HTTP errors remain actual observed errors: no login/challenge/identity
fallback, no public FxEmbed API dependency and no new guest activation protocol.

Structured inputs support existing Tweet fields, note_tweet full text and an
attached Article's blocks/entityMap. X status ID and article ID remain separate;
Article records carry `article_id` and `carrier_status_id`. The leaf URL grammar
continues to accept status families only. A bare /i/article URL is not mapped or
passed into a tweet endpoint. Missing Article blocks preserve the carrier post
with article_body_missing/partial. Single-post scope is explicit; direct quote
text is included only when actually present, otherwise reference-only. A known
long quote excerpt without its note text does not become a full quote. No thread
expansion/timeline fetch is attempted.

Article rendering actually calls the isolated FxEmbed renderer from commit
`bd816334e27d7c3f6c77a27db8a85d04f29fe8de`, MIT. The unchanged original
`src/helpers/article.ts`, exact three pure utils exports, default TWITTER_ROOT,
full LICENSE and notices are retained. Generated article.mjs/utils.mjs and their
Node generator are reviewable alongside source; they are not opaque bundles.
The renderer uses fullRenderer and no maxLength, retaining wasTruncated gating.
Source strings are shielded with collision-free equal-UTF16-length markers before
calling upstream and restored as HTML entities afterward, preserving offsets
without interpreting user HTML as generated media markup. Final DOM cleaning/CSP
and local asset mapping remain host safety boundaries. User code/artifacts are
data only; there is no eval, dynamic import, server or network in this program.

Reddit capture mode saves one actual Listing JSON snapshot. Body/comment text is
never passed through the 4096-character resolution metadata helper. It exports
the full body, loaded comments, observed IDs, more children/continuation ranges
and crosspost source ID. `comments_complete` requires known matching declared
total and no missing, unknown or more nodes; removing more is never used as a
proof. `comment_scope='none'` permits independent body text completion with the
explicit reddit_post_body_only scope and visible "comments not archived" marker.
The default is loaded_snapshot, not all-comment/thread coverage. limit=100 and
depth=10 remain the actual configured source query bounds.

Reddit gallery selection actually runs gallery-dl v1.32.16's unchanged
RedditExtractor._extract_gallery method at commit
`ef30ea97c68d0d03ec49bd810ffe3fb4965559b7`. Copyright/header, GPL-2.0-only
LICENSE and source notices are retained. Only this pure method is isolated in a
standalone JSON program; requests, OAuth, built-in app IDs and PRAW are excluded.
This avoids linking that GPL-2-only program into the host's GPL-3 HTML converter;
it is not a claim about licensing an in-process combined derivative. Host schema
and URL checks precede use, source order/missing positions remain in parsed.assets.
Unknown gallery/comment schemas and inline self-post image references leave
explicit gaps/count=null. Gallery selection failures preserve the readable post
and unresolved asset positions rather than erasing already acquired content.

## Host contract and deployment requirements

Both provider modules export the established parse_original, to_markdown,
original_completeness and render_offline functions plus describe_candidates and
nullable describe_original hooks. Only original JSON candidates have descriptors;
media candidates return None. Parsed asset fields are asset_id/candidate_id,
position, kind, role, url and mime. URL remains HOST-LOCAL and may be ephemeral;
do not serialize the full parsed object into public canonical receipts. Metadata
may release source/status/article IDs, scope, counts/ranges and snapshot SHA.

`render_offline(parsed, asset_paths)` accepts only adopted safe ASCII relative
paths and returns html/missing_asset_ids. It performs no downloads or ZIP writes.
X Article embedded images and its explicit cover are discovered separately;
cover uses the cover budget, while the X media descriptor counts all discovered
source media positions. Video-original assets remain pending for the existing
MEDIA backend; this package adds no video protocol, merging or decoding path.
Media is never complete merely because original JSON exists.

X to_markdown/render_offline accept `deadline=<absolute host monotonic time>`.
The Node renderer has a 2 MiB bounded stdin read, 4 MiB output cap, 64 MiB heap
and at most 5 seconds including process startup; a shorter host deadline wins.
Reddit parse_original/original_completeness accept the same deadline and
comment_scope keyword. Its isolated gallery program has 2 MiB input/output caps
and at most 3 seconds. No stderr/source exception body is released to receipts.
An exhausted deadline/unavailable renderer fails explicitly; adopted originals
must survive independently at the host. Primary must propagate the request
deadline and preserve derive failure/partial rather than promote a JSON-only file.

Building the fixed Fx modules requires Node with module.stripTypeScriptTypes
(verified Node 24.19.0). Generated ESM runtime requires a compatible Node supporting
Object.hasOwn/replaceAll/Intl.Segmenter; no TypeScript package/runtime installation
is needed in production. The host must verify its configured Node binary. Local
verification selected the bundled Node on PATH; an earlier high-load run using
the Hermes Node PATH entry hit the unchanged 5s/3s process limits. The test fixture
did not justify weakening those bounds. lxml/html2text reuse the already approved
content dependency/package.

Primary owns service/factory selection, deadline propagation, MEDIA composition,
native deriver registration, adoption-to-asset mapping, ZIP/download/readback and
real sends. In particular, a media-only extractor's no-video result must not
erase an available X/Reddit text snapshot. Article/quote scope gaps, unknown media
counts and more ranges must remain visible through final status settlement.

## Verification boundaries

Initial RED: 11 parser/renderer tests failed on absent APIs; two capture tests
failed on discarded inspection stages. Additional targeted RED cases exposed
unknown media absence, self-post inline images, long-quote excerpts, styled user
HTML being treated as markup, and an oEmbed multi-paragraph metadata mismatch.
The actual Fx renderer and gallery program are exercised, not mocked.
Final targeted run: 18 tests, exit 0, 2.985 seconds; staged git diff --check passed.
Regenerating ESM from the pinned TypeScript produced byte-identical output.

Scoped verification command (bundled Python and Node selected on PATH):
`PYTHONPATH=core:. python3 -m unittest adapters.link_intake.tests.test_x_content adapters.link_intake.tests.test_reddit_content -q`.
No repository-wide/heavy suite, browser or live media decode was started; primary
retains that test slot and owns post-integration/independent acceptance.

The prior real NASA oEmbed response is reused without a new platform request:
816 original bytes, source SHA
`60636d566cf4e075babdc8bc1cccf32e66a7485f5dc921cbe83d2d65a80348c6`, wire observed
2026-10-13T01:23:37.673641+00:00. Current parser produces 118 source text characters,
246 Markdown characters, safe offline HTML, matching status/author and matching
D005 SHA. Text is complete for that embed snapshot; media remains partial with
expected/observed=null and embed_media_unverified. This is current parser/renderer
verification on prior live wire input, not a new live HTTP test, Core adoption,
download readback or Lark send. Raw and derived real source data remain in private
work outside Git. It proves no long-post/Article/media acquisition claim.

Reddit's earlier one anonymous source request remains HTTP403 / FAIL; it was not
repeated or bypassed. No new real Reddit body/comments/gallery bytes were obtained.
App/API admission is an independent external gate, not evidence of post privacy;
PRAW/OAuth are not activated here. A readable-file pipeline can still be built and
tested independently from captured/publicly authorized Listing data.

Open gates: actual long-post/Article structured-source availability (the legacy
syndication source may still return HTTP400), bare Article ID mapping, full thread
or quote/media coverage, real Reddit access/current schemas, actual original-image
dimensions, video/audio validation, integrated deriver/ZIP/download and real return.
Rollback is the one scoped social-content commit; earlier approved content and
MEDIA packages remain independent.

## Focused repair after 0cdf04da review rejection

The initial 18-test result belongs to `0cdf04da`, which was not accepted for
integration: actual variant-URL and TWEET-ID interpolation payloads released
an external image/credential query into Markdown or missing_asset_ids; empty
Article blocks/unsupported entities and an explicitly truncated quote also
received complete descriptors. Four new targeted reproductions were RED.

The parser now constructs a restricted projection of all non-text renderer input:
known entity types, existing numeric reference keys, valid UTF16 ranges, validated
link/mention fields, and finite media IDs. Image/video metadata passed to Node
contains only asset-ID src placeholders; variants/video_info/fallback/image URLs
and opaque metadata stay outside that projection. Node independently enforces
that media-map IDs belong to the finite host asset set. A final DOM check removes
any unknown media src with a generic missing marker, without echoing its URL.
No source URL/query may become a missing ID or an unresolved-media display label.
Title remains typed, escaped text; link/entity attributes are separately checked.

Empty blocks, empty atomic bodies, unknown entity types, missing keys, unsupported
styles or unresolved MEDIA/TWEET fields add explicit gaps. Incomplete Article
components do not increase observed complete text-section counts; the carrier
post remains available. Valid embedded TWEET IDs render reference-only links and
remain a gap until their content is actually acquired. Quote isTruncated requires
a populated non-truncated note text; otherwise it is reference-only/partial.

Final targeted verification: 26 tests, exit 0, 6.685 seconds, including all initial
18 tests plus the actual PoCs, alternative video_info/fallback/image URL sinks,
TWEET/unknown-entity/missing-key/empty-body cases, quote truncation and normal
video/image/MARKDOWN/TWEET controls. git diff --check passed. This is scoped
verification, not independent review acceptance. No network, browser, heavy suite,
Core adoption, download or actual send was performed for this repair. WeChat/XHS,
Reddit and shared product code remain unchanged.

### Source-less video container correction

The follow-up review found that a valid video container without its own src was
counted as unresolved even when its source referenced a known asset. Two focused
tests reproduced the false missing ID and duplicate reporting for a container
with both a known and unknown source (RED, two failures). The DOM guard now treats
a source-less video with source children as a container and checks each child
independently. Adopted video mappings yield no missing IDs; absent mappings yield
only the logical video asset ID. Unknown children still yield generic unresolved
IDs without exposing their URL or query. No renderer projection was changed.

The X/Reddit content tests passed: 27 tests, exit 0, 2.990 seconds, including the
earlier injection, Article completeness and quote truncation regressions.
git diff --check passed. This repair used no network or heavy test suite and
does not add live acceptance evidence.
