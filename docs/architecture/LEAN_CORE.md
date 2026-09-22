# AssistHub Lean Core：飞书 + Hermes 秘书方案

日期：2026-09-22  
状态：已批准为下一阶段目标架构；本文档本身不代表代码、数据库或生产服务已经切换。

## 目标

- 飞书私聊成为日常主入口。
- Hermes 成为秘书主体与业务编排核心。
- AssistHub 收缩为薄业务后端：规范状态、命名查询、权限、排程约束、幂等与外部动作回读。
- 结构化业务状态改用单机 SQLite；必要图片和文件证据放私有 blob 目录。
- ChatGPT 不再是运行依赖，仅保留为可选工程讨论、方案维护与人工研究工具。
- 原 112 项能力继续作为产品地图；AH-037 RA 岗位监测退役，其余领域不因此删除。

## 目标架构

```text
用户飞书私聊
    -> Hermes Feishu Gateway
    -> Hermes 秘书：理解 / 查询 / 规划 / 跟进 / 起草 / 委派
    -> AssistHub 命名业务工具
         -> SQLite：任务、事件、等待、权限、队列、回执、成本
         -> blobs：必要证据文件
         -> Google Calendar 等外部动作适配器
              -> Apple Calendar 展示

WA / Moodle / Gmail / 文件
    -> 来源适配器
    -> 本地持久缓冲
    -> AssistHub Core

程序巡检
    -> 健康 / 事故
    -> 飞书提醒 / Hermes 诊断

独立 watchdog + 异地备份
    -> 主机级失联与恢复保障
```

## 责任边界

| 部件 | 负责 | 不负责 |
|---|---|---|
| 飞书 | 私聊入口、提醒、审批 | 第二套业务数据库 |
| Hermes | 会话、技能、工具编排、复杂任务委派、总控 UI | 任意 SQL、自批动作、直接改生产资料 |
| AssistHub Core | 规范对象、查询、短事务、权限、排程约束、幂等、外部回读 | 重做 Hermes 的聊天与通用 Agent 框架 |
| SQLite + blobs | 结构化状态与必要证据 | 完整复制外部平台 |
| Collectors / Workers | 获取、解析、模型处理、提交结果 | 绕过 Core 直接改业务状态 |
| Ops | 确定性巡检、事故与告警 | 正常心跳调用模型 |

逻辑模块不等于独立服务。沿用合适的 Node 采集与 Python 业务代码，不因 Lean Core 再做一轮语言统一。

## SQLite 单写原则

- 只有 AssistHub Core 打开并写入主 SQLite 文件；部署时只允许一个活动业务写入实例。
- Worker、Hermes、飞书入口和 Collector 通过命名工具或内部 ingest 接口提交。
- 使用 WAL、foreign_keys、有限 busy timeout、短写事务；网络与模型调用全部放在事务外。
- 同一来源事件必须有稳定幂等键。重试同键同内容返回已有结果；同键不同内容进入版本变化/冲突处理。
- 队列保留 attempt_id、租约、输入版本、重试和不确定结果核查；SQLite 单写不替代这些业务并发规则。
- 数据库文件只放本地主机持久磁盘，不放网络共享盘。
- 实现时核验应用实际加载的 SQLite 版本与 WAL 相关修复状态，而不是只看命令行工具版本。

## 来源接收与恢复

来源事件先进入适配器的持久缓冲，再提交 Core。Core 提交成功后返回持久接收回执，适配器才清理缓冲。缓冲满、磁盘异常或鉴权失效必须显示降级，不能假装接收成功。

WhatsApp 的应用层缓冲只保证进入缓冲后的恢复。既有工程记录指出部分 Baileys 接收路径的上游回执早于应用持久化；第一版不把维护协议补丁作为秘书主线前置条件，也不对上游绝对无损作虚假承诺。

## 业务对象

沿用这些语义边界：Identity、Source、Evidence、Fact、Case、Task、Commitment、Waiting、Event、Deadline、Decision、ActionRequest、Permission、Outcome。

这些是领域概念，不等于必须一口气建立十四套框架或十四张表。

- Candidate：待验证中间态。
- Brief / Current State / Search：可重建投影。
- 批准、外部动作回执、通知投递、成本记录：持久记录。
- 原文主要留在 Gmail、Drive、Moodle、WA、Zotero 等来源；必要摘录、版本定位和少量快照进入 Core。
- 图片与文件证据放 blobs，SQLite 保存摘要、类型、长度和引用。

第一批只实现首条秘书闭环所需对象，其余随真实需求扩展。

## 飞书与 Hermes

