# AssistHub 板块索引 · 2026-09-23 冻结基线

**冻结基线**：标签 `freeze/2026-09-23` 指向 `febb55b`，即 main 合入 PR #55 之后（2026-09-23 09:14 UTC）。它是下一轮架构改造的起点。

**规则**：
- 每个板块对应一个分支 `area/<板块>`、一个 worktree、一个主要写入者。
- main 是总控中心；板块分支不自动进 main，一个变更组完成后走 PR 合入。阶段快照和板块记录留在板块 worktree。完整规则见 [../architecture/REPOSITORY.md](../architecture/REPOSITORY.md)。
- 共享目录（`deploy/systemd/`、`adapters/tests/`）按文件归属，见各板块记录。
- 生产状态以 `docs/SERVER_STATE.md` 的日期记录为准。本次整理没有访问 VPS，也没有改动生产。

## 板块地图

本地 worktree 在 `~/Documents/Codex/assisthub/.worktrees/<板块>`，由 `.git/info/exclude` 忽略，不进 Git。

| 板块 | 分支 | 负责路径 | 记录 |
|---|---|---|---|
| program 总控 | `area/program` | `README.md` `AGENTS.md` `.github/` `docs/`（architecture、program、plans、history、SERVER_STATE） | 本文件 |
| core | `area/core` | `core/` | [core.md](https://github.com/mor765504-gif/assisthub/blob/area/core/docs/areas/core.md) |
| 秘书界面（秘秘·转链接·AI日报·Lark 卡片） | `area/secretary` | `deploy/hermes/` `adapters/{lark_status,share_intake,ai_daily}/` `deploy/caddy/` | [secretary.md](https://github.com/mor765504-gif/assisthub/blob/area/secretary/docs/areas/secretary.md) |
| Google | `area/google` | `adapters/{gcal_projection,google_sources}/`、Hermes google 补丁 | [google.md](https://github.com/mor765504-gif/assisthub/blob/area/google/docs/areas/google.md) |
| 采集管道 | `area/ingest` | `adapters/{spool,spool-node,drain,mapping,secretary_tick,usage_bridge,ops_bridge}/` | [ingest.md](https://github.com/mor765504-gif/assisthub/blob/area/ingest/docs/areas/ingest.md) |
| 签到 / Moodle | `area/attendance` | `attendance/` | [attendance.md](https://github.com/mor765504-gif/assisthub/blob/area/attendance/docs/areas/attendance.md) |
| 网络基础设施 | `area/infra` | `infra/` | [infra.md](https://github.com/mor765504-gif/assisthub/blob/area/infra/docs/areas/infra.md) |
| 旧兼容层 | `area/legacy` | `ops/` `bridge/` `db/` `vps/`、WhatsApp | [legacy.md](https://github.com/mor765504-gif/assisthub/blob/area/legacy/docs/areas/legacy.md) |
| 运维（维修利亚的秘秘） | `area/sre` | `sre/`，VPS 状态镜像分支 `state/vps` | [sre.md](sre.md) |
| 金融（Binance × 秘秘主窗口） | `area/finance` | `finance/` | [finance.md](finance.md) |

除 `area/infra` 外，各板块分支相对基线**只加了记录文件**；`area/core` 另外修正了 `core/README.md` 里过时的工具说明。`area/infra` 带有从独立仓库移植过来的两个代码和文档提交。

## 已实现功能一览（详见各板块）

- **对话入口**：Lark 上的秘秘（Hermes + DeepSeek flash），可用 Core 的 31 个命名工具，支持网页搜索与抓取，可按需读 Google 全文。另有两个独立窗口：「转链接」（ChatGPT 分享链接 → Markdown → 提案 → 确认后写入 Core）和「AI日报」。
- **Core 状态**：任务、等待（收到不算完成）、日程（FIXED/SEMI_FIXED/MOVABLE、容量、滚动重排）、需批准的动作、上下文登记、用量和成本（未知不记 0）、健康状况，schema v7。
- **自动化**：08:00 早报；每 5 分钟状态卡，降级或恢复时才推送；每 30 分钟 upkeep（Moodle 作业 → 任务、课程、推断课表、邮件条目、重新排程）；每 15 分钟做 Google 日历投影和 Gmail/Drive 读取；每 10 分钟同步用量；签到码识别。
- **没上线或停用**：WhatsApp（停用）、邮件常驻监视（撤回）、跟进消息发送（设计上拒绝执行）、转链接的真实按钮确认（线上未走通）。
- **需求覆盖**：AH-001…AH-112 原文见 `docs/architecture/CAPABILITY_COVERAGE.md`。“已实现的部分”不等于“需求已完成”，需求范围、交付范围、运行健康三件事分开看。

## GitHub 与本地记录对照（2026-09-23）

| 对象 | 发现 | 处理 |
|---|---|---|
| `assisthub` PR | 共 55 个：53 个已合并，#5（v4 冻结参考）和 #9（D19，已并入 #10）已关闭 | 无需处理 |
| `assisthub` 远端分支 | 除 v4 以外全部已并入 main。7 条 `codex/v4-*` 已打 archive 标签。`fix/deepseek-v41-route-metadata` 的代码已在 main，只剩一条被取代的 README 说明 | 列入待批准清单 |
| 本地 `main` | 落后 origin 10 个提交 | 已 fast-forward，现在是 `febb55b` 的干净镜像 |
| 本地 worktree `assisthub-web` | 分支已随 #54 合并，工作区干净 | 已移除 |
| 本地已合并分支 53 条 | 都已在 main 中 | 已用 `git branch -d` 安全删除（仅本地，远端不动） |
| `runcaihub-infra` 独立仓库 | 导入 monorepo 之后又有 2 个提交（09-23 Lark 强制 HK） | 已移植到 `area/infra`；本地 `runcaihub-deploy` 也已 fast-forward |
| `assisthub-attendance` 独立仓库 | 全部分支都已完整收进 monorepo；那边的 PR #1 仍 OPEN | 列入待批准清单 |
| 本地 `runcaihub`（B0，无远端） | 41 个文件不在 GitHub 上（旧 intelligence-eval 测试、旧 collector 等） | 保留原地；归档列入待批准清单 |
| 本地未提交改动 | 所有 checkout 都干净，没有只在本地的产物；09-22/23 的施工记录都已通过 PR 和 SERVER_STATE 上传 | 无 |
| 自动部署触发 | 仓库没有 Actions、webhook，也没有按分支名拉取的部署脚本 | 推送 `area/*` 不影响生产 |

## 待批准

已移到 [../plans/pending-decisions.md](../plans/pending-decisions.md)。2026-09-23 仓库整合已处理第 2、4 项（attendance PR #1 关闭；infra 唯一事实源定为 monorepo，两个独立仓库只读归档）。

## 下一轮开工顺序

`README.md` → `AGENTS.md` → `docs/architecture/REPOSITORY.md` → `docs/architecture/LEAN_CORE.md` → `docs/program/NEXT.md` → `docs/plans/README.md` → 本索引 → 对应板块的记录 → 该板块的代码。
