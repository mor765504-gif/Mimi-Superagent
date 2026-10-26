# U01 bounded original-owner repair attempt4

Local implementation and focused verification: PASS. Independent `gpt-6-luna high`,
I0 wiring, final real candidate and live acceptance: not performed by this worker.
This is an owner implementation report, not self-final acceptance.

Fixed user/C0 inputs: lab `d75e1cd6b35f9ca875b74b830d9936aaa1e2faf3`, backend
`c9b5f78d1068e9b5f5e18853f9b74a55d0392035`; existing PR
https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/1 . Refs are supplied
inputs, not Git-verified here. No Git command, commit/push/merge, recursive/native
agent, Superpowers, SSH, production, credential access or real external send was
performed. No STATE, root/middleware/migration registration or sibling source was
written. Only isolated loopback/Core test sockets and private Chrome CDP were used.

## Outcome and owned paths

- `server/features/target_role/feature.py`: optional trusted
  `observe_session_event(event, *, identity)` port at the EXISTING SessionProxy
  parsed-frame boundary. It calls U13 before forwarding the completed separator,
  with native canonical proof kept separate from wire IDs. Original group admission,
  U26 preparation, native sender, HTTP byte forwarding and no-repost recovery remain.
  Normal completion, native failure/cancellation and transport interruption are
  observed; observer errors propagate and release the stream lock.
- `web/features/target_role/feature.js` and new `drafts.js`: real U10 capture/insert
  actions; native-session-only activation events; composer persistence scoped by
  principal/profile/session. One synchronous sessionStorage write commits text,
  revision and original-attempt dedup. Edits or replacement refuse old automatic
  insertion. Explicit U10 recapture may use the SAME draft's current revision;
  it never overrides a replacement or duplicates the original attempt. Native
  acceptance replaces only the captured unchanged draft. No message is sent by
  draft capture/insertion. There is no parallel conversation/message store.
- Allocated backend `deploy/hermes/ui26_message_identity.py`: extends the existing
  source-copy patch with exact direct non-streaming Session caller binding and
  response proof, allowing U14's existing ordinary `/chat` next-turn to reach U13.
  Native finalization, committed-row validation and user identity remain the a3
  authority. Non-streaming turn IDs are native handler-generated correlation
  metadata; this does not add `/v1/runs` polling or change native retry policy.
- Owned tests: new `test_observation.py`, `drafts.test.mjs`, `draft-browser.mjs`,
  `run-draft-browser.mjs`, `verify_attempt4.py`; updated native identity test and
  `run-identity-browser.mjs` accept an evidence-directory override so a3 reports
  are preserved. `identity-contract.md` publishes the exact I0/U10 signatures and
  timing. `LUNA-a4-review.md` is the C0 review handoff, not a claimed review result.

`web/shared/chat/session.js` and `send.js` are byte-identical to the attempt4
starting snapshot. Existing canonical identity, stable presentation keys, group
checks, U26 instruction composition and U05/U11 patch composition were exercised.
No shared Core migration or new domain database is introduced.

## Original failure and actual checks

`evidence/repair-attempt4/original-observation-repro.json` retains a completed
pinned native stream with a real CoreBlockRepository whose records remain `[]`
when the observation port is absent. The original durable-record assertion raises
an actual AssertionError. The a3 original wire-ID/history-membership failure is
also re-executed and preserved in this attempt's `original-repro.json`.

