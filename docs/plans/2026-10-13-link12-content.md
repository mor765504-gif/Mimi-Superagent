# LINK12 WeChat / Xiaohongshu content package

Base: `4553dfe5b752261461647bbcca72954beb3c40fe`. Owner: content worker, branch
`codex/link12-content-20261013`, worktree `.worktrees/link12-content-20261013`.
The old dirty `.worktrees/link12-xhs` was inspected without modification; its
provider/helper ideas remain there. No shared files, local main, push, merge,
production service, personal cookie or external message was changed by this package.

## Implemented boundary

- WeChat preserves the once-captured full HTML and extracts the entire
  `js_content` using lxml. Markdown conversion actually calls pinned upstream
  html2text, preserving code, lists, quotes, links, tables and source image
  positions. Ordinary optional paragraph closing is supported; truncated or
  ambiguous whole-page envelopes and challenge pages refuse.
- XHS actually imports and executes pinned XHS-Downloader Image, Video and
  Namespace modules. Upstream network/cookie/retry modules are excluded. The
  adapter validates source inputs and generated URLs, preserves one source
  image per position, includes LivePhoto video assets, prioritizes originVideoKey
  and keeps missing assets visible in the full expected count. Existing bounded,
  exact-note SSR parsing remains; the upstream global-replacement/YAML converter
  is not used. Empty Map literals are supported lexically; other JS is refused.
- Anonymous acquisition continues through the host SecureFetcher. In the new
  `capture_original=True` path, HTML and extensionless-image MIME-probe stages
  are transferred through `bind_capture`, so source bytes are not fetched twice.
  No mutation of the shared fetcher transport. MIME probing reads actual bytes;
  Core adoption retains its MIME/signature checks; real image decoding,
  dimensions and audio/video playback remain separate acceptance gates.
- Per-hop WeChat capture URLs must retain the exact requested article identity.
  Short/full identity alias equivalence is not guessed. The exact captured
  SHA-bound path can handle missing optional HEAD declarations; independently
  refetched legacy candidates keep the existing stricter identity gate.
- Direct XHS public-share token parameters remain only in the source request
  and ephemeral locator; canonical URLs omit them. Only xsec_token/xsec_source
  are exempted in leaf input checking, only on the exact XHS note domain, with
  unique, bounded, nonempty ASCII values. Shared service/entrypoint authorization
  of this exception and xhslink.cn is owned by the primary worker.

## Primary integration contract

Both provider modules export:

```python
parse_original(raw: bytes, source_id: str) -> dict
to_markdown(parsed: dict) -> str
original_completeness(raw: bytes, source_id: str) -> dict
render_offline(parsed: dict, asset_paths: dict[str, str]) -> dict
```

Parsed assets contain `asset_id`, `candidate_id`, `position`, `kind`, `role`,
`url`, `mime` (WeChat also `alt`). `url` is HOST-LOCAL and may have signed query
parameters. Never serialize the full parsed object into public canonical data
or receipts; omit assets.url/mime when unnecessary. Markdown media links use
asset IDs, not remote URLs. Public metadata may include the source ID, title,
author, publication time and source_snapshot_sha256.

`describe_candidates(resolution)` returns the agreed asset_id/role/priority
hints. `describe_original(...)` returns the D005 snapshot descriptor only for
`article` / `original_page`; it returns None for media candidates. The host must
skip descriptor validation for None. Text describes the available full snapshot.
Media starts partial with observed=null and `media_adoption_pending`; the host
must settle it from actual adoption/decoding and image-position mapping, not
from candidates or file counts alone. Missing source URLs, embedded/background
media, asset limits or failed probes retain partial. Embedded WeChat media has
unknown expected count; acquiring all images alone cannot settle that dimension.

`asset_paths` maps asset_id to an ALREADY ADOPTED safe ASCII relative filename,
for example `assets/image_001.png`. Absolute paths, parent traversal, URL schemes,
query/fragment/percent forms and backslashes refuse. `render_offline` returns
`{html, missing_asset_ids}`; missing images/media are labeled in source order.
The HTML has no remote image/media sources, scripts, active forms or CSS loads
and includes a restrictive CSP. This is a pure renderer, not a delivered ZIP.
Primary owns adopt-to-path mapping, bundling, signed downloads and actual sends.

