# Mimi placeholder gateway — isolated reuse candidate

2026-11-24. Development baseline d5d5ab9d21e28742e95df9c3703cfc31e2083e01. This is a small implementation slice for review and offline evaluation, not an enabled privacy mode, provider transport, or new service. No installer, frontend, existing Hermes hooks, Core schema, or production state changed.

## Reuse and licensing

- piighost 2.1.1 at [fixed source](https://github.com/Athroniaeth/piighost/tree/cbe0d5aad53c659a1affe601ca254cbb7c7beaf1), MIT: use its actual RegexDetector, PresidioDetector and PlaceholderStreamDecoder APIs through adapters.py. No upstream code is vendored. Keep upstream license notices with any future distribution. Do not use the thread pipeline's assistant-origin exception, ordinal recomputation or default raw-text cache.
- [Presidio Analyzer 2.2.366](https://github.com/data-privacy-stack/presidio/tree/2.2.366/presidio-analyzer), MIT per release pyproject metadata: optional injected local AnalyzerEngine. No remote detector, LangChain, Redis or second model proxy. A real local NLP model and language-specific recognizers must be provisioned and evaluated separately.
- [Privacy Filter](https://github.com/openai/privacy-filter/tree/f7f00ca7fb869683eb732c010299d901457f19c3) is a future detector option; no dependency or model download in this slice.
- Both selected upstream libraries declare Python 3.11+; Presidio <3.15, Pydantic >=2.12.5,<3. Requirements pin top-level inputs, not a fully resolved or hash-locked dependency closure. Build target-specific wheels and check Hermes constraints in an isolated environment before distribution.

## Implemented

gateway.py: host-owned scope (principal/profile/account/lineage/authorization generation); bounded in-memory, randomly issued, stable-per-value placeholders; overlap union; detection for every message role; no plaintext fallback on detection error; reject explicitly recognized credential labels and reserved marker input; preserve canonical transcript; narrow text Chat Completions message and historical tool-argument transformation; scoped restoration only through a trusted policy callback. Unknown/unauthorized full tokens are refused. adapters.py: actual upstream detector adapter and a streaming decoder for authorized display text only. These functions do not authenticate a user or grant tool access; the host must supply and recheck authority at the actual effect.

Mapping is deliberately volatile in this candidate: closing/restarting invalidates it. No cross-worker sharing or restart restoration is claimed. The stream decoder requires additional malformed/truncated-token, concurrent revocation and cancellation handling before live use. No real secrets should be passed to the evaluation harness. Recognition can miss PII; no zero-access or comprehensive data-loss-prevention claim.

## Run in a checkout

From repository root, first run the dependency-free tests:
    python -m unittest discover -s deploy/hermes/privacy_gateway/tests -p test_gateway.py -v

For the separate upstream smoke, create an isolated Python 3.12 venv with a network/package source approved by the owner, install requirements.in, run pip check, then:
    python -m unittest discover -s deploy/hermes/privacy_gateway/tests -p test_upstream.py -v

The upstream smoke uses real piighost RegexDetector and tests every two-chunk split of a sample. It intentionally fails when dependencies are absent. It does not verify real Presidio NER. Validate a locally provisioned AnalyzerEngine with English, Chinese and mixed data, negative labels and real offset/overlap cases before enabling any mode.

## Evidence, next acceptance and rollback

Local isolated Python 3.13.5 synthetic-detector suite: 5 tests passed, compileall passed. Upstream install/runtime test NOT_RUN (this execution environment has neither dependency installed and DNS resolution for package/GitHub hosts failed). No real provider call, MCP operation, live user data or production change. Verify exact committed bytes against these locally tested blobs: gateway.py e9ce8258039de0f8caae329c7c249debced3c24f; adapters.py d397e2731b40e0cb8546ed474ede48aee2255faa; tests/test_gateway.py 9c40c76dc332a476a48be87986a4eb4d799927fa; tests/test_upstream.py 1770059227311a69bb6d6a7dacb74c50c8c88d9d.

Next integration belongs to existing owners, not a second runtime:
1. Fixed Hermes c07501ec411b5364e5b12b7258c25a6a4c758545: use the actual request capture seam in frontend/tests/features/mimi_memory/test_full_request.py and inspect agent/turn_request_assembly.py and agent/transports/chat_completions.py. Transform request copies before provider egress. Audit tool descriptions, logging/tracing, cache key, auxiliary/title/compression/MoA/worker and alternate transports; unsupported routes must remain disabled for privacy mode. No assumption that prepare_messages covers the whole wire payload.
2. Resolve exactly the authorized field at the existing executor boundary, recheck live HostAuthority/generation/destination and operation policy before actual effects; retain request identity and receipt. Never send decrypted parameters back to the model. Do not restore arbitrary shell commands, code, URLs or JSON wholesale. Secure Input, passwords, tokens, payment and account credentials remain separate from this vault.
3. Bind stable mapping lifecycle to the existing trusted state owner (no parallel Core database), with encrypted storage, revocation across workers, generation fencing, expiry, restart reconciliation, and no real plaintext in telemetry. Treat current in-memory API as a candidate port, not a new authority.
4. Test valid/forged/unknown/cross-profile placeholders, multiple turns and workers, every SSE boundary and malformed tail, full actual captured request and response, tool result return, authorization race and denial, restart, supported provider paths and Chinese recall. Do not enable until the applicable checks pass.

Rollback: revert this isolated package commit; it adds no migration, secrets, permissions, production effects or auto-loaded plugin.
