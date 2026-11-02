# D0.3 MLRA-B — Hermes / Mimi interface audit

**Scope:** inherited partial read-only source investigation, with a comparison to C0's shared host metadata. Original run deadline: 2026-10-29T16:44:45Z. Earlier report-writing request: Terra medium/priority; this continuation was requested as Terra xhigh/default. Observed runtime model and tier: UNKNOWN. This is not deployment or host acceptance.

## Evidence and time boundaries

- **Evidence identifiers:** original source report `MLRA-B-result.md` and independent review `recovery-next-MLRA-B-result.md`; C0 also retained a restricted shared snapshot and fixed source copy in the original run. Raw host metadata is not included in this bundle.
- **OBSERVED — source identity:** the original investigation identified its isolated archive as `origin/main 0d51edf`, without independently verifying that archive. Local Git resolves that prefix to `0d51edf00b04a4eb325f19853d90efbd6fec7a19`, commit time 2026-10-28T23:17:43+08:00 (2026-10-28T15:17:43Z). Archive creation and original investigation observation times: **UNKNOWN**; commit time is not either of those times.
- **OBSERVED — shared snapshot:** C0's metadata is timestamped **2026-10-28T17:34:03Z**. This is a separate, later host observation, not the source timestamp. It lists the Hermes gateway, isolated school gateway, and Core units as loaded and active/running at that moment. Unit names and status alone establish neither binding nor caller/dependency relationships, installed versions, health, or current state.
- **OBSERVED — relevant drift:** read-only Git comparison from `0d51edf` to the supplied new baseline `fd380c685` found no changes in the investigated session and identity patches, memory and tavern plugin directories, Core MCP server, or Core README. The examined NEXT change adds D0.3 control guidance; it does not establish an interface or runtime change. This comparison does not verify the archive or deployment identity.
- **OBSERVED — host resources:** snapshot reports 2 CPUs, load averages 2.20/2.04/2.18, 7942 MiB total and 4792 MiB available memory, 2047 MiB swap with 859 MiB used, and root filesystem 89% used. These are host-wide point observations; attribution to any interface or service and actual savings are **UNKNOWN**.

## Inherited findings

Source paths below refer to the original archive; they describe source evidence, not verified live behavior. Operational owners and actual callers for all rows are **UNKNOWN**.

| Area | OBSERVED in source | UNVERIFIED: dependencies, callers and impact of disabling |
|---|---|---|
| Gateway/session | `deploy/hermes/patch_hermes_session_profile.py:16` obtains a runtime profile from ingress identity and raises when identity or profile is missing; its target is external Hermes `gateway/run.py`. | Installed Hermes version, patch application, ingress callers and live failure paths are UNKNOWN. Disabling impact is UNKNOWN; a source-level identity/profile failure must not be extrapolated to the host. |
| Gateway control | `deploy/hermes/patch_hermes_student_identity.py:148` contains gateway conditions, session handling and a `pre_command` hook, with upstream constraints and rollback logic. | Complete entry paths, enforcement, ownership and live enablement are UNKNOWN. Disable impact and a working host rollback are UNKNOWN. |
| Memory | `deploy/hermes/plugins/mimi_memory/README.md:3` describes a Hermes `MemoryProvider` bridge to Core `capability/v1`, private Unix socket, scope and revision; `deploy/hermes/plugins/mimi_memory/__init__.py:1` provides registration. README records a 2,000-character prompt budget and prompt-cache patch dependency. | Actual provider registration, socket binding, Core caller path, payload, recovery and version are UNKNOWN. Disable impact is UNKNOWN. README describes intended architecture, not an observed live dependency. |
| Tools | `core/README.md:26` describes a named-tool registry and MCP bridge; `core/assisthub_core/tools/mcp_server.py:334` gates Moodle tool visibility on dispatcher capability. | Actual exposed tools, callers, schemas, authorization, error propagation and disable impact are UNKNOWN. |
| Context | `docs/program/NEXT.md:49` distinguishes plugin implementations from host enablement and actual request evidence; `deploy/hermes/plugins/mimi_tavern/__init__.py:15` contains a registration entry. | Assembly order, session boundaries, tool-result injection, active consumers and disable impact are UNKNOWN. |

## Source-level usage and interface map

**OBSERVED — source interfaces, not a deployed usage map.** The named source files below were compared byte-for-byte against the original source copy for this analysis. Arrows describe code paths or declared interfaces conditional on installation/configuration, not observed requests. Operational owners, deployed versions, bindings, real callers and disable effects remain **UNKNOWN** for every arrow.

