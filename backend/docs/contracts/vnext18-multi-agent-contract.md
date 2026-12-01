# VNext18 Canonical Multi-Agent Identity Contract & Hermes Audit Spec

- **Status**: Frozen Contract (WP-0B)
- **Contract Version**: `mimi-ui/1` (Multi-Agent Collaboration Extension)
- **Scope**: Authoritative cross-layer identity, status mapping, SSE event schema, tool classification, history readback, and runtime enablement audit across:
  - Backend Orchestration: `deploy/hermes/plugins/mimi_orchestration/{__init__.py,gateway.py,runtime.py,console_projection.py,contracts.py}`
  - Runtime Composition & Run Control: `deploy/mimi_cli/{mimi_product_runtime.py,mimi_run_control.py,payload.py,mimi_context_features.py,mimi_execution.py}`
  - Server Chat Adapter: `frontend/server/features/target_role/feature.py`, `frontend/server/features/gu_renderer/feature.py`
  - Web Projection & Workshop: `frontend/web/shared/chat/{activity-projector.js,mimi-ui-events.js,session.js,send.js}`, `frontend/web/shared/workshop/{workers.js,tasks.js,beam.js}`, `frontend/web/features/target_role/{activity-panel.js,feature.js}`, `frontend/web/shell/{prototype.js,mascot-motion.js}`
  - Apple Native Client: `ios/Mimi/{NativeChatAPI.swift,NativeChatStore.swift,NativeChatScreen.swift}`

---

## 1. Canonical Task / Worker Identity Payload (`mimi-ui/1`)

All live SSE frames (`collab.*`) and persisted history readback blocks (`collab_runs` / `ui.record.blocks`) MUST project each task/worker node into the canonical `mimi-ui/1` identity payload below. Values that are absent in authoritative store records remain `null` / `undefined` (never fabricated; e.g. missing `model` stays `null` per `console_projection.py#L392` and `workers.js#L31`).

### 1.1 Canonical Schema

| Field | Type | Required | Source / Semantics |
| --- | --- | --- | --- |
| `task_id` | `string` | Yes | Durable orchestration task ID (`runtime.py#L498,519`); primary task key. |
| `attempt_id` | `string \| null` | Yes (nullable when queued) | Current execution attempt ID (`runtime.py#L1799`, `console_projection.py#L410,492`). |
| `run_id` | `string` | Yes | Active or originating chat/Hermes run ID (`mimi_run_control.py#L286`, `activity-projector.js#L845`). |
| `parent_task_id` | `string \| null` | Yes (nullable for roots) | Parent orchestration task ID for tree lineage (`gateway.py#L65`, `console_projection.py#L412,483`, `tasks.js#L35`). |
| `agent_id` | `string \| null` | Yes (nullable before bind) | Concrete executor/runtime identity (`activity-projector.js#L865,1166-1176`, `native_ref.runtime`). |
| `seat_id` | `string \| null` | Yes (nullable) | Authorized seat/profile identifier (`gateway.py#L592-594`, `console_projection.py#L376,413,437`). |
| `agent_name` | `string \| null` | Yes (nullable) | Human-readable seat/agent label (`activity-projector.js#L868-870,1248`, `target_role/feature.py#L299`). |
| `model` | `string \| null` | Yes (nullable) | Execution binding model ID (`console_projection.py#L392`, `workers.js#L31`); `null` renders as `模型未知` / `Model unknown`. |
| `status` | `string` | Yes | Canonical status enum (§2): `idle \| thinking \| running \| done \| blocked \| wait_auth \| sleeping \| cancelled`. |
| `summary` | `string \| null` | No | Concise single-line human summary, secret-stripped (`activity-projector.js#L851-854`, `console_projection.py#L175-179`, max 240 chars in console projection). |
| `detail` | `string \| null` | No | Extended activity/failure/takeover detail (`console_projection.py#L175`, `tasks.js#L255-268`), secret-stripped. |
| `progress` | `string \| null` | No | Observed progress label (e.g. `#1/3 · 2 tools`, `activity-projector.js#L871-873,1212-1222`). |
| `completed_count` | `integer \| null` | No | Count of terminal-satisfied child/plan tasks (`goal_satisfied == true` / `done`). Never synthesized without task tree facts. |
| `total_count` | `integer \| null` | No | Total tasks in the `run_id` / `collab_runs` plan DAG. |
| `avatar_spec` | `object \| null` | No | Neutral/role visual descriptor `{ kind, id, icon_id?, asset_id?, expression?, state? }` (§1.3). |
| `updated_at` | `number \| string \| null` | Yes (nullable) | Epoch seconds/ms or ISO timestamp of latest observed event (`console_projection.py#L182-185`, `activity-projector.js#L1556-1558`). |

