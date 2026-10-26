# U22 attempt 1 — scoped implementation report

Implementation is prepared in the assigned worktree; independent acceptance is
NOT_RUN. No Git commands, native agents, recursive dispatch, external network,
production operations, credential changes or real sends were performed.

Provided lab feature head: b57a531cef6a4247f0a74882fa61e179f25ef0cc. Provided backend
base: 6c09ec925395ead87fd97c95198a6c34b3db872d. Implementation is uncommitted; C0
owns collection and PRs. `verification.json` pins the actual source files tested.
No claim is made that this code is uploaded, merged, independently accepted or live.

Implemented observable behavior:

- Source-specific Hermes jobs pause/resume via native API, or explicit systemd
  timer binding, always followed by authoritative readback. No fixed r1 alias.
- Core stores guard decisions, prior enablement/config fingerprint, versions,
  request journal, deduplicated native terminal runs and last successful viewed
  time. Succeeded/failed/cancelled terminals count once; conflicting run identity
  is rejected. Unknown history remains unknown with an explicit observed lower bound.
- Snooze expires at exactly 30*24h; keep reprompts at baseline count+20. Core's
  actual consumer reads these policies; persisted reminder deadline auto-pauses
  after 24h when the configured host tick runs, including recovery after lost
  reply/restart. Browser also reads the same policy, not localStorage.
- Undo validates current decision/version and provider configuration. It resumes
  only a job actually paused by that decision, and refuses stale/current-config
  conflicts. Manual switching supersedes the old guard.
- Result load uses the real host result reader; UI renders escaped text in the
  native artifact panel, then acknowledges viewing. Failed load/forged token do
  not advance viewed time; pending-command recovery preserves a concurrent view.
- Native HTML classes, shell layout, mascot, action names and runs/artifact
  renderers remain; actual routine identity/count/time/guard are projected into
  them. Other run records are retained. Source timezone is used for display.
- Read-only monitor quota/execution projection keeps unknown/stale/cached values,
  source, observation/reset time, lower-bound capacity and counter scope explicit.
  Core usage reads actual ledger records scoped to host-bound attempts, with
  billing mode/currency/cost status/token totals; no token-to-price inference.
- Normal mount-v1 hooks and the concrete existing CoreClient IPC adapter are
  implemented. Trusted host identity/scopes are checked, body identity ignored;
  authenticated identities outside the bound routine scope cannot read monitor.

Lab files:

- web/features/routines_guard/feature.js
- web/shared/workshop/quota.js
- server/features/routines_guard/{feature.py,core_client.py,CONTRACT.md}
- tests/features/routines_guard/{test_contract.py,frontend.test.mjs,
  serve_fixture.py,I0-registration.md,DELIVERY.md,verification.json}
- Evidence in the same test directory: red.log, core.log, api.log, frontend.log,
  frontend-initial-failure.log, browser-server*.log, browser-paused.png.

