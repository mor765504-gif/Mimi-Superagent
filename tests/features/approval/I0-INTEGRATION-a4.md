U11 attempt 4 integration contract (additive to the preserved a3 contract).

Inputs supplied by C0: lab bdbe31aa51aa6e85c21fa7a623e6ee061118d5a3,
backend 4e9f90bcbc68c2ef3c8fcbf00a5318547e63ce91, native Hermes
c07501ec411b5364e5b12b7258c25a6a4c758545. No Git commands ran; there is no
new worker-created head. C0 must collect these scoped files, assign exact new lab
and companion heads, and put those heads into a subsequent I0 manifest. I0-a6's
active fixed manifest is not changed by this delivery. Runtime source digests and
tested working-content hashes are in verification-a4-run2.json.

1. Keep the existing Core Store, U11 SQL fragment and sole authority. I0 owns SQL
   registration/version and shared root/middleware wiring. U11 did not change
   the SQL, Core domain schema, shared entry, STATE, U01 or U05 source.
2. Collect `.local/backend/deploy/hermes/patch_hermes_approval.py` as companion
   `deploy/hermes/patch_hermes_approval.py`. Place that module on the isolated
   Hermes Python import path (e.g. its candidate source root). The new Session
   source imports `_prepare_session_approval` and `_start_session_approval` from
   `patch_hermes_approval`; importing the module does not install or patch anything.
3. Run `python3.11 deploy/hermes/patch_hermes_approval.py --native-runs CANDIDATE`
   explicitly on a disposable/candidate source copy. It now validates FIVE leaves
   before any source write: api_server.py, api_server_runs.py, tool_executor.py,
   approval_gateway_wait.py and terminal_tool.py, under their original directories.
   Changed/incomplete payloads or missing leaves reject; reapplication is
   idempotent. Validation of Session anchors composes with U01 identity patches;
   all six U01/U05/U11 application orders are tested. Installed Hermes is untouched.
4. Before accepting Session requests, mount
   `install_native_approval_bridge(api_adapter, authority,
   identity_for_run=trusted_host_resolver,
   compensation_for_call=trusted_optional_domain_compensation_resolver)`.
   The resolver receives the ORIGINAL Session run/profile/browser-control context
   in native `_RunLaunch` form, and must return host-authenticated
   `{authenticated,principal,profile,allowed_sessions}`. No browser supplied
   principal/profile/permission is accepted. Runs retains its existing binding.
5. Session `/api/sessions/{sid}/chat/stream` still creates the original run_id,
   owner scope, agent registry, native messages, stop/disconnect lifecycle and
   `_SessionEventQueue`. U11 retains that queue in a transient bridge map while
   the route is live. `_run_agent` prepares the run on the event loop and binds
   its agent/current native approval-session key/notifier in the executor thread.
   It restores those bindings in the original worker finally. The route drops
   the transient event map at its own completion. It does not create a second
   sender, SSE connection, SessionDB row or synthetic native message.
6. Native `_make_approval_notify` still performs redaction and allowed-choice
   construction. U11 enrolls before publication, and relays its real request_id,
   run_id and approval_id into the SAME Session SSE queue via `approval.request`.
   `seq/ts/session_id/run_id` come from the native Session queue. The explicitly
   UI-only `message_id` card slot must never be interpreted as a native saved row.
   Native wait timeout/first settlement, post-consent Core effect claim, exact
   native tool result and compensation retain the a3 implementation.
7. U01 owner event contract:
   - Continue emitting `chat:session` and `chat:projection` with `{view,session_id}`
     on selection/projection, including EMPTY messages. U11 must receive initial
     binding after mounting (the existing `shell:ready` -> `chat:session` handles it).
   - Relay admitted native approval frames through the trusted existing event
     observer as `session:event` `{name:'approval.request',payload:<original>}`.
     Preserve native session_id/run_id/request_id/approval_id, seq and ts. Also
     forward original run/tool terminal boundaries. This is observation only.
   - Existing U01 `chat:event` has this envelope and U11 now consumes it directly;
     the local browser proof uses the ACTUAL U01 ChatSender for after-projection
     approval. No U01 edit is required for that path. If its trusted host observer
     normalizes to `session:event`, use the exact contract above; never create ask
     entries or synthetic chat rows and never send another message for approvals.
8. U11 reads `/api/features/approval/items?session_id=...` on session selection,
   mounts actual pending/resolved objects inside the original thread and scopes
   cards by the selected session. Their run/request mapping remains immutable
   across session switches. Terminal events read stopping cards through the
   existing authority read endpoint. The installed in-process bridge supplies
   `authority.read_run` from the adapter's real original-run statuses if absent;
   it preserves an explicitly configured reader. For process-separated Core,
   I0 must bind its trusted native run-status reader/IPC to the same authority.
   Stop still calls the original native /v1/runs/{run_id}/stop; no alternate
   interrupt path or fabricated terminal result is introduced.
9. Inject this authority/proxy as `app.services['approval']` with trusted U07
   request identity. The browser routes are unchanged. Process-separated Core
   still needs I0's trusted host IPC for enrollment/effects/status reads. This
   bounded local integration is not new cross-machine transport.

Local commands from U11 (network only for loopback sockets/CDP):

- Offline dependency setup, if required:
  `uv pip install --python python3.11 --offline --target .local/a4-deps aiohttp`
- `PYTHONDONTWRITEBYTECODE=1 python3.11 tests/features/approval/verify-a4.py`
  (runner preserves previous run receipts by choosing a new suffix).

The test harness executes native method source, native queue/approval/guard/
terminal dispatch, real aiohttp HTTP/SSE, real Core SQLite and a real owned-file
subprocess. AIAgent/model conversation is replaced; ancillary host bootstrap,
profile/config, optional plugin/probe/environment-acquisition/output leaves are
explicit a3 doubles. U01 bootstrap list/history is a fixed empty test host source;
actual native SessionDB/full AIAgent is not instantiated. Do not present this as
an installed/full native host or final combined candidate. All model/provider
calls, cross-machine execution and live external effects remain NOT_RUN.

Next gate: C0 schedules focused independent gpt-6-luna high on the collected exact
new heads, then I0/C0 tests the final real candidate with U01/U07/Core wiring.
This worker performs no recursive dispatch or self-final acceptance.

Rollback: revert only collected U11 feature/companion/test changes in the normal
scoped path; stop new enrollment before removing runtime hooks. Preserve original
Core data, approval/authorization/execution/undo receipts and migration history.
No automatic destructive rollback or production operation is included.
