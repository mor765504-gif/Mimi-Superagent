# Wave R execution and delivery

Status: IN PROGRESS; R3/R4 integrated after source/suite review, supplemental independent counterexample gates pending. New work uses explicit native-slug CLI dispatch after P0 route review. Updated 2026-10-07.

P0 owns programme decisions. Wave R subcontroller owns package dispatch and integration Git writes. Sol gpt-6.1-sol High implements one package per isolated worktree; independent Luna gpt-6-luna High CLI reviews read-only. No deployment, external sends, credentials, private data, main merge or I0 execution.

## Baselines and authority

- Product baseline: `6b6ae24c939ddd9ce9df8c968c0fded6951ce188`.
- Reviewed design and initial integration base: `931e0f9a743658663616b6e1328c85978a8f194c`; difference from product baseline is release documentation and plans index only.
- Integration branch: `codex/rc-d02-integration-20261007`.
- User explicitly approved execution; design review-required labels are historical status, not a pending approval.
- Canonical local main is stale and remains untouched. No tests have run in this preparation record; no baseline is claimed tested.

## Ownership and dependencies

All package branches/worktrees use `codex/rc-d02-rN-20261007` / `.worktrees/rc-d02-rN-20261007`.

| Package | Owner agent | Status | Dependency |
|---|---|---|---|
| R1 context idempotency | `01a114f3-ff7a-7c82-b286-261490e198f8` | Luna review pending at `4a1240af4db977a6a153c157ebedf4f74dd0e673` | none |
| R2 mail safety | `01a114f4-002e-7043-b6c0-957f99350c0a` | Luna review pending at `b1c2c05bd76fccd750c3d65d733a2e53445407bf` | none |
| R3 deadline capacity | `01a114f4-00bb-7640-878b-037c3e946ebc` | Luna accepted `5b6e6cb4f09d638364e9b66c99009a5507561f2c`; integrated Core check running | none |
| R4 Calendar If-Match | `01a114f4-0157-7901-9ace-dff6fb1802d7` | accepted/integrated at `04328ada84293a89a74d94f6c329a2094baab352`; adapters required 258/258 PASS | none |
| R5 memory consistency | unassigned | waiting | R1 accepted and integrated; shared context.py and context tests ownership transfer |
| R6 delivery truth | `01a114f7-5419-7d21-9924-3cb2a1e3289c` | Luna review pending at `a06ee0b00be749daca66644cf8ff71543b03c9fb` | none |
| R7 backup integrity | `01a114f7-c2d5-7fd2-a467-3b6c28554c2d` | Luna review pending at `a56c14f13bfa69f073c7ac581a1cc539380aa9e6` | none |

Exact owned paths, regression commands and acceptance assertions are in implementation/R1–R7 plans. Workers cannot mutate Git or edit outside assigned paths. Controller commits and integrates only reviewed packages.

## Decisions and open issues

- Run independent R1/R2/R3/R4 first due observed runtime capacity; release completed native slots for R5/R6/R7.
- R1 precedes R5 writes to both context.py and test_context_scope.py.
- R5 production port/wiring acceptance must be checked: baseline core_port.py declares a Protocol with no transport, provider requires an injected factory. No silent shared-interface expansion or fake-only acceptance.
- R5 plan test commands drift from the existing test layout: bare `fake_core_port` imports and no package markers mean use the component README discovery command without `-t .`, with the supported Hermes interpreter/source. Record the actual command; do not add unrelated package files.
- Memory tests are not included in the default required-suite list; run the explicit memory suite as well as Core and final required suites.
- Requested session metadata for R1/R2/R3/R4/R6/R7 records `gpt-6.1-sol`, effort `high`; this does NOT prove the underlying backend. P0 is checking bridge routing. User model selection overrides older routing defaults; no model substitution.
- Draft integration PR must target `main`; codex branch pushes alone do not trigger convergence-tests. Verify a fresh PR Actions run at the actual head; historical design CI is not current evidence. Never touch ops/mimi-deploy.
- Python 3.12.14 bundled runtime replaces missing shell `python`; keep actual executable in private command evidence.
- Shared contracts/store/schema/registry/protocol/capability mappings remain forbidden. Escalate exact interface requests to P0; do not start I0 to bypass a Wave R blocker.

