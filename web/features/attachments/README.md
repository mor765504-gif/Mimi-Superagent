# U09 mount/consumer contract

`feature.js` default export mounts existing chips through `ctx.prototype` and owns
pick-file/pick-img, attachments:file/image, unattach, quote/quote-one/m-quote plus
attachment retry/cancel/preview/link actions. No shell or root edit is needed.

U01 imports `getAttachments` from this feature and uses `const attachments = getAttachments(ctx)` (ctx itself is frozen). Equivalent registered actions are attachments:set-session/prepare-send/commit-send/release-send.

Controller identity uses `ctx.runtimeKey ?? ctx` for lookup, mount and disposal.
I0 supplies one opaque frozen runtimeKey shared by base/feature contexts and a
different key per runtime; producer and consumer contexts therefore resolve the
same controller without leaking drafts between applications. Legacy contexts
without runtimeKey retain the original exported API.

U01 integration (same native session locked throughout):

1. After resolving a native session, call `attachments.setSession(session_id)`
   or emit `chat:session` with `{session_id}`. UI labels never authorize a session.
2. Before sending: `const prepared = attachments.prepareSend({session_id})`.
   It returns `{token,session_id,attachments:[{request_key,material_ref}],quotes,
   text_suffix}`. Append `text_suffix` unchanged to the user's submitted content;
   it is the fenced `mimi-materials` reference array persisted in native history.
   Quotes retain native message_id or provider content_id. Only registered files
   can send. U01 remains the only transport owner and must include quotes in the
   outgoing content/its existing quote mapping.
3. When the actual native USER message ID is known, await
   `attachments.commitSend(prepared.token, user_message_id)`. Do not use the
   assistant stream ID. The server checks the native user message and exact refs.
   A failed binding keeps the token/draft; recover the original native message
   and retry this binding, never automatically resend a chat POST.
4. A known rejection before message acceptance (e.g. busy) calls
   `releaseSend(token,{rejected:true})`. Unknown POST outcomes retain the token.
5. History: `attachments.history(session_id,message_id)` returns Core-bound
   attachment receipts. `original(session_id,request_key)` reads authorized bytes.
   After U01 projects the native message element, await `attachments.renderHistory({session_id,message_id,element})` (or dispatch attachments:history-render). It appends native chip buttons backed by those bound receipts; clicking reads/verifies the authorized original, with no remove control for sent data. `openOriginal(session_id,request_key)` is also public. Consumers use the full existing MaterialRef, never a filename/object URL as ID.

Shared exports: `createMaterialsClient`, `assertMaterialRef`, `originalBlob`,
`materialEnvelope` in `web/shared/materials/client.js`; `createLinks` and
`signedPreview` in `links.js`. LinkHost's files and single snapshot receipts,
analysis/proposal_set_hash, per-item apply/dismiss results and cards_delivered
are preserved. The UI never repeats delivery or promotes original success to
processing success. Links expire according to actual download_expires_at.

The trusted U09 backend adds `session_id` to link create/apply/dismiss receipts.
Each snapshot control retains that receipt session alongside snapshot/hash.
`links.apply(snapshot_id, hash, session_id, proposal_ids=null)` and
`links.dismiss(snapshot_id, hash, session_id)` require the explicit original
session and recheck current authorization. Switching the active view never
changes it, including after response loss and an explicit retry. Missing or
mismatched receipt sessions fail visibly. Browser attributes grant no authority:
the backend still validates principal/profile/session, snapshot channel and hash.
Receipt details scroll inside the existing menu so full JSON remains readable
while the apply/dismiss buttons fit within the viewport.

Feed quotes consume actual `FEED[*].content_id` supplied by U06, not prototype
array indices/IDs. Message quote projection needs native `message_id` from U01.
