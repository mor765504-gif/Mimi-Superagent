# Installed task-card loader regression coverage

Date: 2026-10-09. Status: design published before execution.

## Scope and ownership
Goal: cover the actual patched adapter loader after per-turn state is created, closing the integration-test gap identified in PR #144 without changing production behavior.
Source base: `4f24bf129b8287197a39aaedaf92781ee9537830`.
Reference PR #144 head: `96be02ad19cea46cbcd12ce8c5d8a21f18675de6`, OPEN at scope check. Its core state-key fix is already in main; main's short test does not execute the installed patched adapter.
Write owner: one AGY Gemini 3.8 Flash High worker. Allowed files: new `deploy/hermes/test_feishu_task_card_loader_integration.py` and this document's Results section. Existing tests, patcher and production module are read-only. Other release/security/Lark owners retain their code and PRs; original PR #144 stays untouched.
Coordinator owns Git; independent native Sol 6.1 High owns acceptance. No recursive delegation.

## Interface and design
Use unittest and the existing task-card patcher's local synthetic adapter/run-turn fixtures. Reuse fixture constants or helper deliberately without importing existing TestCase classes into discovery (avoid duplicate tests). Apply the real patcher only to a temporary directory, execute the generated adapter with the same stub dependencies as PR #144, call `native_task_cards_enabled()`, create turn state through its loaded module, then call it again. Both calls must succeed and the loader remain callable. Isolate/restore the dynamically imported module in `sys.modules`.
No Lark API, network, installed Hermes mutation, credentials, VPS or production deployment. No dependency installation.

## Build and acceptance DAG
Published plan -> one new regression test -> AGY scoped checks -> independent Sol test/negative-control review -> scoped commit/push/PR -> required CI -> merge. No dependency on Research audit.

- [ ] Create the independent regression test; run it with `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_feishu_task_card_loader_integration -v` from `deploy/hermes`.
- [ ] Demonstrate meaningful RED using a temporary copy of the source fixture with the historical `_turns` state-key collision restored. Do not mutate repository production files. The same new test must fail for the loader error, not setup/import problems.
- [ ] Run the new test plus `test_feishu_task_cards` and `test_feishu_result_cards` on current source. Report exact counts, interpreter, commands and source baseline. No full repository suite.
- [ ] Independent reviewer validates scope, loader path, RED cause, GREEN results, no leaked module state and no external side effects.

Risks: fake-only test missing the patcher path, import caching, accidental duplicate discovery or copying the old PR wholesale. Acceptance explicitly checks these. Rollback: revert the test/report delivery commit; product behavior is unchanged. Integration is not deployment or real-device acceptance.

## Results
- Executed by: AGY Gemini 3.8 Flash High.
- Source baseline: `4f24bf129b8287197a39aaedaf92781ee9537830` (Branch HEAD `284f025a724e1fa9762b400dc0e94bbbde831839`).
- Interpreter: system `python3` (Python 3.9.6).
- Implementation: added `deploy/hermes/test_feishu_task_card_loader_integration.py` running the real patcher against an isolated temporary directory, executing the patched adapter with stub dependencies, verifying `native_task_cards_enabled()` before and after creating per-turn state, and strictly isolating `sys.modules`.
- RED demonstration:
  - Command: `FEISHU_TASK_CARDS_SOURCE_OVERRIDE=/tmp/github-agy-b2-20261009/temp_colliding/feishu_task_cards.py PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_feishu_task_card_loader_integration -v`
  - Output: `FAILED (errors=1)`, raising `TypeError: 'dict' object is not callable` at `adapter.native_task_cards_enabled()` after turn state creation. Failed specifically on the loader error without setup/import issues.
- Scoped GREEN verification:
  - Command: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_feishu_task_card_loader_integration test_feishu_task_cards test_feishu_result_cards -v`
  - Output: `Ran 34 tests in 0.061s ... OK` (1 integration + 20 task card + 13 result card tests, zero failures, zero errors).
- Clean boundaries: product code and existing test files kept read-only; no leaked `sys.modules` state; no network/external services or deployments; no Git writes. Independent native Sol 6.1 High acceptance passed on 2026-10-09: scoped 34-test GREEN and independently constructed historical-collision RED; module restoration checked for absent/preexisting module on success/error. Root restored three out-of-scope checklist edits; test bytes were unchanged. This proves local synthetic integration only.

- Integration preflight: fetched origin/main still `4f24bf129b8287197a39aaedaf92781ee9537830`; no baseline reconciliation delta. Existing required CI excludes deploy/hermes tests; the explicit local commands above are the evidence for this regression, not the CI badge.
