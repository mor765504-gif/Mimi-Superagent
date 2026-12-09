# I0 a14 — shared model-host generic materials

The missing shared test-host port is implemented and locally verified. Both
standalone and ASR-combined native attachment journeys retain **7 PASS / 1 FAIL**:
upload/native commit/history/original readback pass; the unchanged U09 history
projection still renders **0 of 2** controls. These runs exit **1**, not success.
U09 a7 remains its owner's concurrent repair; no acceptance or RC is claimed.

Design, interfaces, ownership and rollback were recorded before source edits in
[i0-attempt14-blueprint.md](i0-attempt14-blueprint.md). Designated machine-readable
result: [i0-attempt14-verification.json](i0-attempt14-verification.json), also
mirrored at `.local/i0-attempt14/result.json` for C0 collection.

## Exact integration and test baselines

- Start UI `51203c1b0297bcd879ade280e9bfef9931dd5758`; backend
  `9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`, both initially clean.
- Exact `.local/integration-inputs-a14.json` local merges, in order:
  U09 `33acd6c0fd57715a50c07fd30c883d5d94bec279` → merge
  `9497d05456b1761031b9df75b0a1673984ffcd8b`;
  U10 `2f34ecc95109eab25b81891fe3e74f3a385a7dc5` → merge
  `144139062b7b2b6ba3e32690b18a4998b4b69afd`;
  U12 `6957865872ed40c6b6d02f233b91aefe71aa64a6` → assembled
  `d3d4ea9614a027b372e1e76c625d0e1d7d77f31e`.
  Each merged delta was checked to contain only its owner's test paths.
  All three backend heads were already ancestors; backend was not mutated.
- Actual local tests use that assembled UI **plus the uncommitted shared source
  delta**, backend unchanged. The designated result gives each changed file's
  SHA256; runtime closure files record the actual loaded host/native/Core bytes.
  No later report file or merge is presented as the tested code baseline.
- Fetched main refs remain UI `9ae1cf96d2100e85f8e58ef78d535088d339df36` /
  backend `6c09ec925395ead87fd97c95198a6c34b3db872d`; beyond the three authorized
  local merge commits, no fetch, switch, deliverable commit, push or remote
  mutation was performed by this worker.
- Native input `.local/i0-attempt6/native-original`, operator pin
  `c07501ec411b5364e5b12b7258c25a6a4c758545`, copied into each fresh private
  `/private/tmp` tree and prepared by the existing `prepare_native_sources`.
  Loaded prepared byte hashes are evidence; no independent native Git-provenance
  recovery is claimed. Existing `/private/tmp/ui26-i0-a5-runtime/bin/python` was
  used unchanged. This proof needs no signed-source/lxml path.

## Changed paths and resulting behavior

`tests/integration/ui26/model_host.py` adds trusted `materials` configuration to
`build`. It passes the real `HermesMessageReader(native.client.open)` into the
existing `create_application` composition. Private staging/registry live under
the isolated state, and the existing CoreServiceHost Store remains authoritative.
There is one AttachmentMaterials service, no post-construction replacement.

`tools/run-ui26-model.py --generic-materials` selects text/plain + image/png.
With an ASR candidate, the host keeps its registry root, audio/wav MIME policy,
native authority and MM bindings. Existing composition installs the same recovery
registry factory/guard. A conflicting registry root is rejected. ASR factories,
credential input FD and distinct UI-token output FD interfaces are preserved;
no account path, credentials or login prerequisite is introduced. The explicit
toggle also records synthetic host observations and loaded source hashes.

`tests/integration/ui26/check_materials_a14.py` and `materials-browser.mjs`
reuse the existing U09 a6 native/browser journey through upload, send, reload and
original read. The separate signed-source branch is outside this port. The
history-control assertion is retained unchanged; the driver never invokes the
renderer. `tools/tests/native/check_asr_a13.py` accepts the generic toggle for
the existing ASR fake path and labels that run with its actual assembled head.

No U01/U09 product source, backend, schema, dependency file, STATE or production
configuration was edited. U10/U12 test-only inputs retain their existing review
scope; unchanged feature suites were not repeated.

