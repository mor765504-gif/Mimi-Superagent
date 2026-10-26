# U22 directed repair 2

Local repair/checks: PASS. Independent Luna recheck, combined RC and production acceptance: NOT_RUN, C0-owned.

Baseline: lab `f816f5c8d0450cf15c867e681c03ace521c125d6`; backend `bf0211c91adc09617163010109a387b2ba94ccfb`. Local branch ref files matched those identities before changes (read directly, no Git commands). Candidate is these uncommitted scoped files. Requested execution identity is gpt-6.1-sol high; runtime/dispatch provenance must be verified by C0, not inferred from model self-report.

## Semantics and repair

Task card `required_contracts` promises a reminder at decision run_count+20. IMPLEMENTATION.md sections 5/8 separately require the twentieth additional run and a decision-relative 30×24h snooze. Luna's finding is reproduced, not refuted. The old `_view()` additionally required generic three-day inactivity after either explicit boundary. Existing boundary tests overrode inactivity to zero.

Changed only backend product `core/assisthub_core/ui26_routines.py`: preserve initial count/inactivity eligibility, while an expired snooze or reached keep threshold independently makes the explicit policy due. Enabled-source and known-count gates, pause suppression, first-terminal recording, provider/job identity, SQL/persistence, adapters and restart handling remain unchanged. No schema or shared registration change.

Changed backend `core/tests/test_ui26_routines_guard.py`: add three default-policy controlled-clock regressions. No previous tests/assertions were removed or reduced; no direct SQL count/state fabrication. Run counts come from unique terminal records, and views use successful result-load tokens and acknowledgement.

- Initial trigger: 19 old runs do not prompt; 20 with a recent view do not prompt; three days minus 1 microsecond does not prompt; exactly three days prompts. A successful view clears this initial prompt.
- Keep: start at 20 actual unique terminals and initial inactivity trigger; choose keep, storing threshold 40. Deliver 19 additional success/failure terminals through RoutineConsumer, replaying each without extra count. At count 39 successfully view the result, then restart. One second later deliver the twentieth additional terminal (cancelled) through the consumer: count 40, should_prompt true, persisted prompt. Replay does not count again; another restart preserves decision/count/prompt and due state. Provider/job remains hermes/native-1 throughout.
- Snooze: choose snooze after the initial default trigger. View a result at decision+720h−1 microsecond; restart, still suppressed. At exactly decision+720h host consumer tick prompts despite that recent view; another restart preserves the prompt.

## Commands, observed results and evidence

Run from `/Users/run176504/Documents/Codex/ui26/U22`. The runner captures combined stdout/stderr and preserves each actual child exit code. Logs and manifests are in this report's directory.

Reproduction before product repair:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.local/backend/core:.local/backend/core/tests python3 -m unittest test_ui26_routines_guard.RoutineTests.test_default_initial_trigger_keeps_count_and_inactivity_requirements test_ui26_routines_guard.RoutineTests.test_default_keep_20th_unique_terminal_recent_view_and_restart test_ui26_routines_guard.RoutineTests.test_default_snooze_exact_30x24h_recent_view_and_restart -v
```

FAIL, exit 1: initial rule passes; keep +20 and snooze expiry each fail at `assertTrue(actual['should_prompt'])`. Raw output: [red.log](red.log). This is the expected baseline reproduction, not a remaining candidate failure.

After repair:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.local/backend/core python3 -m unittest discover -s .local/backend/core/tests -p test_ui26_routines_guard.py -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.local/backend/core python3 -m unittest discover -s tests/features/routines_guard -p 'test_*.py' -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.local/backend/core node --test tests/features/routines_guard/frontend.test.mjs
```

- PASS, exit 0: 18 Core tests, [core.log](core.log). Evidence: real Core service/Store, temporary SQLite, controlled clock, real RoutineConsumer; Hermes/result fixtures and injected systemd command responses. Includes existing dedup/conflicting replay, authorization, pause/undo, unknown-count and lost-reply recovery checks.
- PASS, exit 0: 5 API tests, [api.log](api.log). Evidence: actual I0 App, U22 adapter, CoreClient/protocol and Core; isolated localhost HTTP and Unix socket servers; remote authorities are fixtures.
- PASS, exit 0: 2 frontend contract tests, [frontend.log](frontend.log). Evidence: actual feature/quota modules and frozen original renderers with fixture context/HTTP. No fresh browser observation claimed.
- PASS, exit 0: Python `ast.parse` on the two changed Python files, plus added-line trailing-whitespace check of the scoped unified diff. Scoped source/test diff reviewed once: [scoped.patch](scoped.patch).

Full tested product/test/dependency SHA-256 identities, Python/Node/macOS versions, commands and exits: [verification.json](verification.json). Pre-repair identities: [baseline.json](baseline.json). The original delivery logs/manifest remain untouched and retain their earlier evidence scope.

## Remaining limits and handoff

No project Git command, commit/push/merge, native/recursive delegation, Superpowers, external provider operation, production operation, credential change or external send was performed. STOP_REQUESTED was absent before reads, edits, test stages and final handoff. All new reports/logs are under own `tests/features/routines_guard/repair2/`; only the two allocated backend files changed outside it.

C0 must independently recheck, collect and integrate this repair. Real Hermes terminal callback/history, periodic host tick, result reader, monitor producer mapping, I0 migration/IPC/mount registration, U07/U11 composition, actual Linux systemd behavior and live provider acceptance remain unverified here. Local fixtures/socket checks do not establish those bindings or RC/production acceptance. No claim of publication is made.

Rollback: revert the small `_view()` delta and added regression methods using scoped.patch as the review reference. No data migration, provider configuration change or production compensation is needed from this local repair.
