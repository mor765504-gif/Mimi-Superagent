# I0 attempt19 — bounded scoring gate and portable CLI fixtures

**Scoped scoring gate and two projection cases PASS. Update closure remains FAIL.** No Git mutation/upload, workflow/STATE change, external action, provider/credential access, or production operation. Independent Luna review follows separately.

## Actual own baseline and scope

- UI `0183ef5954e0220274c2e282dc39e7687ae5f3b9`; backend `754dc3abb40ef8bec3c6ee859323843e95f64249`, both unchanged as Git heads.
- These are the actual own working baselines. Previously frozen combined inputs remain separate; no combined acceptance is claimed.
- Existing Python `/private/tmp/ui26-i0-a5-runtime/bin/python` (macOS, Python 3.11); private synthetic test roots under `/private/tmp/ui26-i0-attempt19`. `TMPDIR=/tmp` intentionally retains the Mac alias condition. Full explicit subprocess environments and exact commands/exits are in [results](i0-attempt19-results.json).

## Changes (four backend paths)

1. `deploy/mimi_cli/ui26_bili_scoring_host.py`: remove only the three-line `auto_collect_follow_enabled` preference veto from `invocation_gate`. Native identity/profile/home/admission/session row/key/model and immediate post-admission U07 READ checks remain. No write grant, action/cache behavior, model or Bili call is added.
2. `tests/ui26/scoring_host/check.py`: the same declared analysis port is now reached with action preference OFF under READ-only authorization. READ revocation and owner/profile/session/row changes during admission still deny; collect/follow remain denied. Real Core preferences/connection service are used, with declared native analysis/scorer/job ports and HTTP/process fixtures. This is shared gate evidence, not actual native model/effect acceptance.
3. `deploy/mimi_cli/tests/test_foundation.py`: index projection keys with the resolved real test path. Selector order and native provider budget assertions are retained.
4. `deploy/mimi_cli/tests/test_update.py`: on a verified absent DB, run actual installed `preflight_host_memory -> Store -> bind_host_memory` before inserting test data. The actual lifecycle provisions authority/control; a subsequent preflight returns False and preserves their bytes. No adopt flag, hand-written control marker, data clearing, product preflight override or assertion removal.

## Observed results

| Check | Actual result |
|---|---|
| Original CLI failures in correct private temporary root | exit 1; 7 tests, 5 failures + 2 errors |
| New scoring expectation against original host | exit 1; preference veto reproduced |
| Changed shared scoring factory | exit 0; 1 test |
| Direct existing source factory gate | exit 0; 1 test |
| Two affected foundation cases + complete affected `test_update` module | exit 1; 32 tests, 21 pass + 11 fail, zero skips |
| Direct current-authority repro | exit 1; actual snapshot and installed update each exit 1; DB/control/receipt bytes unchanged |
| Scoped diff check and exact four-path ownership audit | exit 0 |

The final targeted set is **34 tests: 23 PASS, 11 FAIL, 0 skip**. The initial `red-cli` harness mistakenly placed artifacts outside the product's required temporary root; that preserved run correctly refuses `synthetic_core_temporary_root_required`. `red-cli-private` then uses the correct root and reproduces a18's runtime-start failure. Nothing is relabelled green. No whole packaging matrix or unrelated suite ran. Existing optional legacy12558 selection/skips were not changed or exercised here.

## Precise remaining product integration finding

With valid current-host continuity, `update._snapshot_core` starts an isolated installed process and calls `backup.snapshot(db, blobs, destination)` without a current recovery guard. `backup.snapshot` correctly rejects continuity-bearing DBs when no in-process current authority is supplied: `ServiceUnavailable: memory_current_authority_unavailable` (`core/assisthub_core/backup.py:65`). The installer maps that child failure to `declared_runtime_api_failed`, phase `backup`, `switched=false`. Thus removing the old startup fixture defect exposes a real missing snapshot integration; startup ordering alone does not supply the installed snapshot process with current authority.

[Repro script](i0-attempt19-repro_current_authority.py) uses the actual changed `UpdateTests.setUp`, runs the real installed snapshot entry, then the actual installed CLI `update --synthetic-core`. [Raw repro log](i0-attempt19-logs/authority-repro.log) includes the uncaught child traceback, update JSON, and identical before/after DB, authority, control and ownership-receipt hashes. Repro asserts preflight returns False and no switch occurs; it deliberately exits 1 to retain the product failure. No snapshot or health function is patched.

All five requested update/publication/rollback cases remain FAIL at the backup boundary. The affected module additionally exposes six assertions blocked by the same missing authority: stop failure, commit fence failure, older/newer schema, partial-switch rollback, and verified full-backup health. The full-backup path reports `memory_current_authority_unavailable` directly. Every original rollback/hash/publication assertion remains in place and unreached assertions are not claimed as verified. Product `update.py`, recovery, Core backup/memory policy, domain writers and other owners' migration/ACK/GU identity files remain untouched.

A current-authority snapshot integration requires a separately authorized owner/write-set decision; this attempt does not expand production code. Independent Luna review, other-owner repairs, actual CI/combined acceptance and later personal binding/threshold/live native gates remain open. Actual workflow YAML is unchanged pending C0 authorization. STOP_REQUESTED remained absent. Rollback is the exact four-file diff against the recorded preimages; no Git or production data/service operation was performed.

