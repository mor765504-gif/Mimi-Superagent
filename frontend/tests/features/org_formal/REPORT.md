U15 attempt 1 — implementation handoff for C0

Working files based on assigned feature head `6290656d5896f9fb29ba68d1e3ae5d594c670605`, main base `9ae1cf96d2100e85f8e58ef78d535088d339df36`, isolated AssistHub base `6c09ec925395ead87fd97c95198a6c34b3db872d`. No Git command was run; these are assignment identities, not a newly created/tested commit. PR supplied by C0: https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/14 . No upload/merge/deployment claim.

Implemented: actual read-only host-file registry adapter, native formal graph/list/details, arbitrary stable IDs and hierarchy depth, duplicate-name-safe selection/navigation, exact-byte source version, refresh add/pause/archive/rename, configuration/permissions/status/parent/called_via rendering, unknown runtime/model/instance facts, separate spawned_by instance counting, explicit fixture provenance, negative identity/source/error handling. Original graph renderer, mascot port, keyboard selection, pan and zoom remain in use. Scope review covered all new product files once; the concrete fixture orgOverview crash and detail wrapping issue were repaired and affected checks repeated.

Lab changed paths:

- `web/features/org_formal/{feature.js,README.md}`
- `server/features/org_formal/{feature.py,registry.py,README.md}`
- `contracts/seats.json`
- `tests/features/org_formal/` (Python/Node/browser checks, shared fixture, reports/logs/screenshots)

Isolated backend changed path: `.local/backend/tests/ui26/org_formal/test_host_reader.py`. No backend product persistence, SQL migration or shared registry change is necessary for this read-only host-file authority. No root package, lockfile, CI, shared shell, service_host, tool registry, store, auth or production file was changed.

Executed from U15:

| Command | Exit | Actual result | Evidence |
| --- | --- | --- | --- |
| `python3 -m unittest discover -s tests/features/org_formal -p 'test_*.py'` (initial) | 1 | Missing reader module reproduced | `red.log` |
| `python3 -m unittest discover -s tests/features/org_formal -p 'test_*.py'` (final) | 0 | 10 checks | `evidence/python.log` |
| `node --test tests/features/org_formal/feature.test.mjs` | 0 | 4 checks, real feature/actions with injected ports | `evidence/node.log` |
| `python3 -m unittest discover -s .local/backend/tests/ui26/org_formal -p 'test_*.py'` | 0 | Concrete adapter suite called from unique backend check | `evidence/backend.log` |
| `node tests/features/org_formal/browser-check.mjs` | 0 | 12 browser assertions, actual I0 shell + actual U15 adapter + isolated file, fixture=false | `evidence/browser.json`, `evidence/browser-command.log` |
| `U15_FIXTURE=1 node tests/features/org_formal/browser-check.mjs` | 0 | 12 assertions in explicitly labelled fixture mode | `evidence/fixture-browser/browser.json`, `evidence/fixture-browser-command.log` |
| `node --experimental-default-type=module --check web/features/org_formal/feature.js` | 9 | Host Node 26.10.0 rejects removed option; Node 24.16.0 also rejected it | Execution output; native ESM checks above used current Node without root package mutation |
| `node --input-type=module --check < web/features/org_formal/feature.js` | 0 | ES module syntax | Execution output |

Browser environment: isolated Chrome profile, loopback ports 18450/18459, 1440x1000 desktop and 834x1194 iPad viewport. `evidence/{desktop-graph,desktop-list-detail,ipad-graph,source-failure}.png` visually inspected. Long version values wrap within the detail panel. Chromium/Python test processes stopped; generated profile/cache/shell copies removed. No private browser/profile/store was used.

Historical failures remain in `evidence/fixture-red.{json,log}`: actual fixture renderer referenced absent prototype seat names; fixed with owner-scoped overview and formal graph projection. `evidence/fixture-view-failure.json` preserves a subsequent graph-view assertion failure; the browser harness now explicitly selects graph before asserting its nodes. Final normal and fixture assertions retain the same node/ID expectations.

Actual exports/integration:

