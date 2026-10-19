# B03+B04 option B checkpoint — 2026-10-19

Draft PR #328 remains one B03+B04 integration unit. This checkpoint is locally verified within the scope below, **not approved for merge**: the new option B increment still lacks its independent read-only review because the approved nested CLI cannot initialize.

The fixed product test baseline is `b209a1cea21e246dff1ddc1f69766bcca95f6861`. It contains option B commit `9bd50944521e454f83683d8da557f524b64321ac` and an ordinary merge of main `0b9374de51330510303fd2fd7f3584455c92fb0b`. The merge had no conflicts and changed no `core/` or `deploy/mimi_cli/` files. A later documentation/upload commit does not change this tested baseline.

A valid restored Memory target in QUARANTINED, RECONCILING or READY_TO_ACTIVATE now permits Core startup while every supported Memory/Context access fails closed with `memory_recovery_quarantined`. Ping and health expose the blocker. Recovery startup does not migrate the schema, change the journal mode, adopt controls or activate Memory. Invalid continuity and unsupported schemas still refuse startup. The increment changes only server.py, service_host.py, the Memory recovery contract and two Memory test files. `deploy/mimi_cli/tests/test_recovery_cli.py` is unchanged; its original new-day guard and owned lifecycle assertions remain intact.

| Observed verification | Fixed source | Result |
|---|---|---|
| recovery + recovery_cli + lark_status, Python 3.11 | b209a1cea | 207 run, OK, 4 skipped, exit 0 |
| Original installed combined real socket/new-day/owned lifecycle plus MM preactivation changed-store case | b209a1cea | 2 run, OK, exit 0 |
| Full Core, same legacy discovery settings | b209a1cea | 962 run, 2 failures, 27 errors, exit 1 |
| Full Core comparison baseline | main 0b9374de5, immutable source export | 882 run, 2 failures, 28 errors, exit 1 |
| Exact failing-test-ID comparison | the two full Core runs above | **0 added failures/errors**; whole suites are not green |
| backup/context/context_scope/student_admin_wiring/interpretation | option B source before main sync | 124 run, OK, exit 0 |

Commands use `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:.`. Recovery/Lark uses the existing Python 3.11 environment; Core uses Python 3.12. TMPDIR is an isolated physical `/private/tmp` directory because the originally requested cache directory was unavailable to the worker. Recovery/Lark command: `python -m unittest deploy.mimi_cli.tests.test_recovery deploy.mimi_cli.tests.test_recovery_cli adapters.tests.test_lark_status`. Core discovery: `python -m unittest discover -s core/tests -p 'test_*.py'`, with exact failure IDs additionally captured by the same unittest loader/runner settings.

The Core comparison retains legacy relative-import/loader gaps and two pre-existing Student deadline failures; it does not prove modules that failed to load. The main export also had one trusted-scenario executable error absent from the candidate run. The older 6c76c411d / 941-test / 2F27E comparison and earlier independent B03+B04 reviews remain historical evidence for their original candidates, not new option B approval.

Earlier attempts remain failed evidence: the first controller 25-test run had two startup timeouts (both exact cases passed a separate rerun); the first 116-test Memory suite had one adoption/restart timeout (that exact case passed separately); the first 207-test run had one MM fixture `recovery_deadline_exceeded` failure. The final complete 207-test run above passed. The implementation worker's own socket regressions failed under AF_UNIX EPERM; they are not substituted for controller verification. The three restored-state real-socket cases proved structured refusals and unchanged DB/control/authority bytes, including startup and shutdown. Lark and MM inputs remain fixtures, with no real external sends or provider acceptance.

The inherited implementation PID was independently observed ESRCH and its artifact was inspected. Its original parent wait code is **UNKNOWN** and is not reconstructed from the artifact. Two independent preparation dispatches were launched in parallel and collected by their owning shell with wrapper wait exit 1 each, no artifacts, and app-server initialization EPERM. No CLI workers remain active. Do not repeat identical dispatches without an execution-environment change. A bounded option B review brief is saved in the core control-plane lane.

Remaining gates: independent option B review, current-head required CI, C0 merge decision, final installed/consumer RC and production acceptance. B06 #320 and B14 #332 are CODE_INTEGRATED only. The B14/B15 composition mismatch remains a separate gate: operation-callable trio versus domain lifecycle map, distinct seven-domain sets, missing trusted inventory/Core metadata, and guarded activation versus offline restore semantics. These must not be repaired by invented metadata, renamed domain aliases or lowered success predicates. Core receipts docs/test work starts only after #328 integration; operation_id/schema work remains after RC.

Rollback is a scoped code revert through the integration owner, preserving business data, receipts, markers and authority controls. No production operation or PR merge was performed for this checkpoint.
