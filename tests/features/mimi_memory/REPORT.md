# U05 attempt 2 — prepared-source repair for C0

This section supersedes attempt 1's two incomplete-composition statements. Attempt 1
and its fixed baseline evidence are retained below. C0 still owns index/merge/commit
and remote publication; this worker performs no Git commands or delegation.

## Supplied combination and write scope

- Lab supplied head `093dd6351ca183b9f018dca5864f6c86764143e9`, assigned PR7.
- Backend supplied original U05 head `b8d258f08ef8bc7299d36f450e9eb805e8b5e3fc`, PR383.
- C0 imported original PR361 head `458faa35c6a2a28f3351794e717675ae30cbc40b`
  as `c7d91af1c9904e92509bf753aa27019c00fb43f1`, then began the FULL PR368
  head `7d00409af372d72d84f847e8b65a3c150202171c` merge. These identities are
  user supplied and cached metadata, not worker Git verification or a candidate commit.
- Tests use the prepared on-disk combination plus this provider resolution and scoped
  test additions. No new Core/store/schema, core_port, README or prompt-patch edit.
- `attempt2-imported-hashes.json` records those imported artifacts before repair;
  final byte-for-byte verification must match. No shared migration/register/version edits.

## Provider conflict resolution

The one conflicted file contained two conflict regions. The resolution retains PR368's
complete `_refresh_prompt`, complete-read-set recall, durable bound `replay_status`
before local CAS, original-payload metadata, request-digest checks and atomic metadata
persistence. No replay algorithm was replaced.

The first region uses that upstream refresh helper in `system_prompt_block` while
retaining U05's readiness and unknown-write-readback quarantine. Failed current-authority
reads clear every scope and prompt and retain a recoverable initialized binding. The
second region removes the now-unreachable older recall branch; the upstream early recall
path reconciles all scopes and only then clears quarantine. A successful upstream
`on_turn_start` complete refresh also reconciles quarantine, preserving the original
native transport assertion that the next active turn can recover after failed readback.
A passive accessor alone cannot clear unknown-write-readback quarantine.

`attempt2-provider-resolution.diff` is a filesystem diff against C0's conflict-marked
input, not an index diff. `core/tests/test_ui26_mimi_memory.py` only adds the read-only
replay operation to its real MemoryService-backed BoundPort; its four original assertions
are unchanged. Imported PR368 source and test assertions remain intact.

## Luna U05-01: exact lost-response retry

`retry-flow.test.mjs` mounts the actual frontend feature/actions/composer; JSON lines
connect its HTTP port to `retry_bridge.py`, the actual U05 route handlers and MemoryBackend,
and a temporary real Store/MemoryService/recovery guard. Two independent cases drop the
first Core acknowledgement after commit or the first HTTP response after the route returns.
Both exercise remember and withdrawal, preserve unknown UI/input before recovery, replay
identical request keys/CAS/payloads, and require truthful already-recorded success messages.
Withdrawal retry survives an intervening refresh that removes the row. The test requires
exactly two total context events (one remember, one withdrawal), revision 2, empty facts,
one tombstone, and no false “操作未应用”. No browser/domain state is fabricated.

The adapter's previous expectation of version_conflict for an identical duplicate is
replaced with the imported PR361 contract `applied=False, reason=already_recorded`, plus
revision/event-count assertions. This means no *new* effect, while the UI correctly
acknowledges the earlier committed effect. The real lost-response adapter test now asserts
that exact recovery rather than merely counting facts. Genuine different-key stale CAS,
permission failures and unknown outcomes retain their existing strict assertions.

## Luna U05-02: complete next outgoing request

`test_full_request.py` copies the installed Hermes `turn_context.py` and
`turn_request_assembly.py` to a temporary source/runtime directory. It executes the
unmodified imported `patch_hermes_memory_prompt.py` there twice (apply + idempotency),
loads the entire patched module, and uses actual system-prompt builder, memory manager,
request assembly, ChatCompletions transport `build_kwargs`, and a controlled local
`client.chat.completions.create` capture. Only non-memory policy/time/environment inputs
are controlled. No network client or model call is used.

Two real initialized providers A/B use a real temporary Core host socket. B starts with
the sentinel in its cached full prompt; A withdraws it. The unmodified installed assembly
is a negative control and still sends the stale cached sentinel. With the patched source,
B's next full SDK request excludes it without a B recall/turn hook, while static, caller,
ephemeral and user content survive. Unavailable authority also excludes the sentinel.
The capture records complete synthetic requests plus source/patch hashes; it verifies the
two installed source files remain unchanged. This is the installed local source snapshot,
not a claim of pinned Hermes c07501ec or a deployed target version.

## Verification

Status: SCOPED_REPAIRS_AND_LOCAL_ASSERTIONS_PASS / C0_MERGE_PENDING /
INDEPENDENT_LUNA_REVIEW_PENDING. No candidate commit, merged state, upload, target-host
acceptance or production acceptance is claimed.

Exact commands, exits, outcomes and log paths (including every failed test run) are in
`attempt2-command-receipts.json`. Working directory is this U05 checkout. Key results:

