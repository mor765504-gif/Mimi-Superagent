# ResearchService consumer census — first Q review checkpoint

2026-10-07. **Ready for C1/P0 review; no shrink or cutover authorized here.**
Construction baseline supplied by C1: `65414e32dd88bee795e66dfcf41f739ab5394aea`.
Q performs no Git verification or operations. This checkpoint preserves every
listed consumer and all existing ResearchService/public_research state.

## Evidence scope and authority

Reuse [I0 D08/readiness freeze](I0-DELIVERY.md#d08--future-le-readiness-freeze-p0-supplied-not-i0-construction),
[I0 consumer/transport evidence](I0-DELIVERY.md#consumer-and-transport-census),
and [Wave R binding amendments](WAVE-R-DELIVERY.md#p0-downstream-decisions--future-gates-only).
I0 already located CoreClient in core_protocol, scoped services in service_host,
and required preservation of ResearchService consumers. D08's captured material,
resource/school artifact and multimodal sidecar ownership is reused, not
re-censused. No new material/recovery Core tables are proposed.

The specifically authorized additional inspection follows the actual
ResearchService imports and research operation calls through public_research,
Core dispatch and authenticated P34 consumers only. It does not crawl ResearchOS,
production, profiles, private databases or unrelated domains. Source presence
proves a maintained consumer path, not current deployment or active-user traffic.

## Maintained consumer paths

Paths below are repository-relative; all remain unchanged by Q.

| Actual consumer or boundary | Source entrypoints | Behavior that must survive |
|---|---|---|
| Scoped Core service factory/dispatch | `core/assisthub_core/service_host.py::CoreServiceHost.__init__/call`, `RESEARCH_OPERATIONS` | Instantiates ResearchService per trusted owner/profile; finite seven-operation service. No host identity inferred from tool JSON. |
| Worker-socket client | `core/assisthub_core/core_protocol.py::CoreClient.research`; `adapters/public_research/core_port.py::CoreResearchPort` | Scoped request/create/attempt/read/cancel/result/usage methods; translates only the exact stale_attempt rejection. |
| Public research orchestration | `adapters/public_research/service.py::PublicResearchService.run/get_research_result` | research_public and inspect_github both persist jobs; replay reads without provider work; generation/attempt fence before and after provider work; retain usage on cancelled/superseded attempts. |
| Public MCP factory/stdio entrypoint | `adapters/public_research/mcp_server.py::ResearchMCPServer.from_core/handle`; `adapters/resources/mcp_bootstrap.py::main` | research_public, inspect_github, get_research_result; authenticated request_key for new jobs, saved read without provider usage; explicit bootstrap/socket/scope and no default identity. |
| Authenticated default P34 research host | `adapters/p34_host/assisthub_p34_host.py::SignedResearch.handle`, `BoundResearchPort`, `BoundClient.research` | Verifies signed ingress on each call; routes persistence through P34 business authority, not generic default-scope worker calls. inspect_github metadata/file requests remain supported. |
| P34 cancellation and accounting consumers | `adapters/p34_host/assisthub_p34_host.py::DurableCancel.is_set`, `BoundResearchPort.attempt_active`, `EventExecution.execute` | Saved request cancellation stops further work; attempt-active calls can cancel persisted jobs; actual execution usage remains separate in UsageSink/P2 ledger, with retained references in research state. |
| Core P34 business fence | `core/assisthub_core/p34.py::P34Service._business`, `RECOVERY` | Signed tool/request binding; cancelled turns allow finite recovery read/usage/attempt/cancel operations; commit fence rejects stale business writes. |
| Native Hermes ingress hooks | `deploy/hermes/plugins/default_ingress/__init__.py::tool_names/pre_tool_call/pre_command` | Exact research tool names get signed capsule; authenticated /stop targets an admitted active turn. Indirect ResearchService consumer via P34; no real profile or native loader activated by Q. |
| Host retrieval composition (port dependency) | `adapters/p34_host/research.py::combined_tools/HostWeb`; `adapters/public_research/web.py::WebAdapter` | Host search_public port collects observed source IDs/links, coverage and execution output. This is not a direct call to new SearchService and is not replaced at this checkpoint. |

Direct construction consumers are CoreServiceHost and synthetic test fixtures;
production domain orchestration reaches ResearchService through CoreResearchPort
or its authenticated BoundResearchPort subclass. Native hooks are indirect.
Regression fixtures in public_research/tests, core/tests/test_public_research.py,
Core service-host research cases and P34 host research cases exercise these
maintained paths. Tests are evidence consumers, not extra production services.
No evidence from this bounded inspection justifies removing a listed path.

## State classification (actual schema/service)

Read sources: `core/assisthub_core/schema_v10.sql`,
`core/assisthub_core/research/service.py`, `research/repository.py`, and
`adapters/public_research/{contracts,service,web,evidence}.py`.
Schema v10 is the historical introduction of these still-consumed tables; the
current writer remains I0 schema v19. Q makes no migration or shared changes.

| Actual state fields | Classification and present consumer |
|---|---|
| research_requests.execution_id | Delegated-job identity referenced by request/attempt/result/usage and socket/MCP saved reads. Not a ResearchOS run ID. |
| owner, profile | Trusted delegated-job access boundary, used by every scoped row lookup. |
| request_key, operation | Delegated-job idempotency key and finite research_public/inspect_github operation; duplicate payload conflicts and exact replay are maintained. |
| input_json | Delegated-job request payload: question/mode/language_policy/allowed_domains or GitHub repo/query/ref/path/scope/page/per_page. Not scholarly intent ownership. |
| state | pending/running/complete/cancelled job lifecycle consumed by active checks, read fallback, cancellation and recovery. |
| generation, attempt_id | Delegated attempt CAS/stale-result fence; supports worker recovery and prevents cancelled/superseded results becoming current. |
| created_at | Delegated-job audit timestamp. |
| research_results.execution_id, recorded_at | Delegated-job result FK and audit time, needed for exact saved reads/restart preservation. |
| research_results.result_json | Delivered execution result snapshot; status/claims/sources/conflicts/coverage/unknowns/errors/usage_refs and optional capability availability. Retrieval/evidence output, not a scholarly candidate/reading/Zotero ledger. Exact result idempotence is consumed. |
| research_attempt_usage.execution_id, attempt_id, generation | Delegated attempt usage identity, including cancelled/superseded attempts. |
| research_attempt_usage.usage_refs_json | P2 usage references only; actual usage ledger writes remain P2-owned. No scholarly-workflow authority. |

No owned scholarly run/intent/candidate/reading/Zotero state was found in these
specific ResearchService tables or operations. ResearchOS retains that authority.
A request's question/mode or a returned list of sources may resemble scholarly
input/output; that resemblance does not make their job persistence redundant.
The existing public_research `mode=research` controls execution allowances; it is
not implicitly mapped to Search `mode=coverage` or to a ResearchOS workflow.

## Review decision and later bridge prerequisites

**Preserve all current consumers and fields. Shrink candidates: none supported
by this evidence.** This checkpoint contains the census only; core/research and
public_research are not edited. Publication/freeze and independent acceptance
belong to C1; this document is not its own review approval.

The existing HostWeb search port expects `search_public(query, allowed_domains)`
returning status/sources/coverage_gaps with observed source IDs. SearchService
returns capability/v1 candidates/occurrences, unread snippets and mode-bound
continuations. Directly substituting these interfaces would lose discovery
occurrences and risks promoting snippets to read evidence. Any later adapter
needs explicit path ownership, honest unread/partial status translation,
query/provider/page/rank/observed_at preservation and current host authority.
No such cutover or cross-repo bridge is implemented now.

A future ResearchOS bridge must export discovery/material results, not write
ResearchOS run/intent/candidate/reading/Zotero state. Require reviewed consumers,
a versioned bridge contract, duplicate occurrence and continuation tests, saved
job/replay/cancel/usage regression and independent cross-boundary probes after
C1 freezes that separate candidate. XG3 remains C1-owned; this checkpoint creates
no shared integration test or ResearchOS repository change.

## Q extraction/ranking/cache ownership freeze

Until explicit C1→L handoff, Q remains the sole writer of:

- `adapters/search_evidence/extract.py` — async read(ref, objective, budget, *, host_ctx, fetch_port), current MaterialRef v1/host grants/snapshot checks.
- `adapters/search_evidence/ranking.py` — authorized(candidate, host_ctx), rank_candidates(query, candidates, *, host_ctx, policy, embedding, reranker); explicit private source metadata required, omitted access defaults public.
- `adapters/search_evidence/cache.py` — EvidenceCache(make_key/get/put/invalidate), owner/current scope/revision fences and detached response copies.
- `adapters/search_evidence/tests/test_extract.py`, `test_cache.py`, `test_evidence.py` (contains RankingTests), `test_consumer_boundary.py`.
- `adapters/search_evidence/tests/fixtures/evidence/policy.html` and `tests/fakes.py` — shared consumer fixture dependencies.

No extraction/ranking/cache product changes are made in Q tasks1–4. New consumer
boundary tests retain two-provider provenance through existing local ranking and
cache, then exercise explicit extraction; they do not claim a production bridge.
Exact broader Q source/test freeze, commands/counts/failures and limitations are
in `/tmp/assisthub-qle-20261007/Q/result.md` for C1. No automatic ownership
transfer to L follows from completion of this checkpoint.
