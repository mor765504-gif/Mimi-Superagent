# U13 a4 — exact C0 integration contract

The original wave7 full-native browser regression is fixed in U13 alone. The
unaltered ten browser assertions now pass with the real imported native
Session/AIAgent persistence path, real Core state PUT, actual mounted U01/U13/U14,
normal Button next turn and history refresh. The external model HTTP leaf remains
synthetic. This is a repair candidate, not final acceptance.

## Existing I0 wiring to retain

- Mount U13 before U14 through the existing runtime. No shared registry change is
  needed: runtime automatically registers the U13 action exported by its feature.
- Retain authenticated `GET /api/features/gu_renderer/blocks?session_id=...&message_id=...`
  returning `{record}` from `CoreBlockRepository.get` with the installed native
  membership verifier. Preserve its existing denial/error semantics.
- Core readback includes the same `session_id`, canonical string-compatible
  `message_id`, `run_id`, native identity, content, blocks/state/revision and
  terminal/failure metadata. Browser payloads cannot supply their authority.
- Keep U01 as sole sender/session/SSE owner, and existing trusted backend
  `observe` binding. No new transport, backend write, schema or migration.

## Bounded U14 producer request for C0 routing

The asynchronous readback must be included in U14's existing per-block queue.
Its original `ctx.emit` does not await listener promises; its runtime event bus
explicitly discards them. The focused actual-U14 mount probe records consecutive
PUTs with `expected_version` `[0,0]` while readback is delayed. This is a **FAIL
compatibility finding**, even though the probe test succeeds in exposing it.
The HTTP boundary of that queue probe is scripted; it is not a live Core test.

U13 now exports the awaitable runtime action `genui:restore`. It re-reads and
restores the canonical Core record, resolving after projection, and rejects on
read/membership/identity/unmount errors. It has the same trust checks as the
legacy event consumer. No caller-supplied provenance flag is accepted.

Route this exact two-line edit to the U14 owner in
`web/features/gu_actions/feature.js`, inside `control` only:

```diff
-expected_version:b.state_revision}}).then(saved=>{
+expected_version:b.state_revision}}).then(async saved=>{
  if(!saved.record)throw new Error('Core 未返回控件状态记录');
- ctx.emit('genui:restore',saved.record);return saved;
+ await ctx.dispatch('genui:restore',saved.record);return saved;
```

The first diff line denotes the tail of the existing PUT call, not a new PUT.
Keep its route, body, queue key, error propagation and `pending.finally` cleanup
unchanged. Do not emit a second restore event afterward. Keep the existing queue
wait in `gu-btn`; now it also waits for canonical reconciliation. U13's legacy
event listener remains for compatibility and securely re-reads, but does not
make the old fire-and-forget U14 queue synchronized.

No U14 or I0 source was edited by this worker. C0 should collect the U13 module
and this exact producer request together. Required next checks after the owner
edit: delayed real Core readback with two queued control values (versions 0 then
1, final revision 2), immediately queued Button using revision 2, one next turn,
same App node/context, and the original native-browser assertion set/history.
Retain Core error propagation; never mark failed reconciliation as a completed
control queue.

## Acceptance and rollback

C0 must schedule the focused independent `gpt-6-luna` High review; this worker
did not recursively dispatch a reviewer. Review the bounded feature delta, the
unchanged actionKind/canonical-ID guards, the readback failure/identity/unmount
boundaries, the producer await request and the retained original browser gates.
C0 then selects an explicit next-wave manifest and final real candidate/model
leaf. I0 wave7 drift is recorded in `evidence/attempt4/producer-drift.json`; the
test consumed only its earlier frozen byte snapshot, not those later files.

Rollback is a scoped source revert of
`evidence/attempt4/feature.delta.patch`, retaining a2/a3 trust/action guards, all
Core/native rows and all failure evidence. No data, service, credential or
production rollback is involved. No STATE or acceptance milestone was edited.
