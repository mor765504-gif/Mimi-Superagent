# I0 attempt23 — final local candidate / required suite

**Final local candidate assembled; required suite FAIL (exit 1).** Exactly one full invocation completed: **3,835 collected, 3,756 PASS, 30 existing allowed skips, 49 ERROR**. No RC or production acceptance is claimed.

Original 36 user features plus U26 remain unchanged. C0 retains cross-machine execution, live evidence adjudication, publication and RC authority. No GitHub, fetch, push, CI, SSH, provider call, credential access, real external effect, production operation, native/recursive delegation or STATE edit was performed.

## Fixed candidate and merges

| Repository | Branch | Start | Fixed candidate |
|---|---|---|---|
| ui | `codex/ui26-i0` | `82974a8f8ca7b820b3c3c747b48e6d716e3d856d` | `997b4cf3b7f51618b0c9e9682ac5a4ec582ee4d6` |
| backend | `codex/ui26-i0-backend` | `2f9d0c22bd38e89c814f261ad524ff16aad46d72` | `901d2f0117e153fa518125e0681a825e4b1a3d34` |

Both worktrees were tracked-clean at the supplied starts. All four exact inputs were non-ancestors; each normal `--no-ff --no-edit` merge exited 0 without conflict. Per-invocation Git hooks and commit signing were disabled to keep these local merges free of external effects. No input was cherry-picked, squashed, reset or forced. No report/implementation commit was created.

| Repository | Accepted input | Resulting merge |
|---|---|---|
| ui | `ac082ef48faad9849d4c4136c8de97936023f4aa` | `d429a94ae9e8087e15fa8ad10d9625b1de00d26c` |
| ui | `ef554eb9787258de222342d864dab05c6868ad41` | `8e0d0f12722d8e83fd3a389c7f1b9881f17d1429` |
| ui | `3008d35a4d7623d72e7b25e087fcd41bb96cc9a2` | `997b4cf3b7f51618b0c9e9682ac5a4ec582ee4d6` |
| backend | `b417c43ad01cfffed5229d404ce1c5355c87a9b0` | `901d2f0117e153fa518125e0681a825e4b1a3d34` |

Incoming UI changes are 33 test/evidence paths under U12/U23/U08. Backend changes are solely the confirmed ACK fixture in `adapters/p34_host/tests/test_g2_identity_boundary.py` (3 additions, 2 removals). The a22 three-line legacy `request_digest=NULL` expectation is already in the starting backend. No production/runtime delta was added. Luna FINAL-LOCAL-luna-a1 remains terminal PASS A–D only for its stated local source/evidence scope.

## Settled runtime and commands

Runtime `/private/tmp/ui26-i0-a5-runtime`; macOS arm64, Python 3.11.16, SQLite 3.53.1, Node 26.10.0. Node resolves to the pre-existing local Hermes Node binary. This is portable-suite evidence on macOS, not Linux/Node 22 CI evidence.

The literal ENV recipe from `.local/i0-attempt21/run.py` was reused. All three UI roots point to I0; backend `PYTHONPATH` is the absolute equivalent of `.:core`. HOME/TMPDIR remain the synthetic a21 roots. npm offline/update-notifier flags are respectively `true`/`false`; `PIP_NO_INDEX=1`. The child starts with this explicit environment rather than ambient provider variables. Required child environment additionally receives the existing runner’s `LINK12_NATIVE_CORE=1`, unchanged. Umask is `0022`. The launcher uses `start_new_session=True`, merged stdout/stderr in an exclusive-create log and inherited headless stdin; this process context is recorded without claiming it caused the sysctl denial.

Before launching required, eight exact pinned packages were copied from existing local uv caches. Existing certifi 2026.10.23 and pycparser 3.12 were preserved under `/private/tmp/ui26-i0-a5-runtime/i0-attempt23-preserved`, then aligned to the declared 2026.7.22 and 3.11 pins. Other prepared versions: brotli 1.2.0, gallery-dl 1.32.16, mutagen 1.48.1, pycryptodomex 3.24.1, websockets 17.2, yt-dlp-ejs 0.8.0. No network or package-manager installation was used; no dependency adjustment is allowed during the required invocation.

Preflight exits were all 0: recursive workflow requirement pins/imports; both locked Node dependency trees and fs-ext 2.1.1 actual require/flock lock/unlock; existing trusted probe metadata. Both `/usr/bin/true` and `/usr/bin/false` passed configured/canonical guards. Existing dependency links were retained. The fs-ext readiness check ran once for each copy.