### 1.2 Exact Fallback Precedence for Legacy Payloads

When projecting legacy `subagent.*`, `tool.status`, `activity.*`, or `console_projection` payloads that omit canonical fields, consumers MUST resolve in the following strict order:

1. **Canonical Activity / Worker Key (`activity_id` / identity precedence)**:
   - Explicit canonical key: `subagent_id` (if prefixed/mapped) -> `activity_id` -> `attempt_id` -> `task_id`.
   - Exact existing `ActivityProjector._consumeSubagentPayload` resolution order (`frontend/web/shared/chat/activity-projector.js#L1160-1198`):
     1. `rawSubagent.activity_id` (verbatim)
     2. `subagent:${rawSubagent.subagent_id}`
     3. `rawSubagent.attempt_id`
     4. `rawSubagent.native_ref.execution_id`
     5. `subagent:${delegation_id}:${task_index}` (when `Number.isInteger(task_index)`)
     6. `subagent:${delegation_id}`
     7. `subagent:${child_session_id}`
     8. `${run_id}:subagent:${task_index}`
     9. `${run_id}:agent:${agent_id || 'external'}`
   - For orchestration tasks (`collab.*` & `console_projection.py`): primary task identity is `task_id`; worker row identity is `attempt_id` (`workers.js#L15` `id: w.attempt_id, pkg: w.task_id`); chat activity key is `collab:${task_id}:${attempt_id || 'pending'}` (or `subagent:${subagent_id}` when bridged from legacy `subagent.*`).
2. **`agent_id`** (`activity-projector.js#L1166-1176,1931-1943`):
   - `subagent_id` -> `agent_id` -> `runtime` -> `id` -> `native_ref.runtime` -> `child_session_id` -> `oar_runtime` -> `model` -> `safePayload.agent_id`.
3. **`seat_id`**:
   - `seat_id` -> `seat` (`workers.js#L17`, `console_projection.py#L413,437`) -> `execution_profile_ref` (`console_projection.py#L376`) -> `executor` (`workers.js#L17`) -> `runner_ref` (`tasks.js#L37`) -> `agent_id`.
4. **`agent_name`**:
   - `agent_name` (`activity-projector.js#L1248`) -> `seat_name` -> `name` -> `seat_id` -> `agent_id`.
5. **`model`**:
   - `execution_binding.model` (`console_projection.py#L392`) -> `worker.model` (`workers.js#L31`) -> `safePayload.model` -> `null`.
6. **`summary` & `detail`**:
   - `summary`: `result_capsule.summary` -> `summary` -> `activity` -> `login_prompt` -> `prompt` -> `preview` -> `goal` (`activity-projector.js#L1204-1210,1953-1968`, `console_projection.py#L175`).
   - `detail`: `detail` -> `takeover.reason` / `takeover.prompt` -> `failure.error` -> `cancellation.reason` -> `goal` (`console_projection.py#L175`, `workers.js#L53-56`).
7. **`progress`**:
   - Explicit string `progress` -> `#${task_index + 1}/${task_count}` (when `task_count > 1`) + `${tool_count} tools` (`activity-projector.js#L1212-1222`) -> `${completed_count}/${total_count}` (only when `total_count > 0`).
8. **`updated_at`**:
   - `finished_at` -> `observed_at` -> `occurred_at` -> `envelope.timestamp` -> `payload.timestamp` -> `envelope.ts` -> `payload.ts` (`activity-projector.js#L1556-1558`, `console_projection.py#L182-185`).

### 1.3 `avatar_spec` & VNext18 Visual Boundary

Per VNext18 `DESIGN_REFERENCE §4` (`docs/plans/2026-11-28-v18-ios-testflight-motion/V18_ACCEPTANCE.md#L11,14` and `frontend/web/shell/mascot-motion.js#L1-3`), visible Dango/Wanzi mascot faces and animated face assets are retired from the product UI in favor of neutral functional icons, role emblems (`frontend/web/shell/prototype.js#L14,38-69,265` `mimiEmblem`, `conductor`, `ROLE_ICONS`), and existing role assets (`frontend/web/assets/mimi/manifest.json`: `default`, `law`, `sec`, `search`, `lit`, `fix`, `finance`, `report`, `workshop`).

`avatar_spec` MUST therefore carry non-secret visual metadata without requiring animated mascot assets:

```json
{
  "kind": "seat | mimi | conductor | external_agent",
  "id": "research",
  "icon_id": "i-dept-research",
  "asset_id": "report",
  "expression": "thinking",
  "state": "thinking"
}
```

