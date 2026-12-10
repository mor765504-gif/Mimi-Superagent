`feature.py:register(app)` registers real U11 adapter routes:

- GET `/api/features/approval/items?session_id=...&run_id=...` (run optional).
- GET `/api/features/approval/items/<approval_id>?session_id=...&run_id=...`.
- POST `/api/features/approval/items/<approval_id>/{decision,undo,stop}`.

POST JSON includes `session_id`, `run_id`, `request_id`, `request_key`,
`expected_version`, `expected_generation` and `body_hash`. A decision also
includes `choice`. The hash is lowercase SHA-256 over the UTF-8 compact JSON
array `[operation, approval_id, session_id, run_id, request_id, request_key,
expected_version, expected_generation, choice]`. Use JSON null for an
unscoped generation or an operation with no choice. The host compares the
generation to the Core record. Older clients that omit both binding fields get
the generation and hash from the host before Core records their intent. Retries
of pre-existing ledger entries still compare against the original fingerprint.

Mutations require a verified user session. The host rejects non-user actor
claims in trusted identity, and accepts no identity or execution fields in
browser JSON. Deny and undo use the Core approval gate. Stop first closes the
selected approval if it can still execute, then signals the original run after
Core persists that closure. A repeat reads the stored stop outcome. The shared
RevocationFence remains authoritative for plugin grants and generations that
can also cover other actions.

A missing Core service returns a visible 503, including fixture mode.

I0 injects `app.services['approval']` with a Core-owned service exposing
`call(operation,payload,identity)`. Concrete implementation is
`deploy.hermes.patch_hermes_approval.ApprovalAuthority`, composed by
`create_core_approval_service(existing_core_store, profile_scoped_transport,
action_bindings)`. It reuses Store.conn/Store._lock, never opens a lab DB. For a
separate Core process, I0 must expose this same service over its existing trusted
host IPC; browser JSON must never set principal or enrollment/execution callbacks.

The companion NativeHermesApproval uses actual native `/v1/runs/{id}/approval`
with `{choice,request_id}`, `/stop`, and GET run; no invented Hermes undo endpoint.
Cancellation/compensation is implemented in the Core-owned authority, not Hermes.
See `tests/features/approval/I0-INTEGRATION.md` for mandatory execution wiring.

Attempt 3 adds concrete pinned native terminal guard/effect wiring in the owned
companion patch. Runs does not provide a native message_id: the native enrollment
uses session/run/request/approval mapping plus `card_correlation_id` and the
legacy UI message slot explicitly labelled `message_id_source='ui_only'`.
Native-managed deadlines and expiry follow the actual waiter, including its
first-settlement race. See `tests/features/approval/U11-a3.md` for executed native
methods, bounded evidence and remaining combined-host/live limits.

Attempt 4 adds the original native Session SSE producer path to the same atomic
patch operation. The UI can mount host-read cards with empty native chat history;
it no longer requires a U01 ask row. The native Session route retains its original
run ownership and uses its existing ordered event queue. The bridge supplies the
existing original-run status reader when the host has not already configured one.
See `tests/features/approval/I0-INTEGRATION-a4.md` for the exact new installation,
U01 event contract and independent/final-candidate gates. No shared registration
or middleware file was edited by U11.
