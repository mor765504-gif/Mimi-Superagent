# Mimi Search Cutover Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make native Mimi Search the default retrieval layer with explicit lookup/coverage modes, provenance-preserving occurrences, and no implicit paid search fallback.

**Architecture:** Extend the existing search_evidence service instead of creating a second search stack. Keep capability/v1, add request-mode semantics around it, add native academic providers, and bridge Research OS through explicit retrieval outputs rather than shared database state.

**Tech Stack:** Python 3.11+, stdlib-first, SQLite, unittest; existing adapter/runtime dependencies only where explicitly named.

**Spec:** `../D0.2-CONSTRUCTION-DESIGN.md`

## Global Constraints

- No production deployment, VPS mutation, credential changes, or real external sends are authorized by this plan.
- Shared schema/contracts/registry have exactly one owner: I0.
- Do not add `case_steps`; Task/Waiting/Event remain step owners.
- Do not change MaterialRef v1 for Universal Intake.
- Google Calendar remains projection-only for v0.1.
- Research OS remains scholarly workflow authority until a consumer census proves a narrower change safe.
- New paths start shadow/read-only where possible; cut over one consumer path at a time.
- TDD for every product behavior; exact fixture-only target simulations are not product acceptance.
- One logical, revertable commit per task.


## Review Focus

- lookup early-stop remains efficient.
- coverage calls later providers when earlier results are noisy/partial.
- budget/cancel stops new provider calls.
- duplicate work preserves multiple discovery occurrences.
- default provider list contains no paid search provider.

---

### Task 1: Add lookup/coverage mode

**Files:**
- Modify: `adapters/search_evidence/service.py`
- Modify: `adapters/search_evidence/mcp_server.py`
- Modify: `adapters/search_evidence/tests/test_mcp_server.py`
- Create: `adapters/search_evidence/tests/test_service.py`

**Interfaces:**
- `SearchService.search(query, scope, freshness, budget, *, host_ctx, mode="lookup", continuation=None)`.
- MCP `search_sources` adds optional enum `mode: lookup|coverage`.
- lookup preserves current early-stop.
- coverage continues across selected providers until budget/cancel/end.

- [ ] RED: provider B must run in coverage, must not run in lookup.
- [ ] RED: cancellation after provider A prevents provider B.
- [ ] Implement and run search_evidence tests.

### Task 2: Remove implicit paid default

**Files:**
- Modify: `adapters/search_evidence/mcp_server.py`
- Modify: `adapters/search_evidence/tests/test_mcp_server.py`

**Interfaces:**
- Default provider factory returns DDG/direct-native providers only.
- OpenRouter provider module may remain optional but is never host-default.

- [ ] Test provider names from `default_providers`.
- [ ] Ensure model inference OpenRouter code is untouched.
- [ ] Commit `fix(search): remove paid default fallback`.

### Task 3: Add provenance occurrence envelope and continuation binding

**Files:**
- Create: `adapters/search_evidence/occurrence.py`
- Modify: `adapters/search_evidence/service.py`
- Modify tests.

**Interfaces:**
- occurrence fields: `provider,query_digest,source_id,url,title,snippet,page_or_cursor,rank,observed_at`.
- continuation fields: `query_digest,mode,provider_index,provider,cursor`.
- continuation mismatch returns invalid/unavailable without provider call.

- [ ] Two providers same DOI/url preserve two occurrences.
- [ ] Different query with old continuation is rejected.
- [ ] Exact replay does not duplicate occurrence within one response.

### Task 4: Add OpenAlex/Crossref native providers

**Files:**
- Create: `adapters/search_evidence/providers/openalex.py`
- Create: `adapters/search_evidence/providers/crossref.py`
- Create tests/fixtures under `adapters/search_evidence/tests`
- Modify provider registry/factory.

**Interfaces:**
- Implement existing provider `search(question, scope, freshness, budget, cancel=None) -> CapabilityResult`.
- Network transport injected for tests.
- Preserve DOI/source IDs and pagination cursor in occurrence metadata.

- [ ] Offline fixture tests first.
- [ ] HTTP/auth/rate/partial results classified without pretending empty.
- [ ] No Zotero write or research decision in provider.

### Task 5: Research OS boundary census and bridge

**Files:**
- Create: `docs/plans/2026-10-06-release-convergence/research-service-census.md`
- Modify only after census: `core/assisthub_core/research/*`, `adapters/public_research/*`
- Do not modify `research-agent-v2` in this task. First commit the census; if the bridge contract requires a Research OS change, create a separate cross-repo plan after that census is reviewed.

**Interfaces:**
- Assisthub exports discovery/material results.
- Research OS keeps run/intent/candidate/reading/Zotero authority.

- [ ] List every current consumer of Core ResearchService.
- [ ] Classify each state field as delegated-job state vs scholarly-workflow state.
- [ ] Shrink only proven overlap; do not delete first.
- [ ] Add cross-boundary fixture preserving query/rank/provider provenance.

### Task 6: Cutover acceptance

Run:
```bash
PYTHONPATH=.:core python -m unittest discover -s adapters/search_evidence/tests -t . -v
python .github/scripts/run_required_tests.py adapters/public_research/tests core/tests
```

Shadow benchmark a frozen query fixture set; record coverage/gaps/latency/cost without claiming Internet-wide recall.