## Observed checks

| Check | Actual result / evidence |
|---|---|
| Original missing CLI port | exit 2, `unrecognized arguments: --generic-materials`; no state created. `.local/i0-attempt14/original-missing-port.{json,log}` |
| Shared generic native journey | exit 1; 7 PASS / known U09 controls FAIL, 0/2. `.local/i0-attempt14/materials-native/` |
| Shared generic + ASR native journey | exit 1; same 7 PASS / known U09 controls FAIL. `.local/i0-attempt14/materials-with-asr/` |
| Combined ASR completed fake transport | exit 0. `.local/i0-attempt14/asr-combined/local-result.json` and `completed/` |
| Existing CLI/ASR import guards | `Ran 3 tests / OK`; `.local/i0-attempt14/asr-guards.log`. The child's exit was not separately captured in the shell sequence. |
| Affected Python parsing, browser syntax, scoped diff whitespace | PASS; audit exits 0 |

Each attachment run uses actual file inputs, two exact MaterialRefs, one actual
U01/native turn in A while opening B, two bound Core rows on native message 1,
reload/native history and authenticated byte-for-byte originals. Anonymous read
returns 401. Actual native rows are user 1 / assistant 2 in A only, one native
AIAgent with zero tools/toolsets, one loopback ModelLeaf request. Generic-only
policy is image/png + text/plain; combined policy also contains audio/wav.
Combined observation verifies the same Core Store, MM guard and ASR request
authority. Its text/image readback uses that configured service.

The separate ASR check uses the actual U10 a5 client, synthetic account/key/audio
and local fake transport. It completes and recovers without resubmit; observed
model calls, native agents and native messages are all zero. The combined guard
and native authority identity checks are true. U10 source root is the assembled
candidate itself: all four helper hashes match both exact U10 head
`2f34ecc95109eab25b81891fe3e74f3a385a7dc5` and the current owner helper bytes.
No standalone bootstrap or frozen source overlay is loaded.

Every browser-served tracked hash and loaded project source hash in the two
attachment closures was compared to the respective candidate/native copy.
Original U09 a6 evidence and product hashes captured before edits remain exact.
The first generic run used the driver before adding its optional `--fake-asr`
switch; shared host/CLI/browser bytes were identical in both attachment runs.
The final driver was executed in the combined run; no unchanged rerun was added
solely to relabel the earlier evidence.

## Exact C0 replay

From the assembled I0 root, using a **new output directory** each time:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -s tests/integration/ui26/check_materials_a14.py \
  --candidate . --backend .local/backend \
  --native-original .local/i0-attempt6/native-original \
  --output .local/i0-attempt14/FRESH-C0-materials
```

Add `--fake-asr` for the same generic text/image native history journey on the
existing ASR/MM authority. Both currently retain exit 1 for the known U09 0/2
projection failure. After C0 merges a separately reviewed exact U09 a7 head,
replay and report that new baseline separately; never relabel these failures.

The driver launches the shared `tools/run-ui26-model.py --fake-model
--generic-materials`, copies native input privately, and passes its fresh token
through an inherited pipe FD. Exact host/browser argv and preserved state paths
are in each `command.json`. This command supplies no real credentials or personal
account/library/organization bindings. Cross-machine execution is C0's task;
on another machine use C0's pinned isolated runtime and corresponding paths.
The separate signed-source proof still needs C0's staged pinned dependency
package where lxml is absent; no production dependency change is requested.

Directly affected ASR local fake replay (already executed once):

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -s tools/tests/native/check_asr_a13.py \
  --output .local/i0-attempt14/FRESH-C0-asr-combined \
  --u10-source . --native-original .local/i0-attempt6/native-original \
  --outcomes completed --generic-materials
```

Isolated state is retained at paths recorded in the designated result. Owned
ports 18265/18268/18391 are closed; STOP_REQUESTED was absent at boundaries and
final audit. The supplemental C0 manifest was not available during this work;
no unlisted owner head was merged. Independent LunaHigh review and C0 collection,
publication/cross-machine execution remain pending. No real ASR/provider/source
call, SSH, production action or outbound delivery occurred.
