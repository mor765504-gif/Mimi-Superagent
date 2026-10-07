# Wave R execution and delivery

Updated 2026-10-07. **IN PROGRESS: R5 accepted/integrated; R6 integrated replay repair awaits concurrency acceptance; final required suite pending. I0 NOT AUTHORIZED.**

## Authority, identity and runtime

- AssistHub product baseline `6b6ae24c939ddd9ce9df8c968c0fded6951ce188`; reviewed design/package base `931e0f9a743658663616b6e1328c85978a8f194c` differs only in release docs/plans index.
- P0 owns programme gates. Wave R C1 owns dispatch, package Git and integration branch `codex/rc-d02-integration-20261007`. Local main remains untouched (initial HEAD `9adc1502`, 513 behind origin/main).
- User approval supersedes old USER REVIEW REQUIRED labels. No deployment, auth/private data, external sends, main merge, schema/shared contract changes or I0 execution.
- Workflow authority: 2026-10-03 vNext WORKFLOW, engineering/parallel_control README and DELIVERY final section. C0/C1, isolated resource claims, backpressure, event-driven Luna, candidate-bound evidence apply. Actual scheduling is manual/ADVISORY; host binding/real launcher unverified. No controller infrastructure enabled or edited.
- Initial native workers requested gpt-6.1-sol/high; turn metadata confirms requested settings only, not backend attestation. P0 inspected bridge 5.0.4 forwarding non-chatgpt-web slugs to native Codex with model/effort preserved; no evidence of substitution. Future R5/repairs use explicit `codex exec -m gpt-6.1-sol -c model_reasoning_effort=high`. Luna uses separate gpt-6-luna/high CLI; headers retained. The brief routing HOLD is resolved; existing work preserved.

## Ownership and current state

Each package uses branch `codex/rc-d02-rN-20261007` and worktree `.worktrees/rc-d02-rN-20261007`. Native implementers are closed; CLI R1 repair is accepted and CLI R5 product/docs/test work is accepted; R6 replay repair awaits final independent concurrency acceptance. Workers do not mutate Git. C1 is sole integration writer.

| Package | Initial worker ID | Package commit | Integration commit / status |
|---|---|---|---|
| R1 | 01a114f3-ff7a-7c82-b286-261490e198f8 | 4a1240af4db977a6a153c157ebedf4f74dd0e673 | accepted repair f31663094f773a6066845fdf7e0e702b5a82fca4; integrated3f4642c9931b374e9e1e3b0dc8b2ca37b09e9435 |
| R2 | 01a114f4-002e-7043-b6c0-957f99350c0a | b1c2c05bd76fccd750c3d65d733a2e53445407bf | a8dd9b36472fb4127ff9a844a95d0fcb3e14fdf1; accepted, Core748/748 |
| R3 | 01a114f4-00bb-7640-878b-037c3e946ebc | 5b6e6cb4f09d638364e9b66c99009a5507561f2c | a76bf2552813abc5343257d8f2b4a12e7ea9b01a; accepted |
| R4 | 01a114f4-0157-7901-9ace-dff6fb1802d7 | d2956c8891f889e9978e66bdf7eb82e9879ff595 | 04328ada84293a89a74d94f6c329a2094baab352; accepted |
| R5 | 01a11508-a5ec-73d0-adfe-f955ac41d4ce (Sol CLI) | 71586b5d / dfd1aa6a / 8565f347 / 4b7907f8 | aaaf4c300980f79154fdd5161bab6e7581ec646a; accepted bounded offline contract |
| R6 | 01a114f7-5419-7d21-9924-3cb2a1e3289c | a06ee0b00be749daca66644cf8ff71543b03c9fb | d7d198417535ae2c7ce37a4a5f2be53a2824175c; accepted |
| R7 | 01a114f7-c2d5-7fd2-a467-3b6c28554c2d | a56c14f13bfa69f073c7ac581a1cc539380aa9e6 | e1703fe104ac94b45d56818bed5f39cd53fc549a; accepted |

R1 CLI repair session: `01a11501-d2fe-7f20-98a0-4a6455196787`. R1 ownership has ended. R5 now exclusively owns context.py/test_context_scope.py; no overlapping writers. Shared contracts/store/schema/registry/protocol/capability mappings remain forbidden. Exact package scopes and assertions derive from implementation/R1–R7.

