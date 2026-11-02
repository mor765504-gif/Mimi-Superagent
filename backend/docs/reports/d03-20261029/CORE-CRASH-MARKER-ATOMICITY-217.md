# Core crash-test marker atomicity

Required CI at PR436 head 272816ecce86acda7befed0f448d334bd2a73537 reported one Core error: the polling parent saw completed.json after creation but before JSON serialization had finished. The real transaction was already committed and independently read back; the failure was the test's handoff-file publication.

Both handoff and completed markers now serialize to a same-directory temporary file, flush and fsync, then publish with os.replace. Existing real COMMIT/readback, paused callee, exact PID/alive, no caller-return marker, owned SIGKILL, restart, digest and zero-selector-replay assertions remain. Revision and digest-format checks are stronger. No production code, workflow, timeout or protection changed.

C0 integrated the exact test-only patch after fresh actual-main reconciliation at 252d2946af83f1aa754dedd153b522c5fb06e332. Both affected real process/crash tests passed, exit 0 (5.45 seconds). A deterministic pause during serialization proved that the published marker remains absent until the complete JSON is atomically visible. The old empty-read failure is retained.

Normal checks must run against this new PR head before merge. This is a test synchronization repair, not full Core/customer/browser/production acceptance.