## Acceptance and evidence

Per package: original-code regression RED → minimal fix → GREEN → affected required suite → independent adversarial Luna receipt → ownership/diff check → integration and affected downstream checks. Reviewer receipts include status, stage, expected, actual, evidence, suspected_class, reproducibility and downstream_impact.

R4 worker evidence: original regression RED (32 tests, 7 failures / 9 errors including subtests); focused GREEN 32 passed, required adapters/tests 258 collected / 258 passed / 0 skipped / 0 failed. Product tree committed unchanged after these runs at `d2956c8891f889e9978e66bdf7eb82e9879ff595`; reviewer will independently verify that commit. No live Google or device acceptance.

Raw command logs remain outside Git under a private temporary directory. Record tested commits and observed counts here when available; do not equate successful fixtures with deployed or user acceptance.

After all seven packages are accepted and integrated, run a fresh `python .github/scripts/run_required_tests.py`, retain actual collected/pass/skip/fail counts and exit status, then request P0 gate review. Required failures are clustered by root cause and returned to their owning worker. I0 remains forbidden until P0 approves.

## Delivery / rollback

Initial ownership checkpoint pushed and remotely verified at `7fbe7bdcd1c6c8ba1d46b33a86967b00817667e8`; product acceptance remains pending. Publish scoped package/integration commits and a draft integration PR only; P0 reviews before main merge. Revert accepted package commits to roll back code; this work creates no authorized production effects.

## P0 downstream findings — deferred until pre-I0 decision

These are P0 census findings, recorded for continuation; no downstream implementation is authorized and independent Wave R continues.

- S/U: typed effects omit `reschedule_task`, while LMS sync overwrites deadlines. P0 must settle precedence and consumer cutover.
- Atomicity: `Store.command` commits normal returned refusals; multi-effect apply must explicitly roll back when a later effect refuses.
- P: `day_plans` lacks the assumed version. Freeze content basis, time validity and manual-lock semantics.
- I0: capability mapping consumers include the Moodle adapter replacing nested payload; a mapping-only fix is insufficient.
- Q: preserve active ResearchService consumers pending census/cutover.
- L: adoption uses `Store.adopt_original` through host-only `materials/adopt_original`; Q/L ownership of `extract.py` needs explicit handoff.
- E: recovery manifests and post-backup revocation reconciliation are required. Isolated Hermes/version validation and full explicit suite discovery belong in RC.
- Default required-suite list omits explicit memory/capability/search-evidence/multimodal suites. Run every affected explicit suite; Wave R particularly needs memory.

## Current scope escalation

R1 required Core suite collected 725 / passed 724 / skipped 0 / failed 1. `core/tests/test_context.py:53` explicitly expects `already_recorded` for changed-summary key reuse, contradicting approved R1 semantics. Minimal requested ownership addition: this one test only, preserve exact replay and no-second-write assertions while expecting `idempotency_conflict` for contradictory payload. P0 authorized only `test_a_repeated_request_key_is_not_applied_twice` in that additional file; worker is applying the test-only correction. Classification: stale test contract; no waiver and no full-suite PASS claim.

## P0 adjudications — future gates only

- **D01:** typed interpretation may add narrow `reschedule_task` for required XG1. S owns future `projections.py` source-deadline cutover and direct tests; U consumes frozen contract. Old source replay cannot override interpreted/manual deadline; ambiguous competing revisions go to unresolved review, not latest arrival. Exact persistence/compatibility freezes at I0 after Wave R.
- **D02:** later multi-effect refusal aborts the outer Store transaction, then yields a typed refusal receipt. No nested BEGIN or generic transaction API. I0 owns Store catch/dispatch; S owns typed evaluator.
- **D03:** rows without versions use a canonical relevant-content digest for planner basis, including manual locks/policy/timezone. Exclude evaluated_at from semantic identity; separate validity interval/next_time_trigger. No schema solely for row version.
- **D04:** admin phase uses typed linked context under scoped Case relation; no Case metadata column or case_steps.
- **D05:** retain capability/v1 and Core public status allowlist. Additive actionable outcome projection needs concrete consumer census/tests and I0-coordinated consumer ownership before edits.
- Material/recovery persistence freezes await lane proposal. No acceptance waiver. None of these decisions authorizes I0 before Wave R acceptance and P0 gate approval.

