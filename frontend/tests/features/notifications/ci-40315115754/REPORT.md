# U12 bounded CI fixture repair — run 40315115754

Owner repair and scoped local verification: **PASS**. The original self-hosted
required-suites run remains **FAIL**; this report does not represent a CI rerun.
C0 collection/push and independent Luna review are **NOT_RUN** by this executor.

## Inputs and boundary

- Original-owner UI start: `6957865872ed40c6b6d02f233b91aefe71aa64a6`.
- Original-owner backend start: `30feeb7a471fc83171d628ca0198facc8cd2ff38`.
- Selected immutable CI backend: `9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`.
- Selected immutable combined UI: `1e9e47f43be13a103df52e544c2fa810c91683f7`.
- C0 manifest: `/Users/run176504/Documents/Codex/ui26/.ci-fixed/manifest.json`.
- Fresh working copy: `/private/tmp/ui26-u12-ci-40315115754-12znebct/{backend,ui}`.
  Created with `shutil.copytree(..., symlinks=True)`, then overlaid with **only the
  five declared test fixes**. This modified copy is not the unchanged backend SHA.
- The complete initial file/link inventory is in [inputs.json](inputs.json).
  Final comparison confirms both immutable inputs unchanged, all copied UI files
  unchanged, no removed backend paths, and only the five test paths changed.
- Interpreter reused exactly: `/private/tmp/ui26-i0-a5-runtime/bin/python`;
  observed CPython 3.11.16, macOS ARM64. This does not replace Linux CI evidence.
- Real combined Core, MemoryService, outbox, consumer, receipt readers and
  reconciliation execute. Network connect/DNS are forbidden by the test harness.
  Transport responses are synthetic `errcode: 0, headers.req_id` ACK fixtures
  following U12 a4. No real WeCom delivery is claimed. Approval fixtures use the
  real SecretGuard with synthetic values, without loading server credentials.
- The G2 suite deliberately retains its existing explicit schema-18 compatibility
  database fixture while executing current Core source. Notification and conflict
  tests use the current Store schema, without migration/schema-version patching.

The original backend branch lacks the strict remote-receipt implementation used
by these tests. Standalone success on `30feeb7...` is **not claimed**: these fixes
depend on the PR369 strict ACK/current Core combination present in `9f32`.

## Changes

All implementation edits are in `.local/backend/` at these exact paths:

| Path | Fixture repair and retained assertion |
| --- | --- |
| `core/tests/test_ui26_notifications.py` | Install the existing feature SQL only when its table is absent; current registered Store migration remains authoritative. Actual strict consumer ACK establishes delivery; missing ACK remains UNKNOWN, replay keeps its ID and does not resend. Existing invalid ACK, alias, authorization, crash and read persistence checks remain. |
| `adapters/tests/test_share_intake_apply.py` | Queue IDs are inspected as queue locators, never delivery receipts. Real consumer uses the exact authority/journal and bound envelopes; producer results remain unconfirmed until actual ACK reconciliation succeeds. Preserve companion order, button values, fallback, no polling and Core-write assertions. Isolate spool/journal/model replies between success/failure subcases. |
| `adapters/p34_host/tests/test_g2_identity_boundary.py` | Actual log path; no such test exists under `secretary_school/tests`. Fake media transport returns the current ACK shape and exact receipt-field assertion includes `remote_receipt_id`. Existing owner/channel/source/key mismatch and no-resend assertions remain. |
| `sre/tests/test_notify_backend.py` | Actual sensitive-archive log path; no equivalent file exists under `adapters/tests`. Sent archive is absent before consumption, then created by the consumer only after verified fixture ACK and still redacted. Added missing-ACK UNKNOWN/no-sent-archive/no-resend check, including redacted unknown archive. |
| `adapters/lark_status/tests/test_wecom_brief_render.py` | Assert queued before ACK, then run actual consumer and `run_brief` reconciliation to require `ok` and the exact remote ID. Repeated call is `already_sent` with one adapter effect; original rendered body/card assertions remain. |