## Scope decisions and plan drift

- P0 approved R1 addition: ONLY `test_a_repeated_request_key_is_not_applied_twice` in core/tests/test_context.py. Old expectation accepted changed-summary replay; revised test preserves exact replay, rejects conflict, asserts zero extra effects. Initial Core 724/725 failure retained as stale test contract, not waived.
- P0 approved R2 addition: core/assisthub_core/reconcile_assess.py candidate-kind discrimination and waiting maybe→suspected, evidence/account provenance retained, proposed_status=None. Assessment remains read-only. Earlier Core 713/718 and mixed-ID KeyError retained; regression RED before fix. No semantic-mail expansion.
- R5 plan has test-command drift: tests use bare fake_core_port import and lack package markers; use component README discovery without `-t .`, supported isolated Hermes interpreter/source, no unrelated package-file edits.
- R5 baseline provider deliberately lacks production transport/default factory. Prove actual Core behavior and provider boundary offline; do not call fake-only results runtime acceptance. Raise exact shared wiring request if needed, never bypass I0 gate.
- R1 unrepresented non-default event fields (including source=hermes:mimi_memory) deliberately fail closed; broader request digests remain outside scope.
- Default required runner excludes explicit memory/capability/search-evidence/multimodal suites. Run affected explicit suites; memory mandatory for R5.

## Verification evidence

Commands use PYTHONDONTWRITEBYTECODE=1, PYTHONPATH=.:core and bundled Python 3.12.14 (shell `python` absent). Worker runs test the base plus patch; package commits preserve that exact product tree. Luna tests an exact disposable archive and verifies no source edits; independent counterexamples are additional to worker tests.

| Package | Original RED / retained failure | Worker focused / affected required | Luna independent evidence |
|---|---|---|---|
| R1 | summary collision RED; initial 27-test run 13 failures. Later Luna: 7 probes, 6 pass, close key reused for another subject misleadingly acknowledges wrong receipt | 33/33; Core 725/725 at 4a1240af before adversarial repair | FAIL PRODUCT_DEFECT; exact replay/later-row/owner-scope/terminal redaction pass. Command+subject validation repair required in close/withdraw |
| R2 | old negated mail completed task; one reply satisfied two waitings; assessment mixed-kind RED KeyError | 51/51; Core 719/719 | PASS; original baseline defects reproduced; real Store dry-run/replay preserves rows/events, suspected evidence keeps account/kind, explicit versioned confirmation still works |
| R3 | T16 old planner assigned 120 rather than 30 minutes | 41/41; Core 725/725 | PASS; own shared/retained capacity probes and undated/multiday controls. Invalid first retained-work fixture corrected to real caller contract |
| R4 | 32 tests with 7 failures/9 errors; races overwrote/deleted user edit | 32/32; adapters 258/258 | PASS; own update/delete/create409 races, unchanged write controls and persisted drift prevent later retry |
| R6 | confirmed 25-test RED, 11 failures/0 errors | 25/25; adapters 255/255 | PASS; 16 own exception/None/empty/False cases plus two positive controls through new/reused create; fresh receipt truth and content preservation |
| R7 | missing/corrupt blob restore returned True; 14 tests 10 failures/2 errors | 19/19; Core 732/732 | PASS; focused19/19; five HEAD integrity/target/positive probes pass; same harness reproduces both missing/corrupt defects on actual baseline |

Integrated required checks: R4 at 04328ada adapters 258/258; R3 at a76bf255 Core725/725; R6 at d7d19841 adapters264/264; R7 at e1703fe1 Core743/743. All exit0, zero skips/failures. R2 at a8dd9b36 Core748/748, exit0, zero skips/failures.

Retained environment evidence: initial read-only Luna R4 run had 8 tempfile errors (24/32 pass; separate12 direct pass); R3 had22 tempfile errors (19/41 pass). Authorized disposable workspace-write follow-ups passed32/32 and41/41 without product edits. R6 workspace-write denied AF_UNIX bind (24/25 pass); C1 independently ran same archived suite on host,25/25 exit0. Luna explicitly attributes that execution to C1 and independently ran its 18 receipt probes. No failure erased or relabeled as product PASS.

