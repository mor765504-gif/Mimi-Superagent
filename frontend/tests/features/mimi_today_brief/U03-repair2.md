# U03 directed repair 2

Result: owned repairs implemented and locally verified; **full Core gate remains
FAIL** on the retired-origin snoozed count. A tested one-line registry proposal
is ready for C0, but the worktree registry is outside this allocation and remains
unchanged. No independent Luna, RC, browser or production acceptance is claimed.

## Source and dependency identities

- Lab base: `9644e18912d184d9a63f635760b53b94915b5f1c`.
- Backend base: `7179d2fcbe612c3733a14341b5924bb58367a957`.
- I0 dependency: `86ba4fc0ad3d0dda5fa85462c60ab925caf45962`; tests import its
  actual `server.app` and `server.shared.transport` through the existing harness.
- HEAD/ref identities were read directly from non-secret metadata, without any
  Git command. Tests exercised modified worktree files, not a new committed SHA.
- Python 3.9.6, Node v26.10.0; existing Python 3.11.16 runs the PR374 checker.
- [Before identities](evidence/repair2/source-before.json) and
  [tested file/dependency hashes](evidence/repair2/source-tested.json) bind the
  source evidence, including actual Core registry/tasks/projections/store/contracts,
  renderer, I0 transport/app, prompt and original PR374 checker patch.

## Exact reproduction and repair

1. Whole-Core unavailable return and native registry reader exception both lost
   `canonical_snapshot_unavailable` and `2026-10-25T23:30:00+00:00`. In this actual
   worktree the missing-section helper already says `unavailable`, rather than
   Luna's reported `unknown`, but substitutes `source returned no object` and
   `as_of=None`. A plain socket exception also loses its original section error.
   These are recorded as failing assertions, not inferred from source alone.
   `adapter.py` now retains the native unavailable envelope in `ApiError.details`
   and projects its status/error/as_of to tasks, waiting, schedule and actions.
   A transport exception with no source clock keeps `as_of=None`. Partial Core
   failures retain the other Core sections' own states. Feed, goals and morning
   keep their independently supplied status, error and source timestamps.
2. Canonical `get_brief` admitted `origin="moodle"`, then stripped origin before
   Today. `brief.py` now excludes that exact origin before field projection and
   available-origin counts in both canonical and legacy modes. Manual, Gmail and
   Hermes rows whose titles mention Moodle remain visible. No task, event,
   observation, interpretation receipt or other Core record is deleted/rewritten.
   The tests compare full isolated-store dumps before/after reads.
3. The stronger real-producer regression seeds Moodle source observations, runs
   actual `sync_source_tasks`, mixes retained origins in every task bucket, then
   calls actual registry `get_brief`. It exposed a further interface gap:
   `tasks.open_tasks` defaults to stripping origin from snoozed rows, upstream of
   `brief.py`. Overdue/today rows and upcoming/undated counts are fixed; snoozed
   still returns **4 instead of 3** for one retired + three retained tasks.
   This failing assertion is retained unchanged.

## C0 integration action

The concrete proposal is
[registry-snoozed-origin-proposal.patch](../../../.local/backend/tests/ui26/mimi_today_brief/registry-snoozed-origin-proposal.patch):

```diff
-            tasks = _tasks.open_tasks(conn, now)
+            tasks = _tasks.open_tasks(conn, now, include_snoozed=True)
```

This passes existing task metadata to the brief's owned projection before it
strips fields. It changes neither the general `get_tasks` reader nor Core data.
`registry.py` is not an allocated file, so only the proposal was written under
the owned backend tests directory. The separate candidate command below applies
the exact patch in a temporary source file, loads that registry against the same
Core dependencies and runs the unchanged 13 checks. Candidate registry SHA-256:
`c45e431b8bc24314fc86542ce17f78c839e399f48bc1f16f854df3b12824e61b`.
Its PASS does not override the actual worktree's FAIL.

C0 should apply this interface change with its owner's authority, collect these
owned repairs, rerun the normal Core command and obtain its independent Luna
recheck. No permission or broader write authority was inferred here.

## Commands and observed exits

All commands use the lab root unless a different cwd is stated. Test processes
set `PYTHONDONTWRITEBYTECODE=1`; Core commands additionally set `PYTHONPATH=.`.

