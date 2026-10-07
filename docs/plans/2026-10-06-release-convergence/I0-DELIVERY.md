# I0 shared contracts stage

Updated 2026-10-07. A/B/C constructed and independently accepted locally;
final integration checks below. No domain, deployment or merge acceptance claim.

## Authority and baseline

P0 released `70f0ad28982d9794dd81974e8489a804110307f0` after PR234 merge.
C1 verified freshly fetched origin/main equals that release and created
`codex/rc-d02-i0-20261007` in `.worktrees/rc-d02-i0-20261007` from it.
P0 owns programme, downstream-domain and merge gates. C1 owns this stage's
Git, scoped publication and draft PR. Workers perform no Git operations.
WaveR and local main are not construction targets. Prior evidence and binding
D01–D09 decisions: [WAVE-R-DELIVERY.md](WAVE-R-DELIVERY.md).

## Amended plan and ownership freeze

The user-selected repository workflow supersedes the old implementation plan's
Superpowers routing boilerplate. Scheduling is manual/ADVISORY; no engineering
controller infrastructure is enabled. One shared writer at a time, sequential
A → B → C; fresh Luna High acceptance before each shared-owner handoff.
Sol 6.1 High owns implementation and same-task repairs; Luna does not repair.

| Package | Owned paths | Contract and acceptance |
|---|---|---|
| A | `core/assisthub_core/schema_v19.sql`, `contracts.py`, `store.py`, narrow new `case_persistence.py`; `core/tests/test_integration_migrations.py`, `test_store.py`, `test_contracts.py`, `test_tool_allowlist.py`, `test_registry.py`, new `test_i0_persistence.py` | v18→19 atomic preservation/FKs/older reader rejection; pure Case/relation/interpretation validators; typed transaction abort; narrow exact Case/interpretation receipt persistence. No S evaluator or Case business commands; tools remain unregistered. |
| B | `core/assisthub_core/contracts.py`, `core_protocol.py`, `server.py`, `tools/mcp_server.py`; `core_protocol.py::CoreClient` (confirmed client boundary); `adapters/capability_contracts/mapping.py`; `adapters/moodle_gateway/service.py`; directly affected Core contract/protocol/server/MCP tests and capability/Moodle tests; boundary tests under grounding/search_evidence/multimodal/research_export | Optional top-level capability_outcome uses response-only 1.1; no-field response and source ingestion remain 1.0; all eight capability statuses, strict fields/enums, null/error sanitization and actual consumer paths. Reader/builder before mapping emission. |
| C | `core/assisthub_core/contracts.py`, `core_protocol.py`, `server.py`, `store.py`, `context.py`, `tools/registry.py`, `service_host.py`, narrow new `memory_service.py`; client is `core_protocol.py::CoreClient`; `deploy/hermes/plugins/mimi_memory/{core_port.py,provider.py,__init__.py,README.md,tests/}`; directly affected Core transport/context/registry tests | Finite host-only memory service; server-owned selector mapping/read-write grants; no operation owner/scope authority; concrete port factory/native registration; real socket and pinned Hermes loader in synthetic HOME. No school profile activation. |

Paths requiring census are frozen by exact path in this note before the owning
Sol receives write authority. C1 alone edits this stage note and public delivery
reporting. No simultaneous shared-file writers, including during repairs.

### Binding D01–D09 amendments

- D01: narrow reschedule_task belongs in future typed effects; S owns source
  deadline cutover. No S/P/Q/L/U business implementation in I0.
- D02: typed refusal aborts the outer Store.command transaction before conversion
  into a receipt. No nested BEGIN or general-purpose transaction API.
- D03/D04: planner semantic digest includes locks/policy/timezone, excludes
  evaluated_at; validity remains separate. No day_plan row-version schema,
  Case metadata column or case_steps; admin phase is scoped typed context.
- D05/D09: preserve capability/v1 and four Core public statuses. The optional
  top-level capability_outcome enum is exactly existing CapabilityResult statuses.
  Presence selects tool-response 1.1; absence retains 1.0. Source ingestion 1.0
  and socket v1 are unchanged. No blanket shared CONTRACT_VERSION bump.
  Moodle's replaced nested payload requires actual bypass/queue/cache/error/export
  tests; mapping-only acceptance is insufficient. Other consumers receive boundary
  tests instead of blanket edits. Reader-first/minimum-version rollout is E-owned.
