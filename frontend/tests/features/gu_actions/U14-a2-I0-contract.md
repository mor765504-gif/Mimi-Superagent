# U14 attempt 2 — exact C0/I0 collection contract

This is an original-owner repair candidate. C0 owns publication, the independent
gpt-6-luna High check and final candidate acceptance. No STATE or acceptance
milestone is changed by this delivery.

Collect only the two-line product delta in
[`evidence/attempt2/feature.delta.patch`](evidence/attempt2/feature.delta.patch),
plus the U14-owned tests/reports. The producer is
`web/features/gu_actions/feature.js`, SHA-256
`f0622e7c3d621f03b87c3d8c39c32919a807f1b3956705c2cb45f2069ac62ead`.
Its previous bytes are retained at `evidence/attempt2/feature.before.js`, hash
`2da7d3ce1a6641eee35d0df31edb69d5b6a7a8ab1a56e658fcad0ab0f1db9058`.

The explicit consumer is current U13a4 `web/features/gu_renderer/feature.js`,
SHA-256 `8b8942f67c602e55720b4b545c79477888d6576262e9f2c8042ae812f19fa97e`.
Its shared renderer/state/parser/catalog bytes and exact original queue probe
are frozen under `evidence/attempt2/inputs/`; `inputs.json` maps original paths
to hashes. These are test inputs only. Do not install their copies as new U14
product code. U13's original contract and historical `[0,0]` FAIL are retained
there verbatim.

## Runtime and backend contract

- Retain the existing runtime mount order U01 → U13 → U14. U13a4 exports the
  `genui:restore` runtime action; the runtime registers it automatically. Separate
  per-feature contexts retain the same root, dispatch table and projection.
- U14 keeps PUT `/api/features/gu_renderer/state` and its unchanged body:
  `session_id`, `message_id`, `block_id`, `name`, `value`, `expected_version`.
  Each captured control value uses the latest acknowledged projected revision.
- After a successful PUT, require `saved.record`, then await
  `ctx.dispatch('genui:restore', saved.record)` before returning **the original
  `saved` result** and releasing the per-block queue. Dispatch rejection must
  reject the control, downstream queued control and already waiting Button.
  Keep existing `pending.finally` cleanup. Do not also emit `genui:restore`.
- U13 treats the supplied record as a locator. Retain authenticated
  GET `/api/features/gu_renderer/blocks?session_id=...&message_id=...`, backed by
  `CoreBlockRepository.get` with native membership verification. Preserve its
  denial/error semantics, canonical ID/run checks, terminal/verifier gates,
  inert failed/invalid/unverified output and rejection after unmount.
- Keep U14's existing Button queue wait, turn/copy/dedup/controller, U13 App
  morph/iframe isolation, and U01 as sole ordinary sender/history/SSE owner.
  This repair introduces no sender, transport, Core state, migration, middleware
  or backend product change. Existing I0/Core wiring remains I0-owned.
- A PUT may commit before readback fails. Preserve that Core state and action
  ledger. There is no automatic retry or invented local success. A later
  explicit canonical read can reconcile before a new input, as tested.

## C0 head request and remaining gates

The assigned refs are lab `00ab13cc10e0356843aeddd85084eb711bc874a5` and backend
`102588b0128bf66920cc7c40c865e1ebb7b3ac71`, supplied by C0/user, not queried here.
Existing PR: <https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/18>.

C0 should collect this owner's delta into that PR, pair it with the exact U13a4
consumer above, and publish the resulting **joint lab head** and **backend head**
in its next explicit candidate manifest. Confirm both working-file hashes and
the installed verifier/GET/runtime contracts. This repair does not request a
new backend source change or migration. Worker evidence used U13's retained
wave7 native source snapshot, recorded by every source hash in
`evidence/attempt2/native-inputs.json`; it does not certify the supplied backend
ref or whatever is currently in I0's worktree.

C0 must schedule the focused independent `gpt-6-luna` High review of the joint
U13/U14 delta and fixed evidence. Required final candidate observations are two
queued controls using revisions 0 then 1, canonical final revision 2, immediate
Button carrying revision 2 with one ordinary next turn, unchanged App node and
browsing context, and the original native/history assertions. Preserve the
canonical/verifier/inert-output/actionKind checks. The final real model leaf and
any required authorized channel receiver evidence remain C0 gates; the local
synthetic model leaf cannot satisfy them.

Reproduction commands and actual exits are in [U14-a2.md](U14-a2.md). C0 runs
cross-machine work; no SSH is required from this package. On a different host,
provide its equivalent hash-bound native source through
`UI26_U13_NATIVE_SNAPSHOT` and an isolated runtime via `UI26_PYTHON`, set
`UI26_U14_AWAIT_OUT` to a new evidence directory, then run
`run-native-await.py prepare`, `original` and `queue`. Existing evidence is never
overwritten. Never relabel the
existing Mac/local-model evidence as the new candidate's result.

Rollback is a scoped revert of `feature.delta.patch`, restoring the previous
producer behavior. Preserve all prior reports/failures, Core/native state and
action claims. Do not clear databases or action receipts to force retries.
