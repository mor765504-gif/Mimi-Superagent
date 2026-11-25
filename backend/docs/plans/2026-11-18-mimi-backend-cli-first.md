# Mimi CLI-first backend boundary and frontend pairing

Date: 2026-11-18. Source basis: `assisthub/main@b7031dbc3fd5f16611486311c7007f2b633a7337`. Release pairing at review: `Mimi-Superagent/main@b6d3fcaafb90ea9840ebd4ebe3394a8c81bdade4` maps canonical source `71662538bc6368b42fa486ea05ffdc983f2e9d60`. These are source identities, not a live deployment observation.

## Decision and non-goals

The single development source remains `assisthub`. The Mimi frontend is the canonical `frontend/` UI26 Native Shell (HTML/CSS/JavaScript with a Python HTTP feature host). Its `frontend/source-lock.json` records the historical `research-agent-v2@6f53951` prototype, not the current development branch or an observed live installation. The release view pairs `backend/` and `frontend/`; MGRS is not an implementation source.

**Sequence:** first enumerate existing backend operations and build a headless, independently tested CLI surface; then accept actual domain adapters and their authorization; finally pair a frozen backend candidate with UI26 through its transport adapters. Do not replace the shell, duplicate Core state, implement a second scheduler, or turn a CLI child process into the browser's per-request backend.

The backend's full capability inventory is larger than the Core default MCP tool set. `CoreClient`, the Core tool registry, the reviewed `EXPOSED_TOOLS` policy and the current `HostAuthority` binding already enforce one important subset. Enterprise, UI26, Materials, native session/turn and execution ports have different current-authority and side-effect requirements. Mere importability or a documented operation does not authorize new CLI exposure.

## First isolated implementation slice

`python -m deploy.mimi_cli backend catalog` reports the *source-declared* Core named-tool inventory (with reviewed/not-exposed labels), host-only Core domain names and existing native/lifecycle CLI families. It never claims these are installed, working or authorized.

`python -m deploy.mimi_cli backend list --state-root /private/absolute/state` loads the existing private owner-created `authority/native-binding.json` within the product's own state root and intersects the dynamic authorized `CoreClient.tool_discovery()` with both the implemented registry and reviewed `EXPOSED_TOOLS` set. This is an operator-only local CLI. Do not expose it through web UI, LLM tool arguments, untrusted workers or a remote service.

`python -m deploy.mimi_cli backend call get_tasks --state-root /private/absolute/state` calls one reviewed, currently permitted Core named tool. For arguments use `--args-file /private/file.json`, `--args-file -` (stdin), or `--args-json '{"...":"..."}'`. Prefer a private file/stdin over shell argv for private content. No application Store opens in the CLI, and the Core server still enforces authority at the actual call. Approval, idempotency, writes and side effects retain their original producer-owned rules. A call can become unauthorized after discovery and must then fail at Core.

The current CLI v1 is deliberately **not** a generic privileged `CoreClient.call(op)` facade. In particular it does not allow UI26/enterprise host-only `op` values, arbitrary scripts or execution processes. It does not start the product or provision an identity. Existing foundation and `mimi_harness` commands remain in their original roles.

Machine output: JSON, `contract=mimi-backend-cli/1`; status codes 0 when reviewed Core result is `ok`/`empty` with no adverse capability outcome, 1 for unsuccessful/unknown business outcome, 2 for local refusal, 3 for inaccessible backend. A source inventory or list is not an end-to-end functional acceptance claim.

**Important runtime limitation:** this first CLI attaches to a *running* `ProductRuntime` and never imports the UI itself, but the current `ProductRuntime.start()` still constructs `frontend/server/live_factory.py` in the same startup path. Therefore this is an isolated **operation port**, **not yet a stand-alone UI-free product startup**. Before calling the backend fully headless, extract backend bootstrap/closure into an explicit host composition that can start, accept Core/enterprise/native operation calls, and stop with no `frontend/` directory, Python `server` imports, or HTTP UI server; keep a UI adapter optional after that host is running. Verify this via an actual no-frontend startup/stop test. Reuse existing producers and state; do not fork the database, kernel or dispatcher. This is a required predecessor to declaring the entire backend CLI complete.

## Capability coverage and future owners

