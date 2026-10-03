# Search candidate providers (S1)

This package consumes `adapters.capability_contracts.CapabilityResult`
(`capability/v1`). It discovers candidates only. It never fetches target-page
bodies, creates MaterialRef/EvidenceItem, persists state, resolves credentials,
or constructs a default network client. Reading and evidence promotion belong
to S2.

All interfaces are async:

```python
SearchProvider.search(query, scope, freshness, budget, *, cancel) -> CapabilityResult
SearchService(providers).search(query, scope, freshness, budget, *, host_ctx) -> CapabilityResult
search(query, scope, freshness, budget, *, host_ctx) -> CapabilityResult
```

`providers` is an ordered host-selected sequence with unique names. The module
entry point reads it from `host_ctx['providers']`. Provider construction is
explicit: `OpenRouterWebProvider(execution)`, `DDGHTMLProvider(http)`, and
`DirectStubProvider(name, execution=None)`. The stub ignores execution entirely;
without a credential reference it returns `needs_authorization`, and with one
it returns `unavailable/direct_provider_not_implemented`. AUTH-3 remains open.

## Trusted host input

`host_ctx` is a host-created mapping, never deserialized model JSON:

```python
host_ctx = {
    'owner_ref': 'synthetic-owner',
    'task_ref': 'synthetic-task',
    'scope': {'access': 'public', 'allowed_domains': ['example.org']},
    'budget': {
        'provider_requests': 2, 'timeout_s': 10,
        'model_requests': 2, 'web_calls': 3, 'local_calls': 3,
        'output_tokens': 1024, 'max_results': 5, 'max_bytes': 200000,
    },
    'credential_refs': {},  # provider name -> opaque host reference, not a key
    'cancel': None,         # Event-like object with is_set(), or None
    'providers': [],       # explicitly injected provider instances
}
```

Scope and budget positional arguments are model suggestions and confer no
authority. `strip_model_supplied_bindings` runs recursively on model arguments;
only query text and requested freshness are used. A query mapping may contain
`query`; all other entries (including source instructions) are ignored. Query
text remains data and is never parsed into identity or routing instructions.
The host may override freshness via `host_ctx['freshness']`. Missing bindings,
invalid budgets, and non-public scope fail before a provider call. Host bindings
are snapshotted, and each provider receives a separate scope/budget copy.

`provider_requests` counts provider invocations, including failed attempts.
Zero allows no calls. Each provider call has the host timeout (0 < seconds <= 30).
OpenRouter caps WebAdapter's existing model/web/local/token execution allowances
at the corresponding host values, never increasing them. Those allowances must
be positive integers; missing caps allow no execution. DDG enforces host result
count (1–10), body limit (1–200000), and timeout using the existing transport.
The host must bind the injected execution to this owner/public scope, enforce
its internal request/cost ledger, and use the same cancellation token in its
runtime context. S1 has no currency ledger or new execution-context contract.
Because existing RunnerPort charges public web calls against its local counter,
the bridged web allowance is also capped by the smaller host web/local limit.

## Result semantics and integration

Successful data is `{'candidates': [...], 'body_read': False,
'continuation': None}` (individual providers may omit continuation). A candidate
contains only `url, title, snippet, provider, retrieved_at`. Search-response
snippets are unverified target content; `evidence_refs` stays empty. Candidates
must pass the existing `public_url`/host-domain policy. S2 remains responsible
for canonical URLs, reads, fingerprints, ranking, and evidence locators.

Providers run sequentially until usable candidates are found. Earlier failures
remain scoped gaps, so fallback success is `partial`. A 401/403 is preserved at
the execution/HTTP injection boundary and yields `needs_authorization` without
candidates, or an authorization gap with partial fallback results. Failed
attempt usage refs are retained; arbitrary exception messages are suppressed.
Only all providers explicitly returning covered zero results yields `empty`
with `data=None`; no configuration, malformed HTML, filtered candidates, and
annotation-free model output cannot establish absence. A requested freshness
window is explicitly `freshness_unverified` on candidates; neither bridge
promises temporal coverage.

Budget exhaustion and cooperative cancellation return a gap and continuation
`{'provider_index': N, 'provider': name}` for the next uncalled provider. Index
is zero-based in this host-selected list. The host can resume with its remaining
list after rechecking authorization/budget; S1 does not persist cursors or retry
previous calls automatically. Cancellation checked after the last response also
prevents an `empty` claim. Task cancellation propagates and never triggers a
fallback. An in-flight request may finish before cooperative cancellation is
observed; no subsequent request starts.

I0 must inject the owner-bound existing WebAdapter execution port and DDG HTTP
port, supply host budgets/credential references, connect the existing tool/MCP
names without changing signatures, and record usage through the existing sink.
No Core, Hermes, deploy, public_research, or web_search file is changed here.
Contract change requests: none. Live search, currency accounting, AUTH-3 direct
APIs, and full V2 evidence/withdrawal acceptance are not verified by this package.

Run synthetic offline acceptance from the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/search_evidence/tests -t . -v
```

Rollback: remove this newly added package and restore the host's existing
WebAdapter binding. Existing baseline modules are unchanged.
