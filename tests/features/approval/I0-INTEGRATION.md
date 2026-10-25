U11 integration request to I0/C0 (shared files are untouched)

1. Apply `.local/backend/core/assisthub_core/ui26_schema_approval.sql` through
   Core's migration registration. Allocate the version at integration; do not open
   another writer or edit private stores. This fragment has no version claim.
2. Import `create_core_approval_service` from the companion
   `deploy/hermes/patch_hermes_approval.py` in the trusted Core host composition.
   Supply the existing `Store` and its writer lock; call outside `Store.command`.
   The old patch `main(root)` still only localizes cards and does NOT enable the
   new runtime by itself. Importing the runtime performs no service calls.
3. Bind real executor and supported compensation callbacks per action kind using
   `bind_action(kind, execute, compensate=None)`. Enroll pending actions via
   `register_pending(trusted_identity, approval_id=...,request_id=...,session_id=...,
   run_id=...,message_id=...,summary=...,allowed_choices=...,deadline=...,
   action_kind=...,action_args=...,room=...)` in the trusted native pending producer.
   `profile` and `principal` here are canonical nonempty host strings; no display
   labels or browser values. Use native absolute deadline (seconds), not UI time.
4. Replace the original tool dispatch at the approval continuation boundary with
   `authority.execute(approval_id)` and use its result. The bound executor is the
   ONE actual tool invocation; do not also run the old dispatch outside the gate.
   Atomic execution claim competes with undo; cancellation before claim prevents
   invocation. This hook is required for cancellation/dedup claims in real Hermes.
   A session/always decision cancels only this action; existing Hermes policy grants
   are not falsely reported revoked. Room enrollment rejects session/always.
5. Executor returns `{receipt_id, status?:succeeded|failed|unknown, ...real_result}`.
   Compensation receives the original trusted args and the original receipt and
   returns `{status:compensated|corrected, receipt_id, detail,...real_result}` only
   after its own real result. Unsupported sends/deletes are irreversible; failures
   can have partial effects. No generic rollback endpoint/tool is claimed. Wire
   U18's redo cancel/correct callback for prototype task asks through its owner.
6. Inject the Core-owned service/proxy into `app.services['approval']`. Its lab
   routes already exist in U11. Profile-scope the trusted Hermes transport; it
   sends exact native request_id to existing approval/stop/run routes. Cross-process
   host IPC must preserve trusted identity outside browser-provided payload.
7. U01: publish the events and message IDs documented in the feature README.
   U07: bind verified host context. Shell discovery mounts the default export and
   register(app); no root wiring change was made by U11.
8. Gate: same candidate must run real isolated Hermes action + stop + unsupported
   and supported undo paths, then gpt-6-luna high read-only independent acceptance.
   Fixture callbacks and the temporary Core/file application are not live Hermes.

Exact missing upstream source: the supplied hermes-api_server.py delegates the
native approval implementation to gateway/platforms/api_server_runs.py (not in
sources/ or this backend snapshot). U11 did not fabricate its callback signature
or patch the shared deployed Hermes installation. I0 must place step 3/4 into that
actual native producer/continuation once the file is available. This is required
integration work, not satisfied by importing a custom port or local test success.

Local commands, from U11 worktree:
`python3 tests/features/approval/verify.py`
`python3 tests/features/approval/isolated_app.py` (loopback 18410; explicit fixtures)
Browser test entry `/tests/features/approval/browser-smoke.js` runs the actual fixed
I0 prototype and runtime with the real U11 adapter/Core temporary store, isolated
file effects, and protocol fixture Hermes. It exposes window.smoke checks. The
browser check remains NOT_RUN to completion until a visible final PASS is read.

Rollback: normally revert only the scoped U11 source changes. Keep existing
approval/receipt data and migration history; never delete the domain records to
simulate rollback. Disable new enrollment before removing the execution gate;
otherwise pending authorization may bypass cancellation. No deployment is included.