- `kind`: `'seat' | 'mimi' | 'conductor' | 'external_agent'`.
- `icon_id`: symbol ID from `prototype.js#L14,17` (`i-dept-fin`, `i-dept-law`, `i-dept-sec`, `i-dept-research`, `i-nav-find`, `i-nav-lib`, `i-nav-maint`, `i-nav-tasks`) or `shared/icons/resolve.js` provider ID.
- `asset_id`: optional static asset ID from `frontend/web/assets/mimi/manifest.json` (`default`, `law`, `sec`, `search`, `lit`, `fix`, `finance`, `report`, `workshop`).
- `expression`: compatibility token from `AGENT_STATE_EXPRESSIONS` / `MOOD` (§2). Renderers following `DESIGN_REFERENCE §4` use `status` + `icon_id` + status indicator dot/ring rather than animated mascot faces.

---

## 2. Canonical Status Enum & Cross-Layer Mapping Table

### 2.1 Canonical Status Vocabulary

The canonical Multi-Agent UI status enum has 8 states:

`idle | thinking | running | done | blocked | wait_auth | sleeping | cancelled`

### 2.2 Grounded Codebase Observations on Expression & Backend States

1. **Backend `mimi_orchestration` states** (`deploy/hermes/plugins/mimi_orchestration/runtime.py`, `console_projection.py`):
   - Task `disposition`: `OPEN`, `SATISFIED`, `CANCELLED`, `FAILED`, `FAILED_ACCEPTANCE` (`runtime.py#L521,602,647,719,777-779`).
   - Projected task `state` (`console_projection.py#L475-487`): `NATIVE_OPEN`, `NATIVE_SATISFIED`, `NATIVE_AWAITING_QUIET`, `NATIVE_CANCELLED`, `NATIVE_FAILED`, `NATIVE_UNKNOWN`.
   - Attempt `phase` (`console_projection.py#L194,405-408`, `runtime.py#L1814,1925-1981`): `RESERVED`, `BOUND`, `STARTING`, `RUNNING`, `STOPPING`, `TERMINAL`, `RECONCILING`, `UNKNOWN` (plus `worker_state = 'AWAITING_QUIET'` when `phase == 'TERMINAL'` and `quiet == False` at `console_projection.py#L408`).
   - `waiting_reason` / `repair_needed.kind` (`runtime.py#L38-54,1138-1173`, `console_projection.py#L14-31`): `WAIT_DEPENDENCY`, `WAIT_RESOURCE`, `WAIT_HOLD`, `WAIT_ENVIRONMENT`, `WAIT_CAPABILITY`, `WAIT_PROVIDER`, `WAIT_INPUT`, `waiting_user` / `WAIT_USER`, `waiting_auth` / `WAIT_AUTH` / `AUTH_REQUIRED`, `waiting_takeover` / `WAIT_TAKEOVER`, `RECONCILING`, `UNKNOWN`, `deadline_exceeded`, `result_verification_failed`, `acceptance_failed`, `effect_class_blocks_auto_retry`.
2. **Wanzi / Mimi Expression Registry (`AGENT_STATE_EXPRESSIONS` vs `MOOD`)**:
   - **Audit Finding**: `AGENT_STATE_EXPRESSIONS` does **not** currently exist as an exported symbol in `frontend/` or `ios/`. `frontend/web/shell/prototype.js#L137,792` defines `MOOD` (`idle`, `thinking`, `searching`, `listening`, `writing`, `waiting`, `found`, `done`, `sleeping`) and `st` (`ok`, `busy`, `rest`, `bad`), while `mascot-motion.js#L1-3` explicitly removed Dango/Wanzi mascot face motion per `DESIGN_REFERENCE §4`.
   - **Contract Freeze**: `WP-2D` / UI consumers that expose `AGENT_STATE_EXPRESSIONS` (for compatibility metadata, `avatar_spec.expression`, or status-badge projection) MUST map the 8 canonical statuses onto the exact keys below without reintroducing animated Dango faces.

### 2.3 Cross-Layer Status Mapping Table

