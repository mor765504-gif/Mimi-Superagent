# I0 attempt17: bounded same-batch author evidence repair

Fixed construction HEADs: UI `572ca83444e34f283a7fd04857d81ac4fec7fab7`,
backend `24b760a78f7d2d598f68f43a7be86d9573f0f6a6`.
U08 producer announced UI `95047f908cc439f26033eff02e380d1c0234ddf3`, backend
`9634885ea10e88a28e7ec41dc2fe0cf8408d25b3`; no accepted C0 manifest yet.
The existing attempt16 frozen consume port remains the construction interface.
U08a5 owns the concurrent normal-U07 denial repair.

## Minimum delta and ownership

Original failure: `CaptureRoundPort.captured_sources` always emits empty author
evidence, including when its own validated capture batch contains other actual
works resolved to the same authenticated native MID. Strict U08 therefore has
no author data and must produce unknown/no-follow for every event.

Change only backend `deploy/mimi_cli/ui26_bili_scoring_host.py`, affected
`tests/ui26/scoring_host/**`, and these lab `contracts/common/i0-attempt17*`.
Patcher and raw capture publisher need no change. No U08 source, Core schema,
registration, shared factory behavior, Git, STATE or control-plane writes.
Execution stays with the original worker; no recursive/native agents.
Cross-machine execution, integration, independent Luna High review and upload
belong to C0. This worker does not issue its own RC acceptance.

Build DAG: freeze this delta -> authored multi-video reproduction RED -> reader
grouping -> direct boundary checks GREEN -> report exact working-file hashes.
Acceptance DAG: actual stopped installed producer copy -> unchanged hook/full
capture -> reader -> declared scorer port -> later joint accepted U08/native
heads and actual-selected-Mimi probe with isolated fake effect transport.

## Raw capture to author_evidence contract

Raw `mimi.bili.capture.v1` and its exact records/segments/provenance stay as in
attempt16. The reader first validates the whole artifact, current owner/profile,
source/version/event IDs and authenticated `resolve_video` results under the
current source read permission. It does not use digest metadata or display names.

Within this one batch, group validated sources by positive native MID. For each
group with distinct videos, choose the lexicographically smallest canonical BVID
as the single author-analysis event. Its `author_evidence` contains the exact
untruncated transcripts of the OTHER distinct captured works, sorted by BVID.
Each evidence ref is `<other-source-event-id>:author-work:transcript`; its origin
is that other record in the SAME artifact, with that record's full text and
watch/text hashes and byte-length provenance. The existing `{ref,text}` ABI has
no extra metadata fields. Current video content stays
`<own-source-event-id>:transcript`, retaining its own grade input on EVERY event.
These separate namespaces do not reuse the other video's content ref.
Different BVID records resolving to the same native aid reject before yield;
aliases are not separately captured works for author analysis.

No same-video text is repackaged as author evidence, no cross-MID data is used,
and no historical coverage/profile metrics are claimed. Noncanonical events and
single-video authors receive `[]`. Strict U08 must retain unknown author/no-follow
for those events; supplied other-work evidence does not force a known score.
One event per MID can have author-analysis/follow-intent input in this batch.
Immutable retries preserve the exact event, order and payload: existing U08
reservation/completed/unknown semantics remain authoritative. No new ledger,
database, scheduler, retry owner, score or action policy is added.
An event already reserved with the previous empty-author payload can conflict
with the repaired content hash. Preserve that existing fence and its evidence;
never clear/rekey/retry it to force analysis. This is not a historical backfill.

## Direct verification and rollback

Use at least two distinct canonical videos with one authenticated MID and one
unrelated author, with unique full-text tails. Actual installed private producer
copy, hook, complete capture and BiliAPI parser execute; search/watch/metadata and
U08 scorer/job/native host ports are authored fixtures. Verify canonical selection,
exact texts/refs/provenance, each video's content, no duplicate author evidence,
stable immutable retry, and unchanged human digest/source/capture IDs. Refuse
missing/mismatched/revoked/oversize inputs before yielding any partial batch.
No new metadata reads beyond existing authenticated resolve_video calls.

Actual Mimi inference, actual U08/native integration and effects are NOT_RUN
pending C0's jointly accepted heads. Never catch U08's denial as fake success or
add grants. Account binding and thresholds remain later setup, with no questions
or defaults introduced here. Preserve original attempt16 reports/failures.

Rollback is a scoped revert of this reader grouping and fixture delta; preserve
all raw captures, completed/unknown Core effects, IDs and earlier evidence.
STOP_REQUESTED is checked at work boundaries and before final reporting.
