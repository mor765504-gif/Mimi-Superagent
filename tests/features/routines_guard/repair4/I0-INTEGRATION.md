# U22 attempt4: exact I0/C0 integration contract

Fixed inputs (C0 supplied, no Git verification): lab
`6bf7caadd979de2d43b938377b5dec7099d24e1b`; backend
`bd76f9350bdc1cba93ff37e0392522cc20507834`.

Only two backend paths change, carried in `backend-scoped.patch` and hashed in
`candidate-files.json`:

* `tests/ui26/routines_guard/linux_disposable_timer.py`
* `tests/ui26/routines_guard/test_linux_disposable_timer_harness.py`

The source copies are under this lane's `.local/backend/`. I0 applies these exact
bytes to its isolated backend candidate, verifying the old harness SHA256 in
`baseline.json` and both candidate SHA256 values. No product, schema, root,
middleware or migration registration changes are requested by attempt4. Existing
product integration remains exactly [attempt3's contract](../repair3/I0-INTEGRATION.md).

## C0 focused Linux command

Run in that backend candidate root with Python/Core dependencies installed,
using the already existing Linux `hermes` user manager and its existing bus
environment. Do not use Python optimization (`-O`); the proof uses assertions.

```sh
python3.11 tests/ui26/routines_guard/linux_disposable_timer.py
```

C0 captures stdout/stderr and the actual process exit without overwriting prior
evidence. No SSH, user-manager creation, account changes or production unit
changes are part of this script/contract. Read-only host metadata inspection and
cross-machine execution belong to C0.

The script creates only UUID-named test units, with `OnActiveSec=1s`,
`OnUnitActiveSec=1h`, `AccuracySec=1ms`, `RandomizedDelaySec=0`. It enables the
timer and retains the original 12-second artifact deadline. It never starts the
service manually or supplies `INVOCATION_ID`. Existing actual native artifact,
Core count=1, provider identity/lower-bound count, result read, disable/read,
Core close/reopen/replay count=1, and re-enable/read assertions remain intact.
The accuracy setting removes an unspecified coalescing window; it does not
guarantee real-time scheduling on an overloaded host.

The printed preserved temporary root contains `unit-files.json`, `commands.json`,
Core DB/blobs and native artifacts. On failure it additionally contains
`failure.json` and **`failure-diagnostics.json` persisted before cleanup**:

* Only the unique timer's actual `systemctl --user show` metadata, including
  `TimersMonotonic`, `AccuracyUSec`, `RandomizedDelayUSec`, last/next trigger.
* Only the unique service's actual status, including `ExecMainCode`,
  `ExecMainStatus`, `Result`, timestamps, `InvocationID`, `TriggeredBy`.
* The journal for exactly those two unit names, up to 100 entries.

Each diagnostic has a five-second timeout. A nonzero exit or command exception is
recorded; remaining diagnostics are attempted and the original proof failure is
re-raised. Cleanup still targets only the created UUID units. Its existing late
`reset-failed` may report “not loaded” after removal; preserve that actual exit
separately from the triggering failure and inspect all cleanup results.

The optional focused harness regression command is:

```sh
python3.11 -m unittest discover -s tests/ui26/routines_guard -p test_linux_disposable_timer_harness.py -v
```

This command uses explicit Linux/command fixtures and no native invocation;
passing it does not establish actual timer execution.

## Acceptance and rollback

Implementation is ready for C0's focused independent `gpt-6-luna high` review.
Actual Linux timer proof and final real candidate acceptance remain unperformed
by this lane. No self-final acceptance or STATE update is made. If Linux still
fails, retain the new metadata before diagnosing a product delta.

Rollback is a scoped revert of these two test paths. Preserve Core databases,
native outputs/invocation receipts and all prior/new evidence. No product data
or historical reports need modification.