```mermaid
flowchart LR
    U[Ingress source and event] -->|identity_of; runtime profile| G[Hermes gateway / session ContextVars]
    G -->|session and request messages| T[mimi_tavern ContextEngine]
    T -->|compiled messages or original request on failure| A[Hermes agent request]
    A -->|memory tool / prompt hooks| M[mimi_memory provider]
    M -->|bound owner and scope; capability/v1 Unix socket| C[Core service and store]
    A -->|MCP tools/list and tools/call| MCP[Core MCP stdio bridge]
    MCP -->|Core tool socket operation| C
    G -->|school student pre_command, when admitted| S[school ingress callback / broker]
    S -->|bound terminal outcome and receipt| G
    C -->|memory snapshot, revision and write receipt| M
    M -->|refreshed prompt / tool result| A
    A -->|tool messages from current turn| T
```

- [Session profile patch](../../../deploy/hermes/patch_hermes_session_profile.py) consumes ingress `identity_of(context.source)` and requires a runtime profile before setting session variables. [Student patch](../../../deploy/hermes/patch_hermes_student_identity.py) routes the specific student command through a unique audited `school_ingress` callback, checks canonical school identity and event binding, and isolates the session context. This is a source-defined conditional route, not proof that every gateway request takes it or that the patch is installed.
- [Tavern registration](../../../deploy/hermes/plugins/mimi_tavern/__init__.py) selects a Hermes ContextEngine; [engine](../../../deploy/hermes/plugins/mimi_tavern/engine.py) inherits compression, loads the HOME persona bundle, carries side state across compression, and returns the original request if persona selection fails. [runtime](../../../deploy/hermes/plugins/mimi_tavern/runtime.py) selects card/lore entries using request text and tool results after the last user message, compiles within budget, and persists completed-turn state. Tool-result classification here is a context heuristic, not an authoritative effect receipt.
- [Memory contract](../../../deploy/hermes/plugins/mimi_memory/README.md) documents recall/remember/forget through a host-bound `CoreContextPort`: local identity and scope grants constrain selection, while Core independently enforces its grants and owner/scope envelope. Host configuration supplies binding and transport; model arguments do not grant ownership. Initial and per-turn snapshot refresh assemble a prompt of at most 2,000 characters; this is not the whole context window.
- [MCP bridge](../../../core/assisthub_core/tools/mcp_server.py) exposes registered schemas over stdio, forwards calls to Core's socket `tool` operation, and returns unavailable/error as `isError`; Moodle discovery is conditional on capability. [Core README](../../../core/README.md) describes the single writer and durable ingest/receipts. Named-tool results and memory-provider receipts are distinct contracts; neither demonstrates that a real external effect was delivered.

## Identity, receipt and restore boundaries

| Boundary | Source-defined contract and failure behavior | Restoration / proof still needed |
|---|---|---|
| Ingress and session | Profile patch rejects missing canonical identity/profile. Student terminal checks the identity, event and operation binding; queued means accepted for queue, not completed. These constraints are specific to the cited code paths. | Identify each deployed ingress, profile and authority, session-key mapping and its owner; verify isolation, revocation and restart using the actual paired versions. Source patch rollback is not a tested host restore. |
| Student terminal receipt | Patch validates the broker receipt against operation/arguments and state; completion requires a receipt. Partial, unknown, failed or unavailable maps to unknown, even when `applied` is false; callback exception/cancellation cannot prove no effect. It freezes the original claim and blocks new effects in that session rather than automatic retry. | Identify durable authority and reconciliation path across process restart; the in-memory unknown-session set alone does not prove restart persistence. Verify no duplicate effect with a real authorized consumer before any future cutover. |
| Memory receipt and replay | Binding and Core envelope must match. Writes use scope revision and row CAS; `recorded` replay is successful without a new write, conflict rejects, and unavailable/malformed lookup prevents dispatch. After write, refresh failure retains receipt with null revision and clears stale prompt. | Preserve Core data, original host request keys/session identity and HOME replay metadata together with their bindings. Sidecar stores original CAS metadata, not success authority; missing old metadata cannot reconstruct old correction/forget CAS. Verify restore, withdrawal and replay against paired Core/provider versions; no restore was run here. |
| Persona state and tool results | Tavern loads per-session side state, persists on completion when changed, carries it on a compression boundary and resets on session reset; save errors are logged. Tool status is inferred from message content and used for context selection. | Preserve compatible bundle/profile and session state where continuity is required; check after restoration and compare rendered request. No claim that the heuristic establishes durable delivery or that state survives every crash. |
| MCP / Core | A Core-unreachable call yields a named-tool unavailable envelope with `isError`; transport success alone does not establish business effect. Core documents durable receipts and backup/restore. | Establish actual tool-specific authorization, idempotency and effect receipt, backup consistency and real consumer readback. Core or MCP restoration has not been exercised in this report. |

