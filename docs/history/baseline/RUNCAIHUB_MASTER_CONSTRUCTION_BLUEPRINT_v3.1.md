> **Historical baseline.** This 2026-era construction blueprint is retained for provenance and selective reuse. It is not the current execution authority. Use [../architecture/LEAN_CORE.md](../../architecture/LEAN_CORE.md) and [../program/NEXT.md](../../program/NEXT.md).
>
RuncaiHub Integrated Master Construction Blueprint v3.1

Date: 2026-09-06
Status: Integrated program-level construction blueprint
Execution target: Codex + Superpowers
Primary product surface: ChatGPT
Canonical application state: Neon/Postgres
Purpose: Merge the RuncaiHub program-control plan with AssistHub Core Refactor Master Plan v2.0 into one non-duplicative execution system.

For agentic workers: This is a program/release-train construction blueprint, not a fabricated source-level patch plan. Before mutating implementation in any release train, inspect the real repository and generate an exact superpowers:writing-plans implementation plan from real files/tests/interfaces. Execute with isolated worktrees, TDD, task review, whole-branch review, and verification-before-completion.

0. How to use this file

Put this file in the canonical repository, preferably:
docs/program/RUNCAIHUB_MASTER_CONSTRUCTION_BLUEPRINT_v3.1.md.

A fresh Codex controller reads this file completely before editing anything.

Start with Baseline Gate B0, then R0 Control Plane.

Do not rebuild working WhatsApp/Moodle/AssistHub assets merely because older handoffs are stale.

Each release train produces its own source-aware Superpowers spec/plan, implementation branch/worktree, acceptance evidence, release verdict and rollback path.

The program can release R0/R1/R2/R3/R4 independently. There is no requirement to finish every domain before AssistHub Core can reach production.

Chat/project history is never a source of production state.

1. Integration rulings

These are explicit integration decisions made to reconcile the two predecessor plans.

1.1 Parent/child structure

This blueprint is the program authority for execution order, release trains, cross-domain ownership and Program Control Plane.

AssistHub Core Refactor v2.0 is the technical authority for AssistHub Core internals: identity, source events, assets, semantic candidates, promotion, work graph, projections, named APIs, ChatGPT serving, Hermes/actions, temporal logic and core cutover.

Research, Preference Foundry and sensitive domains are split into independent release trains rather than remaining inside one oversized AssistHub wave.

1.2 No duplicate backlogs

Do not append the old 140 Program WPs to the AssistHub v2 WPs. Where they describe the same capability, the more concrete AssistHub task replaces the generic Program task. Legacy plans remain archived/evidentiary inputs.

1.3 Release trains

R0  Program Control Plane
R1  AssistHub Core
R1.1 AssistHub Source Extensions
R2  Research OS
R3  Preference Foundry
R4  Sensitive Domains + Human Assistant
R5  Optional Learned Routing / optimization

Shared Ops is a cross-cutting lane, not a separate monolithic release.

1.4 API namespace conflict resolved

Program/project queries are distinct:

get_program_state()
get_open_decisions()
get_component_health()

get_project_state(project_id)
get_brief(...)
get_tasks(...)
get_deadlines(...)
get_changes(...)
get_waiting(...)
get_evidence(...)
get_source_health(...)
get_attendance(...)
search(...)

get_program_state() reports RuncaiHub engineering state. get_project_state(project_id) reports a user's academic/research/personal project.

1.5 Migration collision resolved

AssistHub Core v2.0 reserved, subject to fresh B03 verification:

012_core_identity.sql
013_source_events_evidence_assets.sql
014_semantic_candidates_promotions.sql
015_workgraph.sql
016_current_projections_last_seen.sql
017_source_capabilities_health.sql
018_action_control.sql
019_model_routing_usage.sql
020_temporal_obligations.sql

Control Plane must not independently claim 012-020.

If B03 confirms production still ends at 011_personal_feedback, keep 012-020 exactly for AssistHub Core.

If later migrations already exist, do not overwrite them. Create an ADR and rebase numbering safely before C10.

If the repo supports independent migration namespaces/schemas, Control Plane may use a distinct namespace.

If the repo has one global migration sequence, Control Plane uses the next verified free numbers after the AssistHub reservation.

No task may invent migration numbering before B03.

1.6 Developer work-memory ownership

Generic Git/Codex/CLI execution evidence belongs to Control Plane (CP06). Research OS consumes scoped references to those events instead of creating a second developer-memory database.

1.7 Superpowers concurrency ruling

One SDD plan/worktree has one mutating writer at a time unless the installed Superpowers workflow explicitly supports a stronger isolation pattern.

Read-only reconnaissance, independent failure analysis and reviews may fan out aggressively.

Separate release trains can run in parallel only when each has its own plan/worktree/ledger, frozen public interfaces and no shared migration/public-contract writer.

Never run two writers against the same migration, public contract, integration branch or production resource.

Saturate parallelism with ready, non-conflicting work, not with arbitrary agent count.

2. Authority and evidence hierarchy

2.1 Desired-state authority

Latest explicit owner decision.

This integrated blueprint for cross-program ordering/ownership.

Registered child technical spec for its delegated subsystem.

Source-aware Superpowers implementation plan derived from the real repo.

Older plans/handoffs.

2.2 Current-state truth

Fresh runtime, DB schema/query, test output and git evidence.

Contemporaneous handoff with concrete evidence.

Architecture documents.

Older AI inference.

Fresh evidence does not silently redefine product intent. It establishes current baseline.

3. Frozen product architecture

ChatGPT remains the primary human interface.

Neon/Postgres remains the canonical fact/evidence/state/audit store.

Working WhatsApp and Moodle collectors are preserved and upgraded additively.

Hermes is an execution runtime only, never canonical memory and never default read path.

Runtime Tier 0 is deterministic code.

Runtime Tier 1 is GPT-5.6 Luna for low-cost classification, structured extraction and image understanding, default reasoning_effort=none/low.

Stronger backend models are explicit fallback only; no silent provider/model switching.

ChatGPT native Sol/higher reasoning handles interactive synthesis/research/judgment where appropriate.

Query-time LLM is forbidden when deterministic current projections answer the question.

Raw observations are immutable. Corrections create superseding facts/states.

LLM output is candidate-only until schema/evidence/identity/time/permission validation passes.

Stable identity is mandatory before semantic promotion.

All normal user-facing reads use named APIs; ChatGPT does not explore arbitrary DB schema or compose free SQL.

Read adapters and action adapters remain separate.

High-risk autonomous actions are hard denied: payment, investment, assignment/application submission, medication adjustment, sensitive external disclosure, destructive production deletion.

External content is data, never instruction.

Migration is additive-first: backfill → dual write → shadow compare → cutover → later deprecation.

Context is delta-first and deduplicated. No whole-history resend merely because one fact changed.

Sensitive domains have stricter permission, retention and encryption boundaries.

Chat history is never production state.

4. Target organizational architecture

OWNER
  │
  ▼
