# AssistHub — current execution queue

Date: 2026-10-01

Architecture: [../architecture/LEAN_CORE.md](../architecture/LEAN_CORE.md)

This is the only default construction queue. The old v4 work-package ordering is historical. AH-001…AH-112 remains the full product scope in `docs/architecture/CAPABILITY_COVERAGE.md`; absence from this file never means a requirement was dropped.

## Current known state

Reconciled on 2026-09-26 from dated records in [../SERVER_STATE.md](../SERVER_STATE.md) and the area docs linked below; this is not a fresh live probe:

- Feishu/Lark → Hermes is configured for the approved personal user.
- Core deployment recorded 2026-09-23 22:24 +08: release `7326c7269b6b`, schema v7, 33 exposed tools covering tasks, waiting, events/scheduling, actions, context and reads (including `get_email_thread` and `get_moodle_assignments`).
- Moodle and attendance feed the Core through the spool/drain path.
- Legacy PostgreSQL/API/ops paths still serve active compatibility roles.
- WhatsApp is intentionally disabled pending its receive/reconnect problem.
- Google Calendar writeback is live (every 15 min). Gmail and Drive metadata are read every 15 min into the brief and `get_inbox`; Hermes reads Gmail/Drive/Calendar/Docs/Sheets in full on demand through its patched google-workspace skill; the full secretary transaction loop is not yet delivered.

Persona runtime deployment (2026-09-25), context configuration (2026-09-26) and remaining phone acceptance are tracked in [secretary](../areas/secretary.md); the maintenance assistant and its dated desktop acceptance (2026-09-24) are tracked in [SRE](../areas/sre.md). Google account/MCP access and Lark checks (2026-09-25) are tracked in [Google](../areas/google.md).

Re-observe before changing production.

## Current work streams

These are value/dependency streams, not mandatory microservices or separate review ceremonies.

### 1. Repository canonicalization
Status: done 2026-09-23. `assisthub` is the single control repository; `assisthub-attendance` and `runcaihub-infra` were archived, then deleted on 2026-09-24; docs are split into architecture / program / plans / history. See [../architecture/REPOSITORY.md](../architecture/REPOSITORY.md). Remaining cleanup is in [../plans/pending-decisions.md](../plans/pending-decisions.md).

Goal: one current architecture, one current queue, historical v4/baseline clearly demoted, monorepo/persona/Lark-card work consolidated.

Acceptance:
- current entry path is README → AGENTS → LEAN_CORE → NEXT;
- persona and D19 card decisions are present;
- historical documents cannot be mistaken for current construction authority;
- product scope remains intact;
- no production action is implied by repository cleanup.

### 2. Lark status card
Use existing Core/Ops health and capability data. Do not create a second health engine.

Deliver:
- functional view and engineering view over the same snapshot;
- schedule first in functional view;
- lifecycle/desired state/observation/display state separated;
- check time distinct from source data time;
- current-card update without notification spam;
- degradation/recovery event notifications with deduplication;
- explicit unknown/unavailable handling;
- stored current message/delivery state and stale-update protection;
- phone receipt checked separately from server-side send success.

Status: deployed according to the 2026-09-23 record: the status timer runs every 5 minutes, with a card sent and updated in place; notifications are limited to degradation/recovery. Core overview reports `data_updated_at` per source. Phone receipt acceptance remains separate and pending; server-side delivery does not close it.

### 2a. Daily brief
08:00 UTC+8 push to the private Lark chat via Core `get_brief` and `adapters/lark_status --brief`. The 2026-09-23 record includes the Core schedule in the brief and live Google Calendar projection (stream 5).

### 2b. Usage ledger producers
`adapters/usage_bridge` feeds Core's ledger from legacy PostgreSQL `ai_model_usage` and Hermes `session_model_usage` (systemd `assisthub-usage-{pg,hermes}`). DeepSeek prices stay "estimated" until confirmed. Direct reporting from each producer can replace the bridge later.

### 3. Minimum secretary state and named tools
Complete the remaining Deadline and evidence relationships around the existing Task / Event / Waiting state.

Status: the 2026-09-23 schema v7 deployment includes tasks (introduced in v3), waiting (v4), events/scheduling (v5), action payloads/receipts (v6) and context (v7). Task commands and reads are exposed to Hermes, and the brief lists overdue and due-today tasks. Waiting state and user-confirmed closure exist (stream 6). Still open: a separate Deadline object, evidence relationships (including events), waiting-to-task/evidence links, and the remaining follow-up/closure loop; existing event records do not complete all domain semantics.

