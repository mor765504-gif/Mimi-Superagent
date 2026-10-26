# I0 attempt16 — shared capture leaf implemented; local 11/11 PASS

Exact installed round copy → pre-cleanup full capture artifact → strict reader
→ authenticated native IDs → declared U08 `consume` port runs once through the
shared job entry. Current Core/U07/BiliAPI implementations run against authored
local process/HTTP ports. **U08 analysis/scorer/job are declared-port fakes in
this check; actual U08/native job integration is NOT_RUN.** No self-RC claim.

[Early contract, DAG, ownership and rollback](i0-attempt16-contract.md).
[Verification](i0-attempt16-verification.json). Designated C0 output:
`.local/i0-attempt16/result.json` (identical verification bytes).

## Implemented shared interfaces

Backend paths, relative to `.local/backend/`:

| Path | Result |
|---|---|
| `deploy/mimi_cli/patch_bili_round_scoring.py` | Narrow idempotent patcher for explicit stopped isolated source copy; entire exact round/storage preflight; partial/unknown fail before write; original file mode retained. |
| `deploy/mimi_cli/ui26_bili_scoring_host.py` | Opt-in publisher, paired `CaptureRoundPort.runner` / `.captured_sources(digest)`, `build_scoring_job`, existing-job `run_scoring_job` entry. |
| `deploy/mimi_cli/ui26_host.py` | Only existing `bili_job_factory` gains optional `scoring_setup`; absent setup retains previous kwargs. |
| `tests/ui26/scoring_host/**` | Bounded checks, authored MCP/watch/process/HTTP fixtures and exact C0 host call example. |

The runner supplies `UI26_BILI_CAPTURE_CONTEXT` to the actual patched round.
Immediately before the original `scratch.cleanup()`, the hook publishes
`capture-v1.json` into the existing host-selected private job/attempt directory.
Original human digest, search/watch/seen/cursor ownership and cleanup remain.
No opt-in means original round behavior. No new timer or retry/controller owner.

Versioned file contract and limits are in the early contract. Files are 0600,
directory must already be private/owned. Full segment text and exact original
space-joined transcript are retained without truncation, together with raw watch
SHA256/byte length and text SHA256. Original raw watch bytes are explicitly
**not retained**; URL/cookie/header metadata never enters the artifact. The
existing installed `storage.atomic_json` primitive performs private publication.
Limits reject missing/invalid/oversize capture via a category-only rejection
artifact, preserving the human digest; reader never treats it as gradeable data.
Conflicting retries fail without replacing the prior artifact or changing IDs.

Event identity is deterministic from the REQUIRED existing job ID, capture
attempt ID and native BVID. Reader validates complete artifact context/source
IDs, schema, evidence text/hash/segments and current owner/profile. It reads no
digest content and scans no filesystem. Native aid/MID come only from the actual
`BiliAPI.resolve_video` under current U07 read permission. Bound BiliAPI must be
the same object installed on that U07 account/scope by `bind_connection_sources`.
No author history is manufactured: `author_evidence=[]`.

The opt-in factory constructs concrete U08
`HermesRatingAnalysis.from_api_host(api_host, session_id=..., gateway_session_key=...,
session_model=current_native_row_model, confirmed_runtime_lock=current_host_lock)`
and `MimiBiliScoring(current_preferences, current_api, scoped_analysis, ...)`.
Profile home, current native session owner/profile/key/model and allowed session
are required and checked in the native profile scope. Existing host execution
guard remains authoritative; immediately after its admission/wait the shared
invocation fence rechecks current Core preference and U07 read permission.
Threshold, author threshold and folder are explicit setup inputs, all None in
these checks. Native empty tools/parser/0–10 scale/effects/dedupe/uncertainty stay
U08-owned. No second scorer, schema, store or migration is introduced.

`run_scoring_job` calls the existing U08 `bili_job.main(**factory_kwargs)`;
factory kwargs include the paired runner, scorer and `captured_sources` port.
This is a connected job binding, not an exported standalone terminal callback.
Read-only AST inspection confirmed U08's current actual method signatures; that
working source has **not** been merged or accepted by this worker. The current
I0 job still lacks scoring kwargs until C0's normal U08 integration.

