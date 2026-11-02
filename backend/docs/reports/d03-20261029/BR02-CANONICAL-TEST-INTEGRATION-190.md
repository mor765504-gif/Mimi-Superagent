# BR02 canonical test integration 190

This draft checkpoint removes environment-required skips from the async profile tests. Their default dependencies are the repository's actual engine, authority and C-B modules; explicit snapshot overrides remain supported. All 16 pre-existing test-function ASTs and assertions are unchanged. Six new cleanup cases exercise actual manager locks with local fake engines/context, including post-launch directory/lock replacement, uncertain close, repeated cancellation, retained recovery across GC and exact-instance reconciliation.

The producer is unchanged at SHA-256 c446b97ba1e195cc1c0a7e8fe00400f3f097ce0e5996fa3b6781f2db92d34e18. C0's prior controlled real Linux crash acceptance remains separate.

## Actual integration result

On real branch baseline 427e1cb108b3fec25d56225623f6ecfda37df8ef, with BR01_ENGINE_SNAPSHOT, CB_CORE_SNAPSHOT and BR03_AUTHORITY_SNAPSHOT all absent, C0 ran both canonical test files: **11 failed, 11 passed, zero skipped, exit 1**. These failures reveal that actual main 93623841b9c5988f80bdbe5ed46106603a906b48 does not contain engine.py or takeover.py. The six new cleanup cases pass; the async combinations cannot import their real dependencies.

The worker's temporary stitched-source tree passed 22 tests, and explicit frozen snapshot overrides also passed 22. Neither result is promoted to actual-main acceptance. Six new cases failed on the exact older 1aaf producer and passed on the frozen c446 candidate.

## Next integration step

Original I-B is integrating the frozen BR01 engine and BR03 authority, with canonical tests, into its own actual main-based worktree. The original sources remain read-only and their bytes must not change. After normal dependency PR checks and main integration, BR02 will explicitly reconcile main and rerun the 22 ordinary tests with no snapshot overrides and zero skips before PR436 can proceed. No test assertion, CI workflow or branch protection is weakened to hide the current failure.

This is an uploaded draft checkpoint, not a passing ordinary test suite or a merged/deployed browser service.
