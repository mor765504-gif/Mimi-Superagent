# I0 attempt22 — bounded subscription migration fixture repair

**PASS for the exact remaining subscription fixture and its affected consumers: 51/51, zero skips, exit 0.** The original single-case failure was reproduced before editing: 1 test, 1 failure, exit 1. This is local macOS evidence only; the complete required/portable suite was not rerun.

## Fixed baselines and scope

| Input | Exact commit |
|---|---|
| Combined UI HEAD, unchanged | `0c7fcbe05e6fb4e14ee777009762355f338faf02` |
| Combined backend HEAD, unchanged | `69edf9acf227a06d71524c08fd9bda4fc797f785` |
| Source UI merge/test baseline | `9f2cf3c557120845dfb63f5417c866c744c520a3` |
| Source backend merge/test baseline | `6f143bb16ac6865a4e261a20edd49982d9d282e2` |

The only backend working change is **three added lines** in `core/tests/test_subscriptions.py`, inside `SubscriptionMigrations.test_v8_upgrade_preserves_all_table_definitions_and_rows`. The second full-row comparison now explicitly appends `(None,)` for `context_events`, reflecting v20's nullable `request_digest`. `schema_v20.sql` explicitly forbids backfilling legacy events from current rows because the original request is unavailable. The current registered target remains schema **35**.

All old values, every column in `SELECT *`, all table DDL checks, exact shared registered-schema checks, FK checks and integrity checks remain asserted. No column-presence inference, column filtering, schema downgrade, skip or assertion removal was introduced. The committed a21 `assert_v17_context_upgrade` helper remains byte-identical: SHA-256 `dc66a58b7d5e9b3d79c2047406a18bed926fec7ad70c38ed9ccab550925a7a6c`.

Fixture SHA-256 before repair: `2a1a645a79376e763d37dfcdbbeb1cb3b6fd3934210e778fd08b606096f36767`; tested after repair: `ec8348f3a7a8a8ca2ebff75c7a6169104926b05715fb590a9472778843011d05`. The after hash is working source atop the unchanged combined backend HEAD, not a new commit.

## Preserved failure and actual commands

The exact a21 remaining-case log was read at [affected-migrations-and-core-env.log](i0-attempt21-logs/affected-migrations-and-core-env.log), lines 31–64. It records line 202 comparing the migrated context event with a tuple missing the final `None`. The original [required.log](i0-attempt21-logs/required.log), subscription entries at lines 629–699, predates the helper restoration and records the old missing-helper import errors. Both originals are unchanged and SHA-256 pinned in [the sanitized command manifest](i0-attempt22-commands.json); their historical failures are not relabelled.

Launcher, from the UI root:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python tests/features/i0_ci_closure/i0-attempt22-run.py red
/private/tmp/ui26-i0-a5-runtime/bin/python tests/features/i0_ci_closure/i0-attempt22-run.py affected
```

The launcher uses the literal environment recipe from `.local/i0-attempt21/run.py`, without executing or modifying that runner. Existing Python/node/fs-ext dependencies were reused without installation. HOME/TMPDIR remain the existing synthetic `/private/tmp/ui26-i0-attempt21` roots; no ambient provider or credential environment is passed. npm update notification is disabled and offline mode enabled; no npm command was needed. Host: macOS arm64, Python 3.11.16. This does not establish Linux CI compatibility.

Exact child commands, both from `.local/backend`:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -m unittest -v core.tests.test_subscriptions.SubscriptionMigrations.test_v8_upgrade_preserves_all_table_definitions_and_rows

/private/tmp/ui26-i0-a5-runtime/bin/python .github/scripts/run_required_tests.py core/tests/test_integration_migrations.py core/tests/test_subscriptions.py core/tests/test_subscription_host.py core/tests/test_subscription_interfaces.py core/tests/test_subscription_reminders.py core/tests/test_subscription_trust.py
```

| Recorded run | Result | Evidence |
|---|---|---|
| Before repair, exact remaining case | **FAIL**, 1/1 failed, exit **1** | [red.log](i0-attempt22-logs/red.log) |
| After repair, existing required runner with six affected modules | **PASS**, 51/51, 0 skipped, exit **0** | [affected.log](i0-attempt22-logs/affected.log) |

| Affected module | Collected / passed |
|---|---|
| Shared integration migrations | 5 / 5 |
| Subscriptions, including all three migration tests and domain state | 12 / 12 |
| Subscription host | 3 / 3 |
| Subscription interfaces | 8 / 8 |
| Subscription reminders | 13 / 13 |
| Subscription trust | 10 / 10 |

The four subscription consumer modules import `SubscriptionFixture` or `NOW` from the changed module. The shared migration module exercises the retained exact-schema checker. Existing required-runner discovery, zero-test and unexpected-skip enforcement were used unchanged. Expected negative-path `BAD_REQUEST`/`TaskInputError` diagnostics appear in passing consumer tests; they are not suppressed. Local socket and reminder effects are fixtures only.

The manifest records exact argv, cwd, sanitized environment, child environment overlay, exit codes, log/source hashes and timing. Read-only Git verification confirmed both fixed HEADs, only the scoped backend diff, and `git diff --check` exit **0** in both worktrees. One scoped diff review and in-memory static compilation of the evidence runner passed. No repeated full-suite check or review was performed.

## Delivery and remaining work

Written artifacts: the scoped backend fixture above, this report, [command manifest](i0-attempt22-commands.json), [evidence runner](i0-attempt22-run.py), and the two a22 logs. Existing untracked dependency links and earlier evidence were preserved. Product SQL/migrations/runtime, U12/P34 fixtures, scoring/probe files and U23 paths were not edited. No STATE, receipt or HANDOFF edits were made.

STOP_REQUESTED was absent before reproduction, before repair, at test completion and final evidence verification. No Git mutations, GitHub operations, CI polling/reruns, SSH/provider/credential operations, real external effects, production actions or delegated/recursive/native agents were used.

**Stop after this bounded PASS.** C0 owns scoped local commits, merging U12a6's two ACK fixture repairs, the later concentrated Luna review, and the final whole portable suite after all three known failures are fixed. U12 repair status and whole-suite closure are not asserted here; cross-machine/Linux/live acceptance remain C0 responsibilities. C0 can reverse this repair by removing exactly the three added expectation lines while preserving all historical evidence and commits.
