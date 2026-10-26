# U01 bounded materials-envelope presentation repair

U01 fallback implementation is ready for scoped owner review. **Required normal
reload presentation remains FAIL.** Sending now displays the exact human prefix
plus two original chips; reload promotes that user row into a U13 record and
still displays JSON. This is not self acceptance, RC acceptance or completion.

Only product changes:

- `web/features/target_role/feature.js`: invoke presentation after existing
  `chat:projection`, only for fallback spans; check current view, binding,
  native session/message/content and disposal before asynchronous writes.
- `web/features/target_role/material-presentation.js`: compare the exact native
  generated suffix against U09 canonical bound receipts, then slice once.
  No user-text parser or regex stripping. All prior user text/fences remain.

Blueprint was written before product edits:
[material-presentation-blueprint.md](material-presentation-blueprint.md).

## Exact interface and writer

Reuse existing public
`attachments:history-render({session_id,message_id,element})`, after U09's own
`chat:projection` subscriber performs phase invalidation. It returns U09's
identity-validated bound receipt and reuses its canonical-key request. Errors
use existing `getAttachments(ctx).historyError(error)`, sharing error deduplication.
No U09 event, contract, domain writer or subscription change is needed.

The **actual** frozen native writer is
`server/features/target_role/feature.py:161`: two LF, opening mimi-materials
fence/LF, `json.dumps(refs, ensure_ascii=False)`, LF/closing fence. Its comma/colon
spaces differ from the compact browser-side `materialEnvelope()` helper.
The U01 comparator serializes only receipt-provided values in this wire format;
it never parses user content or writes native/model content. Core history sorts
by request key, so whole serialized refs are ordered by their positions within
the possible trailing suffix, followed by an exact comparison of the entire
suffix. Missing/changed/extra refs, different identities, non-bound receipts,
nontrailing text, different formatting and fake markers preserve full text.
Only the last generated suffix is removed; an identical earlier manual fence
remains. Other encodings conservatively remain visible.

The asynchronous completion also requires the current generation, connected
original node/span, original parent, unchanged text, exact node session/message/
presentation datasets, current native source content and absence of U13 record.
Empty receipts are not cached by U01. U09 retains request/phase/commit invalidation,
coalescing, chip generation and cleanup. Current errors are visible once; late
errors from an old session do not toast into a new one.

## Sources and candidate hashes

Own UI HEAD remains `2c34c86b2aab81b7f75ff54fbabf2b443be63514`; own backend HEAD
remains `679dad33c6dbf9c481f721aef30203584ab2e34f`. No Git mutation occurred.

