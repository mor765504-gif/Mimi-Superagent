# U04 bounded CI fixture repair — run 40315115754

PASS for this local fixture repair. Required self-hosted CI remains the original
FAILED run; no remote rerun, full suite, native provider or live acceptance was
performed. Independent Luna review and Git collection/publication belong to C0.

## Change and ownership

Only backend `core/tests/test_ui26_mimi_tasks.py` changed, in
`U04/.local/backend`. Its bootstrap now finds the pending fragment's complete SQL
(trimmed at the edges) in the actual `Store.MIGRATIONS` registry. When registered,
it checks the real database `schema_meta.schema_version` covers that migration
and leaves installation to the real Store. Otherwise it executes the pending
fragment without changing schema metadata. In the frozen integrated Core the
matching migration is `schema_v23.sql`; the feature-only baseline has no match.

This is not a table-exists guard. SQL errors remain errors; a changed fragment
that does not match registered SQL is not silently treated as installed. No
product SQL, Store, SCHEMA_VERSION, assertions, skips or success receipts were
changed. All eight business tests and every helper method other than `setUp`
are AST-identical to the fixed input. Persistence/restart, retries, source event
identity, native event preservation, scope denial and conflict checks remain.
U22/U24 and their limits/timer/read/vote assertions were not edited or rerun.

The lab additions are this report directory and
`tests/features/mimi_tasks/ci_registered_migration_check.py`, which captures the
bounded reproduction. Earlier untracked U04 evidence was preserved.

## Exact inputs and copy boundary

- Actual own UI start: `6da6e2c6cfe40cc12cc1864680a16730342a637a`.
- Actual own backend start: `2711a7572ab56ee08a8f92b436d7b38478ca2ada`.
- Separate frozen CI backend input: `9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`.
- Separate frozen CI UI input: `1e9e47f43be13a103df52e544c2fa810c91683f7`.
- Read-only input paths: `../.ci-fixed/backend-9f32`, `../.ci-fixed/ui-1e9e`.
- Adjacent manifest SHA-256:
  `3d748b34e5aabbf96594945064b8813dafc701a94f462738eaf2130d4d82159c`.
- Fresh combined workspace: `/private/tmp/ui26-u04-ci40315115754-ynj6upkt`.

Both archives were copied with `shutil.copytree(..., symlinks=True)` and their
complete path/type/content-or-link-target inventories compared before testing.
Two backend symlinks and one UI symlink were preserved. After all tests the copy
diff was exactly backend `core/tests/test_ui26_mimi_tasks.py`; UI had no changes.
Both immutable input inventories and the private original log/grouped JSON hashes
were unchanged. Their exact hashes and the inventory digest algorithm are in
[receipt.json](receipt.json) and the support script. Private CI raw logs were not
copied into this delivery.

The repaired combined workspace is **9f32 + the declared test-only patch**, not
the unchanged 9f32 commit. The original and repaired test SHA-256 values are:

- Before: `a9218dfd32690207bc2bf0898c246d042c38e060f05db23b76689b4ec0e534d0`.
- After: `225454c9613813ff2a6914e49472e1a8cd478722f75f24a86be006fbd910389e`.

## Commands and observed results

From `/Users/run176504/Documents/Codex/ui26/U04`:

```sh
test ! -e ~/.control-plane/failover/STOP_REQUESTED && PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python tests/features/mimi_tasks/ci_registered_migration_check.py
```

Exit **0**. The evidence directory is intentionally create-only: another run must
use a separate output directory rather than overwrite these original results.
The actual subprocess command was identical in each case:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -m unittest discover -s core/tests -p test_ui26_mimi_tasks.py -v
```

| Result | Input/cwd | Exit | Observation |
|---|---|---:|---|
| FAIL, expected RED | Fresh combined `...-ynj6upkt/backend`, unchanged test | 1 | 8 errors: `table ui26_event_tracking already exists` |
| PASS | Same fresh combined Core, only declared test patch overlaid | 0 | All 8 original tests executed successfully |
| PASS | `U04/.local/backend`, actual own pending-fragment baseline + test patch | 0 | All 8 original tests executed successfully |

Exact cwd, isolated environment, command arrays, log hashes and test hashes are
recorded separately for each execution in [receipt.json](receipt.json). Logs:
[original reproduction](combined-before.log), [combined repaired](combined-after.log),
[own pending baseline](pending-after.log). Patch: [repair.patch](repair.patch).

`git -C .local/backend diff --check` exited **0**. A scoped diff review confirmed
only the test import/bootstrap changed; no Git mutation was performed.
STOP_REQUESTED was absent at start, before copy/overlay/test stages, after the
reproduction and during final verification.

## Fixture boundary and handoff

These are macOS 15.3.1 arm64 local checks using the requested existing Python
runtime, real Core Store migrations and temporary SQLite databases. Trusted
test identity is the existing `owner-a/personal` binding; normal personal account
setup is outside this fixture failure. No fixture result is a provider, UI,
Linux/self-hosted CI or production acceptance claim.

C0 can collect the single backend test delta and the scoped lab evidence. Keep
the original failed required-suite run and its private logs unchanged. Independent
Luna review is NOT_RUN by this worker. No Git mutations, SSH, credentials,
outbound operations, workflow/runner/branch-protection changes or STATE edits
were performed. Rollback is the inverse of [repair.patch](repair.patch); no
product/database rollback is needed for a test-bootstrap-only change.