| Backend `mimi_orchestration` State (`disposition` / `phase` / `waiting_reason` / `repair_needed`) | Canonical Multi-Agent Status | `ActivityProjector` Status (`activity-projector.js#L26-33`) | `AGENT_STATE_EXPRESSIONS` / `MOOD` (`prototype.js#L137`) | Workshop `laneOf` (`tasks.js#L88-139`) & `projectWorkers` (`workers.js#L4-35`) | Chinese UI Label | English UI Label |
| --- | --- | --- | --- | --- | --- | --- |
| `OPEN` + `current_attempt == None` + `waiting_reason in (None, 'WAIT_DEPENDENCY', 'WAIT_RESOURCE')` (or `PLANNED` / `READY`) | `idle` | `running` (only if `run.queued` active) or omitted until admitted | `idle` (`MOOD.idle`: `在` / `var(--ok)`) | `laneOf`: `kind: 'queue'`, `at: -1` (`待派出` / `排队，等依赖`); `workers`: `RESERVED` (`已预留`) | 待派出 / 就绪 | Ready / Idle |
| `OPEN` + `phase in ('RESERVED', 'BOUND', 'STARTING')` or `reasoning.summary` streaming | `thinking` | `running` | `thinking` (`MOOD.thinking`: `在想` / `var(--busy)`) | `laneOf`: `kind: 'run'`, `at: 0..1` (`刚派出，正在启动`); `workers`: `STARTING` (`启动中`) | 在想 / 启动中 | Thinking / Starting |
| `OPEN` + `phase == 'RUNNING'` (`quiet == False`, `stop_requested == False`) or `NATIVE_AWAITING_QUIET` / `AWAITING_QUIET` (`phase == 'TERMINAL'`, `quiet == False`) | `running` | `running` | `running` -> `MOOD.writing` / `searching` (`在写` / `var(--busy)`) | `laneOf`: `kind: 'run'`, `at: 1` (`在做`) or `kind: 'wait'`, `at: 1..2` (`等待静默确认` / `写完了，等总控收结果`); `workers`: `RUNNING` (`在跑`) / `wait` | 运行中 / 在做 | Running / In progress |
| `SATISFIED` (`quiet == True` or `attempt == None`) / `ACCEPTED` / verified `Delivery` | `done` | `completed` | `done` (`MOOD.done`: `好了` / `var(--ok)`) | `laneOf`: `kind: 'done'`, `at: 2..5` (`原生结果已验证` / `已验收` / `已交付`); `workers`: `EXITED` (`已退出`) | 已完成 / 已交付 | Done / Delivered |
| `FAILED` / `FAILED_ACCEPTANCE` / `phase == 'FAILED'` / `waiting_reason in ('WAIT_CAPABILITY', 'WAIT_ENVIRONMENT', 'WAIT_PROVIDER', 'WAIT_INPUT', 'RECONCILING', 'UNKNOWN')` / `repair_needed` failure | `blocked` | `failed` (explicit failure) or `unknown` (`RECONCILING` / `UNKNOWN`) | `blocked` -> `MOOD.waiting` / `st: 'bad'` (`var(--bad)`) | `laneOf`: `kind: 'bad'`, `at: 1..4` (`等待处理` / `卡住了，等你定要不要重派` / `验收未通过`); `workers`: `FAILED` (`失败 · 退出已确认`) / `UNKNOWN` (`UNKNOWN · 仍占资源`) | 卡住 / 需处理 | Blocked / Needs action |
| `waiting_reason in ('waiting_auth', 'WAIT_AUTH', 'AUTH_REQUIRED', 'waiting_user', 'WAIT_USER', 'waiting_takeover', 'WAIT_TAKEOVER')` or `repair_needed.kind in ('waiting_auth', 'auth_required', 'routine_auth_required', 'waiting_user', 'waiting_takeover')` | `wait_auth` | `waiting_user` | `wait_auth` -> `MOOD.waiting` (`等你点头` / `var(--ink-2)`) | `laneOf`: `kind: 'bad'`, `at: 1` (`等待处理`) + `takeover.pending == true` (`tasks.js#L265`, `workers.js#L56`) | 等待授权 / 等你操作 | Waiting for auth / input |
| `admission_held == True` / `waiting_reason == 'WAIT_HOLD'` / `DEFERRED_QUIET_HOURS` (`runtime.py#L85,1838`) | `sleeping` | `waiting_user` (if paused for user) or `unknown` (cold restore) | `sleeping` (`MOOD.sleeping`: `在休息` / `var(--rest)`) | `laneOf`: `kind: 'hold'`, `at: -1..2` (`暂停新尝试` / `暂停新尝试，当前尝试继续`); `workers`: `admission_held: true` | 暂挂 / 休息中 | On hold / Sleeping |
| `stop_requested == True` / `disposition == 'CANCELLED'` / `phase in ('STOPPING', 'CANCEL_REQUESTED', 'CANCELLED')` | `cancelled` | `cancelled` | `cancelled` -> `MOOD.sleeping` / `st: 'rest'` (`var(--rest)`) | `laneOf`: `kind: 'hold'`, `at: -1..2` (`停止请求已记录，等待静默` / `停止请求已记录，静默已确认` / `已停止`); `workers`: `CANCEL_REQUESTED` / `CANCELLED` (`已停 · 退出已确认`) | 正在停止 / 已取消 | Stopping / Cancelled |

> **Fail-Closed Rule**: `UNKNOWN`, `RECONCILING`, and `TERMINAL` with `quiet == False` (`AWAITING_QUIET`) MUST NEVER be mapped to `idle` or `done` (`gateway.py#L115`, `workers.js#L43-44`, `activity-projector.js#L2285-2286`).

