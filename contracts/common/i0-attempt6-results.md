# I0 fixed repair integration wave6

The exact a6 committed inputs are locally merged, preserving ancestry. Shared
repairs are prepared in the two designated I0 worktrees. New shared files/edits
remain uncommitted for C0, as explicitly required. No push/main/remote merge,
production change, credentials/runner change or external send occurred.
CODE_INTEGRATED, RC_ACCEPTED and PRODUCTION_ACCEPTED are not claimed.

## Fixed source

- UI start `a9a8dbe807e34608bf2ecb0b0e0b674445f91aca`; local merge head
  `f5a0a7630f929402c7c2c06a9a492f33cd982e5f`.
- Backend start `f1cc82eecc333c0754b599b8982175ee9570d1f0`; local merge head
  `0533e3566fccb559f7d3dd513e9bb2b4a122b25f`.
- All 26 UI and 26 backend manifest heads are ancestors. Twelve UI and ten
  backend normal merges were needed, all conflict-free. No source-owner checkout
  or floating/dirty owner change was consumed. Input authors/ancestry remain.
- Native source is the exact public Hermes commit
  `c07501ec411b5364e5b12b7258c25a6a4c758545`, extracted into private source copies.
  U01/U05/U11 patch code is from the fixed backend candidate. All eight combined
  native source/runtime outputs compile, and reapplication is byte-identical.

Full input/source/file fingerprints, native archive/output digests, the original
red gate fingerprint and C0 STATE observations are in
[i0-attempt6-candidate.json](i0-attempt6-candidate.json). Local merge stdout stays
in `.local/i0-attempt6/merges.log`. Old a5 and failed-run evidence is preserved.

## Shared source delivered

`backend/core/assisthub_core/tools/registry.py` applies U03's exact approved
`registry-snoozed-origin-proposal.patch`. The actual Core assertion runs the real
Moodle retired producer plus mixed manual/gmail/hermes origins in every bucket.
An isolated exact pre-patch Git-object copy reproduces **13 tests, 12 PASS /
1 FAIL**, snoozed `4 != 3`, exit1. The repaired actual candidate runs the same
**13 PASS**, exit0. Manual tasks whose titles contain Moodle remain; the assertion
compares complete database dumps and proves no deletion/read side effects.

`backend/deploy/mimi_cli/ui26_host.py` now supplies:

- `prepare_native_sources(marked_copy)`: validates all U01 identity, U05 memory
  prompt and U11 terminal/waiter/executor/Runs patches before writing the isolated
  copy. No installed/native checkout is discovered or changed.
- The U13 repository's actual U25 native-history membership verifier, using the
  current trusted native transport. Canonical IDs are strings at U14 boundaries;
  wire IDs never gain membership by UI metadata.
- Actual U11 shared approval bridge installation on a supplied native API
  adapter, using the same Core authority and trusted original-run resolver.
- `NativeSessionOwnership`, bound by `server/shared/ui26_host.py` to existing
  profile-selected Hermes SessionDB objects. Normal U01 create grants native
  user_id/profile_name only after native success; each subsequent request rereads
  those facts. No browser authority or lab session database is added. Group/side
  sessions remain controlled by U02 Core mappings and revoke after deletion.
- `NativeMMHost`, binding actual U09 MaterialRegistry/U10 NativeASRExecutor to
  already provisioned MMJobStore roots and current host context/grant/provider
  ports. The material root, owner, single recovery guard and stored attempt/task
  must match. Construction does not initialize or reopen a recovery owner.

`tests/integration/ui26/native_checks.py` relocates fixed owner assertions into
the combined candidate/source copies, with unchanged domain assertions and
verifiers; it adds U14 canonical string lookup coverage. Test-only module/path
relocations and all first failing attempts remain in private evidence.
`native_host_checks.py` checks the real shared app/native stores. Existing common
tests only gain a host-construction seam and configurable failure evidence path;
the original owner red gates are unchanged.

## Observed checks and limits

Environment: macOS arm64, Python3.11.16, Node26.10.0. Exact commands, cwd, exit,
stdout hashes, environment and scope are in
[i0-attempt6-verification.json](i0-attempt6-verification.json). Raw logs/SQLite/
native sessions/browser artifacts stay private under `.local/i0-attempt6/`.

