# U22 attempt4 bounded timer harness repair

Implemented test-harness scheduling and failure-diagnostic repair only. Actual
Linux execution, focused independent Luna review and final real candidate
acceptance remain C0-owned and NOT_RUN here.

## Fixed inputs and initial evidence

Lab `6bf7caadd979de2d43b938377b5dec7099d24e1b`, backend
`bd76f9350bdc1cba93ff37e0392522cc20507834`, supplied by C0; not Git-verified.
Environment: macOS 15.3.1 arm64, Python 3.11.16. Full hashes/environment are in
`baseline.json`; candidate test-file hashes are in `candidate-files.json`.

C0's preserved original evidence remains at:

* `~/.control-plane/lanes/ui26/results/private/U22-a3-linux-timer.log`
* `~/.control-plane/lanes/ui26/results/private/U22-a3-linux-failure-details.log`

It shows successful reload/enable/read, active+enabled timer, no native artifact
within 12 seconds, no unique service journal entries, and scoped cleanup. The
script preimage (`linux_disposable_timer.before.py`) had `OnActiveSec=1s` without
explicit accuracy/jitter settings. That configuration did not bound manager
coalescing to the 12-second test window. The actual host's effective accuracy
was not captured, so coalescing is a supported harness hypothesis, not a verified
host root cause. No Mac result is presented as a Linux timing reproduction.

One initial local regression run against the unchanged script exposed missing
accuracy and diagnostics: **exit 1, two failures and one error**, preserved in
`initial-repro.log` / `initial-repro.json`. The fixture clock is exactly 0 then
13 seconds, with no terminal artifact; all command replies are explicit test
fixtures. No INVOCATION_ID is supplied or fabricated.

## Changes and validation

Backend writes are limited to:

* `tests/ui26/routines_guard/linux_disposable_timer.py`: explicit `AccuracySec=1ms`
  and `RandomizedDelaySec=0`; unchanged 12-second deadline and all Core/provider/
  result/reopen assertions; unique timer/service metadata and journal persisted
  before failure cleanup; command failures/timeouts retained; STOP checks at
  enable/artifact/re-enable boundaries. No manual service start.
* `tests/ui26/routines_guard/test_linux_disposable_timer_harness.py`: three focused
  config/failure-path checks. No real systemd or native invocation is executed.

Lab writes are confined to this `tests/features/routines_guard/repair4/` directory.
`backend-scoped.patch` is a standard unified diff generated without Git. The
complete scoped diff was reviewed once: no product delta, removed assertion,
expanded deadline, shared write or additional scheduler.

Actual focused command (from the lane root):

```sh
python3.11 -m unittest discover -s .local/backend/tests/ui26/routines_guard -p test_linux_disposable_timer_harness.py -v
```

Final **exit 0, 3 tests passed**; `harness-final-persisted.log` is the final tested
candidate, including persistence before cleanup and diagnostic timeout handling.
`harness-final.log` is the earlier passing checkpoint before persistence was
strengthened; both are retained. `checks.json` records commands, exits and scope.

Read-only reproducible syntax/hash command:

```sh
python3.11 tests/features/routines_guard/repair4/validate_scope.py
```

It parses/compiles the two candidate files and verifies candidate/preimage hashes
without unit execution or bytecode writes. Product modules/schema, capture
wrapper, existing Core test and original private Linux logs remain byte-identical.
Actual **exit 0**; `local-validation.log` / `local-validation.json` preserve the
result (two syntax/candidate hashes and eight unchanged hashes). No unchanged
38-product-check suite was rerun.

## Integration, remaining gates and rollback

The precise two-file import, focused C0 Linux command, evidence collection and
unchanged I0 product wiring are in [I0-INTEGRATION.md](I0-INTEGRATION.md).
`start_requires` is satisfied by the fixed producer contracts; `integration_requires`
continues to be I0's existing wiring; `acceptance_requires` is independent
`gpt-6-luna high` plus the final real candidate, including actual Linux timer
execution. This report grants no final acceptance.

No Git commands, upload, merge, STATE edit, recursive/native agent, external
network send, SSH, production/account change or credential access was performed.
STOP_REQUESTED was absent at major local steps. The dispatcher/C0 owns the
designated `U22-a4` result publication and subsequent independent review.

Rollback: scoped revert of the two test files; preserve all Core/native data and
old/new evidence. Existing failure reports are not relabeled or overwritten.