- D06: task/waiting/event links/effects are legacy/shared only; context requires
  exact binding. Material/evidence relations unavailable without a real resolver.
  case_events(owner_ref,scope,request_key,case_id,command,request_hash,receipt_json,
  recorded_at) has scoped unique key and FK, finite record_case/update_case,
  nonblank keys, canonical intent binding including target/expected_version.
  Successful original receipt is atomic and replays after later mutation;
  changed intent conflicts and refusals create no success event.
  interpretation_receipts uses scoped keys, canonical derived child keys,
  explicit receipt_json and typed intent effects_json; no generic ledger.
- D07: real memory transport over existing socket, with server-trusted mappings
  and grants. Concrete native registration is construction; activating a school
  profile is not. Preserve metadata-only tombstones and withdrawal CAS.
- D08: no speculative material/recovery persistence. ResearchService consumers
  stay intact; material/recovery authority and restored-egress quarantine remain
  with Q/L/E and P0.

### D10 — P0 structural contract freeze

- case_kind and relation_type are extensible identifiers matching
  `[a-z][a-z0-9_]{0,63}`; case_outcome is the same or null. Subject is nonblank,
  trimmed, with the existing bounded-text convention. Labels grant no authority
  and never select dynamic commands. Lifecycle remains open|closed, object kinds
  the existing six, effects exactly S seven plus D01 reschedule_task.
- Proposal has exactly `{request_key,proposal_hash,observation_refs,
  expected_versions,effects}`. No owner/scope fields. Host-producer request_key is
  nonblank <=256 characters; proposal_hash is lowercase 64 hex characters.
- Each effect has exactly `{type,args}`; finite type, object args, rejecting
  owner_ref/scope and model child request_key. S derives child keys and validates
  business arguments; I0 only validates structure, without copying semantics.
- observation_refs entries have exactly `{source,idempotency_key,version,
  content_hash}`: existing SOURCES, nonblank key, positive strict integer version,
  existing sha256:hex hash. S resolves actual source_events key/version/hash and
  checks freshness/authority.
- expected_versions entries have exactly `{object_kind,object_id,version}`:
  task|waiting|event|context|case, nonblank ID, positive strict integer version;
  duplicate kind/ID pairs rejected. S requires all mutated existing targets.
- At least one observation and effect; versions may be empty for creation-only.
  Bounds: 64 effects, 128 observations, 128 expected versions.
- Canonical proposal hash covers `{observation_refs,expected_versions,effects}`,
  excluding request/hash/trusted binding (receipt scope binds authority). Sort
  refs and versions deterministically, preserve effect order. S recomputes before
  effects. No arbitrary command list or network effects.

### D08 — future L/E readiness freeze (P0 supplied, not I0 construction)

No additional Core migration. L's planned `adapters/link_intake/retention.py`
stores opaqueRef + exact MaterialRef v1 + trusted owner/task binding + current
  authority-source selector only where an adopted reference lacks an existing
  domain record. Stored selectors/grants never prove current permission. Adopt
before durable consumption or temporary GC; no global pin table. Existing
resource_artifacts and school_artifacts/units retain ownership. Multimodal
materials.json/jobs.json/budget.json/result files preserve active/unknown jobs
and no-resend rules. Export pack/bundle/manifest generation is distinct from
actual delivery.

E backup manifests include those actual sidecars, outputs, receipts, spool and
mappings under a writer fence/stopped writers. Preserve existing 24-hour share
and 60-minute link expiries; invent no TTL. Read/derive/export refresh current
revocation authority; absent trustworthy post-backup current authority, affected
egress remains quarantined. No Core material catalogue or generic recovery tables.
L declares private sources explicitly because omitted ranking source defaults
public. Q owns ranking/extract until explicit L handoff. E clean-HOME CLI still
needs implementation; Linux acceptance uses an available normal CI host later,
not production (this Darwin host lacks systemctl/docker/podman). OAuth success
is unverified; doctor reports missing authorization truthfully. No further census.

## Verification and publication gates

