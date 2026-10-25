# U05 attempt 1 — implementation handoff to C0

Status: IMPLEMENTED / LOCAL_CHECKS_PASS / INDEPENDENT_ACCEPTANCE_NOT_RUN.
No self-final-acceptance. No Git commands, commit/push/merge, deployment, credentials,
recursive delegation, shared control-state writes or real external sends performed.

Assigned source baseline: lab feature head `f03e611cac9179ef224d5f81b0575f3f54a676b2`,
main base `9ae1cf96d2100e85f8e58ef78d535088d339df36`; isolated backend source
`6c09ec925395ead87fd97c95198a6c34b3db872d`. These are supplied source identities,
not claims of a new commit. Tests ran against the uncommitted files listed below.
UI source: fixed `6f53951dc4fe13293dab06bc362a692050f548e8` imported by read-only I0 shell.
Native Hermes provider ABC/MemoryManager/system_prompt were the existing local runtime;
not verified as pinned Hermes API snapshot SHA or target deployment version.

## Observable implementation

- Original memory panel, row classes, mascot/shell and native add-memory composer preserved.
  Actual Core facts display context_id, updated_at, version, readable scope and scope_revision.
- Explicit add action submits Core upsert; normal chat does not become browser memory.
  A page refresh reloads authoritative data. No local/domain database or array-write success.
- Delete submits Core withdrawal with displayed subject version and scope revision; only
  the returned authoritative snapshot determines list removal. Refresh is user-visible.
- Trusted host principal + profile resolves a configured readable/writeable selector;
  browser-supplied owner/selector fields are rejected. Unconfigured service is 503.
- Lost responses preserve exact pending subject/request key. Revision conflicts reload the
  current snapshot and preserve draft input; no stale overwrite or tombstone resurrection.
  Core may report version_conflict for an old-revision duplicate rather than replay success.
- Durable applied receipts remain applied when readback fails. Unknown command outcomes
  remain `applied: null`; permissions/validation rejection is shown as unapplied.
- Provider prompt accessor validates current snapshots on assembly; authority failure
  clears stale prompt content. A write with unknown post-write revision quarantines prompt
  injection until explicit recall/reinitialization; original regression assertions preserved.

## Changed files / ownership

Lab production:

- `web/features/mimi_memory/feature.js`
- `server/features/mimi_memory/feature.py`
- `server/features/mimi_memory/CONTRACT.md` (exact exports, routes, registration and consumer boundary)

Lab checks/evidence, all under `tests/features/mimi_memory/`:

- `feature.test.mjs`, `test_adapter.py`, `test_socket.py`
- `serve_isolated.py`, `browser_harness.js`, `browser-observation.json`
- `acceptance-request.md`, this report, and the command logs named below

Backend production, relative to `.local/backend/`:

- `deploy/hermes/plugins/mimi_memory/provider.py`

Backend checks:

- `core/tests/test_ui26_mimi_memory.py`

No context.py/schema edit needed: supplied Core already owns snapshots, tombstones,
row-version/scope-revision CAS and current-authority MemoryService guards. No schema
fragment/version request, root package/lock/CI edit or shared source change made.

## Actual commands and evidence

Working directory for all commands: `/Users/run176504/Documents/Codex/ui26/U05`.
Log paths below are relative to `tests/features/mimi_memory/`.

| Command | Exit | Actual result | Log | Evidence layer |
|---|---:|---|---|---|
| `PYTHONPATH=.local/backend/core python3.11 -m unittest discover -s .local/backend/core/tests -p test_ui26_mimi_memory.py -v` before provider fix | 1 | 2 behavioral failures: cross-session stale prompt and stale prompt during unavailable authority | `red-provider.log` | Real isolated Store/guard/provider, in-process transport |
| Same command after final provider fix | 0 | 4 passed, including explicit recall after unknown write revision | `green-provider.log` | Real isolated Store/guard/provider, in-process transport |
| `python3.11 -m unittest discover -s tests/features/mimi_memory -p 'test_*.py' -v` | 0 | 7 passed | `adapter-socket.log` | Actual route handlers/adapter/real Core; one real AF_UNIX CoreClient/native-provider/native-memory-block combination |
| `node --input-type=module -e "import('./tests/features/mimi_memory/feature.test.mjs')"` | 0 | 9 passed | `browser-actions.log` | Actual front-end mount/actions; DOM/prototype and HTTP fixtures |
| `PYTHONPATH=.local/backend/core:.local/backend:.local/backend/deploy/hermes/plugins:/Users/run176504/.hermes/hermes-agent python3.11 -m unittest discover -s .local/backend/deploy/hermes/plugins/mimi_memory/tests -p 'test_*.py' -v` | 0 | 43 passed; existing assertions retained | `provider-regression-final.log` | Existing fixture, real Core, native loader and real socket checks, distinguished within suite |
| `PYTHONPATH=.local/backend/core python3.11 -m unittest discover -s .local/backend/core/tests -p 'test_context*.py' -v` | 0 | 47 passed | `context-regression.log` | Real isolated Core context regression |
| `python3.11 tests/features/mimi_memory/serve_isolated.py --port 18350` | Started and served HTTP | Chrome used original add/composer/save/reload/delete; revision 0 → 1 → 2; final explicit refresh stayed empty | `ui-harness.log`, `browser-observation.json`, transcript AX/screenshots | Real isolated application/host socket; fixed TEST identity, manual shell composition |