The wire LinkResolution limit remains 64, so the page plus up to 63 proposed
assets fit. Full snapshot expected counts are never sliced: over 63 is explicit
`candidate_contract_limit`. The host chooses 32 content + 2 evidence + 2 cover
assets and keeps acquired results partial on overflow. Pre-acquisition of
extensionless images is bounded to those role counts and a combined 100 MiB
including the source page; normal known-MIME proposals are selected by the host.
An unsuccessful probe can leave its transferred byte count unknown, so further
unknown-format probes stop in that invocation with `image_probe_budget_unknown`;
already acquired files and known-format proposals remain available.

## Dependencies and licenses

- `requirements-content.txt`: lxml 6.1.1, already available in the verified local
  runtime; it must be present in the deployed parser environment. No installation
  was performed in this worktree.
- html2text 2025.4.15 at `92c191e6abac90957cffabcec316915032d22d9f`, GPL-3.0,
  actual runtime modules + full COPYING + AUTHORS + NOTICE. Generated version
  metadata is recreated from the upstream release tag; no upstream network path.
- XHS-Downloader at `3261312721f0b37c705ba6515885bc7f34349f2f`, GPL-3.0,
  full LICENSE + NOTICE. Image/Video imports are redirected to the vendored
  Namespace and the isolated, unchanged Html.format_url method. All other
  upstream media logic in these files is retained.

## Verification and remaining gates

RED: ten pure content tests failed on missing APIs, then capture tests failed
on discarded HTML and unrecognized extensionless originals; nested-title test
failed on lost title text. GREEN: scoped parser/capture/XHS provider tests were
run with the bundled Python runtime and `PYTHONPATH=core:.`: initial package
`f27c0086daf252b33d2c02c8ca1bea709c1631af` scoped run
45 tests, exit 0, 37.615 seconds; `git diff --check` also passed. Command:
`python3 -m unittest adapters.link_intake.tests.test_wechat_content adapters.link_intake.tests.test_xhs_backend adapters.link_intake.tests.test_provider_wechat.ParserTests adapters.link_intake.tests.test_provider_xiaohongshu -q`.
The `python3` used was the bundled workspace Python, not macOS system Python 3.9.
Pure tests use
self-authored specimens; they are not platform captures or playback evidence.
No repository-wide/heavy suite or browser was started because primary owns that
test slot. Integration must recheck both sides of capture and the real entrypoint.

One anonymous live WeChat request was attempted using a publicly linked
XHS-Downloader README tutorial article. At the old shared baseline it failed
in `_Response.read` with EBADF after http.client closed a Connection: close
socket. SecureFetcher returned download_failed before yielding a verified stage;
the parser, Core adoption and delivery were not reached. Primary received the
exact evidence and owns the EOF fix. Raw/private evidence stays outside Git.
This is FAIL / PRODUCT_DEFECT on that old shared transport, not a platform-private
classification or a content parser PASS. No retry, login or challenge bypass.

## Focused fixes after initial package review

The actual lxml 6.1.1 experiment returned a truncated DOM for 254 nested sections,
dropping the inner and trailing sentinels while logging FATAL ERR_RESOURCE_LIMIT;
20 nested sections and ordinary optional p/li closing remained intact. Parsing
now inspects the actual parser error log and refuses resource limits or fatal
recovery errors before producing any completeness descriptor. It does not
disable normal optional-tag recovery or modify the caller's original bytes.

XHS non-list, null or absent imageList and absent/unknown post type now record
explicit media schema gaps. Text can remain readable, but media stays required,
partial and expected=null; Markdown/offline renderers display an unverified-media
marker. Only an explicitly normal note with a known empty image list can take
the supported text-only path. An invalid video field also remains a schema gap.

The two targeted reproductions were RED (seven assertion failures including the
six schema subcases), then 25 pure content/parser tests were GREEN (exit 0).
No additional live request, browser, heavy suite or shared-file change was made
for these fixes. The initial 45-test receipt retains its original package baseline;
this follow-up is a focused parser verification, not independent review acceptance.

Still unverified: live XHS current anonymous/token/LivePhoto shapes; WeChat
real long articles, forwarded article boundaries, original image dimensions,
embedded/background audio/video, changed identity aliases; actual offline bundle
readback and true Lark return. This package does not assert 12-platform completion.

Rollback: revert the scoped content commit; primary can omit these leaf exports
and dependency loading while retaining captured originals and existing providers.
