# I0 shared contracts stage

Updated 2026-10-07. CONSTRUCTION AUTHORISED; no acceptance or deployment claim.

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

## Current evidence

- Released baseline checked; dedicated branch/worktree created.
- A implementation finished; D10 RED 26 tests (4 failures,12 errors) retained;
  focused84 passed. Initial affected Core802/799pass/3stale-schema failures retained.
  Approved exact-three updates passed3/3, then final affected Core802/802,
  zero skips/failures. C1 inspected scoped diff and diff-check passed. Tests bind
  the A code frozen without further product edits into the next candidate commit.
- Fresh Luna acceptance pending. B/C not dispatched; no domain writer.

## Runtime/model attribution

These are requested CLI settings and observed headers, not backend attestation.
Native UI may show the Astra controller; construction/acceptance run as explicit
CLI processes with closed stdin. No Astra implementation or exploratory worker.

| Role | Model / effort | Session | Runtime | State | Private log filename |
|---|---|---|---|---|---|
| C1-I0 coordination | gpt-6-astra / high | 01a11530-7c35-7c61-a3bd-4fde30a60fc0 | native C1 | active, Git/coordination only | native chat |
| A construction and same-task fixes | gpt-6.1-sol / high | 01a11537-0ccf-76a0-b93c-8562d849d11f | CLI | finished, writer released | A-cli.log; A-D10-cli.log; A-schema-cli.log |
| A independent acceptance | gpt-6-luna / high | pending dispatch | CLI | pending, product read-only | A-luna-cli.log |
| B/C construction | gpt-6.1-sol / high | not dispatched | CLI | gated | B/C-cli.log |
