# D0.3 MLRA — architecture and reversible slimming route

Run `d03-01a18354-8d49-7063-bea7-c282abf4b23d`; original deadline `2026-10-29T16:44:45Z`. This synthesis reuses six finalized reports and the one shared snapshot; it performs no new source discovery or live collection. Requested execution setting: Terra xhigh, default, Fast off; actual model, effort and service tier **UNKNOWN**. This document is a local candidate, not a deployment, migration, resource saving, or full-product acceptance.

## Evidence and boundaries

The reports cite an inherited source archive identified as `0d51edf00b04a4eb325f19853d90efbd6fec7a19`; the original archive identity and investigation time were not independently established. Their scoped comparisons to `fd380c685582e9cec85594aa19df72f2e7e929d8` do not establish whole-repository or deployed-version equivalence. The shared host metadata is a separate point observation at `2026-10-28T17:34:03Z`. It reported 2 CPUs, 4,792 MiB available memory, 859 MiB swap used and 3.6 GiB root free (89% used). None attributes resources or savings to a service; swap occupancy alone does not establish pressure. Current live state, exact deployed versions, owners and actual caller inventories remain **UNKNOWN**. [A, B, C, D, E, F]

### Business and Hermes boundary map

The diagram is the **source-described** architecture and snapshot inventory, not a verified live call graph. Solid arrows denote relationships described in the inherited reports; dotted arrows denote interfaces or relationships that require individual live verification. Brackets identify evidence sources below.

```mermaid
flowchart LR
    Ingress[Business ingress and identity] --> Profile[Hermes gateway: identity to session profile B]
    Profile --> Session[Hermes session and context B]
    School[School gateway template A] -->|Requires / After| Core[Lean Core: Store and Unix socket A]
    Session -. provider registration and binding unknown .-> Memory[Mimi memory provider B]
    Memory -->|source-described capability/v1 and private socket| Core
    Session -. actual tool invocation unknown .-> MCP[Named tools / MCP bridge B]
    MCP -. live binding unknown .-> Core
    Attendance[Attendance adapter: durable spool A] --> Drain[Spool drain template A]
    Drain -->|Wants / After; spool-to-Core described| Core
    Tav[Context / tavern registration B] -. assembly and use unknown .-> Session
    Bili[Bilibili jobs and optional artifact readers C] -. connection unknown .-> OBC[OpenBiliClaw unit in snapshot C]
    API[Legacy API A] -. consumers unknown .-> Business[Business consumers]
    Mirror[State publication source E] -. timer-to-code binding unknown .-> Data[Sessions, memory, state and metrics]
    Backup[SQLite backup and blob manifest source E] -. live implementation unknown .-> Data
    PG[PostgreSQL backup timer A/E] -. coverage and result unknown .-> Data
    CI[Linux CI workflows D] -. live runner mapping unknown .-> Runner[Runner in snapshot D]
```

`After`/`Wants` express unit ordering and desire, not a proven request flow; `Requires` is a source unit dependency, not proof of deployed wiring. Snapshot statuses do not establish health or dependencies. OpenBiliClaw's similarly named timer and process are not proven to belong to its unit; neither Bilibili source nor a service name establishes a connection. The PostgreSQL timer is not the Core SQLite backup implementation. Context assembly order, actual identity enforcement, tool schemas, callers, deployed memory provider, and operational owners are unknown. [A–E]

## Ranked route

Ranking is by reversibility and potential isolation of a change, not quantified savings. None is approved for execution by this report. Re-rank only when the specific consumer, version and attributable measurements are known. Common preparation: record the exact installed version, owner, configuration, data boundary, baseline behavior and a reversible recovery point for the affected candidate. Unrelated unknowns do not block an independent candidate.

| Rank | Proposal and reason | Evidence and decisive unknowns | Decision / rollback boundary |
| --- | --- | --- | --- |
| 1 | Evaluate optional OpenBiliClaw / Bilibili lifecycle and optional artifact readers first: potentially bounded consumer surface. | Source has optional readers; snapshot lists a unit. Unit-to-process/timer/source, owner, desired state, callers and resource attribution are unknown. [C, F] | Only consider scoped disable after mapping actual consumers and testing their unavailable/recovered behavior. Preserve configuration, data and backup; restore previous state and recheck each consumer. No assumed savings. |
| 2 | Evaluate moving Linux CI workload off the shared host once an equivalent target is proven. | Source labels and job dependencies are described; target capacity, live routing, required checks and hosted quota are unknown. Historical PR success is not current target acceptance. [D, F] | Keep existing runner until real PR checks pass at the fixed candidate. The documented `CI_RUNNER_MODE` fallback is conditional on actual quota and routing; restore prior routing and retrigger as appropriate. No runner removal is authorized here. |
| 3 | Reduce unnecessary mirror or scheduled publication only after classifying its actual consumers and data. | Source describes a state publisher and snapshot a timer; their live binding, retention, downstream consumers and attributable cost are unknown. [E, F] | Preserve data and prior scheduling/configuration; verify each consumer's freshness and recovery before and after any scoped change. Do not treat TTL as deletion or assume a mirror is disposable. |
| 4 | Consolidate redundant business or legacy paths only after mapping real callers and establishing an equivalent route. | Source describes Core, spool, school gateway and legacy API; snapshot status is not call evidence. [A, B, F] | Keep compatibility paths and data until each actual consumer passes migration and rollback. Avoid disabling Core, drain, gateway, legacy API or backup based on this snapshot. |
| 5 | Tune Hermes context, memory or tools only against a measured consumer need; retain the session, identity and authorization boundary. | Source describes profile, identity patches, memory provider and MCP gates; live patching, assembly and bindings are unknown. [B] | Fix one interface at a time with version-specific restore and real consumer checks. No Hermes rewrite or removal is implied. |

