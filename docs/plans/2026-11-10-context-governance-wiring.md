# Context, evidence and approved-skill wiring

## Scope and authority

User-authorized implementation on 2026-11-10 (Asia/Shanghai). Product baseline:
`Mimi-Superagent@1dd86db66894ecabcd518be1e5cb1aac8d9fc462`, existing PR #12 candidate.
The later 2026-11-07 repository/diagnostic reconciliation and MGRS §4/§5/§8/§9/§14
correct the earlier seven research notes. Existing Core, Hermes, memory provider,
persona engine, orchestration and P6 publication remain the implementation owners.

This is a focused successor change, not a restart or acceptance of the existing
RC delivery. RC5 completion is not evidenced. The user deferred broad tool
retrieval and persona-content subtraction until after RC5; those stay deferred.
No production deployment, private persona migration, model/reasoning/compression
parameter change or new database, agent loop, scheduler or service is included.

## Implementation packages

- [x] **Memory selection.** In the existing `mimi_memory` provider, use the current
  user query to order fresh authorized facts across scopes by deterministic lexical
  relevance, importance and stable identity. Keep the total 2000-character prompt
  budget, source/version references and explicit partial/omission metadata.
  `prefetch` must not return a second cached fact body. Query state is scoped to the
  provider/session and cleared on switching/reset. Core owns expiry, withdrawal,
  CAS and durable receipts. No transcript-to-fact checkpoint is invented.
- [x] **Approved skills.** Connect the existing Core P6 release factory and
  views for ProductRuntime's existing `default` and `ai-daily` profiles to native
  skill discovery. Other product/operations profiles are not enabled by this change. Build empty views
  before native configuration is cached. Read tools must consult current P6
  status and source grants before returning content, including revocation and
  unknown/pending publication. Existing approval and tool invocation authority
  remain mandatory; skill prose grants no tools or permissions.
- [x] **Dependency result consumption.** Reuse existing task/attempt/revision,
  results, native event journal and InputAdapter. Turn a current upstream result
  into an immutable, source-bound required input to its downstream task. Persisted
  and scheduled results are not automatically request-included or consumed.
  Verify final request inclusion and observed response; stale revisions, wrong
  scopes, missing evidence and late events cannot satisfy a new requirement.
- [x] **Persona observation and continuity.** Keep `mimi_tavern` as sole assembler.
  Report the actual loaded bundle bytes, revision, profile and session, with
  evidence limited to compilation. Clear stale reports. New ordinary sessions
  load changed/rolled-back bundles; an active same-home/profile compression keeps
  its loaded bundle and unfinished workspace. Preserve compatible side state and
  report revision changes, without editing cards, manifest format or budgets.
- **Verification and delivery requirements.** Add focused failing regressions before each
  change. Verify the affected Core/provider/skills/runtime boundaries; independently
  review combined code. Update the existing NEXT/INTEGRATION-PLAN entry with exact
  evidence and limitations, publish a reviewable feature PR against the candidate,
  and retain rollback through ordinary revert. Do not claim production, model
  quality, compression savings or physical Mac acceptance from fixture tests.

## Ownership and acceptance

Memory package owns `plugins/mimi_memory` and its new Core regression tests.
Skill package owns the new skill read adapter, P6 composition and ProductRuntime
startup changes. Persona owns its engine/session observation and dedicated tests.
The controller owns orchestration dependency inputs, finite payload integration,
CI and shared delivery documentation. No concurrent writes to shared files.

Required negative cases: crowded Chinese memory queries; cross-session query
isolation; same-revision expiry; same-turn withdrawal; failed readback; unpublished,
revoked and pending skills; input omission/compression; upstream amendment;
cross-scope references; restart/replay without duplicate input or execution.

Existing baseline observations: orchestration runtime/InputAdapter tests 37 passed.
Core context/provider first run: 52 passed, 48 subtests, 3 failures caused by the
missing pinned Hermes `hermes_constants` dependency. Raw provider suite also needs
the native source and Unix sockets unavailable in this executor. These are setup
limitations, not product regressions; subsequent evidence records the remedy and
the tests actually executed.

## Results

