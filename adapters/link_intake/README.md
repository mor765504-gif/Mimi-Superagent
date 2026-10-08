# Universal Link Intake — foundation freeze

L tasks 1–3 only. No provider implementations, share-intake cutover, named tools,
profile activation, sends, Core schema changes or catalogue. MaterialRef v1 is
unchanged. The host configures the existing privileged Core material socket and
matching private staging directory. The foundation does not write Store.

## Frozen ownership and leaf composition

Foundation sole owner: `contracts.py`, `service.py` (including ProviderRegistry),
`fetch.py`, `locators.py`, `retention.py`, `ports.py`, package exports and this file.
Provider protocol: `providers/__init__.py`. Future leaves write only their own
`providers/<source>.py` and assigned tests. Compose with
`ProviderRegistry({source_name: provider_instance})`; no registry/service edit
is necessary. Unsupported/malformed/failing providers are isolated.

`LinkProvider.can_handle(url) -> bool` and
`LinkProvider.resolve(url, host_ctx: Mapping) -> LinkResolution` remain frozen.
`host_ctx` is injected by the host; it is not model options. A provider may receive
a bound `EphemeralLocators` in its constructor/context and call
`issue(raw_url, expires_at) -> locator_token`. Provider network resolution must
use the same per-hop DNS/pinning policy; it must not introduce automatic
redirects, proxy fallback or a separate unguarded HTTP path. No leaf is supplied.

## Contracts and pipeline

`Candidate` fields are exactly `candidate_id, kind, mime, original_name, locator,
expires_at`. Locator is an opaque `locator:<token>`, not a URL/path. MIME is a
claim checked by Core after fetch. Candidate contains no hash, blob or MaterialRef.

`LinkResolution` fields are exactly `source, source_id, canonical_url, kind,
title, author, published_at, access, resolved_at, expires_at, candidates`.
Access is mandatory `public|private`; unknown fields, owner/credentials, raw
signed download URLs, invalid timestamps and duplicate candidates reject.
Canonical URLs reject credential query keys and userinfo. The raw signed URL
stays only in the bound host-local locator vault. Kinds are document/image/audio/
video/text/conversation/web. Optional metadata uses explicit null.

`Receipt(phase, status, result, original, reason)` has immutable data and existing
capability statuses. `to_dict()` is its JSON representation. Phases do not erase
or replace one another; `original` always identifies adopted original bytes.
No HTTP response or large byte string is placed in a receipt.

Host constructs `LinkIntakeService(providers, fetcher, core, retention, binding,
locators, *, clock, provider_context, deriver, publisher)`:

- `resolve(url, options={}) -> Receipt`: result is LinkResolution. Options are
  currently empty only; host identity/credentials are never accepted here.
- `fetch(resolution, candidate_ids) -> tuple[Receipt, ...]`: accepts an exact
  resolution previously issued by this service; each result is an opaque staged
  token. No MaterialRef before adoption. Candidate failures are independent.
- `adopt(staged_token) -> Receipt`: result is a retained opaque ref; original is
  MaterialRef v1 only after Core verifies the bytes and the returned digest,
  size, MIME and blob identity match streamed staging. Calls only
  `CoreClient.service('materials', 'adopt_original', {staged_name, declared_mime,
  original_name, source_ref})`. No inline/base64 content, including above 8 MiB.
- `read(opaque_ref, host_reader) -> bytes`: host-local only, with fresh authority
  before/after read and exact original hash check; not a JSON byte transport.
- `derive(opaque_ref, requested_outputs) -> Receipt`: outputs are finite
  transcript/summary/translation/ocr/evidence/frames/document. Deriver receives
  original, outputs, durable opaque ref, host binding and a current-authority
  callback. Result is a CapabilityResult, including existing job references.
- `publish(selection_of_opaque_refs, DeliveryBinding(target, request_key)) ->
  Receipt`: host chooses target and request key. Publisher receives originals,
  trusted binding and current-authority callback; result is a CapabilityResult
  describing delivery. A manifest/bundle alone is not delivery. The same key
  with changed selection/target refuses; transport uncertainty is unknown.
- `gc() -> removed_stage_count`: deletes only expired, verified unadopted staging
  and expires resolution lookup metadata. Never deletes adopted blobs/refs/jobs.

`SecureFetcher` streams at most 64 KiB per read into mode-0600 files under a
same-owner mode-0700 staging directory. It checks all resolved IPs on every hop,
rejects non-global/multicast/transition addresses and HTTPS downgrade, and pins
the actual connection to a checked numeric IP while retaining TLS hostname
verification. Environment proxies and automatic redirects are unused. Interrupt,
size/length mismatch or expiry cleans partial downloads. Core independently
checks signatures, staging races and size before immutable adoption.

## Current authorization and narrow retention

`HostBinding(owner, task, selector)` and DeliveryBinding are host-created Python
objects, not model JSON. All authority is injected via the `ports.py` protocol:
`authorize(selector, *, owner, task, resource, action) -> literal True`. Exceptions,
unknown, stale or false authority fail closed. Read/derive/export refresh current
authority; job and publisher ports must invoke the callback at actual reads,
result release and egress, including asynchronous work. Stored selectors or
historical grants cannot authorize post-restore egress.

`Retention(root, authority, existing_records=...)` first consults actual domain
records via `find(material, binding)` / `resolve(opaque_ref, binding)`. If an exact
record exists, no L duplicate is written. Only otherwise does `retain()` persist
`opaqueRef + exactMaterialRef + hostBinding(owner/task) + authoritySourceSelector`
in private immutable fallback JSON. No TTL/grant/job table/global pin schema.
Exact reference and binding are checked after restart and against
in-flight/cached derive and delivery originals; metadata corruption,
symlinks and unknown refs refuse. Existing resource_artifacts and
school_artifacts/units, MM materials.json/jobs.json/budget.json/resultfiles and
export manifests remain with their domain owners. Retention requires an explicit domain lookup port to confirm absence; a missing
lookup fails closed instead of creating a duplicate fallback. Lookup uncertainty
must raise, never return absence.

Original source_ref always includes explicit access=private/public. This keeps
private material out of Q's default-public path; it grants no Q permission. Q owns
extraction/ranking/cache and must approve its own current-authority handoff.

## Lifecycle and limits

Original share snapshot lifetime remains 24 hours; download-link lifetime remains
60 minutes. The locator vault enforces at most 60 minutes and provider expiry.
Ephemeral expiry does not expire adopted originals. Durable adoption/retention
precedes derivation or export. A retention failure returns the acquired original
as partial; retry retains it without resending Core adoption. Unknown adoption
never retries or temp-GCs automatically; the host must reconcile the original
Core outcome. Original acquisition survives failed derive/publish.

Running/unknown derive receipts and delivery attempts are not resubmitted by the
same service instance. Native MM job state and delivery idempotency must remain
durable in the injected ports across restart; the foundation adds no duplicate
job registry. Poll/cancel/resume through existing native job APIs. Staged tokens,
resolutions and signed URLs are intentionally process-local. Restarted services
do not scan/delete unknown leftover staging. There is no broad recovery logic.
Host must serialize invocations per service instance; this is not a concurrent
multi-host scheduler. Fresh C1 freezes and independent probes precede leaf work.

Tests use synthetic fixtures, real local staging bytes, and actual Core AF_UNIX
host/public sockets. Default HTTP pinning is tested without outbound network.
This establishes local Darwin boundaries only, not live provider/OAuth/Hermes,
Linux, async native job, actual delivery, restoration or production acceptance.
