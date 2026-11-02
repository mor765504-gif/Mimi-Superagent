# AssistHub Lean Core — current architecture

Date: 2026-09-22  
Status: current architecture authority. Deployment truth is tracked separately in [../SERVER_STATE.md](../SERVER_STATE.md); this document must not be used to claim that a planned capability is already live.

## Product direction

- Feishu/Lark private chat is the daily user surface.
- Hermes is the conversational secretary: identity, dialogue, intent understanding, tool orchestration and bounded complex-task delegation.
- AssistHub is the thin canonical business backend: state, named queries/commands, permissions, scheduling constraints, idempotency, receipts, health and external-action readback.
- Canonical structured state moves toward a single-writer SQLite Core plus private blobs for necessary evidence.
- ChatGPT is not a runtime dependency. It remains optional for engineering, research and manual assistance.
- The original AH-001…AH-112 requirement wording remains the complete product baseline in `docs/architecture/CAPABILITY_COVERAGE.md`. Only explicit user decisions can revise or retire an item.

## System shape

```text
User
  └─ Feishu/Lark
      └─ Hermes secretary
          └─ named AssistHub tools
              ├─ Lean Core: SQLite + blobs + jobs + receipts
              ├─ schedule / permissions / waiting / closure
              ├─ health + usage/cost read models
              └─ external adapters
                  └─ Google Calendar projection
                      └─ Apple Calendar display

Sources
  ├─ Moodle / Attendance
  ├─ WhatsApp
  ├─ Gmail / Drive / files
  └─ later domain adapters
      └─ durable spool
          └─ Core ingest

Deterministic probes
  └─ health/incidents
      ├─ Lark status cards / alerts
      └─ bounded Hermes diagnosis when multi-step reasoning is useful

Off-host watchdog + encrypted backup
  └─ host-level loss/recovery coverage
```

Logical modules are not automatically separate services. Reuse working Node and Python code instead of rewriting for language uniformity.

## Responsibility boundaries

| Component | Owns | Does not own |
|---|---|---|
| Feishu/Lark | chat surface, cards, reminders, approval entry | canonical business state |
| Hermes | persona, dialogue, intent, tool choice, explanation, bounded delegation | arbitrary SQL, health truth, Card JSON truth, self-approval |
| AssistHub Core | canonical objects, named tools, permissions, scheduling constraints, idempotency, receipts | a second generic agent/chat framework |
| SQLite + blobs | structured state and necessary evidence | full copies of external platforms |
| Collectors/workers | acquisition, parsing, model processing, submissions | direct bypass writes to canonical state |
| Ops | deterministic observations, incidents, alerts | model calls on normal heartbeats |
| Lark status adapter | rendering, current-card reference, delivery/update records | deciding whether the underlying system is healthy |

## Hermes persona and context

`deploy/hermes/SOUL.md` is the small static identity (generated from the single persona source `deploy/hermes/persona/card.json`, a Character Card V3). The rest of the persona — temperament, style, window facets and conditional examples — is assembled per request by the `mimi_tavern` Hermes context engine (`deploy/hermes/plugins/mimi_tavern/`); see `docs/plans/2026-09-25-persona-runtime.md`. The engine only adds request-only context: it owns no tools, approvals or business state, and Core responsibilities are unchanged.

Persona/context rules:
- Stable identity/style belong in the persona layer.
- User preferences/background use Hermes-supported memory/context mechanisms.
- Tasks, deadlines, costs, health and execution results come from current tools/Core, not from persona text.
- “remembered”, “scheduled”, “sent” and “completed” require a real successful write/receipt.
- Small talk is not automatically converted into work.
- Persona changes cannot change permissions or fabricate state.

## Core persistence

Only the Core process writes the canonical SQLite database. Collectors, workers, Hermes and adapters submit through named/internal interfaces.

Required properties:
- one active writer;
- short transactions with network/model calls outside transactions;
- stable idempotency keys;
- attempt IDs and leases for retried jobs;
- stale results cannot overwrite newer attempts;
- persistent action/delivery receipts;
- large evidence files live outside SQLite with references in Core.

Journal mode is version-sensitive. The code selects WAL only for SQLite versions known safe from the WAL-reset bug; otherwise it uses DELETE. The dated runtime choice belongs in `SERVER_STATE.md`, not in an unconditional architecture promise.

## Durable source ingest

A source event enters a local persistent spool before Core ingest when loss across Core downtime matters. Core returns a durable receipt before the spool releases the item. Full/failed spools are degraded states, never silent success.

The WhatsApp collector has a separately documented upstream acknowledgement limitation. Do not claim end-to-end losslessness until that receive path is actually fixed and tested.

## Business semantics

Shared concepts include Identity, Source, Evidence, Fact, Case, Task, Commitment, Waiting, Event, Deadline, Decision, ActionRequest, Permission and Outcome. They are semantic boundaries, not a mandate for fourteen services or fourteen tables.