Raw logs/probes/receipts stay outside Git in `/tmp/assisthub-wave-r-20261007/` with package-prefixed names. Receipts preserve status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact. No live Google/Lark/Gmail, device, production restore, quarantine or deployment acceptance claimed.

## Remaining Wave R gates / publication

R1 and R5 repair/reacceptance/integration complete. R6 replay compatibility repair must pass newly requested concurrency acceptance. After all seven accepted: fresh `python .github/scripts/run_required_tests.py`, capture exact tested SHA, per-suite collected/pass/skip/fail and exit, cluster genuine failures and repair owning scope. I0 requires subsequent P0 gate approval.

Draft integration PR targets main; codex branch pushes alone do not trigger convergence-tests. Verify fresh PR Actions at actual head, not old design run. Never touch ops/mimi-deploy or merge main. Initial ownership checkpoint7fbe7bdc and later143fe351 remotely verified; checkpoint39ea00fd remotely verified; draft PR#234 targets main and is attached. Fresh run37581402664 uses head39ea00fd (six-package checkpoint, not final R5 evidence). Final remote delivery pending. Package rollback is scoped git revert, preserving runtime/business state.

## P0 downstream census and adjudications — future gates only

These do not authorize I0 or domain implementation and are not acceptance waivers.

- **D01 / S-U:** typed effects currently omit reschedule_task while LMS sync overwrites deadlines. Permit narrow reschedule_task for required XG1; S owns future projections.py source-deadline cutover/direct tests, U consumes after freeze. Old source replay cannot override interpreted/manual deadlines. Ambiguous competing revisions → unresolved review, not latest-arrival wins. Persistence/compatibility freeze at I0 after Wave R.
- **D02 / atomicity:** Store.command commits normal returned refusals. Multi-effect refusal must abort outer Store transaction before yielding typed refusal; no nested BEGIN/generic transaction API. I0 owns Store catch/dispatch, S typed evaluator.
- **D03 / planner:** day_plans lacks assumed row version. Use canonical relevant-content digest including manual locks/policy/timezone; evaluated_at excluded from semantic identity, separate validity interval/next_time_trigger. No schema solely for row version.
- **D04 / admin:** phase via typed linked context under scoped Case relation; no Case metadata column or case_steps.
- **D05 / outcomes:** retain capability/v1 and Core public status allowlist. Additive actionable projection needs concrete consumer census/tests. Moodle consumer replaces nested payload: mapping-only fix insufficient; I0 coordinates consumer ownership before writes.
- **Q:** preserve active ResearchService consumers pending census/cutover.
- **L:** Store.adopt_original through host-only materials/adopt_original; Q/L extract.py ownership needs explicit handoff.
- **E:** recovery manifests/post-backup revocation reconciliation required; material/recovery persistence freezes await lane proposal. Isolated Hermes/version and full explicit suite discovery belong in RC.

R1 repair f3166309: 40-test RED10 failures before fix; GREEN40/40 plus7/7 new regressions. Required inside CLI sandbox:732 collected/691 passed/40 errors/1 failure, socket permission restriction; preserved as ENVIRONMENT. Repair changes only context.py and context scope tests; final gates are recorded below.

R1 final repair gate PASS at f3166309: independent Luna focused40/40 and11/11 own Store assertions; separate host Core732/732 exit0. Integrated at3f4642c9, Core required766/766 exit0. Original PRODUCT_DEFECT and sandbox ENVIRONMENT failures retained.

P0 R5 acceptance clarification: baseline is intentionally offline. Test-only host-bound adapter must connect actual Store/context code and actual MimiMemoryProvider, with real pinned Hermes ABC/loader and synthetic HOME where available; no duplicate fake business semantics. Bounded repair/consumer contract acceptance only. Real CoreClient/socket, default registration/factory and profile/deployment wiring stay explicit I0/RC gap, no transport invention. Precise new test path needs ownership approval; initial R5 prompt confines edits to existing assigned files.

