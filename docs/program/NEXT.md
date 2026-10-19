# AssistHub — current execution queue

Date: 2026-10-01; last corrected 2026-10-19

Architecture: [../architecture/LEAN_CORE.md](../architecture/LEAN_CORE.md)

This is the only default construction queue. The old v4 work-package ordering is historical. AH-001…AH-112 remains the full product scope in `docs/architecture/CAPABILITY_COVERAGE.md`; absence from this file never means a requirement was dropped.

## D0.2 disposition (2026-10-18)

**2026-10-19 用户更正：原 D0.2 的 R1–R7/I0 队列于 2026-10-12 退役；2026-10-18 起，以 vNext18 实质重启 D0.2 尚未完成的能力并进行修复。** 原退役记录见 [PR #269](https://github.com/mor765504-gif/assisthub/pull/269#issuecomment-6120624034) 和 [PR #284](https://github.com/mor765504-gif/assisthub/pull/284#issuecomment-6120622495) 的关闭说明；[Issue #275](https://github.com/mor765504-gif/assisthub/issues/275) 正文的旧暂停/恢复及窗口限额已过时，不覆盖本次决定。

验收仍以[固定 34 项原始矩阵](https://github.com/mor765504-gif/assisthub/blob/bd776c4cfe7812e1a8e31aafdf3a6f052ba0d7df/docs/plans/2026-10-06-release-convergence/closeout-20261009/CONTROL.md)为准。已合入成果和独有未合入资产保留；旧 `CANDIDATE` / `PRODUCT CODE NOT STARTED` 只描述原日期的阶段，不代表当前进度，也不证明 RC 已通过。

Do not restart the old R1-R7/I0 queue from its initial index. vNext18 是新的 run，按当前消费者、owner、工件/环境基线及证据接续并修复，不自动重开退役 PR，不回滚已合入成果。`CODE_INTEGRATED`、`RC_ACCEPTED`、`PRODUCTION_ACCEPTED` 互不替代；本次文档更正不额外授权部署或真实外发。

## vNext18 (2026-10-18 起)

vNext18 承接 D0.2 尚未完成的能力，按 18 个 PR 级工作包和两条 DAG 推进实质重启与修复；稳定范围、依赖、验收和截至 2026-10-19 的 PR 映射见 [vNext18 CONTROL](../plans/2026-10-18-vnext18/CONTROL.md)。本文件仍是唯一当前入口，CONTROL 是稳定计划页。

运行时账本为分支 `codex/vnext18-c0-20261018` 的 `work/vnext18/STATE.json`，由 C0 维护；不在计划页复制易变状态。截至 2026-10-19，S01 [#316](https://github.com/mor765504-gif/assisthub/pull/316)、S02 [#318](https://github.com/mor765504-gif/assisthub/pull/318)、B01 [#319](https://github.com/mor765504-gif/assisthub/pull/319) 已合入当前基线 `cf2780a65`；这三项合入不等于整轮 CODE_INTEGRATED 或后续验收通过。

## Current known state

Reconciled on 2026-09-26 from dated records in [../SERVER_STATE.md](../SERVER_STATE.md) and the area docs linked below; this is not a fresh live probe:

- Feishu/Lark → Hermes is configured for the approved personal user.
- Core deployment recorded 2026-09-23 22:24 +08: release `7326c7269b6b`, schema v7, 33 exposed tools covering tasks, waiting, events/scheduling, actions, context and reads (including `get_email_thread` and `get_moodle_assignments`).
- Moodle and attendance feed the Core through the spool/drain path.
- Legacy PostgreSQL/API/ops paths still serve active compatibility roles.
- WhatsApp is intentionally disabled pending its receive/reconnect problem.
- Google Calendar writeback is live (every 15 min). Gmail and Drive metadata are read every 15 min into the brief and `get_inbox`; Hermes reads Gmail/Drive/Calendar/Docs/Sheets in full on demand through its patched google-workspace skill; the full secretary transaction loop is not yet delivered.

Persona runtime deployment (2026-09-25), context configuration (2026-09-26) and remaining phone acceptance are tracked in [secretary](../areas/secretary.md); the maintenance assistant and its dated desktop acceptance (2026-09-24) are tracked in [SRE](../areas/sre.md). Google account/MCP access and Lark checks (2026-09-25) are tracked in [Google](../areas/google.md).

2026-10-01 additions (dated records, not a fresh probe; details in [SERVER_STATE](../SERVER_STATE.md#2026-10-01-refresh-c0-reconciliation)):

- Lean Core release `8600c41e4bec-closeout`, schema 16; the 2026-09-29 programme (P0–P9) was deployed, accepted on its limited real paths and frozen at 2026-10-01 11:05 +08 ([closeout record](../evidence/2026-09-30-closeout-live-status.md)). The school window (`assisthub-school`) runs separately.
- The `public-research` MCP consumer runs Luna High (`gpt-6-luna`, `openai-codex` subscription, dedicated OAuth) with a per-execution DeepSeek fallback on explicit quota/auth/bounded provider failure ([Luna record](../evidence/2026-10-01-luna-codex-execution.md), [intelligence README](../../adapters/intelligence/README.md)). This is current production behaviour, not an experiment. Five Hermes main profiles remain OpenRouter DeepSeek; school/flight/ebook were not switched. A real user Lark → research → reply end-to-end on this route has not been accepted.
- `assisthub-mail-watch` is enabled and running (since 2026-09-30) on its own DeepSeek env; its endpoint and data policy are unverified.

Re-observe before changing production.

## 并行工程工作流 vNext（2026-10-03 工程工具）

2026-10-19 按代码历史、[组件 README](../../engineering/parallel_control/README.md) 与[交付记录](../plans/2026-10-03-parallel-workflow-vnext/DELIVERY.md#final-code-delivery-p2p9--2026-10-04-c0-handed-to-claude-code)更正：P0–P9 已合入仓库范围（P1–P7 库、P8 CLI/入口、P9 合成故障验收与 dry-run），并非“未施工”。历史 `dd7a6131` 的 207/207 属于原基线，不能改标为当前实测。未绑定宿主时仍是 OBSERVE_ONLY；真实 launcher、原生多会话生命周期、生产入口强制接线及 pilot/生产启用未由这些提交证明。

[稳定工具计划](../plans/2026-10-03-parallel-workflow-vnext/CONTROL.md)仅覆盖开发侧工程工具，与 vNext18 产品修复 run 区分；当前任务仍从本文件进入。模型对照、真实宿主试行和生产操作保留各自授权与验收边界。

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
Since 2026-09-30 the brief is the 07:45 +08 Hermes cron job in the default profile (prompt [deploy/hermes/cron/morning-brief.md](../../deploy/hermes/cron/morning-brief.md)); it reads Core brief context and reconciles tasks/waiting against both mailboxes (`reconcile_mail`). The earlier 08:00 code-rendered push (`adapters/lark_status --brief`, `assisthub-lark-brief.timer`) is disabled with its unit files retained; its consumer census and removal belong to convergence C6, not to an exemption.

### 2b. Usage ledger producers
`adapters/usage_bridge` feeds Core's ledger from legacy PostgreSQL `ai_model_usage` and Hermes `session_model_usage` (systemd `assisthub-usage-{pg,hermes}`). DeepSeek prices stay "estimated" until confirmed. Direct reporting from each producer can replace the bridge later.

`adapters/intelligence` already reports directly: its `UsageSink` writes one Core usage record per real provider attempt (keyed by `attempt_id`). A Luna attempt is `provider=openai-codex`, `billing_mode=subscription`, `cost_status=unknown` (never priced from public API token rates); a DeepSeek fallback attempt in the same execution is a separate OpenRouter `api` record; one execution may carry several usage refs, and a final success does not erase earlier quota/failure attempts. Any bridge extension must not count these attempts a second time (convergence C3).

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

The 2026-09-29 Mimi upgrade plan has finished its role as the prior construction programme. C0 (2026-10-01) moved its still-valid decisions and open acceptance items to §9 below and archived the plan and the 2026-09-30 handover in [docs/history/2026-09-29-mimi-upgrade/](../history/2026-09-29-mimi-upgrade/). It has no construction authority.

Construction baseline: the plan was published at `e4d03749`; C0 reconciled against main `2e5fda1` (PR #132/#133, Luna subscription execution and its production activation). That Luna work, including the DeepSeek fallback, is current behaviour that convergence must preserve, not drift to undo.

2026-10-01 status: C0–C5 implemented and locally verified on branch `claude/fervent-dirac-pdv3fw`, C6 census recorded, C7 record in [convergence delivery](../evidence/2026-10-01-convergence-delivery.md); nothing deployed. C0 starts with current-document and runtime-fact reconciliation; C1 establishes repeatable tests; C2/C3 improve drift and usage truth. Independent local C4/C5 work may proceed once their own dependencies are met; the seven-day baseline is not a global stop. Sensitive-provider policy, suspending subscription write tools, shadow-chain disable/delete and second-mailbox expansion remain explicit pending decisions and are not authorized by this plan link.

### 8a. 秘秘 Lark UI（2026-10-02）

Status: **CODE_VERIFIED（2026-10-03，离线范围）**。功能 [PR #143](https://github.com/mor765504-gif/assisthub/pull/143) 已合并为 `88e392e6`；原始产品测试基线为 `2a3ccbd8`，后续修复基线见下。三项评审问题已修复；总控独立受影响验收 61 项通过、零跳过，保留旧基线 76 项及完整 patcher 回退证据。范围、缺口及回滚见[交付记录](../evidence/2026-10-02-lark-ui-delivery.md)。入口：[CONTROL](../plans/2026-10-02-lark-ui/CONTROL.md)、[IMPLEMENTATION](../plans/2026-10-02-lark-ui/IMPLEMENTATION.md)、[用户视觉原稿](../plans/2026-10-02-lark-ui/VISUAL_SPEC.md)。

共享 UI 代码由一个主要 worker 写入；复用 Hermes 现有进度、最终发送、card action 和文字入站链。保护收敛工程、机票展示及既有批准卡，不改 Core、人物卡、运行时模型路由或业务权限。交付一个功能 PR，按包 RED→GREEN、受影响回归和离线跨边界验收到 CODE_VERIFIED。

2026-10-03 最新发布：主线修复 `73b2368c` / PR #161，VPS精确backport `fc5476ae`，68项受影响/安装后E2E通过；仅独立测试群启用，未扩工作私聊。选择、重复点击、文字关闭、动态更新与两消息上限、跨进程恢复及禁用文字Light/Dark已实测。来源导航FAIL、真实工具失败警告未覆盖、旧卡缺原件及手机延期等缺口见[交付记录](../evidence/2026-10-02-lark-ui-delivery.md)。完整DEVICE_VERIFIED/USER_ACCEPTED/LIVE_VERIFIED仍未取得。

### 9. Carried over from the 2026-09-29 programme
Source: archived [programme](../history/2026-09-29-mimi-upgrade/CONTROL.md), [P9 delivery](../history/2026-09-29-mimi-upgrade/P9-DELIVERY.md), [handover](../history/2026-09-29-mimi-upgrade/HANDOVER-2026-09-30.md) and the [closeout record](../evidence/2026-09-30-closeout-live-status.md). Only what still binds or is still open is kept here.

Standing decisions:
- Runtime split: DS owns conversation and persona; Luna does defined, disposable semantic steps with host-selected read tools only; code/APIs do computation, state, authorization and receipts. Runtime Luna never gets shell, repository write, deploy or builder rights, and engineering work is not routed through it.
- No router/planner agent, global workflow engine, Redis/Kafka/Temporal or second SQLite source of truth. Core is the only canonical writer; no network/model/file I/O inside its transactions.
- Model or user text never constructs trusted owner/chat/request_key/material/source; users are never asked for internal identifiers.
- Do not use a proxy to evade a provider's regional restriction.
- A newer schema is never opened by older Core code; rolling back past a migration means restoring the pre-migration snapshot and losing later writes, so forward fixes are preferred. Rollback never deletes later business data, receipts, usage or delivered files.
- Frugal keeps its five tool names; pricing, ranking, taxes, stacking and thresholds are code decisions; `blocked` ≠ `no_inventory`; add one source at a time; no auto payment or booking.
- Ebooks: work / edition / file are separate; `access_kind` is not a copyright verdict; no shadow libraries; download limits (100 MiB, 5 redirects, 120 s, no private addresses). Downloading or uploading a book is not a learning grant.
- School learns only explicitly fed material; author view ≠ user preference ≠ active rule; the school profile has learning tools only. A formal skill needs user approval bound to its content hash; editing a candidate invalidates the approval; withdrawal uses the existing approval channel; a source rollback does not rewrite an approved skill head.
- Subscriptions: API usage ≠ balance; unproven `renewal_at` stays unknown; no auto-renewal.
- Budget exhaustion is not "no result"; retries are bounded; usage is never repaired by calling the model again.

Open acceptance items (code / production / user acceptance recorded separately):
- Frugal (P1): deployed; a real user Lark query plus card price check is still pending.
- Public research (P3): limited real repository path accepted; general web-search transport has no production implementation; real Lark → DS → research → reply on the Luna route not accepted.
- Ebooks (P4): public-domain PDF download/send/readback/open accepted; identity `uncertain`, completeness and device-opened `unknown`; Chinese samples / multiple-translation acceptance not done.
- School (P5/P6): four-page official material accepted as a learning record, not a full book; skill `hisho-meeting-materials` v5 approved and published; withdrawal/rollback not exercised live.
- Flight promotions (P7): public promotion discovery stays `unavailable`; no production wiring for intelligence source extraction.
- Subscriptions (P8): reminder projection deployed; no real user-confirmed subscription accepted.
- Smoke baseline: 48 PASS / 1 FAIL / 0 SKIP; the FAIL is 11 unknown-cost usage records, accepted by the user as a freeze exception — not zero-filled, not green.
- Luna route: real subscription quota exhaustion not observed (only injected); the subscription endpoint takes no request-level output cap; two related tests fail on the original `e4d03749` baseline as well (`test_profile_fragments_use_the_narrow_tool_allowlists`, `test_pdf_conversion_cached_idempotent_text_only_selected_unit`) — classified in convergence C1.
- P9 residual risk: a process with the same UID could forge a turn until the gateway has a dedicated credential; status unknown.
- OpenRouter DeepSeek pricing in the usage bridge is still `estimated`; the OpenRouter closed-model appeal outcome is unknown.
- Morning-brief user decisions still open from the handover: BTW3201 guest lecture (10/2) keep or delete; 10/21 travel-insurance briefing add or not; hotel comparison is not in the repository (new project or not).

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
