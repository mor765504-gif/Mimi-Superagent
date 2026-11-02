# AssistHub engineering ledger

> Current architecture: [../architecture/LEAN_CORE.md](../architecture/LEAN_CORE.md)  
> Current queue: [NEXT.md](NEXT.md)
>
> The material below the “Historical v4 ledger” heading records the 2026-09-16 v4/PostgreSQL era. It is retained for provenance and incident evidence, but its work-package queue is no longer the construction authority.

## Current decisions — 2026-09-22

- Runtime direction: Feishu/Lark → Hermes → thin AssistHub Lean Core.
- Canonical new structured state: single-writer SQLite + referenced blobs; legacy PostgreSQL remains only while compatibility consumers exist.
- ChatGPT is not a runtime dependency.
- System map surface: Lark status cards, not Hermes Web/Desktop dashboard plugins.
- Persona defines interaction style; Core/tools define task, cost, health and execution truth.
- AH-037 RA opportunity monitoring remains retired; other AH requirements remain in scope.
- Engineering discipline is risk-based and single-user: targeted validation, one meaningful review, no repeated whole-repository hash/test ceremony for unchanged material.

## Historical v4 ledger — preserved below

基准包：`docs/history/v4-architecture/`（AssistHub_RuncaiHub_Architecture_v4.0，SHA256SUMS 34/34 校验通过，2026-09-16）
分支：`feat/v4-baseline`

记录格式依 CODEX_START「持久进度格式」。本账本只记结论与证据路径，不搬运全量历史。

---

## 全局状态

| 项 | 值 |
|---|---|
| 生产系统 | **已恢复**，2026-09-16T10:56Z 起运行于 VPS 本地 PostgreSQL 16.15。停机 07:52Z–10:45Z |
| 根因 | Neon 账号级计算配额耗尽（非 VPS 故障） |
| 已执行的运维动作 | WhatsApp 容器停机保消息（08:04Z）→ 已恢复；B01-F01 权限修复；Neon 全面弃用 |
| 待用户操作 | 轮换 Telegram bot token；**轮换 calendar/feedback token（本会话意外明文输出，见 OPS-F01）**；Healthchecks ping 地址 |

---

## WP B01 — 真实仓库、部署与组件定位

| 项 | 内容 |
|---|---|
| 状态 | **delivered** |
| 变更文件 | `docs/history/REPO_MAP-2026-09-16.md` |
| commit | 见本次提交 |
| 执行命令 | SSH 实测 `/tmp/b01b.sh`；本地 `git` / `gh` 查询 |
| 执行时间 | 2026-09-16T10:13:11Z、10:13:40Z（UTC） |
| 环境 | 生产 VPS 23.27.96.243；本地 macOS git 工作树 |
| 证据路径 | `docs/history/REPO_MAP-2026-09-16.md` 各节内联 |
| 覆盖需求 | AH-108、AH-109、AH-112 |
| **尚未验证** | 数据库内部一切（schema、角色实际权限、RLS、sequence、行数、队列水位）；未做独立 reviewer 审查 |
| review 结果 | `not_independently_reviewed` |

### 产出的发现

| 编号 | 严重度 | 内容 |
|---|---|---|
| B01-F01 | 🔴 高 | ~~`/var/lib/assisthub/whatsapp/auth` 权限 `drwxr-xr-x`，WhatsApp 会话凭据本机任意用户可读~~ **已于 2026-09-16T10:2xZ 修复**：目录 700，323 个文件 600，属主 uid 1000 不变。容器可访问性待重启时验证 |
| B01-F02 | 低 | `neon.env`、`intelligence-eval-admin.env` 无任何消费方，清理候选 |
| B01-F03 | 中 | 两个仓库的**生产代码均运行在未合并分支**（assisthub#1、assisthub-attendance#1） |
| B01-F04 | 🔴 高 | 不存在任何数据库备份 |

---

## WP B03 — 当前数据库可访问性和导出盘点

| 项 | 内容 |
|---|---|
| 状态 | **delivered_with_blocker** |
| 变更文件 | `docs/history/DATA_BASELINE-2026-09-16.json` |
| commit | 见本次提交 |
| 执行命令 | SSH 实测 `/tmp/b03.sh`（6 次连接探测 + TCP 探测 + 全盘导出搜索 + 迁移文件清点） |
| 执行时间 | 2026-09-16T10:14:13Z（UTC） |
| 环境 | 生产 VPS；连接以 `assisthub` 用户经 `systemd-run` + `EnvironmentFile` 执行，未读取亦未输出任何口令 |
| 证据路径 | `docs/history/DATA_BASELINE-2026-09-16.json` |
| 覆盖需求 | — |
| **尚未验证** | 源库版本、扩展、schema、RLS、函数、sequence、行数、队列水位、库大小、增长率 —— 全部 `unknown`，因源库不可读；**明确不得由历史对话填充** |
| review 结果 | `not_independently_reviewed` |

### 阻塞项

