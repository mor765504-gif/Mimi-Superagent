# Owned socket generation recovery

2026-11-11. Fixed source repair: `efaacbe48c709e76b8126053d8a85c4a6d601890`. Original hosted required job 130198706609 at `5e98561ae20ae2fd44d895e9bd6bcf1dbea0603a` failed one changed-inode assertion; ten other checks passed. The original hosted log did not capture numeric stat fields, so its exact allocation history remains unknown.

Root replayed the unchanged recovery implementation on actual Linux 6.8.0-31 x86_64, Python 3.12.3, UID 0. In 32/32 close/unlink/rebind trials the filesystem reused dev/ino for a different socket, and recovery deleted that replacement. The old socket descriptor had a different filesystem identity, so descriptor identity cannot generally substitute for pathname generation. Keeping the original pathname inode allocated made all 32 replacement cases distinct.

The source now records and compares mtime_ns and ctime_ns with dev/ino, and repeats those checks after the refused-listener probe. The existing private-root, writer-lock, UID/mode, allowed-path, live-listener and ambiguous-probe checks remain. The changed-inode fixture preserves its original inode while creating the replacement, then asserts the replacement identity survives. New negative cases check missing/changed journal metadata and real metadata change during probing.

Root's exact repaired Linux replay preserved all 96 replacement sockets across three allocation cases, including 32 reused-inode cases. Root also reran the real Core/native transport test pair locally: 15/15 passed. Four new regression cases failed against the preserved original implementation. No production socket or service was modified.

This is a bounded filesystem generation fingerprint. Timestamp collision and a noncooperating same-UID replacement after the last stat but before unlink remain outside the demonstrated guarantee; there is no claim of atomic filesystem compare-and-unlink. Old two-field journals lack this generation evidence and retain an unproven recovery result. Fresh listeners record the new metadata. Code rollback alone does not make either old/new stale journal format authoritative for the other implementation.

Private numeric observations and original failure logs remain in the existing `ci-socket-inode` evidence directory. The latest full hosted suite is still pending; local and isolated Linux results do not change the historical hosted FAIL.
