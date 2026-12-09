# Frugal flight comparison adapter

> **FROZEN ON PURPOSE since 2026-10-02 (用户's decision).** Keep the deployed version running; no new channels or features. State, known gaps and where to resume: [FROZEN.md](FROZEN.md).

Core is the only SQLite writer. This adapter uses its Unix socket and runs provider I/O in bounded subprocesses. The five MCP tools require the isolated frugal Hermes profile and trusted ingress plugin; creating your own request key does not authorize a write.

## Runtime setup

Run from the repository root, with `PYTHONPATH=core:.`. Core needs Python >=3.9 (stdlib only); the separate provider interpreter needs Python >=3.11. Reuse an existing provider environment where available, or install `requirements-provider.txt` there. It pins Fli to the tested Git commit and Playwright. Reuse installed Chromium via `FRUGAL_BROWSER_EXECUTABLE`; no browser download is necessary when it already exists. The MIT airport timezone table and license are bundled in Core.

Copy the values you need from `deploy/hermes/frugal/.env.example` into a private environment file. Core must receive `FRUGAL_OWNER_ID` and `FRUGAL_CHAT_ID`; they must match the frugal gateway user/chat. Both processes use `ASSISTHUB_CORE_SOCKET`. Set `FRUGAL_PROVIDER_PYTHON` to the provider interpreter (blank falls back to the running interpreter). Set `FRUGAL_ENABLED_PROVIDERS` on Core (default query scope) and adapter/worker processes (execution allowlist). Explicitly opt in to `google_flights,tongcheng,agoda` only after checking the catalog's narrow supported scope; Agoda currently supports one adult, one way, economy web search with partial display prices only. Keep real credentials and session data out of Git.

Core's existing entry point is `python -m assisthub_core.server`; its environment uses `ASSISTHUB_DB_PATH`, `ASSISTHUB_BLOB_DIR`, and `ASSISTHUB_CORE_SOCKET`. Do not start a second writer against the same database. The MCP entry point is `python -m adapters.flight_compare.mcp_server` (stdio); the sample profile fixes its interpreter and module path. Local tests start an isolated CoreServer automatically.

Bind the new app from a verified one-time phrase in a real private-message event. Use that event's `open_id` for `FRUGAL_OWNER_ID` and `chat_id` for `FRUGAL_CHAT_ID`. If the same event also supplies `user_id`, put it in `FRUGAL_GATEWAY_USER_ID` in this frugal profile's private secret scope, and include both verified IDs in `FEISHU_ALLOWED_USERS`; keep `FEISHU_ALLOW_ALL_USERS=false` and gateway `allow_all_users=false`. Hermes prefers `user_id` for text but uses `open_id` for card callbacks. The frugal ingress maps only this exact scoped alias in the bound chat to the canonical owner. Missing scope never borrows an alias from process environment. Do not reuse another app's IDs or infer aliases from model/user text; no contact permission is needed for this binding.

The frugal config must explicitly include `plugins.enabled: [frugal_ingress]`; a plugin directory alone is discovered but disabled. Verify the served profile's actual PluginManager activation after reload/startup, including both registered hooks. Keep `onboarding.profile_build: "off"` in frugal and set `FEISHU_HOME_CHANNEL` to its verified private chat to avoid generic profile-building and home-channel setup prompts. These settings belong only to frugal; preserve the existing profiles and shared persona source.

Build the shared persona with:

```sh
python deploy/hermes/persona/build.py build --source deploy/hermes/persona \
  --profiles default maint link-intake frugal --output /tmp/frugal-persona-build
```

For an authorized installation, the isolated frugal Hermes home needs its generated `SOUL.md`, `persona/bundle.json`, `persona_manifest.json`, both `mimi_tavern` and `frugal_ingress` plugins, and the `flight-compare` skill. Start from `deploy/hermes/frugal/config.sample.yaml` (`context.engine: mimi_tavern`, exactly five MCP tools). The distinct Feishu app and allowed user/chat are configured privately. Do not reuse the old share-intake card route. Templates do not install/start a gateway or timer.

## Operation and evidence

- `python -m adapters.flight_compare.worker --due --max-jobs 1` processes persisted due watches and recovers pending work. It does not create a subscription. Lark sends remain disabled unless `FRUGAL_LARK_DELIVERY_ENABLED=true` and the dedicated app credentials are present.
- `--live-probe PROVIDER --query-json '{...}'` explicitly probes one provider without enabling it globally or recording a successful Core comparison. Supply actual future dates; query fields follow the sole specification. A search result never proves a complete seller or checkout quote.
- `get_flight_comparison(view="sources")` always returns all 18 catalog items, including before the first query. `capabilities` contains lifecycle/implementation and dated source probes; `current_query` contains this comparison's success/failure/queued state, or `not_requested` with its reason. A public access probe is not a product search success.
- `pricing.conditional_scenarios` contains bounded estimates with explicit assumptions, separate from `cash_best` and `effective_best`. Unknown charges, rounding, or allocation never become numeric savings. Combinations require proven stacking and order. Cards label these estimates “待确认条件估算”.
- Watches default to confirmed prices only. `condition.allow_conditional=true` permits “待确认机会” for a fresh, complete, comparable base offer. The estimate, rule versions, assumptions and notification kind are bound into the event/receipt and rechecked before sending. Cancel, dedupe and unknown-delivery reconciliation also apply to these opportunities; they are never described as ready-to-buy prices.
- An unknown send is not retried. The trusted Core delivery operation can reconcile it only with matching external evidence of sent or definitely not delivered; no extra Lark read API or session access is introduced.

Offline affected checks:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python -m unittest \
  core.tests.test_travel_pricing core.tests.test_travel_conditional \
  core.tests.test_travel_watch core.tests.test_travel_review \
  adapters.flight_compare.tests.test_mcp \
  adapters.flight_compare.tests.test_card_delivery \
  adapters.flight_compare.tests.test_compare_promotions
```

The sole specification is `docs/plans/2026-09-27-frugal-mimi-flight-compare.md`; the single delivery record is `docs/evidence/2026-09-27-frugal-local-delivery.md`, with remaining scope also linked from `docs/program/NEXT.md`. Source expansion, authenticated seller quotes and deployment acceptance remain separate from these offline checks.

## INT-3a Core IPC integration

The default five tools and their public schemas are unchanged. Opting in with
`FRUGAL_PROMOTION_FIND_ENABLED=true` in **both** the gateway and MCP process adds
`find_travel_promotions(comparison_id, request_key, query?)`. The stdio entrypoint
constructs `RemotePromotionFinder` using `CoreClient(ASSISTHUB_CORE_SOCKET)`.
It uses the worker `promotions/prepare` and `promotions/finish` operations; a
cached or in-progress prepare never repeats external execution. The MCP process
never opens a Store. No host-only operation is exposed or routed by this package,
and no host socket or host identity fallback is configured.

`frugal_ingress` replaces the model request_key using authenticated current-turn
identity, reads the comparison revision from Core, and registers the exact
comparison/revision/query binding. An opaque JSON string in the existing
request_key field carries the Core key and revision to the remote facade. It is
not authority by itself: Core authenticates every prepare/finish against the
registered ingress. Caller-supplied owner, scope, or expected_revision is rejected
by the public schema. Revision changes refuse the request; there is no automatic
rebinding or paid retry. An uncertain finish response is recovered through a
subsequent prepare, not by re-running research.

The P2 flight port currently supports only source extraction. A production P3
bridge that supplies acquired `Material` and validated `PublicSource` objects is
still missing. The stdio composition therefore has no discovery executor and
persists `unknown` with `promotion_discovery_bridge_unavailable`; enabling the
flag does **not** enable live discovery. Trusted embedding hosts may inject an
executor into the remote facade; model JSON is never promoted into source objects.
Keep the flag off until that external bridge is supplied and accepted.

Offline suite (fake external transports, no live gate):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest discover -s adapters/flight_compare/tests -t . -v
```

`test_core_boundary.CoreBoundary` uses real AF_UNIX CoreServer plus MCP dispatch
for all six tools. `LocalBusinessBoundary` is a separate direct-service check,
not socket acceptance. Native Hermes tests require its installed interpreter and
PYTHONPATH. Sandbox bind EPERM must be reported for outside-sandbox rerun, never
converted to a passing socket test. Rollback: revert the INT-3a commit and leave
`FRUGAL_PROMOTION_FIND_ENABLED` unset; no schema or deployment rollback is needed.

Backend selection for background notifications uses `adapters.notify.factory`:
`ASSISTHUB_NOTIFY_BACKEND=lark` (default/rollback) retains card send/PATCH;
`wecom` writes owner-DM markdown to `ASSISTHUB_WECOM_OUTBOX`. The existing
`FRUGAL_LARK_DELIVERY_ENABLED=true` opt-in still works; its platform-neutral
alias is `FRUGAL_NOTIFY_DELIVERY_ENABLED=true`. WeCom enqueue is recorded as
unknown until the next worker pass reconciles a bound gateway `sent` receipt;
failed/uncertain receipts stay fenced. Enqueue is not a remote acknowledgement.
Decision notices use a minimal `text_notice` until the controller wires the B3
pure builder into `render_wecom_decision` (including its reviewed button keys).