| Backend family | Existing source | CLI-first treatment | UI26 pairing prerequisite |
|---|---|---|---|
| Foundation/install/recovery | `deploy/mimi_cli/__main__.py`, `payload.py`, `recovery.py` | Existing commands retained; native CLI module added to explicit installer allowlist | Correct installed payload and restore readback |
| Product setup/provider/runtime | `mimi_harness.py`, `mimi_product_runtime.py` | Existing commands retained, no UI substitution | Runtime state and actual provider/session evidence |
| Core reviewed named tools | `core/assisthub_core/tools/{registry,authority}.py`, `core_protocol.py` | **Current slice**: source catalog, current authorized list and named call | Actual installed Core UDS, persistence, negative and recovery cases |
| Core UI26 host operations | `core_protocol.UI26_HOST_OPS`, `deploy/mimi_cli/ui26_host.py` | Inventory-only. Per-domain CLI adapters must bind exact trusted selectors and current host ownership before exposure | Feature-by-feature API mapping with route/session/approval constraints |
| Enterprise finance, meetings, object access | `core_protocol.ENTERPRISE_HOST_OPS`, `enterprise_auth`, enterprise ownership | Host-only pending distinct CLI session/role/object/approval adapter | Authorized original readback and effect receipts |
| Hermes session/stream/GenUI | Native kernel, `ui26_native_turn`, UI26 renderer/actions | Pending native session/lineage port; streams are not transformed into generic JSON polling | Same session fence and SSE semantics, real UI turn/action/browser validation |
| Worker/external Codex/CC/AGY | `mimi_execution.py`, `mimi_orchestration/{execution_port,executor_router,process_bridge,inference_port}.py` | Pending account binding and execution CLI commands; reuse original authenticated login sessions, no new OAuth implementation | Worker authorization/attempt/result/receipt reconciliation |
| Personal, student, inbox, media, research, goals, routines, browser | `deploy/mimi_cli/mimi_*_features.py`, `adapters/`, `frontend/server/features/` | Per-domain inventory/ports pending, reuse durable services rather than reimplementing frontend features | Scoped inputs/outputs, actual consumers and negative tests |

The original 112 AH requirements and UI26's 26 worklines remain in scope according to their existing ownership and acceptance ledgers; this plan does not retire any requirement or declare implementation complete. A source inventory row marked `not_exposed` is a deliberate gap for the next specific adapter, not evidence that the backend operation is absent.

## Acceptance graph

1. Source: pin `assisthub` tree, current Hermes kernel commit, existing Core schema, frontend source, product paired mapping. Confirm all intended capabilities are accounted for (including host-only operations), rather than enumerating only UI pages.
2. CLI adapter: single operation registry, exact input/output and error semantics, source-independent state, no unauthorized cross-domain calls. Unit tests for local policy and malformed data; negative tests for revoked/expired/changed identity.
3. Running host: execute `list` and representative read/write/approval/deny/readback via real private `CoreClient` against a disposable running product state; verify operation receipts. No provider call needed for Core-only cases.
4. Package: build/install exact payload with the new CLI file, verify CLI invocation from installed files without a checkout and compare selected source hashes.
5. Remaining domains: implement and independently prove authorized CLI adapters, preserving enterprise object checks, native run/lineage and external-CLI login state. Do not treat `host_only` as implemented.
6. Frontend: freeze a tested backend/headless candidate, then add a transport adapter using the **same domain service call**, not `subprocess("mimi backend ...")` per user click. Preserve UI26 identity, SSE, GenUI and interrupt semantics.
7. Release: test paired `backend/` + `frontend/`, verify real browser, provider and regression checks where relevant. Product release and production cutover are separate, gated actions with rollback/readback.

**Current slice evidence:** isolated fake-client unit tests of the CLI authorization and input boundary only. Installed payload, current production host, full domain CLI coverage, UI26 pairing and production deployment remain `NOT_RUN`/`UNVERIFIED` until independently observed.

## Rollback

Revert the isolated backend CLI and its payload manifest entry. Existing foundation commands, `mimi_harness`, Core tool producers, UI26 frontend and installed state remain unchanged by this code-only slice. No automatic migration, credential mutation, provider login, release promotion or production deploy.