| Scope | Observed command exit / outcome | Evidence |
|---|---|---|
| Actual UI -> adapter -> real MemoryService, committed Core/HTTP response lost | 0; 2 cases pass, each tests remember + withdrawal exact retry | `attempt2-retry-flow-final.log` |
| Real socket/provider, isolated patched full Hermes source/request/transport + SDK capture | 0; 1 pass with HOME/HERMES_HOME isolated | `attempt2-full-request-isolated-home.log`, `attempt2-full-request-capture.json` |
| Original U05 provider/CAS/authority/quarantine checks | 0; 4 pass, original assertions retained | `attempt2-provider.log` |
| Original frontend checks | 0; 9 pass, no source or expectation changes | `attempt2-browser-actions.log` |
| Adapter/socket + new full-request discovery | 1; 7 existing adapter/socket cases pass, full-request import failed on missing httpx; that exact case passes under Hermes venv above | `attempt2-adapter-socket-full.log` |
| Imported provider regression | 1; 55 pass, 2 full-request import errors; scoped venv reruns resolve those cases | `attempt2-provider-regression.log` |
| Imported fixture full-request + fail-closed assertion | Passed in 2-case venv rerun (exit 1 because the native case failed before sentinel creation was established) | `attempt2-upstream-full-request-final.log` |
| Imported native full-request/restart assertion | 0; 1 pass after adding an extra first-write applied assertion; all original assertions kept | `attempt2-upstream-native-diagnostic.log` |
| Direct Core memory transport suite | 1; 61 pass, 1 process CLI readiness failure; exact failed case separately passes with same deadline/assertions under Hermes venv | `attempt2-memory-transport-final.log`, `attempt2-replay-process-venv.log` |
| Source integrity | 0; imported Core/store/schema/core_port/README/prompt patch hashes unchanged; no provider conflict markers; scoped Python syntax parses | `attempt2-imported-hashes.json`, `attempt2-tested-source-hashes.json`, `attempt2-provider-resolution.diff` |

No single all-57-provider or all-62-transport green run is asserted. The successful
unchanged cases stay attached to their original run; only failed/affected cases were
rerun. The original context-47, browser observation and other attempt-1 evidence below
stay attached to attempt 1's original baseline and were not relabeled as attempt 2 tests.

Retained failures: standalone Python 3.11 lacks httpx; adding backend root fixes the Core
transport import; the first HTTP-loss UI test checked the final raw-error toast instead
of the panel's unknown status. The corrected test still strictly requires the panel's
unknown state and retained composer input. The first native full-request rerun found no
sentinel before deletion; an added `created.applied` precondition and its original full
assertions then passed. That initial failure's exact transport cause is unconfirmed.
CLI startup failures occurred at different startups/restarts under the unchanged 8-second
harness deadline; a diagnostic retained empty child stdout/stderr. Switching to existing
Hermes Python 3.11.16 (httpx 0.28.1) then passed the original process test; no timeout,
expected value or source was relaxed. No upstream source defect was established by
these transient failures, and no shared source edit was made to hide them.

## Changed paths and final requirements

Backend edits this attempt:
- `deploy/hermes/plugins/mimi_memory/provider.py`: the only conflicted source file.
- `core/tests/test_ui26_mimi_memory.py`: real BoundPort replay operation, assertions kept.
- `deploy/hermes/plugins/mimi_memory/tests/test_transport.py`: extra first-write applied
  precondition in original native full-request test, no old assertion removed.

Lab edits this attempt:
- `tests/features/mimi_memory/test_adapter.py`: exact-replay recovery assertions.
- New `retry_bridge.py`, `retry-flow.test.mjs`, `test_full_request.py`, and
  `probe_replay_startup.py`, plus attempt-2 logs/hash/capture/receipt/report artifacts.
- Production `web/features/mimi_memory/feature.js` and
  `server/features/mimi_memory/feature.py` are unchanged by this repair. Their existing
  `already_recorded` and unknown-result behavior is exercised against imported real Core.

The source/runtime distinction is recorded in the capture: copied installed
`turn_context.py` SHA256 `2298b5475fb872100c8ce3213955b06842144b122e9a75f70b4fcf2cf0a34923`
and `turn_request_assembly.py` SHA256
`13d696c214a2ed2712b1404b11e9e5239715e80f6415c9de057643c554b9363c`.
The patch is applied only to the disposable copy. Installed source hashes remain equal;
this does not identify that source as the task's pinned Hermes commit or the target runtime.
Captured request order is before-withdrawal / unpatched negative control /
patched next request / unavailable authority: sentinel presence is true / true / false /
false. The API client is a local controlled capture, not an external model.

Remaining C0/I0/U07 requirements:
1. C0 stages the resolved file and scoped test/report changes and finishes its prepared
   merge. This worker did not inspect/change the Git index or run any Git operation.
   C0 handles commits, PR383/PR7 collection and publication; no worker upload claimed.
2. C0 obtains independent Luna High review of this prepared combination and retained
   failure history. This worker did not delegate or invoke any external model.
3. I0/U07 compose actual authenticated principal/profile, route registration, real grants
   and the intended Core host socket. Tests use explicitly synthetic trusted identities.
4. Hermes integration owner applies the imported PR368 patch to the authorized target
   runtime and repeats the actual target's cross-session next-request capture. The isolated
   source/runtime test is complete; target-host wiring and installed patch state are not.
5. External live-model turn remains optional and NOT_RUN; no production deployment,
   credentials access/change, real external send, production service restart or other worktree edit.

Rollback is a scoped source revert by C0; keep committed Core facts/tombstones. No domain
state or shared migration was replaced. STOP_REQUESTED was absent at major-step checks;
final source-integrity check and stop-file check are recorded at handoff.


---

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
