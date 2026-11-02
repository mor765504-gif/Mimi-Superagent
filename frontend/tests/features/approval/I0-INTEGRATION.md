U11 integration request to I0/C0 — attempt 3 supersedes the a1/a2 missing-caller gap.

The concrete native terminal guard/effect patch is implemented in
`.local/backend/deploy/hermes/patch_hermes_approval.py`. No shared owner file,
installed Hermes, migration registration, Git ref or production service was changed.
C0 supplied baseline lab `c724f6d70c9d3811d903895c9d64fcac80901e32`, backend
`a48b58345f87e23e61235503863351ebf75a858c`, plus the preserved a2 working changes.
All native sources are pinned to `c07501ec411b5364e5b12b7258c25a6a4c758545`.
Source paths, retrieval method, commit and content digests are in
[a3-source-manifest.json](a3-source-manifest.json). Downloaded source stays `.local/`.

I0 composition, after C0 collects the scoped companion source:

1. Allocate/register the existing U11 SQL fragment through the Core migration owner.
   U11 did not alter it or allocate a version. Reuse the existing `Store` and writer
   lock, outside `Store.command`; do not create a lab approval database.
2. Explicitly call `apply_native_approval_patch(checkout_root)` (CLI:
   `python3.11 deploy/hermes/patch_hermes_approval.py --native-runs CHECKOUT`).
   This entry validates all target functions before writing the four native files:
   `gateway/platforms/api_server_runs.py`, `agent/tool_executor.py`,
   `tools/approval_gateway_wait.py`, `tools/terminal_tool.py`.
   Missing leaves and source drift reject before writes; reapplication is idempotent.
   The legacy `main(root)` remains localization-only.
3. Mount `install_native_approval_bridge(api_adapter, authority,
   identity_for_run=trusted_host_identity_resolver,
   compensation_for_call=trusted_optional_compensation_resolver)` before running
   the patched API adapter. The identity resolver receives the original `_RunLaunch`
   and returns authenticated principal/profile/allowed_sessions from host context,
   never browser fields. The optional compensation resolver receives `(run, ref)`
   and returns a domain-supported `(original_args, original_receipt) -> receipt`
   callable, or None. It must only assert compensated/corrected after a real result.
4. The patched `_run_agent_sync` binds/restores the exact run/identity on its agent.
   `_dispatch_authorized_once` opens a call scope around the unchanged scope,
   pre-plugin, guardrail, terminal preparation and native execute closure sequence.
   The actual native waiter generates request_id, queues and resolves it. Enrollment
   happens after native redaction/choice construction and before Runs status/SSE.
   `terminal_tool` retains `_pre_exec_block` and `_run_approval_guards`; only its
   original post-consent foreground/background continuation enters the atomic Core
   execution claim. Do not separately invoke the old effect after that claim.
5. No native Runs message_id is required. `session_id/run_id/request_id/approval_id`
   are authoritative. `card_correlation_id` and the existing UI `message_id` slot
   carry the same explicitly UI-only card key (`message_id_source='ui_only'`).
   This preserves the current U11 UI schema without inventing native message data.
   `_poll_event` computes the actual configured monotonic deadline unchanged;
   the observer projects it to Core wall-clock deadline. Before polling starts,
   the first event has an estimate from the same native timeout configuration.
   Native-managed rows expire from the real wait result, not a competing Core
   clock check; native first settlement is retained even in the timeout/drop gap.
6. UI decisions go through the existing authority and native approval route with
   exact request_id. Native wait decisions from other native clients are recorded
   too; native guard refusal still prevents dispatch. All prompts for a tool call
   must permit the effect. They share one execution claim/receipt and compensation.
   Cancellation before claim wins; same tool-call identity is rejected after a
   remount using Core history. No uncertain execution is automatically retried.
7. Core receipts retain the native tool result string and native tool_call_id.
   The native string returns through the original registry and result-transform
   path. Native exceptions retain their original conversion while a distinct
   failed execution receipt is recorded. Background launch is unknown, not completed.
   With no registered compensation, undo preserves the original receipt and reports
   irreversible (or unknown when the original outcome is unknown).
8. Inject the Core service/proxy into `app.services['approval']`; U11 routes already
   exist. Bind U07 trusted identity and U01 original run/event consumption through
   their owners. Wire action-specific U18 compensation through its owner. Separate
   processes need trusted host IPC to this same authority; this local integration
   does not implement or verify new cross-machine transport.

Bounded acceptance command, run from the U11 worktree:

`PYTHONDONTWRITEBYTECODE=1 python3.11 tests/features/approval/verify-a3.py`

It executes the patched native functions in disposable source copies, real
native approval modules/queue/resolver, real temporary Core and an actual local
subprocess that appends to an owned temporary file. Guard/effect dispatch is real.
Model conversation generation, JSON HTTP response I/O, host/profile discovery,
optional plugin transport, terminal environment acquisition and external security
probe/output helpers are explicit doubles. Tirith's unavailable-import path is
native; no scanner/model/provider is called. `run_agent.AIAgent` delegates were
inspected, not instantiated. The test conversation boundary directly invokes the
actual native sequential resolver and middleware methods. This is bounded source
execution, not a full imported Hermes host or combined live acceptance.

Existing a2 browser PNG/JSON/logs and receipts remain historical and unchanged.
No browser rerun is needed for this backend-only delta. a2's producer compatibility
test now invokes its explicit source helper; the full application entry requires
all native leaves. See [U11-a3.md](U11-a3.md) and [verification-a3.json](verification-a3.json).

C0 still owns commit/upload, actual cross-machine/combined host execution, and
independent Luna verification. Native concurrent/prepared terminal batches,
execute_code/internal approvals in other tools, full AIAgent/model execution,
production/live external effects and domain-specific U18 compensation remain
unverified. Other tools with pre-dispatch plugin approvals use the outer claim;
a new internal prompt after a tool has entered its effect fails closed rather
than claiming an unimplemented post-consent effect seam.

Rollback: stop new enrollment before removing these execution hooks. Revert the
scoped patch normally and retain original Core records, receipts and migration
history. No deployment or automatic destructive rollback is part of this work.
