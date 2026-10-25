# chat_identity.v1 — U01 producer / U13 consumer

Frozen C0 interface, 2026-10-26. Native Session SSE `message_id` stays the original `msg_<uuid>` stream ID. Session POST has no Idempotency-Key guarantee.

- Normalized messages expose `stream_message_id`, canonical `message_id` (native saved history row ID, otherwise null), `native_identity` (`pending|verified|unavailable`), and stable `local_key` / `presentation_key`. Presentation keys never authorize persistence.
- `chat:event` retains native wire fields and adds `native_message_id` and `native_identity`. Consumers must not interpret its wire `message_id` as a persisted ID.
- U01 emits `chat:identity {origin_session_id, session_id, run_id, stream_message_id, message_id, native_identity:'verified'}` from native persistence/transport evidence only, before dependent completed-message operations. U13 can rebind its stream record to the canonical ID while preserving DOM/App instances.
- `chat:history.messages` has canonical history IDs and verified identity. Recovery uses explicit native mapping metadata, never text, timestamps, order, display names or new UI IDs. Unproven stream records remain pending with their original presentation key.
- Core consumers still check canonical native history membership. Browser flags are not authority. Missing proof gates dependent persistence/actions until recovery; the patched successful native path resolves the mapping.

Native hook signatures and exact mapping fields follow below. I0 applies shared runtime hooks; U01 patches isolated copies only, composably with U05/U11.

Each POST captures its own `run_origin_session_id`; the original lineage key remains stable. Sending the next turn through an effective rotated-session alias validates against that POST origin, rather than confusing it with the first turn’s origin. Native two-turn alias rotation is tested.

## Implemented native evidence and I0 composition

Owned backend module: `deploy/hermes/ui26_message_identity.py` (in this worktree under `.local/backend/`). `patched_sources(sources: dict[str,str]) -> dict[str,str]` validates/compiles isolated source copies for:

1. `gateway/platforms/api_server.py`: Session `_run_agent(..., ui26_identity: Optional[dict]=None)` receives `{origin_session_id, run_id, stream_message_id}` from the native SSE request. `bind_turn(agent, *, origin_session_id, run_id, stream_message_id)` runs immediately after agent construction.
2. `agent/turn_finalizer.py`: native closing-row logic passes its exact final assistant object to `select_final_message(agent, message)`; no history search is added.
3. `agent/turn_context.py`: `_stage_turn_user_message` passes its exact returned user object to `select_user_message(agent, message)`. U05's memory-prompt edits compose in either order; U11's Runs approval hooks remain disjoint.

Native `SessionDB._insert_message_rows` sets each row's actual SQLite `_row_id`; `sync_flushed_message_markers(batch_msgs, batch_rows)` copies it back after commit. `saved_identity(agent, *, run_status=None)` requires that durable marker and checks the exact `(id, session_id, role, active)` row. It merges `display_metadata.ui26_chat_identity_v1` on that existing row through `SessionDB._execute_write`; it creates no table/store and changes no transcript content, IDs, runtime, rotation, admission, or POST retry semantics.

The native link is `{origin_session_id, session_id, run_id, stream_message_id, message_id:<saved row id>, native_identity:'verified', role:'assistant'|'user', run_status?:'completed'|'failed'|'cancelled'}`. `_finish_turn_result` returns `native_message_identities:{assistant?:link,user?:link}`. `assistant.completed`, `run.<terminal>`, and the native pollable run record add `native_message_identity` (assistant link) and `native_user_message_identity` (user link). The wire `message_id` stays `msg_<uuid>`. Native history exposes the row's validated `native_message_identity` via `_message_response`; native history `id` retains its original type.

UI-normalized canonical `message_id`, additive `native_message_id`, and `chat:identity.message_id` serialize the native scalar ID as a string, matching DOM/U14/Core selectors. `presentation_key` and `local_key` remain `run_id + ':' + stream_message_id` for an existing assistant row (`run_id + ':user'` for its user echo). Normalized event payloads also carry `stream_message_id` and `presentation_key`. On initial history load a key is `history:<session_id>:<native id>`; a linked existing row keeps its original key. A native terminal result in the persisted link restores message status after refresh. User echoes obtain canonical IDs from the separate explicit user link, so U09 binding uses the exact saved user row rather than scanning attachment text or new history order.

I0 must apply the validated source-copy output and install this runtime module on the isolated candidate. The library performs no installation on import. Missing evidence (including unpatched transports, failed persistence, foreign sessions or unsupported live-bot delivery handoff) remains pending. This delivery verifies the selected direct Session agent path; it does not claim identity coverage for the separate live-bot receipt path.
