# I0 attempt21 — local consolidation and actual combined scoring

**Local merges complete; required closure remains FAIL.** All eight accepted UI/backend pairs are ancestors of the final I0 heads. Nine distinct combined scoring cases passed across the recorded focused runs; `npm test` passed. After local environment repairs, three legacy fixture cases remain unresolved. No Linux CI, live provider, cross-machine or production acceptance is claimed. Original 36 features plus U26 remain the scope.

**Execution deviation:** the first successful `npm test` triggered npm's automatic update notifier: one observed `GET https://registry.npmjs.org/npm`, HTTP 200 (5328 ms). This violated the no-external/API-call instruction. Subsequent npm commands explicitly disabled update notification and forced offline mode; the original isolated npm log is preserved under `/private/tmp/ui26-i0-attempt21/home/.npm/_logs`. No GitHub access/API call, fetch, push, CI polling/rerun, SSH, real model or credential access, real Bili write or production operation was performed. Do not describe the whole attempt as completely offline-compliant.

## Fixed inputs and local Git outcome

| Repository | Initial head | Final local merged head | Branch |
|---|---|---|---|
| UI | `f7760077a9a3fdcd2c0974831783e3155eb3ffd3` | `9f2cf3c557120845dfb63f5417c866c744c520a3` | `codex/ui26-i0` |
| Backend | `32c7e755b9af96f1834529de397baa54aeb5a529` | `6f143bb16ac6865a4e261a20edd49982d9d282e2` | `codex/ui26-i0-backend` |

The initial branches/heads matched exactly and tracked files were clean. Existing untracked a19/a20 reports, logs, patch and private state were preserved. Every exact commit in `.local/integration-inputs-consolidated.json` was verified locally with `git cat-file -t`. None was already an ancestor. In manifest order U04, U05, U08, U12, U13, U14, U22, U24, each repository ran `git merge --no-ff --no-edit <exact-owner-head>`: **16 ordinary merge commits, no conflict**. Final `git merge-base --is-ancestor <exact-head> HEAD`: **16 exits 0**. Full input hashes, argv, outputs and per-merge exit codes are in [the sanitized manifest](i0-attempt21-commands.json), `git_merges` and `ancestors`.

No main update, remote action, force/reset/cherry-pick/squash or branch replacement occurred. Only the specifically authorized merge commits were created. New helper/test/probe/report files below remain uncommitted for C0; a final Git head is not a commit of those working changes.

## Working changes and preserved exclusions

Backend changes outside the accepted merges:

- `core/tests/test_integration_migrations.py`: restore the published `assert_v17_context_upgrade` import used by current P34/subscription fixtures. Read and assert the actual registered schema version, then call the existing exact target-aware DDL/column/row/FK checker. No assertion was removed, no column-presence inference or DDL masking added. Current v20 commitment semantics remain checked.
- `tests/ui26/scoring_host/combined.py`: bounded integration check, reusing existing `check.py:SourceHarness`, exact private producer reference, actual Core/PreferencesClient/U07/shared factory/native SessionDB/AIAgent/U08 scorer/job. Only external model/Bili and producer MCP/watch transports are synthetic.
- `tests/ui26/scoring_host/c0_probe.py`: prepared C0-only selected-native probe; **not executed**. Static compilation and scoped source review only.

Local environment links `attendance/moodle/node_modules` and `adapters/spool-node/node_modules` point into `/private/tmp/ui26-i0-a5-runtime/npm/…`. They are untracked dependency links, not deliverable source; exclude them and all raw logs/databases/private copies from any later commit. All package data were installed inside the existing isolated runtime from already local caches. npm package tarballs were verified against each existing lockfile's integrity before extraction; both locked fs-ext 2.1.1 copies were compiled using local Node headers, offline. Exact local setup sources/versions are in manifest `setup`.

