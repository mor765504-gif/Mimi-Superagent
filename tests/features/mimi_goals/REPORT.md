# U23 attempt 1 — implementation and bounded verification

Implementation is present in the allocated lab/backend paths. Local checks pass;
this is not independent acceptance, integrated RC acceptance, publication or live
chat acceptance. C0 owns Git/PR collection and Luna High acceptance. No Git command,
production operation, credential access, real external send or recursive delegation
was performed by this worker.

Assigned feature head (input, not reverified using Git):
`c83f152b738e5a16eea7c90af334fed7eae76ad5`; main base input:
`9ae1cf96d2100e85f8e58ef78d535088d339df36`.
Backend source input: `6c09ec925395ead87fd97c95198a6c34b3db872d`.
All implementation changes are uncommitted worktree files; no tested new commit is
claimed. The existing Draft PR is https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/21
and was not modified or promoted by this worker.

## Observable behavior implemented

- Native goal overview/more/detail/new forms retain original HTML/CSS/layout,
  mascot and renderer through ctx.prototype. Core is authoritative; lab has no
  business database. Existing prototype sample goals are cleared on service error.
- Nonempty goal title; original default first step 想清楚第一步. Append rejects
  blank text; set_step_done sends stable step_id and explicit boolean. Rendering
  stamps real IDs/version onto native controls instead of persisting UI indices.
- Core single-writer Store transactions persist Goal + ordered Steps with stable
  IDs, owner/profile boundaries, monotonically increasing version, request-key
  replay and payload-binding. Stale versions return the current scoped Goal.
- Progress is completed step count / total, zero for no steps. Summary provides
  actual active goal count and step totals for U03.
- Delete writes tombstone. All tombstones remain recoverable after browser/service
  reload without expiry; restore preserves the same goal/steps/order/completion.
- Concurrent conflict handling rereads Core, shows a conflict and retains input;
  browser request bookkeeping preserves ambiguous mutation request keys on reload.
- Advance rereads the goal and dispatches the frozen U01 chat:send action with
  captured view, optional allowed native session, goal/version/steps as JSON data.
  Native IDs are required for a successful receipt; no goal/step mutation occurs.
  Double clicks coalesce. Unknown sends persist and do not automatically retry;
  definite unsent refusal allows retry. No Session POST idempotency is invented.
- A focused scope review reproduced a negative replay incorrectly taking the
  success branch (Node exit 1, actual goal:stable-goal vs expected new-goal).
  The condition is fixed and a regression test now passes; negative replay remains
  a conflict and does not clear input or perform successful navigation.

## Files for C0 collection

Lab source:
- web/features/mimi_goals/feature.js
- web/features/mimi_goals/adapter.js
- server/features/mimi_goals/feature.py

Backend source, relative to `.local/backend/`:
- core/assisthub_core/goals.py
- core/assisthub_core/ui26_schema_mimi_goals.sql
- core/tests/test_ui26_mimi_goals.py
- tests/ui26/mimi_goals/registration.py

Line tests/handoff/evidence: `tests/features/mimi_goals/` contains
`test_adapter.py`, `actions.test.mjs`, `isolated_host.py`, `INTEGRATION.md`, this
report, actual command logs, browser PNG/DOM snapshot and restart readback JSON.
Generated Python caches and the disposable database are not deliverable source.
No shared migration/registry/root/package/CI/other-owner paths were edited.

## Actual commands and results

Working directory `/Users/run176504/Documents/Codex/ui26/U23`.
Python 3.9 stdlib; Node v26.10.0; real Core Store on temporary test directories.

| Command | Exit | Actual result | Evidence |
|---|---:|---|---|
| `PYTHONPATH=.local/backend/core python3 -m unittest discover -s .local/backend/core/tests -p test_ui26_mimi_goals.py` before implementation | 1 (test process) | Missing assisthub_core.goals, expected RED. Shell subsequently printed the log and itself returned 0. | red-core.log |
| Same Core command after implementation | 0 | 7 tests OK: persistence/reopen, default step, completion, restore, request replay/binding, conflicts, owner/profile isolation, parallel writes, zero-step summary | core.log |
| `python3 -m unittest discover -s tests/features/mimi_goals -p 'test_*.py'` | 0 | 5 tests OK, actual I0 App → U23 adapter → real Core Store, including core_host adapter, unavailable and malformed request paths | adapter.log |
| `node --test tests/features/mimi_goals/actions.test.mjs` | 0 | 11 tests passed, 0 failed. Production adapter/actions with controlled native-chat fixture, no live send. | actions.log |
| `node --experimental-default-type=module --check web/features/mimi_goals/feature.js` | not captured separately (enclosing shell 0) | Installed Node 26 removed this flag. No root package workaround. | tool output; INTEGRATION.md |
| `node --input-type=module --check < web/features/mimi_goals/feature.js` | 0 | Native module syntax valid; .mjs tests import both production .js modules successfully | tool output/actions.log |
| `python3 tests/features/mimi_goals/isolated_host.py --port 18530 --data-dir /private/tmp/ui26-u23-a1-data` | running, then clean 0 on Ctrl-C | Real isolated host, normal I0 shell, isolated auth + real Store. No chat handler. | browser-restored.png/.txt; restart JSON |
| Same isolated host command after stopping original process | running | Reopened same disposable Store. Exact aggregate before/after equal: IDs, order, state, version, timestamps | isolated-host.log; after-process-restart.json |
| Python urllib GET before/after restart with equality assertion | 0 | PASS exact authoritative readback through the actual HTTP adapter | before-process-restart.json; after-process-restart.json |