## Actual verification

Fixed baseline: UI `1e9e47f43be13a103df52e544c2fa810c91683f7`, backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146` plus exact working-file SHA256s in
verification. Neither HEAD changed. Private producer references remain exact:

* round: `cbc1136bc8dc6d3bfe0975d0fe85ba8c098fd9a8e8ed1bc2cf8d36e9abc9cf01`
* storage: `cd06f8643335516f2c633f8fe80a048de4b98ebf57cc590cada7ed03f641f4fc`

From I0, final command, exit **0**, **11 tests PASS**:

```sh
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python \
  .local/backend/tests/ui26/scoring_host/check.py \
  --private-source .local/capture-producer-ref \
  --output .local/i0-attempt16/final-verified
```

Log: `.local/i0-attempt16/final-verified.log`; machine results and synthetic
artifact: `.local/i0-attempt16/final-verified/{checks.json,synthetic-capture/}`.
The actual private source copy executes its own `Sess` JSONRPC/search/watch
subprocesses and original digest/seen/cleanup, with only authored endpoints and
paths supplied. The full transcript extends beyond the 1200-character digest;
its exact tail survives after verified scratch cleanup and does not appear on
stdout. SHA/length matches the original authored watch bytes. Reader succeeds
even after the digest is removed and yields canonical BVID/aid/MID.

Checks also cover exact patch preflight/idempotence/no-write failures, actual
serialized byte bounds, no-opt-in parity/seen behavior, missing/oversize capture,
changed/missing owner/profile/event/source/native IDs, revocation during metadata
lookup, immutable same-attempt retries, private directory/file modes, current
Core preference disable and U07 permission denial preventing the native port,
and current native home/session owner/profile/key/model mismatches. Shared
entry reaches the declared scorer exactly once before the declared job report;
actual U08 job ordering execution remains NOT_RUN. No real model/action call.
No listening ports are opened, so there is no U08 local fixture port collision.

Existing affected factory regression also PASS: command
`PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python tests/integration/ui26/test_source_factory.py`,
exit **0**, **1 test**; `.local/i0-attempt16/existing-source-factory.log`.
This checks the unchanged no-scoring-setup factory and existing U07 capability /
grant separation through the normal shared implementation.

Python AST/syntax, actual U08/native method signature inspection and scoped Git
whitespace checks PASS. One scoped full source review completed; its encoded
artifact-size finding was fixed and included in the final passing run. Initial
new test-harness errors (wrong Store name, a brace, nonexistent fixture column)
were corrected without changing owner assertions or prior proof/state files.
Earlier attempt16 check outputs are preserved under the same private directory.

## C0 / U08 next gates

1. **Owner integration issue:** current actual U07 raises typed 403
   `source_permission_denied` for read-only collect/follow; current U08 grant
   propagates it before the threshold-None branch. A rating may persist before
   that denied-action check aborts the final job report. Bounded actual U07
   reproduction is included in the passing deny test, not relabeled as a
   successful native job. U08 owns the exact no-action receipt handling; I0
   changes no U08 file and neither catches it as success nor grants a write.
2. C0 supplies accepted U08 source manifest and integrates normally. Actual U08
   parser/reservation/replay/effects and native empty-tool implementation are
   **NOT_RUN here**. No owner source merge was performed.
3. C0 uses the documented existing-job host entry under the actual selected
   Mimi/profile/session, synthetic capture and fake Bili effect opener. Native
   inference, any provider call and actual Bili effects are **NOT_RUN here**.
   The shared leaf introduces no credential input or new tool-less attestation.
4. C0 performs independent Luna review and normal I0 integration/publication.
   No Git mutation/commit/push/merge, production patch, STATE edit, SSH or real
   outbound was performed. No GitHub delivery is claimed for this worker output.

Attachment joint source and final VPS ten-check proof were not rerun or changed.
All prior artifacts/states remain. STOP_REQUESTED absent at final audit.
Rollback disables/removes the opt-in shared wiring and restores only the stopped
isolated source copy, retaining captures, Core effects and all prior evidence.