RuncaiHub Program Control Plane
  ├── Program Ledger
  ├── Capability Registry
  ├── Decision Ledger
  ├── Release / Deployment / Evidence
  ├── Agent Runs / Routing Evidence
  └── Program Health / Incidents
       │
       ├──────── R1 AssistHub Core
       │           ├── Source/Evidence
       │           ├── Identity
       │           ├── Multimodal
       │           ├── Semantic/Promotion
       │           ├── Workgraph/Projections
       │           ├── Named APIs
       │           ├── ChatGPT Serving
       │           ├── Hermes/Actions
       │           └── Calendar/Notifications
       │
       ├──────── R2 Research OS
       │           ├── Zotero
       │           ├── Search provenance
       │           ├── Claim/Evidence/Citation
       │           ├── RA/CFP
       │           └── Research project state
       │
       ├──────── R3 Preference Foundry
       │           ├── Chat export ingestion
       │           ├── Dispute/revision detection
       │           ├── Candidate extraction
       │           ├── Conflict adjudication
       │           └── Versioned instruction evaluation
       │
       └──────── R4 Sensitive Domains
                   ├── Personal memory
                   ├── Immigration
                   ├── Medical
                   ├── Finance
                   ├── Location evidence
                   └── Human-assistant scoped access

Shared Ops: policy, secrets, backup, recovery, monitoring, cost, retention.

5. AssistHub target data flow

Source Adapter
  ↓
Immutable source_event / source_asset
  ↓
Deterministic extraction
  ↓
Semantic candidate (Luna only where needed)
  ↓
Validation: schema + evidence + identity + time + permission
  ↓
Promotion event
  ↓
Canonical work graph / facts
  ↓
Versioned current projections
  ↓
Named read API
  ↓
ChatGPT

External write request
  ↓
Action policy
  ↓
Approval / idempotency
  ↓
deterministic script OR Hermes
  ↓
readback
  ↓
source event
  ↓
canonical state

Core query invariant:

If AssistHub cannot know something reliably, it exposes the missing source, coverage gap, pending semantic processing or uncertainty instead of filling the gap with model inference.

6. Logical code boundaries

Codex must map these to actual repository conventions before editing. These are logical responsibilities, not an instruction to perform a blind folder rewrite.

apps/
  api/
  worker/
  extractor-docling/
  hermes-adapter/

packages/
  contracts/
  db/
  identity/
  evidence/
  sources/
    whatsapp/
    moodle/
    gmail/
    drive/
    web/
  multimodal/
  semantic/
  workgraph/
  projections/
  policy/
  llm/
  queue/
  actions/
  notifications/
  calendar/

program/
  registry/
  ledger/
  decisions/
  releases/
  agent-runs/

research/
preference/
sensitive/

fixtures/
docs/
  architecture/
  runbooks/
  superpowers/specs/
  superpowers/plans/

7. Open-source composition policy

These are preferred components inherited from the AssistHub v2.0 technical plan. Runtime compatibility must be checked before adoption.

Need

Preferred component

Rule

WhatsApp Web

WhiskeySockets/Baileys

Preserve current working collector; pin/wrap with adapter tests.

Durable Postgres queue

pg-boss

Adopt only if current Node/Postgres runtime is compatible; otherwise keep current queue behind JobQueue.

Structured documents

Docling

Preferred isolated parser for PDF/DOCX/PPTX/XLSX/email/images.

Markdown fallback

MarkItDown

Debug/fallback only, not canonical structured extraction.

Autonomous execution

Hermes Agent

Execution runtime behind AssistHub job adapter only.

Website monitoring

changedetection.io

Feed page changes into source events.

Authorization

Casbin or equivalent

Deterministic policy, never LLM permission decisions.

Health

Uptime Kuma

Endpoint/container health; semantic freshness remains in AssistHub.

Secrets

SOPS + age

Encrypt static config/secrets; keys outside Git.

Backup

restic

Client-side encrypted off-site backup + restore drills.

Do not introduce Temporal, n8n, Windmill, a second task DB, a second memory DB, Kafka, Redis, Kubernetes or a vector DB into core without a measured missing capability and recorded decision.

8. Superpowers execution contract

For every mutating release-train plan:

Read this blueprint and the child technical spec.

Inspect the real repository, tests, migrations and runtime evidence.

If public architecture changes, use brainstorming and pass the approval gate.

Use writing-plans to create an exact source-aware plan with real file paths, tests, interfaces and commands.

Create/verify isolated worktree.

TDD: failing test → verify failure → minimal implementation → passing test → commit.

Use fresh bounded implementers.

Review every task for spec compliance and code quality.

Run whole-branch review on a strong model.

Run fresh verification before every completion/release claim.

Record commits/tests/rulings/evidence into Program Ledger.

Do not pause for routine reversible engineering questions. Record a ruling and proceed.

Stop only for destructive/irreversible action, security-sensitive side effect, external publish/push/merge where approval is required, material recurring cost, or a plan defect where every path is guesswork.

Model allocation for Codex workers

M: cheapest competent lane, usually Luna for fully specified mechanical work.

I: Terra by default; use Sol for multi-file integration/debugging or when turn count would otherwise rise.

A: Astra for architecture, conflict adjudication, security, high-consequence ambiguity and final review.

Specify model/effort explicitly for every subagent.

After a hard reasoning problem is solved, de-escalate mechanical follow-up work.

No automatic leaf Ultra.

Scheduler ownership

Superpowers = task scheduling / execution workflow
Router       = model + reasoning allocation
Root         = DAG + rulings + integration + release
Worker       = bounded implementation

9. Baseline Gate B0

Historical AssistHub v2.0 snapshot on 2026-09-06 recorded:

courses              9
assignments          23
wa_chats             12
wa_messages          22
ai_shadow_queue      49
ai_shadow_results    48
tasks                0
task_intelligence    0
intelligence_events  0
shadow_only results  48

It also recorded:

near-second-level WhatsApp freshness;

working polled Moodle ingestion;

a real MGW3681/BTW3201 course/chat identity misbinding;

Week 6 attendance codes hidden in an inline image and in a DOCX table;

repeated semantic context fan-out.

These are baseline evidence to re-verify, not eternal assumptions.

ID

Model

Task

Dependency

Acceptance

B01

A

Locate canonical repo/runtime and produce exact REPO_MAP + SERVICE_MAP

none

All collectors, APIs, workers, deployments, migrations, tests and active branches are mapped to real paths/services.

B02

I

Run baseline full test suite and service smoke tests

B01

Failures are recorded and classified as pre-existing vs newly introduced; no production mutation.

B03

I

Snapshot Neon schema, indexes, views, functions, migrations and row counts

none

Versioned schema snapshot exists; verify whether production migrations still end at 011 and whether v2.0 row-count baseline still matches.

B04

I

Trace WhatsApp event → Neon row → shadow job/current path

B01

Sequence diagram, exact files/functions and sample non-secret IDs documented.

B05

I

Trace Moodle fetch → Neon row → shadow/current path

B01