RED focused → GREEN → affected suites → frozen candidate archive → fresh Luna
independent probes → owning Sol repairs → re-probe affected boundary.
Final candidate gets required suite plus explicit memory/capability/search/Moodle
and relevant multimodal/export boundary suites. No unnecessary full-base repeat.
Runtime: `/tmp/assisthub-wave-r-20261007/required-venv/bin/python`, declared
school/ebook manifests already installed; never mutate it. Use umask 0022 and
PYTHONDONTWRITEBYTECODE=1. Hermes interpreter is
`~/.hermes/hermes-agent/venv/bin/python`, source pin
`c07501ec411b5364e5b12b7258c25a6a4c758545`, synthetic HOME/HERMES_HOME only.
CLI logs, independent probes and archives stay private under
`/tmp/assisthub-i0-20261007/`; public summaries exclude private raw logs.

No production, deployment, external sends, credentials, real profile activation,
domain workers or merge. C1 publishes scoped commits, verifies remote SHA and
attaches a draft PR targeting main for fresh CI. Git publication is not runtime
acceptance. Rollback uses scoped code reverts; never deletes business data or
opens a v19 database with an older writer.

## Consumer and transport census

Production `to_core_semantics` callers are `adapters/grounding/mcp_server.py::project`
and `adapters/moodle_gateway/service.py::_response`. Grounding feeds search,
multimodal and export boundaries; Moodle replaces nested data and sanitizes errors.
B owns their boundary tests, not unrelated product rewrites. CoreClient lives in
`core/assisthub_core/core_protocol.py`. Existing server service dispatch is
`service_host.py` and provides a separate privileged host socket; C may extend
that finite service boundary plus a narrow memory_service module. These paths
are frozen before B/C dispatch.

## P0-approved A test-only addition

Observed required Core: 802 collected, 799 passed, three final schema literal
failures (19 versus stale 18), retained in private A-D10-core-required.log.
Same Sol A may change only current-writer final schema expectations to
contracts.SCHEMA_VERSION in:
- `core/tests/test_context_scope.py::ContextMigrationTests.test_v16_upgrade_preserves_rows_events_and_reader_does_not_upgrade`
- `core/tests/test_context_scope.py::ContextScopeTests.test_empty_database_reaches_v18` (current-version rename allowed)
- `core/tests/test_p34_ingress.py::P34MigrationTests.test_v15_rows_and_definitions_survive_atomic_v16_upgrade`

Historical fixture versions, no-reader-upgrade behavior and rows/events assertions
stay exact. No product guard change. Run these three GREEN then affected Core
once, followed by fresh independent Luna on frozen candidate.

## P0 B actual-consumer projection amendment

P0 found Moodle `contract.py::OUTCOME_STATUS_MAP` still maps partial to unknown;
injected all-eight converter tests prove wire handling, not native semantics.
B ownership adds only `adapters/moodle_gateway/contract.py` partial→CapabilityResult
partial projection and direct tests; Core status remains unknown. Require RED
unpatched gateway partial→service→Core/MCP/live+cached chain, retaining payload
and coverage. Local incomplete bundles/explicit not-found transformations must
report partial/unknown rather than stale ok/empty; running pending_count must
preserve the mapper's pending count. No Moodle/v1 schema change or broad rewrite.

## A construction checkpoint evidence

- Released baseline checked; dedicated branch/worktree created.
- A implementation finished; D10 RED 26 tests (4 failures,12 errors) retained;
  focused84 passed. Initial affected Core802/799pass/3stale-schema failures retained.
  Approved exact-three updates passed3/3, then final affected Core802/802,
  zero skips/failures. C1 inspected scoped diff and diff-check passed. Tests bind
  the A code frozen without further product edits into the next candidate commit.
- A Luna PASS at dd089156a9bfb0079d71ca8e9e714c132bb6b102: focused50/50 and four independently executed SQLite/Store probe groups (migration, contracts/hash, persistence/authority, abort/commit). Initial pytest-unavailable and malformed probe setup were TEST_HARNESS, corrected without runtime changes. C1 compared archive bytes with Git commit after probes; unchanged. A gate accepted, B owns shared files next. C not dispatched; no domain writer.

## Runtime/model attribution

These are requested CLI settings and observed headers, not backend attestation.
Native UI may show the Astra controller; construction/acceptance run as explicit
CLI processes with closed stdin. No Astra implementation or exploratory worker.

