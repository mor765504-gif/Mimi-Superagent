# Wave R delivery

Updated 2026-10-07. **R1–R7 bounded package acceptance complete and integrated; corrected fresh host required suite PASS. P0 programme/I0 gate remains closed. No main merge or deployment.**

## Authority, baseline and ownership

- AssistHub product baseline and freshly fetched origin/main: `6b6ae24c939ddd9ce9df8c968c0fded6951ce188`. Reviewed design `931e0f9a743658663616b6e1328c85978a8f194c` differs only in release docs/plans index.
- P0 owns programme gates. Wave R C1 alone owns integration/Git on `codex/rc-d02-integration-20261007`, worktree `.worktrees/rc-d02-integration-20261007`. Local main remains untouched at `9adc1502532c1574bb37090538e6e4fb8517251c` (513 behind origin/main).
- User execution approval satisfies old USER REVIEW REQUIRED labels. No main merge, deployment, auth/private data, external sends, shared schema/registry/protocol changes or I0 construction.
- Package owners have finished; **no active product writers and R5 context ownership is released**. Rollback is scoped package reverts, preserving business/runtime data.
- Package branches/worktrees use `codex/rc-d02-rN-20261007` / `.worktrees/rc-d02-rN-20261007`; R6 compatibility repair additionally uses `rc-d02-r6-replay-20261007`. Exact ordinary write sets are the linked [R1–R7 plans](implementation/INDEX.md); additions are listed below.

| Package | Initial implementer/session | Package delivery | Final integration |
|---|---|---|---|
| R1 | 01a114f3-ff7a-7c82-b286-261490e198f8 | 4a1240af + f31663094f773a6066845fdf7e0e702b5a82fca4 | 3f4642c9 |
| R2 | 01a114f4-002e-7043-b6c0-957f99350c0a | b1c2c05bd76fccd750c3d65d733a2e53445407bf | a8dd9b36 |
| R3 | 01a114f4-00bb-7640-878b-037c3e946ebc | 5b6e6cb4f09d638364e9b66c99009a5507561f2c | a76bf255 |
| R4 | 01a114f4-0157-7901-9ace-dff6fb1802d7 | d2956c8891f889e9978e66bdf7eb82e9879ff595 | 04328ada |
| R5 | 01a11508-a5ec-73d0-adfe-f955ac41d4ce (Sol CLI) | 71586b5d / dfd1aa6a / 8565f347 / 4b7907f8fac0c78e9504cd24317356cfd840b38c | 12dbdf49 / 55c6a7f1 / 14cd07a5 / aaaf4c30 |
| R6 | 01a114f7-5419-7d21-9924-3cb2a1e3289c | a06ee0b00be749daca66644cf8ff71543b03c9fb | d7d19841 |
| R6 repair | 01a11512-8fb1-72b3-8827-facefe0aeac6; concurrency01a1151d-1e15-7213-8ca9-6777168dd7ee | 2f4a5761 / f3cfa76570ad4a712467a65c4c61846df6dea359 | f3e37d48 / cc68f992 |
| R7 | 01a114f7-c2d5-7fd2-a467-3b6c28554c2d | a56c14f13bfa69f073c7ac581a1cc539380aa9e6 | e1703fe1 |

All package branch heads above were pushed and remotely verified. R1 repair CLI01a11501-d2fe-7f20-98a0-4a6455196787; R5 test correction CLI01a11517-656d-76d0-b95d-9556821f150d; README follow-ups01a11512-1e16-7af0-a4b1-8eca1a4c344f and01a11517-1717-75d3-91cd-26cc2f32cf2d. Native implementers are closed; CLI jobs finished.

## Actual changes and scope decisions

- **R1/R5 context/memory:** replay validates original event intent/subject/command; unrepresented non-default fields fail closed. Event IDs provide scoped revision; read-only snapshots contain active facts plus metadata-only tombstones. Withdrawal CAS prevents stale forget; provider refreshes its prompt after writes and truncates whole JSON records.
- **R2:** heuristic mail reconciliation produces review candidates, never completion/received writes. P0 approved narrow `reconcile_assess.py` mixed-kind consumer handling; waiting maybe→suspected with evidence/account provenance and proposed_status=None.
- **R3:** due-clipped shared capacity and retained allocations prevent overbooking; undated/multiday controls preserved.
- **R4:** conditional GCal update/delete/create409 recovery uses If-Match;412 becomes persisted drift and is not retried.
- **R6:** card-delivery truth comes from this invocation's receipts. P0-approved integrated repair binds saved Core success to exact snapshot/proposal-set/tool/args, replays without another Core call, retains failures and partial successes, refuses legacy/malformed/conflicting receipts. One service lock serializes confirmations, including read/validate/Core/persist; no keyed-lock lifecycle or cache.py edits.
- **R7:** restore validates content-addressed blob names/contents and staged DB/row counts before atomic publication; pre-existing targets remain untouched. E3 quarantine unchanged.
- P0 approved R1 test addition ONLY `test_a_repeated_request_key_is_not_applied_twice` in test_context.py: exact replay retained, changed summary conflicts, no extra effects. Stale contract corrected, no waiver.
- P0 approved R5 addition ONLY `test_server_passes_host_context_to_named_tool_dispatch` in test_expansion_integration.py: missing CAS refused/state preserved; success uses actual upsert receipt version and verifies owner/scope. README-only addition updates stale port/revision/refresh/CAS wording and retains unwired transport/recovery limits.
- R5 plan test commands drifted: bare fake_core_port imports and no package markers require README-style discovery without `-t .`. No unrelated package-marker edits.

