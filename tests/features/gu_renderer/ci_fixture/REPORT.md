# U13 bounded CI fixture correction

PASS locally on frozen backend + owned test overlay with an explicit frozen UI pair. Original red result is preserved; overall CI closure is not claimed.

## Scope and fixed inputs

- Actual original-owner worktree HEADs, unchanged: UI `265142d331e336b7247957b7cc90a9d9debdfd36`; backend `c04408dedaee7cace8de8c5bc3eea24a32c2f6e9`.
- Separate frozen combined inputs from `ui26/.ci-fixed/manifest.json`: backend `9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`; UI `1e9e47f43be13a103df52e544c2fa810c91683f7`.
- Tested fresh copies: backend `/private/tmp/u13-ci-fixture-r7qby19h/backend-9f32`; UI `/private/tmp/u13-ci-fixture-r7qby19h/ui-1e9e`. The copied UI `.local/backend` explicitly points to the copied backend. Only `core/tests/test_ui26_gu_renderer.py` is overlaid; no I0 repair overlay is needed for this module.
- Corrected test SHA256: `e674fd4ef8fffcce52403da26a672d723857c4b8eaecbb744c070a186a936f03`. Original test SHA256: `710387b695ed7b3c0ce94d6c8e62f686ef4346ba3fcdc904124134d8ad798469`. Consumer/validator/catalog/authorizer hashes, commands, environment and log hashes are in [final results.json](evidence/explicit-pair/results.json).
- Runtime: existing Python 3.11.16, macOS ARM64, Node v26.10.0. These are local fixture results, not Linux/Node22 proof.

## Changes and authority

Backend write: `.local/backend/core/tests/test_ui26_gu_renderer.py` only. Lab writes: this `tests/features/gu_renderer/ci_fixture/` support/report/evidence directory only.

The fixture supplies independent, fixed native-history rows (`id=native-42`, `session_id=s1`, `role=assistant`) through the declared Session messages transport port. It accepts only the expected service/path and never echoes requested IDs. The actual `assisthub_core.chat_feedback.HermesMessageAuthorizer` performs membership validation. The actual Core Store, CoreBlockRepository, NativeRenderer and paired canonical validator run unchanged.

Wire events retain `message_id=m1`. Positive cases bind via the actual `chat:identity` contract and use canonical `native-42` for persisted reads/control. Reopened repositories retain the real authorizer. `UI26_LAB_ROOT` is explicitly required; no personal-machine fallback is used.

Contract references in the paired UI: `contracts/genui/blocks.json` (`consumer_events` identity/event forms), `web/shared/chat/session.js:ChatSession.identity`, `web/shared/chat/send.js:ChatSender.publishIdentities/normalized`; backend `core/assisthub_core/chat_feedback.py:HermesMessageAuthorizer.__call__` checks Session history row schema and current host grants. The trusted producer payload used directly by the fixture is:

```json
{"name":"chat:identity","payload":{"origin_session_id":"s1","session_id":"s1","run_id":"r1","stream_message_id":"m1","message_id":"native-42","role":"assistant","native_identity":"verified"}}
```

The direct normalized-event case additionally supplies `native_message_id=native-42`, `native_identity=verified`, `stream_message_id=m1` alongside the wire `message_id=m1`. No browser metadata is accepted as membership proof. This is declared native-port fixture unit proof; native SDK/vendor/live proof remains unperformed.

## Verification and exact commands

Run from `/Users/run176504/Documents/Codex/ui26/U13` (exit **0**):

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/gu_renderer/ci_fixture/reproduce.py --frozen-backend /Users/run176504/Documents/Codex/ui26/.ci-fixed/backend-9f32 --paired-ui /Users/run176504/Documents/Codex/ui26/.ci-fixed/ui-1e9e --fixture /Users/run176504/Documents/Codex/ui26/U13/.local/backend/core/tests/test_ui26_gu_renderer.py --output /Users/run176504/Documents/Codex/ui26/U13/tests/features/gu_renderer/ci_fixture/evidence/explicit-pair
```

Both child invocations use this exact command from `/private/tmp/u13-ci-fixture-r7qby19h/backend-9f32`:

```sh
PYTHONPATH=/private/tmp/u13-ci-fixture-r7qby19h/backend-9f32/core:/private/tmp/u13-ci-fixture-r7qby19h/backend-9f32 PYTHONDONTWRITEBYTECODE=1 UI26_LAB_ROOT=/private/tmp/u13-ci-fixture-r7qby19h/ui-1e9e TMPDIR=/private/tmp /private/tmp/ui26-i0-a5-runtime/bin/python -B -m unittest -v core.tests.test_ui26_gu_renderer
```

| Run | Actual exit/result |
|---|---|
| Pristine original test, frozen pair | **1**, 5 tests, 3 errors: IPC `UI history not found`; failure/native observer `NoneType` record |
| Same frozen pair + owned fixture overlay | **0**, 9 tests, no skips |
| Original assertion audit in reproduce.py | **0**, all 23 original assertion calls retained, only persisted IDs canonicalized |
| `git -C .local/backend diff --check` | **0** |
| `git -C .local/backend diff --name-only` | **0**, only `core/tests/test_ui26_gu_renderer.py` |

All five original test cases remain required, including failed-terminal controls, duplicate stream handling, state/version conflict, ownership/profile/session, unavailable IPC/catalog and reopened repository. New cases exercise pending zero DB writes and inert wire IDs; absent verifier; unlisted/hidden/wrong-role/wrong-session canonical claims; current fixture membership removal and grant revocation on get/history/control; actual Store close/reopen; direct producer metadata and cross-run canonical spoof refusal. No original assertions are removed or relaxed. The owner negative now follows a successful canonical save, avoiding an empty-history pass.

[Original red log](evidence/explicit-pair/red-original.log), [corrected green log](evidence/explicit-pair/green-fixture.log), [exact bounded source patch](evidence/explicit-pair/fixture.patch). The first passing iteration and its original red log remain in `evidence/`; the final explicit-env iteration is in `evidence/explicit-pair/`.

## Remaining gates and rollback

Independent Luna review follows under C0; not run by this worker. U14's fixture correction remains separately owned and untouched. Applying I0's actual UI checkout/workflow dependency proposal, Linux required-suite rerun and Node22 proof remain pending. No full CI closure, native SDK/live service, personal account binding/threshold setup or production acceptance is claimed.

No Git mutations, recursive/native agents, Superpowers, SSH/provider/credential access, external delivery, production, STATE or actual workflow changes. `web/`, canonical catalog, backend `ui26_blocks.py` and the real authorizer are unchanged. Selected consumer bytes were checked before/after the run. STOP_REQUESTED absent at start, during execution and final check. Rollback consists solely of removing the owned test diff and this support/report directory; retain historical red evidence for review.