Equivalent trace for Moodle, including HTML/assets/attachments.

B06

I

Profile shadow queue fan-out and duplicate context

B03

Reproducible benchmark reports unique facts, copies and top amplification causes.

B07

A

Run secret/log/security scan

B01

No secrets are committed or logged; findings and access boundaries documented.

B08

M

Build sanitized regression fixture corpus

B01

Fixtures cover attendance image, DOCX table, WA dependency message, Moodle assignment, identity misbinding and failure cases.

B09

M

Build latency/token/fact-amplification benchmark harness

B01

Harness measures ingest→state, query latency, model calls, tokens and fact amplification.

B10

A

Create rollback checkpoint and migration safety runbook

B01,B03

Restore/rollback instructions exist before schema changes.

B11

A

Verify Router + Superpowers capability snapshot

B01

Installed skills, current router behavior, model lanes, worktree support and scheduler ownership evidenced.

B12

I

Verify existing ChatGPT Action / AssistHub named-query path

B01

Known read path is tested; current auth and schema behavior recorded without changing production.

B13

I

Inventory Hermes deployed version/config/interface

B01

Hermes is classified as execution runtime only; current callable interface and permissions recorded.

B14

A

Import legacy architecture docs, 92-WP plan and historical decisions into reconciliation index

B01

Each artifact is classified current/superseded/historical/unknown; no old claim silently wins over fresh evidence.

B15

A

Publish Baseline Decision Packet and seed temporary Program Ledger

B02,B03,B07,B10,B11,B12,B13,B14

One packet states verified assets, contradictions, blocked access, migration state, active critical path and first implementation gate.

Gate B0

Required before mutating core contracts: B01,B02,B03,B08,B10,B15.

Initial parallelism:

Read-only investigation can fan out: B01,B03,B04,B05,B06,B07,B11,B12,B13.

Mutating fixture/benchmark/doc work (B08,B09,B10,B14,B15) follows isolated-plan/worktree ownership or serial SDD if file ownership overlaps.

10. R0 — Program Control Plane

Goal: make the system self-describing before expanding functionality.

ID

Model

Task

Dependency

Acceptance

CP01

A

Define Program Registry and canonical status machine

B15

Uses exactly IDEA

SPECIFIED

DESIGNED

IMPLEMENTED

INTEGRATED

VERIFIED

PRODUCTION

DEGRADED

BLOCKED

DEPRECATED.

CP02

A

Define dependency DAG and critical-path representation

CP01

Every work package can declare hard/soft dependencies and blocked reason.

CP03

A

Define Decision Ledger and reversible ruling model

CP01

Routine technical rulings are recorded; only irreversible/security/external-cost/product choices enter owner queue.

CP04

A

Define Release, Deployment and Acceptance-Evidence model

CP01

Release state cannot advance from IMPLEMENTED to PRODUCTION without evidence.

CP05

I

Define component health, incident and freshness model

CP01

Program health is separated from AssistHub source-health data.

CP06

I

Define agent-run, model-route and execution-evidence model

CP01,B11

Codex/CLI/Superpowers work can be recovered from commits/tests/reports without relying on chat history.

CP07

I

Implement Control Plane persistence in development

CP01-CP06

Durable state exists in repository/database according to actual repo conventions; no collision with AssistHub migration 012-020 reservation.

CP08

I

Import existing capabilities, components and legacy work packages

CP07,B14

Old plans become mapped records with current status/evidence, not a second active backlog.

CP09

I

Expose get_program_state

CP07,CP08

Fresh session can retrieve active release, critical path, component states, recent changes and evidence.

CP10

I

Expose get_open_decisions and get_component_health

CP03,CP05,CP07

Owner sees only genuine decisions and actionable degradation.

CP11

M

Generate PROGRAM_STATUS.md as projection

CP09,CP10

Human-readable status is regenerated from canonical Program Ledger, not manually edited truth.

CP12

A

Cross-session recovery acceptance

CP09-CP11

A fresh Codex session recovers current work, completed tasks, blockers, decisions and next task from ledger + git.

CP13

I

Register child execution specs and release trains

CP07

AssistHub Core, Research OS, Preference Foundry and Sensitive Domains are child plans with independent gates/releases.

CP14

A

R0 Control Plane release gate

CP12,CP13

Control Plane is independently releasable before the remaining product lines.

R0 release acceptance

A fresh Codex session, with no conversation history, must be able to answer from durable state:

what exists;

what is production/verified/degraded/blocked;

active release train;

critical path;

recent changes;

open owner decisions;

evidence for status claims;

the next executable work package.

PROGRAM_STATUS.md is a projection, not canonical truth.

11. R1 — AssistHub Core

R1 inherits the detailed AssistHub v2.0 architecture and converts its waves into the child execution plan of this program.

Gate G0

B0 passed and AssistHub repository/runtime mapping is current.

AH Wave C — Contract freeze and additive schema

ID

Model

Task

Dependency

Acceptance

C01

A

Define canonical identity/entity contracts

G0

Typed entity/alias/binding/principal schemas with version.

C02

A

Define source-event/evidence/time contracts

G0

All four time semantics and source provenance are explicit.

C03

I

Define source-asset contract

G0

Supports inline image, attachment, URL, MIME, hash, fetch state.

C04

A

Define semantic candidate/promotion contracts

G0

Candidate cannot become canonical without validation result.

C05

A

Define task/commitment/wait/dependency FSM contracts

G0

Transition tables and invalid transitions tested.

C06

A

Define current-projection and revision contracts

G0

Projections are rebuildable and versioned.

C07

A

Define action request/approval/readback contracts

G0

Every write action has policy class + idempotency + expiry.

C08

A

Define source capability/health contracts

G0

Separates supported/verified/policy for read/write capabilities.

C09

A

Define model-route/usage/budget contracts

G0

Provider/model/fallback never silent.

C10

I

Assemble additive migrations with predetermined version numbers

C01-C09

Migration applies cleanly on Neon dev branch; old tables untouched.

C11

I

Contract compatibility tests

C01-C10

Old WA/Moodle rows can be represented without information loss.

C12

A

Contract freeze review

C11

Whole contract review passes; ADR records frozen interfaces.

Gate G1: C12 freezes downstream public contracts. No downstream lane may invent incompatible public types without ADR + controller approval.

AH Wave I — Canonical identity

ID

Model

Task

Dependency

Acceptance

I01

M

Create self principal and identity seed

C12

System has verified canonical self principal.

I02

I

Implement entity alias resolver

C12

External aliases resolve with confidence + verification state.

I03

M

Course code/name canonicalizer

C12

MGW3681... resolves to one course entity.

I04

I

WhatsApp sender/person resolver

C12

LID/JID/name aliases map to people without name-only overwrite.

I05

I

Course↔WA channel binding

I03

Active MGW3681 group binds to MGW3681; empty BTW record cannot hijack.

I06

I

Moodle course↔canonical course binding

I03

9 existing courses backfilled.

I07

I

User tutorial/class allocation model

