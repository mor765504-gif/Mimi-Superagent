# Installed original-material stream lifecycle — 221

PR436 head 27192daf7939032da8de4846c9dd3f99aee9b97b completed Core 1565/1565 and all other listed required suites successfully, but the public-extract installed-consumer assertion reported 'invalidated fd remains open'; the overall required job was marked CANCELLED. The full private job log contains that real test failure. It is not a green check or infrastructure-only cancellation.

The old test saved an integer descriptor, then expected fstat to fail after invalidation. A deterministic actual installed EOF consumer reproduced the same assertion with the original stream already closed and its handle removed: /dev/null reused the descriptor number. The CI log did not record descriptor identity, so this proves a fixture failure mechanism, not the exact object that reused a number in that CI run.

The test-only repair retains the actual BufferedReader and owned raw FileIO, verifies both open with closefd=True before use, and verifies both closed afterward, fileno rejected, exact handle removed and original_read denied. Release, revoked authority, expiry, generation, processing revoke and EOF paths remain covered. All four installed phases, independent approvals, revision recovery and installed-module provenance remain asserted. Production code is unchanged.

C0 reviewed the narrow patch and applied it byte-for-byte to actual BR02 construction head 27192daf7939032da8de4846c9dd3f99aee9b97b after confirming current main 252d2946af83f1aa754dedd153b522c5fb06e332. Candidate test SHA-256: 3cd33c94db5d5c3d7c8cde405f313a2c67c577f8ece4c8d67696d7fc5de916a8; patch SHA-256: aed0899b736a12c07b90ae3b3902c26927e9ac8df4065dec435f7e8532d63ddb.

C0 actual checks on the existing isolated Mac test interpreter:
- Forced descriptor reuse plus live-original negative: exit 0, all four installed phases, 14.362 seconds. A still-open original stream is rejected.
- Exact failing public-extract test test_exact_payload_source_layout_and_generated_plugin_mapping: exit 0, all four actual installed phases, 15.852 seconds.

The worker's prior RED and intermediate private probe failures are retained outside Git. C0 outputs, temporary payloads and raw CI logs remain private. These checks do not establish Linux CI success for the new head, real customer acceptance, production or full D03 completion. Normal current-head required checks remain mandatory; no blind rerun, workflow/protection/runner changes or bypass was used.