第一版采用个人机器人私聊、显式用户白名单和独立密钥存储。优先复用 Hermes 官方飞书长连接能力，不自建另一套聊天 Gateway；群聊不默认开放。

起步工具面保持精简：

### 读取
- get_brief
- get_schedule
- get_tasks
- get_waiting
- get_attendance
- get_source_health
- get_system_overview
- get_ai_cost
- get_evidence

### 内部命令
- record_task
- reschedule_task
- confirm_event
- complete_task
- snooze
- correct_fact

### 受控外部动作
- stage_action
- approve_action
- execute_approved_action

工具返回 as_of、freshness、coverage gap、pending count 与必要证据。不可用、未知和空结果必须分开。

## 日程与事务

- 日程助手是一级产品域。
- 秘书统一修改规范日程；Google Calendar 是投影，Apple Calendar 是展示。
- FIXED 不自动移动；SEMI_FIXED 提议调整；MOVABLE 可按策略重排。
- 待确认邀请占位但不等于承诺；超时先提醒，最后释放占位，不替用户接受或拒绝。
- Planner 采用滚动规划、动态锁定与容量约束；排不下时明确报告缺口。
- 空白日历不等于可工作时间；睡眠、用餐、交通和用户限制进入约束。
- 工作块结束不等于 Task 完成。
- Google 写入必须稳定映射、幂等、回读；外部漂移不能自动成为规范事实。

Waiting 自动管理预期回复、催办草稿和状态变化；外发默认走审批。客观低风险结果可自动结案，主观或高风险结果仍需确认。

## 权限

| 级别 | 默认规则 |
|---|---|
| P0 内部状态 | 身份、来源、范围与版本校验后自动处理 |
| P1 个人投影 | 对已授权个人资源自动更新并回读 |
| P2 对外表达/提交 | 默认具体审批，可授予狭窄、可撤销、带有效期的 standing permission |
| P3 高风险 | 不被一般全权授权放行，必须走对应人工确认 |

批准绑定动作类型、目标、正文、附件、范围、版本和有效期。飞书按钮只是批准入口，不是执行成功证据。

## 模型与费用

- Hermes 的日常理解优先使用已配置的低成本模型。
- 确定性查询、约束校验和写入不再额外调用模型。
- Claude Code 可作为复杂 reasoning / engineering 的可选委派通道，但不阻塞基本秘书上线。
- 每次真实调用记录 subsystem、provider、requested/response model、billing/auth mode、缓存、输入输出、request_id、attempt_id、pricing version、raw usage。
- 未知计费不能记作 0；固定订阅费、运行 API 成本和工程建设消耗分开。

## 总控与健康

Hermes 首页系统地图优先，日程靠前，提供“功能模式 / 工程模式”。

- 绿：当前声明范围可用。
- 黄：降级、覆盖不足或观测过期。
- 灰：未上线、维护、停用或退役，并显示原因。
- 红：核心能力基本不可用。

Lifecycle 与 Runtime Health 分开。父级按 CORE / IMPORTANT / OPTIONAL 依赖聚合。绿灯必须带 freshness / last verified；Hermes 诊断不能自己把推测写成绿灯。

## 备份与切换

- 使用 SQLite 一致快照并连同该快照引用的 blobs 清单做异地加密备份。
- 不能复制正在写入的 .db 就宣称备份完成。
- 旧 PostgreSQL 和历史分支在切换前保留为受保护参考；SQLite 新核心不要求把旧表逐表照搬。
- 显式选择要带入的未完成事项、用户设置、外部事件 ID、发送/同步回执和去重边界。
- 密钥、浏览器登录、WhatsApp auth、VPN/网络配置和 Git 历史不属于“清洗旧业务数据”的范围。
- 新库已产生写入后，回滚不能通过丢弃新库实现；先保留新任务与已执行动作回执。

## 施工原则

施工入口见 [NEXT.md](../program/NEXT.md)。

- 不再以旧 86/89 工作包总路线作为默认施工节奏。
- 每个可交付边界一个主要实现者；针对性测试；一次合并的规格/代码审查。
- 数据迁移、权限、外部动作按风险增加必要检查。
- 未变化的代码和环境不重复跑同一全套验收。
- 完整程序输出落文件，Agent 默认只读摘要、失败项和变更。
- 文档小改由 Chat 端精确写入；需要运行、构建、调试的代码交给工程执行环境。
- 不以 Agent 并发槽数决定任务拆分。

本次 Lean Core 文档不授权数据库清洗、生产切换、PR 合并、服务重启、凭据安装或对外发送。