| Stage | Command | Exit / actual | Evidence |
|---|---|---|---|
| FAIL before repair | `python3 -m unittest discover -s tests/features/mimi_today_brief -p 'test_repair2.py' -v` | 1; outage error/time assertions and leaked task row fail | [red-adapter.log](evidence/repair2/red-adapter.log) |
| FAIL before repair, cwd `.local/backend/core` | `python3 -m unittest tests.test_ui26_mimi_today_brief.RetiredOriginTest -v` | 1; both listed buckets, three counts and pending count fail | [red-core.log](evidence/repair2/red-core.log) |
| PASS actual worktree | `python3 -m unittest discover -s tests/features/mimi_today_brief -p 'test_*.py' -v` | 0; 19 tests, including all original tests and exact PR374 checker with its 7 upstream assertions | [adapter.log](evidence/repair2/adapter.log) |
| PASS actual renderer/actions | `node --test tests/features/mimi_today_brief/test_frontend.mjs` | 0; 7 tests | [frontend.log](evidence/repair2/frontend.log) |
| **FAIL actual worktree**, cwd `.local/backend/core` | `python3 -m unittest tests.test_tool_brief tests.test_ui26_mimi_today_brief -v` | 1; 13 tests, sole failed subtest is snoozed count 4 != 3 | [core.log](evidence/repair2/core.log) |
| PASS separate proposed source candidate | `python3 tests/features/mimi_today_brief/check_repair2_registry_candidate.py` | 0; same 13 tests, registry source verified unchanged afterward | [registry-candidate.log](evidence/repair2/registry-candidate.log) |
| PASS Core → adapter → actual HTML renderer | `python3 tests/features/mimi_today_brief/check_repair2_renderer.py` | 0; native outage error/time render in all three visible Core sections, independent Feed works, controls remain; retired row absent while manual Moodle title remains | [renderer-smoke.log](evidence/repair2/renderer-smoke.log) |

Machine-readable commands/cwds/exits for the first five checks:
[red commands](evidence/repair2/red-commands.json),
[post-repair commands](evidence/repair2/commands.json).
The final two scripts are executable evidence of their own exact candidate/smoke
procedure. No assertion was reduced, test skipped or failure swallowed.

## Changed paths and review

Production changes: `server/features/mimi_today_brief/adapter.py` and
`.local/backend/core/assisthub_core/tools/brief.py` only.

Regression changes: new `tests/features/mimi_today_brief/test_repair2.py` and
additive `.local/backend/core/tests/test_ui26_mimi_today_brief.py` coverage.
The two check scripts, report, raw evidence and proposed registry patch are under
the assigned test paths. [Scoped source diff](evidence/repair2/scoped-source.diff)
was reviewed once against the captured initial files; source metadata, counts,
unchanged source records and independent error paths were checked directly.

No UI controls, root/shared registration, schema, other-owner source, production
configuration or credential was changed. No Git command, commit/push/merge,
delegation, Superpowers, provider operation or external send was performed.
STOP_REQUESTED was checked before significant reads, writes, checks and closeout.
CLI owns publication of this final report; no control-plane report was written.

Original PR374 provenance remains `b3cf0b6f4968a3965933b536a1b36d4b7fe37c36`.
The existing morning prompt and exact upstream checker patch were left unchanged;
both lab/backend patch copies retain SHA-256
`a04120ca4a5399a5487ce20a3971cff25fe765aab8bb676f267c93b5a03b5500`.
Local checker evidence does not establish PR374 merge or deployment.

## Evidence levels and remaining limits

- Isolated real Core: actual Store, source projection, canonical registry,
  read-only dumps and native outage envelope exercised on temporary databases.
- Adapter/provider contract fixtures: independent Feed/Goal/job states exercised;
  current U23/U24/U22 producers and host bindings were not pinned or live-tested.
- Actual JS renderer/actions: local automated HTML and action checks; no browser
  layout/responsive or final mounted UI acceptance was performed in this repair.
- Full worktree Core gate remains FAIL until the snoozed-origin interface fix
  lands. No sample-success fallback or temporary candidate is counted as that fix.
- C0 integration, independent Luna recheck, live calendar readback, actual cron
  execution, external-provider operations and production remain unverified here.

Rollback: revert only these scoped source/test changes; preserve Core records and
all original evidence. The registry proposal has no worktree effect to roll back.
