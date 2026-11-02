# I0 attempt18: bounded shared CI repair

Original self-hosted run `40315115754` failed Required suites; Mac/Linux engineering jobs passed. This was an executed suite failure, not billing/NOT_RUN.

A and B pass the affected local checks. C has a concrete, unapplied workflow proposal and passing dependency smoke. **Overall CI closure remains FAIL**: the unchanged GU suites expose 11 identity-fixture errors after dependency pairing. The broader packaging probe also preserves seven failures and three existing optional legacy skips. No Git mutations or remote rerun occurred; C0 collects/pushes and arranges independent Luna review.

## Inputs and reproducibility

- Actual working start: UI `0cd28bdeb48f59c2af9b4e541b619bda9a454e13`, backend `ab7acb46ef622bf93a6e9087f1323ca26f67fc87`.
- Separate frozen CI baseline: backend `9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`, UI `1e9e47f43be13a103df52e544c2fa810c91683f7`, adjacent `.ci-fixed/manifest.json`.
- Fresh reproduction: `/private/tmp/ui26-i0-attempt18/{backend-9f32,ui-1e9e}`. Copies preserve symlinks. The UI `.local/backend` link is explicitly rebound to the copied backend. Only the eight declared backend repair files are overlaid. Their pristine actual-start bytes match the frozen baseline. **This reproduction is frozen inputs plus declared fixes, not unchanged SHA.**
- [inputs.json](inputs.json) records exact file hashes, full frozen-tree fingerprints, symlinks, overlay paths, unchanged baseline declarations, tested consumer hashes, and original private CI log/grouped hashes. Original private CI files stay in `~/.control-plane/lanes/ui26/results/private/`; their contents were not copied into deliverables.
- Python: existing `/private/tmp/ui26-i0-a5-runtime/bin/python`, CPython 3.11.16, macOS ARM64. Local renderer uses Node `v26.10.0`; Node22 is not locally proved. The proposal retains the already configured Node22 CI step.

## Changes and purpose

**A — finite payload closure.** `deploy/mimi_cli/payload.py` adds the literal `REGISTERED_CORE_FILES`: `ui26_task_restore.py` and each registered SQL `schema_v20.sql` through `schema_v35.sql`. Store needs those SQL files; current `tasks.py` imports task restore. Task restore's Core imports (`tasks`, `day_plans`, `events`, `waiting`, subscription service/reminders) are already in the fixed Student distribution. No additional third-party dependency is needed.

The 173-path Student baseline and ten old foundation paths are byte-for-byte unchanged as declarations. Twenty-four explicitly named UI source siblings/fragments are recognized in a checkout but excluded from distribution. Unknown Core files still refuse. No UI host bindings, capabilities, runtime activation, origin checks or private paths are added. The trusted extractor receives only the new literal tuple name. Dependent finite-selection, school-closure, public-extract and installed-inventory tests receive the same explicit dependency membership. Public inventory is now exactly 260 source files / 266 compiled destinations; exact membership, duplicate detection, unknown-source refusal and byte equality remain asserted.

**B — historical migration fixtures.** Only tests change. v18→v19 and v19→v20 scenarios use the real Store with a test-scoped historical migration registry/version. Historical v18 context rows/events are inserted in their actual historical shape, without calling current digest-dependent context APIs. Exact v17/v18 context DDL is checked separately from the explicit v20 nullable digest/check delta. Old rows, FK/integrity checks, rollback and read/write refusal remain checked; the v18 reader/writer refusal additionally verifies unchanged DB bytes. Current upgrades/reopen still assert the current registered version (35), including persisted replay behavior. Product DDL, Store registration, context behavior and `SCHEMA_VERSION` are untouched.

**C — paired dependency proposal only.** [i0-attempt18-ci-dependency.patch](../../../contracts/common/i0-attempt18-ci-dependency.patch) targets backend `.github/workflows/convergence-tests.yml`. It checks out public `mor765504-gif/mimi-ui-integration-lab` at accepted UI `1e9e47f43be13a103df52e544c2fa810c91683f7`, links its `.local/backend` to the executing backend checkout, and supplies `UI26_LAB_ROOT`, `UI26_U13_ROOT`, `UI26_I0_ROOT` for Required suites. It uses the actual validator and action mount. Dry-run and parsed semantic comparison pass; original steps, required names, permissions, triggers and runner logic are preserved. Actual workflow YAML remains unchanged. C0 must obtain the existing workflow-rule override before applying it.