Runtime source is exclusively `.local/rc-a14-u09a7` plus its adjacent C0 manifest:
UI `18351e92c0be9fa5a3f0070718f1f1e9f405eb02`, backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`, declared U09 product leaf
`5da9f8193beb5ef4adc8dd4457633509912e9f52`. It is explicitly a **provisional
composition**, not an unchanged I0 SHA. No mutable `../I0` application/backend
source was used. The allowed `../I0/.local/i0-attempt6/native-original` was read
and copied; the unchanged a6 host prepares only that private copy. Native pin
`c07501ec411b5364e5b12b7258c25a6a4c758545` is operator supplied; no independent
native Git reconstruction is claimed.

Final working candidate: `.local/u01-material-final-v2`.
[Full inventory](evidence/material-presentation/candidate-final-v2.json) verifies
4,439 file/symlink entries, exactly the two declared U01 leaves, and unchanged
4,438-entry frozen input including backend and U09 leaf.

| SHA256 | Value |
|---|---|
| Input inventory (canonical compact sorted JSON map) | `dca2c09b201eb41c5028ec5d842924484ce4d2a929bc51b5f435759a6df829c6` |
| Working inventory (same encoding) | `5b1ac2e9ffd2a31472f3d77c0e4411ce4627a9ed8b8147c26e4c297863fe2efa` |
| Existing U01 feature before (also own HEAD) | `c135410a18c5e6242ec799fed6598fdf656e575b1115e4fe175c7c0170a0dd86` |
| Existing U01 feature after | `e2fe3fc46ec5031dfc0a24e9339160ae352a502c7803e67a922a882bd8de667a` |
| New presentation helper | `2418999f8312fb68f5215b005eef74db3868995112347c62f4aa7e7f4de43d16` |
| Scoped product patch | `cee613beeae885b3a0dcb96f530ef3a6c8b5a4c4bb3b93a6286d9ecc068230b0` |

[Audit](evidence/material-presentation/audit.json) also records final harness and
read-only U09 input hashes. Browser-served hashes match the final candidate.
[Loaded Python source hashes](evidence/material-presentation/final-v2/runtime-sources.json)
record actual backend/native/UI modules. No route/native monkeypatch, test
renderer, backend edit, second transport/message authority or model-prompt edit.

## Actual commands and results

All commands ran from the original U01 worktree. No full suite was run.

| Command | Exit and observed result |
|---|---|
| `python3 tests/features/target_role/material-presentation-prepare.py red` | 0; fresh frozen copy, zero product delta |
| Runner below with candidate `red`, output `red` | browser 1 / host 0; inherited 13 PASS, added send/reload assertions both FAIL |
| `python3 tests/features/target_role/material-presentation-prepare.py green-v1` then runner with `green-v1` | prepare 0; browser 1 / host 0; send fixed, U13 reload ownership found |
| `python3 tests/features/target_role/material-presentation-prepare.py final-v2` | 0; only two U01 product deltas |
| Runner below, final-v2 | browser **1**, host **0**; inherited **13 PASS**, U01 send PASS, U01 reload **FAIL** |
| `node --test tests/features/target_role/material-presentation.test.mjs` | **0**; 7 focused checks PASS against final-v2 U01 helper and real frozen U09 runtime/controller; small DOM fixtures used only for async boundary tests |
| `node --test tests/features/target_role/chat.test.mjs tests/features/target_role/drafts.test.mjs` | **1**; 9 PASS / 1 FAIL because standalone U13 peer lacks U14 module; [failure](evidence/material-presentation/initial-consumer-failure.json) |
| `node --loader ./tests/features/target_role/material-consumer-loader.mjs --test tests/features/target_role/chat.test.mjs tests/features/target_role/drafts.test.mjs` | **0**, 10 PASS; same assertions, real frozen composed U13/U14 modules; [log](evidence/material-presentation/existing-affected.log) |
| `node --loader ./tests/features/target_role/material-consumer-loader.mjs --test ../U09/tests/features/attachments/a7_projection.test.mjs` | **0**, 7 unchanged U09 checks PASS; frozen module resolution; [log](evidence/material-presentation/u09-existing-projection.log) |
| `python3 tests/features/target_role/material-presentation-audit.py` | **0**; scope/source/evidence audit PASS; required reload FAIL explicitly retained |
| `node --check` for U01 feature, helper and browser driver; `git diff --check` | each **0**; [exact receipts](evidence/material-presentation/checks.json) |

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -s \
  tests/features/target_role/material-presentation-run.py \
  --candidate .local/u01-material-final-v2 \
  --backend .local/u01-material-final-v2/.local/backend \
  --native-original ../I0/.local/i0-attempt6/native-original \
  --fake-model --dependency-root /private/tmp/u09-a6-offline-deps \
  --output tests/features/target_role/evidence/material-presentation/final-v2
```

Replay requires a **new output directory**. Final exact host/browser argv, exits
and retained state directory are in [command.json](evidence/material-presentation/final-v2/command.json).
Runner and browser are U01-owned adaptations of a7; every original 13 assertion
statement is unchanged, mechanically audited. Browser additions are observations
and U01 assertions only. a6 host and original U09 scripts remain read-only inputs.

## Observed behavior and remaining handoff