The socket combination uses real `MemoryBackend.socket` → CoreClient → CoreServer →
Store/recovery guards, then a separately initialized native provider and actual Hermes
MemoryManager/`agent.system_prompt._memory_parts`. No external model called.

Historical failures retained:

- System Python 3.9 could not import existing union-type syntax; switched to installed
  Python 3.11, without modifying dependencies. Initial error was environment, not product RED.
- Node v26.10.0 rejects removed `--experimental-default-type=module`; used its native
  module input mode and syntax-detected feature ES module without root package changes.
- First regression run had 1/43 failure: acknowledged write + failed readback must leave
  the next prompt empty. Implemented explicit recall/reinitialize reconciliation; subsequent
  43/43 passed. See `provider-regression.log` and final log; no assertion weakened.
- First visual add found an unavailable I0 `isWide` prototype port; reused the source's
  exact `(min-width:1181px)` matchMedia breakpoint and reloaded. Save/reload/delete passed.
  The immediate-after-reload browser locator wait timed out once; actual later AX read
  confirmed the existing persisted fact, without another write.
- Initial visual harness lacked the backend Python import root. Fixed only the test
  harness import path before it served; no production fallback was introduced.

## Receipt fields

| status | stage | expected | actual | evidence | suspected_class | reproducibility | downstream_impact |
|---|---|---|---|---|---|---|---|
| PASS | fixture_frontend_actions | Correct native action/CAS/error/draft/race behavior | 9 checks pass | browser-actions.log | none | deterministic command above | Does not establish actual U07/I0/Hermes host combination |
| PASS | isolated_adapter_core_socket | Persistent remember/withdraw/current snapshot and scope/version fences | 7 checks pass, real socket combination included | adapter-socket.log | none | temporary DB/data/socket only | Full target outgoing request remains unproved |
| PASS | isolated_provider_currentness | Another opened provider drops deleted sentinel and fails closed | 4 checks pass | green-provider.log | none | temporary Store/guard | Cached host prompt must actually be reassembled |
| PASS | isolated_browser | Native save survives reload; delete + refresh stays empty with new revision | Observed actual context ID/version and revision 0→1→2 | browser-observation.json; ui-harness.log; transcript | none | launch harness and repeat native actions | Fixed TEST identity; not real U07 authorization |
| PASS | existing_affected_regression | Keep existing provider/context assertions | 43 + 47 pass | provider-regression-final.log; context-regression.log | none | commands above | No production/deployment claim |
| NOT_RUN | independent_luna_acceptance | gpt-6-luna high independently reviews/accepts | C0 must dispatch; worker did not recursively delegate | acceptance-request.md | ENVIRONMENT | C0 read-only assignment required | No independent acceptance claimed |
| NOT_RUN | target_combination | Actual U07 identity + I0 register + repaired Hermes cached-prompt next request | Local real adapter/socket and fresh memory-block assembly proved separately | CONTRACT.md | ENVIRONMENT | Compose real producer candidates in isolated target host | Required before final combined acceptance |
| NOT_RUN | external_live_model | Optional authorized real next model turn | No external network/model call made | this report | ENVIRONMENT | C0-owned if scenario requires it | No live-model/production claim |

## Exact remaining conditions and ownership

1. I0 loads both exports and injects `MemoryBackend.socket(actual_host_socket, trusted_grants)`;
   U07 supplies actual authenticated principal/profile. See CONTRACT.md for exact shape.
   No custom unbound business port: concrete existing CoreClient memory protocol is implemented
   and locally exercised across a real CoreServer host socket.
2. C0 composes the original owner PR361/368 candidates (do not claim candidate heads
   merged/deployed from the supplied task reference). This worker used only isolated base files.
3. Actual Hermes request assembly must consume the refreshed provider block on each next
   request. The installed runtime's `agent/system_prompt.py:build_system_prompt` documents
   full prompt caching until compression. `_memory_parts` is tested, cached full outgoing
   requests are not. Verify both sessions' next full requests on the composed host; do not
   call DOM disappearance or provider output full-request acceptance.
4. C0 obtains Luna high independent acceptance, scoped commits/PR collection/upload.
   Assigned lab PR: https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/7
   This link is an assigned PR reference, not a claim of uploaded code.

Rollback: normal scoped source revert by C0. Keep Core domain data and withdrawal
tombstones; UI has no local domain state to migrate or restore. No production operations.

Requested external report destination:
`/Users/run176504/.control-plane/lanes/ui26/results/U05-a1.md`.
If the workspace sandbox rejects writing it, C0 should copy this exact report from the
owned test directory; that transfer is separate from implementation and local results.

Observed output-copy attempt: `cp tests/features/mimi_memory/REPORT.md
/Users/run176504/.control-plane/lanes/ui26/results/U05-a1.md` returned exit 1,
`Operation not permitted`. The designated destination was not written. C0 can collect
this owned report; no sandbox override or alternative path bypass attempted.

The isolated visual harness was left available in exec session 37644 on port 18350.
An attempted Ctrl-C through that non-TTY session did not confirm termination; process
inspection was sandbox-denied and a shell loopback status probe returned PermissionError.
Do not infer a stopped harness from these checks. It contains only disposable test data.
