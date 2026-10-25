U11 exports `feature.js` default `{id:'approval',mount,actions}`. Actions own the
existing `decide`/`undo`; `approval-stop` and `approval-refresh` are rendered beside
the existing ask controls. Uses the original renderer through prototype THREADS;
only replaces a message's ask controls. No second chat/SSE transport or catalog.

Producer binding: U01 messages must retain `message_id`, `session_id`, and `ask`.
The trusted backend enrolls `{approval_id,request_id,session_id,run_id,message_id,
summary,allowed_choices,deadline}`; deadline is Unix seconds, absolute and finite.
The UI approval id is opaque; `request_id` is the exact native approval parameter.
U01 emits `approval:pending`/`approval:updated` with `{session_id,run_id}` and
`session:event` with `{name,payload}` preserving native session-stream identity.
These events trigger an authenticated server read; event payloads do not grant
permissions or claim action success. Existing approved sessions are loaded on mount.
`tool.completed`/`run.completed` alone never mark a particular approved action done.

Server records add `status`, positive monotonic `version`, `authorization`, `receipt`,
`undo`, `run_status`. Pending choices come only from the producer; room allows only
once/deny. Local click dedupe, stable request keys and server version checks are
independent. Authorization, action success, run terminal, and compensation remain
separate facts. Expiry timer re-reads the backend; no local invented expiry receipt.

`createApprovalController`, `statusText`, `approvalMarkup` are named test/consumer
exports. Disposal removes event subscriptions, observer and expiry timers. Unknown
or mismatched identity leaves controls visible and rejects actions.