---

## 3. Canonical Chat SSE Event Types (`mimi-ui/1`) & Tool Classification

### 3.1 Canonical Envelope (`mimi-ui/1`)

Every SSE frame on `POST /api/features/target_role/sessions/<id>/chat/stream` and `GET /api/features/target_role/sessions/<id>/runs/<run_id>/events` adheres to the `mimi-ui/1` envelope (`frontend/web/shared/chat/mimi-ui-events.js#L233-244`):

```json
{
  "contract": "mimi-ui/1",
  "type": "collab.task.updated",
  "session_id": "<effective_session_id>",
  "origin_session_id": "<origin_session_id>",
  "message_id": "<stream_message_id>",
  "run_id": "<run_id>",
  "state_revision": "1",
  "seq": 12,
  "payload": {
    "task_id": "...",
    "attempt_id": "...",
    "run_id": "...",
    "parent_task_id": null,
    "agent_id": "...",
    "seat_id": "...",
    "agent_name": "...",
    "model": null,
    "status": "running",
    "summary": "...",
    "detail": null,
    "progress": "1/3",
    "completed_count": 1,
    "total_count": 3,
    "avatar_spec": { "kind": "seat", "id": "research", "icon_id": "i-dept-research", "expression": "running", "state": "running" },
    "updated_at": 1764592100.12
  }
}
```

### 3.2 Canonical Collaboration SSE Event Types

In addition to existing `UI_EVENT_TYPES` in `frontend/web/shared/chat/mimi-ui-events.js#L7-17` (`turn.started`, `text.delta`, `genui.block`, `genui.state`, `tool.status`, `auth.required`, `browser.handoff`, `turn.completed`, `turn.failed`), `mimi-ui/1` freezes four canonical multi-agent collaboration event types:

| Event `type` | Trigger | Required Payload Fields | Compatibility / Projector Behavior |
| --- | --- | --- | --- |
| `collab.plan` | `mimi_submit_plan` accepted or plan snapshot hydrated | `run_id`, `total_count`, `completed_count`, `tasks[]` (each conforming to §1.1), `updated_at` | Creates/updates the Multi-Agent Card plan container and initializes each task item in `ActivityProjector` (`type: 'external_agent'`). |
| `collab.task.updated` | Task requirement/dependency/disposition transition (`mimi_amend_task`, `mimi_append_context`, `mimi_stop_task`, `mimi_resume_task`, admission hold/release) | Canonical §1.1 payload (`task_id`, `status`, `run_id`, `updated_at`, optional `attempt_id`, `summary`, `detail`, `completed_count`, `total_count`) | Upserts the task row keyed by `collab:${task_id}` / `attempt_id` without duplicating rows. Maps `status` via §2.3. |
| `collab.worker.status` | Attempt lifecycle / execution telemetry (`execution_started`, `activity_updated`, `step_observed`, `waiting_takeover`, `waiting_auth`, `execution_finished`, `execution_quiet`) | Canonical §1.1 payload (`task_id`, `attempt_id`, `run_id`, `agent_id`, `seat_id`, `model`, `status`, `updated_at`, optional `progress`, `avatar_spec`) | Updates worker row status/progress/model/avatar; equivalent to `subagent.*` (`subagent.started`, `subagent.progress`, `subagent.tool`, `subagent.complete`, `subagent.failed`, `subagent.cancelled`) which remain supported aliases in `ActivityProjector._consumeSubagentPayload` (`activity-projector.js#L1157-1256,1840-1863`). |
| `collab.completed` | All plan tasks settled (`done \| blocked \| cancelled`) or parent turn orchestration summary finalized | `run_id`, `status` (`done \| blocked \| cancelled`), `completed_count`, `total_count`, `tasks[]` (optional final snapshot), `updated_at` | Settles any non-terminal items in the plan to their authoritative terminal state (`completed \| failed \| cancelled \| unknown`) without reopening settled tasks. |

**Backward Compatibility with `subagent.*`**:
- Legacy `subagent.spawn_requested`, `subagent.start`, `subagent.started`, `subagent.progress`, `subagent_progress`, `subagent.tool`, `subagent.text`, `subagent.complete`, `subagent.completed`, `subagent.failed`, `subagent.cancelled` (`activity-projector.js#L153-165,1840-1863`) MUST continue to be accepted by `ActivityProjector` and normalized into the same `external_agent` activity / Multi-Agent Card item using the §1.2 fallback order (`subagent_id -> activity_id -> attempt_id -> task_id`).
- Hidden CoT event `subagent.thinking` (`activity-projector.js#L92,270`) MUST remain suppressed.

### 3.3 Exact `mimi_orchestration` Tool Classification (`activity-projector.js`)

