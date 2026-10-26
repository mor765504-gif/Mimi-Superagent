# U22 attempt3 native producer repair

**Local focused checks: PASS (38 checks). Independent Luna and final real candidate acceptance: NOT_RUN.** This is an original-owner handoff, not line/RC/production acceptance.

Fixed C0 inputs: lab `be2c5d1c7e0c628d138639efdc45340331979e9a`, backend
`88936bd7168cabc2f154bfa63f002d2b483c3c94`; existing lab PR
https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/20.
No Git command verified or changed those refs. Actual changed file SHA256s are
[candidate-files.json](candidate-files.json); preimages are [baseline.json](baseline.json).
The dispatch runtime header confirms **gpt-6.1-sol, high**, session
`01a1756f-77dc-7172-89c4-9a3e8e17c06d` ([filtered header](runtime-header.txt));
this is runtime evidence rather than model self-report.

## Delivered behavior and paths

- New backend `deploy/hermes/ui26_routines_hook.py` provides exact hash-checked
  installation patches for the pinned native cron execution emitter, worker/output/
  usage context, and existing host tick. Actual native calls now reach
  `RoutineConsumer.terminal/tick` when I0 installs that candidate. No second
  scheduler is created. This worker applied the patches to disposable source
  copies only, not a running host or shared source tree.
- Backend `core/assisthub_core/ui26_routines.py` adds producer-selector-only ingress
  in the existing owner domain, storing observations in the existing Core Store's
  state JSON. True native execution IDs deduplicate success/failure terminals;
  unknown recovery remains unknown. Full retained native history and the actual
  recurring completed counter reconcile coverage; historical gaps remain lower-bound.
- Result reads use the actual native output path plus observed SHA256, scoped to
  canonical profile/job roots with descriptor-relative no-symlink reads. Missing,
  pruned, cross-job, traversal, symlink and overwritten results are not successful
  reads. Native filenames are second-resolution and are not used as run IDs.
- The same new owned hook file separately implements dedicated **systemd** source
  capture/replay from native INVOCATION_ID and actual child exit/output. The source
  unit still owns its schedule. An uncertain invocation reservation is retained,
  preventing duplicate effect execution. It never labels Bili as a Hermes job.
- Exact native execution_id <-> audit fire_id/tokens is preserved separately from
  explicitly bound Core ledger attempts; missing attempts/prices/tokens stay
  unknown/lower-bound. `web/shared/workshop/quota.js` renders those native fields
  separately. The existing Core ledger projection and all original assertions remain.
- A native observation can temporarily make history unknown. The established
  reminder deadline is now preserved across that gap, rather than reopening a
  fresh 24-hour window after each run. Native tests prove the original +20 and
  exact 30×24h promises remain effective after successful viewing and restart.
- New backend tests/scripts live only under `tests/ui26/routines_guard/`;
  frontend test addition stays in own `tests/features/routines_guard/`. No SQL,
  shared root, migration registration, middleware, STATE or sibling feature edit.

The complete bounded source/test delta is [scoped.patch](scoped.patch), reviewed
once for source scope, ingress authorization, real call sites, identity/coverage,
result confinement and affected consumers. [scope-checks.json](scope-checks.json)
verifies the exact tested bytes, all 148 individually retrieved native source
preimages, Python ASTs and STOP_REQUESTED absence. Native files were individually
retrieved at Hermes `c07501ec411b5364e5b12b7258c25a6a4c758545`, not cloned; URLs
and hashes are in [native/sources.json](native/sources.json).

## Actual commands and exits

Working directory `/Users/run176504/Documents/Codex/ui26/U22`.
Final runner: `PYTHONDONTWRITEBYTECODE=1 python3.11 tests/features/routines_guard/repair3/run_checks.py`, **exit 0**.
It launches every command below with a minimal environment, existing PATH,
PYTHONDONTWRITEBYTECODE=1 and PYTHONPATH containing `.local/backend/core` and the
isolated `tests/features/routines_guard/repair3/deps` test dependency target.
No host credentials are loaded. Exact argv/environment setup and child exits are
in [run_checks.py](run_checks.py) and [final-checks.json](final-checks.json).

| Actual child command | Exit/result | Evidence |
| --- | --- | --- |
| `python3.11 -m unittest discover -s .local/backend/tests/ui26/routines_guard -p test_native_hooks.py -v` | 0, 10 PASS | [native-final.log](native-final.log) |
| `python3.11 -m unittest discover -s .local/backend/tests/ui26/routines_guard -p test_source_timer.py -v` | 0, 2 PASS | [source-timer-final.log](source-timer-final.log) |
| `python3.11 -m unittest discover -s .local/backend/core/tests -p test_ui26_routines_guard.py -v` | 0, original 18 PASS | [core-final.log](core-final.log) |
| `python3.11 -m unittest discover -s tests/features/routines_guard -p 'test_*.py' -v` | 0, original 5 PASS | [api-final.log](api-final.log) |
| `node --test tests/features/routines_guard/frontend.test.mjs` | 0, 3 PASS | [frontend-final.log](frontend-final.log) |

