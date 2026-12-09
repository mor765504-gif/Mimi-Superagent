# I0 attempt11 — isolated native role/group evidence entry

Construction and local bounded verification are ready for C0 collection.
**Real selected-provider/VPS role/group execution and independent Luna
acceptance are NOT_RUN here. RC is not self-accepted.** No worker commit,
publication, remote/main Git change, SSH or external provider request occurred.

Fixed start: UI `b6b28fc35e035b56656332f2ba93baf89ccf1b31`, backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`, native
`c07501ec411b5364e5b12b7258c25a6a4c758545` with the retained approved patch
composition. Working executable SHA256s, complete commands/exits/log hashes,
environment and exact observed synthetic native IDs are in
[i0-attempt11-verification.json](i0-attempt11-verification.json).
Execution used macOS 3.11 runtime and loopback model HTTP only, not Linux/VPS
or an actual provider. Registry, identities, role availability declarations and
test text are explicitly synthetic; backend implementations/persistence and
native model caller are real. The U15 projection retains runtime availability
`unknown`; test declarations do not establish production seat availability.

## Actual behavior

`--isolated-test-roles` creates only an isolated test registry under the fresh
launcher state directory. Its two enabled stable seats both bind to the exact
already selected model. A third explicitly unsupported model declaration is
unavailable and denied. The actual U15 RegistryReader reads this trusted file;
U01 adds host role bindings and uses its existing ControlDispatch,
P1EffectAdapter, executor-scoped ControlClient, real AF_UNIX ControlService,
Authority and P1 Store. No target send bypasses admission. P1's actual
enforcement remains ADVISORY. Ordinary owned native sessions still work.

The shared factory exposes its current native/Core identity resolver for native
callbacks. The model-only approval bridge now consumes it, retaining revocable
group/side scope instead of only ordinary SessionDB ownership. The model factory
rejects requests for a different model/provider before creating an agent.

The actual browser journey exposed another I0 root binding gap: the startup
`ctx.auth` snapshot stayed frozen after successful native/Core session changes.
U09's existing `chat:session` subscriber then rejected the newly authorized
session and stopped U01 binding. The I0 runtime now refreshes only from actual
`/api/context` after the specific session/group mutations, before returning to
consumers. Each new snapshot is immutable and visible through getters on both
base and mounted feature contexts. No response ID, display name or test script
adds permission. Refresh failure clears local grants and propagates the error.
All server-side current authorization checks remain in use.

The bounded API entry makes four model turns and verifies:

- Ordinary native create/send and one target resolving exact seat/model, native
  confirmed model lock, `SUCCEEDED` P1 operation and native run/message history.
- Current seat permission revocation, unsupported role/model, unknown seat,
  mismatched group/session, omitted group binding, non-member and stale version.
  Rejected requests leave actual native-agent, P1-operation and leaf-call counts
  unchanged. The unsupported factory-model check creates no agent/model call.
- Two actual groups with stable member IDs; one valid targeted group send;
  update/removal and rejection of the old member before admission.
- Actual full-history native fork and ordinary side-chat send, exact saved IDs,
  native rename/delete, group/side history scope, and denial of the exact saved
  message's renderer/App record after deletion.
- Quiescent reopening of the same Core Store and native SessionDB, preserving
  the surviving group and targeted history while retaining deleted mappings
  and revoked group/side access. No live recovery owner is reconstructed.

The external-only browser entry makes two model turns through actual mounted
U01 actions/sender, drives existing U02 actions and reads U15. It exercises the
actual mention menu, role/group native identities, member removal denial,
rename/fork/delete and browser reload scope. It starts Chrome only; it neither
starts nor discovers a local backend/model in external mode. It records C0's
supplied remote IDs separately, without claiming to verify them.

## Verification

| Actual command / scope | Result |
| --- | --- |
| `tools/run-ui26-model.py ... --fake-model --isolated-test-roles --self-check --role-group-check` | exit 0; final 24 checks PASS; 4 real native AIAgent turns against local HTTP leaf |
| `role_group_handle_check.py` with retained native copy and new evidence path | exit 0; non-fake credential-FD branch: 4 API + 2 browser leaf calls, 14 browser checks PASS |
| `node --test tests/integration/ui26/session-scope.test.mjs tests/integration/ui26/composition.test.mjs tests/integration/i0/runtime.test.mjs` | exit 0; 12 PASS |
| Selected `test_candidate` main/workshop constructor, `test_group_binding`, ASR current native identity rejection | exit 0; 3 PASS; no paid ASR/provider operation |
| Six changed Python files AST parse; browser module syntax; `git diff --check` | exit 0 |

Final commands and every intermediate failed command remain in the JSON
receipt. FD checks used a new random in-process test credential and a distinct
host-generated UI token. The token pipe deliberately remained open. Scans of
both fresh states, logs, browser evidence and the closed incognito profile found
neither credential nor token. All model leaf requests had empty tools and the
4096 output-token cap; native agents retained max iterations 4.

Private evidence: `.local/i0-attempt11/commands.jsonl`, `logs/`,
`fd-api-browser-final/{summary.json,api.log,browser/report.json,browser/role-group.png}`.
Final exact-path reopen report: `/tmp/ui26-i0-a11-reopen-final/model-report.json`.
Raw state/databases, profiles and logs are private verification artifacts, not
deliverable Git files. The screenshot shows the actual stable test speaker and
native completion; unrelated unavailable services still show their own state.

## Preserved failures and owner requests

1. `native-first`, exit 1: test registry configured as `fixture` on a normal
   authenticated host caused U15 `FIXTURE_FORBIDDEN`; the native approval
   resolver also omitted Core side/group grants. Both were I0 bindings and
   were repaired without owner edits. Its dependent `SEAT_CHANGED` is the same
   failed-registry precondition, not a separate owner defect.
2. `native-scope`, exit 1: the new harness reopened Core mid-journey while the
   live memory recovery wrapper was still needed by a later model turn. That
   later turn reported `native memory provider unavailable`. Reopening now
   occurs after all model work, in the quiescent persistence phase. The failed
   state and original output remain preserved; no product bypass was added.
3. `role-browser-first`, exit 1: actual `chat:new` was interrupted by U09's
   existing attachment subscriber reading the stale I0 startup auth snapshot.
   The shared runtime refresh described above fixes this root cause; no U09
   or U01 domain code changed.

**Original-owner requests: none.** Twelve directly consumed U01/U02/U15 source
files across UI/backend were checked byte-for-byte against the fixed start;
the backend worktree remains clean. No promised owner adapter was substituted.

C0-supplied a9 actual provider/API and a10 actual external browser PASS remain
their accepted scoped evidence; their full matrix was not rerun. The initial
20-second readiness failure remains historical and unchanged. Numeric Bili
policy/source and CI runner approval remain pending; they were not expanded
into this mapping task. No production, account/credential, external-channel,
paid ASR, provider/model or runner configuration was changed.

## Handoff and scoped files

Use [the C0 FD-based commands](i0-attempt11-c0.md) on the same selected runtime.
C0 owns commit/publication, actual provider/SSH execution and subsequent Luna
acceptance. The actual final external role/group mapping gate stays NOT_RUN
until those executions establish it; this local construction does not change
`RC-G1-a1.md` or any acceptance milestone.

Scoped source: `server/shared/ui26_host.py`, `web/shell/runtime.js`,
`tools/run-ui26-model.py`, `tests/integration/ui26/model_host.py`, and new
`role_candidate.py`, `role_group_journey.py`, `role_group_handle_check.py`,
`role-group-browser.mjs`, `session-scope.test.mjs` under that test directory.
Scoped reports: this file, `i0-attempt11-c0.md`, and
`i0-attempt11-verification.json`. C0's sole STATE ledger was not modified.
STOP_REQUESTED was absent at entry and during final checks.

Final `parallel_gate.py --lane ui26` exited 1 for C0 collection of the existing
U09/U14 results (`RESULT_UNCOLLECTED`). I0 remained correctly registered as
`ui26-i0-a11`; no UI26 READY_IDLE package appeared. This is a coordination
receipt, separate from the passing product checks; no other lane was changed.
