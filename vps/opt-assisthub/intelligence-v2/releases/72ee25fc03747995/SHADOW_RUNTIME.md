# AssistHub shadow runtime

This entrypoint joins the Sol/Astra prompts, exact input count, shared spending
ledger, one Responses call, local validation and private evidence/result storage.
It is an opt-in implementation, not an installed service or a semantic quality
approval. It never promotes tasks or sends messages.

From this directory, with the Python dependencies installed:

```sh
python shadow_cli.py plan --role course --input fixtures/shadow_smoke_input.json
```

`plan` is offline and prints model, output ceiling and request/prompt fingerprints.
It deliberately leaves input tokens and price unknown until exact counting.

The `once` command has the same arguments plus a stable `--request-key`. It
requires `INTELLIGENCE_SHADOW_ENABLED=true`, a dedicated runtime `DATABASE_URL`,
`OPENAI_API_KEY`, and all three explicit `ASSISTHUB_BUDGET_MONTHLY_USD`,
`ASSISTHUB_BUDGET_DAILY_USD`, `ASSISTHUB_BUDGET_PER_RUN_USD` values. `OPENAI_BASE_URL`
defaults to the official HTTPS API. These instructions do not set limits or
authorize any spending. The wider periodic Astra output envelope may exceed the
old worker's default per-run ceiling; configure the agreed policy explicitly.

Migrations 004 and 005 require isolated-branch validation and the correct migration
role before deployment. The runner checks migration readiness before generation;
it does not apply migrations itself. No query-role access is granted to private
shadow results until source ACL filtering exists. Existing production API entrypoints
are not automatically rerouted by this command.

Use ACL-filtered payloads in the v2 contract. Store the stable request key with the
upstream work item: repeating that key is rejected even after a crash. Do not
generate a new key to work around an unresolved prior attempt. The reservation
commits before HTTP, the settlement commits before result storage, and requests
have no hidden retries or model fallback. Unknown charges retain their reservation
across calendar boundaries. Failed result storage returns an explicit failure;
reconciliation/recovery tooling is still required for such attempts.

The private result row retains the input snapshot, result, validation, schema
version, prompt fingerprint and request fingerprint. Valid structure and evidence
references produce `review`, including empty output. They do not prove semantic
accuracy or complete source coverage. Model failure produces `failed`.

Transport discards opaque reasoning items and extracts only a single completed
assistant JSON output. It rejects tool calls, refusal, incomplete output, wrong
model identity, malformed JSON and redirecting endpoints. Invalid billing fields
retain unknown cost instead of being silently converted to zero. The wire schema
uses explicit types/enums; unique-item checks remain in the local validator.

References used for compatibility review:
- https://developers.openai.com/api/docs/guides/reasoning
- https://developers.openai.com/api/docs/guides/structured-outputs

Tests use synthetic HTTP responses. PostgreSQL tests use temporary tables and
outer rollback in the existing isolated evaluation database. These prove SQL
behavior, not cross-connection commit visibility, production deployment, real API
model access, semantic quality, source ACLs or a continuously running scheduler.
