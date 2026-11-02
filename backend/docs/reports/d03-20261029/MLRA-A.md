# D03 MLRA-A — scoped service and resource audit

Original run; deadline 2026-10-29T16:44:45Z. Requested execution: Terra medium priority; observed model, effort and tier: **UNKNOWN**. This report inherits the incomplete MLRA-A source investigation; it does not represent a new live probe or a deployment.

## Evidence and scope

- **OBSERVED — inherited source evidence:** the investigation identifies source baseline `0d51edf` as task-supplied, without verifying its Git identity. In this checkout it resolves to `0d51edf00b04a4eb325f19853d90efbd6fec7a19`, commit time 2026-10-28T15:17:43Z. The original investigation's observation time is **UNKNOWN**; commit time is not the investigation time.
- **OBSERVED — shared host snapshot:** C0's metadata records 2026-10-28T17:34:03Z. Service state and resource figures below are observations at that time, not current live verification.
- **OBSERVED — relevant source drift:** `fd380c685582e9cec85594aa19df72f2e7e929d8` (commit time 2026-10-28T17:07:11Z) has no Git diff from the original baseline in `deploy/systemd`, `core`, `adapters`, or `attendance/moodle`. This comparison does not establish deployed version or cover other paths. Current checkout is at that baseline.
- **UNVERIFIED:** deployed source versions, complete service inventory including inactive units, individual service resource consumption, ownership and actual consumers. Service names or simultaneous activity do not establish dependencies.

## Scoped findings

| Component | Owner / callers and dependencies | Snapshot and resource metric | Disable impact and disposition |
|---|---|---|---|
| Lean Core | **OBSERVED source:** systemd template starts `assisthub_core.server`; server describes a single Store and Unix socket, with database, blob and socket paths, and supports a separate privileged host socket. Hermes MCP bridge and attendance spool drain are documented callers. Operational owner and complete callers **UNKNOWN**. | **OBSERVED snapshot:** Core unit active/running. Per-service CPU, memory and storage **UNKNOWN**; Python and SQLite deployed versions **UNKNOWN**. | **PROPOSED impact:** disabling may interrupt verified source-described paths; actual live impact **UNVERIFIED**. Do not disable before consumer and recovery acceptance. |
| Spool drain / attendance | **OBSERVED source:** drain template declares `After` and `Wants` Core; adapter documentation describes durable spool submission. Actual callers and owner **UNKNOWN**. Moodle source pins Playwright image 1.55.0 and package versions fs-ext 2.1.1, parse5 8.0.1, pg 8.13.1 and playwright 1.55.0; deployed versions **UNKNOWN**. | **OBSERVED snapshot:** drain active/running. Per-service resources and Moodle deployment state **UNKNOWN**. | **PROPOSED impact:** stopping drain may delay spool delivery; persistence, backlog and actual consumers require validation. |
| School gateway | **OBSERVED source:** school template declares `After` and `Requires` Core and starts the Hermes school profile gateway. Owner and live callers **UNKNOWN**. | **OBSERVED snapshot:** school unit active/running; per-service resources **UNKNOWN**. | **PROPOSED impact:** gateway access may be interrupted; real consumers and recovery remain **UNVERIFIED**. |
| Legacy API and PostgreSQL backup | **OBSERVED source:** API template starts the legacy API; backup template declares a PostgreSQL dependency. Actual API consumers, backup owner and deployed versions **UNKNOWN**. | **OBSERVED snapshot:** API and PostgreSQL cluster units active/running; backup timer listed. Timer listing does not prove a successful backup or restore. Per-service resources **UNKNOWN**. | **PROPOSED impact:** disabling API may affect unknown consumers; disabling backup may remove a recovery path. Do not retire either on this evidence. |

**OBSERVED host-wide metrics:** 2 CPUs; memory 7,942 MiB total, 3,149 MiB used, 4,792 MiB available; swap 2,047 MiB total, 859 MiB used; root filesystem 31 GiB total, 27 GiB used, 3.6 GiB available (89% used); load averages 2.20, 2.04, 2.18. These are point-in-time host totals, not attributable savings or per-service measurements.

## Acceptance and rollback

**PROPOSED acceptance for any future scoped change:** identify accountable owner and actual callers; verify installed versions, service dependencies and data paths; measure attributable resource usage over a representative period; exercise each affected real consumer and interface, spool recovery where relevant, backup and restore where relevant, and negative/idempotency behavior; verify the intended outcome and recovery before considering release. Missing facts remain **UNKNOWN** until independently evidenced. This audit does not establish full host acceptance or actual resource savings.

**PROPOSED rollback:** before any separately authorized change, record the exact installed versions, service configuration and enablement state, data and backup recovery points, and a tested restoration procedure; restore the prior service and data state and verify affected consumers. No service was stopped, migrated or deleted in this audit, so no operational rollback was executed.
