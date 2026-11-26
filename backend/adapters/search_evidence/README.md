# Mimi Search and evidence

Discovery uses capability/v1; the I0 Core outcome projection remains unchanged.
Native lookup/coverage retrieval and occurrence metadata are response-only. They
create no MaterialRef, evidence, scholarly state or persistent catalogue. Reads,
ranking, cache and evidence packs retain their existing explicit host boundaries.

```python
await SearchService(providers).search(query, scope, freshness, budget,
    host_ctx=ctx, mode="lookup", continuation=None)
await search(query, scope, freshness, budget,
    host_ctx=ctx, mode="coverage", continuation=previous_selector)
```

The positional scope/budget are model suggestions. Only host_ctx supplies
owner_ref, task_ref, public scope/allowed_domains, budget, providers, cancellation
and optional credential_refs. Missing/invalid host bindings fail before calls.
Provider instances require unique names. Each receives detached host policy.

`lookup` stops at the first usable candidates. `coverage` visits later providers
and native pages until cancellation, budget exhaustion or end. Earlier gaps
survive later success. `provider_requests` counts every invocation, including
failed requests and subsequent pages; zero starts none. `timeout_s` is finite,
positive and at most 30. Task cancellation propagates; cooperative cancellation
retains an in-flight result but starts no next call. No retries are automatic.
Only explicit covered zero results across visited providers yield `empty`;
malformed, filtered, unauthorized, partial or interrupted discovery cannot.

MCP `search_sources` accepts optional `mode: lookup|coverage` and `continuation`.
The default factory is DDG → OpenAlex → Crossref, with no paid OpenRouter
fallback, even if openrouter_execution is injected. Host-selected direct stubs
remain optional (credential_required / direct_provider_not_implemented).
OpenRouterWebProvider remains available only for explicit host selection;
model-inference OpenRouter code is unchanged.

## Discovery provenance and resume

Successful/partial service data contains `candidates`, `occurrences`,
`body_read: false`, and `continuation`. Candidate fields remain url/title/snippet/
provider/retrieved_at, with optional validated source_id/doi/page_or_cursor/rank/
observed_at. Occurrences have exactly:

```text
provider, query_digest, source_id, url, title, snippet,
page_or_cursor, rank, observed_at
```

DOI/source IDs survive projection. Multiple providers/pages/ranks/observations
of the same work stay distinct; byte-equivalent occurrence replay within one
response is deduplicated. Original ranks include rejected rows. Snippets and
abstract metadata remain discovery, with no evidence_refs or body-read claim.
Existing local ranking/cache preserve candidate metadata and the caller-held
occurrence envelope. Reading a source does not automatically adopt scholarly
state or export discovery provenance to ResearchOS.

A continuation has exactly query_digest (SHA256 of exact query text), mode,
provider_index (zero-based), provider (matching that host-selected slot), and
cursor (bounded opaque string or null). Null means the next provider's first
page. Query/mode/name/index/type/extra-field mismatches reject before provider
calls. Resume applies a fresh host budget, scope and cancellation check; it is
neither a grant nor a persistent/signed job token. Cursor expiration is a
provider error; no silent restart. Reordered host provider lists reject stale
selectors. Repeated or malformed returned cursors produce a gap and allow the
next provider rather than a loop. Replaying a selector across separate calls
may reissue retrieval; there is no persistent request deduplication in Search.

## Default native metadata transport

`OpenAlexProvider(http)` and `CrossrefProvider(http)` each perform at most one
bounded metadata request per invocation. The trusted MCP factory constructs
usable `NativeHTTP("openalex")` and `NativeHTTP("crossref")` when their host port
keys are omitted. These anonymous ports need no custom host injection or API
key to issue a bounded GET. Construction performs no I/O; calls still require
valid trusted bindings/scope/budget, and provider authorization/rate failures
remain actionable. DDG retains its existing injected HTTP boundary.

Explicit `openalex_http`/`crossref_http` ports are preserved by identity. An
explicit `None` disables that provider and truthfully returns
transport_unconfigured; it is distinct from omission. Direct construction
`OpenAlexProvider(None)`/`CrossrefProvider(None)` also remains unconfigured. No
credential, proxy, cookie, paid account or environment-based auth is created.
Ports retain the existing interface:

```python
async def get(url, *, params, headers, timeout_s, max_bytes):
    # Return HTTPResponse(status: int, headers: dict, body: bytes).
    ...
```

The endpoints are fixed `https://api.openalex.org/works` and
`https://api.crossref.org/works`; queries/cursors travel in params, not URLs chosen
by callers. `NativeHTTP` binds each port to its one exact endpoint, rejects
endpoint variants/extra params/credential headers, and URL-encodes query/cursor
values. It reuses the existing stdlib `PublicHTTP`/`PinnedTransport`: all DNS
answers must be public, the numeric peer is pinned, TLS verifies the original
hostname, and redirects, ambient proxies/cookies/auth, compressed bodies and
ambiguous framing are refused. Connect/header/body reads run under one absolute
deadline and bounded body size; sockets close after every request. DNS runs in
an isolated, killable `-I -B` Python subprocess with empty environment/closed
stdin, so shared runtimes receive no new bytecode. The deadline starts before
executor scheduling; an expired queued worker starts no request. A cancelled
in-flight thread may finish or reach its original deadline, but makes no retry
or subsequent request. The provider independently checks returned size/timeout.