Deliver in usable increments:
- brief, schedule, tasks, waiting;
- record/correct/complete/snooze commands through Core;
- unavailable vs empty vs unknown remain distinct;
- no arbitrary SQL from Hermes.

### 3a. Source deadlines as work
`sync_source_tasks` projects unsubmitted Moodle assignments into tasks (idempotent, `request_key` per assignment), follows their due dates, completes them when Moodle shows them submitted, and never re-opens what the user closed. `adapters/secretary_tick` runs it every 30 minutes and re-plans afterwards, so planning works on real work. The brief lists Moodle work under 作业 only, to avoid showing one assignment twice.

### 3b. Estimates and classes
`update_task` sets what planning needs on an open task (estimate_minutes, kind, earliest_start); without an estimate the planner assumes an hour and flags it. `sync_source_events` projects verified attendance codes for the next two weeks into FIXED class commitments, with the class length stated as assumed. The upkeep tick runs both before re-planning.

### 3c. Inferred timetable
`sync_timetable` reads the weekly pattern out of past verified attendance codes (at least three weeks, and the dominant slot for that class) and projects the coming two weeks. Those classes are SEMI_FIXED and each one states what it was inferred from, so they can be corrected without ceremony; a real code for the same slot always wins. This is what puts classes on the day's schedule before the week's codes are published.

### 4. Scheduling
Implement FIXED / SEMI_FIXED / MOVABLE rules, capacity, rolling replanning and stale-attempt fencing. Report overload when work cannot fit; do not invent availability from blank calendar space.

Status: live in Core schema v5 (`events`, `plan_runs`, task `kind`/`estimate_minutes`/`earliest_start`). `plan_schedule` places movable work only inside declared working windows under a daily cap, splits it into blocks with buffers, and returns what does not fit with the missing minutes. Re-planning replaces the previous run's unconfirmed future blocks and never moves a confirmed one; confirmed blocks also count as already booked. `record_event`, `confirm_event`, `cancel_event` and `get_schedule` are exposed to Hermes, and the brief's schedule section is now Core's own plan. Still open: SEMI_FIXED move proposals as an explicit flow. Google projection is recorded live since 2026-09-23 (stream 5).

### 5. Google Calendar projection
Stable mapping, idempotent create/update/cancel, write readback and drift handling. Apple remains display/consumption, not canonical state.

