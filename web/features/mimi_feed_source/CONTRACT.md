# U06 mount and consumer contract

`feature.js` default export: `id=mimi_feed_source`, `mount(ctx)`, actions `feed`,
`share`, `feed-refresh`, `feed-back`. Native layout/styles/mascot and top back
button remain I0's. The feature replaces only its Feed panel region through DOM
composition; it never replaces shared render functions. `feed-source:<content_id>`
is its panel route, avoiding the original renderer's automatic unread mutation.

`web/shared/feed/content.js` exports `CONTENT_ID_VERSION=1`, `contentId`,
`sourceURL`, `feedItem`, `prototypeItem`, `listHTML`, `detailHTML`,
`freshnessText`, `conversationReference`, `shareText`, `escapeHTML`.

FeedItem fields: `content_id`, `provider` (`ai_daily|bilibili`), `native_key`,
`title`, `url`, nullable `author`, nullable `published_at`, nullable `summary`,
`points:string[]`, nullable `fetched_at/as_of`,
`freshness:fresh|stale|unknown|unavailable`, `provenance`.
RSS issue date is retained in provenance; it is not a story publication time.

ID v1: `feed:<provider>:<percent-encoded native_key>`. Percent encoding is RFC3986
UTF-8, including `!'()*`. AI daily's key is the original article URL, normalized
for scheme/host/default ports and excluding fragment; query parameters remain
identity-bearing to avoid merging distinct articles. Bilibili's key is the BV ID;
tracking/timestamp query parameters do not alter it. No title/index/time keys.
The displayed/opened `url` retains the original link, including anchors and
playlist parts; URL normalization affects identity only.
Missing/invalid source identity produces an unavailable provider, never a sample.

`ctx.prototype.get('FEED')` carries these fields plus prototype aliases
`id=content_id, kind, src, time, use`. Source sync preserves U24's `unread/rate`
decorations by content_id; opening never writes those fields. U24 owns `rate` and
`mark-read` actions, including the visible all-read button. These are local content
ratings and never Bilibili actions. U06 emits `feed:items {items,sources}` and
`feed:opened {content_id,item}`; consumers may emit `feed:state` after decorating
the shared Feed projection to request a repaint. This is a view port, not a store.

`share` dispatches the frozen mount-v1 U01 `chat:send` port with captured `view`,
`value`, `attachments:[]`, `quote:SourceReference`, `references:[SourceReference]`.
The value always contains the original URL and content_id so plain native Hermes
history retains the reference even if optional structured metadata is unsupported.
SourceReference includes `content_id/provider/native_key/title/url/provenance`.
U01 must enforce the captured view's trusted session binding and return native
`session_id/message_id` (plus `run_id` when present). Only such a receipt emits
`feed:shared {content_id,reference,receipt}`. There is no U06 send HTTP endpoint,
session creation, fake message append, or domain persistence.

Backend `server/features/mimi_feed_source/feature.py:register(app)` registers:

- GET `/api/features/mimi_feed_source/items?q=...`
- GET `/api/features/mimi_feed_source/items/<URL-encoded content_id>`

Both require host-authenticated principal, including explicit fixture execution.
The service is AssistHub `adapters.ai_daily.ui26_feed.FeedService`, injected as
`app.services['mimi_feed_source']` or concretely constructed when the isolated
AssistHub package is on PYTHONPATH. No invented upstream HTTP endpoints.
`FeedService.snapshot(identity,query='')` and `.detail(identity,content_id)` are
available to U03/U12/U24 consumers through their own adapter bindings.

C0/I0 binding: put the selected backend root on PYTHONPATH and set
`UI26_AI_DAILY_FEED_FILE` to an explicitly selected saved RSS artifact, or explicitly
set `UI26_AI_DAILY_ALLOW_NETWORK=1` for the existing public RSS fetcher. For Bilibili,
both `UI26_BILI_REPORTS_FILE` and `UI26_BILI_RUNTIME_VERSION` are required.
For cumulative reports, also set `UI26_BILI_ARTIFACT_ROOT` to the explicitly
selected read-only artifact directory containing the report and its digests.
The reader does not chmod/mount it; the host supplies read-only filesystem access.
Absolute digest references must already be within that root; relative references
resolve from the report's directory. Traversal, symlink escapes and URL references
fail before reading the referenced file. No basename rebasing or external fetch.
No network happens at startup. Never run bili_job.main for reading.
Saved artifact mtime is `as_of`, never a fabricated network `fetched_at`.
Pinned producer-shaped digests use `## title`, `- 作者：…`, `- 链接：…` and
optional `字幕段：N` followed by transcript/points. The reader retains title,
author, original BV URL, prose and bullets, excluding those metadata lines from
summary/points. Cumulative reports' `- 看过：…摘要：\`path\`` references are read
in append order; later rounds replace details by BV ID. A missing/invalid digest
fails the snapshot and retains only the last good stale cache. Item provenance
includes relative `artifact` and `report` paths, reader/runtime/native ID/original
URL. `as_of` is the digest's mtime; report round time is neither publication nor
fetch time. Legacy inline links and explicit JSON exports remain supported.
The controlled fixtures were checked by pinned `sections()` and the actual
report-format AST from C0's materialized `e49f38b…` source. The external digest
writer/live files were not run or captured. Deployed compatibility still requires
C0 to compare the selected VPS runtime/artifacts; this has not been live-accepted.

For private per-user source bindings, inject
`FeedService(lambda principal: provider_map_for_verified_principal)`; cache keys
include principal and provider. Browser query/header/body cannot select identity
or file paths. The environment binding is an explicit host-wide public/controlled
artifact binding; C0 must not point that binding at a private user's artifact.

I0 registration needs only normal feature auto-discovery. No root package/lock/CI,
service_host, tool registry, Core migration registry or schema version changes.
No SQL migration is necessary: this line projects read-only source content and
leaves all user read/rating persistence in U24/Core.