## Working file SHA-256

| Backend path | Working bytes SHA-256 |
|---|---|
| `deploy/mimi_cli/ui26_bili_scoring_host.py` | `416fd9d5e1d5ff693f1ab6456257e20472224aa376534a6be3ff1c027e63fcfa` |
| `tests/ui26/scoring_host/check.py` | `f8d3e2943a926dba0136678241fa00bfea2630959a3d751c45bc778edd029b08` |
| `deploy/mimi_cli/tests/test_foundation.py` | `98f3132503e2ba4de3609810e986f03048b1dc1a051a79eabd180ee884482d68` |
| `deploy/mimi_cli/tests/test_update.py` | `61d86d34f830009d1450922cefd919b633754cd67a751db43f15667f10848380` |

The [results JSON](i0-attempt19-results.json) also records preimage hashes and untouched consumed product/workflow hashes. The working hashes are uncommitted bytes, not new Git commit identities.

## Exact executed commands

Each command below ran with the cwd shown; the JSON records the full sanitized environment. The local orchestration wrapper is `.local/i0-attempt19/run.py`.

- `red-cli`: exit **1**, cwd `/Users/run176504/Documents/Codex/ui26/I0/.local/backend`; [log](i0-attempt19-logs/red-cli.log).

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -m unittest -v deploy.mimi_cli.tests.test_foundation.ConfigTests.test_canonical_selector_order_independent_of_insertion_and_scope_order deploy.mimi_cli.tests.test_foundation.ConfigTests.test_native_provider_budget_uses_canonical_selector_priority deploy.mimi_cli.tests.test_update.UpdateTests.test_failed_real_child_health_rolls_back_owned_leaves_retaining_new_db_write deploy.mimi_cli.tests.test_update.UpdateTests.test_actual_child_health_same_fence_excludes_install_and_uninstall deploy.mimi_cli.tests.test_update.UpdateTests.test_independent_actual_cli_addition_commits_same_receipt deploy.mimi_cli.tests.test_update.UpdateTests.test_update_publication_after_replace_failure_restores_owned_and_prior_receipt deploy.mimi_cli.tests.test_update.UpdateTests.test_actual_installed_cli_synthetic_core_update
```

- `red-cli-private`: exit **1**, cwd `/Users/run176504/Documents/Codex/ui26/I0/.local/backend`; [log](i0-attempt19-logs/red-cli-private.log).

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -m unittest -v deploy.mimi_cli.tests.test_foundation.ConfigTests.test_canonical_selector_order_independent_of_insertion_and_scope_order deploy.mimi_cli.tests.test_foundation.ConfigTests.test_native_provider_budget_uses_canonical_selector_priority deploy.mimi_cli.tests.test_update.UpdateTests.test_failed_real_child_health_rolls_back_owned_leaves_retaining_new_db_write deploy.mimi_cli.tests.test_update.UpdateTests.test_actual_child_health_same_fence_excludes_install_and_uninstall deploy.mimi_cli.tests.test_update.UpdateTests.test_independent_actual_cli_addition_commits_same_receipt deploy.mimi_cli.tests.test_update.UpdateTests.test_update_publication_after_replace_failure_restores_owned_and_prior_receipt deploy.mimi_cli.tests.test_update.UpdateTests.test_actual_installed_cli_synthetic_core_update
```

- `red-scoring`: exit **1**, cwd `/Users/run176504/Documents/Codex/ui26/I0/.local/backend`; [log](i0-attempt19-logs/red-scoring.log).

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python tests/ui26/scoring_host/check.py --private-source /Users/run176504/Documents/Codex/ui26/I0/.local/capture-producer-ref --output /private/tmp/ui26-i0-attempt19/red-scoring --case factory
```

- `source-factory`: exit **0**, cwd `/Users/run176504/Documents/Codex/ui26/I0`; [log](i0-attempt19-logs/source-factory.log).

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python tests/integration/ui26/test_source_factory.py -v
```

- `green-scoring`: exit **0**, cwd `/Users/run176504/Documents/Codex/ui26/I0/.local/backend`; [log](i0-attempt19-logs/green-scoring.log).

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python tests/ui26/scoring_host/check.py --private-source /Users/run176504/Documents/Codex/ui26/I0/.local/capture-producer-ref --output /private/tmp/ui26-i0-attempt19/green-scoring --case factory
```

- `green-cli`: exit **1**, cwd `/Users/run176504/Documents/Codex/ui26/I0/.local/backend`; [log](i0-attempt19-logs/green-cli.log).

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -m unittest -v deploy.mimi_cli.tests.test_foundation.ConfigTests.test_canonical_selector_order_independent_of_insertion_and_scope_order deploy.mimi_cli.tests.test_foundation.ConfigTests.test_native_provider_budget_uses_canonical_selector_priority deploy.mimi_cli.tests.test_update
```

- `authority-repro`: exit **1**, cwd `/Users/run176504/Documents/Codex/ui26/I0/.local/backend`; [log](i0-attempt19-logs/authority-repro.log).

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python /Users/run176504/Documents/Codex/ui26/I0/.local/i0-attempt19/repro_current_authority.py
```