- `feature.js` default `{id:'org_formal',mount,actions}`; `layoutSeats` named export.
- `feature.py:register(app)` mounts implemented `GET /api/features/org_formal/registry`; no write route.
- Trusted `app.services['org_formal']` config requires `registry_path`, `source_kind`, `source_id`; `registry_readers` grants full read by trusted principal, otherwise only `allowed_seats` are projected. Optional `instances(identity)` supplies real observations. Exact binding example is `server/features/org_formal/README.md`.
- U01/U02/U16 read `contracts/seats.json` (`seats.v1`), shared actual-reader fixture `fixtures/seats.v1.json`, `org:registry` / `org:registry-unavailable` events and SEATS compatibility aliases `via`/`mem`. `id===seat_id` always.
- Seat navigation emits `org:seat-open {seat_id,registry_version,entry}` then uses existing shell `view` with stable ID. U01/U02 must bind it to actual sessions before combined navigation/chat acceptance. No invented Hermes endpoint or real send was added.

Receipts:

```json
[
  {"status":"PASS","stage":"implementation_checks","expected":"Read actual isolated registry and preserve stable IDs through add/pause/archive/rename, authorization and errors","actual":"Python and Node checks passed with actual U15 reader/adapter/actions","evidence":["evidence/python.log","evidence/node.log","evidence/backend.log"],"suspected_class":null,"reproducibility":"commands above, isolated temporary files","downstream_impact":["U01","U02","U16"]},
  {"status":"PASS","stage":"real_isolated_application","expected":"Actual native graph/list/details, source version, keyboard/zoom, readback and error clearing","actual":"12 browser assertions passed; no uncaught browser exceptions; desktop/iPad screenshots inspected","evidence":["evidence/browser.json","evidence/desktop-list-detail.png","evidence/ipad-graph.png"],"suspected_class":null,"reproducibility":"node browser-check.mjs, loopback only","downstream_impact":["I0"]},
  {"status":"PASS","stage":"fixture_ui_adapter","expected":"Explicit fixture source label and no sample registry fallback","actual":"12 assertions passed in explicit fixture mode","evidence":["evidence/fixture-browser/browser.json"],"suspected_class":null,"reproducibility":"U15_FIXTURE=1 node browser-check.mjs","downstream_impact":["U01","U02","U16"]},
  {"status":"NOT_RUN","stage":"independent_luna_acceptance","expected":"gpt-6-luna high independent acceptance owned by C0","actual":"Not dispatched by implementation worker; recursive delegation forbidden","evidence":["REPORT.md"],"suspected_class":null,"reproducibility":"C0 dispatch read-only Luna against this worktree","downstream_impact":["RC_ACCEPTED"]},
  {"status":"NOT_RUN","stage":"integration_and_live","expected":"Authorized formal host registry with verified schema/source, U07 identity and actual U01/U02/U16 consumers","actual":"Production registry path/read policy and consumers not supplied; exact seats-registry.md/seats.example.yaml source snapshots absent from supplied sources and isolated backend","evidence":["server/features/org_formal/README.md","web/features/org_formal/README.md","contracts/seats.json"],"suspected_class":"ENVIRONMENT","reproducibility":"C0 binds approved host config and consumers, verifies pinned original schema then runs read-only live check","downstream_impact":["U01","U02","U16","RC_ACCEPTED","PRODUCTION_ACCEPTED"]}
]
```

C0 remaining conditions: obtain/reconcile pinned seats schema/example (`research-agent-v2` ref `4a92006e515147d994491a19c196cc3ad76f47e6`, `docs/ui/org/seats-registry.md` and `seats.example.yaml`); this adapter currently follows task-enumerated required fields and preserves native optional values. Bind authorized formal registry/read identity and optional real instance producer, wire same-version stable seat/session consumers, perform Luna high acceptance, collect scoped Git changes and backend test. Cross-machine/source retrieval belongs to C0; no source implementation was postponed for it.

Rollback: normal scoped revert of U15 files and its host service binding. Preserve all canonical registry and domain data. STOP_REQUESTED was absent at the last significant-step check. No C0 ledger or control-plane file was written.
