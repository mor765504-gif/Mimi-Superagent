# U22 bounded registered-migration fixture repair

The owner Core file now passes on both its real pending-fragment baseline and
the fresh combined Core copy. Only test bootstrap changed; no product code,
SQL, Store, schema version, business test or assertion was removed or weakened.

## Inputs and scope

Original required run **40315115754 FAILED** at backend
`9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`. Engineering Mac/Linux jobs passed;
required suites failed. This is not a billing/NOT_RUN diagnosis.
The original private `ci-40315115754-failed.log` and `-grouped.json` remain at
`~/.control-plane/lanes/ui26/results/private/`; their SHA-256 values are recorded
in [inputs.json](inputs.json), and their contents were not copied into this delivery.

Immutable archive inputs, never written:

* Backend: `/Users/run176504/Documents/Codex/ui26/.ci-fixed/backend-9f32`, SHA above.
* UI: adjacent `ui-1e9e`, `1e9e47f43be13a103df52e544c2fa810c91683f7`.
* Supplied owner start references are separately UI
  `20e044403ad51e4ddc155c3a0179b4dcbf0ec493` / backend
  `64c6e9712dd5d3d51aa168363150a02950fa8b11`; they are not the frozen CI baseline.
  Commit identities come from the supplied brief/archive manifest, without Git mutation.

Fresh combined working copy:
`/private/tmp/ui26-u22-ci-40315115754-a5/{backend,ui}`. Entire archives were copied
with `shutil.copytree(..., symlinks=True)`. The repaired backend is explicitly
**9f32 input plus the declared test overlay**, not an unchanged-SHA checkout.
[scope-checks.json](scope-checks.json) compares all 2772 backend / 1760 UI file
and symlink entries: the only backend delta is
`core/tests/test_ui26_routines_guard.py`; UI is identical and symlinks are preserved.
This includes unchanged U04 persistence/retry/source-identity and U24 read/vote
idempotency tests, all product files, and native timer support.

## Repair

Owner edit: `.local/backend/core/tests/test_ui26_routines_guard.py`.
Import `MIGRATIONS` from actual Core. At bootstrap, identify registration by the
exact SQL fragment content, including I0's renamed versioned migration. If
registered, assert the real `schema_meta.schema_version` covers that migration
and rely on Store's actual effects. If unregistered, execute the original pending
fragment. No table-existence skip, fabricated old version or DDL fallback was added.
SQL identity is deliberately strict; a changed or partially registered fragment
is not silently accepted. All 18 business test bodies and all other test-file
AST nodes except the import/bootstrap are unchanged.

## Actual verification

macOS arm64, existing `/private/tmp/ui26-i0-a5-runtime/bin/python`, Python 3.11.16.
All commands below ran from `/Users/run176504/Documents/Codex/ui26/U22`:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python tests/features/routines_guard/repair5/run_case.py combined-red /private/tmp/ui26-u22-ci-40315115754-a5/backend /private/tmp/ui26-u22-ci-40315115754-a5/ui
/private/tmp/ui26-i0-a5-runtime/bin/python tests/features/routines_guard/repair5/run_case.py combined-green /private/tmp/ui26-u22-ci-40315115754-a5/backend /private/tmp/ui26-u22-ci-40315115754-a5/ui
/private/tmp/ui26-i0-a5-runtime/bin/python tests/features/routines_guard/repair5/run_case.py owner-pending-green .local/backend /private/tmp/ui26-u22-ci-40315115754-a5/ui
/private/tmp/ui26-i0-a5-runtime/bin/python tests/features/routines_guard/repair5/verify_scope.py
```

| Check | Exit | Actual result | Evidence |
|---|---:|---|---|
| Unmodified combined file | 1 | FAIL: 18 errors, duplicate `ui26_routines` table | [red log](combined-red.log), [exact command/hash](combined-red.json) |
| Repaired combined file | 0 | PASS: 18/18 | [green log](combined-green.log), [exact command/hash](combined-green.json) |
| Repaired owner pending file | 0 | PASS: 18/18 | [pending log](owner-pending-green.log), [exact command/hash](owner-pending-green.json) |
| Scope and real Store state | 0 | PASS: exact one-file overlay; unchanged inputs/assertions; real terminal survives reopen | [scope/state/commands](scope-checks.json) |

Each suite runner executes only `python -m unittest discover -s core/tests -p
test_ui26_routines_guard.py -v` with explicit Core `PYTHONPATH`, copied
`UI26_LAB_ROOT`, and bytecode writes disabled. JSON receipts retain actual cwd,
argv, environment overrides, exit and log/test hashes. `combined-red` describes
the preserved pre-overlay run; its runner would test the current file if invoked again.

Real state probe: owner has no registered fragment, actual schema version **19**
before/after restart; combined has registered fragment **32**, actual version
**35** before/after restart. Both have all three real routines tables, persist a
real terminal event across reopen, and pass SQLite foreign-key checks. Versions
were observed, never patched or downgraded. The full file retains and passes the
20-run/30-day, duplicate-event, recovery, undo, authorization and timer-source checks.

Fixture boundary: actual current Core Store, migrations, RoutineService and
Hermes/timer adapters run against disposable SQLite. Only third-party job/result
and systemd command replies use the file's existing explicit fixtures. There was
no native provider, real timer, personal-account binding or outbound execution.
Existing [native timer evidence](../repair3/REPORT.md) and
[Linux harness repair](../repair4/REPORT.md) retain their original baselines;
they are not relabeled as this candidate's native execution.

## C0 collection and remaining gates

Collect the single backend file or [backend-scoped.patch](backend-scoped.patch)
and this report/support evidence directory. Candidate test SHA-256:
`392491457e1b9b53a13c86824bdf4f7730d6a490a486e5935a9921042a3c1e87`.
Patch SHA-256:
`3977c6cb43cb8b7726d183acdd4be887c4a2fb5c8004db2b7534bed3db3582f3`.
The preserved preimage is [test_ui26_routines_guard.before.py](test_ui26_routines_guard.before.py).
Rollback replaces only the edited bootstrap/import with that preimage.

The scoped diff was reviewed once against its preimage and actual migration
registration. Independent Luna review, C0 commit/push and Linux required-CI
revalidation remain pending. No full suite or native provider was rerun; this
local repair does not turn the original required run green or grant RC acceptance.
No Git mutations, SSH, credentials/provider/production changes, agents, STATE,
workflow, branch protection or runner changes were performed. STOP_REQUESTED
was absent before/after execution and at final scope verification.