**a20 was not reintroduced.** Backend `update.py`, `recovery.py`, and `tests/test_update.py` each equal both the supplied initial backend commit and C0's preserved preimage. Their exact hashes are in `unchanged_a20_exclusions`. a19 fixture changes already committed remain. a20's 23-check evidence, patch, reports and private states remain historical/deferred, not an acceptance gate. No update/full-vNext/34-item/8G matrix was run.

The workflow is unchanged, SHA-256 `baf3b25674d98ad4cdd25a9b38d503f17b1fc87cbcfd0f8e49b6f9a52a4bcd5d`; accepted UI pin `1e9e47f43be13a103df52e544c2fa810c91683f7` remains. `.ci-fixed` inputs were not used or modified.

## Actual commands, environment and results

All commands use `/private/tmp/ui26-i0-a5-runtime/bin/python` unless npm is named. Backend cwd is `/Users/run176504/Documents/Codex/ui26/I0/.local/backend`; UI cwd is `/Users/run176504/Documents/Codex/ui26/I0`. `UI26_LAB_ROOT`, `UI26_U13_ROOT`, `UI26_I0_ROOT` **all point to I0**, paired with that backend. HOME/TMPDIR are private synthetic roots under `/private/tmp/ui26-i0-attempt21`; no ambient credential/provider environment was passed. Exact argv/environment/status/log digest for every run is in [commands](i0-attempt21-commands.json).

Host: macOS arm64, Python 3.11.16, Node v26.10.0. This differs from Linux CI/Node 22 and proves no Linux result.

| Recorded run | Command / selection | Observed result |
|---|---|---|
| `required` | `.github/scripts/run_required_tests.py` (existing complete entrypoint) | exit **1**; 3,675 collected, 3,397 passed, 31 skipped, 247 failed/errored entries. Subtest entries contribute to runner counts; this is not 247 distinct product defects. All 26 listed required selections continued. |
| `affected-migrations-and-core-env` | same entrypoint, 11 exact Core modules listed in manifest | exit **1**; 101 collected, 98 passed, 3 failed. Shared migration/P34/import consumers, ebook and GU passed; one old subscription assertion and two missing-parse5 deadline cases remained then. |
| `environment-affected-required` | same entrypoint, 30 affected modules derived from original failures, plus previously skipped Node consumer | exit **1**; 476 collected, 457 passed, 7 permitted native-source skips, 12 errors. Ten media errors were missing local curl_cffi; two G2 errors remain. Deadline now **13/13 PASS**. No unrelated passing suite was repeated. |
| `media-local-curl-affected` | same entrypoint, `test_auxiliary_capture.py`, `test_av_review_regressions.py` after local curl_cffi installation | exit **0**, **37/37 PASS**, no skips. |
| `pinned-lxml-producer-consumer` | same entrypoint, `test_x_acquisition.py`, `test_x_content.py`, `test_link12_article_runtime.py`, `test_link12_social_host.py` | exit **0**, **67/67 PASS**, no skips, declared lxml **6.1.1**. |
| `ui-npm` | initial `npm test` launch | **NOT_RUN**: npm absent from initial isolated PATH; launcher exited 1, no npm child/tests executed. Empty original log retained. |
| `ui-npm-local-node` | `npm test`, UI cwd after local executable links | exit **0**; **10 JS + 10 Python PASS**. This command caused the notifier deviation stated above. |
| local fs-ext builds | `npm rebuild fs-ext --offline --ignore-scripts=false --no-audit --no-fund --nodedir=/Users/run176504/.hermes/node --cache=/private/tmp/ui26-i0-a5-runtime/npm-cache` in each isolated component | both exits **0**; actual `.node` files verified present. |

The first complete run began before local dependencies were settled: early Core/GU tests lacked pypdf/Node; the Node symlink and pypdf were installed while later required selections continued. Preserve that run as observed, not an immutable clean-environment result. Only newly affected modules were subsequently run; no full unchanged suite rerun or aggregate green relabel occurred.

