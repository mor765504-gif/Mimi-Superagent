# Mimi runtime audit checkpoint

本件为固定审计原件的私有仓发布副本；对应逐文件覆盖为 [runtime-audit.json](runtime-audit.json)。下文原件中的脚本、日志和临时目录名称仍指原私有审计目录，不是本目录的同名全局库存，也不表示这些原始工件全部已发布。当前修复和部署状态只读 [NEXT](../../program/NEXT.md#current-20261111)。

## Initial checkpoint object and scope

Repository `mor765504-gif/assisthub`, source `21b86af389432142ea6db527f8e5f29f53f35322`. Audit performed on 2026-11-11 on macOS arm64 with Python 3.13.18. Scoped files were extracted by Git blob into this artifact directory. `source-verification.json` confirms all 162 scoped files match their fixed objects. Concurrent working-tree edits supply no product-source evidence for this report.

The inventory contains all 99 plugin files, all 59 parallel-control files and four connecting patches. `coverage.json` records blob, project ownership, category, reviewed/scanned/unread state, exact content ranges, remaining ranges and test execution separately. There are 55 fully content-reviewed files, 95 syntax-scanned files and 12 unread files. Fully reviewed production code covers 36 of 76 files. **This assigned scope remains incomplete.** The exact 107-file content remainder is persisted in `unreviewed-remainder.json`. This report supplies facts for the existing root report and NEXT.

All scoped ownership is classified as project-maintained code/config/tests/docs. No scoped file was excluded as vendor, generated or history merely because of its size. The wider dependency extraction includes 242 adjacent files with their own Git identities and coverage entries. Most are unread source dependencies loaded by tests. Their extraction or successful import supplies no semantic review claim.

## Reproduced findings

### R1 — P1 — Persisted malformed priority terminates the managed pump

- Locations `deploy/hermes/plugins/mimi_orchestration/gateway.py` lines 498–512, `runtime.py` lines 74–121, 550–551 and 814–829.
- Trigger an otherwise valid `submit_plan` node with `priority="urgent"`. GatewayService checks argument keys, then Runtime stores the node without checking this field's type. The JSON schema advertises an integer but these entrypoints perform no corresponding validation.
- Actual result is `ACCEPTED`. `_advance` then adds the string priority to integer aging, raising `TypeError`. `_run` handles only ContractError, so its background task exits. A subsequently submitted valid task is still accepted and remains unstarted. Because the bad node is durable, a new pump encounters the same data.
- Reproduction `venv/bin/python repro.py`, first JSON row in `repro.log` and `repro-repeat.log`. Both runs exited 0 after asserting the defective behavior, using the real GatewayService, Runtime and in-memory migrated SQLite Store. A small trusted host authorizer supplies identity only. No adapter/model behavior is substituted in the failing path.
- Minimal fix boundary is command validation before persistence plus safe handling of pre-existing malformed task records. Preserve the existing task store, idempotency identities and valid-node behavior. A broad exception retry alone would repeatedly encounter the same poisoned row. Add a regression covering background-runner liveness and valid work after malformed input rejection.
- This proves the service/runtime seam. Auxiliary Hermes `tools/registry.py` lines 880–910 also calls handlers without schema validation. Its exact bytes were subsequently verified against native Hermes Git object `c07501ec411b5364e5b12b7258c25a6a4c758545`. Full model-driven ingress on the pinned Hermes release remains unverified.

### R2 — P1 — Context-only process task reserves capacity before unsupported-input rejection

- Locations `deploy/hermes/plugins/mimi_orchestration/runtime.py` lines 311–315, 594–602, 614–632 and 714–750, `execution_port.py` lines 117–133, `process_bridge.py` lines 39–53 and `native_executor.py` lines 49–88.
- Trigger two ready process tasks sharing capacity one. Append ordinary context to the first task before its first admission. `append_context` is accepted without changing the task revision. Only amendment and dependency messages enter `required_input_ids`, so the pre-reservation process capability gate misses this context. Admission then embeds all task inputs in `recovery_context`.
- ProcessProfile correctly refuses those inputs. No native binding or process exists. Observe repeatedly returns NOT_STARTED and the same start action is rescheduled. The reserved attempt remains nonquiet and the independent second task remains WAIT_RESOURCE.
- Reproduction `venv/bin/python repro.py`, second row in `repro.log` and its independent repeat. Twelve pumps observed RESERVED, quiet=false, zero native bindings, zero process tickets and a PENDING start with WAIT_CAPABILITY. The third row is a positive control using the same real ProcessBridge/NativeExecutor/router and registered Python echo process without context. It physically executes, finishes and becomes quiet.
- Minimal fix boundary is complete input capability validation before reservation, including context inputs and the profile input codec constraints. An already persisted reservation with authoritative NOT_STARTED evidence also needs a bounded resolution path. Keep the same attempt and journal while reconciling. Preserve existing rejection of unsupported required amendment/dependency consumption.
- The mechanism also suggests other preflight-only capability failures could hold reservations. That extension remains an untested hypothesis and is not counted as another reproduced defect.

### R3 — P2 — An expired controller lease does not fence a prepared effect's first launch

- Locations `engineering/parallel_control/effects.py` lines 115–136 and 285–327, `authority.py` lines 150–159, `store.py` lines 138–167 and 370–388.
- Trigger prepare an authorized synthetic operation, advance the trusted host clock beyond both lease expiries, and call `check_controller_lease`. It returns stale with controller lease expired. Execute the previously prepared reference before any driver has started.
- The physical driver still starts exactly once and returns SUCCEEDED. EffectPort's final Popen fence checks the in-memory authority principal/epoch/grants but has no durable lease-invalidated/new-writes check. Settlement uses the executor channel and therefore also succeeds after the controller lease expires.
- Reproduction `venv/bin/python repro_effect_lease.py`, `repro-effect-lease.log` and its independent repeat. This uses existing EffectTests setup with real ControlService socket, Store, P1EffectAdapter, TargetGuard and subprocess driver. Only the host clock is advanced. The target is a disposable fixture.
- Minimal fix boundary is a current durable launch-authority check at the sink dispatch boundary, coordinated with existing authority locking and without extending expiry. Retain reconciliation/settlement of effects that already crossed the start boundary. Preserve the accepted operation and claims on denial or uncertainty.
- The accepted fixed-source contract resolves applicability. `docs/plans/2026-10-03-parallel-workflow-vnext/CONTRACTS.md` section 6 explicitly requires P3 to check the host lease before execution and retains worker/EXECUTOR result authority and accepted-operation resources after expiry. Its final paragraph plus section 3 P3 execution checks distinguish first physical start from reconciliation/settlement. `DELIVERY.md` Final code delivery accepts P0–P9 for repository scope while retaining ADVISORY/synthetic/live-host limits. R3 is therefore a reproduced repository-contract defect. It does not require a new product gate. Live host dispatch applicability remains UNVERIFIED.

## Interfaces and implemented boundaries

- Gateway identity comes from the admitted native turn. HostPolicy binds principal/scope to platform, transport/runtime profile and source identity, persists source/session locators, and reconstructs accepted scopes through current host policy. Task amendments invalidate dependency basis and old result eligibility. InputAdapter records durable queuing, actual outgoing request inclusion and an observed response separately.
- The existing host-owned SQLite task store remains unique. ExecutorRouter selects the pinned native/process binding and uses the same attempts, inputs, events and results. ProcessBridge is an opt-in execution backend with fixed host argv/env, bounded output and timeout. It advertises no live input/resume capability and makes no OS-sandbox claim. Its receipt, verifier result and process-group quiet are independent.
- Stops persist intent and continue until quiet evidence. Same-host takeover retains bridge/input objects and reconciles the same attempts. Cold unknown execution retains claims. Runtime input handoff is bounded by logical missing-message identities. These are source-reviewed behaviors with controlled test evidence, not actual-provider or production assertions.
- The four patches cover native schema lifecycle, delegate task/child dispatch and cleanup, request/tool consumption guards and gateway startup/turn/shutdown. Their source was fully read. A full patched pinned-Hermes install/crash/SSE/cancel test was NOT_RUN here.
- The fix21b observer module `deploy/mimi_cli/mimi_org_native_observations.py` was fully read as an adjacent consumer. It unwraps ExecutorRouter.native while preserving direct NativeExecutor mounting, checks hook attachment, excludes process bindings from native counts and revalidates Core source authority. The controlled direct and routed tests both passed with the real Core/App/C1/Runtime/event/router chain. Launches are explicitly controlled fixtures.
- `prepared-comparison.json` compares the existing observer-repair candidate's 24 orchestration files and observer module against fixed Git bytes. All matched. This is prepared-candidate identity evidence. The earlier `55ad58d45ccff8e80f3e23ab1b6822bd7137dfc8` observation came from parent assisthub repository discovery and was incorrectly attributed to Hermes. That attribution is withdrawn. The actual native repository with its own `.git` is `/Users/jeonchoi/Documents/Codex/2026-11-02/v1-c0-harness-harness-hermes-dsh-2/work/repos/hermes`, pinned to `c07501ec411b5364e5b12b7258c25a6a4c758545`. Nine relevant native files were compared byte-for-byte against this Git object. All nine files in the raw CI source match. Five in the prepared kernel match, while four patched seams differ. `native-provenance-correction.json` records each exact blob and SHA-256. No raw/prepared directory is assigned a native Git HEAD through parent discovery. Its install manifest, running import origin and full native tool-loop were not reaccepted by this worker. The isolated installed-plugin approval tests passed within the source suite, with controlled ports.
- Parallel-control exposes a separate engineering control API, host-bound authority, short SQLite transactions, effect admission/readback and cold succession. It is not evidence that the external host `dispatch.sh` uses this code. The README declares autonomous flags off and surfaces ADVISORY. Store and capacity still implement their local 1–6 worker policy. No live-host capacity, successor transfer or MGRS adoption is inferred from that local policy.
- ControlDispatch is a host-only admission/fence/readback seam. It records operations around an upstream Hermes run. Real HTTP caller wiring and SSE event/identity/cancel/reconnect closure remain unverified. Proposed MGRS governance requirements were not treated as implemented runtime or as proof of absent functionality.

## Executed checks and retained failures

| Check | Actual outcome | Evidence and interpretation |
| --- | --- | --- |
| Fixed blob verification | PASS, 162/162 | `source-verification.json` |
| Syntax scanning | PASS for scoped Python files | `coverage.json`. Parsing is separate from semantic review |
| parallel_control suite | PASS, 221 tests | `parallel-tests-fixed.log`, exit 0. Temporary SQLite/socket/process fixtures |
| Orchestration suite, final attempt | 74 passed, 1 failed, 2 skipped | `orchestration-tests-final.log`, exit 1. Remaining failure imports missing psutil in auxiliary Hermes. Full acceptance incomplete |
| Observer direct and routed | PASS, 2 tests | `observer-tests-closure.log`, exit 0. Fixed extracted Core/App/observer/router code, controlled launch |
| R1/R2 and process positive control | Reproduced twice | `repro.log`, `repro-repeat.log`, both exit 0 |
| R3 lease/launch gap | Reproduced twice | `repro-effect-lease.log`, `repro-effect-lease-repeat.log`, both exit 0 |
| Full prepared native kernel/provider/SSE | NOT_RUN / UNVERIFIED | No production operation or provider request belongs to this audit |

Initial test outcomes remain in their original logs. System Python initially lacked pytest. The local artifact venv supplied pytest/pytest-asyncio/PyYAML, later httpx and python-dotenv. Initial parallel tests ran 221 with two errors because blob extraction had lost the executable mode of the adjacent controlled-run wrapper. Restoring its Git executable mode in the disposable copy produced the 221-test PASS. Initial observer tests failed because ui26_native_turn and its transport dependency were absent from the isolated import path. Adding their fixed objects produced both PASS results. These are TEST_HARNESS/ENVIRONMENT repairs confined to the artifact tree.

Earlier orchestration attempts retained 7 failures/68 passes/2 skips, then 2 failures/73 passes/2 skips, then 1 failure/74 passes/2 skips as dependencies were added. The last failure is a missing auxiliary Hermes dependency, not established product regression. The two skipped full-Hermes checks remain NOT_RUN. The auxiliary Hermes source used for imports is outside the fixed assisthub object and is explicitly separate evidence.

Commands and assertions are in `repro.py`, `repro_effect_lease.py`, the retained logs and `observations.json`. `test-requirements.txt` records the local interpreter dependencies. Logs replace workspace/home prefixes and contain controlled fixture state. No secret or raw-session file was deliberately opened or copied. No Git/product/provider-default/production mutations were performed. Existing tests use disposable temporary roots and child processes. No workers were launched.

## Remaining content work

The machine-readable remainder lists every exact unreviewed range. In particular the memory provider/transport/projection, tavern persona/context engine, school/media ingress, search policy, WeCom outbox/probe and most parallel supervisor/runners/contracts/evaluation/workshop consumers still need bounded source review. Test execution does not close those source ranges.

Root should merge these facts into the existing report and NEXT while preserving the failed/unexecuted checks. The next source-review nodes are the unreviewed production files below, followed by their caller/consumer closure and the separately inventoried test/config remainders. No global audit completion is claimed.

## Continuation findings and contract readback

R1/R2 remain assigned to runtime-repair by root. This worker made no source fix.

R3 additionally reproduces a first physical start after `Store.stop_controller_writes` returns ok and `handoff_state.new_writes_allowed` is false. See `repro_effect_stop.py` and `repro-effect-stop.log`. This is a separate observation under the same launch-fencing root. The existing `test_F07_live_process_lock_outlives_controller_ttl` was rerun and passed in `lease-settlement-control.log`. It launches before expiry, retains the claim/target lock while running, and settles after expiry. That accepted positive control must continue to pass. Neither a new first launch nor settled old work is inferred from ACCEPTED alone.

### R4 — P2 — Root path scope is missed by evidence overlap

- Locations `engineering/parallel_control/evidence.py` lines 21–23 and 49–50, `integration.py` lines 61–72, and accepted root-path representation in `contracts.py` lines 28–32 and 517–520.
- Trigger a ChangeSet with `dependency_paths=(".",)` and `changed_paths=("src/runtime.py",)` with otherwise matching valid evidence. The real `can_reuse` returns reusable=true and required_validation=false. Its shared `_overlap` helper treats `.` as a literal filename prefix, whereas Integration._covered explicitly recognizes `.` as root.
- The same helper in Integration._scope_reason accepts a changed child path with `shared_paths=(".",)` and `interface_paths=(".",)`, despite no registered shared-path coverage and no counterpart smoke binding. This bypasses the declared scope checks at this pure validation boundary.
- Reproduction `venv/bin/python repro_evidence_root.py`, `repro-evidence-root.log` and independent repeat, both exit 0. Real typed contracts and pure production functions use synthetic paths and evidence. No Git operation is performed and no finalizer is mocked.
- Fix boundary is the existing shared overlap helper and its root-scope regression tests, preserving component-boundary matching such as src versus src-other. Existing tests cover src-prefix and lockfiles but omit root `.`. No provider or production conclusion follows.

The follow-up source suite uses private audit HOME/HERMES_HOME and verified raw native bytes. After adding psutil and its next missing import requests only in the audit venv, orchestration returned 75 passed and 2 skipped in `orchestration-requests.log`. Earlier failed results remain preserved. The optional full native patched-root checks are still NOT_RUN.

## Final assigned-file content review

All 162 scoped fixed blobs have now been semantically content-reviewed, including the 29-file test/fixture remainder. Exact inspected ranges and per-file semantic boundary notes are in coverage.json. Unreviewed scoped content is empty. This completes the assigned file review only. Test acceptance, installed kernel, actual provider and production remain separate, bounded outcomes.

The original R1/R2 counterexamples remain under 21b86af3 and were not repeated after root assigned/implemented repair. R3/R4 now belong to engineering-fences for implementation. This worker changes no product source.

### Fixture requirements retained by semantic review

- Memory tests deliberately separate frozen FakeCore protocol checks from genuine Core Store/socket and actual native loader/request conversion. Their 58-test PASS covers controlled state only. Original row CAS metadata, owner/scope replay digest and withdrawal monotonicity remain actual assertions.
- Gateway tests require full patched Hermes for their native asynchronous child and whole-host crash/cold-reconstruction scenarios. Their provider and credential ports are fixtures. The two original optional skips do not establish these assertions.
- School native tests require real c075 admission/event/session methods, hash-bound current ingress patches, real slash_confirm bytes, authenticated broker/Core/native selection, and retained source/processing expiry/EOF checks. Missing local installer/helper files and hard-coded prior-machine source paths are harness roots. They must be satisfied by genuine fixed sources before evaluating the underlying assertions.
- School media fixtures still exercise current MaterialRegistry validation. Their permissive legacy host projections or arbitrary synthetic bytes cannot be assumed to satisfy newer canonical material ownership/type requirements. A failure in this layer needs its actual rejection reason, not a blanket label. No assertions are removed or rewritten to pass.
- Outbox tests use real local durability/locking/state machines and controlled adapter I/O. Their negative ACK, ambiguity, replay, predecessor chain, rate, sensitive archive and storage-failure assertions are distinct. The optional native media mixin snapshot remains a separate NOT_RUN result if its fixture is missing.
- P9 acceptance source deliberately retains F05 BLOCKED for unavailable native leader hot handoff. F08 and Integration tests create disposable Git fixtures. Their original unit-suite results remain scoped to those synthetic repositories. The entire P9 acceptance directory has not been newly run in this read-only audit.

A genuine c075 native fixture was exported through read-only Git archive under school-native-pristine. Twelve required native files were compared against the actual native Git object, including the exact slash_confirm hash already required by the tests. school_fixture_paths.py redirects only test source/state locators into the allowed audit directory. It does not replace native admission, issuer, broker, receipt or product behavior, and it changes no assertion or source blob. Results are recorded below when complete.

## Final school fixture classification and assigned-scope result

**Assigned semantic review is complete for all 162 fixed files.** All 76 production files, configurations, documents and scoped tests/helpers have full exact line coverage. The post-test Git-blob readback still matches all 162 fixed objects. No remaining scoped content is hidden behind syntax scanning or execution counts. This does not claim a global product audit or overall test/native acceptance.

The original 93 school failures are completely accounted for by first exception groups in fixture-classification.json. There are 68 missing fixed installer/support dependency failures, 12 unavailable old snapshot path failures, 8 media fixture/projection failures and 5 legacy direct-selected-original positive mismatches. No group count is a count of product bugs.

The 8 media-layer failures have a real production-port repro in school-media-fixture-root.log. The actual registration path raises MMRecoveryError with mm_current_submission_authority_unavailable because load_ingress_registry now binds MMJobStore.recovery_guard, while the old media fixture prepares a host projection without a ready submission domain. The no-MM fallback remains valid. The positive fixture must acquire real current MM authority instead of mocking away this guard.

The five manual/document positive tests supply an injected legacy input selector through NativeFixture, while current source explicitly refuses it without the current selected-original native protocol. Durable Core receipt/no-retry requirements remain valid, but the old positive ingress is stale. It must be paired with the real native selection/approval producer. No test assertion was weakened.

A genuine native fixture attempt used fixed source bytes under the audit directory, exporting c075 from the actual native repository. Its original whole-suite result was 76 failed/38 passed/22 subtests passed, exit 1. Of these 76 failures, 53 retained a duplicate qualified-module PIN locator, 8 lacked actual native callback method closure in test_material_authority, 8 retained the MM guard mismatch, 2 hit AF_UNIX path-length limits, and 5 retained the stale selected-original ingress expectation. These are recorded with exact test identities and messages in school-failure-groups.json.

The locator adapter was corrected to cover both imported module identities, then one original exact_pinned patch composition test passed with 5 tests deselected. It verifies genuine installed-method composition, expected ingress hash, idempotence and drift refusal. Its result does not certify the remaining native workflow cases. Filling the missing callback with a no-op, fabricating old snapshot files, relaxing hashes or lowering result assertions would invalidate this review. None was done.

Existing tests use disposable temporary state, and some support helpers explicitly fall back to /tmp before cleanup. Persistent artifacts and the exported native fixture remain under audit-runtime. No shared native runtime, original source, credential or production state was changed. R1/R2 are root-owned repairs and R3/R4 are engineering-fences-owned repairs. This read-only worker supplies no repair acceptance for those later candidates.

Required follow-up acceptance remains scoped to genuine current MM fixture provisioning, complete real native method extraction, original selected-source producer wiring, and supported short Unix-socket fixture locators. The original source/native optional skips and the unexecuted P9 acceptance directory remain NOT_RUN. No actual provider or production test occurred.