Resource priority cannot be inferred from rank. The snapshot is insufficient to choose a service by CPU, memory or disk savings. A future C0-coordinated, authorized representative observation could measure per-service/cgroup CPU, memory and I/O, filesystem/inodes and scheduled/peak windows, recording missing metrics as UNKNOWN. This synthesis does not perform that collection. [F]

## Per-consumer acceptance and recovery

The following are proposed future assertions, **NOT RUN** for this synthesis. For each affected consumer, pin the candidate, deployed counterpart, owner, test environment and timestamps; capture baseline and post-change behavior, negative cases, recovery evidence and command outcomes. Passing one row does not accept another or establish whole-product acceptance. Use real consumers for final combination acceptance; fixtures support development only.

| Consumer / boundary | Acceptance on a separately scoped change | Reversible recovery and verification |
| --- | --- | --- |
| Hermes ingress and school sessions | Trace each real ingress through identity, profile and session; missing/incorrect identity and authorization are rejected, valid session works, and context ordering and errors are observable. | Restore pinned gateway/patch configuration and enablement; verify valid and rejected real session paths. [A, B] |
| Memory and tool consumers | Verify provider registration, socket binding, scope/revision, prompt/context behavior, tool visibility, authorization, schema and error propagation with each actual consumer. Exercise unavailable and recovery paths. | Restore previous provider/tool configuration and version; verify scope and consumer recovery. A restored database alone does not activate memory. [B, E] |
| Attendance / spool | Verify actual submission, durable backlog and drain-to-Core behavior, interruption, replay/idempotency and recovery for each real adopter. | Restore prior drain/adapter state without discarding backlog; reconcile and verify delivered outcomes. [A] |
| Legacy API and other business callers | Identify each caller and endpoint; compare its valid and negative behavior on the replacement and confirm no caller is left behind. | Restore prior route and version, preserve compatibility and data, and verify each caller. [A, F] |
| Bilibili / optional module | Identify service, timer, data and each actual consumer independently; verify expected availability, freshness and unavailable behavior, then restart and check recovery. | Preserve version/configuration and data; stop writes where applicable, restore to a controlled target, verify read-only and reactivate deliberately. No executable host rollback is established. [C] |
| Linux CI jobs | On a fixed candidate and authorized target, prove exact required and Linux engineering checks, installed-student five checks and public-extract ten checks, permitted skips, target identity and dependencies; confirm Mac workflows unaffected. | Retain old runner and routing; restore prior routing and retrigger subject to verified capacity/quota. Preserve required check names and gates. [D] |
| Mirror, backup and recovery consumers | Identify data classes, locations, owner, access, retention, deletion propagation and consumers. Verify backup provenance, freshness, DB and blobs; isolated restore must reject overwrite, maintain isolation marker, address B14 final-path/cleanup gap and prove reconciliation, handoff and activation. | Preserve originals and markers, restore to a new target, verify before reactivation; reconcile business effects separately. Git revert cannot undo tasks, sends or receipts. [E] |
| Resource decision | Measure attributable before/after metrics across agreed representative windows and workloads; report unavailable measurements and any regression. | Restore exact prior configuration and compare same consumers and workload; no claimed percentage without measurements. [F] |

## Next dependency and references

The next dependency for this report is a read-only review against the six finalized reports, followed by C0 disposition in the existing run. For any later implementation, the next dependency is specific to the chosen row: identify its real owner, deployed version, callers and baseline, and establish a reversible acceptance plan. Cross-machine evidence collection and any production change remain with C0 under their own authorized scope. This document alone does not authorize them.

Finalized reports, copied from their respective worktrees into this bundle:

- [A — scoped service and resource audit](MLRA-A.md)
- [B — Hermes / Mimi interface audit](MLRA-B.md)
- [C — OpenBiliClaw audit](MLRA-C.md)
- [D — Linux CI runner migration audit](MLRA-D.md)
- [E — data, mirrors and recovery](MLRA-E.md)
- [F — VPS resource baseline audit](MLRA-F.md)