The dependency follow-up initially used cached lxml 6.1.3. It was then corrected to the declared **6.1.1**; 6.1.3 was preserved outside site-packages. The 67 direct producer/consumer cases above ran on 6.1.1. Earlier broad follow-up results retain their actual 6.1.3 environment and are not relabelled as pinned-version runs. Final direct packages: pypdf 6.14.2, markitdown 0.1.8, yt-dlp 2026.8.19, curl_cffi 0.16.3, lxml 6.1.1. Setup/version differences are explicit in the manifest.

Original failures and skipped IDs remain in [required log](i0-attempt21-logs/required.log); follow-ups have separate logs. Permitted native/private-material skips remain NOT_RUN evidence. The unexpected initial `node not installed` skip was exercised afterward by the actual Node-dependent `test_e2e_core.py` module: **3/3 PASS**. Linux-only/cross-UID live host acceptance was not attempted; portable checks continued.

## Actual newly combined scoring

Command shape from backend:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python tests/ui26/scoring_host/combined.py \
  --private-source /Users/run176504/Documents/Codex/ui26/I0/.local/capture-producer-ref \
  --output /private/tmp/ui26-i0-attempt21/<recorded-case-root> [--test <recorded-method>]
```

The native PYTHONPATH is the previously bootstrapped `.local/i0-attempt6/native-original`; isolated profile config and all exact env are in the manifest. No private native source was committed or added to public test files. The actual native runtime resolver/provider-transport boundary points at loopback HTTP; the native `_select_agent_runtime`, named profile scope, persisted session row/key/model, SessionDB message readback, empty-tool AIAgent and Core reservation logic execute. Scoring/parser/job implementations are the accepted U08 modules, not declared-port fakes. The exact copied producer executes its real capture hook/reader, with authored MCP/watch fixtures; full transcripts and verified native MID grouping reach the real scorer before the real job's final report.

**Nine distinct cases PASS across scoped records:**

1. Real `bili_job_factory(scoring_setup=…)` → actual job/capture → three native analyses while action preference is OFF; three Core caches, zero fake POSTs; replay causes no second model call/effect. Two same-author works supply only the other exact work to one canonical event; the different author/noncanonical event has no author data.
2. Actual read-only U07 grant with preference ON: three analyses/caches; collect/follow both `source_permission_denied`; zero POSTs on first call or replay.
3. Single work: author score null, no follow; one synthetic favorite POST; cached replay repeats neither model call nor effect.
4. Native response with an extra action field fails strict parsing, persists analysis `unknown`, replay performs no new model/effect call.
5. Synthetic effect timeout after POST entry persists action `unknown`; replay uses cached analysis and does not resend.
6. Owner changes during admission: refuses before model call; reservation remains unknown.
7. Actual native session key rotates during admission: refuses before model call, real Core status unknown.
8. Native persisted model disappears during admission: refuses before model call.
9. READ grant revoked during admission: refuses before model call.

First combined run: **6 cases, 5 PASS / 1 FAIL**, exit 1. The new OFF test incorrectly expected `disabled` for an author with no evidence; existing consumer correctly returns `rating_source_pending` before action preference admission for that unknown author. Corrected to exact per-input reasons while retaining explicit denial, zero-effect, cache/model-count and author-null assertions. Only this case was rerun: **1 PASS**, exit 0. The three added actual-native authority cases each ran once: **1 PASS**, exit 0. Original failure is preserved; there was no manufactured final all-nine run. Strict scale/provenance/parser edge evidence from accepted U08 a6 is reused without re-reviewing its leaf.

Native session/model/owner/profile and actual message row IDs are checked. Core PreferencesClient and U07 use the same actual Store; no duplicate business DB is introduced. Policy thresholds **7/7**, folder **99**, content and model replies are synthetic only. Native auxiliary title generation emitted unavailable-provider warnings in the first isolated profile; no provider was configured and the observed scoring HTTP request counts remain exact. These results are engineering integration evidence, not real provider judgment or real Bili acceptance.

Private synthetic captures, native DBs and job output are retained under the manifest's five `scoring.private_roots`; `summary.json` files contain sanitized observations. Do not commit those databases, private producer copies or raw sessions.

## Remaining exact follow-ups and C0 probe

- **Legacy subscriptions fixture FAIL:** `core.tests.test_subscriptions.SubscriptionMigrations.test_v8_upgrade_preserves_all_table_definitions_and_rows` at its second row comparison, line 202: expected v17 context-event tuple omits the v20 `request_digest=NULL` column. The restored shared helper passes its exact current-schema checks; P34's 11 cases and subscription host/interface/reminder/trust consumers pass. This independent domain fixture remains unchanged for its owner/C0.
- **Legacy G2/WeCom fixture ERROR, two cases:** `test_schema18_real_ebook_pipeline_outbox_reconcile_and_no_resend` and `test_wecom_turn_enqueues_owner_and_receipt_translates_only_after_matching_channel` in `adapters/p34_host/tests/test_g2_identity_boundary.py`. Its fake adapter returns bare `{'errcode':0}`; strict actual outbox consumer does not publish the expected sent receipt. File read therefore raises FileNotFoundError. Preserve unknown/no-resend behavior; the owner must supply the current protocol ACK fixture, not relax production confirmation. No additional retry of this unchanged failure was performed.
- **C0 NOT_RUN:** Linux required CI, cross-machine/cross-UID native acceptance and actual selected Mimi/provider probe. Mac results do not satisfy those gates. Real account/threshold setup and separately authorized effects remain later user/C0 work.

[Prepared backend probe](https://github.com/mor765504-gif/assisthub/blob/69edf9acf227a06d71524c08fd9bda4fc797f785/tests/ui26/scoring_host/c0_probe.py) uses the actual selected APIServerAdapter/runtime through C0's installed bootstrap factory, a disposable current Core under a private artifact root, a synthetic permitted session, the actual capture/scorer and always-fake Bili transport. It accepts credential FD/env names only and enters native prepared secret scope; it accepts no model override. Three synthetic sources, max one reported scoring API call each, default 120-second total watchdog (max 180), durable started marker, cached replay and sanitized output. It refuses live execution if selected profile auxiliary title calls are not already bounded/disabled; C0 owns that host readiness and invocation. Factory binding requirements and the exact unexecuted CLI are in its docstring. Static compile PASS is not provider readiness proof.

C0-supplied `CI-COMPAT-luna-a1` and `REPAIR-DELTAS-luna-a1` reviews were read and reused for accepted fixes, with their original scoped PASS/overall FAIL boundaries. The latter's verified actual `gpt-6-luna high` session `01a178f6-07d2-7e10-b22e-0e7c99a27c67` is supplied C0 provenance; no model/review call was repeated.

## Final state and evidence boundaries

No new implementation/report commit, publication, STATE/receipt edit or recursive/native agent was made. Final source hashes are in manifest `working_sha256`; tested base commits remain the merged SHAs above plus the explicitly uncommitted helper/test working bytes. Existing a20 artifacts and source preimages remain intact. `git diff --check` passed in both worktrees; static compilation and one scoped final source review passed. Offline `parallel_gate.evaluate(lane='ui26', hook=True)` checked local ownership without GitHub or ledger mutation; this worker did not dispatch any other task. STOP_REQUESTED was absent at the recorded boundaries and final check.

Stop here for C0's three exact fixture follow-ups and live/Linux responsibilities. Do not turn the deferred updater fix into a UI26 gate, repeat unchanged checks, or infer required/RC/production success from this report.

Rollback is C0-owned: preserve the 16 ordinary merge commits/history and all evidence; use normal later reverts if desired, never branch replacement/reset. The sole tracked working delta is the shared helper addition; C0 can remove precisely that hunk after matching `working_sha256`. New untracked tests/reports and runtime dependency links stay reviewable and are not committed here.


C0 collection note: the three backend working files were committed locally as `69edf9acf227a06d71524c08fd9bda4fc797f785`; this does not change the tested merge baseline or upgrade the required result. Publication is deferred until the coherent batch. Referenced command logs and synthetic runtime states remain private local evidence and are not included in this documentation commit.