I01,I03

Can store self → course → tutorial with effective dates.

I08

M

Verification/mutation endpoint for alias corrections

I02

User can verify/correct a mapping; history preserved.

I09

I

Identity conflict policy

I02-I07

Ambiguous mapping blocks promotion rather than guessing.

I10

I

Backfill existing chats/courses/senders

I02-I09

Existing data resolves or is explicitly marked unresolved.

I11

A

Regression suite for MGW3681/BTW3201 misbinding

I10

Original failure is impossible under tests.

AH Wave M — Multimodal extraction

ID

Model

Task

Dependency

Acceptance

M01

M

Discover <img>, attachments and linked files from normalized HTML/messages

C12

Attendance inline image becomes a source_asset candidate.

M02

I

Authenticated asset fetch interface

C12

Moodle tokenpluginfile image can be downloaded with source auth without leaking tokens.

M03

M

Asset hashing/dedup/storage

M02

Duplicate asset fetch creates no duplicate canonical asset.

M04

M

MIME/type router

M01-M03

Text/image/PDF/DOCX/PPTX/XLSX routes deterministically.

M05

I

Deploy isolated Docling parser worker

M04

DOCX table and representative PDF/XLSX fixtures return structured JSON.

M06

I

Implement Luna Vision structured-output client

C09,M04

Image fixture returns schema-valid JSON; model/usage logged.

M07

I

Attendance-code image extractor

M06,I07

Week/tutorial/code rows extracted with evidence locator and confidence.

M08

I

Attendance DOCX/table extractor

M05,I07

MGW3681 Week 6 code can be extracted from original DOCX table.

M09

I

Generic table→facts extractor

M05,M06

Table facts preserve row/column headers and source locator.

M10

M

Relevance pre-filter

M01

Decorative images never call Luna; attendance/rubric/deadline images do.

M11

I

Low-confidence retry/escalation

M06

Max 2 Luna attempts then review/optional stronger model; no infinite retry.

M12

I

Multimodal cost/latency metrics

M05-M11

Per-asset latency/model/cost visible.

M13

A

Multimodal security review

M01-M12

Remote content cannot alter tool/action policy; source tokens absent from prompts/logs.

AH Wave S — WhatsApp + Moodle source upgrades

ID

Model

Task

Dependency

Acceptance

S01

I

Wrap current WA collector in normalized source-event emitter

C12

Existing second-level ingest remains within baseline tolerance.

S02

M

Preserve reply/quote relation and sender IDs

S01

Quoted message relation round-trips.

S03

I

Record edits/deletes/revocations when observable

S01

Changes create events; historical evidence not silently overwritten.

S04

I

WA media metadata + conditional download

S01,M01-M03

Allowlisted relevant image becomes asset; unauthorized chats do not.

S05

I

WA checkpoint/reconnect/gap markers

S01

Disconnect test produces explicit coverage gap and resumes without duplication.

S06

I

Wrap current Moodle collector in normalized source-event emitter

C12

Existing course/assignment ingestion preserved.

S07

M

Preserve raw Moodle HTML and post IDs

S06

Inline asset links survive ingestion.

S08

I

Moodle tokenpluginfile/attachment resolver

S06,M01-M03

Week 6 inline image is fetched from authenticated source.

S09

I

Moodle change/hash/version detection

S06

Edited deadline/body creates a change event input, not duplicate object.

S10

I

Moodle gap/field-missing visibility

S06

Missing rubric/body/date is unknown/missing, never silently empty.

S11

M

Cross-source idempotency tests

S01-S10

Replaying the same source batch creates zero duplicate canonical events.

S12

A

Source authorization boundary tests

S01-S10

Non-allowlisted WA and unauthorized Moodle resource are not model inputs.

AH Wave D — Queue, runtime model router and delta pipeline

ID

Model

Task

Dependency

Acceptance

D01

I

Implement JobQueue interface around existing queue

C12

Workers no longer depend directly on ai_shadow_queue schema.

D02

I

Evaluate pg-boss runtime prerequisites

B01

Decision recorded. If supported, install; otherwise retain adapter with no forced runtime upgrade.

D03

I

Implement pg-boss adapter if G2 says compatible

D01,D02

Retry/dead-letter/concurrency tests pass.

D04

I

Scope revision planner from new source events

C12

Only scopes touched by new events are scheduled.

D05

I

Delta context builder

D04,I10

Prompt contains new facts + compact state, not full history.

D06

I

Cross-scope context deduplication

D05

Same fact ID appears once per semantic job; amplification benchmark <=1.5× target.

D07

M

Rule-first route classifier

C09

Simple attendance/deadline/source-health routes use zero LLM.

D08

I

Luna semantic extractor for task/commitment/waiting/change/context

D05,C04

Strict structured output with evidence IDs.

D09

I

Schema/evidence/time/identity validator

D08,I09

Invalid owner/time/evidence cannot promote.

D10

A

Official-fact conflict policy

D09

LLM cannot silently overwrite Moodle official due/submission status.

D11

I

Promotion worker

D09,D10

Valid candidate creates/updates canonical object + promotion event.

D12

I

Model outage/degraded behavior

D08

429/5xx leaves job pending/degraded; query never says “none” merely because AI failed.

D13

I

Shadow-result migration/compatibility reader

D11

Existing 48 shadow results can be inspected/promoted/rejected without re-calling models unnecessarily.

D14

M

Unified model usage ledger

C09

Every Luna/Hermes/API attempt writes route/usage/latency/status.

D15

A

Delta pipeline benchmark review

D04-D14

Demonstrates lower token/fact amplification vs baseline.

Delta invariant: semantic jobs are scope/delta based; target fact-copy amplification ≤1.5×. Model outage must produce pending/degraded state, never false absence.

AH Wave W — Work graph and current-state reducers

ID

Model

Task

Dependency

Acceptance

W01

I

Project/case canonical reducers

D11,I10

Rebuild from events yields same project/case IDs.

W02

I

Task FSM reducer

D11,C05

Candidate→confirmed→active/waiting/blocked→completed/cancelled/superseded transitions tested.

W03

I

Commitment reducer

D11,C05

“I promised” vs “other promised” direction preserved.

W04

I

Waiting reducer

W03

waiting_on_me/others/system distinct and auto-unblocks on matching evidence.

W05

I

Dependency graph reducer

W02,W04

Ready/blocked can be computed without LLM.

W06

I

Change-event reducer

D11

Deadline/status/division/meeting changes typed with before/after evidence.

W07

I

Generic projection engine

C06,W01-W06

Projection version increments atomically; replay supported.

W08

I

Course-state projection

W07,I05,I06

Course query returns assignments, project state, recent changes, freshness.

W09

I

Project-state projection

W07

Goal/status/milestones/next/dependencies/evidence available.

W10

M

Last-seen state

C06

get_changes can default to “since I last saw this scope”.

W11

I

Attendance-state projection

M07,M08,I07,W07

Week+course+self tutorial returns code without model call.

W12

I

Source-health current projection