Browser observations (Chrome CUA, no Playwright dependency installed): empty title
shows 先给它起个名字; create + append + checkbox displays 0/1 → 0/2 → 1/2;
refresh preserves goal and 1/2; push without U01 visibly fails and leaves progress;
delete then refresh retains undo; undo restores same goal with first checked and
second unchecked. Screenshot and DOM snapshot are from that completed journey.
Later JS changes concern retry journals, read sequencing and negative replay;
the final Node checks cover those. A final post-restart browser reload reached the
shell but further selector operations timed out, so the full browser journey was
not rerun on the final file state. No timeout was relabelled as product PASS.

## Receipts

```json
[
  {"status":"PASS","stage":"isolated_core","expected":"Persist ordered goals/steps with versions, dedupe and owner boundaries","actual":"7 real Store tests passed","evidence":["core.log"],"suspected_class":null,"reproducibility":"repeatable","downstream_impact":["I0 schema/service registration","U03 summary"]},
  {"status":"PASS","stage":"isolated_adapter","expected":"Trusted mount-v1 routes call real Core, refuse spoofing and missing services","actual":"5 actual App/adapter/Core tests passed","evidence":["adapter.log"],"suspected_class":null,"reproducibility":"repeatable","downstream_impact":["U07 host identity"]},
  {"status":"PASS","stage":"fixture_chat_actions","expected":"One submitted snapshot, stable IDs, no completion side effects or ambiguous resend","actual":"11 production action/adapter tests passed with controlled native receipt fixture","evidence":["actions.log"],"suspected_class":null,"reproducibility":"repeatable","downstream_impact":["U01 chat:send integration"]},
  {"status":"PASS","stage":"isolated_process_restart","expected":"Real Core state survives process restart","actual":"Stopped and restarted isolated host; exact aggregate readback equal","evidence":["before-process-restart.json","after-process-restart.json","isolated-host.log"],"suspected_class":null,"reproducibility":"observed","downstream_impact":["I0 registered migration still pending"]},
  {"status":"PASS","stage":"isolated_browser_before_final_bookkeeping_fix","expected":"Original UI create/append/check/refresh/delete/refresh/restore with true progress","actual":"Observed complete journey and persisted 1/2; unavailable U01 produced visible failure without completion change","evidence":["browser-restored.png","browser-restored.txt"],"suspected_class":null,"reproducibility":"observed","downstream_impact":[]},
  {"status":"NOT_RUN","stage":"final_browser_journey","expected":"Repeat complete journey after final retry-bookkeeping fixes","actual":"Final reload reached shell; browser control subsequently timed out. No further same-root retry without new evidence","evidence":["isolated-host.log"],"suspected_class":"ENVIRONMENT","reproducibility":"browser_control_timeouts","downstream_impact":["Luna final browser acceptance"]},
  {"status":"NOT_RUN","stage":"joint_live_and_luna","expected":"Registered Core migration + trusted deployed auth + U03 composition + real U01 turn, independently accepted by Luna High","actual":"Requires I0/U07/U01/U03 collection and C0-dispatched Luna; worker does not recursively delegate or send externally","evidence":["INTEGRATION.md"],"suspected_class":"ENVIRONMENT","reproducibility":"pending_integration","downstream_impact":["RC acceptance","real native chat turn"]}
]
```

## Precise remaining integration/live conditions

1. C0 collects the companion backend and lab source into the integrated candidate,
   handles commits/PRs/upload. No upload or merge claim is made here.
2. I0 assigns/registers the pending SQL migration using the current Core version;
   injects GoalsService(existing core_host.store) in-process or completes trusted
   remote IPC registration if Core is in a different process. Exact working
   in-process snippet is supplied; no custom URL or second writer is required.
3. U07/I0 binds authenticated principal/profile from trusted host, then U03 consumes
   the implemented summary without replacing goal controls in the composed panel.
4. U01 consumes the actual frozen value/view chat payload and returns native
   session/message/run identity. Observe one actual turn, including native session
   mapping/rotation, with step completion unchanged. No real send was authorized
   for this worker.
5. C0 dispatches gpt-6-luna high independent acceptance on that candidate. It has
   not run in this worker; no self-final-acceptance claim.

Rollback is a normal scoped source revert. Preserve domain rows/tombstones/request
receipts; no destructive migration, hard reset, forced history or data cleanup.
STOP_REQUESTED was absent at each significant checkpoint and at final check.

Designated output requested: `/Users/run176504/.control-plane/lanes/ui26/results/U23-a1.md`.
This local report is the source copy for collection; designated-output write result
is appended below after the actual attempt.

Designated output write: PASS. The requested results/U23-a1.md was written by the normal execution tool, and this final source copy is synchronized with a byte-for-byte readback check.

Final local checks: Core 7 + adapter 5 + browser actions/native-chat fixtures 11 = 23 passing tests. Isolated test host stopped cleanly (exit 0); disposable data retained at /private/tmp/ui26-u23-a1-data. No service remains intentionally running for this report.
