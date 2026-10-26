# I0 wave8 fixed construction handoff

The frozen a8 owner inputs are locally merged. Positive native ASR is mounted in
the shared application. U13a4 is not consumed: `.local/integration-inputs-a8b.json`
was absent at the one pre-final-browser read (UTC epoch 1792975343.91694). The a7
full-native browser's three failed control/next-turn/App assertions and all old
source/evidence remain intact. No unchanged red gate was rerun without its repair.
This candidate is not CODE_INTEGRATED, RC_ACCEPTED or PRODUCTION_ACCEPTED.

## Fixed inputs and working bytes

Starting UI: `cd29db5cb60d532191c480ef204ba85fab34e2b6`.
Starting backend: `07bc5c711e53807421b7fc5ee4dd2d7b5df1945b`.
All 52 exact committed inputs from `.local/integration-inputs-a8.json` are
ancestors of the collected heads. Eight normal local merge commits added the
U07/U10/U11/U22 repairs; no owner working tree or floating branch was consumed.

| Repository | Local merged head | Shared working-file-map SHA256 |
| --- | --- | --- |
| UI | `102059736e7f1220fe7b0e7f63d058e8c1a3585e` | `3c3fe9e7fdbe450e1a1e8cc06f77817f00b7d8f5e2266c9aad94944d04a1d00d` |
| backend | `7f91141b005846f1522e2c6875c5aa5e9b2e0d29` | `0769bbaa850e2e6972136ac59a708ee8e2ffd0849486cead886f049b90517afe` |

The hash is SHA256 of compact sorted JSON `{relative_path: file_sha256}` for
new/modified shared files, excluding the three a8 reporting artifacts to avoid
self-reference. Full exact inputs, all merge commit IDs, individual file hashes,
native patched bytes and original assertion hashes are in
[i0-attempt8-candidate.json](i0-attempt8-candidate.json). Shared source is
**uncommitted for C0's reserved scoped commit/publication**. These working hashes
remain the tested construction baseline after that later commit.

## Shared changes and actual checks

Only backend `deploy/mimi_cli/ui26_host.py` changes product composition. It creates
one `NativeASRAuthority` against the existing Core/material authority and U09
materials; connects its context/grants to the same already READY MM store/guard;
and passes `request_authority=authority.request` to ASRService. The explicit
scope verifier must already be supplied at Core construction. No live verifier
swap, owner/profile relabelling, browser-derived signing or new key file exists.
The existing default school behavior, U09 producer and `processing_authority.py`
are unchanged. Broker startup/shutdown remains an explicit host lifecycle port.

The fresh pinned native copy at `.local/i0-attempt8/native-final` contains the
exact U07a6 bridge bytes plus the existing U01/U05/U11/U22 patches. Same-UID and
exact cross-UID config modes are unchanged. No gateway/channel adapter account
connection was started. Patch composition/idempotence passed, exit 0.

The native ASR candidate/test files are under `tests/integration/ui26/`:
`asr_candidate.py`, `native_asr_checks.py`, `asr-browser-check.mjs`. The real
APIServerAdapter/AIAgent/SessionDB host now accepts that candidate's same SessionDB
and preconstructed verifier via the explicit `--fake-asr` test option. It retains
empty tools/MCP/fallbacks and enforces 4096 output tokens / 4 iterations. The
synthetic test signing key lives only in memory. Only provider I/O is fake;
Core/MM/signatures/private broker/original reads/durable jobs are real.

| Actual command (use scrubbed environment and explicit native root) | Exit / observation |
| --- | --- |
| `$PYTHON tests/integration/ui26/native_asr_checks.py -v` | 0; 4 PASS |
| `$PYTHON -m unittest discover -s tests/integration/ui26 -p 'test_*.py' -v` | 0; 14 PASS without a native environment requirement |
| `$PYTHON tests/integration/ui26/native_host_checks.py -v` | 0; 2 PASS, including unchanged school issuer denial |
| `$PYTHON -m unittest discover -s tests/integration/ui26 -p native_producers.py -k patch_orders -v` | 0; 1 PASS |
| `$PYTHON tools/run-ui26-model.py --python $PYTHON --backend .local/backend --native $NATIVE --state-root /tmp/ui26-model-asr-a8 --fake-model --fake-asr --self-check` | 0; three actual AIAgent turns, local model leaf |
| `$PYTHON tests/integration/ui26/credential_handle_check.py` | 0; inherited FD branch, three AIAgent turns, bounded output, no secret in argv/log/files |
| `node tests/integration/ui26/asr-browser-check.mjs` | 0; 9 PASS, zero uncaught exceptions, one provider dispatch, zero native messages |
| `bash -n tests/integration/vps/run-collected.sh tests/integration/vps/stage-native.sh` | 0; argument-free collected runner exits 64 as intended |
| UI/backend `git diff --check` and preserved-byte comparisons | 0 / PASS |

