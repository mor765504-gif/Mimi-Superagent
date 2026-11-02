# D0.3 MLRA-C — OpenBiliClaw audit

**Scope:** inherited source investigation and C0's shared, one-time host metadata snapshot. Audit only; no production change, deployment, migration, stop, deletion or recovery exercise. Original run deadline: 2026-10-29T16:44:45Z. The prior investigation requested Terra, medium, priority; this report repair requested Terra, xhigh, default. Observed model/effort/tier: **UNKNOWN**.

## Evidence and time boundaries

- **OBSERVED — source:** inherited investigation used the user-specified isolated `origin/main` archive at `0d51edf00b04a4eb325f19853d90efbd6fec7a19`, commit time `2026-10-28T23:17:43+08:00` (`2026-10-28T15:17:43Z`). The investigation's actual observation time is **UNKNOWN**; commit time is not an investigation or deployment time. The original report did not independently verify its archive identity.
- **OBSERVED — relevant drift:** current source baseline `fd380c685582e9cec85594aa19df72f2e7e929d8`; comparison of the source paths identified below found no changes between these commits. This is path-scoped, not a whole-repository or production equivalence claim.
- **OBSERVED — host snapshot:** C0's supplied metadata is timestamped `2026-10-28T17:34:03Z`, separately from the source commit and investigation. It reports `openbiliclaw.service` loaded, active and running, with a description identifying an OpenBiliClaw backend under the hermes user. This is a point-in-time systemd observation, not proof of health, desired state, version, or current state after that time.
- **Evidence identifiers:** C0's original investigation is `briefs/d03-20261029/MLRA-C-result.md`; the shared host snapshot is retained separately by C0 in the existing control-plane workspace. The independent review is `briefs/d03-20261029/recovery-next-MLRA-C-result.md`. These identify retained local source artifacts; this report includes only the scoped observations above and below, not the raw snapshot. Their presence is not a new host observation or independent verification of archive identity.

## Findings

- **OBSERVED — source interfaces:** the inherited search found no explicit `OpenBiliClaw` declaration in the original archive. `deploy/mimi-bili/bili_job.py` describes a scheduled keyword rotation and host-provided `bili_round.py` invocation; automatic commenting is retired. `adapters/ai_daily/ui26_feed.py` optionally selects a Bilibili artifact reader when host-provided inputs exist; `deploy/mimi-bili/ui26_feed.py` reads local artifacts with a constrained root for cited summaries. `adapters/ui26_connections.py` separates account binding, installed operations and lifecycle control. `deploy/mimi_cli/capabilities.py` does not establish an accepted desired-config pack-to-capability mapping and requires coverage evidence and lifecycle ports for full recovery.
- **UNVERIFIED — owner and desired state:** accountable human or team owner, desired enablement and its authority are **UNKNOWN**. The service description's operating user does not establish ownership.
- **UNVERIFIED — callers and dependencies:** actual entrypoint, startup command, installed version, service configuration, callers, data paths, upstream/downstream consumers, authorization and backup ownership are **UNKNOWN**. A timer with a similar name appears in the snapshot, but its relationship to this service is **UNKNOWN**. Neither similar names nor the Bilibili source interfaces prove a runtime connection.
- **OBSERVED — resource context:** snapshot host totals: 2 logical CPUs, 7,942 MiB memory, 3,149 MiB used, 859 MiB swap used, and root filesystem 89% used. A process bearing the OpenBiliClaw name was listed at RSS 173,816 KiB and 0.2% CPU at snapshot time. Its relationship to the systemd unit and complete service resource usage are **UNKNOWN**; these values are neither sustained usage nor measured savings.
- **UNVERIFIED — disable impact:** interruption to discovery, scheduled work, consumers, data freshness, or recovery cannot be quantified without establishing actual call and data flows. No disable action was performed and no savings are claimed.

## Proposed follow-up and acceptance

**PROPOSED:** C0 may obtain dated, sanitized evidence of the unit configuration and process identity, installed version, desired-state authority, owner, caller and consumer flows, data and backup boundaries, and representative resource measurements. Confirm actual links to Bilibili interfaces and any timer individually; do not infer them from names. Establish each consumer's behavior when unavailable before deciding whether any change is appropriate.

**UNVERIFIED acceptance:** require attributable desired state and owner; dated service, process and version evidence; traceable callers, dependencies, consumer inputs, authorization and disable impact; measured workload and resource baseline; and evidence of recovery coverage, writer isolation, read-only verification and explicit reactivation conditions. No recovery exercise or full host acceptance was performed.

### Disable and reenable lifecycle acceptance

These are proposed assertions for a separately authorized, C0-led host exercise after identifying the real unit, associated processes, activation sources and consumers, and defining the observation window and recovery procedure. All are **NOT_RUN**: this audit did not stop, disable, restart or reenable any service or timer.

1. **No remaining processes — NOT_RUN:** after disable and stop, verify the identified unit's process group and independently identified associated processes contain no remaining service processes; record the identity method and observation time.
2. **No repeated timer restart — NOT_RUN:** identify the actual timer and other activation sources first; observe across an agreed window covering relevant scheduled trigger opportunities and verify that the disabled service is not repeatedly restarted. A similarly named timer alone does not establish a relationship.
3. **Consumer impact — NOT_RUN:** trace each identified dependent consumer and its inputs, then observe and record its behavior and data freshness while the service is unavailable, including any errors or fallback. Unknown consumers prevent a complete impact conclusion.
4. **Reenable recovery — NOT_RUN:** restore the captured authorized configuration and desired state, reenable the identified activation path, and verify service and scheduled operation plus each affected consumer's recovery against the agreed baseline; record read-only checks, data continuity and any unresolved effects.

The next dependency is C0's dated evidence of actual service/process identity, desired-state authority, activation sources and consumer flows, followed by an explicitly authorized exercise and recovery plan. No lifecycle assertion or full MLRA-C acceptance is implied by this report repair.

**Rollback:** no changes were made, so no rollback is required for this audit. **PROPOSED:** before any separately authorized implementation, capture the original configuration, version, state and backup, then define and validate a sequence to stop writes, restore data, verify read-only and reactivate. Evidence is insufficient for executable rollback commands.