## Package acceptance and retained failures

| Package | Retained RED / actual defect | Final bounded evidence |
|---|---|---|
| R1 | Initial collision RED; stale Core contract724/725. First Luna6/7 probes exposed cross-subject terminal receipt reuse | Repair40/40 +7 regressions; Luna40 focused +11 own Store assertions; host Core732/732; integrated Core766/766 |
| R2 | Negated mail completed task; one reply satisfied two waitings; initial Core713/718 and mixed-kind KeyError | Focused51/51, Core719/719; Luna actual-baseline reproduction plus Store no-effects/account/kind/dry-run/replay and explicit-confirmation controls |
| R3 | Old planner assigned120 vs30 minutes; RED41 with17 failing assertions | Focused41/41, Core725/725; Luna independent shared/retained capacity and undated/multiday controls |
| R4 | RED32:7 failures/9 errors | Focused32/32, adapters258/258; Luna own update/delete/create409 races, unchanged-write controls, persisted drift |
| R5 | Core46:2 failures/4 errors; memory35:5 failures/2 errors; intermediate date error and extra CAS/cache regressions preserved | Core47/47, memory36/36, capability16/16; Luna13 own real-component assertions +47/36 suites; host corrected Core773/773 |
| R6 | Original RED25:11 failures. CI39ea00fd then exposed three retry failures after R1 integration | Original focused25/adapters255 and18 own delivery probes; replay32/32 +host272/272; final concurrency35/35 +host275/275 |
| R7 | RED14:10 failures/2 errors; original restore accepted missing/corrupt blobs | Focused19/19, Core732/732; Luna19 tests +5 independent integrity/target/positive probes, two baseline defects reproduced |

R1 repair's CLI full Core732/691passed/40errors/1failure was AF_UNIX sandbox ENVIRONMENT; separate host732/732 passed. Initial Luna read-only R4 had8 tempfile errors (24/32 pass), R3 had22 (19/41 pass); authorized disposable workspace-write follow-ups passed32/32 and41/41. R6 CLI socket denial left24/25 pass; C1 host25/25 and Luna's18 independent receipt cases closed that boundary. These failures remain in raw evidence, never relabeled as product success.

R5 product candidate `dfd1aa6a31c53dd2ebb41f73dcc83fb68a2c1fbf` passed real Core Store/context plus actual MimiMemoryProvider through test-only host-bound adapters. Hermes source pin `c07501ec411b5364e5b12b7258c25a6a4c758545`, Python3.11.16, real ABC/loader, synthetic HOME/HERMES_HOME. Eight real-component tests supplement fixtures. Luna import/host-key harness mistakes were corrected before final13/13; C1 verified unchanged staged archive. Initial host Core773/772passed/1error was the stale missing-CAS test; P0-authorized test-only fix at4b7907f8 passed method1/1 and host773/773, preserving the original failure.

R6 replay candidate2f4a5761: seven independent supported-contract probes passed (restart, changed binding, unknown effect, read-error recovery, interrupted batch, malformed/legacy, failed-then-success). Luna retained overall FAIL for a directly fabricated valid private-cache receipt. **P0 classified its security consequence TEST_HARNESS/out-of-contract premise**: dirs0700/files0600, daemon-owned cache, supported operations accept snapshot/hash/ids and HTTP serves Markdown; no supported receipt-submission path established. Store is trusted, not tamper-proof. No HMAC/auth expansion or universal authenticity claim.