Backend files (all under this worktree's isolated .local/backend):

- core/assisthub_core/ui26_routines.py
- deploy/hermes/ui26_routines.py
- core/assisthub_core/ui26_schema_routines_guard.sql (pending, no version claim)
- core/tests/test_ui26_routines_guard.py

Actual verification commands and observed results:

| status | stage | command / action | actual | evidence |
| --- | --- | --- | --- | --- |
| FAIL | initial reproduction | PYTHONPATH=.local/backend/core python3 -m unittest discover -s .local/backend/core/tests -p test_ui26_routines_guard.py | ImportError: feature service missing; test exit 1 | red.log |
| PASS | actual isolated Core | PYTHONPATH=.local/backend/core python3 -m unittest discover -s .local/backend/core/tests -p test_ui26_routines_guard.py -v | 15 tests, exit 0 | core.log |
| PASS | mount / IPC / HTTP | python3 -m unittest discover -s tests/features/routines_guard -p 'test_*.py' -v | 5 tests, exit 0 | api.log |
| PASS | browser-feature contract | node --test tests/features/routines_guard/frontend.test.mjs | 2 tests, exit 0 | frontend.log |
| PASS | syntax | Python ast.parse on four product .py files; node --input-type=module --check on two .js files | exit 0 | execution transcript |
| PASS | earlier browser pause/undo | python3 tests/features/routines_guard/serve_fixture.py; Chrome actual button clicks | native shell/U22/Core paused switch and undo restoration observed | browser-paused.png; browser-server-initial.log |
| NOT_RUN | final browser result workflow | Chrome reload and details control | repeated CDP command-dispatch/kernel timeouts prevented final visible result-view check | execution transcript; browser-server.log |
| NOT_RUN | real remote providers / shared wiring | I0-registration.md | no actual Hermes scheduler/systemd/monitor source bound | I0-registration.md |
| NOT_RUN | independent acceptance | C0 dispatches gpt-6-luna high | worker did not recursively delegate | C0 responsibility |

The browser screenshot predates the later viewed-time confirmation, timezone and
IPC/source-preservation changes. It is evidence for that earlier pause/undo
baseline only, not final-candidate browser acceptance. API tests use actual I0 App,
Core Store, existing HTTP Transport and CoreClient; remote authority/protocol
server fixtures remain fixtures. Systemd command tests inject a subprocess
fixture on macOS; no Linux timer operation is claimed.

The prescribed Node --experimental-default-type=module flag is rejected by the
installed v26.10.0 runtime (exit 9, bad option). Node's current native module
handling runs the .mjs checks; syntax uses --input-type=module. No root package,
lockfile, CI or shared shell changes were made. The first frontend run failed
because the test fixture path was wrong; only the path was corrected, original
assertions retained (frontend-initial-failure.log).

Remaining integration / acceptance conditions:

- I0 assigns/registers the Core SQL migration and host-only IPC operation, and
  mounts the browser/server entries. Exact shared changes are in I0-registration.md.
- C0/I0 bind real jobs, native terminal history/callbacks, periodic consumer tick,
  result reader, allowed attempt IDs and source-specific timer units. Actual
  U07 identity/lifecycle and any needed U11 approval must be composed and checked.
- C0 supplies/compares the frozen monitor quota_item producer fields. Its code
  was not in the two supplied source snapshots; the implemented field contract
  deliberately leaves unknown data unavailable until actual mapping is verified.
- Test real Linux timer transitions and real Hermes configuration readback in
  isolation; final Luna high acceptance and any separately authorized live tests.
- Native APIs do not provide universal CAS or revision fencing; invisible ABA
  changes or races between provider read and mutate cannot be declared solved.
  Changed/uncertain recovery configurations reject rather than claim success.
  Systemd mixed/runtime-only/static states are explicitly unsupported readbacks.

Structured receipt:

- status: NOT_RUN (overall independent acceptance; local checks above are PASS)
- stage: implementation prepared; C0 collection / I0 integration / Luna acceptance pending
- expected: full U22 task behavior, isolated real-source verification and independent review
- actual: source implementation and 15 Core + 5 API/transport + 2 JS checks pass;
  earlier browser pause/undo observed, final result browser check unavailable
- evidence: verification.json, core.log, api.log, frontend.log, browser-paused.png,
  browser-server*.log, I0-registration.md
- suspected_class: ENVIRONMENT for browser control and external report-path access;
  STALE_STATE for the explicitly earlier browser baseline, not a product PASS at final source
- reproducibility: deterministic local checks runnable; intermittent Chrome/CDP
  timeouts reproduced by AX click and Playwright click; no claim of live reproduction
- downstream_impact: I0 host/migration/registry integration; U07 source identity;
  U11 required approval; U03 routine summary consumer; C0 Luna review/live collection

Rollback is a normal scoped revert of these files and I0 wiring, preserving Core
domain data, request journal and provider configuration. Never force-enable an
already paused task to simulate undo.

Designated output attempt: `cp tests/features/routines_guard/DELIVERY.md
/Users/run176504/.control-plane/lanes/ui26/results/U22-a1.md` exited 1 with
`Operation not permitted` under this session's restricted filesystem. C0 must
collect this local report into that path; no permission bypass was attempted.
The isolated browser server was stopped after verification; logs are preserved.
