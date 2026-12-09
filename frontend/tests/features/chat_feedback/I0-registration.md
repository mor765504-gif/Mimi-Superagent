# U25 exact registration and producer requirements

Implemented exports:

- `web/features/chat_feedback/feature.js`: default mount-v1 entry, action `m-rate`; named `createFeedbackController(ctx)` for focused checks. No shared renderer replacement. Own state uses native session/message pairs; decorates original DOM locally without rerendering iframes.
- `server/features/chat_feedback/feature.py`: `register(app)`, plus `bind_core(existing_store, configured_hermes_transport)` for in-process Core embedding/tests. Never instantiate a Core Store inside a lab process in deployment.
- `server/features/chat_feedback/core_client.py`: `CoreChatFeedback(existing_CoreClient, selectors)` for the actual separate Core runtime. Use existing owner-only host socket, never service-group/model socket.
- Core `chat_feedback.py`: `ChatFeedbackService(existing_store, message_authorizer, clock=None)`, concrete `HermesMessageAuthorizer(configured_transport)`, `ChatFeedbackHost(service, identity_resolver)`; `FeedbackError(code,status)`.

Browser routes are NEW implementations in U25, not pre-existing endpoints:

- GET `/api/features/chat_feedback/ratings?session_id=S&message_id=M` (repeat message_id; 1..200).
- POST `/api/features/chat_feedback/rating`: exact JSON `{session_id,message_id,rating:up|down|null,request_key,expected_version}`; no owner/profile/role accepted.
- GET `/api/features/chat_feedback/request?session_id=S&message_id=M&request_key=K`.

Rating response: `{applied,reason,feedback,request_key,replayed?,current_feedback?}`. Feedback: `{session_id,message_id,rating,version,updated_at}`. A same-key replay returns the original receipt plus latest `current_feedback`. Same key with changed payload returns `request_key_conflict`; old version returns `version_conflict`, both `applied:false`. Request query returns `{known,request_key,receipt,feedback}` with current readback. Domain refusal is an explicit receipt; malformed/unauthorized/unavailable routes are HTTP errors.

I0 actions, in order:

1. Assign a new Core schema version to the SQL in `core/assisthub_core/ui26_schema_chat_feedback.sql`. Register it through existing `store.py:MIGRATIONS` and `contracts.py:SCHEMA_VERSION`; do not import/install SQL in lab or mutate an existing version. Preserve these tables/receipts on rollback.
2. Apply the supplied `I0-registration.patch` against the actual integrated shared files, reconciling other owners' additions. It adds `ui26_chat_feedback` to existing protocol/service allowlists and owner-only dispatch. No new MCP tool or generic browser-controlled identity path.
3. In privileged Core composition, bind the existing Store and configured Hermes JSON transport:

```python
from assisthub_core.chat_feedback import ChatFeedbackService, HermesMessageAuthorizer, ChatFeedbackHost
server.services.chat_feedback = ChatFeedbackHost(
    ChatFeedbackService(server.store, HermesMessageAuthorizer(hermes_transport)),
    trusted_identity_resolver,
)
```

`trusted_identity_resolver(selector)` returns current mount-v1 `{authenticated,principal,profile,allowed_sessions,allowed_seats}` from host-owned grants, or None. Re-resolve on EVERY call; browser JSON cannot create/update this map. The service checks native message membership/role through the existing Hermes `GET /api/sessions/{session_id}/messages?limit=500&offset=N&order=oldest`; transport uses configured host authentication, not browser credentials. It rejects session rotation/mismatch until U01 supplies the canonical allowed session. No sends or startup probes.

4. In lab host composition, inject the actual existing client and opaque selectors:

```python
from assisthub_core.core_protocol import CoreClient
from server.features.chat_feedback.core_client import CoreChatFeedback
app.services['chat_feedback'] = CoreChatFeedback(
    CoreClient(existing_owner_only_host_socket),
    {(trusted_principal, trusted_profile): host_configured_selector},
)
```

Do not use the in-process `bind_core` to create a second writer in lab. A missing Core op/service/migration fails visibly; it never falls back to a lab DB.

5. Let the real registry generator discover the browser entry and Python `register(app)` discover the routes. No root/package/CI edits from U25.
6. U01 projects each actual native history-backed message into existing THREADS using `{id:render_identity,who:original_speaker,role:'assistant',session_id,message_id,status:'completed',...original_fields}`. `id` is used ONLY to find the DOM node. `message_id` must be the native persisted history ID (numeric native IDs may be projected as strings); no fallback to UI index/text/SSE block. Streaming remains visible with pending explanation until this identity is available and completed. Re-render through existing producer composition or emit `shell:render-thread` / `chat_feedback:refresh` after projection. Event subscription cleanup is implemented.
7. U07/I0 supplies trusted auth, current profile and session grants; an allowed session means this principal may rate its own feedback within that session. Core additionally checks source pair and assistant role. Different principals granted the same session have separate ratings. Browser-provided principal is never read.

Still required for live/RC: companion Core PR and I0 registration, U01 history/stream-ID mapping, U07 actual verified grants, real native assistant message, service process reload against persistent isolated data, affected main/side-chat combination. Run commands in U25-a1.md after integration. No independent acceptance has been performed; C0 assigns gpt-6-luna high. Worker did not recursively dispatch a reviewer.

The native-history response fixture is deliberately not proof that Hermes SSE `msg_*` IDs equal persisted history IDs. Fixed Hermes source creates stream IDs separately; U01 must publish an actual authoritative mapping/readback. U25 will reject an unfindable stream ID rather than fabricate ownership.