[Browser report](evidence/material-presentation/final-v2/browser-report.json) and
[native observation](evidence/material-presentation/final-v2/native-observation.json)
show actual file-input selection, real staging/Core adoption/binding, actual
native U01 send/SSE and real reload in the normal complete candidate bootstrap.
All file contents were authored synthetic fixtures. Native AIAgent uses an
**explicit fake loopback model leaf**; these are isolated application checks,
not live-provider or production acceptance. No ambient recording or personal
account/library/organization binding was used.

The native API and native DB readback retain the exact original full envelope,
all refs and session/message/run identity. There is exactly one native user row
`1`, one assistant row `2`, one AIAgent and **one model HTTP call**, zero tools and
zero source transport calls. The inherited read-only host records model-call
count, not model request bodies: direct observation of the exact HTTP model
prompt is **NOT_RUN**. No claim of captured model payload is made.

[Send screenshot](evidence/material-presentation/final-v2/u01-send.png) was viewed:
the user shows precisely the original human text and two U09 original controls;
notification markup and assistant U13/U14 content remain present.
[Reload screenshot](evidence/material-presentation/final-v2/reload.png) was viewed:
the controls work, but JSON is still visible. The added reload assertion remains
FAIL. Existing actual image click decodes 2x2; text click downloads exact SHA256
`04ae7ec5b45978192b8aead6a1536a219c6d1701850188419fa5472cb50a5f99`.
Repeated recovery/redraw stays one chip container/two buttons, history requests
**3 -> 3**; teardown stays **4 -> 4**, removes U09 listeners/controller and revokes
the original URL. Browser uncaught exceptions: zero. Unrelated existing 503 toast
is still visible and is outside this repair's acceptance scope.

The precise required U13 handoff is frozen
`web/features/gu_renderer/feature.js:91-92`. Initial bootstrap accepts
`role==='assistant' || who==='mimi'`, then supplies `role:'assistant'` to restore.
U01 native users also have presentation `who:'mimi'`. In the actual reload the
user row therefore has `ui.record=true`, with full envelope in `record.text`.
U01 then correctly yields its span ownership. U13's own `restoreNativeHistory`
already requires assistant role at line 13; initial bootstrap must use the same
native-role restriction. C0 should request this bounded U13 owner correction,
then rerun the normal send/reload check in its collected candidate. U01 did not
rewrite U13 record text/nodes or change speaker/message identity to bypass it.

[Focused log](evidence/material-presentation/focused-final.log) covers exact manual
prefix/fence preservation, fake/unbound/mismatched refs, reversed receipt order,
identical earlier envelope preservation, current error deduplication, empty
precommit then real binding commit, late A/B/A, node/span/identity/content/record
changes and teardown. These checks supplement the actual browser; they do not
replace its failed reload gate.

## Minimal I0 merge and boundary

[Machine-readable merge contract](evidence/material-presentation/I0-merge-contract.json).
C0/I0 alone collects [the two-leaf patch](evidence/material-presentation/u01-product.patch),
reconciles changed leaves normally, and arranges the exact U13 owner handoff.
No U09/backend/shared-root/event contract change. Tests and this report stay under
U01 `tests/features/target_role/`; working copies remain labeled local evidence.
Do not publish as accepted or remove the failed gate. Joint independent Luna
U01/U09/I0 review and actual C0 collected-candidate validation remain NOT_RUN.

Rollback is a normal scoped revert of the U01 leaves, with native/Core data and
all failure artifacts retained. Red state `/private/tmp/u09-a7-nxkkgb6m`, first
working failure `/private/tmp/u09-a7-ig27t406`, final state
`/private/tmp/u09-a7-5nw7ri30` are preserved. Owned ports 18265/18266/18391 are closed.
STOP_REQUESTED was absent at work boundaries and final audit. No Git commit/push,
native/recursive agents, Superpowers, SSH, credential/provider access, production,
real outbound or STATE edits occurred. Cross-machine execution/publication remains
C0 responsibility under the explicit no-Git-mutations brief.