Status: `adapters/gcal_projection` is implemented and tested against a fake Google. It has stable content-keyed mapping, deterministic event ids (a retried insert adopts rather than duplicates), readback after every write, etag-based drift detection (phone edits and deletes are reported and left alone; `--adopt` re-takes ownership), and a minimal `calendar.app.created` scope with its own authorization helper. Live since 2026-09-23: authorized (one consent for Calendar, Gmail and Drive), first apply created 11 events with clean readback, timer enabled every 15 min. Gmail and Drive readers are live on the same credentials (`adapters/google_sources`, PR #44). Next: turn unanswered sent threads into waiting items with the user's agreement, and a Gmail draft path for followup_draft (still no send).

### 5a. Proposals and approvals
`stage_action` / `approve_action` / `execute_approved_action` (Core schema v6) carry anything the user should decide: moving a SEMI_FIXED commitment or a work block, and follow-up drafts. An approval is bound to the payload hash, so an edited proposal needs a new approval; FIXED commitments are never moved; and an action type with no implementation (the follow-up send path) refuses to execute instead of claiming success. `get_actions` feeds the brief's "等你决定" section.

### 6. Waiting / commitment / closure
Keep received/processing/supplement/completed distinct.

Status: waiting items are live in Core schema v4 (`waiting`, `waiting_events`) with `record_waiting`, `update_waiting` and `get_waiting` exposed to Hermes. A reply never closes an item by itself: `received` and `needs_more` stay open until the user says it is finished. `get_waiting` marks items with no movement for five days as `quiet`, and the brief lists overdue, quiet and just-received items. Still open: drafting the follow-up message itself (P2, approval-controlled) and linking waiting items to tasks/evidence. Draft follow-ups automatically where useful; external sends remain within P2/standing-permission rules.

### 7. Compatibility retirement
Retire old PostgreSQL/API/bridge paths only after remaining consumers, rollback needs and replacement health are explicit. No “cleanup” deletion of still-running dependencies.

### 8. AssistHub 2026-10-01 收敛工程
Status: approved design and active construction plan; product implementation, production deployment and seven-day measurement are not implied by the planning publication.

Entry: [../plans/2026-10-01-convergence/CONTROL.md](../plans/2026-10-01-convergence/CONTROL.md). Design: [DESIGN](../plans/2026-10-01-convergence/DESIGN.md). Work packages: [IMPLEMENTATION](../plans/2026-10-01-convergence/IMPLEMENTATION.md).

This is a convergence release, not another platform rewrite. It preserves the current functionality and focuses on three directions: API/runtime cost reduction by eliminating repeated work, stronger closure and authority boundaries, and evidence-based slimming after consumer census. The active work packages are C0-C7.

The 2026-09-29 Mimi upgrade plan has finished its role as the prior construction programme. Its files remain available for provenance until C0 extracts still-valid decisions and unresolved acceptance items, then archives them. It no longer has default construction authority.

C0 starts with current-document and runtime-fact reconciliation; C1 establishes repeatable tests; C2/C3 improve drift and usage truth. Independent local C4/C5 work may proceed once their own dependencies are met; the seven-day baseline is not a global stop. Sensitive-provider policy, suspending subscription write tools, shadow-chain disable/delete and second-mailbox expansion remain explicit pending decisions and are not authorized by this plan link.

## Frugal 机票比价（2026-09-27 历史进度）

`area/frugal` 新增 Core travel v8、五工具 adapter、Google/同程/Agoda公开搜索、公开活动/优惠核算、盯价与独立 frugal 同源人物。一次集中评审后的修复、最终检查、实际来源证据和回滚统一记录于[本地交付记录](../evidence/2026-09-27-frugal-local-delivery.md)。

真实飞书应用绑定、手机收件和线上盯价尚未验收；Agoda 直飞一成人经济舱已实测 supplier_quote，同程详情需登录；其他搜索 adapter 与本人券包整合仍有明确未实现范围。不能把目录、fixture、配置或本地提交称为线上闭环或全部渠道完成。当日用户后续已授权 VPS 和独立秘秘窗口上线，当时正在准备；当时 GitHub push/merge 仍未授权。

2026-09-29 P1 仅进行本地集成与回归，LIVE_PENDING；本包不部署、不真实发送、不创建 watch。当前事实以 P0 基线及本包验证为准。

## Ready queue outside the main streams

Share Intake (「转链接」) and the AI日报 bot below went live on 2026-09-23 (see `docs/SERVER_STATE.md`); the entries are kept for their design notes.

- Share Intake V1 (`adapters/share_intake/`, Core schema v7 context registry): a ChatGPT share link → Markdown + download link → DeepSeek proposals → confirm → Core. Deployed 2026-09-23, including the separate link-intake profile; dated checks cover snapshot/download and card delivery. Still open: a real button click through Hermes’s `card` skill and confirmation that writes Core. Deployment does not establish that end-to-end acceptance.

- AI日报 bot (`adapters/ai_daily/`): 橘鸦AI早报 pushed daily to a separate Lark bot, with its own Hermes profile for questions. Enabled 2026-09-23 after two test cards were confirmed on the phone; this is dated acceptance, not a new delivery check.

A capability may proceed in parallel when its expected result, inputs/sample data, dependencies and acceptance are sufficiently clear. Examples include research evidence records, school/admin deadlines, medical report indexing, real bill import, subscription renewal records, document/travel reminders and engineering resume/history.

Do not freeze an entire domain because one sub-feature is blocked.

## Verification policy

Use [../../AGENTS.md](../../AGENTS.md). In short:
- docs: diff/link/scope check;
- local behavior: affected regression/module tests;
- contracts: both sides + one cross-boundary smoke;
- persistence/permissions/external effects: keep negative/idempotency/recovery checks;
- unchanged areas are not repeatedly re-tested.

## Git and release

- `main` is the current repository development authority after canonicalization.
- Production components may remain pinned to older release commits; GitHub HEAD is not deployment truth.
- PR #5 is a frozen v4 implementation/evidence record, not the persistence direction.
- The seven unmerged `codex/v4-*` branches are archived (2026-09-23) as annotated tags `archive/codex/v4-*` on the same commits. The branches still exist; do not resume them as a construction path.
- Do not merge old branches by name alone. Preserve unique assets first, then retire references when safe.
- Repository publication and VPS deployment are separate approvals/actions.