Default transport errors preserve finite body_limit/redirect_blocked/
unsafe_address/peer_mismatch/dns_unavailable/response_invalid/transport_failed
codes; timeout remains explicit. Custom injected ports must provide the same
public-target/byte/time safeguards. Low-level transport/resolver constructor
seams are trusted Python host/test objects, never model tool arguments or
private-network bypass flags.
Native max_results is 1–100 and max_bytes 1–200000. No automatic authentication,
contact address or credential is supplied. A host needing authentication owns
it outside Q. Default anonymous transports must not activate paid billing.

OpenAlex uses search/cursor/per-page and meta.next_cursor; Crossref uses
query/cursor/rows and message.next-cursor. Start cursor is `*`. OpenAlex explicit
null cursor ends a page sequence. Crossref stops when the raw item count is less
than requested rows (before local filtering), including an empty final page;
full pages missing a cursor are partial. Malformed rows preserve good rows with
gaps. JSON/envelope/body failures are unavailable; HTTP401/403 retain
needs_authorization, 429 rate_limited, other non200 http_error, and timeout is
explicit. Errors never expose raw bodies/exception messages. Non-any freshness
is reported unverified rather than inventing date coverage. No Zotero writes,
ResearchOS decisions, live/OAuth/Linux or Internet-wide recall claim.

Pagination shape was checked against official documentation on 2026-10-07:
[OpenAlex paging](https://help.openalex.org/api/paging/) and
[Crossref paging](https://www.crossref.org/documentation/retrieve-metadata/rest-api/tips-for-using-the-crossref-rest-api/).
These documentation reads are not live provider API tests.

## Boundary and verification

ResearchService/public_research/P34 consumers remain intact. The
[ResearchService census](../../docs/plans/2026-10-06-release-convergence/research-service-census.md)
has the P0-accepted preserve-all/zero-shrink conclusion; ResearchOS retains
run/intent/candidate/reading/Zotero authority. Q owns extraction/ranking/cache and consumer tests
until C1 explicitly hands those paths to L. No shared Core change is required.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:core /tmp/assisthub-i0-20261007/B-venv/bin/python -m unittest adapters.search_evidence.tests.test_native_http adapters.search_evidence.tests.test_academic_providers adapters.search_evidence.tests.test_mcp_server -v
```

Native runtime tests exercise the actual default MCP factory, NativeHTTP,
provider parsers and stdlib socket/framing/deadline transport against a local
HTTP server. A trusted test connection seam routes those fixed public requests
to loopback and emulates a public peer; production endpoint/DNS policy has no
model bypass. Separate negative probes reject private/mixed DNS and wrong peers.
These are real local HTTP tests, not live public-API/TLS/OAuth/Linux acceptance.

Commands, exit codes and limitations for the bounded transport follow-up are in
Q's private native-*.log/native-result.md. The accepted census is reused without
recrawl, and no Core/public_research/ResearchOS path is changed. The concrete
bridge proposal is private bridge-proposal.md for C1/P0 review; no consumer
cutover or XG3 completion is inferred from native transport. C1 freezes a new
candidate before fresh independent probes. Rollback restores only this
follow-up's MCP/academic/README/test edits and removes native_http.py and its
tests; no migration/business-data deletion or accepted-census rollback needed.

## Optional image discovery and SearXNG AGPL boundary

Image discovery (`providers/image_base.py`, `providers/searxng_images.py`,
`providers/page_images.py`) extends `capability/v1` with response-only
`ImageCandidate` dictionaries (`kind: "image"`). Default web discovery
(Parallel / DDG → OpenAlex → Crossref) and `SearchService` behavior remain
unchanged.

- **Clean external HTTP boundary (AGPL-3.0-or-later compliance)**: Upstream
  [SearXNG](https://github.com/searxng/searxng) is licensed under
  AGPL-3.0-or-later. Neither `assisthub` nor `Mimi-Superagent` vendors, forks,
  links, embeds, or distributes SearXNG source code, templates, or container
  artifacts. `SearXNGImageProvider` is a clean-room stdlib client that issues
  bounded public HTTP `GET /search?format=json&categories=images` requests over
  `SearXNGNativeHTTP` (`NativeHTTP` / `PublicHTTP` / `PinnedTransport`) only
  when an operator explicitly configures `host_ctx['searxng_url']` or
  `SEARXNG_BASE_URL`. If an operator deploys a network-accessible SearXNG
  service instance (especially with local modifications to SearXNG itself),
  that separate SearXNG deployment must satisfy AGPLv3 §13 source-offer
  obligations on the SearXNG instance boundary while remaining process- and
  repository-isolated from Mimi.
- **Graceful optionality and partial-failure resilience**: When unconfigured,
  `SearXNGImageProvider` performs no network or DNS I/O and returns
  `CapabilityResult('unavailable', ...)` (`searxng_unconfigured`), leaving
  default web search and origin-page image extraction (`extract_page_images`)
  fully operational. Under `ImageSearchService` / `discover_images`, a failed,
  unconfigured, or timed-out provider records a gap without discarding valid
  candidates from remaining providers.
- **Discovery honesty and URL safety**: Candidate URLs are validated with
  `public_url` and canonicalized without altering content-bearing query
  parameters. `license` is populated strictly when explicitly observed in
  upstream metadata or `<figure>` license markup (never guessed). Because
  discovery neither downloads nor decodes image bytes, `visual_verified` is
  always `False` (`byte_sha256: None`, `phash: None`) until a host-authorized
  verifier inspects actual image bytes.