The deliberate missing-caller reproduction:
`PYTHONDONTWRITEBYTECODE=1 python3.11 tests/features/routines_guard/repair3/reproduce_unwired.py`,
**exit 1**, native execution completes but run_count remains None instead of 1.
It uses the exact unpatched upstream caller with the same Core candidate,
not a reconstructed old full candidate. [Log](unwired-negative.log), [argv/input](unwired-negative.json).
No original failure is relabelled as candidate success. Original delivery and
repair2 evidence remains untouched; current startup/dependency/lock failures are
preserved in [diagnostic-history.md](diagnostic-history.md) and its raw logs.

## Evidence level and fixed inputs

Native tests run the **actual pinned scheduler worker body**, real native jobs JSON,
execution SQLite ledger, save/output and native host tick, with real local script
child success/exit-7 failures and real temporary Core Store. A native created/running
claim enters the supported detached-worker body; no successful launch transport is
faked. OS/systemd detached launching is a separate unexecuted Linux gate. These
native jobs use the supported `no_agent` mode; there is no fake native scheduler,
consumer, job store or Core success result. Agent/model-mode cron execution has
not run. The native `_FireAudit.write`/usage writer is separately exercised under
its real execution context with explicit 17 input tokens / unknown output tokens;
this is audit mapping evidence, not a real external model call.

Controlled host/native test clock starts at `2026-01-01T00:00:00+00:00`, timezone
projection Asia/Shanghai, default guard_after=20 and inactivity=259200 seconds.
Tests produce 20 real terminals, keep to 39, successfully view and restart, then
produce the fortieth unique terminal and observe the reminder; failure and replay
are included. Snooze is suppressed through decision+30 days−1 microsecond and
prompts at exactly +30 days on the real idle native tick despite a recent view
and restart. A new native run at prompt+12h preserves its opened deadline, and
at +24h native provider readback confirms automatic pause. A real exited child
owner is recovered by native code as unknown and does not become a successful
count. Actual native job IDs, execution IDs and invocation IDs remain source-owned.

CoreNativePort is also exercised through actual CoreClient encode/protocol and
isolated Unix sockets to dispatch_host and temporary Core, including denied normal
selector, denied foreign binding and duplicate terminal. Existing API checks use
the real I0 App/U22 adapter and isolated sockets/HTTP; third-party provider and
monitor authorities are explicit fixtures. Frontend checks use actual modules
and frozen renderers with fixture context, not a fresh browser observation.

Dedicated source tests execute real local children and temporary Core, but
INVOCATION_ID and SystemdTimers command responses are explicit fixtures. They
prove capture/replay/persistence and refusal of uncertain duplicate invocation;
they do **not** prove a real Linux unit, Bili deployment or external send.
Test dependency versions are [test-dependencies.json](test-dependencies.json);
installed dependency bytes are excluded via the local .gitignore.

## I0/C0 contract, remaining gates and rollback

Exact install, three native call sites, host-only op envelope, factory import,
producer vs browser selectors, home/profile/session/seat scope, existing ports,
complete-history conditions, result-reader roots and separate source unit are in
[I0-INTEGRATION.md](I0-INTEGRATION.md). I0 must supply the actual current trusted
identity/source bindings and install the patches in the same collected candidate.
The read U08 published contract remains with U08 for legacy Bili/proactive producer
hooks, source IDs/score/threshold, current U07 permissions and stable proposal IDs.
No U08 file was edited and terminal/tick work did not wait for it.

C0-only bounded Linux command (provided, AST parsed; **NOT_RUN** here):
`python3.11 .local/backend/tests/ui26/routines_guard/linux_disposable_timer.py`.
It uses unique disposable --user units and bounded waits/cleanup, preserving its
actual Core/artifacts/command log. The capture entry is the adjacent
`capture_disposable_timer.py`. No systemd or SSH command was invoked here.

Remaining: focused independent **gpt-6-luna high** on the same hashed collected
candidate; actual I0 installation/owner-domain registration and current U07/U11
scope; Linux unit/managed detached launch; model-mode cron and final real candidate
composition; actual Bili/proactive/monitor/provider evidence as applicable. These
are not self-accepted by this worker. STOP_REQUESTED was checked at entry and
major steps and remained absent. No Git commands/commit/push/merge, recursive or
native agents, Superpowers, production operation, real credential access or real
external sends. Public source/test dependency retrieval was used as recorded.

The designated dispatch result is
`/Users/run176504/.control-plane/lanes/ui26/results/U22-a3.md`, outside this worker's
writable roots. No direct write there was attempted; C0's dispatch collector owns
that final-artifact capture. The complete report and immutable evidence are here
in the authorized own tests directory, with a backend test-directory summary.

Rollback is a scoped source revert using scoped.patch and the three exact native
installer replacements, coordinated by I0/C0. Preserve Core tables, state/evidence,
run/request rows, output/native invocation artifacts and uncertain reservations.
Do not reset counters/data or force-enable an unrelated/prepaused source.