In `deploy/hermes/plugins/mimi_orchestration/__init__.py#L9-20` and `gateway.py#L26-34`, tools are registered with name `'mimi_' + method` under `toolset='mimi_orchestration'` (also listed in `plugin.yaml#L4-12`).

> **Audit Defect**: `frontend/web/shared/chat/activity-projector.js#L672,687` currently matches `mimi_orchestration_<method>` and bare `<method>`, **missing the actual `mimi_<method>` tool names**.

`classifyActivityType(payload)` MUST classify every `mimi_orchestration` tool cleanly as follows:

| Registered Tool Name (`__init__.py#L14-23`) | Canonical `ActivityType` (`activity-projector.js#L11-24`) | Notes |
| --- | --- | --- |
| `mimi_submit_plan` | `external_agent` | DAG submission (`gateway.py#L27,110`); triggers/updates `collab.plan`. |
| `mimi_amend_task` | `external_agent` | Requirement revision update (`gateway.py#L28,111`). |
| `mimi_append_context` | `external_agent` | Durable context attachment (`gateway.py#L29,112`). |
| `mimi_stop_task` | `external_agent` | Stop intent + generation fence (`gateway.py#L30,113`). |
| `mimi_resume_task` | `task_recovery` | Explicit continuation after reconciliation (`gateway.py#L31,114`); matches line 672 intent. |
| `mimi_status` | `external_agent` | Read detailed task/attempt/delivery state (`gateway.py#L32,115`). |
| `mimi_list_tasks` | `external_agent` | Read-only task tree snapshot (`gateway.py#L33,116`). |
| `mimi_mcp_app_read` | `mcp` | Read-only MCP App view registered on `toolset='mimi_orchestration'` (`__init__.py#L21-35`); NOT an orchestration task command. |

Required regex update in `activity-projector.js`:
- `task_recovery` (`L672`): `/^(resume_task|mimi_resume_task|mimi_orchestration_resume_task|recover_task|task_recovery)$/`
- `external_agent` (`L687`): include `mimi_(?:submit_plan|amend_task|append_context|stop_task|status|list_tasks)` alongside `mimi_orchestration_(?:...)` and bare legacy names.

---

## 4. History Readback & Non-Destructive Reload Contract

### 4.1 Readback Transport (`GET /api/features/target_role/sessions/<id>/messages`)

`ChatService.history` (`frontend/server/features/target_role/feature.py#L374-386,1140`) is the sole readback authority for both Web (`ChatSession.restore` in `session.js#L509`) and iOS (`NativeChatStore.history` in `NativeChatStore.swift#L152-156` + `NativeChatAPI.historyMessages` in `NativeChatAPI.swift#L189-258`).

To restore the full Multi-Agent Card after stream completion, session switching, or full page/app reload **without re-executing tools**, the `GET .../messages` response MUST embed persisted orchestration state via either or both of:

1. **`collab_runs` projection** (top-level `collab_runs` map keyed by `run_id` on the `/messages` response and/or `row.display_metadata.mimi_collab_runs_v1` / `row.collab_runs` on the originating `assistant` row):
   ```json
   {
     "session_id": "<effective_session_id>",
     "origin_session_id": "<origin_session_id>",
     "collab_runs": {
       "<run_id>": {
         "run_id": "<run_id>",
         "session_id": "<effective_session_id>",
         "origin_session_id": "<origin_session_id>",
         "status": "done",
         "completed_count": 2,
         "total_count": 2,
         "updated_at": 1764592150.4,
         "tasks": [ /* §1.1 canonical Task/Worker payloads */ ]
       }
     },
     "data": [ /* message rows */ ]
   }
   ```
2. **Core `ui.record.blocks` / `gu_renderer` card persistence** (`NativeChatAPI.swift#L217-220`, `frontend/server/features/gu_renderer/feature.py`, `frontend/web/features/target_role/activity-panel.js#L574`):
   - When an assistant turn carries a persisted `ui.record` (`gu_renderer`), structured blocks (`block.type === 'collab_card'` or projected GenUI blocks) carry immutable `run_id`, `tasks[]`, `completed_count`, `total_count`, and `native_identity: 'verified'`.
   - `NativeChatAPI.message(_:)` (`NativeChatAPI.swift#L217-220`) reads `row["ui"]["record"]["blocks"]` directly; extending `MimiChatMessage` to decode `collab_runs` / `collab_card` blocks enables native iOS parity without touching tool execution.

### 4.2 Non-Destructive Reload & Reconciliation Invariants