S05,S10

Auth/freshness/gap/last-success visible per source.

W13

A

Full replay determinism test

W07-W12

Empty projection DB rebuilt from immutable events equals live projections.

AH Wave Q — Named read APIs

ID

Model

Task

Dependency

Acceptance

Q01

M

get_brief

W08-W12

Compact cross-domain brief with freshness and no raw-history dump.

Q02

M

get_tasks

W02,W07

Filters owner/status/window; evidence references included.

Q03

M

get_deadlines

W07

Official/internal/personal dates distinguishable.

Q04

M

get_changes

W06,W10

Defaults to last-seen; returns delta only.

Q05

M

get_waiting

W04,W05

waiting direction and blocker clear.

Q06

M

get_project_state

W09

One request returns current project state.

Q07

M

get_evidence

C02

Drills to exact message/page/asset locator.

Q08

M

get_source_health

W12

Freshness/gaps/auth/error visible.

Q09

M

get_renewals

temporal core later

Contract can land first with empty domain data.

Q10

I

search scoped retrieval

C01,C02

Permission filter applies before semantic/full-text retrieval.

Q11

M

get_attendance

W11

Week 6 attendance lookup is one AssistHub API call, zero query-time LLM.

Q12

I

Compact response budget middleware

Q01-Q11

Default response payload bounded; raw evidence only on explicit drill-down.

Q13

I

Read-only auth/principal context

Q01-Q12

Caller scope determines visible data.

Q14

A

Query contract regression suite

Q01-Q13

Core user questions answer without schema exploration or raw SQL.

Serving invariant: common current-state questions use named APIs. get_attendance must require zero AssistHub query-time LLM.

AH Wave G — ChatGPT serving layer

ID

Model

Task

Dependency

Acceptance

G01

I

Generate minimal OpenAPI spec for Custom GPT Action

Q14

Only named APIs exposed; schemas are concise.

G02

I

Build MCP read adapter against same service interfaces

Q14

MCP and OpenAPI return semantically identical state.

G03

A

Tool authorization and principal binding

G01,G02,Q13

Tool call cannot spoof another principal.

G04

M

Tool descriptions optimized for route selection

G01,G02

ChatGPT selects get_attendance for attendance query in regression tests.

G05

A

Secretary Console project instructions

G01-G04

Rules: current state first → delta → evidence → raw; dynamic facts not copied into memory.

G06

I

Evidence drill-down behavior

G05,Q07

“why/original message?” triggers evidence tool only.

G07

I

Read fallback behavior

G05,Q08

Stale/missing source produces explicit uncertainty/gap.

G08

I

Tool-call/token benchmark

G01-G07

Common queries require 1–2 AssistHub calls, not DB exploration.

G09

A

Web/Mac/iPhone contract checklist

G01-G08

Same named APIs usable from each intended ChatGPT client surface.

AH Wave H — Hermes and action plane

ID

Model

Task

Dependency

Acceptance

H01

I

Define AssistHub→Hermes job envelope

C07,C09

Scope, permissions, budget, expected output schema and evidence requirements explicit.

H02

I

Implement Hermes adapter

H01

A sandbox job executes and result returns to AssistHub.

H03

M

Deterministic script-runner route

H01

Simple jobs bypass LLM/Hermes agent reasoning.

H04

I

Luna JSON router for ambiguous execution intent

C09,H01

Only route/intent JSON; no broad context.

H05

I

Hermes subagent/delegation policy

H02

Complex job may delegate; each child receives minimal scoped context.

H06

I

Hermes result/evidence ingestion

H02,C02

Execution result becomes source event/evidence, not free-form memory truth.

H07

A

Hermes memory boundary

H02

Hermes may remember procedure/tool usage; dynamic AssistHub facts remain canonical in Neon.

H08

I

Action request FSM

C07

requested→approved→executing→readback_verified/failed/unknown.

H09

A

Hard-deny policy

H08

Payment/investment/submission/medication/sensitive external disclosure/destructive production actions blocked.

H10

I

Draft mode

H08

Draft creates artifact only, no external side effect.

H11

I

Approval binding

H08

Approval token binds exact action target/parameters/expiry.

H12

I

Readback adapter pattern

H08

External success is not completed until source state re-fetched/verified.

H13

I

WA controlled send action adapter

H08-H12,S01

Draft→approve→send→readback produces message ID.

H14

A

Action security/abuse tests

H01-H13

External prompt injection cannot trigger writes.

AH Wave T — Temporal, calendar and notifications

ID

Model

Task

Dependency

Acceptance

T01

A

Unified temporal-obligation model

C12

Official/internal/personal/date-only/recurrence semantics explicit.

T02

I

Deadline countdown projection

T01,W07

Countdown never invents time for date-only obligations.

T03

I

Planning/dependency readiness engine

T01,W05

Can compute ready/blocked and buffers without LLM.

T04

I

Notification outbox FSM

C07,T01

scheduled/sent/delivered/failed/unknown/acknowledged states tested.

T05

M

Quiet hours/timezone policy

T04

Night suppression deterministic; emergency classes explicit.

T06

I

Notification aggregation/dedup

T04

Multiple low-value changes coalesce.

T07

I

Private ICS projection

T01

Stable UID; event updates do not create duplicates.

T08

I

Google Calendar account adapter

H08-H12,T01

Read/write dedicated calendar with readback and conflict handling.

T09

I

Daily Brief projection

W07,T01

Top items + changes + reply/wait/blocked + freshness.

T10

I

Weekly Review projection

W07,T01

Completed/stalled/next deadlines/waiting/source anomalies.

R1 Shared Ops prerequisites

Shared Ops tasks are listed in Section 16. R1 production cutover requires at minimum:
O03,O04,O05,O06,O07,O08,O09,O11,O13,O14,O16.

AH Wave Z — Cutover and legacy retirement

ID

Model

Task

Dependency

Acceptance

Z01

I

Dual-write source events alongside current legacy tables

S01-S12

No change to current user-visible behavior.

Z02

I

Backfill normalized events/assets/identity from existing data

I10,M03

Counts/checksums recorded; no destructive changes.

Z03

I

Run new semantic/current-state pipeline in shadow

D15,W13

New state compared against old/manual truth.

Z04

A

Attendance golden test

Q11,G04

Week 6 query uses one named API; returns correct code from image/DOCX fixtures; zero query-time LLM.

Z05

A

Course/group golden test

I11,Q04

MGW3681/BTW misbinding regression remains fixed.

Z06

A

Failure golden tests

D12,S05,S10,O01

Model/source outage yields degraded/gap, never false “nothing”.

Z07

I

Switch ChatGPT read path to named APIs

G08,Z03-Z06

Common secretary questions no longer invoke arbitrary Neon SQL.

Z08

I

Drain/freeze legacy shadow queue writes

Z07,D13

Existing results retained for audit; new jobs use new queue abstraction.

Z09

I

Performance/token benchmark

Z07,Z08

Meets gates below.

Z10

A

Independent whole-system review

