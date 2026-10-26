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

## Attempt4 trusted host observation (U01 → U13)

Configure **before** `target_role.register(app)`:

```python
app.services['target_role']['observe_session_event'] = app.services['gu_renderer'].observe
# Equivalent host port:
def observe_session_event(event: dict, *, identity: dict):
    return repository.observe(event, identity=identity)
```

`gu_renderer` may be the existing `CoreBlockRepository` or its existing owner-only
`CoreBlocksClient`. It must use I0's actual Core Store/migration and native history
verifier. No new sender, parser, HTTP observe route, catalog or database is needed.
The callback is synchronous. Its return value is unused; exceptions propagate
and abort forwarding. U01 still closes upstream and releases its stream lock.
Omitting this optional port preserves old transport behavior, **without** claiming
Core block persistence. An invalid non-callable port rejects before POST.

`SessionProxy.__iter__` invokes this callback at its existing JSON frame boundary,
BEFORE yielding the blank line that makes that frame visible to the browser SSE
consumer. Input is `{name,payload,origin_session_id}`. The original native
`payload.message_id` remains the wire ID. U01 adds `stream_message_id`,
`native_message_id: string|null`, `native_identity: pending|verified` and
`origin_session_id`. Pending previews stay in U13's existing transient map.
Canonical identity is added only after checking the native saved assistant link's
role, origin, effective session, run, stream ID and saved-row scalar. U13's original
native-history authorizer independently verifies membership before any Core write.
On `assistant.completed`, the authoritative full text and canonical proof reach
the SAME U13 event operation; its existing consumer creates/rebinds the preview
before terminal processing. There is no second SSE parser or browser-derived
canonical record. A canonical ID is never filled from the `msg_*` wire ID.

`run.completed`, `run.failed`, `run.cancelled`, native failure flags, `error` and
`done` use that same path. Native `done` after a published terminal is redundant
and is not re-observed. Before terminal, a `done` retaining the POST origin uses
only the same run's already verified effective-session link for its inert record. EOF/explicit proxy close before terminal publishes an
observer-only `done` with `interrupted:true,seq:null`, which makes the existing
record inert. This is transport interruption, **not** a claim that the native run
has been cancelled. Without saved identity, the record remains pending and no
wire-keyed Core row appears. Browser bytes and native polling/recovery semantics
remain unchanged; unknown POST outcomes are never retried by this adapter.

U14's existing `NativeSessionSender` still calls the original U01
`u01_authenticated_request('POST','/api/sessions/<id>/chat',{'message':...},identity=...)`.
That actual non-streaming native completion is observed BEFORE the port returns:
U01 publishes `assistant.completed` then the saved native link's `run_status`
terminal (or inert `done` when terminal proof is absent). It does not derive the
new row from output text, the preceding block, newest history or browser indexes.

The allocated `deploy/hermes/ui26_message_identity.py:patched_sources` now also
patches the direct native `_handle_session_chat` caller to bind its exact user and
assistant objects before native persistence. It generates a native per-request
turn/stream correlation pair and includes the saved links and boolean terminal
flags in the ordinary completion object. The same correlation is retained for
the native handler's existing bounded policy retry; this adds no retry. That
synchronous correlation is metadata and does **not** create a pollable `/v1/runs`
entry. The SSE path retains its original real run ID and native run status record.
I0 must apply this updated source-copy patch, even when the a3 hooks were already
installed; the shared native source files remain I0-owned. Old/unpatched replies,
failed persistence and the separate live-bot handoff do not gain proof.

I0 must supply currently authorized effective sessions/rotation aliases to the
existing U13 identity scope and native-history verifier; the callback does not
manufacture grants or expand `allowed_sessions`. I0 separately binds the normal
trusted `grant_session(auth, native_session_id)` creation callback.

## Attempt4 U10 draft producer

U01 exports the actual mount-v1 actions:

- `chat:draft-capture {}` → `{session_id,draft_id,revision}`. Requires an active
  genuine native/U02 binding. Prototype view labels never become session IDs.
- `chat:draft-insert {session_id,draft_id,expected_revision,text,request_key,explicit}`
  → `{inserted:boolean}`. The key is U10's **original native attempt_id**. Both
  automatic and explicit insertion require the current same session/draft and
  exact revision. Explicit U10 insertion first recaptures the revision; it cannot
  override a replaced draft or bypass dedup. Successful append does not send.
- `chat:session {view,session_id}` fires after real session activation, including
  switching bound views and restoring the last available native session on reload.

`web/features/target_role/drafts.js` owns only composer drafts in tab-scoped
`sessionStorage`, keyed by principal/profile and real session. Draft ID, text,
monotonic revision and original-attempt dedup markers commit in **one synchronous
setItem** with no await between compare and write. Actions on a single tab are
atomic, even with concurrent async dispatch calls; refresh retains all fields.
Storage errors propagate before DOM insertion, with no in-memory success fallback.
Edits (including edit-and-undo input events) advance revision. Native
`chat:accepted` replaces only the captured unchanged draft with a fresh ID; edited
content survives. There is no new conversation/message store or backend migration.
This contract covers same-tab reload, not cross-tab/closed-tab or device sync.
U10's normal feature and recovery code need no patch to use these ports.