ASR checks verify two distinct original MaterialRefs/task/attempts; separate
upload/prepare versus explicit submit; no automatic resume consent; no duplicate
provider dispatch after refresh, recovery fence or Core/SessionDB recreation;
current native owner/profile, missing signer, revoked source and revoked mapping
at provider return deny release. The actual browser uses U01's real draft
capture/insertion: a delayed completion cannot enter another current session,
the original draft gets one insertion, and refresh/resume never duplicates it or
sends chat. This uses synthetic 10ms WAV audio, not human microphone/speech or a
real ASR provider claim.

Exact command argv/exits/stdout hashes, including retained failures, are in
[i0-attempt8-verification.json](i0-attempt8-verification.json) and the private
`.local/i0-attempt8/commands.jsonl` / `logs/`. Initial archive-layout/runtime
errors, owner-fixture duplicate-schema errors and browser test-expression escape
errors were harness failures, preserved before correction. The native tests are
an explicit entry point so ordinary common tests do not acquire native imports.

## Four existing acceptance groups

1. Chat/roles/groups/GenUI/history: original source/identity evidence retained;
   the combined native API/local-model journey passes. Full native-browser RC
   remains red from a7 until an explicit committed U13a4 supplemental input is
   supplied, merged with a disjoint-write check and the **unchanged** gate rerun.
2. Today/tasks/goals/Feed/memory: existing source/scope acceptance remains at its
   original SHA; current common application checks and U05 native cross-session
   memory path pass. This does not replace independent four-group RC.
3. Attachments/ASR/connections/notifications/routines: new positive mounted native
   ASR/browser proof above. C0's fixed Linux U07 three-child/SO_PEERCRED proof
   (16 denied/forged, exactly one connect/disconnect), U22 unique timer/artifact/
   Core result/reopen/cleanup, U11 three timing cases on Python 3.12.14 and
   corrected brief package command remain their **original** receipts/baselines.
   Those are supplied C0 results, not rerun or relabelled on this working hash.
   Native adapter fixture is not a real account connection; recipient delivery
   and real external provider effects stay pending.
4. Workshop/formal/actual org: existing successful CandidateRun/U19/U20 CAS and
   readback/U21 correction/source/routine evidence retained, with current common
   paths passing. No repeated workshop gate for unrelated ASR/document changes.

Independent Luna High acceptance, same-candidate four-group RC and required CI
remain C0-owned and unperformed here. Real external model/provider turns, actual
recipient effects, Bili numeric video/author policy and a real rating producer
remain pending; numeric values were not fabricated. All C0 STATE milestones were
observed false; STATE was not edited. No updated base was supplied, and no
floating main fetch/merge occurred.

## Portable Linux invocation for this collected candidate

C0 commits/publishes the scoped shared UI/backend files, retaining the working
hashes above, then uses those **exact new commit IDs** below. `$NATIVE_SOURCE`
is an explicit local Git source containing the pinned object; `$PYTHON` is an
existing supported runtime and `$CHROME` an existing Chrome/Chromium executable.
No install, SSH, service change, credential file or unchanged Linux-gate rerun is
performed by staging. Node with built-in WebSocket is required (tested Node 26).

```sh
UI26_STAGE_ONLY=1 bash tests/integration/vps/stage-native.sh \
  "$LAB_SOURCE" "$C0_FIXED_UI_SHA" "$BACKEND_SOURCE" "$C0_FIXED_BACKEND_SHA" \
  "$NATIVE_SOURCE" c07501ec411b5364e5b12b7258c25a6a4c758545 \
  /tmp/ui26-a8-collected "$PYTHON"
bash /tmp/ui26-a8-collected/lab/tests/integration/vps/run-collected.sh \
  /tmp/ui26-a8-collected "$PYTHON" "$CHROME"
```

The runner executes the new ASR path, inherited-FD local model leaf, ASR browser
and original full-native browser gate; it preserves every exit/log separately and
returns nonzero for any red gate. Without U13a4 the original browser is expected
to remain red. Use a fresh stage/output path each time.

For C0's later authorized real model-only turns, use its already verified exact
provider/base metadata and already inherited readable FD; this command was
**not executed by I0**. The launcher permits no browser model choice or key file.
ASR continues to use the explicit fake provider leaf in this synthetic candidate.

```sh
cd /tmp/ui26-a8-collected/lab
env -i PATH="$PATH" LANG=C.UTF-8 "$PYTHON" -s tools/run-ui26-model.py \
  --python "$PYTHON" --backend ../backend --native ../native-patched \
  --state-root /tmp/ui26-a8-real-model-new \
  --model deepseek-flash --provider "$C0_VERIFIED_PROVIDER" \
  --base-url "$C0_VERIFIED_BASE_URL" --context-length 1048576 \
  --credential-fd "$C0_CREDENTIAL_FD" --fake-asr --self-check
```

C0 still must collect the actual committed U13a4 supplemental head. No branch
lookup is approval. Before any supplemental merge compare its exact diff paths
against uncommitted shared writes; stop on overlap/conflict and preserve all
edits. Normal local merge only, followed by unchanged full-native browser gate.
No second I0 writer, recursive delegation, native agents, remote/main merge,
provider request, production/service/account/runner/credential change occurred.
Rollback is a scoped normal revert preserving original bytes, jobs, attempts,
revocations, receipts and failed evidence. C0 owns publication and final review.
