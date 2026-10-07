# Wave R execution and delivery

Status: IN PROGRESS; no package accepted yet. Updated 2026-10-07.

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
| R1 context idempotency | `01a114f3-ff7a-7c82-b286-261490e198f8` | implementing | none |
| R2 mail safety | `01a114f4-002e-7043-b6c0-957f99350c0a` | implementing | none |
| R3 deadline capacity | `01a114f4-00bb-7640-878b-037c3e946ebc` | implementing | none |
| R4 Calendar If-Match | `01a114f4-0157-7901-9ace-dff6fb1802d7` | implemented; Luna review pending at `d2956c8891f889e9978e66bdf7eb82e9879ff595` | none |
| R5 memory consistency | unassigned | waiting | R1 accepted and integrated; shared context.py and context tests ownership transfer |
| R6 delivery truth | `01a114f7-5419-7d21-9924-3cb2a1e3289c` | implementing | none |
| R7 backup integrity | `01a114f7-c2d5-7fd2-a467-3b6c28554c2d` | implementing | none |

Exact owned paths, regression commands and acceptance assertions are in implementation/R1–R7 plans. Workers cannot mutate Git or edit outside assigned paths. Controller commits and integrates only reviewed packages.

## Decisions and open issues

- Run independent R1/R2/R3/R4 first due observed runtime capacity; release completed native slots for R5/R6/R7.
- R1 precedes R5 writes to both context.py and test_context_scope.py.
- R5 production port/wiring acceptance must be checked: baseline core_port.py declares a Protocol with no transport, provider requires an injected factory. No silent shared-interface expansion or fake-only acceptance.
- R5 plan test commands drift from the existing test layout: bare `fake_core_port` imports and no package markers mean use the component README discovery command without `-t .`, with the supported Hermes interpreter/source. Record the actual command; do not add unrelated package files.
- Memory tests are not included in the default required-suite list; run the explicit memory suite as well as Core and final required suites.
- Actual native child turn metadata verified R1/R2/R3/R4 model `gpt-6.1-sol`, effort `high`. User model selection overrides older routing defaults; no model substitution.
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