| Role | Model / effort | Session | Runtime | State | Private log filename |
|---|---|---|---|---|---|
| C1-I0 coordination | gpt-6-astra / high | 01a11530-7c35-7c61-a3bd-4fde30a60fc0 | native C1 | active, Git/coordination only | native chat |
| A construction and same-task fixes | gpt-6.1-sol / high | 01a11537-0ccf-76a0-b93c-8562d849d11f | CLI | finished, writer released | A-cli.log; A-D10-cli.log; A-schema-cli.log |
| A independent acceptance | gpt-6-luna / high | 01a11551-83b5-7740-97de-761acb5a2459 | CLI | PASS, exited, product read-only | A-luna-cli.log |
| B construction | gpt-6.1-sol / high | 01a11554-49d5-73c0-9573-8d99790b03d4 | CLI | finished, writer released | B-cli.log |
| B acceptance | gpt-6-luna / high | 01a11565-3334-7e53-94b6-d884244c37ef | CLI | PASS, exited, product read-only | B-luna-cli.log |
| C construction | gpt-6.1-sol / high | 01a11569-3dc1-7ca0-8588-98f16473836c | CLI | finished, writer released | C-cli.log |
| C independent acceptance | gpt-6-luna / high | 01a11574-b38a-7ce2-96a1-74a492dd856a | CLI | PASS, exited, product read-only | C-luna-cli.log |

## B implementation evidence (before independent acceptance below)

B changes four product files: contracts response section, capability mapping,
Moodle contract partial conversion, Moodle service projections. No CoreClient or
MCP product rewrite was needed: existing readers use the shared validator.
Omission emits 1.0; outcome presence emits 1.1; explicit null/unknown/version-field
mismatch reject. Shared CONTRACT_VERSION/source ingestion and ping remain 1.0.
Native Moodle partial now stays partial through live/cache/socket/MCP; local
incomplete bundles, explicit not-found, pending and export bypass outcomes are
covered. All-eight injected converter cases are wire evidence only.

Initial B RED:16 methods,21 failing+57 error subtests. P0 native-converter RED:
three real failures, then focused8/8. Final affected suites: Core94, capability16,
Moodle259, grounding44, search88, multimodal229, export46, official_sources58:
834 passed, no skips. Unchanged six suites retain their original B test baseline;
Moodle-only amendment reran affected Moodle paths. No full-required claim yet.

Retained environment failures: missing Node parse5 and Python yaml; stale Moodle
schema18 assertion. A subsequent PRAGMA user_version test and MCP lazy-import
mock capture were corrected TEST_HARNESS errors. Actual schema_meta is checked.
Declared attendance/moodle npm lock installed in task-private B-node with scripts,
audit/funding and browser download disabled. Worktree node_modules is a temporary
untracked symlink, explicitly excluded from scoped Git staging. B-venv reuses
WaveR dependencies read-only plus existing declared Hermes PyYAML6.0.3 pure
module; shared runtimes unchanged. Multimodal uses B-venv. Private raw evidence
is in B-*.log under task /tmp, never Git. Older strict readers reject 1.1; E owns
reader-first rollout. B frozen for fresh Luna next; no deployment or merge.

## Future S deadline cutover checkpoint (P0, no I0 construction)

D01 source-deadline provenance remains an S integration decision before cutover.
Existing projections.sync_source_tasks directly reschedules differing due values;
task_events holds full args_json/version, but historical automatic and manual
reschedules both lack provenance. Do not infer authority from request-key markers
or guess ambiguous historical origins. S may propose conservative review-only
mismatches plus typed interpretation/source versions/CAS using existing events
and receipts. No new task columns, deadline-origin schema or census/workers here;
v19 remains unchanged unless later actual-consumer evidence warrants a decision.

## B independent acceptance

Luna CLI01a11565-3334-7e53-94b6-d884244c37ef, gpt-6-luna/high, PASS on
1be5ea86331aae610dae499ae8f231347c39d28a: focused83 plus multimodal1;
independent direct8-outcome/negative/version/ingestion probe. Focused run includes
unpatched native partial persisted live/cache across actual Core socket and
Core/Moodle MCP, local outcome/pending/sanitization and queued ingress tests.
C1 compared archive source bytes to Git after probes; unchanged. Private dependency
symlink is test setup, not delivered source. B gate accepted; C is next solewriter.

## C implementation and transport freeze