Separate concurrency Luna01a1151a-5884-70e1-a4e0-fe7d55c9a512 reproduced PRODUCT_DEFECT at2f4a5761: two created effects, one saved receipt due stale RMW; sequential control passed, no duplicate Core rows. Original failure preserved. Repair f3cfa765 had2/2 RED then2/2 GREEN; fresh Luna01a11521-b741-7240-8b40-ba99cfe24717 **PASS**: four executed stages (sequential, same task, same context/nondefault source, disjoint) plus3 affected tests. Exact retries added no Core calls/events or receipt replacement. C1 host275/275 is separately attributed; Luna did not run sockets. Confirmations on one daemon instance serialize; multiprocess and create/dismiss/GC races are unverified.

## Fresh final required run and publication

Frozen code/test baseline: **`cc68f99261b218d7c6baccaa8fc36142354021c2`**. Only this delivery note had documentation edits during the run; no code/test changes. Command: bundled Python3.12.14 `.github/scripts/run_required_tests.py`, umask0022. **Exit1:1989 collected,1937 passed,24 allowed optional skips,28 failures/errors.** Environment clusters: absent httpx (3), installed pypdf6.10.0 instead of pinned6.14.2 (18), absent markitdown (7, including dependent output assertions). Intelligence import failure reduced collection122 vs131 in dependency-complete CI. No new Wave R product failure found.

P0 authorized a disposable venv (no shared runtime changes), installing exactly the CI manifests `adapters/secretary_school/requirements.txt` and `adapters/ebook_acquire/requirements.txt`. Clean-environment interpreter check passed. Fresh corrected full run at **`ec81df919b4209e87c5430d08ef33694e6ceb4b8`**, identical code/tests to cc68f992: **exit0,1998 collected,1974 passed,24 allowed optional skips,0 failures**. The 28 original failures were resolved entirely by the declared environment, no code changes. Initial per-suite failures retained: intelligence3, p34_host8, ebook8, resources2, secretary_school7.

Corrected host required results:

| Suite | Collected | Passed | Skipped | Failed |
|---|---:|---:|---:|---:|
| core/tests | 773 | 773 | 0 | 0 |
| adapters/tests | 275 | 275 | 0 | 0 |
| adapters/intelligence/tests | 131 | 131 | 0 | 0 |
| adapters/agy_gateway/tests | 12 | 12 | 0 | 0 |
| adapters/public_research/tests | 26 | 26 | 0 | 0 |
| adapters/p34_host/tests | 78 | 77 | 1 | 0 |
| adapters/google_sources/tests | 44 | 44 | 0 | 0 |
| adapters/ebook_acquire/tests | 25 | 25 | 0 | 0 |
| adapters/resources/tests | 66 | 66 | 0 | 0 |
| adapters/subscriptions/tests | 15 | 15 | 0 | 0 |
| adapters/web_search/tests | 18 | 18 | 0 | 0 |
| adapters/flight_compare/tests | 117 | 102 | 15 | 0 |
| adapters/secretary_school/tests | 129 | 121 | 8 | 0 |
| sre/tests | 82 | 82 | 0 | 0 |
| engineering/parallel_control/tests | 207 | 207 | 0 | 0 |

Explicit affected suites at the same code baseline: memory36/36, capability16/16, exits0, zero skips; memory uses the pinned Hermes interpreter and synthetic HOME. Default required discovery omits memory/capability/search-evidence/multimodal; full RC discovery remains required downstream.

