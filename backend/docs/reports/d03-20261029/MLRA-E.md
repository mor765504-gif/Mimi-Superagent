# D0.3 MLRA-E — data, mirrors and recovery

Original run; deadline 2026-10-29T16:44:45Z. Requested execution: Terra, medium, priority; observed model, effort and tier: **UNKNOWN**. This is an audit, not deployment or host acceptance.

## Evidence and scope

**OBSERVED — source investigation:** The inherited investigation used an isolated archive identified by its brief as `0d51edf00b04a4eb325f19853d90efbd6fec7a19` (commit time 2026-10-28T23:17:43+08:00 / 2026-10-28T15:17:43Z). The archive identity was supplied to that investigation, not independently verified there; its investigation time is **UNKNOWN**. Source commit time is not investigation time. The original result is retained by C0 as `MLRA-E-result.md`.

**OBSERVED — relevant source drift:** At the new local baseline `fd380c685582e9cec85594aa19df72f2e7e929d8` (commit time 2026-10-29T01:07:11+08:00), comparison of the six files cited below against `0d51edf` showed no changes. This is limited to those paths, not a whole-repository or deployed-version comparison.

**OBSERVED — shared host snapshot:** C0 collected metadata at **2026-10-28T17:34:03Z**. It lists `sre-state.timer` activating `sre-state.service` and `assisthub-pg-backup.timer` activating `assisthub-pg-backup.service`; the latter timer's last activation was 2026-10-27T19:20:04Z. Timer activation is not evidence of successful publication, backup, freshness, contents or recovery. Service versions, owners, actual consumers and deployment mapping remain **UNKNOWN**. Names alone do not establish dependencies.

At that instant the host reported 7,942 MiB memory total, 4,792 MiB available, 859 MiB swap used, and root filesystem 27 GiB used of 31 GiB (89%, 3.6 GiB available). These are host-wide point-in-time metrics; resource use attributable to the mirror or backup is **UNKNOWN**, as are actual savings from any change.

## Findings and boundaries

| Area | OBSERVED in original source investigation | UNVERIFIED live facts and disable impact |
| --- | --- | --- |
| Mirror and classification | `sre/state/publish.py` describes configuration/deployment information, Hermes sessions, memories/persona state, metrics and drift; known server-key values are sanitized and guard hits reject writes. `sre/README.md` describes the mirror. | Owner, callers, deployed version, destination, access rights, actual content and complete personal-data sanitization are **UNKNOWN**. Disabling publication could interrupt consumers or observability; actual consumers and impact are **UNKNOWN**. The timer name alone does not prove it runs this source. |
| Retention | `docs/architecture/CAPABILITY_COVERAGE.md` lists AH-095 Retention. The investigated scope did not establish unified retention or deletion propagation across database, blobs, chat mirror and Git history. Business TTL is not deletion evidence. | Actual policy, copies, history and deletion execution are **UNKNOWN**. Disabling any retention mechanism has **UNKNOWN** impact. |
| Backup and recovery | `core/assisthub_core/backup.py` uses SQLite backup and a referenced-blob manifest; restore checks database integrity, row counts and blob hashes, rejects an existing target and publishes an isolation marker. `docs/architecture/contracts/memory-recovery.md` requires trusted-host reconciliation, handoff and activation and records a B14 final-path marker/cleanup consumer gap. `docs/architecture/LEAN_CORE.md` requires consistent backup and blob manifest. | Owner, callers, backup service implementation and version, backup location, encryption, freshness, restore drills and live dependencies are **UNKNOWN**. The PostgreSQL timer cannot be equated to the SQLite backup implementation. Disabling backup may remove a recovery path; the actual impact and coverage are **UNKNOWN**. Successful byte restore alone does not authorize Memory activation. |

Git rollback cannot undo new tasks, sends or receipts. Neither the source design nor the snapshot proves offsite encryption or a successful recovery exercise.

## Proposed follow-up and acceptance

**PROPOSED:** C0 may obtain controlled, non-secret evidence for each data class: accountable owner, source, storage and mirror locations, access scope, retention and deletion propagation; map actual callers and dependencies using evidence beyond unit names. Establish measured component resource usage before assessing any change. Verify backup provenance, recency, database and referenced blob completeness, and a controlled isolated restore including rejection of overwrite, isolation marker, B14 final-path handling, reconciliation, handoff, activation and failure/cleanup responsibilities. Record exact environment, version and time. No stop, migration or deletion is authorized by this audit.

**Acceptance: NOT RUN.** Each data class needs evidenced ownership, locations, access, retention and deletion propagation; recovery needs the controlled checks above and a verified trusted activation chain. Missing facts remain **UNKNOWN** and prevent acceptance of the affected node. This report makes no full-host acceptance or resource-savings claim.

**Rollback:** No operational changes were made. Any later recovery should use a new target, preserve original data and published isolation markers, and avoid blind retries or recursive cleanup of residual markers. Restore business state and external effects separately; Git revert alone is insufficient. Any future operational change requires its own reviewed rollback and authorization.
