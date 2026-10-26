# I0 attempt24 — exact finite collection repair

**PASS locally: unchanged public-extract workflow runner 10/10; existing required runner, whole module 11/11.** Both executions include the actual extracted CLI offline lifecycle. Red collection failure is retained. No further test execution followed these passes.

## Fixed baseline and scope

- UI HEAD: `6bff631ad9f8b87b457c709e2a838d9c5b656403`.
- Backend HEAD: `901d2f0117e153fa518125e0681a825e4b1a3d34` plus the uncommitted test-organization patch below. Neither HEAD changed.
- Sole source change: `.local/backend/deploy/mimi_cli/tests/test_public_extract.py`. Evidence/report files use the authorized `tests/features/i0_ci_closure/i0-attempt24*` prefix.
- Reported remote run `40369533468`, Mac job `121736220094`, is C0-supplied context; this worker performed no remote lookup or execution.

`PublicExtractTests` retains all ten original test names/IDs. The new UI26 regression, `test_current_core_foundation_closure_is_finite_without_ui_activation`, belongs to ordinary discoverable `CoreFoundationClosureTests`. Both TestCases reuse the non-TestCase `_PublicExtractFixture`, containing only the unchanged `setUp` and `source_fixture` methods. Neither class inherits the other's tests.

All eleven test methods and both fixture methods have identical ASTs before/after. Only class boundaries/bases changed: one replaced class header and two added class headers. No assertions, imports, runtime/payload/migration behavior, expected sets, loader filters, skips, xfail or workflow policy changed. [Exact patch](i0-attempt24-backend.patch), [scoped review](i0-attempt24-review.json).

## Actual commands and outcomes

The evidence launcher extracts the existing Python here-doc from `.local/backend/.github/workflows/public-extract.yml` verbatim. Its class selection, ten expected IDs, Python 3.11 assertion, count/set checks, actual test execution and no-skip result checks are unchanged. The generated copy is [finite-workflow-runner.py](i0-attempt24-logs/finite-workflow-runner.py). The workflow runtime JSON input is honestly labelled `local_settled_a23`, not hosted/remote CI evidence.

From I0, in this order:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/i0_ci_closure/i0-attempt24-run.py red
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/i0_ci_closure/i0-attempt24-run.py green
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/i0_ci_closure/i0-attempt24-run.py module
```

| Phase | Actual exit | Collected / executed | Observed result |
|---|---:|---|---|
| Before source edit | 1 | 11 / 0 | `RuntimeError: finite test collection mismatch`; expected ten original IDs, extra closure test in original class |
| After source edit, exact workflow runner | 0 | 10 / 10 | All original ten PASS; no failures, errors, skips, expected failures or unexpected successes |
| Whole module, existing required runner | 0 | 11 / 11 | 11 PASS, 0 skipped, 0 failed/errored |

Recorded command durations are 0.079s, 4.700s and 7.416s respectively. These are local subprocess observations, not application-opening measurements.

The module phase runs the existing command from backend root:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python .github/scripts/run_required_tests.py deploy/mimi_cli/tests/test_public_extract.py
```

[Sanitized full argv/environment/exits and source/log hashes](i0-attempt24-commands.json), [launcher](i0-attempt24-run.py), [red result](i0-attempt24-logs/red/result.json), [red traceback](i0-attempt24-logs/red/tests.log), [green result](i0-attempt24-logs/green/result.json), [ten-test execution log](i0-attempt24-logs/green/tests.log), [whole-module runner output](i0-attempt24-logs/module/command.log).

## Runtime and actual lifecycle

Reused the settled a23 Python/runtime and literal a21 environment recipe used by a23: `/private/tmp/ui26-i0-a5-runtime`, Python 3.11.16 on Darwin arm64; synthetic HOME `/private/tmp/ui26-i0-attempt21/home` and TMPDIR `/private/tmp/ui26-i0-attempt21`; existing installed dependencies only. `npm_config_offline=true`, `npm_config_update_notifier=false`, `PIP_NO_INDEX=1`, telemetry disabled. Each child receives the explicit recorded environment, closed stdin, a new process session and umask `0022`. The required runner adds its existing `LINK12_NATIVE_CORE=1` unchanged. No dependency installation or adjustment occurred.

Both passing executions actually extracted 260 payload files and ran extracted-origin verification, install, installed-origin verification, doctor, status, seed, backup, snapshot verification, offline restore, existing-target refusal and uninstall. Successful lifecycle operations exit 0; doctor/status deliberately exit 1 for missing-provider degraded state and existing-target restore deliberately exits 1 for refusal. The unchanged lifecycle assertions accepted these intended results. Data preservation, receipt preservation and unchanged extracted source were observed; runtime activation remains false. [Per-phase lifecycle paths and exact child exits](i0-attempt24-review.json); complete child command/output logs are retained under the corresponding `i0-attempt24-logs/{green,module}/lifecycle/` trees. No live provider, scoring, goal/U26 or production operation was repeated.

## Adjacent closed collection and handoff

Inspected only the relevant installed-student selection: it uses `loadTestsFromNames(expected)` for five explicit methods in `test_installed_student.InstalledStudentTests`. All five selected methods remain present. This test-file reorganization does not enter that selection; no additional closed-collection conflict from this change was found. Installed-student execution was not performed or claimed.

Scoped diff review PASS: all 13 method ASTs unchanged, original class has ten tests, closure class has one, fixture has zero; both repositories' `git diff --check` exit 0; backend's sole tracked changed path is the authorized test file, UI has no tracked changes. STOP_REQUESTED was absent at start, before executions, after each execution and at final review. No Git mutation, GitHub/CI/SSH/provider/credential operation, recursive agent, Superpowers, STATE write or production effect occurred.

The a23 full Mac result remains **FAIL: 3,835 collected, 3,756 PASS, 30 allowed skips, 49 ERROR, exit 1**. C0's separately recorded same-candidate U17 3/3 and engineering 208/208 passes remain separate evidence; neither was rerun or changed. C0's actual scoring/cache and goal/U26 evidence was untouched. No full-suite rerun occurred.

Local requested repair is complete. C0 owns collection, short review, publication and necessary current-head CI. This report claims no remote CI, Linux, RC or production acceptance. To roll back this repair, reverse only the attached test-organization patch; preserve red/green evidence and prior failures.