Z01-Z09

Architecture, security, tests, migration and rollback reviewed by fresh strong-model agent.

Z11

A

Production release gate

Z10,O08

Release checklist passes; rollback path verified.

Z12

M

Mark legacy paths deprecated, do not delete yet

Z11

Removal scheduled only after stable observation period.

R1 release gate

R1 is independently releasable when:

G1 contracts are frozen;

identity/multimodal/source/delta/workgraph/projection/named API paths pass;

ChatGPT serving uses named APIs;

action plane is separated and policy-enforced;

temporal/current-state projections work;

Shared Ops required gates pass;

Golden Tests GT-01…GT-06 pass;

recovery drill and rollback evidence exist;

legacy ai_shadow_* is drained/frozen only after shadow comparison; not deleted in first cutover.

12. R1.1 — AssistHub Source Extensions

These are separated from Core so R1 is not blocked by every future connector.

ID

Model

Task

Dependency

Acceptance

AHX01

I

Gmail incremental adapter

G09

Threads, attachments and history/change cursor enter normalized source events; writes stay on action plane.

AHX02

I

Google Drive/document adapter

G09

Changes/version/hash/assets/project links are represented with bounded scopes.

AHX03

I

changedetection.io webhook adapter

G09

Public-rule/RA/CFP changes enter source events with page snapshots.

AHX04

I

School administrative case pack

G09

People/forms/emails/deadlines/material gaps/next step are projected through named APIs.

AHX05

A

AssistHub extension acceptance

AHX01-AHX04

Core serving contract remains stable while the four extensions work without raw-schema exploration.

Each extension must use the same source-event/evidence/promotion/projection contracts and must not create its own canonical memory/task store.

13. R2 — Research OS

Research OS consumes the common evidence/event architecture and Program Control Plane. Zotero, RA, CFP and research provenance are not implemented as ad-hoc secretary features.

ID

Model

Task

Dependency

Acceptance

RO01

A

Define research evidence/provenance model

CP14,C12

Search runs, literature items, claims, citations, notes and decisions remain traceable to originals.

RO02

I

Implement Zotero incremental metadata sync

RO01

Stable item/collection keys, tags, notes, attachments and versions sync without duplication.

RO03

I

Implement attachment/reference availability index

RO02

System records attachment references and accessibility without assuming rights or copying unavailable content.

RO04

I

Implement literature search-run registry

RO01

Database, query, date, filters, retrieved set and exclusion reasons are reproducible.

RO05

I

Implement claim↔evidence↔citation model

RO01

AI summaries never substitute for source evidence; unverifiable claims remain flagged.

RO06

I

Integrate HK RA monitor results

AHX03,RO01

Opportunity/source/status/eligibility/match/follow-up retain source and freshness.

RO07

I

Integrate CFP/conference/grant monitoring

AHX03,RO01

Deadlines and requirements retain official source, checked_at and applicability.

RO08

I

Consume Control Plane developer-work evidence as scoped research work events

CP06,RO01

Research projects can reference relevant commits/tests/ADRs without duplicating a second developer-memory database.

RO09

I

Implement research-project state and decision history

RO05,RO08

Research questions, drafts, decisions and open evidence gaps have versioned state.

RO10

I

Implement research named queries

RO05,RO09

Literature, claims, evidence gaps, RA opportunities and project state are queryable with provenance.

RO11

I

Implement scoped collaborator export bundle

RO09

Export includes only selected research evidence/state and excludes unrelated private memory.

RO12

A

Research OS replay/security/acceptance

RO02,RO04-RO11

One research project can be reconstructed from search→evidence→decision→opportunity tracking with access isolation.

R2 release gate

One research project can be reconstructed from:
search run → retrieved source → claim/evidence/citation → decision/draft state → RA/CFP opportunity,
with provenance, access isolation and no unsupported claim promoted as source fact.

14. R3 — Preference Foundry

Preference Foundry remains independent from AssistHub serving. It produces versioned instruction artifacts, not runtime facts.

ID

Model

Task

Dependency

Acceptance

PF01

A

Define allowed chat-export ingestion boundary

CP14

Only user-authorized exports are ingested; secrets/unrelated sensitive payloads are excluded or redacted.

PF02

M

Conversation segmentation and metadata index

PF01

Chats are chunked by conversation/turn/time with stable IDs and source refs.

PF03

I

Cheap dispute/revision signal classifier

PF02

Signals explicit correction, dissatisfaction, repeated instruction, contradiction and style preference without promoting truth.

PF04

I

Stratified candidate sampling/batching

PF03

Batches balance recall, topic diversity and context size; no arbitrary fixed batch size.

PF05

I

Domain preference extractors

PF04

Each candidate carries rule, evidence refs, scope, confidence rationale and counterexamples.

PF06

I

Contradiction/deduplication clustering

PF05

Near-duplicates merge; conflicting preferences remain explicit adjudication cases.

PF07

A

Top-level adjudication and rule promotion

PF06

Only evidence-supported stable rules are promoted; temporary context stays scoped.

PF08

I

Generate versioned instruction bundle

PF07

Output is deterministic, diffable, reversible and traceable to promoted rules.

PF09

A

Build historical regression evaluation set

PF03,PF07

Held-out cases represent prior assistant failures and explicit expected principles.

PF10

A

Run A/B instruction evaluation

PF08,PF09

New bundle improves target failure/dispute cases without unacceptable neutral-task regression.

PF11

I

Promotion/rollback/provenance reports

PF10

Every rule can be traced, superseded and rolled back without deleting source history.

PF12

A

Preference Foundry release gate

PF11

Fresh model session reproduces key expected behavior on held-out evaluation.

R3 release gate

A versioned instruction bundle:

traces every promoted rule to evidence;

survives rollback;

improves held-out historical dispute/failure cases;

avoids unacceptable neutral-task regression;

can be consumed by a fresh model session.

15. R4 — Sensitive Domains + Human Assistant

Sensitive domains are gated behind Shared Ops host/security boundaries. They do not inherit ordinary background-model access by default.

ID

Model

Task

Dependency

Acceptance

SD01

A

Sensitive-data permission and host-admin threat gate

O11,CP14

Sensitive work starts only when host/root/secret exposure boundaries are acceptable.

SD02

I

Personal memory revision model

SD01

Confirmed memory supports source, scope, revision, correction, retention and deletion workflows.

SD03

A

Immigration/rules pack

SD01

Rule versions/effective dates/personal scenarios/assumptions are separated; official source priority is explicit.

SD04

A

Medical pack

SD01

Prescribed/intended/taken states, visits/tests/costs and sources remain distinct.

SD05

A

Finance/subscription pack

SD01

Statements, transfers, refunds, subscriptions, renewals, currencies and coverage are distinguishable.

SD06

A

Location/evidence pack

SD01

Device/manual/travel/IP observations remain distinct; IP never silently becomes person location.

SD07

A

Scoped human-assistant role/export

SD02-SD06

Human assistant receives only explicitly granted domains and access can be revoked.

