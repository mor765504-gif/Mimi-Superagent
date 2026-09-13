# AssistHub Intelligence Layer v1

Implementation staged and tested on an isolated production-data branch. **Do not promote yet:** the configured provider returns HTTP 403 `INSUFFICIENT_BALANCE`; no live LLM quality pass exists.

Read the four parent-directory `INTELLIGENCE_*.md` reports first.

## Files

- `contracts.py`: versioned strict schema, prompt and deterministic validation.
- `provider.py`: Responses-compatible transport and exact retry/fallback policy.
- `worker.py`: discovery, leased jobs, transactional persistence and internal canonical promotion.
- `migrations/002_intelligence.sql`: additive schema and named views.
- `api_intelligence.py`, `api_with_intelligence.py`: optional enrichment of the existing authenticated brief.
- `deploy/`: migration/role tooling, protected env loader, default candidate-only service and optional API drop-in.
- `evaluate.py`, `evaluation_labels.json`, `tests/`: reproducible evaluation and tests.

## Existing staging installation

The implementation is staged at `/opt/assisthub/intelligence-eval` on the existing AssistHub server. The isolated branch is `intelligence-v1-evaluation-20260904` (`br-silent-band-b3b6zotw`) of the existing project. Production remains the original branch.

Protected server files contain the isolated admin/runtime/query connection settings. No credentials are included here. The worker requires the dedicated `assisthub_intelligence` database role and refuses owner/admin runtime connections.

## Resume evaluation after account access is restored

Run on the existing server:

```sh
cd /opt/assisthub/intelligence-eval
INTELLIGENCE_TEST_DATABASE=isolated python3 deploy/run_with_env.py \
  /etc/runcaihub/secrets/assisthub-api.env \
  /etc/runcaihub/secrets/intelligence-eval.env \
  -- venv/bin/python evaluate.py --live
```

This uses the already approved model endpoint/key and isolated database, with canonical promotion off. The harness stops after a failed job. Review all outputs against the labels; a successful HTTP request alone is not a quality pass.

Run deterministic/database tests:

```sh
INTELLIGENCE_TEST_DATABASE=isolated python3 deploy/run_with_env.py \
  /etc/runcaihub/secrets/intelligence-eval.env \
  -- venv/bin/python -m unittest discover -s tests -v
```

Test DB fixtures roll back. `tests/check_api.py` requires the protected API auth environment and isolated query environment, and runs an ephemeral loopback listener only.

## Internal canonical promotion after the evaluation gate passes

```sh
INTELLIGENCE_PROMOTION_ENABLED=true python3 deploy/run_with_env.py \
  /etc/runcaihub/secrets/intelligence-eval.env \
  -- venv/bin/python worker.py promote-validated --promote
```

For a continuously running accepted worker, use `serve --promote` and the explicit environment gate. The supplied service intentionally has neither enabled. Promotion affects only internal canonical task/event tables; it provides no external action capability.

## Production installation gate

After a documented evaluation pass, install the reviewed bundle in `/opt/assisthub/intelligence`, create its venv, apply the migration with a direct owner connection, and run `deploy/admin.py runtime-role --secret-file ...` with a dedicated protected destination. That destination must not already exist; the tool does not rotate credentials implicitly. Add only the approved model key/base URL to the worker's secret file, not collector or source-login credentials.

The optional API drop-in changes only the Python entrypoint. It leaves the existing application source, auth environment, listener, Caddy route and Custom GPT Action schema intact. The adapter must run with the existing query-role environment. Keep a copy of the previous systemd entrypoint for rollback.

Stop/disable the optional worker and remove the optional API drop-in to roll back. Retain additive tables and evidence. No destructive rollback or automatic branch deletion is provided.