1. **Zero Tool Re-Execution**: `GET .../messages` projects exclusively from persisted Hermes session rows, `mimi_orchestration` SQLite tables (`tasks`, `attempts`, `events`, `results` scoped to `principal_ref` + `scope_ref` + `ui26_turn_ref` per `mimi_workshop.py#L93-126` and `gateway.py#L341-373`), and Core `gu_renderer` records. It MUST NOT invoke model turns or re-run tools.
2. **Fail-Closed Status on Cold Reload (`activity-projector.js#L2269,2418-2421`)**:
   - Persisted tool/subagent rows without a live confirmed `collab_runs` snapshot or `/v1/runs/<id>` readback MUST NEVER remain stuck as `running` spinners; unresolved rows settle to `unknown` (`outcome unknown`).
   - Conversely, when authoritative `collab_runs` projection proves an active background worker (`attempt.phase in ('BOUND','RUNNING','STOPPING')` and `quiet == False`), the Multi-Agent Card restores that worker as `running` / `thinking` / `cancelled` (stopping) truthfully because background workers survive client disconnect (`console_projection.py#L570` `disconnect_policy: 'client_disconnect_preserves_workers'`, `mimi_run_control.py#L248-250`).
3. **Terminal State Dominance (`activity-projector.js#L1650-1658`, `session.js#L310-312,644-647`)**:
   - Once a `run_id` or `task_id` reaches a strict terminal status (`done` / `completed`, `cancelled`, `blocked` / `failed`), subsequent `restore()` calls or late SSE deltas MUST NOT regress it back to `running` or `idle`.
4. **Lineage & Scope Isolation (`session.js#L285-287,511-513`, `gateway.py#L341-353`)**:
   - Both live `collab.*` frames and `collab_runs` readback MUST verify `(origin_session_id, session_id)` lineage and `(principal_ref, scope_ref)` ownership before hydrating UI state; cross-session or cross-profile payloads are rejected/ignored.
5. **Dual-Source Deduplication (`activity-projector.js#L2378-2391`)**:
   - When `GET .../messages` returns both `tool_calls` (e.g., `mimi_submit_plan`) and `collab_runs`, `ActivityProjector.restore` MUST reconcile by `task_id` / `attempt_id` / `call_id` so reload never renders duplicate cards for the same run.

---

## 5. Runtime Enablement Gap Checklist (`WP-2A`, `WP-2B`, `WP-2D`)

### 5.1 `WP-2A`: Product Runtime, Config Projection & Tool Classification

- [ ] **Critical Gap — `platform_toolsets['api_server']` missing in `deploy/mimi_cli/mimi_product_runtime.py`**:
  - *Observed*: `mimi_product_runtime.py#L138-155` sets `mimi_orchestration.enabled = True`, `environments.work`, `execution_profiles.inherit`, `resource_capacities.cpu = 1`, copies `mimi_orchestration` into `hermes-home/plugins/`, and appends `'mimi_orchestration'` to `plugins.enabled`. `mimi_context_features.py#L15,271,327-328` also enables plugin `'mimi_orchestration'` in `plugins.enabled`. However, **neither module populates `projection['platform_toolsets']['api_server']` with `'mimi_orchestration'`**.
  - *Impact*: `deploy/gha/mimi-vnext-deploy.sh#L239` verifies `"mimi_orchestration" in _get_platform_tools(c, "api_server")`; without `'mimi_orchestration'` in `platform_toolsets['api_server']`, `api_server` chat turns do not expose `mimi_submit_plan`..`mimi_list_tasks` to the agent.
  - *Fix*: In `mimi_product_runtime.py` (when projecting `config.yaml`), ensure `projection.setdefault('platform_toolsets', {}).setdefault('api_server', [])` includes `'mimi_orchestration'` (preserving existing entries without overwriting user/catalog toolsets).
- [ ] **Gap — `deploy/mimi_cli/payload.py` completeness for `mimi_orchestration`**:
  - *Observed*: `payload.py#L366,420,466-482` ships core `mimi_orchestration` files, but omits `t0_bridge.py` (imported by `mimi_workshop.py#L27`) and `agent_discovery.py` (imported by `mimi_execution.py#L72`).
  - *Fix*: Add `'deploy/hermes/plugins/mimi_orchestration/t0_bridge.py'` and `'deploy/hermes/plugins/mimi_orchestration/agent_discovery.py'` to `payload.py` `DISTRIBUTION_FILES`.
- [ ] **Gap — `mimi_<method>` classification in `frontend/web/shared/chat/activity-projector.js#L672,687`**:
  - *Observed*: `classifyActivityType` matches `mimi_orchestration_*` and bare names, missing the actual registered names `mimi_submit_plan`, `mimi_amend_task`, `mimi_append_context`, `mimi_stop_task`, `mimi_resume_task`, `mimi_status`, `mimi_list_tasks` (`__init__.py#L14-20`).
  - *Fix*: Update `L672` (`task_recovery`) to include `mimi_resume_task` and `L687` (`external_agent`) to include `mimi_(?:submit_plan|amend_task|append_context|stop_task|status|list_tasks)`. Keep `mimi_mcp_app_read` routed to `mcp`.