Exact sanitized argv, full ENV, exits, package/cache paths, log digests, merge results and the read-only C0 head snapshot are in [command manifest](i0-attempt23-commands.json). Evidence launcher: `.local/i0-attempt23/run.py` (local/ignored, not committed).

Launcher, from I0:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python .local/i0-attempt23/run.py preflight
/private/tmp/ui26-i0-a5-runtime/bin/python .local/i0-attempt23/run.py required
```

Unmodified required command, from `.local/backend`, exactly one invocation:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python .github/scripts/run_required_tests.py
```

## Required result

**FAIL — exit 1**, 778.998 seconds. All 26 required suite entries completed; no crash or zero collection. [Full first-run log](i0-attempt23-logs/required.log), [aggregate results and exact skip/error IDs](i0-attempt23-results.json).

| Suite | Collected | PASS | Allowed skip | ERROR |
|---|---:|---:|---:|---:|
| `core/tests` | 1299 | 1296 | 0 | 3 |
| `adapters/tests` | 835 | 835 | 0 | 0 |
| `adapters/intelligence/tests` | 131 | 131 | 0 | 0 |
| `adapters/agy_gateway/tests` | 12 | 12 | 0 | 0 |
| `adapters/public_research/tests` | 26 | 26 | 0 | 0 |
| `adapters/p34_host/tests` | 132 | 125 | 7 | 0 |
| `adapters/google_sources/tests` | 120 | 120 | 0 | 0 |
| `adapters/ebook_acquire/tests` | 25 | 25 | 0 | 0 |
| `adapters/resources/tests` | 66 | 66 | 0 | 0 |
| `adapters/subscriptions/tests` | 15 | 15 | 0 | 0 |
| `adapters/web_search/tests` | 18 | 18 | 0 | 0 |
| `adapters/flight_compare/tests` | 126 | 111 | 15 | 0 |
| `adapters/secretary_school/tests` | 498 | 490 | 8 | 0 |
| `sre/tests` | 130 | 130 | 0 | 0 |
| `engineering/parallel_control/tests` | 208 | 162 | 0 | 46 |
| `adapters/link_intake/tests/test_provider_claude_artifact.py` | 27 | 27 | 0 | 0 |
| `adapters/link_intake/tests/test_provider_gemini_canvas.py` | 7 | 7 | 0 | 0 |
| `adapters/link_intake/tests/test_x_acquisition.py` | 36 | 36 | 0 | 0 |
| `adapters/link_intake/tests/test_x_content.py` | 25 | 25 | 0 | 0 |
| `adapters/link_intake/tests/test_auxiliary_capture.py` | 12 | 12 | 0 | 0 |
| `adapters/link_intake/tests/test_av_review_regressions.py` | 25 | 25 | 0 | 0 |
| `adapters/link_intake/tests/test_av_auxiliary.py` | 11 | 11 | 0 | 0 |
| `deploy/gha/tests/test_wecom_finalize.py` | 25 | 25 | 0 | 0 |
| `adapters/lark_status/tests/test_wecom_brief_render.py` | 12 | 12 | 0 | 0 |
| `deploy/mimi_cli/tests/test_public_extract.py` | 11 | 11 | 0 | 0 |
| `deploy/mimi_cli/tests/test_wecom_brief_payload.py` | 3 | 3 | 0 | 0 |

The 30 skips are exactly the existing runner policy: 7 P34 native Hermes cases, 15 flight_compare installed-Hermes cases, and 8 secretary_school native/private-material cases. Every exact ID/reason passed the unchanged runner’s `_allowed` predicate; no unexpected skips and no new skips. No skip was used for the 49 errors.

The three observed errors are `HoldTransactionTests.test_native_nonhold_block_and_ready_still_work`, `test_stale_request_cannot_save_reason_or_mutate_state`, and `test_transaction_failure_rolls_back_block_and_metadata_together` in `core/tests/test_ui26_workshop_hold_stop.py`. Each of these three errors occurs in setUp line 23, before its behavior assertion: `WorkshopStore` → initial lease → default `Authority.clock()` → Darwin `boot_identity()` → `/usr/sbin/sysctl -n kern.bootsessionuuid` exits 1. The original log lines 484–486 say `sysctl fmt -1 1024 1: Operation not permitted`; lines 517–616 preserve the tracebacks.