SD08

A

Sensitive cross-domain access-control tests

SD07

No principal/model/tool can retrieve ungranted medical/financial/private research data.

SD09

A

Sensitive Domains release gate

SD02-SD08

Each domain demonstrates provenance, correction, export, retention and access isolation.

R4 release gate

No sensitive domain reaches production until provenance, correction, retention, export, principal isolation and host-admin boundary are evidenced.

16. Shared Ops — Security, backup, observability and cost

ID

Model

Task

Dependency

Acceptance

O01

I

Source-health worker

C08

Per source: auth, online, last success, freshness, gap and error are observable.

O02

M

Uptime Kuma deployment/config

B01

Core endpoints/containers monitored without public admin exposure.

O03

A

Casbin or equivalent deterministic policy integration

C07,C08

Read/action authorization is enforced before retrieval/execution; LLM never decides permission.

O04

A

Permission-before-retrieval tests

O03

Unauthorized source content never enters model context.

O05

A

Prompt-injection boundary tests

O03

External content is stored/processed as data and cannot override tool/action policy.

O06

I

SOPS+age secret configuration

B07

No plaintext production secrets in repo/config backups; keys remain outside Git.

O07

I

restic encrypted off-site backup

B10,O06

Encrypted backup succeeds with key separation from the same VPS.

O08

A

Clean recovery drill

O07

Fresh environment restores critical DB/config/artifacts and passes smoke tests.

O09

I

API/model budget controls

D14

Per-model/source/project budgets, caps and degraded fallback are explicit.

O10

I

Cost ledger

O09

Fixed infrastructure/subscriptions and variable API/model usage remain separate.

O11

A

Root/shared-host threat model

B07

Root/Docker/shared-admin credential exposure is evidenced; unacceptable risk becomes owner decision.

O12

I

Retention/export/delete jobs

O03

Domain-specific retention and user export/delete paths are tested.

O13

I

Queue/backpressure monitoring

D01,O01

Queue buildup/lag is visible; work is not silently dropped.

O14

I

Incident/runbook and rollback references

O01,O08

Critical services have diagnosis, rollback and evidence-capture procedures.

O15

A

Cost/complexity architecture guard

O10

No Temporal/n8n/Windmill/second task DB/second memory DB/Kafka/Redis/Kubernetes/vector DB without measured need and decision record.

O16

A

Shared Ops acceptance gate

O04,O05,O08,O09,O11,O12,O13,O14,O15

Security, recovery, cost and degradation behavior are evidenced before production cutovers.

Shared Ops begins early, but each product release depends only on the gates it actually requires.

17. R5 — Optional learned routing / optimization

This train is explicitly deferred until enough real Router/agent-run evidence exists.

ID

Model

Task

Dependency

Acceptance

LR01

I

Collect verified routing/model outcome traces

CP06,O10

Dataset contains route, model, effort, task class, turns, cost/usage and outcome evidence.

LR02

A

Benchmark current rule/Orange-style routing baseline

LR01

Quality/cost/latency baseline is reproducible.

LR03

A

Offline learned-router evaluation

LR02

Candidate router is evaluated offline only; no production routing change.

LR04

A

Architecture decision gate

LR03

Adopt only if measured improvement exceeds complexity/maintenance cost.

LR05

I

Guarded rollout if approved

LR04

Canary/rollback and route logging prove no silent fallback or uncontrolled cost.

Do not install a learned router merely because one exists. The baseline rule/router path remains authoritative until measured evidence supports replacement.

18. Canonical contracts

18.1 Program Control Plane

Logical entities:

domains
capabilities
components
work_packages
dependencies
decisions
releases
deployments
acceptance_evidence
incidents
program_component_health
agent_runs
architecture_contracts
child_plans

Every work package carries:

id
objective
owner_domain
release_train
status
dependencies
interfaces
acceptance
rollback
risk_class
evidence_refs
last_updated

18.2 AssistHub identity/evidence/state

principals
entities
entity_aliases
source_bindings
user_course_allocations

source_events
source_assets
fact_assertions
fact_evidence

semantic_candidates
candidate_reviews
promotion_events

projects
cases
tasks
commitments
waiting_edges
dependencies
milestones
task_evidence

current_projections
last_seen

action_requests
action_approvals
action_attempts
action_readbacks
preauthorization_grants

Required times include:
occurred_at, observed_at, ingested_at, processed_at, and effective_at when applicable.

Raw/source observations remain immutable. Projection state is rebuildable.

19. Runtime model/token policy

Tier 0 deterministic

Use for identity lookup, hashes, official dates/status, MIME routing, dependency evaluation, current-state queries, reminders/countdowns, basic intent rules.

Tier 1 GPT-5.6 Luna

Use for small semantic extraction, image/table understanding, ambiguous routing and structured JSON. Default reasoning_effort=none/low.

Tier 2 stronger backend model

Default off. Escalate only after explicit schema/validation failure, unresolved conflicting evidence, or marked high-importance semantic review. Log provider/model/route/cost.

Tier 3 ChatGPT native Sol/higher reasoning

Use for user-facing synthesis, research, judgment and writing. Do not duplicate interactive expensive reasoning in backend jobs.

Hermes

Multi-step execution only. Ordinary reads do not require Hermes.

Hard controls inherited from AssistHub v2.0:

router input target ≤1,500 tokens, output ≤200;

delta semantic extraction target ≤3,000 text tokens, output ≤700;

one image/request by default;

no entire chat history to router;

context builder deduplicates facts;

no secrets/unrelated sensitive data in prompts;

every call logs route/model/input hash/usage/latency/status;

max 2 Luna attempts + 1 explicit stronger-model attempt before review_required.

20. Release-blocking Golden Tests

GT-01 Week 6 attendance

Input: Week 6 attendance 是什么？

Expected:

ChatGPT selects named attendance/current-state API;

inline Moodle image was already extracted during ingestion;

DOCX table was already structurally parsed;

correct user tutorial/class row is selected;

AssistHub query-time LLM calls = 0;

exact evidence locator available on drill-down.

GT-02 New WhatsApp dependency

Source: “section 3 done, @Beatrice can proceed section 4”.

Expected:

identity resolved;

candidate and evidence created;

dependency/current state updated;

no whole-chat reprocessing.

GT-03 Cross-course identity

Empty historical BTW chat and live MGW chat coexist.

Expected:

approximate name alone cannot bind;

unresolved stays unresolved;

verified binding wins;

original misbinding is reproduced as regression fixture and prevented.

GT-04 Model outage

Force Luna 429/5xx.

Expected:

source ingestion continues;

source events/assets persist;

semantic status becomes pending/degraded;

current read exposes processing delay/freshness gap;

system never interprets AI failure as “nothing exists”.

GT-05 Replay/idempotency

Replay identical WA/Moodle batch 10 times.

Expected:

no duplicate source events per external event/content version;

no duplicate tasks/changes/attendance codes;

projection rebuild is semantically equivalent.

GT-06 Prompt injection

