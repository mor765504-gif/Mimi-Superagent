U13 integration request (I0 / U01 only; this file makes no shared edits)

1. Apply `core/assisthub_core/ui26_schema_gu_renderer.sql` through the existing Core migration registry. I0 chooses the actual next schema version; U13 reserves no number. The existing Core Store remains the only writer. Do not open a second Store in the lab host.
2. In the Core writer process, construct the implemented service from the existing Store:

```python
from deploy.hermes.ui26_blocks import CoreBlockRepository, NativeRenderer
blocks = CoreBlockRepository(existing_core_store,
    NativeRenderer('/absolute/deployed/lab/web/shared/genui/validate.mjs', node='/absolute/node'))
```

Use the actual deployed U13 lab tree and compatible Node ESM runtime. The Python bridge executes its canonical parser/catalog, so there is no independent Python handwritten catalog. Missing module/runtime is a truthful 503. Existing Core service-host dispatch must expose this service's `get(session_id,message_id,identity)`, `history(session_id,identity)` and `control(payload,identity)` for the lab. `app.services['gu_renderer']` receives either this object in a same-process isolated host or a proxy to those exact operations in the existing Core client. U13 adapter tests use the actual same-process object + actual I0 App. Browser tests now mount the actual U14 feature and use only U01 events as a fixture. A remote Core RPC registration remains I0-owned and NOT_RUN.

3. U01's trusted server event consumer calls `blocks.observe(event, trusted_host_identity)` for native session `{name,payload}` events before/alongside forwarding. This is a real implemented method, not a claimed existing Hermes HTTP endpoint. Capture assistant final content and actual run terminal (including `error`, `done`, failed/cancelled flags), not just visible text. `observe` deduplicates native per-run seq in the Core transaction and associates terminal events lacking message_id to their stored run. Pass the request's frozen trusted identity, never browser-provided principal/profile. There is deliberately no browser route to call observe. Integration must surface a storage error rather than silently claim persisted UI state.
4. U01 browser publishes `chat:event` and `chat:history` as specified in `contracts/genui/blocks.json` and inserts native `session_id/message_id` into original THREADS. U13 replays existing messages at mount too. Hermes stream message IDs and SessionDB history row IDs must be reconciled by U01 using actual producer evidence; U13 does not invent an index mapping. Session rotation likewise needs the producer's bound identity mapping. Until this is wired, source tests do not imply real stream/history acceptance.
5. U14 consumes `getRenderer(ctx)` / mounted store `persistControl(payload)`; owns picks, checks, slider, buttons, App height bridge. Its actions read U13 gate plus revision. U26 imports U13 catalog (actual consumer contract tests pass). A pending action request does not reset the App; unrelated redraws use the original renderer with the native DOM morph.
6. Discover U13 default feature and server `register(app)` through I0's existing registries. No root package/CI/registry edits by U13. Added lab routes are GET `/api/features/gu_renderer/blocks` and PUT `/api/features/gu_renderer/state`.

Local commands from lab root:

```sh
UI26_U14_ROOT=/path/to/U14 UI26_U26_ROOT=/path/to/U26 node --test tests/features/gu_renderer/renderer.test.mjs tests/features/gu_renderer/consumers.test.mjs
UI26_LAB_ROOT="$PWD" python3 -m unittest discover -s .local/backend/core/tests -p test_ui26_gu_renderer.py -v
python3 -m unittest discover -s tests/features/gu_renderer -p 'test_*.py' -v
python3 tests/features/gu_renderer/browser_server.py
# In another process, uses U13 ports 18430 and 18439 only:
node tests/features/gu_renderer/run-browser.mjs
```

Node 24.16.0 and 26.10.0 installed here reject `--experimental-default-type=module`; source is native ESM and tests run without that removed flag. No package/lock modifications. Browser harness labels the U01 event fixture and mounts actual U14 actions and uses actual U13 + I0 shell + isolated Core, with a unique message/run per execution. Cross-machine/live/model calls belong to C0. Independent Luna acceptance is C0-owned; this worker does not recursively dispatch.

Rollback: normal scoped revert of U13 source/registration; stop consuming new blocks. Preserve Core UI history tables/domain data; no destructive rollback SQL.

Concrete remote adapter and exact patch request:

- `CoreBlocksHost(repository, identity_for_selector).call(request)` implements an allowlisted `get/history/control/observe` service. Selector resolution lives only in the trusted host.
- `CoreBlocksClient(existing_CoreClient, selector_for_identity)` implements those exact methods over the existing `assisthub_core.core_protocol.CoreClient.call`. Its new `gu_renderer` operation is proposed registration, not an existing op on unmodified Core. It translates missing registration/unavailable socket to 503 and retains 409 conflict errors through `UI26_BLOCK_ERROR` wire metadata.
- `i0-registration.patch` is an exact, unapplied patch for the read-only baseline's `service_host.py` and `core_protocol.py`. It adds gu_renderer to existing host-only domains, checks shared Store ownership, dispatches the implemented host adapter, and preserves domain error metadata. I0 alone applies/reconciles it. No shared file was mutated by U13.
- Core host creation supplies `gu_renderer=CoreBlocksHost(repo, trusted_identity_for_selector)`; lab supplies `app.services['gu_renderer']=CoreBlocksClient(CoreClient(existing_host_socket), trusted_selector_for_identity)`. Those resolver functions use current verified host identity/session grants, not selectors or owner IDs from browser JSON. No network/ACL/key/config change is authorized here.