| 编号 | 严重度 | 内容 | 解除路径 |
|---|---|---|---|
| B03-BLOCK-01 | 🔴 critical | **data recovery blocker**：源库不可读且无任何可验证备份。全盘搜索 dump/导出结果为 0 | 用户已口头接受全量 coverage gap（MIGRATION_RUNBOOK §8 的替代分支），**但须落为 ADR 后方可切换**，且迁移永不得报告为无损 |
| B03-BLOCK-02 | 🟠 high | 6 张核心表（`sources`/`courses`/`tasks`/`assignments`/`wa_chats`/`wa_messages`）无任何可恢复 DDL | 从消费代码反推，但与 runbook 禁令存在张力，**须 ADR 裁定** |

### 与基准包的冲突（未解决）

MIGRATION_RUNBOOK §1 禁令：「旧库不可读时用 LLM 重建」。

`feat/local-postgres` 分支上已批准的 spec（commit `8a8430c`）§5.3 正是从代码反推 DDL。两者需要裁定：

- 支持继续的理由：反推依据是**签入版本控制的源代码**，与「由聊天摘要重建生产事实」（CODEX_START 另行禁止）性质不同
- 反对的理由：结果仍是重建产物，不得以「已恢复的 schema」名义呈现

**状态：已解决 —— 见 [ADR-001](../program/ADR-001-core-table-reconstruction.md)。** 用户批准由源代码反推，并书面接受 100% coverage gap。six-table DDL 可以开写，但受 ADR §4 六条强制约束。

### 发现

| 编号 | 内容 |
|---|---|
| B03-F01 | `ops/assisthub_ops/checks.py:108` 在 `status=='ok'` 时不检视 `errors`，本次事故中 5 个抓取目标全部写失败仍报 healthy |

---

## WP B02 — ChatGPT/Hermes/Google 入口兼容探测

| 项 | 内容 |
|---|---|
| 状态 | **blocked_on_user** |
| 原因 | 验收要求「web/Mac/iPhone、Actions/MCP 读写分别登记；未测不报 PASS」。这些是用户本人账号下的客户端，Agent 无法代为登录或验证 |
| 可由 Agent 完成的部分 | 服务端侧的 Actions 端点可达性与 OpenAPI 结构；Hermes 在用户 Mac 上的版本 |
| 需用户提供 | ChatGPT web/Mac/iPhone 三端实际调用结果；Google 日历订阅可用性 |

---

## WP B04 — 真实 DeepSeek 绑定与小样本能力探测

| 项 | 内容 |
|---|---|
| 状态 | **blocked_on_authorization** |
| 原因 | CODEX_START 要求「任何新增付费调用需确认已有预算授权」。探测需发起真实 API 调用 |
| 已知 | 生产密钥存于 `/etc/runcaihub/secrets/attendance-deepseek.env`（2026-09-14 轮换），由签到识别流水线常规使用 |
| 需用户确认 | 是否授权发起若干次小样本探测调用；DECISIONS D17 指出「真实 model ID、能力/费用本轮未核实」，不得把用户口语称呼当 API ID |

---

## 下一个 ready 任务

依赖已满足且无阻塞的：

- ~~**ADR-001**~~ **已完成** — 用户批准，见 `docs/program/ADR-001-core-table-reconstruction.md`
- **数据库切换工作包**：阻塞已解除，可开工
- **B05** 既有测试与回归语料基线（依赖 B01，已满足）
- **B06** 112 范围对账及 AH-037 退役登记（依赖 B01，已满足）
- **O01** 离机 watchdog（依赖 B01，已满足；需用户提供外部账号配置）

依赖未满足的：**D02** 采集与用户命令持久缓冲（依赖 B01 + B03；B03 已交付但带阻塞）。

---

## 未纳入本账本的既有事项

以下为本基准包之前的遗留，尚未映射到 v4 工作包：

- Healthchecks.io ping 地址未配置
- Telegram bot token 建议经 @BotFather 轮换（token 曾出现于对话记录）
- 旧 DeepSeek key 备份文件仍在 `/etc/runcaihub/secrets/attendance-deepseek.env.bak-20260914065026`
- ~~`assisthub-whatsapp` 容器处于手动停止状态~~ 已恢复运行

---

## OPS-F01 — 本会话造成的凭据暴露（必须轮换）

| 项 | 内容 |
|---|---|
| 时间 | 2026-09-16 约 10:40Z |
| 原因 | env 切换脚本的展示环节只对 `postgresql://` 连接串做了脱敏，未覆盖其他变量 |
| 暴露内容 | `ASSISTHUB_CALENDAR_TOKEN`、`ASSISTHUB_FEEDBACK_TOKEN` 明文进入对话记录 |
| 暴露范围 | 对话记录；未进入 Git，未进入服务器日志 |
| 影响 | 这两个 token 保护日历订阅与反馈端点 |
| 处置 | **待轮换**。数据库口令未受影响（全部新生成且从未输出） |

这是操作失误，不是设计缺陷；记录在此以免被遗忘。