Implemented behavior and the affected regression suites are in the same change.
The finite installer now ships the new memory selector and approved-skill plugin;
its offline import check runs outside the source checkout. The fixed 173-source
Student inventory is unchanged; the current complete extraction inventory grows
from 555 to 560 source leaves, and the compiled install from 561 to 567 targets.

Independent review reproduced and closed a missing installed selector, public
message-ID impersonation of dependency evidence, process-slot starvation after an
unsupported dependency, and a persona update during an unfinished compressed turn.
The process adapter now refuses required inputs before reserving resources;
standalone processes and process-result-to-native handoff remain covered. It does
not claim new external-process input consumption support.

Skill review also closed canonical batch-write bypasses, local/plugin aliases,
reference/source switches before preprocessing, existing scalar directory config,
flat-Markdown template semantics and internal inspection side effects. Internal
list/write checks now resolve native paths and metadata without credential setup
or model-read marks. Native preprocessing uses validated captured ordinary text.

Final local verification used a fresh isolated Python 3.12 environment with the
same dependencies as the new workflow: **256 passed, 85 subtests passed**, across
the workflow's 18 test files, with no skips/deselections. This includes actual
pinned Hermes tool registration and a real `HermesDiscovery` child-process
publication/revocation readback, with controlled scenario fixtures and no model.
The affected execution/installer suite separately yielded **105 passed,
4 subtests passed, 5 existing native-environment skips, 6 socket-dependent tests
deselected** after their actual AF_UNIX permission failures were identified.
Those six cases remain in the unchanged-scope remote execution matrix; they were
not disabled in CI. The two suites overlap in some imported test collaborators
and are not presented as an additive acceptance total. `git diff --check` passes.

The P6 runtime requires an actual private `skills-release.json`, existing separate
source-producer OS identity and trusted scenario executable. Missing config is
explicitly disabled; invalid config fails startup. This change mounts the existing
publication authority; it does not manufacture an approval, account, probe or
production configuration. Native model-facing reads check the current head,
source grants, profile, path and content hash before and after reading.

Further behavior changes from the MaiBot and reliability notes are not included:
new probability gates, expression retrieval, global assertion-strength rules and
output-shape strategies need their own bounded implementation/experience checks.
Existing timing and example conditions are inherited, not counted as new work.
The specific broad convergence changes remain sequenced after RC5; that schedule
is not used as a blanket explanation for every unimplemented research proposal.

The new `Context and approved skills` CI uses the pinned official Hermes source
and declared Python dependencies. Existing execution CI additionally runs the new
dependency-input tests on Linux/Python 3.11 and 3.13 and macOS/Python 3.13. Exact
run results are recorded in the feature PR checks; older candidate CI is not
reported as evidence for this implementation.

The first remote feature commit `57b91c1876d1b70dd0abe781201ae9f7a0cdfbd2`
passed the paired-source checks and all three execution matrix jobs: **111 passed,
4 subtests passed and 5 prepared-kernel-fixture skips per environment**. This
includes the six socket-dependent cases that the local executor could not run.
The first Context run found four failures from its test fixture's assumption that
`/usr/bin/true` satisfies the trusted executable path policy on every host; the
other 252 cases and 85 subtests passed. The fixture now creates and cleans up an
owned private executable under the operator's home and still invokes the real
production path validator. No production permission check or test assertion was
relaxed. The final rerun and source SHA are recorded in PR #17.

Local executor limitations remain explicit: AF_UNIX creation is prohibited.
The existing trusted-scenario fixture initially used the source checkout beneath
the world-writable `/workspace` ancestor and was correctly refused. Its temporary
probe now lives under the operator's private home; the original production
ancestry check and deadline/evidence assertions are unchanged and the test passes.
No socket/permission assertion was weakened. The separate
legacy persona migration suite also requires omitted private ROLE source and
historical backend Git paths; it was not reclassified as passing. Full model
request assembly, real publication scenarios, production deployment, physical Mac
acceptance, semantic retrieval quality and compression savings are not asserted.

Rollback is a normal revert of the feature change, including its installer leaves.
Core schema, memory write payloads, facts, sharing policy, persona content and
model/compression configuration are unchanged. Existing persona deployment
backup/restore remains the file rollback mechanism.