The [source patch](../../../contracts/common/i0-attempt18-source.patch) captures exactly the eight backend changes for C0. `probe_pairing.py` is an independent local dependency probe, not a replacement for GU tests: real current Store, native validator, Core repository, U25 authorizer, U14 service/mount; only native history and send transport are synthetic in-memory leaves. Pending identity remains inert, canonical binding enables controls, state reaches the action request, replay sends once, forged client identity refuses. No native service/external delivery is claimed.

## Actual checks

[results.json](results.json) contains every exact command, cwd, environment, exit, log hash and result summary. [logs/](logs/) contains this attempt's synthetic scoped outputs, including preserved failures.

| Check | Observed result |
|---|---|
| Frozen original migration subset | exit 1; 9 tests, 5 failures + 1 error |
| Frozen original public-extract/finite-selection subset | exit 1; 15 tests, 5 failures |
| Current migration/context modules | exit 0; 50 tests, no skips |
| Current public extraction/offline installed lifecycle, finite selection and school closure | exit 0; 20 tests, no skips |
| Dependent recovered Lark consumers | exit 0; 16 tests, no skips |
| Frozen plus own fixes, all above plus unchanged GU modules | exit 1; 99 tests, 11 GU errors; no skips |
| Actual current UI/backend GU suites after pairing | exit 1; 13 tests, 11 errors |
| Dependency smoke, current pair and frozen plus own fixes | each exit 0; genuine validator/mount/Core, synthetic native transport leaves |
| Proposal semantics + literal installed inventory | exit 0; 260 unique expected paths; full native Hermes test NOT_RUN |
| Broader packaging/lifecycle probe | exit 1; 144 tests, 5 failures + 2 errors + 3 existing optional legacy skips |
| Failure-cause diagnostic | exit 0; alias mismatch and missing trusted adoption reproduced |

The observed payload-source rejection and finite-selection missing-module failures are resolved in the affected probes by closure, not skips. The broader check is deliberately recorded as FAIL, never aggregated into a green required-suite claim.

## Remaining failures and next owner actions

1. `core.tests.test_ui26_gu_renderer` (3 errors) and `core.tests.test_ui26_gu_actions` (8 errors): fixtures send wire message `m1` without canonical native identity or a real membership authorizer. The current renderer keeps those records pending, so Core correctly has no saved `m1`. Errors are `NoneType` access or `UI history not found`; dependency absence is resolved. Exact names are in `results.json`. U13/U14 owners need current canonical-identity/history fixtures; their sources/tests were not changed here.
2. `deploy.mimi_cli.tests.test_foundation.ConfigTests` (2 errors): fixtures index projections using `/tmp/...`, while `safe_path` returns `/private/tmp/...` keys on macOS. Preserved unchanged.
3. `deploy.mimi_cli.tests.test_update.UpdateTests` (5 failures): setup initializes a current Store directly, without host-memory authority/control continuity. Current preflight rejects the existing DB with `memory_trusted_adoption_required`; the child exits 2, and rollback/publication assertions are consequently not reached. No adoption override or product weakening was introduced. Repair requires an explicitly current host-lifecycle fixture, outside this attempt's eight-file fix set.
4. Three pre-existing optional legacy tests lack explicit `12558` source fixtures. No skip list or test selection was changed. Full pinned native Hermes verification, local Node22 proof, Linux required rerun and independent Luna review remain NOT_RUN.

Scoring production/tests, source-capture ref, other owners' test files, U13/U14 code/tests, actual workflow, STATE, branch protection, runner/provider/credentials and production remain untouched. STOP_REQUESTED was absent at start, during work and final audit. Rollback: revert the exact eight-file source patch and remove this attempt's proposal/evidence; no schema/data/service rollback is necessary.