CoreServer(memory_bindings=...) validates host configuration before Store opens.
Each opaque selector maps to exactly owner_ref/scope/read/write (explicit boolean
grants). CoreClient.memory(operation,args,selector=...) sends socket-v1 op memory
with exactly selector/operation/args. Existing privileged0600 host socket only;
public socket denies all memory calls. No model-facing multi-scope named tool.
Finite get_context/get_memory_snapshot/upsert_context/close_context/withdraw_context
operations reject unknown fields and caller owner/scope/clock before data access.
Writes use existing Store.command; snapshot uses a read-only Core connection.
Strict withdrawal CAS, optional close CAS and create expected_version0 are carried;
absent-subject nonzero CAS cannot create. No new context schema or replay ledger.

Native registration/default MimiMemoryProvider use real socket_port_factory and
SocketCoreContextPort. Trusted synthetic-profile mimi_memory_transport.json has
socket_path and selectors mapping each permitted scope to selector/read/write.
Missing/malformed mappings fail closed without connecting; server grants remain
authoritative. Existing binding/receipt identity checks, tombstones, refresh and
failed-readback receipt/null-revision behavior remain. CLI defaults unconfigured;
profile activation and deployment are E-owned, not performed.

RED:10 real socket tests and6 native-loader tests reproduced missing service/API
and unwired default. GREEN:transport10, pinned native suite43, affectedCore116,
capability16; final service error-classification recheck13 and native transport7
passed. Retain stale-expectation harness errors and actual ContractError-wrapped-
as-ValueError product defect; explicit ContractError re-raise fixed classification
before freezing. Synthetic HOME/HERMES_HOME only; pinned Hermes source confirmed
c07501ec411b5364e5b12b7258c25a6a4c758545. Private C-*.log retained.
Luna independently accepted frozen product candidate
`2b5337f23c25e2e9bd2bf4d6db50ca096413a242`: native43 and socket10 passed,
plus16 independent assertions using the actual pinned Hermes memory loader and
Core AF_UNIX sockets. These cover remember/correct/forget prompt refresh, stale
CAS refusal, withdrawal, scope isolation, server-owned selector identity and
read-only/public-socket denials. C1 compared the archive's1983 source files with
Git after acceptance; unchanged. Private C-luna-result.md/probe.py/log retained.

### E→I0 startup wiring request (deferred activation boundary)

Verified `core/assisthub_core/server.py`: only the CoreServer constructor accepts
`memory_bindings`. `serve(db_path, blob_dir, socket_path, *, host_socket_path=None)`
does not accept/forward mappings. `main()` reads ASSISTHUB_DB_PATH,
ASSISTHUB_BLOB_DIR, ASSISTHUB_CORE_SOCKET and optional ASSISTHUB_CORE_HOST_SOCKET;
it loads no trusted memory mapping. Merely setting the host socket environment
variable or installing the plugin does not configure this service.

E must specify the trusted startup configuration source and matching host/profile
selector mapping, then request the shared I0 server owner to wire that source
through main/serve into CoreServer(memory_bindings=...). Reuse the existing exact
selector→{owner_ref,scope,read,write} validator before Store opens. Coordinate E's
profile mimi_memory.json and mimi_memory_transport.json configuration with the
server mapping; neither profile claims nor selectors grant new server authority.
Acceptance for that later change must start the installed CLI in clean synthetic
HOME and exercise native provider→socket→Core, including absent/invalid mapping
refusal. No such CLI wiring or profile activation was implemented or accepted by
I0-C. This is an E integration request, not a C construction blocker.

`core/assisthub_core/memory_service.py` is explicitly owned by I0-C as the approved
finite host service; it does not expose multi-scope authority as model-facing
named tools. Shared server/service/protocol changes remain single-owner work.

### S interface handoff

Use contracts.CommandRefusal(reason, details=None) with CommandAbort(refusal);
Store.command rolls back the outer transaction before returning the refusal.
Pure structural entrypoints are validate_case, validate_case_relation,
validate_interpretation_proposal, canonical_interpretation_intent,
interpretation_proposal_hash, case_request_hash, and
derived_child_request_key(request_key, effect_index, *, owner_ref, scope).
case_persistence exposes load_case/require_object_authority/insert_case_relation,
replay_case_receipt/save_case_receipt, require_interpretation_authority, and
replay_interpretation_receipt/save_interpretation_receipt with explicit trusted
owner_ref/scope. Save helpers require the existing outer transaction and exact
successful receipts; replay precedes mutable checks. S owns source-event
resolution/freshness, business args/CAS, evaluator and command registration.
Record/update Case and apply_interpretation remain unregistered. D10 above and
the source-deadline cutover checkpoint remain binding downstream boundaries.

