# 板块：Core（Lean Core）

冻结基线 `freeze/2026-09-23` = `febb55b`（main，PR #55 之后）。本板块分支 `area/core`，本地 worktree `.worktrees/core`。
负责路径：`core/`（含 `core/hermes_config.sample.yaml`）、`deploy/systemd/assisthub-core.service`。

## 已实现功能

单写者 SQLite Core：Unix socket 服务（`server.py`）、stdio MCP 桥（`tools/mcp_server.py`，Hermes 经它调用，不直连数据库）、Lark 用户白名单兜底（`tools/feishu.py`）。

| 能力 | 实现 |
|---|---|
| 持久化 | `store.py` 单写者锁、ingest 信封校验、回执、内容寻址 blob；`jobs.py` attempt_id 租约防旧结果覆盖；`backup.py` 用 SQLite backup API 并附 blob 清单 |
| Journal | SQLite 版本受 WAL-reset 缺陷影响时用 `DELETE`（生产 3.45.1 即如此） |
| 用量/成本 | `usage/`：规范化、版本化定价、按 attempt 幂等记账；未知价格保持 unknown，不记 0 |
| 任务 v3 | `tasks`/`task_events`；record/complete/snooze/reschedule/update（estimate_minutes、kind、earliest_start） |
| 等待 v4 | `waiting`/`waiting_events`；received/needs_more 不算完成，只有用户确认才关闭；5 天无动静标 quiet |
| 日程 v5 | `events`/`plan_runs`；FIXED 不自动移动，SEMI_FIXED 需提案，MOVABLE 只排进声明的工作窗口、有日上限和缓冲；排不下就报缺口分钟数；重排只替换未确认的未来块，已确认块不动；lead time；5 分钟整点起排 |
| 动作 v6 | `action_requests` 携带 payload/回执；stage → approve → execute，批准绑定 payload hash，改了就要重新批准；未实现的动作类型拒绝执行而不是假装成功；cancel_action |
| 来源投影 | `sync_source_tasks`（Moodle 未交作业 → 任务，按作业幂等，已交自动完成，用户关掉的不重开）、`sync_source_events`（已验证签到码 → 未来两周 FIXED 课程）、`sync_timetable`（≥3 周历史推断周课表 → SEMI_FIXED，仅本人班级，可 rebuild）、`sync_email_items` |
| 上下文 v7 | `context_items`/`context_events` 上下文登记（Share Intake 写入） |
| 早报数据 | `get_brief`：日程、任务、等待、「等你决定」、作业、邮件、Drive、签到、成本；未接入的数据源标为缺口，不当成空 |

MCP 暴露 31 个工具：
- 读：`get_source_health` `get_system_overview` `get_ai_cost` `get_attendance` `get_brief` `get_tasks` `get_waiting` `get_schedule` `get_actions` `get_inbox` `get_context`
- 任务：`record_task` `complete_task` `snooze` `reschedule_task` `update_task`
- 等待：`record_waiting` `update_waiting`
- 日程：`record_event` `confirm_event` `cancel_event` `plan_schedule`
- 动作：`stage_action` `approve_action` `execute_approved_action` `cancel_action`
- 同步：`sync_source_tasks` `sync_source_events` `sync_timetable`
- 上下文：`upsert_context` `close_context`

Schema：v1 `schema_meta source_events receipts blobs jobs usage_ledger source_health action_requests` → v2 `component_health` → v3 任务 → v4 等待 → v5 日程 → v6 动作载荷/回执（无新表）→ v7 上下文。

## 运行状态（来源：`docs/SERVER_STATE.md`，2026-09-23 记录，本次未重新观测）

`assisthub-core` active，release `e7a01cac207c`，schema v7（2026-09-23 15:50 +08 迁移，迁移前快照 `pre-v7-20260923T0750Z`，行数不变）。上一个 release `02bde8b9ce28` 保留可回退。

## 工作记录

#8 monorepo（Lean Core 入库）· #12 overview `data_updated_at` · #13 `get_brief` · #14 未接用量 = 未知花费 · #18 任务 v3 · #20 等待 v4 · #22 日程 v5 · #24 动作 v6 · #25 cancel_action · #27 Moodle 作业投影 · #28 lead time · #30 估时与课程投影 · #32 课表推断 · #33 仅本人班级 · #34 rebuild · #38 进行中块重排不重复 · #44 `get_inbox` · #46 邮件条目 · #49 上下文 v7。

## 未完成 / 下一轮入口

- SEMI_FIXED 移动提案还不是独立流程。
- Event/Deadline 作为独立对象及证据关联；等待项与任务/证据的关联。
- 跟进草稿（P2）没有发送路径，执行会被拒绝（设计如此）。
- 本分支同时修正了 `core/README.md` 中已过时的“只有只读切片”说法。

## 验证

`cd core && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t .`（需 Python ≥ 3.11；只跑受影响的子集）。本次整理只改文档，未跑产品测试。