Main wrapper, cwd `/Users/run176504/Documents/Codex/ui26/U01`:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 tests/features/target_role/verify_attempt4.py
```

Exit 0. Exact commands, Python path, Node loader, environment and exits are in
`evidence/repair-attempt4/verification.json`; shell output is retained in
`verification-run-first.log`. The final added boundary assertion was run through
that wrapper's `check(('observation', CHECKS['observation']))`, exit 0, recorded in
`boundary-verification.json`. A final focused native rotation repair/check uses the same observation command, exit 0, in `rotation-verification.json` (5 tests); it skips redundant native `done` after terminal and uses the already verified effective identity for an interrupted rotated turn. The identity browser was run through
`check(('identity-browser', ['node','tests/features/target_role/run-identity-browser.mjs']))`,
exit 0, recorded in `focused-verification.json`. These are focused follow-ups;
there was no unrelated full-repository test run.

All subcommands below exited 0 (Python denotes the existing
`/Users/run176504/.local/share/uv/tools/browser-use/bin/python`; exact env is in
receipts, including existing PyYAML path and the U13→U14 module-composition loader):

| Command | Observed result / evidence |
|---|---|
| `Python .local/backend/tests/ui26/target_role/test_message_identity.py -v` | 5 PASS; exact native saved IDs, rotation, user ID/U09 read, original U25 assertion, actual SQLite failure, U05/U11 composition; `native-message-identity.log` |
| `Python -m unittest discover -s tests/features/target_role -p test_observation.py -v` | 5 PASS; original empty Core failure reproduced; actual native→U13 persistence/control/reopen; U14 next turn; failed/cancelled/incomplete transport; callback failure cleanup; `observation.log` |
| `node --test tests/features/target_role/chat.test.mjs tests/features/target_role/drafts.test.mjs` | 10 PASS; existing SSE/recovery/identity plus stale/replaced draft, atomic original-key dedup and storage-failure retry; `chat-session.log` |
| `Python -m unittest discover -s tests/features/target_role -p test_adapter.py -v` | 6 PASS; actual local HTTP/P1 dispatch/auth/denial/recovery; native endpoint fixture; `adapter.log` |
| `Python -m unittest discover -s tests/features/target_role -p test_repair.py -v` | 6 PASS; U02 real admission/Core mappings, U26/U14 original injection/state assertions; native opener fixture; `group-injection.log` |
| `node --test ../U13/tests/features/gu_renderer/u01-identity.test.mjs` | 6 PASS; unchanged U13 consumer and actual U14 selector behavior; `u13-identity.log` |
| `node --test ../U10/tests/features/asr/asr.test.mjs ../U10/tests/features/asr/recovery.test.mjs` | 18 PASS; unchanged U10 leaf/recovery behavior; `u10-consumer.log` |
| `node tests/features/target_role/run-draft-browser.mjs` | 14 PASS assertions; actual I0/U01/U10, real Chrome sessionStorage and page reload, stale/session refusal, explicit original-draft insert, original attempt key, dedup after refresh, concurrent compare/insert, zero chat sends; `draft-browser/browser-result.json` |
| `node tests/features/target_role/run-identity-browser.mjs` | 8 PASS assertions; actual I0/U01/U13 mount, canonical ID/UI row and App DOM/context continuity, original quote selector and no repost; `browser/browser-result.json` |

Screenshots `draft-browser/browser.png` and `browser/browser.png` were inspected.
They show the actual composer/App with test diagnostics behind the page; this is
behavioral evidence, not a separate visual approval. Browser harnesses own local
HTTP/CDP 18363/18369 and 18353/18359 respectively and close only their processes.

`native-observation-u14.json` records the two distinct real saved assistant IDs,
persisted h=4 control, U14 action receipt, actual POST bodies and observations.
The first frame's canonical Core row is checked BEFORE its completed separator
is yielded to the browser. The next-turn uses actual U14 CoreActionService,
NativeSessionSender, U01 authenticated_request, U26 and the selected pinned native
non-streaming handler. `native-rotation-observation.json` proves the effective-session Core rows and ordinary next turn through that alias without identity conflict. `native-failure-observation.json` covers native failed and
interrupted streaming results plus a cancelled ordinary next turn; their controls
remain inert. `truncated-observation.json` cuts the actual saved turn before its
terminal and verifies Core marks transport interruption, not completed success.

## Evidence level and remaining gates

Native tests execute pinned original API handler/_run_agent/staging/finalization
and native SessionDB SQLite; Core Store, U13 renderer/repository/verifier and U14
state/action logic are real. Agent model output is fixed. Host auth/preparation,
provider startup and complete installed Hermes are not exercised. The missing
peer-DM retry-policy import in the non-streaming test AST is an explicit test
port returning no retry; no product retry policy is removed or changed. Therefore
that policy and the live-bot handoff are not verified. The native optional async
completion import remains absent and prints its existing diagnostic; it does
not alter the tested direct turn. No missing-dependency diagnostic is represented
as full native-host coverage.

The draft browser uses real U01 producer and U10 controller with fixture native
session list/history and ASR result metadata. It proves actual same-tab refresh
persistence/dedup and no send, not microphone capture, transcription accuracy or
live provider authorization. sessionStorage intentionally covers same-tab refresh;
closed-tab/device/cross-tab draft synchronization is not promised.

Independent `gpt-6-luna high` review remains C0's next step, followed by the final
real integrated candidate. There was no recursive delegation from this worker.
Normal grant_session and current trusted host/rotation authority, installed native
patches, Core owner wiring, actual model/role dispatch, real microphone/provider
and separate native live-bot canonical identity remain integration/live gates.
The separately pending U13 invalid-action pre-render repair remains U13-owned.

## Exact I0 integration contract

1. Before U01 registration, bind
   `app.services['target_role']['observe_session_event'] = app.services['gu_renderer'].observe`.
   This can be the existing CoreBlockRepository or existing owner-only
   CoreBlocksClient. Signature is `(event:dict, *, identity:dict)`; the callback
   must synchronously complete or raise. No browser observe route/SSE parser is
   added. U01 does not grant sessions through event payloads. Supply the current
   authorized effective native session/rotation aliases to U13 and its original
   native-history verifier.
2. Apply updated `ui26_message_identity.patched_sources` to I0's isolated native
   source copies (`api_server.py`, `turn_finalizer.py`, `turn_context.py`) and
   install the allocated runtime helper. This includes a3 hooks and the bounded
   `_handle_session_chat` addition described above. Shared native files are NOT
   worker writes. Do not treat unpatched or live-bot replies as verified.
3. Bind normal trusted `grant_session(auth, native_session_id)` on actual native
   creation. Reuse U02's current group/side authority; do not create a lab session
   table, add browser grants or duplicate native storage.
4. Mount the updated U01 frontend including `drafts.js` at its existing feature
   path, and the unchanged U10 feature. Its existing actions consume U01's real
   capture/insert contract without a fixture draft port. sessionStorage must be
   available; failure is explicit. U13/U14 existing migrations stay I0-registered.
5. On C0's final fixed candidate, run a real model turn, control PUT, U14 ordinary
   next turn and refresh from actual Core records; induce failure/interruption.
   Then run U10 with real authorized audio/provider, edit/switch/refresh during
   processing, confirm original-draft-only insertion with the original attempt
   key and no duplicate provider submit/chat send. No SSH/external execution is
   included here; the portable local verification script is provided for C0.

Full parameter/timing details are in `identity-contract.md`. Start contracts were
satisfied; the above wiring is integration_requires; independent Luna and final
real candidate remain acceptance_requires. Nothing here sets ACCEPTED.

## Preservation and scoped rollback

Earlier a1/a2/a3 failures and reports remain in place. Current attempt preserves
`observation-first/second/third/fourth.log` and `draft-browser-first.log`, including
import/composition and CDP-navigation harness failures. They are not relabelled
PASS. Product/protocol assertion failures and synthetic expected failures remain
inside their original evidence records. Final outputs are separate.

A final source check observed concurrent U11 producer drift:
`patch_hermes_approval.py` changed from
`62d76ad6845d330fa537a202d641aaca30a908b11b009911e3640a612e7de1ce` to
`9feb9438a935d2c11d41e60dd9f8986e93b673999363bb5fe219d0e827408e41`.
The original manifest is retained in `source-hashes.json`; `source-drift.json`
records the mismatch. Supplemental command
`Python .local/backend/tests/ui26/target_role/test_message_identity.py IdentityTests.test_patches_are_idempotent_atomic_and_other_owner_sources_disjoint -v`
exited 0 with the new U11 hash stable before/after; see
`u11-composition-current.json` and its log. This checks only patch composition,
not all new U11 behavior. C0 must explicitly choose the final fixed producer
manifest. No floating producer was silently relabelled as the original input.

`source-hashes.json` records changed and consumed sources; `before-hashes.json`,
`before/` and `scoped.diff` provide a bounded source review/rollback reference.
`preservation.json` records supplied refs, unchanged transport modules and the
last STOP_REQUESTED observation (absent). No actual temporary database, private
raw session or credential was delivered; temporary test data was removed by its
own context managers.

Rollback restores/reverts only the listed U01 source/helper changes, with I0
removing its specific callback/source-copy integration if necessary. Preserve
existing native/Core data, prior reports and the tab's draft namespace; do not
reset or delete any conversation, Core database or draft data. A rollback must
not remove U05/U11/U26/group-owner changes. C0 owns publication and the designated
result capture; this worker leaves the result in its authorized tests path and
returns the handoff for `/Users/run176504/.control-plane/lanes/ui26/results/U01-a4.md`.