Draft [PR234](https://github.com/mor765504-gif/assisthub/pull/234) targets **main**, attached to Wave R and P0 chats. Historical CI37581402664 at39ea00fd: requiredFAIL (Core766/766, adapters261/264), Linux/macOS engineeringPASS; retained, not final evidence. Fresh final-head PR CI with declared pinned dependencies is verified separately through the PR checks and bound to the remote SHA in the final handoff; the original local environment failure stays separate. Codex branch push alone is not the trigger; the open PR triggers it. No ops/mimi-deploy branch touched.

Scoped diff since reviewed931e0f9a passes; diff against main has only inherited reviewed D0.2 Markdown hard-break warnings. Final report records the remotely verified integration SHA and fresh actual-head CI run/jobs. The PR checks retain that immutable Actions receipt. Later delivery-note commits do not change the tested product baseline.

## Runtime attribution and uncovered acceptance

Use adopted vNext WORKFLOW / engineering/parallel_control README / DELIVERY rules: C0/C1 ownership, resource backpressure, event-driven Luna and candidate-bound evidence. Scheduling remains manual **ADVISORY**; host binding/real launcher unverified, no controller infrastructure enabled. Initial native workers requested Sol6.1/high; metadata proves requested settings, not backend attestation. P0 inspected bridge5.0.4 native forwarding with model/effort preserved, no substitution evidence. R5/repairs use explicit Sol6.1/high CLI; Luna uses explicit Luna/high CLI, headers retained.

R5 remains an offline component bridge with default `core_context_v17_not_wired`. **I0 request:** expose named host-bound snapshot envelope, forward withdrawal expected_version, inject real CoreContextPort factory and coordinate public consumer paths. Real CoreClient/socket/default registration/profile/deployed memory acceptance is unverified. Ordinary reads remain private; exact MimiMemory upsert replay with unrepresented nondefault source deliberately fails closed. Cross-process replay recovery, production restore/crash/cleanup behavior, live external providers/delivery and RC canaries are not established.

Private raw logs/probes/receipts: `/tmp/assisthub-wave-r-20261007/` only. This is the sole branch-local progress/delivery note. No raw sessions, credentials or production data are in Git.

## P0 downstream decisions — future gates only

These do not authorize I0 or domain implementation and are not acceptance waivers.

- **D01 / S-U:** typed effects currently omit reschedule_task while LMS sync overwrites deadlines. Permit narrow reschedule_task for required XG1; S owns future projections.py source-deadline cutover/direct tests, U consumes after freeze. Old source replay cannot override interpreted/manual deadlines. Ambiguous competing revisions → unresolved review, not latest-arrival wins. Persistence/compatibility freeze at I0 after Wave R.
- **D02 / atomicity:** Store.command commits normal returned refusals. Multi-effect refusal must abort outer Store transaction before yielding typed refusal; no nested BEGIN/generic transaction API. I0 owns Store catch/dispatch, S typed evaluator.
- **D03 / planner:** day_plans lacks assumed row version. Use canonical relevant-content digest including manual locks/policy/timezone; evaluated_at excluded from semantic identity, separate validity interval/next_time_trigger. No schema solely for row version.
- **D04 / admin:** phase via typed linked context under scoped Case relation; no Case metadata column or case_steps.
- **D05 / outcomes:** retain capability/v1 and Core public status allowlist. Additive actionable projection needs concrete consumer census/tests. Moodle consumer replaces nested payload: mapping-only fix insufficient; I0 coordinates consumer ownership before writes.
- **Q:** preserve active ResearchService consumers pending census/cutover.
- **L:** Store.adopt_original through host-only materials/adopt_original; Q/L extract.py ownership needs explicit handoff.
- **E:** recovery manifests/post-backup revocation reconciliation required; material/recovery persistence freezes await lane proposal. Isolated Hermes/version and full explicit suite discovery belong in RC.

- **D06 / future authority:** initial task/waiting/event Case links and effects are restricted to host legacy/shared because those objects are unscoped; no inferred ownership or multitenancy expansion. Context links use exact actual binding. Interpretations use (owner_ref,scope,request_key) uniqueness, canonical derived child keys and exact applied receipt. Material/evidence links unavailable until a real authority resolver. P0 resolved replay persistence as narrow v19 case_events(owner_ref,scope,request_key,case_id,command,request_hash,receipt_json,recorded_at): scoped unique tuple/FK, finite record_case/update_case, nonblank key, validated canonical intent hash including target/expected_version; original successful receipt persists in the same transaction, replays despite later mutation, changed intent conflicts, refusals create no success event. interpretation_receipts adds explicit receipt_json while effects_json remains typed intent, with scoped tuple; no generic ledger.
- **D07 / future memory transport:** finite host-only service over existing transport with server-configured scope grants/selectors; owner/scope never operation args. Require synthetic real socket plus actual Hermes loader acceptance. Profile activation is separate E ownership; no deployment authorized.
- **D08 / future material/recovery:** no speculative Core tables. L/E identify durable consumer refs/jobs/pins and post-backup revocation authority; without the latter, restored egress remains quarantined. Capability projection placement is resolved by D09 below; preserve existing payload/null semantics and four public statuses.

- **D09 / future response projection:** response-only Core tool envelope1.1 only when optional top-level capability_outcome is present, with enum exactly existing CapabilityResult statuses. Keep no-field envelope1.0, SOURCE ingestion1.0, socketv1 and capability/v1; do not blindly bump shared CONTRACT_VERSION. Update server/client builder+validator before mapping emission. Existing strict-reader rejection is a known compatibility bound; E coordinates reader-first/min-version rollout, no deployment now. Preserve data/null, sanitized error and four statuses. I0 explicitly owns adapters/moodle_gateway/service.py and relevant contract/gateway/wire tests including bypass/queue/cache/error/export; mapping plus actual Moodle/Core/MCP must test all8status, unknown fields/enums, null/sanitization and queued ingestion1.0. Other grounding/search/multimodal/export consumers need boundary tests, not blanket edits. Exact execution remains gated after Wave R.
