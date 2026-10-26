# U14 bounded CI fixture correction

PASS for the requested local fixture scope. Original RED is preserved: 8 tests,
8 errors, exit 1. Corrected U14: 8 tests, exit 0. Combined original direct
U13/U14 cases: 13 tests, exit 0. No skips in any run.

Only `core/tests/test_ui26_gu_actions.py` changes in the owned backend checkout;
all other delivery files are under `tests/features/gu_actions/`. No product,
native adapter, async queue, catalog, workflow or STATE change. No Git mutation,
recursive/native delegation, provider/credential/SSH access or external action.
STOP_REQUESTED was absent before work, before/after checks and at final audit.

The positive fixture independently declares native Session history records and
uses the actual `HermesMessageAuthorizer`. Wire `wire-m1` remains pending/inert
and absent from Core; only the separately authorized `native-assistant-1` binds.
Real Store/repository/validator/action service/mount remain under test. Native
history and ordinary-turn transport are isolated synthetic leaves. Missing,
wire, user-role, hidden and cross-session IDs refuse membership; current session
grant and removed native membership refuse reads/controls. Control-version,
spoofed client fields, failed generation, copy, channel projection, concurrent
turn idempotency, close/reopen dedup, unknown recovery and collision assertions
remain. AST comparison retains all 39 original test-method assertion calls,
normalizing only the explicit canonical ID replacement; 49 now run in test
methods, with additional pending/binding assertions in setup. No permissive
authorizer or request-echo source is used. Missing required environment still
fails at import, rather than skipping tests.

## Exact inputs

- Actual owner baseline: UI `039b9fb253666b71f00caf2357bb273de12fc33b`, backend
  `102588b0128bf66920cc7c40c865e1ebb7b3ac71`. These remain separate from the
  combined CI inputs; no passing execution on that older product pair is claimed.
- Immutable combined inputs: `../.ci-fixed/backend-9f32` at
  `9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146` and `../.ci-fixed/ui-1e9e` at
  `1e9e47f43be13a103df52e544c2fa810c91683f7`, from their manifest. Fresh copied
  workspace: `/private/tmp/ui26-u14-ci-fixture-hulniqy0/`. Its actual UI
  `.local/backend` links to its actual backend. No unrelated I0 working changes
  or I0 A/B fixes are overlaid.
- U14 original bytes SHA256:
  `d464d10d9a1f58bc3e018bca6b529434998515814b287f6b18307c34aeb777a5`.
  Actual owner original and frozen test are byte-identical.
- U14 tested working bytes SHA256:
  `fb4abdc21320f6a97f2f79b1fb40dd41ad07aba1cc45aa15dac0283a0d8467c0`.
- Combined-only U13 independent owner input:
  `/Users/run176504/Documents/Codex/ui26/U13/.local/backend/core/tests/test_ui26_gu_renderer.py`,
  SHA256 `e674fd4ef8fffcce52403da26a672d723857c4b8eaecbb744c070a186a936f03`.
  Captured before running, unchanged at final audit. Its source checkout is
  read-only to this task. Collection of that test remains with U13/C0.

These executions are frozen actual applications plus declared test deltas, not
unchanged-SHA executions. [results.json](evidence/ci-fixture/run1/results.json)
records exact consumer hashes, test snapshots, environment, commands, exits and
log hashes. Product consumer hashes remain unchanged. Python is existing
CPython 3.11.16 on macOS; local Node is v26.10.0.

## Commands and exits

From `/Users/run176504/Documents/Codex/ui26/U14`:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/gu_actions/run-ci-fixture.py --frozen /Users/run176504/Documents/Codex/ui26/.ci-fixed --python /private/tmp/ui26-i0-a5-runtime/bin/python --u13-test /Users/run176504/Documents/Codex/ui26/U13/.local/backend/core/tests/test_ui26_gu_renderer.py --evidence /Users/run176504/Documents/Codex/ui26/U14/tests/features/gu_actions/evidence/ci-fixture/run1
```

Harness exit 0. It refuses to overwrite existing evidence; use a new evidence
directory when independently reproducing. For every child command, cwd is
`/private/tmp/ui26-u14-ci-fixture-hulniqy0/backend-9f32`, with:

```sh
UI26_LAB_ROOT=/private/tmp/ui26-u14-ci-fixture-hulniqy0/ui-1e9e
UI26_U13_ROOT=/private/tmp/ui26-u14-ci-fixture-hulniqy0/ui-1e9e
UI26_I0_ROOT=/private/tmp/ui26-u14-ci-fixture-hulniqy0/ui-1e9e
PYTHONPATH=/private/tmp/ui26-u14-ci-fixture-hulniqy0/backend-9f32/core:/private/tmp/ui26-u14-ci-fixture-hulniqy0/backend-9f32
PYTHONDONTWRITEBYTECODE=1
TMPDIR=/private/tmp
```

Before and after the U14-only overlay:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -B -m unittest -v core.tests.test_ui26_gu_actions
```

Original: exit 1, `Ran 8 tests`, `FAILED (errors=8)`;
[raw RED](evidence/ci-fixture/run1/red-original-u14.log).
Corrected: exit 0, `Ran 8 tests`, `OK`;
[raw GREEN](evidence/ci-fixture/run1/green-u14.log).

After additionally copying the independently captured U13 test into the private
backend copy, the requested original direct 13 cases:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -B -m unittest -v core.tests.test_ui26_gu_actions core.tests.test_ui26_gu_renderer.BlocksTest.test_native_observer_core_state_history_and_conflict core.tests.test_ui26_gu_renderer.BlocksTest.test_failure_cannot_be_reported_as_complete core.tests.test_ui26_gu_renderer.BlocksTest.test_owner_profile_and_session_are_trusted_host_bound core.tests.test_ui26_gu_renderer.BlocksTest.test_existing_core_client_adapter_over_isolated_unix_ipc core.tests.test_ui26_gu_renderer.BlocksTest.test_missing_catalog_validator_never_claims_success
```

Exit 0, `Ran 13 tests`, `OK`;
[raw combination](evidence/ci-fixture/run1/combined-direct13.log). U13's four
additional new tests are outside this original-direct-13 execution; their full
module acceptance belongs to U13. No whole UI, timer or model matrix ran.

`git diff --check` in UI and owned backend: exit 0. Backend read-only status
shows exactly the named test modified. Final scoped audit: exit 0; all original
assertions retained, current owner U14 test equals tested snapshot, captured U13
bytes unchanged, consumed product bytes unchanged. Support-only assertion-audit
strengthening after the run did not change tested fixture/product bytes.

## Collection and remaining gates

C0 can collect the named backend test using
[fixture.patch](evidence/ci-fixture/run1/fixture.patch), plus this own support
and evidence. Do not apply the captured U13 test through this U14 patch. Existing
RED logs/reports and all prior WIP remain intact. Rollback is the inverse of
this one test patch; no application/data rollback is needed.

Independent Luna review is NOT_RUN and follows under C0. Applying the paired
actual-UI CI checkout proposal, Linux/Node22 required CI, GitHub publication and
integration remain with C0 and are not proved by these local fixture passes.
Personal account binding/threshold setup remains later work. No actual external
delivery or production acceptance is claimed.