- Candidate is an unpromoted intermediate state.
- Brief/current-state/search are rebuildable projections.
- Approvals, external-action receipts, notifications and usage records are persistent.
- Original content normally stays in Gmail/Drive/Moodle/WA/Zotero; store only necessary excerpts/version locators/snapshots locally.

## Scheduling and transaction loop

- Schedule is a first-class product domain.
- FIXED events are not moved automatically; SEMI_FIXED items require a proposal; MOVABLE work can be replanned within policy.
- A tentative invitation can reserve time without becoming a commitment.
- Blank calendar space is not automatically available work capacity.
- A work block ending does not imply task completion.
- Google Calendar is an external projection with stable mapping, idempotency and readback; external drift is not silently promoted to canonical truth.
- Waiting/follow-up tracks “received”, “processing”, “needs more information” and “completed” separately.
- External follow-up is approval-controlled unless a narrow standing permission exists.

## Permissions

| Level | Default |
|---|---|
| P0 internal state | deterministic processing after identity/scope/version checks |
| P1 personal projection | update authorized personal resources and read back |
| P2 external expression/submission | explicit approval by default; narrow revocable standing permission allowed |
| P3 high-risk | dedicated human confirmation; generic “full control” does not bypass it |

Approval binds action type, target, content/attachments, scope, version and expiry. A button click records authorization intent; execution success still requires an action receipt/readback.

## Usage and cost

Deterministic reads/writes do not add model calls. Record actual provider/model/usage metadata for real model calls. Unknown billing must remain unknown, never zero. Subscription fixed cost, runtime API cost and engineering effort are separate categories.

## System map and Lark status cards

The system map is delivered as Lark message cards, not a Hermes Web Dashboard/Desktop plugin.

There are two projections over the same state snapshot:
- **Functional view**: user-facing domains, with schedule first.
- **Engineering view**: capabilities, components, queues, releases and probes.

“秘秘，系统怎么样” is only one trigger. Scheduled refresh, state transitions and supported card interactions use the same status data path; Hermes does not implement a second health algorithm.

Current-card rules:
- normal refresh updates the logical current card without generating a new notification;
- meaningful degradation/recovery may create a notification card;
- the same incident transition is deduplicated;
- if a remote message can no longer be updated, create a replacement only according to the approved delivery rule and update the stored current-message reference;
- concurrent refreshes are serialized so an older snapshot cannot overwrite a newer one;
- delivery success, delivery unknown and user-device receipt are distinct facts.

### State semantics

Lifecycle, desired state, observation and display colour are separate:

| Situation | Display |
|---|---|
| enabled + fresh + usable | green |
| enabled but stale/missing/partially degraded | yellow with reason |
| planned/not integrated | grey, not an active outage |
| intentionally disabled/retired/maintenance | grey with reason; retain raw observations |
| confirmed core failure | red |
| optional enhancement failure while core promise remains available | keep core result, surface the scoped degradation |

Every green state has freshness/last-verified evidence. Rendering time is not data-update time. Missing fields remain null/unknown rather than defaulting healthy.

Functional and engineering views consume the same snapshot. Parent status is derived from declared scope and CORE/IMPORTANT/OPTIONAL dependencies, not from a naive “worst colour wins” rule.

## Backup, migration and rollback

- Use SQLite’s consistent backup mechanism and include referenced blobs in backup manifests; do not copy a live database file and call it a backup.
- Old PostgreSQL and legacy APIs remain while active consumers or rollback needs exist.
- Do not mechanically migrate every historical PostgreSQL table. Bring across required unfinished work, settings, external IDs, receipts and deduplication boundaries.
- A Git rollback cannot discard newly written tasks, sends or calendar receipts.
- Secrets, browser sessions, WhatsApp auth, VPN configuration and Git history are outside normal business-data cleanup.

## Scope, delivery and health

Track three separate dimensions:
1. requirement scope: what AH-001…AH-112 ultimately promises;
2. delivery scope: what subset is currently implemented;
3. runtime health: whether that implemented subset is currently working.

A green runtime slice is not evidence that the full AH requirement is complete.

Capabilities can enter the ready queue when expected result, inputs, dependencies, implementation path and acceptance are sufficiently clear. A blocked sub-feature does not freeze its whole domain.

## Engineering discipline

This is a personal system:
- one main implementer/branch by default;
- targeted tests and one meaningful review;
- no repeated whole-suite checks for unchanged code;
- no duplicate evidence packages for routine changes;
- stronger checks remain for persistence, permissions, migrations and external effects;
- no Kubernetes/Kafka/Redis/Temporal merely for architectural neatness;
- Git history is the default code record; hashes are retained only where they are part of real integrity/idempotency protocols.

Current work is tracked in [../program/NEXT.md](../program/NEXT.md).