R4 Luna gate: first read-only run FAIL/ENVIRONMENT (32 run, 8 temp-directory errors; 12 direct tests passed; no product finding). Fresh follow-up on a disposable archive of d2956c88 passed 32/32 using workspace-write only for synthetic fixtures. Source and disposable diff checks remained clean; CLI headers verified gpt-6-luna/high for both runs. Prior failure retained, not waived.

R2 escalation: focused safety/Store checks 28/28 PASS, but mixed task/waiting review candidates expose a direct consumer incompatibility in `core/assisthub_core/reconcile_assess.py:114`. It indexes task_id on waiting candidates and fails to turn waiting maybe into suspected assessment (evidence retained, proposed_status=None). Final focused suite 34 collected / 31 passed / 3 failures/errors; required Core 718 / 713 / 0 skipped / 5 failures/errors. Requested narrow ownership addition: reconcile_assess.py candidate lookup and waiting-maybe projection only, with existing assigned assessment tests. No shared schema/contract request, no semantic-mail implementation. P0 approved this narrow addition: discriminate item kind in refs lookup; waiting maybe becomes suspected, evidence preserved and proposed_status=None. Assessment stays read-only; account/evidence matching retained. Worker is implementing; original failure retained.

R3 worker evidence: original T16 RED allocated 120 instead of 30 minutes; focused scheduling/day-plan GREEN 41/41; required Core 725/725, no skips. Exact product committed unchanged as 5b6e6cb4; Luna gate pending.

R3 Luna gate: first read-only run FAIL/ENVIRONMENT (41 run, 22 tempfile errors; 19 pure tests PASS; no product finding). Disposable archive follow-up passed 41/41 and clean source checks; no waiver or product edit by reviewer.
R6 worker evidence: confirmed RED 25 tests/11 failures/0 errors, GREEN 25/25, required adapters 255/255; package a06ee0b0, Luna disposable review pending.

## Routing correction and workflow authority

P0 clarified that parallel workflow means `docs/plans/2026-10-03-parallel-workflow-vnext/WORKFLOW.md` and `engineering/parallel_control`. Read WORKFLOW, engineering README and DELIVERY final code section (149–235). DELIVERY warns native spawn may use routed Web subagents, so session model labels alone are insufficient backend proof; its audited workaround uses separate `codex exec -m <native slug>` processes. Earlier model verification wording is narrowed to requested session metadata only. Luna reviews already use the documented separate CLI path and retain header evidence.

The temporary new-native-dispatch HOLD was resolved by P0; future R5/repairs use separate CLI native slugs. Existing results/attempts/ownership, P0 scope approvals, review and integration continue. P0 investigates current routing/host binding. No duplicate work, no worker restart, no parallel_control edits, no autonomous loop or deployment. R5 remains unstarted pending R1 landing and routing clearance.

Acceptance clarification: every package needs reviewer-designed executed bounded counterexamples plus positive control, separate from source inspection and worker-suite repetition. Existing pass nodes are retained; R3/R4 supplemental probes fill this missing evidence without repeating passed suites. No speculative whole-system requirements.

P0 live routing follow-up: current bridge 5.0.4 source routes model names beginning chatgpt-web/ to Web; non-chatgpt-web slugs are forwarded to the native Codex responses backend with model/effort preserved. This is routing-code evidence, not per-request backend attestation. No evidence current Sol results used the wrong backend; preserve them. Future worker command: `codex exec -m gpt-6.1-sol -c model_reasoning_effort=high`. Adopt vNext C0/C1, resource ownership/backpressure, event-driven Luna and candidate-bound evidence; manual native/CLI scheduling remains ADVISORY because host binding/real launcher are unverified. No workflow infrastructure enabled.

R1 post-authorization: focused 33/33; required Core 725/725. R2 post-authorization: mixed-candidate regression RED KeyError, focused including assess 51/51; required Core 719/719. R7 worker: RED missing/corrupt restore incorrectly succeeded; GREEN 19/19, Core required 732/732.
R6 reviewer retained ENVIRONMENT failure: 24/25 passed, AF_UNIX socket creation denied in sandbox. Independent controller host execution of same archived suite passed 25/25; supplemental Luna counterexamples pending. Attribution remains separate.
