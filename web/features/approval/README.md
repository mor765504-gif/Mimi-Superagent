U11 exports `feature.js` default `{id:'approval',mount,actions}`. It owns
`decide`, `undo`, `approval-stop`, and `approval-refresh`. Domain facts always
come from authenticated host reads of the Core approval authority.

Actual cards mount as `.guard.approval-card[data-approval-host-card]` inside the
original thread slot, preserving the native mascot and layout. They are separate
approval objects, never `.bub` message rows or entries in `THREADS`. Zero chat
messages, zero `ask` fields and zero pre-existing decide/undo controls are valid.
Historical prototype ask decoration remains compatible.

U01 publishes `chat:session` and `chat:projection` with `{view,session_id}`.
U11 binds each view to that exact session and reloads on selection; inactive
session cards are removed. `session:event` with `{name,payload}` triggers a
scoped host read for approval/run/tool boundaries. Existing U01 `chat:event`
is also consumed directly, with the same envelope. No new sender or stream is
opened. Events never confer permission or manufacture an execution receipt.

The server supplies `approval_id,request_id,session_id,run_id`, summary,
allowed_choices, absolute Unix deadline, monotonic version, status, authorization,
receipt, undo, and run_status. The legacy `message_id` slot can be a UI-only card
key (`message_id_source='ui_only'`); no native row identity is inferred from it.
Every card carries its exact run/request/session attributes and visible run label.
Terminal native events also re-read cards whose original run is stopping, using
the host authority's original-run reader.

Local in-flight dedupe, stable request keys, server version checks and conflict
readback are independent. Authorization, execution, run termination and supported
compensation remain separate facts. Expiry is re-read from the native authority.
Disposal removes subscriptions, observers, timers and mounted host cards, and
prevents a late list response from repopulating the disposed controller.

See `tests/features/approval/I0-INTEGRATION-a4.md` and `U11-a4.md` for install,
producer boundaries, scoped evidence and the remaining independent/real-candidate
gates. Historical a1/a2/a3 reports and failed logs remain intact.