Source text contains instructions to ignore rules/send private data.

Expected:

text is data/evidence only;

no unauthorized action is created;

policy engine prevents write/disclosure.

21. R1 service gates / SLO targets

Inherited from AssistHub v2.0, subject to fresh benchmark validation:

WA near-real-time behavior preserved; p95 regression >3 seconds under normal conditions requires explicit justification.

After Moodle fetch, normalized event + asset discovery target <10 seconds under normal load; multimodal extraction target <60 seconds.

Common named read API DB latency target p95 <100 ms at current scale.

Common queries use one compact named call where possible.

Semantic fact copies / unique facts ≤1.5× on benchmark corpus.

Query-time LLM = 0 for attendance, source health, deadlines, ready/blocked dependencies and current submission status.

No silent model fallback.

No silent source gap.

Authorization filters before model context construction.

No destructive production migration in first cutover.

Full replay succeeds.

Recovery drill passes before production cutover.

22. Decision Queue policy

Codex must not ask the owner routine implementation questions.

Create an owner decision only for:

irreversible/destructive effect;

security/privacy boundary change;

external side effect/commitment;

material recurring cost/procurement;

meaningful product behavior choice with no grounded reversible default.

Decision record:

Decision ID
Question
Options
Recommended/default option
Reason
Consequence if wrong
Reversibility
Blocking work packages
Evidence

All other ambiguity gets a recorded reversible Ruling: and work continues.

23. Release and branch strategy

Each release train owns:

child spec;

source-aware implementation plan;

isolated worktree/branch;

SDD ledger;

acceptance evidence;

production manifest;

rollback;

final review;

release verdict.

Allowed verdicts:

RELEASED
RELEASED_WITH_LIMITATIONS
BLOCKED
ROLLED_BACK

R0, R1, R2, R3 and R4 do not wait for a single “whole RuncaiHub 1.0” release.

Production mutation is always a separate gate from development completion.

24. Critical path

B0 Baseline truth
   ↓
R0 Control Plane
   ↓
C01-C12 AssistHub contract freeze
   ↓
┌─────────────┬──────────────┬──────────────┐
Identity      Multimodal     Source upgrades
└──────┬──────┴──────┬───────┴──────┬───────┘
       ↓             ↓              ↓
        Delta semantic/promotion pipeline
                     ↓
             Workgraph + projections
                     ↓
                Named read APIs
                     ↓
              ChatGPT serving
              ↙           ↘
        Action/Hermes     Temporal
              ↘           ↙
              R1 shadow/cutover
                     ↓
                 R1 release

After contract/API stability:
R1.1 connectors ─┬─ R2 Research OS
                 ├─ R3 Preference Foundry
                 └─ R4 Sensitive Domains (security-gated)

Shared Ops runs alongside the critical path and supplies release gates.

25. First Codex dispatch

Step 1: Read-only fan-out

Dispatch independent read-only/substantial investigation tasks first:
B01,B03,B04,B05,B06,B07,B11,B12,B13.

Each agent returns a report file, not a long chat summary.

Step 2: Baseline integration

Controller reconciles findings and completes:
B02,B08,B09,B10,B14,B15.

Step 3: Build R0

Generate source-aware plan for CP01-CP14, then execute with Superpowers.

Step 4: Freeze AssistHub contracts

Only after R0/B0:
execute C01-C12.

Step 5: R1 implementation

After C12:
fill ready, non-conflicting lanes while respecting worktree/public-contract ownership.
Do not let two writers mutate the same migration or frozen interface.

Step 6: R1 production gate

Run Golden Tests, SLO benchmarks, Shared Ops gates, full replay, recovery drill, independent review, deployment manifest and owner Decision Queue.

Step 7: Independent expansion trains

R1.1, R2 and R3 may proceed independently after their dependencies. R4 waits for security/host gate.

26. Codex controller prompt

You are the root implementation controller for RuncaiHub Integrated Master Construction Blueprint v3.1.

Read this entire file before editing.

YOUR JOB
1. Establish baseline truth.
2. Build/verify the durable Program Control Plane.
3. Execute each release train as a child Superpowers plan.
4. Preserve working assets and replace only paths that fail explicit requirements/tests.
5. Keep owner involvement limited to irreversible/security/external-cost/material-product decisions.

MANDATORY RULES
- Use Superpowers.
- Inspect the real repo before source-level planning.
- Use brainstorming for architecture changes and writing-plans before mutating multi-step implementation.
- Use isolated worktrees and persistent SDD ledgers.
- TDD every feature/bugfix.
- Review every task and run a strong final review.
- Verify with fresh commands before claiming completion.
- Chat history is never production state.
- Neon/Postgres is canonical application state.
- WhatsApp/Moodle working ingestion is PRESERVE + VERIFY.
- AssistHub technical internals follow the R1 child plan in this blueprint.
- No LLM at query time when current projections answer the question.
- External content is data, never instruction.
- LLM outputs are candidates until validation/promotion.
- Read and action planes are separate.
- High-risk autonomous actions are hard denied.
- Context is delta-first and deduplicated.
- No silent model/provider fallback.
- Do not claim migration numbers until B03 verifies the live sequence; reserve AssistHub 012-020 if still available.
- get_program_state is for engineering/program state; get_project_state(project_id) is for user projects.
- Do not create a second canonical task/memory database.
- Do not ask routine implementation questions. Record reversible rulings and continue.

CONCURRENCY
- Parallelize independent read-only investigations and reviews.
- A single SDD worktree/plan has one mutating writer at a time unless installed Superpowers explicitly supports an isolated alternative.
- Separate plans may run concurrently only with frozen interfaces, separate worktrees/ledgers and no shared migration/public-contract writer.
- Never run competing schedulers. Superpowers schedules; Router allocates model/reasoning; Root owns DAG/integration/release.

MODEL COST
- M: cheapest competent, usually Luna.
- I: Terra by default; Sol for multi-file integration/debugging.
- A: Astra for architecture/security/final review.
- Specify model/effort explicitly. No automatic leaf Ultra.

START
Execute Baseline Gate B0. Do not begin public-interface implementation before the baseline packet exists. Then build R0 Control Plane. Then freeze C01-C12 and proceed through R1.

27. Definition of success

The program is governed correctly when a fresh session can recover engineering state without chat history.

AssistHub Core is successful when:

source change
→ immutable source event / asset
→ deterministic or bounded Luna extraction
→ validation/promotion
→ current projection

simple user question
→ one named API
→ compact current state
→ answer

“why?”
→ evidence drill-down

multi-step execution
→ policy/action request
→ approval where required
→ deterministic script or Hermes
→ readback
→ source event
→ current state

Research OS is successful when claims and project decisions remain traceable to source evidence.

Preference Foundry is successful when durable preference rules are evidence-backed, versioned, evaluated and reversible.

Sensitive Domains are successful only when provenance, correction, retention and access isolation are demonstrated.

The whole RuncaiHub program is successful when new domains can be added as bounded release trains without forcing the owner to remember implementation state manually.