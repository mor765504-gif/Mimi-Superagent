# D03 first-import UI integration — 413

The finance material panel now imports a verified current-session attachment through explicit read approval, separate processing approval and an explicit commit. The owner-bound pending intent survives a lost response; read-only status recovery does not prepare, parse or commit automatically. A completed receipt clears only after a generation-fenced material refresh confirms its document and revision. Foreign profiles, retired watches and late responses cannot alter the current selection. Existing meeting audio streaming and explicit reacquisition remain present.

The code baseline is `b6047c4f2d35c05f98105b0c1aee3a3c8fd7127e`, built on UI main `3093961b9e371f89feee8f9e34ddfbd9a719268b`. Ten source/test paths exactly match independently reviewed candidate 377; the five product files also match C0's frozen 397 controlled-browser UI. The original integration branch and unrelated untracked work were preserved. This report is a later documentation commit, not a change to the tested code baseline.

## Actual worktree verification

From the UI repository, C0 ran the following against the code above, using the existing Python runtime, isolated temporary directories and no dependency installation:

- `node --test tests/features/enterprise_finance/browser/test_upload_import.mjs tests/features/enterprise_finance/browser/test_upload_reauth.mjs tests/features/enterprise_finance/browser/test_import_refresh.mjs tests/import_scope.test.mjs tests/features/enterprise_finance/browser/test_answers.mjs tests/features/enterprise_finance/browser/test_materials.mjs tests/enterprise_mount.test.mjs tests/features/enterprise_meetings/browser/audio_binding.test.mjs tests/features/enterprise_meetings/browser/audio_producer.test.mjs tests/features/enterprise_meetings/browser/audio_reacquire.test.mjs`: **87 PASS, 0 skip, exit 0**.
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -B -m unittest discover -s tests/features/enterprise_finance/server -p 'test_import_bridge.py' -v`: **3 PASS, exit 0**.
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -B -m unittest discover -s tests/features/enterprise_meetings/server -p 'test_audio_*.py' -v`: **5 PASS, exit 0**. The bounded virtual audio test read 20,971,539 bytes in 81 ranges, maximum chunk 262,144 bytes.

These portable tests use fixture hosts and generated identities. They establish UI/adapter behavior, not a deployed native authorization source.

## Controlled consumer evidence and remaining work

C0's current 397 backend (finance 376 plus current-read fix 390) and matching UI passed positive, scope, invalid-input, revoke and late-response HTTP/Chrome scenarios. Recovery separately passed in 406 after a driver-only fix for an observed status-control transition race. Recovery kept one import receipt across two **in-process** Core/Store reopen operations; prepare and parse were each executed once. Answer, citation, bounded original-PDF view and export were read back using the public IBM FY2025 annual report. Source and page metadata retained their `unverified` label. The PDF, raw runtime logs and databases are not committed.

The failed lost-response driver runs remain failures in their historical evidence. These separate successful runs are not a single all-green suite, and in-process reopen is not SIGKILL recovery.

The deployable authenticated UI-action/native-event/Core-signing binding is **not yet implemented** by this UI patch. Worker 392 identified a missing native action writer/readback and App-to-Core action contract; 412 is implementing it. Core first-import hard-SIGKILL acceptance is separately in progress as 407, and finite installed finance closure as 409. The matching financial backend remains a private candidate pending integration. Missing trusted host support continues to deny import; this PR does not claim customer/native deployment, whole D03 acceptance or production acceptance.

Doubao App comparison is **USER_DEFERRED / NOT_RUN** by the user's explicit instruction. Other original 36-line work, original run/T0/cumulative history and the user's no-deadline continuation remain active.

## Authenticated admission delta — C0 430

The next code baseline is `2daa46cd23b6e320b09de8ad3e5478cc24ad114c`, a three-file delta after the original UI code/report above. Normal `HostFinance` now requires an explicitly composed host action admitter for the two approval POSTs, validates authenticated identity and request ID, rechecks the selector, and forwards the signed envelope to Core without returning it to the browser. Browser request schemas still accept only `request_id`. Missing admission support denies these approvals; ordinary finance, recovery/status, original viewing and audio retain their existing paths.

C0 reviewed the two product-file changes and ran the actual worktree finance server discovery: **68 PASS, exit 0**, including the 14 new authenticated-admission contract checks. Audio server regression: **5 PASS, exit 0**. Browser JavaScript is unchanged from `b6047c4f2d35c05f98105b0c1aee3a3c8fd7127e`, whose 87 tests above remain the fixed evidence for that code. The new tests use a labelled synthetic admitter/Core endpoint; they do not establish native action provenance.

The earlier 397/406 controlled-browser successes and 414/416 Mac/Linux hard-Core-SIGKILL evidence apply to the earlier 376/390 backend and matching pre-admission UI. They are not relabelled as successful runs of this new App admission path. Backend 419 has since produced the typed native SessionDB/Core signing implementation, including the native session-deletion fix; C0 has combined it with this UI in frozen candidate 435. The actual signed App/native-store/Core/HTTP/Chrome combination is assigned to 436 and remains pending independent execution. This PR remains Draft while that integration proceeds. No customer or production acceptance is claimed.

## Verified denial-mapping integration — 466

UI code `52e1224351fdeb05c385826235b885238bc4b852` adds the narrow admission exception mapping: native `SERVICE_REJECTED` becomes HTTP403, `BAD_REQUEST` becomes400, and unavailable/unknown errors remain503. Error bodies remain opaque and signed envelopes are not exposed. C0's actual original UI worktree passed **71 finance-server tests, exit0**.

C0's matching repaired 450 composition plus 448 fixture then ran all six HTTP/Chrome cases sequentially; every case exited0, including actual revoked processing403 and recovery through two in-process reopen operations. The runner's aggregate is still INCOMPLETE/exit1 by protocol, and full RC/production is not asserted. Earlier 443 failures and the 452 read-click timeout remain recorded; they are not overwritten. The backend combination is a separate feature branch on main274fac, code4aed0b4f, and still needs its normal PR/required checks. Browser JavaScript and audio code are unchanged. This report is a later documentation commit; the code baselines above remain fixed.