All **46 engineering/parallel_control errors share the same sysctl permission-denial root**, through `Authority.clock()` or `Supervisor.__init__()`; exact test IDs and traceback start lines are in the results artifact. There are no other observed error roots. This is **ENVIRONMENT**, affecting real host-clock initialization in the required child processes. U17 owns its three transaction-fixture tests and `ui26_workshop_hold.py`; C0 owns host/test execution and assignment of any engineering fixture/host-context repair. I0 changed none of these paths. Both a standalone sanitized-environment diagnostic and a diagnostic with the exact primitive’s clean PATH/LC_ALL environment succeeded (exit 0; UUID value not retained). Thus the permission denial is observed in the suite child, not established as a general host outage; the reason for that process-context difference remains unproved. No transaction/supervisor product defect is established by these initialization errors, but the required gate remains FAIL. C0 must assign any fixture/host-context repair; this is not an accepted exception. No assertion, skip, product implementation or candidate SHA was changed.

## Owner-head ancestry

All latest 26 UI and 26 backend owner heads from C0 STATE are ancestors of their corresponding fixed candidate (52/52 `git merge-base --is-ancestor` exits 0). STATE was read only; its captured SHA-256 is `40e7dab87955feab8c221dbd1e0c06dae1b31d07410723e654c9d71c966ed522`. This records source inheritance, not feature/RC acceptance.

| Owner | UI owner head | Backend owner head | UI/backend ancestry exits |
|---|---|---|---|
| U01 | `e1aa77386ef42cd6102ce8d5646721c4d3ea5a9c` | `679dad33c6dbf9c481f721aef30203584ab2e34f` | 0/0 |
| U02 | `07e7f68d39ba5429d8c972b1c503debf51a666ba` | `71a508929e94eaf649b7feb64e579cd94d2a1c2b` | 0/0 |
| U03 | `846001ef0921a7844104a87cd993130b8d8fc92b` | `29228778ec9a56d65ab446b30df97166ac15d4da` | 0/0 |
| U04 | `e63cbd0fbaf6562b5deef24e4d96d4c45324ba49` | `eb31902ff70dcb01e8d39c48436c214667c3aee6` | 0/0 |
| U05 | `711d10aced416d0e6c7cec181c53123f6b433e2b` | `4a15d71d85447d826874b408eeb480e1aa846e37` | 0/0 |
| U06 | `102ab413849c49cc2ad69c3ef96ccf7362646e09` | `ed471ba0a4e2466754091b203d9528b3db2d4767` | 0/0 |
| U07 | `4169249fff6f5bafb13c090a7b2208bb59a2478c` | `1caa5f2251cbe88cee5d6194fd9d6fa75b2e2444` | 0/0 |
| U08 | `3008d35a4d7623d72e7b25e087fcd41bb96cc9a2` | `6fc770bc0e03b89df7ebb73178980faeab876988` | 0/0 |
| U09 | `5da9f8193beb5ef4adc8dd4457633509912e9f52` | `d77f3da6a0187a3f7c14cc515b23e3587f74f4ca` | 0/0 |
| U10 | `2f34ecc95109eab25b81891fe3e74f3a385a7dc5` | `1dfdd015e6db92783e90b3bc0b90e01babf54622` | 0/0 |
| U11 | `926bc6f28619ceb3ea47b3b0981fcb20d2a15bfc` | `4d91031f4c8151fcea4f13ceb8ba2d2053069bae` | 0/0 |
| U12 | `ac082ef48faad9849d4c4136c8de97936023f4aa` | `b417c43ad01cfffed5229d404ce1c5355c87a9b0` | 0/0 |
| U13 | `f72e80a92623def84405f9e64eb484802484898f` | `f1f577007a972bd27c28b7ad27fe7d3f82cdb042` | 0/0 |
| U14 | `f3464406d0b5cdf7ba74b7331937503200b2a1a4` | `6460318e14d36c3f15f2b974c871a5080f3dc955` | 0/0 |
| U15 | `812c7eb8b73eb52a1e9dc62cfcba44863fe4696c` | `e42b527934ecdf7548ba4a0cde56e50a47466d04` | 0/0 |
| U16 | `15b1e2a4386013203c02832cc5ccb1cbfd08c16e` | `88ae2090e2f487218a361c7158b05a0dce371360` | 0/0 |
| U17 | `1e2e34de2f01fd10430912137d494b2781540ade` | `a792bf0c858619a47d514c377f22da65977dc0b2` | 0/0 |
| U18 | `284264f161a03368b9b1179aebfb351945801640` | `75492eeecb7d2a85dfe061968f5cbb42f66c138c` | 0/0 |
| U19 | `7efcdf8d4391947e48792de5329b4a9f6d439b12` | `64e5ed536a0656a45d8a50dc57b71cf5cc468857` | 0/0 |
| U20 | `0820c4f7e7ecc49733a84074c72d4cb596771bb8` | `fe52d57f622c58a830537baadfdde4bddce0ea97` | 0/0 |
| U21 | `3c42329064ba421230d51b3f48515b07bf323b80` | `89090e7cff99044ad1e1a17d5a4c2121194253e8` | 0/0 |
| U22 | `83d4f20e6a82aff648106bd7ab862eb9716e445a` | `a10520d6c82e4853e4e08a2ebe3755074a2cb5c5` | 0/0 |
| U23 | `ef554eb9787258de222342d864dab05c6868ad41` | `b139587bcdcef8917e00fb86d1c67ad30d584529` | 0/0 |
| U24 | `2a30ddda5de566bba3a6d70447be30c36dd4281e` | `afaf86357053024d6c1dafd4d038a2f2331c3396` | 0/0 |
| U25 | `4e409d5cc90cd8138c95ec1e8f0d053bccf07b29` | `487c06c57e6e81a278b096aa293f5fb6d281202d` | 0/0 |
| U26 | `ede34ac717abc332020a27edbec2194d16c2dbfe` | `607e393841a0c95b84774e0b30cfa3dc587c899d` | 0/0 |