| Affected check | Result |
|---|---|
| Actual Core brief old/new assertion | 12 PASS / 1 FAIL before; 13 PASS after |
| Native U01 producer → canonical SQLite/history → U13/U25/U14 | 5 PASS; exit0 |
| Actual U01/U13/U14/U26 JS composition | 34 PASS; exit0 |
| U13 Core persistence/control + unchanged U25 verifier | 6 PASS; exit0 |
| U11 actual shared native terminal/guard/wait/effect composition | 16 PASS; exit0 |
| Normal native session ownership + shared MM root/current-authority check | 2 PASS; exit0 |
| Original shell/module + HTTP/auth/raw SSE checks | 12 + 10 PASS; exits0 |
| Actual app/Core/P5 common suite, original red owner gates retained | 10 PASS / 2 FAIL; exit1 |
| Actual desktop/iPad browser composition | 8 PASS / 1 FAIL; exit1; 0 uncaught exceptions |

Native identity checks use real native SessionDB writes, flush markers, SSE and
history functions, including rotation, user/assistant canonical IDs, persistence
failure, pending gates, U25 save/reopen and U13 control persistence. U14 reads the
same record by its string ID. Native generation is a supplied model-output leaf;
the whole AIAgent conversation/model host is not executed. Direct owner consumer
checks do not close U01a4's missing integrated server observation producer.

U11 checks execute real pinned native waiter/guard/terminal continuations and a
real owned temporary-file subprocess through the shared Core authority. They
cover one effect, cancel/replay/timeout, actual compensation, failed/unknown
receipts, native guard refusals, multiple prompts and remount history. Native
model generation, API response I/O, environment acquisition, optional plugins and
security-probe leaves are doubles. Concurrent/prepared terminal batches,
execute_code/internal approvals, other-tool effect seams, full imported model
execution and U18 compensation remain unverified; no broad tool acceptance.

MM upload, original readback, ASR prepare/association, current authorization
denial and recreation use actual Core/material/MM implementations. The exact
Core native material issuer rejects U09's browser ref with
`exact_current_original_required`: its current held-source contract requires
`source_ref={surface:school-lark,event_id:...}` and the matching native source
task/profile. U10 separately generates its own durable UI task/attempt. I0 did
not rewrite refs/tasks, seed authority grants or add a permissive signer. ASR
therefore remains **needs_authorization**, provider calls **0**. Positive native
processing with only a fake external provider remains **NOT_RUN** until the
original native issuer supplies the exact browser-source/task contract. This
negative authorization check is not a successful transcription/lifecycle claim.

## Exact next gates for C0

1. Commit/review/publish only this I0 shared delta in both candidates, retaining
   the tested merge heads and file fingerprints. Documentation/publication
   commits do not change the recorded tested baseline. I0 did not push because
   the current task explicitly assigns new shared commits/publication to C0.
2. Collect original owner repairs and issue another **explicit fixed manifest**.
   U01a4 event-observation/draft, U17a2 companion routing and U12a3 nested-button
   are still red on this a6 candidate. No owner module was repaired by I0.
   STATE now shows U12 UI `438fedc0f84931cd812143aadb43311b500d2479` (backend
   unchanged `30feeb7a471fc83171d628ca0198facc8cd2ff38`) ready; it is not consumed.
   U07's newer UI `e57db9d1c7ae414970c26ade009e134c391dd739` / backend
   `97b14a138cdee6c55a8a351946f6124a32b3eb9f` are also not consumed; STATE has
   already started its follow-on attempt. U08/U17 reports became REVIEW_READY
   without new recorded committed heads; C0 must collect exact repair heads.
   The final scheduling check reports uncollected U01/U15 results, not READY_IDLE.
   No recursive/native agent or duplicate owner was launched.
3. Native MM owner must provide the trusted current U09 browser-original source
   enrollment and stored U10 task/attempt association for the existing Core
   processing issuer. A school-lark source or random signed ID is insufficient.
   Keep the exact original material, Core authority and sole MM recovery owner.
4. U07 cross-process WeCom, U08 real producer preference, U22 terminal/tick and
   all other native/live boundaries retain their original gates. Numeric video
   score/threshold policy remains pending user clarification; neither author
   grades nor U24 votes were converted into video scores.
5. Run the newly committed wave on selected Linux with
   [stage-native.sh](../../tests/integration/vps/stage-native.sh), then dispatch
   independent **Luna High** review of the same candidate. The expanded
   [VPS README](../../tests/integration/vps/README.md) gives exact isolated native
   staging and model-only host requirements. This worker made no VPS connection,
   model/transcription call or production activation. The supplied C0 a5 Linux
   10 PASS / 2 FAIL evidence remains a5 evidence, not wave6 acceptance.

Rollback: normal scoped source revert. Preserve input ancestry, all domain rows,
MM recovery/usage data, tombstones, receipts and private failed states. Do not
bootstrap populated state, drop data or reset candidate/owner history.
