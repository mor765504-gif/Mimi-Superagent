# Final fixed-source Core audit closure

本件为固定审计原件的私有仓发布副本；对应逐文件覆盖为 [core-audit.json](core-audit.json)。下文原件中的脚本、日志和临时目录名称仍指原私有审计目录，不是本目录的同名全局库存，也不表示这些原始工件全部已发布。当前修复和部署状态只读 [NEXT](../../program/NEXT.md#current-20261111)。

Candidate `21b86af389432142ea6db527f8e5f29f53f35322`, 2026-11-11. **All 182 scoped tracked files are now closed, with zero scanned/unread scoped production files remaining.** The final continuation fully read the 19 remaining source/text files in bounded nontruncated chunks and completed a legitimate non-code review of the generated airport JSON. `coverage.json` records exact blob and inspected ranges/method per file. Earlier checkpoint reports below retain their original counts and outcomes as history.

This closes the assigned source audit. Runtime acceptance, real providers, production, current repaired candidate and full test-assertion content coverage remain separate. Root owns the current repair-delta review. No conclusion here claims those repairs passed or reclassifies the original CORE-01–06 reproductions. Only artifacts under this audit directory were written by this worker.

## Final new counterexamples

### CORE-07 — medium — timetable rebuild fails after event tracking was recorded

Path `core/assisthub_core/projections.py` line 264, paired with registered schema23 foreign keys from tracking rows/requests to events. Trigger follows actual public Store commands. Three synthetic weekly attendance observations create one inferred timetable event. manage_event_tracking records its handled status. cancel_event cancels it. sync_timetable with explicit rebuild=True then attempts to DELETE the event before recreating it.

Expected rebuild succeeds while preserving required tracking/history semantics. Actual result is sqlite3.IntegrityError, FOREIGN KEY constraint failed. The outer transaction rolls back and the original event remains cancelled, so this repro establishes a rebuild failure, not partial data loss. `repro_final.py` executes that sequence without target behavior substitution. Evidence `logs/repro-final.log`, exit 0 with defect-confirming assertions.

Fix boundary is the timetable rebuild lifecycle and tracking/version compatibility. Prefer identity-preserving reactivation with correct version invalidation, preserving historical receipts. Do not remove historical migrations/FKs or cascade away prior evidence to make rebuild pass. Relevant existing test assertions at `core/tests/test_projections.py` 165–175 verify cancelled-event rebuild without ever adding tracking. That test therefore passes alongside this counterexample.

### CORE-08 — medium — valid nonobject JSON terminates the MCP stdio loop

Path `core/assisthub_core/tools/mcp_server.py` 352–355 and 393–406. serve catches malformed JSON syntax, but hands any successfully parsed value to handle_message. The first msg.get raises AttributeError for [], null or 1, which escapes the loop. Expected behavior is a JSON-RPC invalid-request response while retaining the stream. Actual behavior terminates serving and prevents subsequent requests on that stream.

`repro_final.py` invokes actual serve using StringIO and the existing fixture dispatcher. No business dispatch is reached or mocked away. All three nonobject shapes independently reproduce the escaped AttributeError. Evidence `logs/repro-final.log`, exit 0. Scope is trusted local MCP transport robustness, with no remote exploit or production outage claim.

Fix boundary is input-shape validation at the JSON-RPC framing boundary, with a subsequent valid-request survival assertion. Existing MCP subprocess assertions at `core/tests/test_mcp_server.py` 211–267 use object-shaped initialize/list/call requests. They do not cover nonobject JSON. Other dispatcher/tool failures are explicitly converted to protocol/tool responses and do not exercise this framing case.

## Final verification

- Airport data structural/provenance review passed for **all 7,884 entries**. Duplicate keys are rejected before dict construction. Every key matches uppercase three-letter IATA syntax. Every value is a trimmed nonempty string and resolves through installed ZoneInfo. Attribution is concrete in travel/contracts.py 53–54, which names airportsdata==20260905 extraction, paired with the adjacent MIT notice attributing Mike Borsetti and mwgg/Airports. `airport-validation.json` pins data and notice blobs. The original upstream extraction was not reconstructed, installed tzdata version stays UNKNOWN, and no airport fact is claimed current.
- First final test invocation stopped during import because fixed snapshot lacked deploy/hermes/ui26_routines.py. Required fixed tracked Python sources were extracted to the artifact snapshot. This was a harness extraction failure, retained in `logs/final-tests.log`.
- The next selected suite executed **191 tests in 12.140 seconds, 190 passed and one import error**. The error was the routine hard-crash test's missing frontend server package, retained in `logs/final-tests-fixed.log`. Its fixed frontend/server source was then extracted and snapshot/frontend added to PYTHONPATH. **The affected routine hard-crash test passed independently**, exit 0, `logs/final-routine-closure.log`. This preserves the original error and reuses the other 190 results because only the missing dependency path for that isolated node changed, with the same scoped fixed blobs.
- **Three native transport pytest tests passed in 0.37 seconds**, exit 0, `logs/final-native-tests.log`. Fully read assertions exercise actual local peer UID checks, request/body binding, replay rejection, revoke, offline handling, absolute drip-response deadline and close/drain preservation of an in-flight Store write. Their peers/provider data are synthetic. This is local transport/lifecycle evidence, not real Hermes/provider acceptance.
- The final repro additionally verifies the two new counterexamples and airport structure. The initial and continuation test results and defects remain below. None of the counts proves full-product acceptance.

## Remaining source observations and boundaries

Profiles source separates original reserved SID, current routing head, revision and authorization generation. Admission requires a current single-use persisted signed envelope. Route fences bind the same Store/connection, actual identity and current route/config. A lineage verifier is explicitly host-supplied, executed outside the transaction and rechecked by CAS. Native transport verifies peer UID and retains Store ownership when drain is pending. Owned-socket recovery requires exact journal inode plus a refused listener connection and retained writer ownership. Source review establishes these mechanisms. External lineage correctness and installed host composition are outside this proof.

Routine state commits terminal source/pending/history together. Unknown provider effects remain durable and reconciliation checks configuration. Consumer callbacks run after source commit. Provider I/O in routine call remains under the Store mutex, so host callbacks must be bounded and avoid reentry. This is a source-observed concurrency responsibility, without a reproduced new deadlock or measured latency claim.

ASR completion rereads original/archive/coverage and current processing/source/enterprise authority across its commit boundary. The delegated port expects a verified held view supplied by its caller. It does not itself establish the trust of that external caller. No real decoder/provider/archive lifecycle was freshly executed in this final continuation. Prior source-level and recorded runtime evidence retain their original scope.

Mail reconciliation heuristics are review-only, with no automatic task completion/waiting receipt in the reviewed matcher. Numbered source confirmations and finite typed interpretation remain the write authority. Brief reads canonical objects where configured and reports missing coverage separately. Some MCP descriptions still describe automatic source due-date rescheduling although sync_source_tasks now emits a due-mismatch review candidate. This is a source documentation mismatch, not an additional executed data mutation defect.

Travel amounts, eligibility, source groups, conditional hypotheses and unknown effect recovery remain distinct in source. Local pricing tests cover deterministic arithmetic, stacking/order unknowns, malformed or missing charge bases, budgets and currency separation. Current offer availability, personal eligibility, external send atomicity and all upstream airport facts remain UNVERIFIED. No external source/provider was queried during this audit.

Final coverage satisfies the 182-file source inventory with exact fixed blobs. Tests/config/interfaces retain their separately enumerated status. Root should incorporate these coverage facts and CORE-07/08 into its existing report/NEXT, then independently review the final repaired candidate. No new project master ledger was created.

---

# Continuation checkpoint — current coverage supersedes initial counts below

Fixed candidate remains `21b86af389432142ea6db527f8e5f29f53f35322`. On 2026-11-11 the continuation fully inspected another **85 scoped files**, advancing full semantic coverage from 77 to **162/182**. The remaining **20 files** retain explicit blobs and exact remaining ranges in `coverage.json` and `unreviewed.md`. Source audit is still incomplete. This context-limited checkpoint does not establish scope completion. The initial report below is retained verbatim, including its original counts and defects.

## New reproduced findings

### CORE-05 — medium — default finance read deadlocks on an unwrapped Store

`core/assisthub_core/enterprise_finance/repository.py` lines 147–155 acquires `_guard()` then calls read_revision, which takes `_guard()` again at 133–135. Default Store owns a non-reentrant Lock. A real Store with a synthetically created current document and revision hangs before it can report missing completed evidence. A bounded subprocess reproduces the hang and captures the exact nested-lock stack after one second. At three seconds subprocess.run kills/reaps its child. Caller-owned transaction control promptly raises CurrentEvidenceUnavailable.

Expected behavior is evidence or explicit domain unavailability, without blocking its own writer. Effect is indefinite default API blocking. The existing server/Memory composition wraps Store's lock with a reentrant writer fence, and the reviewed host financial answer/export caller at `deploy/mimi_cli/enterprise_service.py` 1070–1146 explicitly uses caller_owned=True. This narrows exposure. No production hang is asserted. Fix only the internal nested-read boundary while preserving caller-owned transaction responsibility and the original Store lock.

Reproduction `repro_finance_deadlock.py`, exit 0 with defect-confirming assertions and stack, `logs/repro-finance-deadlock.log`. Relevant read assertions in `test_enterprise_finance_jobs.py` exercise default repository revision/job/edit operations and caller-owned rollback, but not this default nested evidence read. `test_enterprise_finance_answers.py` 35–85 uses caller-owned evidence reading.

### CORE-06 — medium — malformed negative usage becomes negative cost

`core/assisthub_core/usage/normalize.py` 17–23 and 105–122 accepts negative integer token counts. `contracts.py` 336–349 does not constrain their sign or cost sign. `usage/pricing.py` 101–108 clamps billed input but retains negative output, producing a negative estimate. Real normalize → price → validate_usage → Store.record_usage → get_ai_cost accepted input_tokens=-100 and output_tokens=-10, and persisted/aggregated **-0.000006 USD**.

Expected behavior is rejecting malformed negative measured counts or preserving them as unknown with an explicit error/gap, rather than reducing aggregate spend. Trigger is malformed provider/client data. No real provider was queried or observed emitting such data. Fix boundary is usage normalizer and contract validation with negative/malformed input tests, retaining existing unknown/estimated semantics and raw evidence. No price-table refresh or public pricing correctness claim is made.

Reproduction `repro_usage_negative.py`, exit 0, `logs/repro-usage-negative.log`. Fully read `test_usage_normalize.py` and `test_usage_ledger.py` assert positive mapping, unknown preservation, replay and invalid unknown-cost=0. They do not exercise negative measured counts/cost.

## Continuation verification and source observations

- Fixed-snapshot suite from snapshot cwd passed **119 tests in 0.695 seconds**, exit 0. Modules cover finance jobs/answers/facts, transcript/minutes, learning/research/resources, and six usage modules. This is additional scoped deterministic evidence, not full global acceptance. Full assertion review remains separately recorded from execution.
- First continuation test attempt ran 117 tests and ended with one missing deepseek_bridge import. The required fixed bridge/deepseek_bridge.py and bridge/ai_transport.py blobs were then extracted into this artifact snapshot. Retry passed. The original failed attempt remains `logs/continuation-tests.log`, successful retry is `logs/continuation-tests-fixed.log`. Existing best-effort FailingSink tests intentionally log a TypeError while passing.
- Financial domain reads/updates retain customer/document resolver responsibilities. Under caller-owned mode, financial revisions, jobs, attempts, initial-import receipts and exports reuse the same Store transaction. First-import parsing producer runs inside its transaction, so external producer runtime behavior still depends on host wiring. Generic parsing/network/model placement cannot be certified from this primitive alone.
- Meeting task confirmation uses same-connection intent/task/event association and rejects a colliding task request key unless the full creation-event binding agrees. Transcript and minutes repositories preserve caller-owned commit/rollback. Minutes source indices establish provenance, without semantic entailment. Tests include real SQLite rollback, reopen, cross-domain isolation and revision competition.
- Learning claim/read/commit checks enrollment owner/profile, source revision and lease before/after blob reads. Query performs a second active/revision check before returning. Research/resources use the existing P34 ContextVar commit fence, preserving cancellation checks at transaction boundaries. Durable resource sends retain unknown outcomes and require negative readback before marking failed. The authorization proof at actual external send remains a consumer responsibility.
- Notification/schedule source review shows native admission persisted before effects, continuous NotificationFence ownership, current event/native/channel rechecks and uncertain state for unknown dispatch. Subscription sending persists its intent before send and avoids repeat prepare. Actual external notification delivery is outside this local synthetic scope.
- Case/interpretation review confirms later child refusals raise CommandAbort and retain same-Store rollback. Stored target identity, current observation confirmation and scoped replay are distinct checks. Admin phase code explicitly accounts for Context's older equality semantics and refuses mismatched provenance receipts, narrowing CORE-04's effect in that caller.
- Generated airport data provenance now has concrete evidence at travel/contracts.py 53–54, specifying airportsdata==20260905 extraction, plus the adjacent MIT attribution. The data remains structurally scanned. Project modules containing named FakeRepository/fixture helpers remain project-maintained mixed-purpose source, not vendor/history exclusions. Pending SQL was read as actual source, and its comments/registry membership distinguish numbered business migrations from private Workshop tables.

The assigned repair workers' product files received no edits from this reviewer. Existing CORE-01–04 findings retain their fixed baseline and original outcomes. Root separately reviews repair deltas. Continue the **20-file** remainder from coverage.json. The original static scan does not replace semantic review for those files.

---

# Independent Core audit checkpoint

## Identity and extent

Repository `mor765504-gif/assisthub`, fixed candidate `21b86af389432142ea6db527f8e5f29f53f35322`, observed 2026-11-11 on macOS 27.2 arm64, Python 3.12.16, SQLite 3.53.1. Scope inventory is exactly 182 tracked files under `core/assisthub_core`, totaling 24,100 lines. Sources and tests were extracted with `git cat-file` into this artifact directory. Product files and Git state received no writes from this worker.

This checkpoint completes semantic review of 77 scoped files, including all 42 registered SQL migrations and byte-identical fragments. Another 98 files have only automated AST/structural scans and 7 remain unread. All 105 files needing semantic review are persisted individually in `unreviewed.md` and `coverage.json`, with fixed blob and exact remaining ranges. This is incomplete scoped audit coverage. Global Mimi audit acceptance remains UNVERIFIED.

`coverage.json` inventories production and tests separately. `tests-inventory.json` enumerates test functions, their source ranges, assertion calls and domain classifications. AST enumeration does not establish behavioral coverage. Full-content review includes four substantive test modules, plus an empty test initializer. The full `test_context_scope` assertions have not been read, although its tests executed in the fixed focused run.

## Reproduced defects

### CORE-01 — high — restore accepts a package missing a DB-referenced original

- Path `core/assisthub_core/backup.py` lines 116–136, 169–198.
- Trigger. Snapshot a real Store containing a blob and ingested envelope referencing it. Remove its SHA from manifest `blobs`, leaving database and row counts intact. Restore into new targets.
- Expected. Reject an incomplete package before publication.
- Actual. `restore=True`, restored database has one blob row, corresponding restored file is missing. `repro.py` executes actual Store, ingest, snapshot and restore without substitution.
- Effect. A successful restore receipt can accompany unavailable original materials. This can also silently accept a damaged/incomplete manifest, without requiring a corrupt SQLite database.
- Fix boundary. Compare the staged database's complete blob dependency set with the manifest before publishing. Validate referenced payload/artifact dependencies consistently. Retain schema42 and historic migrations. Extend missing-blob tests to cover an omitted manifest entry, rather than just a missing listed file.
- Evidence `logs/repro.log`, CORE-01, repeat execution exit 0 with assertions confirming the defect. `test_backup.py` lines 58–75 tests missing/corrupt *listed* blobs, leaving this counterexample open.

### CORE-02 — high — alias paths admit two Store writers to the same database inode

- Path `core/assisthub_core/store.py` lines 471–501.
- Trigger. Open a Store at `core.db`, create `alias.db` as a symlink to it, open another Store at `alias.db`.
- Expected. Second writer rejected under the single-writer contract.
- Actual. Both Stores open with identical `database_identity` and both commit tasks, producing two rows.
- Effect. Per-Store mutexes and writer ownership are no longer exclusive. This invalidates assumed process ownership/fencing. No corruption or duplicate external send was observed in this repro.
- Fix boundary. Bind the writer lock to canonical database identity before opening/migrating, with a stated hard-link policy and negative alias tests. Preserve existing close/restart behavior.
- Consumer boundary. `memory_service.py` lines 922–951 refuses a leaf symlink in host preflight, and `server.py` lines 545–560 uses that preflight. Thus this repro proves the public Store API invariant breach. It does not demonstrate a symlink bypass through normal CoreServer preflight. Hard-link and lock-file replacement exposure remain untested hypotheses.
- Evidence `logs/repro.log`, CORE-02. `test_store.py` lines 102–110 verifies a second writer at the same spelling, without an alias.

### CORE-03 — medium — Memory shutdown wrapper leaks the pinned database descriptor

- Path `core/assisthub_core/memory_service.py` lines 254–275, paired with `store.py` lines 497–500 and 519–535.
- Trigger. Construct a real Store, bind host memory with provisioning, call its instance `close()`.
- Expected. SQLite connection, lock descriptors and pinned database descriptor all retired exactly once.
- Actual. `os.fstat(store._database_fd)` still succeeds after close. The memory wrapper closes SQLite and writer-lock descriptions but omits the newer pinned database descriptor.
- Effect. Repeated in-process construction/shutdown can retain one database FD per instance. Descriptor exhaustion and prolonged inode retention are downstream source inferences, not stress-test observations.
- Fix boundary. Shared idempotent resource retirement that preserves memory revocation, captured-close protection and reused-descriptor semantics. Check both wrapped and unwrapped Store paths.
- Evidence `logs/repro.log`, CORE-03. `CoreServer` uses `bind_host_memory` on ordinary startup, and `stop()` ultimately calls the replaced instance close, so the composition is a normal host lifecycle path.

### CORE-04 — medium — metadata-only context corrections are discarded

- Path `core/assisthub_core/context.py` lines 182–195.
- Trigger. Create an item with domain/source_ref `old`. Upsert the same summary/lifecycle/importance/expiry with domain/source_ref `new` and correct expected_version.
- Expected. Persist the requested metadata correction and advance version.
- Actual. Reason `unchanged`, old domain and source_ref retained. The equality tuple ignores columns that the subsequent UPDATE supports.
- Effect. Context provenance/domain corrections silently fail while the receipt treats them as a no-op. Host `MemoryService` passes these allowed fields through the same command.
- Fix boundary. Compare the complete normalized effective record, preserving existing omitted/null/COALESCE semantics, owner/scope and request digest rules.
- Evidence `logs/repro.log`, CORE-04. `test_context.py` lines 35–48 covers summary updates and full unchanged records, without the metadata-only case.

## Source observations and remaining hypotheses

- Store.command lines 820–849 explicitly roll back CommandAbort before returning its typed refusal. Ordinary returned applied=False receipts commit any prior changes, as its docstring states. Whether every multi-effect caller raises CommandAbort correctly remains UNVERIFIED because interpretation/admin/reconcile production modules are in the persisted remainder.
- Task complete/reopen and day-plan changes share the Store transaction. Restore uses completion-version and completion-timestamp matching, with no external execution replay. `TrackingCore` explicitly relies on separate host Store bindings because legacy tasks/waiting/events lack row owners. Full cross-scope tool registry/host wiring remains unreviewed.
- Memory requests bind owner/scope through trusted selectors, validate scope/row CAS and reject caller-supplied identity. Recovery tickets are host objects, full state commitments include withdrawn/history rows, and restore publication creates QUARANTINED continuity. These are reviewed source mechanisms. Full crash durability and host-installed consumer acceptance remain UNVERIFIED.
- Material read, manual consent and processing consent intentionally have distinct lifetimes. Manual release consumes a ticket. Processing release is a repeatable current-publication fence. Each delegates to current original-source grants. The external TurnVerifier interface was fully read at its fixed blob and consumes signed nonces. UI26 ASR/native-source implementations are in the remainder, so those delegations have no full closure claim here.
- Skill execution persists unknown intent before publisher I/O, records readback, and leaves target locks for unknown outcomes. Recovery reads back instead of repeating apply. Save reserves MAX(version)+1 in a transaction separate from validation and insertion, at `skills_release/service.py` lines 86–99. Concurrent same-skill save collision is an untested hypothesis. A bounded concurrent real validator test is needed before classifying it as a reproduced defect.
- Duplicate lifecycle ownership is concretely demonstrated by CORE-03. SQL duplication is recorded by exact blob groups in `dependencies.json`. Registered migrations and unregistered copies/fragments have distinct responsibilities, so duplication alone supplies no deletion authorization.
- Deferred import cycles exist between tasks and ui26_task_restore, and between Store/Memory/service_host. The task cycle resolves through local imports after module initialization. Reviewed entrypoints imported and focused tests ran successfully. No cycle-induced failure was reproduced. Unused-interface conclusions remain UNVERIFIED.
- Airport timezone data is bundled third-party-derived content. `travel/AIRPORT_DATA_LICENSE.txt` carries MIT attribution to Mike Borsetti and mwgg/Airports. JSON structure was parsed, values were not individually reviewed. Other files are provisionally classified project-owned by their repository role. Historical authorship and upstream source/license reconciliation were not executed. Optional `av` import is visible in Store audio/WebM validation. The complete import inventory is source-derived in `dependencies.json`.

## Executed verification

1. Fixed snapshot focused suite, exit 0, **101 tests passed in 2.048 seconds**. `logs/fixed-focused-tests.log`. Modules cover backup, Store, context, context scope and integration migrations. Invoked from snapshot cwd to prevent imports resolving into the concurrent worktree.
2. Four deterministic synthetic repros, exit 0. Assertions confirm defects rather than expected-correct product behavior. `logs/repro.log` and `repro.py`.
3. Preliminary focused run, exit 0, 138 tests in 9.378 seconds. It ran with the workspace as cwd and is superseded for fixed-candidate acceptance by step 1. `logs/focused-tests.log` retained.
4. Broad discovery diagnostic, exit 1, **1693 tests, 24 failures, 133 errors, 2 skips**, 319.312 seconds. `logs/tests.log`. This run has incomplete extraction and mixed import roots. It is preserved as a failed test attempt, with acceptance UNVERIFIED for the fixed candidate. It supplies no full-core PASS or established product defect attribution.

Observed broad-run causes include 66 missing query fixture paths, 38 missing comparison fixture paths, 11 `hermes_constants` imports and 22 source-path mismatch assertions. Two student deadline assertions returned `source_coverage_incomplete`; their product-versus-harness cause remains untriaged. These counts group exception text, they are not independent acceptance assertions. Full broad-suite closure needs a fixed extraction of the actual external fixture/deploy/Hermes dependency set before another attempt. The first run's failures remain recorded.

Read migration assertions explicitly preserve populated v18 DDL/data/blob bytes, reject newer schema, and roll back late v41/v42 collisions. They simulate old contracts using the current migrator capped to a historical registry. They do not execute an installed old runtime or production migration. No historical migration was changed or regenerated.

## Reproduction entrypoints

Run from the repository root with the existing read-only venv.

```sh
PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="$PWD/.local/audit-core/snapshot/core:$PWD/.local/audit-core/snapshot" \
.local/backflow-venv/bin/python .local/audit-core/repro.py
```

For the focused suite, change cwd to `.local/audit-core/snapshot`, set PYTHONPATH to its `core` and root, and invoke the existing venv by absolute path with `-m unittest -v core.tests.test_backup core.tests.test_store core.tests.test_context core.tests.test_context_scope core.tests.test_integration_migrations`. `commands.json` records actual commands and statuses.

## Handoff

Root can integrate these facts and coverage into its existing report/NEXT. Prioritize the four reproduced issues by their fix boundaries. Continue the 105-file semantic remainder from the exact blobs recorded in coverage, especially contracts/protocol/tool registry, UI26 profiles/routines, interpretation/admin, learning/resources/research, enterprise, scheduling, subscriptions and usage. Test assertion review still has a separately enumerated remainder.

Artifacts only were written by this worker. No commit, push, product implementation or production action was performed. Rollback of this audit consists of removing its artifact directory after root retains needed findings and evidence. No implementation fix is included.