## Preserved evidence and remaining gates

All original failures remain unchanged: a21 full required/environment-affected logs, a22 red log, and U12 red/original failures inherited with its accepted UI head. Their digests are retained in the manifest. Existing untracked a19/a20/a21/a22 logs, a20 patch/results and both backend node_modules links were retained and never staged.

No unrelated UI20 tests, scoring/model probes or legacy updater tests were repeated. No source/runtime repair or new skip policy was introduced. The existing runner alone determines permitted optional native/private skips; final counts and exact skip IDs/reasons are recorded in the results artifact.

C0 owns later coherent batch publication and Linux required CI. C0 must separately adjudicate actual selected-model scoring evidence and U23 live-r2: the reported two actual turns and retained postflight/capability observations do not erase the supervisor timeout before final report or the public-endpoint-persisted hygiene failure. This run makes no additional model call and does not touch those live artifacts. Source integration and a local suite result do not establish RC_ACCEPTED or PRODUCTION_ACCEPTED.

Final checks: both fixed branches/HEADs remain tracked-clean; `git diff --check` exits 0 on both. All 52 ancestry checks were repeated successfully against the final read-only C0 owner-head snapshot; owner heads are unchanged. Local main and origin/main refs were left unchanged (backend local main remains its pre-existing `5d3501d35730dd6f6ef0b19f592b4f57747aed7e`; cached backend origin/main remains supplied `6c09ec925395ead87fd97c95198a6c34b3db872d`). All prior-failure digests still match. The read-only/no-network shutdown gate reports all 27 nodes OK and no READY_IDLE; STOP_REQUESTED is absent. No HANDOFF/receipt/STATE write was made.

Remaining gates: (1) C0 resolution/assignment of this Darwin boot-identity execution-context failure and a valid required-suite PASS; (2) C0 batch publication and Linux required CI; (3) separate C0 adjudication/completion of the already identified live scoring/U23/RC evidence. No full-suite retry, repair, publication or later acceptance is claimed. New report/commands/results/logs remain untracked for C0 collection; the only new commits are the four authorized ordinary merges.


## C0 same-candidate host-context follow-up

After the worker stopped, C0 ran the three exact U17 tests and the existing required runner for the engineering suite against unchanged backend `901d2f0117e153fa518125e0681a825e4b1a3d34`, using the recorded isolated runtime/environment. U17: **3/3 PASS**. Engineering: **208/208 PASS**, zero skips. Native macOS boot UUID access succeeded; the UUID itself was not retained. Exact sanitized commands/exits are in [C0 follow-up](i0-attempt23-c0-followup.json).

The original full-run 49 errors and exit 1 remain unchanged. These follow-ups show the affected behavior succeeds in C0's process context; the precise source of the suite-child permission difference remains unestablished. No source, expected result, skip rule, or authority check was changed. The fixed candidate is ready for its existing required remote CI; no remote result or RC acceptance is inferred here.
