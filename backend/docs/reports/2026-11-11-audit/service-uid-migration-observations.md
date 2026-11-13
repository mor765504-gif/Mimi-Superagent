# Service-UID database migration and old-consumer trial

Observed 2026-11-10T23:58:19.466284+00:00. Fixed private code candidate `cf8ed2d367c691eb0bd995050936c7554c3de24b` contains 2,714 verified files. Its export archive SHA256 is `57136513438bdfb69bfb05cdb918dba5b524d3bff55b9ad260af124337275c60`; the independent source-bound file manifest is `d41c0ce59c3732114eacfa17e14ccd7efff299a9b9c0ec0f7dda0b5ce683a2b7`. The candidate remains SEALED_UNAPPROVED and this trial does not approve public publication or production activation.

Root obtained a consistent online SQLite backup of actual schema18 and copied all 48 referenced blobs, verifying their content hashes. This input is explicitly an online staging snapshot, not the final quiescent rollback backup. Live services remained active. Private database, blobs, configuration and raw observations stayed on the target host.

The trial ran as service UID994 with Python 3.12.14 inside a separate Linux network namespace. It preserved the actual School configuration structure, including Moodle, while remapping paths to the owned isolated tree, using a temporary turn key, empty usage spool and no provider credentials. Memory adoption applied only to that isolated copy. The actual School build/start/broker/shutdown path executed. Main startup usage replay and real Moodle/WeCom sends were NOT_RUN.

| Assertion | Observed result |
|---|---|
| Schema18→42 preserves original table/column/row digests | PASS |
| Integrity and foreign keys | `ok`, zero FK errors |
| Actual installed old18 reader against input18 | PASS |
| Same old18 reader against migrated42 | FAIL with SchemaError; preserved compatibility result |
| Actual old18 socket client against new42 | ping returns42; MCP tools/list PASS |
| Source/artifact binding | Full file set and per-file hashes verified before import |

An earlier attempt under a world-writable temporary ancestor was rejected by the existing TrustedScenarioCommand ancestry check. Its original UNVERIFIED result is preserved. Root placed a fresh owned candidate/input under a trusted ancestor and reran the same assertions. No production trust check was disabled.

Post-trial readback still observed live Core schema18, unchanged Core/gateway process identities and both services active/running. No production Memory continuity file was created. This is isolated migration/runtime/protocol evidence, not deployed-version proof.

The old direct database reader's rejection means switching only the code pointer back to old18 is not an established rollback. Cutover still needs final quiescence and complete backup, current ingress/UNKNOWN reconciliation, actual enabled-consumer verification, explicit production Memory adoption, final paired source checks and post-deployment user paths. Once new writes occur, recovery must retain them; restoring an older snapshot without reconciling the difference is not covered.

The source snapshot is fixed at cf8. Later calendar/ops/export-tool changes and ongoing group/intent repairs are separate candidates. This observation may be inherited only after checking the affected dependency boundary; it is not a blanket pass for later source.
