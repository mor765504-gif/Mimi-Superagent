U14 interfaces and exact integration requirements

U14 owns `gu-btn`, `gu-pick`, `gu-tick`, `gu:slider`, `m-copy`. U13 owns `gu-tab`, renderer, sole catalog and state. Mount the U13 feature before U14; U14 reads U13's `m.ui.blocks/record` projection through `ctx.prototype.get('THREADS')`, persists through U13's real PUT `/api/features/gu_renderer/state`, then **awaits `ctx.dispatch('genui:restore', saved.record)`**. U13a4 re-reads canonical Core state and resolves after projection; the existing U14 queue must include that read, and must propagate rejection before another control/turn runs. Do not also emit a legacy restore event. I0 supplies separate feature contexts; no U01/U13 source is copied into production U14 directories. The exact attempt-2 hashes, C0 collection request and remaining gates are in [U14-a2-I0-contract.md](U14-a2-I0-contract.md); the backend/U01 binding notes below are retained from attempt 1, not fresh final-candidate evidence.

I0/Core binding (not a new public endpoint):

```python
from ui26_actions import CoreActionService, NativeSessionSender
app.services['gu_actions'] = CoreActionService(
    existing_core_store, app.services['gu_renderer'],
    NativeSessionSender(u01_authenticated_request))
```

`u01_authenticated_request(method, relative_path, body, *, identity)` is the narrow **required U01 integration export**. It is not claimed to exist in the current U01 tree. It must use U01's actual session client, host identity/session authorization and existing headers; it must retain ordinary send/history and stream observation behavior. U14's concrete adapter calls the existing native POST `/api/sessions/{session_id}/chat` with only `{message: ...}` and GET `/api/sessions/{session_id}/messages`. No Runs API or claimed native idempotency. Native completion object is retained in the durable receipt; original IDs stay unchanged if Hermes rotates a session. U01 must process the native receipt and publish resulting events/history so next replies reach its ordinary UI; U14 emits `chat:refresh` and `genui:action-receipt` as additional notifications, not substitutes for U01 history insertion.

Apply `ui26_schema_gu_actions.sql` through the existing Core writer/migration registry after U13's pending schema; assign the version only at integration. Action claim atomically reads U13 `ui26_gu_messages.record_json` under the existing **non-reentrant** Store lock. This exact table is a direct dependency, not a lab database. CoreActionService is hosted with Core's existing Store instance; never start another writer from lab. Lab `register(app)` only registers routes and consumes that host-injected service.

U12/actual channel owner calls `CoreActionService.channel_text(session_id,message_id,identity)` to obtain current actual plain text before its already-authorized send. It sends through the existing adapter, keeping its real delivery/readback receipt. Merely calling this method produces no outbound send. Browser source/plain tab and message copy use the same action/state meanings. Channel callbacks must not turn button labels into commands.

Native API lacks reliable action request-key lookup. `sending` (including process interruption) and `unknown` remain non-retryable; status reads original session history, but content equality does not promote an unknown send into accepted. This conservative unresolved condition blocks only that original block/action until trustworthy producer evidence resolves it; ordinary unrelated chat is unaffected. No retry/reset route is exposed.

Verification commands (from U14 worktree):

```sh
# Node v26.10.0 rejects --experimental-default-type=module (exit 9).
# Its default JS syntax detection supports the existing native ES modules.
node --test tests/features/gu_actions/actions.test.mjs
UI26_LAB_ROOT="$PWD" UI26_U13_ROOT=/Users/run176504/Documents/Codex/ui26/U13 python3 -m unittest discover -s .local/backend/core/tests -p test_ui26_gu_actions.py -v
UI26_U13_ROOT=/Users/run176504/Documents/Codex/ui26/U13 UI26_I0_ROOT=/Users/run176504/Documents/Codex/ui26/I0 node tests/features/gu_actions/browser.mjs
```

Browser harness composes actual I0 shell, U13 renderer/state, U14 mounted actions and adapters, actual Core in a temporary DB. Native Hermes HTTP and clipboard are explicitly labelled fixtures. All test host registrations live only in this directory; production files have no fixture fallback. Local browser ports are 18440/18449; no remote service, private production store or real send. C0 runs real U01/Hermes + generated-model + authorized channel acceptance, and assigns independent gpt-6-luna high review.

Rollback: normal scoped source revert; preserve Core domain records and action claims, especially unresolved receipts. Do not drop tables or clear the ledger to force resend.