## Local separation and replacement cost dimensions

**PROPOSED — decision inputs, not a ranked route or quantified savings.** Costs are implementation and validation dimensions; effort, dependencies, actual disable impact and resource benefit remain UNKNOWN until the relevant deployed bindings and consumers are identified. No replacement is preselected.

| Candidate boundary | Local work and compatibility cost | Recovery and verification cost |
|---|---|---|
| Persona assembly only | Pure card/lore/compiler/state modules can run outside the Hermes venv, but the adapter subclasses Hermes `ContextCompressor` and uses lifecycle/config hooks. A replacement needs request/message, budget, compression and tool-evidence compatibility. | Preserve bundle/profile and session side-state semantics; compare requests, completion/reset/compression and failure fallback with paired consumers. Disabling may change persona behavior; actual impact UNKNOWN. |
| Memory provider / transport | The injectable `CoreContextPort` is a local seam, but a substitute must match trusted identity, read/write scope grants, snapshot revision, row CAS, receipts and replay API. Plugin enablement and socket are host decisions. | Retain Core rows and required HOME binding/replay metadata, verify restart and replay including withdrawn/conflict and unavailable paths. Source README suggests reverting provider selection while retaining rows; deployed rollback is UNKNOWN. |
| MCP / named tools | A bridge replacement must preserve MCP discovery, schemas, JSON-RPC response/error semantics and Core socket/tool contracts including conditional Moodle visibility. Tool-specific consumers and authorization must be inventoried. | Verify error propagation, current authorization, each effect's receipt/idempotency and consumer readback; preserve Core data and test rollback with the paired versions. Actual disabled-tool effects UNKNOWN. |
| Gateway/session or larger Hermes replacement | Requires equivalent ingress identity and profile propagation, session isolation and lifecycle, command routing, plugin hooks, delivery and receipt handling; upstream patch anchors/version constraints add integration cost. This is a larger boundary, not a recommendation to rewrite. | Map real callers and all affected state; demonstrate unknown-effect reconciliation, restart, restoration and rollback before a future change. Cost and feasibility cannot be estimated from source alone. |

## Scoped checks and remaining acceptance

| Assertion | Result | Evidence / limit |
|---|---|---|
| Named source interfaces and fixed-copy comparison | PASS | Targeted `cmp -s` for the seven listed session patches, Tavern registration/runtime, memory README, MCP server and Core README returned no differences; A separate `cmp -s` of Tavern engine against the original copy also exited 0. Source only; no product test. |
| Dated snapshot comparison | PASS | Inherited independent review matched the reported host-wide figures and active-unit labels to the 2026-10-28T17:34:03Z snapshot; this continuation read the snapshot header. Not a new host probe. |
| Actual usage, deployment binding, owner/caller, disable impact and exercised restore | NOT_RUN | No host access, operational change or real-consumer test authorized for this continuation; these remain UNKNOWN, not product failures. R-A01 is not fully established. |
| R-A02 integrated architecture and ranked route | NOT_RUN | I0 owns the cross-package integration and ranking; this source-level map and cost dimensions are inputs, not completion of that acceptance. |

No new product FAIL is asserted. Prior tests and accepted scopes remain as recorded in their own evidence; this report does not re-run or expand them.

## Proposed acceptance and rollback

**PROPOSED:** C0 should first identify accountable operational owners, deployed versions, bindings and real consumers using authorized read-only evidence. Independently trace each ingress-to-session path, identity and authorization boundary, memory scope/revision and failure/recovery behavior, tool schema and error propagation, and context assembly through a real consumer. Measure per-service resources over a representative period only for decisions or savings claims that depend on resource attribution; independent work need not wait. Verify negative cases and compare against the exact deployed version; any uncovered item remains UNVERIFIED. Service status or source registration alone is not acceptance.

**PROPOSED:** Before any future disable or change, its owner must assess actual callers and blast radius, agree on a reversible change and version-specific rollback, and independently verify recovery with real consumers. No disable, migration, deletion, service change, product test or deployment was performed for this report. This report itself can be reverted as a documentation-only change; the source's rollback code is not evidence of an exercised production rollback.