Latest origin/main fetched during execution remains6b6ae24c; no integration-base product drift. Scoped diff check since reviewed931e0f9a passes. Diff check against main reports only inherited Markdown hard-break whitespace in reviewed D0.2 docs; these were not changed by Wave R.

R5 runtime baseline: installed Hermes source c07501ec411b5364e5b12b7258c25a6a4c758545, relevant ABC/loader/initialization paths clean; interpreter Python3.11.16. Tests use synthetic HOME, not production configuration. R5 confirmed initial Core RED46 tests (2 failures/4 errors) and memory RED35 tests (5 failures/2 errors) before implementation; source/schema/default transport changes remain bounded.


Current acceptance update: R5 targeted GREEN at base3f4642c9 plus patch: Core47/47, explicit memory36/36, capability16/16, zero skips. Eight real Store/provider boundary tests supplement fixture tests. R5 product candidate awaits frozen commit, host Core and independent Luna; no runtime transport acceptance. P0 additionally approved ONLY mimi_memory/README.md stale snapshot/CAS signatures, event revision and next-turn refresh descriptions; keep unwired factory/transport/recovery limits. Docs follow-up Sol CLI session01a11512-1e16-7af0-a4b1-8eca1a4c344f in existing R5 worktree; no product reruns for docs alone.

CI37581402664 at exact39ea00fd: required FAIL; engineering Linux/macOS PASS. Core766/766; adapters264 collected/261 passed/3 failures, all Share Intake confirmation retry returning failed for context. Root cause: R1 deliberately refuses replay for non-default fields absent original event, while intake resends successful context commands. Existing receipt delivery probes remain valid; combined retry gate is reopened. Preserve R1 failclosed policy. Bounded Sol CLI repair session01a11512-8fb1-72b3-8827-facefe0aeac6 owns ONLY adapters/share_intake/service.py and adapters/tests/test_share_intake_apply.py in .worktrees/rc-d02-r6-replay-20261007, branch codex/rc-d02-r6-replay-20261007 at39ea00fd. Investigate exact payload-bound prior success receipts in existing applied.json; unknown/failed/conflicting receipts cannot become duplicate success. No contracts/schema/transport changes; stop for precise scope if needed. This is necessary integrated compatibility repair, not a waiver of retained CI failure.


R5 final gate: candidate product dfd1aa6a31c53dd2ebb41f73dcc83fb68a2c1fbf passed independent Luna36/36 memory,47/47 focused Core and13/13 own real Store/provider probes under synthetic HOME/HERMES_HOME and pinned Hermes. Initial probe harness import/host-key mistakes corrected before final PASS; no product defect found. Luna incorrectly described the staged archive as lacking Git metadata; C1 separately verified unstaged git diff exit0 and no untracked files. Boundaries unchanged: offline components only, no transport/deployed acceptance.

R5 host Core originally773 collected/772 passed/1 error: test_expansion_integration.test_server_passes_host_context_to_named_tool_dispatch omitted required CAS. P0 approved ONLY that method; Sol CLI01a11517-656d-76d0-b95d-9556821f150d preserved original RED, added missing-version refusal/state preservation and uses actual upsert receipt version. MethodGREEN1/1; host Core773/773 exit0 at4b7907f8fac0c78e9504cd24317356cfd840b38c. Product guard untouched. README-only correction8565f347 reviewed; temporary follow-up01a11517-1717-75d3-91cd-26cc2f32cf2d removed duplicate evidence prose. R5 integrated as12dbdf49,55c6a7f1,14cd07a5,aaaf4c30; source ownership released.

R6 replay candidate2f4a576155b6865b31b8d9d162c5e9caed65e769: worker32/32 nonsocket; C1 host adapters272/272, no skips/fails, exit0. P0 expressly approved bounded existing-receipt binding repair; exact replay preserves original success without Core writes/new receipt, unknown/conflict remains failed. Luna01a11519-2250-7443-99f3-5f7c480c1b9e reviews executed readback/restart/collision/partial-failure probes. P0 identified actual threaded service plus shared applied.json.tmp: additional bounded concurrent-confirmation probe required before acceptance. No generic locking infrastructure; smallest owned-path repair only if reproduced. Original card-delivery evidence stays tied to its earlier baseline.
