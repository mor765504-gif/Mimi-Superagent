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

## Injected native metadata transport

`OpenAlexProvider(http)` and `CrossrefProvider(http)` each perform at most one
bounded metadata request per invocation. Defaults inject `openalex_http` and
`crossref_http` from the trusted host; absent transports are unavailable. No
network client, environment read, credential resolution or paid account is
created here. Ports implement:

```python
async def get(url, *, params, headers, timeout_s, max_bytes):
    # Return HTTPResponse(status: int, headers: dict, body: bytes).
    ...
```

The endpoints are fixed `https://api.openalex.org/works` and
`https://api.crossref.org/works`; queries/cursors travel in params, not URLs chosen
by callers. Ports must encode params, bound streamed bytes/time, enforce the
fixed endpoint/no unsafe redirects, and apply any authorized host policy before
network access. The provider independently checks returned size and timeout.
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
is the first review checkpoint only; ResearchOS retains run/intent/candidate/
reading/Zotero authority. Q owns extraction/ranking/cache and consumer tests
until C1 explicitly hands those paths to L. No shared Core change is required.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:core /tmp/assisthub-i0-20261007/B-venv/bin/python -m unittest discover -s adapters/search_evidence/tests -t . -v
```

Tests use synthetic ports and public metadata fixtures only. Scope/counts,
commands, limitations and exact frozen paths are retained privately in Q's
result.md; C1 freezes the commit before fresh independent Luna probes. Rollback
restores Q's pre-change search files/default factory and removes the new Q-only
modules/tests/doc; no database migration or business-data deletion is needed.