### 5.2 `WP-2B`: Live SSE Emission, Adapter Translation & History Readback

- [ ] **Gap — Emit `collab.*` `mimi-ui/1` SSE frames from gateway/runtime**:
  - *Observed*: `deploy/hermes/plugins/mimi_orchestration/gateway.py` and `runtime.py` write store events (`execution_started`, `activity_updated`, `step_observed`, `execution_finished`, `execution_quiet`) and call `HostPolicy.notify` (`gateway.py#L276-329`), but do not emit `collab.plan`, `collab.task.updated`, `collab.worker.status`, or `collab.completed` onto the active chat/run SSE stream (`ManagedRun` in `mimi_run_control.py`).
  - *Fix*: Hook orchestration state transitions (scoped by `ui26_turn_ref` / `origin_session_id` / `run_id`) into `ManagedRun` / `/v1/runs/{id}/events` so live subscribers receive §3.2 `mimi-ui/1` frames conforming to §1.1.
- [ ] **Gap — Recognize `collab.*` in `frontend/web/shared/chat/mimi-ui-events.js` & `activity-projector.js`**:
  - *Observed*: `UI_EVENT_TYPES` (`mimi-ui-events.js#L7-17`) only lists 9 types; `collab.*` frames return `{ recognized: false }`. `ActivityProjector.consume` (`activity-projector.js#L1662-2179`) has no `switch` cases for `collab.plan`, `collab.task.updated`, `collab.worker.status`, `collab.completed`.
  - *Fix*: Add the 4 `collab.*` types to `UI_EVENT_TYPES`, `translateMimiUiEvent`, `ACTIVITY_EVENT_COVERAGE`, and `ActivityProjector.consume` with §1.2 fallback & §2.3 status normalization.
- [ ] **Gap — Embed `collab_runs` / `ui.record.blocks` in `ChatService.history` (`frontend/server/features/target_role/feature.py#L374-386`)**:
  - *Observed*: `GET /api/features/target_role/sessions/<id>/messages` projects desktop captures, dispatcher history, privacy restoration, and chat app previews, but does not attach `collab_runs` from `mimi_orchestration`.
  - *Fix*: Query scoped orchestration tasks/attempts/events for the session's `run_id`s (read-only, using `console_projection.py` + scope verification) and embed `collab_runs` per §4.1 without re-executing tools.

### 5.3 `WP-2D`: Web Multi-Agent Card, Expression Registry & iOS Native Parity

- [ ] **Gap — Export `AGENT_STATE_EXPRESSIONS` & Multi-Agent Card UI (`frontend/web/`)**:
  - *Observed*: `AGENT_STATE_EXPRESSIONS` does not exist in `frontend/web/`; `prototype.js#L137` only has shell-local `MOOD`; `activity-panel.js` & `shared/activity/index.js` render flat `ActivityItem` rows rather than a unified Multi-Agent Card (`completed_count/total_count`, parent/child task tree, `seat_id`, `model`, `avatar_spec`).
  - *Fix*: Export canonical `AGENT_STATE_EXPRESSIONS` mapping §2.3 (without Dango mascot faces, adhering to `DESIGN_REFERENCE §4`) and implement the Multi-Agent Card renderer consuming `ActivityProjector` + `ChatSession.restore` `collab_runs`.
- [ ] **Gap — iOS Multi-Agent SSE & History Support (`ios/Mimi/`)**:
  - *Observed*:
    - `NativeChatAPI.swift#L9-14` (`MimiChatMessage`) only stores `id`, `role`, `text`, `imageData`, ignoring `collab_runs` and `collab_card` blocks in `ui.record.blocks`.
    - `NativeChatStore.swift#L221-262` (`receive(_:...)`) only handles `run.started`, `turn.started`, `assistant.delta`, `message.delta`, `text.delta`, `assistant.completed`, `turn.completed`, `run.completed`, `run.cancelled`, `run.interrupted`, `run.failed`, `turn.failed` — dropping `collab.*`, `subagent.*`, `tool.status`, and `auth.required`.
    - `NativeChatScreen.swift#L276-300` (`messageView`) only renders image thumbnails and plain text.
  - *Fix*: Extend `MimiChatMessage` (or add `collabRuns` state in `NativeChatStore`), decode `collab_runs` / `ui.record.blocks` in `NativeChatAPI.historyMessages`, handle `collab.*` frames in `NativeChatStore.receive`, and render a native SwiftUI Multi-Agent Card in `NativeChatScreen`.