Two stale semantics surfaced after the original failures were cleared:

1. Identical current context requests correctly return `already_recorded`. The
   conflict test now seeds a **different summary under the same request key** via
   real Core, then submits the intended request and still requires
   `idempotency_conflict`, failed adapter outcome and exact persisted Core receipt.
   It neither seeds nor invents a legacy digest-null row. No Core defect found.
2. Current guarded share failure must not generate an unbound reminder. The test
   now requires no such send and no delivered result. A separate ordinary native
   outbox dependency-failure case retains the original **exactly one reminder**
   assertion, failure receipt and no-card/no-extra-reminder behavior. Queued replay
   now requires the exact original three queue IDs; with one explicit replacement
   there are exactly four envelopes, rather than the stale nine-resend expectation.

No product/DDL/consumer/ACK code, public extraction/packaging files, STATE,
workflow, runner or branch-protection settings changed. No Git mutations, SSH,
provider operations, production actions or real external sends were performed.

## Commands and observations

From `/Users/run176504/Documents/Codex/ui26/U12`:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-40315115754/repro.py prepare
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-40315115754/repro.py red
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-40315115754/repro.py green
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-40315115754/repro.py green-2
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-40315115754/repro.py green-final
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-40315115754/repro.py green-approved
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-40315115754/repro.py boundaries
git -C .local/backend diff --check
```

The replay supervisor returns 0 after recording child results. The **actual test
child exits** below, also stored in each command JSON, are authoritative:

| Evidence | Actual test result | Child exit |
| --- | --- | --- |
| [red.log](red.log), [command](red.json) | Original unmodified combined inputs: 87 tests; 5 failures, 16 errors | 1 |
| [green.log](green.log), [command](green.json) | First repair: 88 tests; 1 failure, 1 error | 1 |
| [green-2.log](green-2.log), [command](green-2.json) | 89 tests; guarded reminder expectation remains failing | 1 |
| [green-final.log](green-final.log), [command](green-final.json) | 90 tests, PASS; before explicit synthetic guard isolation | 0 |
| [green-approved.log](green-approved.log), [command](green-approved.json) | Final five-file overlay: 90 tests, PASS | 0 |
| [boundaries.log](boundaries.log), [command](boundaries.json) | Six unchanged strict ACK/dedupe/sensitive archive/UNKNOWN-no-resend tests, PASS | 0 |
| Scoped `git diff --check` | PASS | 0 |

Exact child commands, cwd, PYTHONPATH, UI26_LAB_ROOT, interpreter path and log
SHA256 are in the linked command JSONs. The test harness names the selected
classes explicitly; socket integration smoke, full suite/runtime, real network
and provider checks were not run. Prior failed replay logs are retained.

The original private CI failed log and grouped failure JSON remain at
`~/.control-plane/lanes/ui26/results/private/ci-40315115754-{failed.log,grouped.json}`;
their hashes are recorded in [verification.json](verification.json), without
copying the private raw logs into this delivery.

## Collection and remaining gates

- Collect [backend.patch](backend.patch): SHA256
  `73011ace733320b6873f65f4385d8c97bac9d5a668857d93663784d29e7cc7d8`.
  All five baseline test files were verified byte-identical between the
  original-owner backend HEAD and fixed CI input. Patch paths are backend-relative.
- [overlay.json](overlay.json) records the exact final five overlaid file hashes.
  [verification.json](verification.json) records input integrity, environment,
  private-log hashes, patch/harness/log hashes and the scoped diff check.
- STOP_REQUESTED was checked before work, during repairs and final verification;
  absent at those checks.
- Rollback: C0 can omit/reverse this five-test patch. The fixed inputs and product
  paths require no rollback.
- No unresolved owned case or Core-owner defect remains in this bounded replay.
  Independent Luna review, C0 collection/commit/push, combined integration and a
  fresh required CI run remain outstanding. This executor performed no Git mutations.