## Final local integration receipt

Fixed tested product commit: `2b5337f23c25e2e9bd2bf4d6db50ca096413a242`.
This final note-only checkpoint changes no tested source, tests or dependencies.
Freshly fetched origin/main remains released70f0ad; no semantic drift to reconcile.
All three Sol writers and fresh Luna acceptance sessions have exited. No domain
workers launched; P0 controls the next DAG. I0 remains the shared-contract owner
for later bounded S/P/E requests, without a permanent worker/monitor.

| Final required suite | Collected | Passed | Allowed skips | Failed |
|---|---:|---:|---:|---:|
| core | 818 | 818 | 0 | 0 |
| adapters | 275 | 275 | 0 | 0 |
| intelligence | 131 | 131 | 0 | 0 |
| agy_gateway | 12 | 12 | 0 | 0 |
| public_research | 26 | 26 | 0 | 0 |
| p34_host | 78 | 77 | 1 | 0 |
| google_sources | 44 | 44 | 0 | 0 |
| ebook_acquire | 25 | 25 | 0 | 0 |
| resources | 66 | 66 | 0 | 0 |
| subscriptions | 15 | 15 | 0 | 0 |
| web_search | 18 | 18 | 0 | 0 |
| flight_compare | 117 | 102 | 15 | 0 |
| secretary_school | 129 | 121 | 8 | 0 |
| sre | 82 | 82 | 0 | 0 |
| engineering/parallel_control | 207 | 207 | 0 | 0 |
| **Total** | **2043** | **2019** | **24** | **0** |

Explicit final affected suites all passed without skips: capability16,
search_evidence88, Moodle259, grounding44, multimodal229, research_export46
(682 total). Pinned native memory43 also passed without skips. Required Core818
includes the real memory transport tests. Skips are only runner-allowlisted
native/private-material tests; no deployed acceptance is inferred.

Commands ran from the dedicated worktree with umask0022 and
PYTHONDONTWRITEBYTECODE=1 (all exit0):

```sh
/tmp/assisthub-wave-r-20261007/required-venv/bin/python .github/scripts/run_required_tests.py
/tmp/assisthub-i0-20261007/B-venv/bin/python .github/scripts/run_required_tests.py adapters/capability_contracts/tests adapters/search_evidence/tests adapters/moodle_gateway/tests adapters/grounding/tests adapters/multimodal/tests adapters/research_export/tests
env HOME=/tmp/assisthub-i0-20261007/FINAL-memory-home HERMES_HOME=/tmp/assisthub-i0-20261007/FINAL-memory-home HERMES_ENABLE_PROJECT_PLUGINS=0 PYTHONPATH=core:.:deploy/hermes/plugins/mimi_memory /Users/run176504/.hermes/hermes-agent/venv/bin/python -m unittest discover -s deploy/hermes/plugins/mimi_memory/tests -v
```

Private FINAL-required.log, FINAL-explicit.log, FINAL-memory.log and exit receipts
remain outside Git. Shared runtime unchanged. Temporary task dependency symlink
is excluded from Git and removed after testing.

[PR235](https://github.com/mor765504-gif/assisthub/pull/235) was opened as draft.
First CI run37593314902 on2b5337f2 failed only unchanged engineering
test_supervisor.SupervisorTests.test_two_callers_start_only_one_process with
StartUnknown (STARTING unresolved); Core818 and other required suites passed,
as did both dedicated Linux/macOS engineering jobs. Retain the failed run; this
is a suspected environment/timing failure, not erased or treated as green.
No engineering source change belongs to I0. P0 conditionally authorized normal
merge only after fresh all-three CI PASS at the actual remote head, final local
PASS, no unexplained scope change and reconciled base. No admin/bypass/force.
Final exact-head CI/merge receipt belongs in the PR and P0 handoff, avoiding a
documentation-commit/CI receipt loop. Profile activation and deployment remain
unperformed; the E startup request above remains open after integration.
