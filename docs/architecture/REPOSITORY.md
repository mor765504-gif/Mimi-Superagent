# 仓库架构与总控模型

日期：2026-09-23  
适用范围：`mor765504-gif/assisthub`（秘秘 / AssistHub / RuncaiHub 全部代码与文档）

本文件只管“代码和文档放在哪里、怎么流动”。产品架构见 [LEAN_CORE.md](LEAN_CORE.md)，施工队列见 [../program/NEXT.md](../program/NEXT.md)，生产现状见 [../SERVER_STATE.md](../SERVER_STATE.md)。

## 1. 一个仓库，一个总控

`assisthub` 是唯一的事实源。原来的三个仓库已整合：

| 原仓库 | 现在位置 | 状态 |
|---|---|---|
| `assisthub` | 仓库根 | 总控仓库 |
| `assisthub-attendance` | `attendance/` | 2026-09-22 带历史导入；独立仓库的全部分支都已包含在 main 中。独立仓库 2026-09-24 已删除（删除前逐文件核对：三个分支 119 个文件全部在此） |
| `runcaihub-infra` | `infra/` | 2026-09-22 带历史导入（去除私有订阅文档，哈希已改写）；之后的提交已按补丁同步到 `infra/`。独立仓库 2026-09-24 已删除（删除前逐文件核对；原提交在本仓库历史中以改写哈希保留，如 `3cad58f`→`5ab57b4`、`561ccbf`→`8b02869`） |
| `research-agent-v2` | 不并入 | 文献流水线，独立项目，不属于秘秘 |

独立仓库归档后仍可读取、克隆和拉取，只是不再接收推送。以后所有修改都在 `assisthub` 里做。需要恢复写入时，`gh repo unarchive` 即可。

> VPS 上如果还有从 `runcaihub-infra` 克隆出来的 checkout，它继续能读，但下一次部署 infra 时要改为从 `assisthub` 的 `infra/` 目录取。这是部署动作，不随本次仓库整合自动发生。

## 2. main 是总控中心，worktree 是施工现场

```
GitHub main（集成真相）
   ▲  PR 合并（一个变更组一个 PR）
   │
area/<板块> 分支 ──── 本地 worktree：~/Documents/Codex/assisthub/.worktrees/<板块>
   │                   （施工、快照、草稿、半成品都留在这里）
   └─ 临时分支 feat/… fix/… docs/…（需要时从板块分支或 main 开）

本地 ~/Documents/Codex/assisthub（main 的干净镜像，不在上面开发）
```

- **main**：只放已经落地、可以作为下一轮起点的内容——现行代码、现行架构、施工队列、未落地规划的索引、历史档案。main 上的东西都应该能回答“现在是什么样”。
- **worktree**：实际施工的存放和实现路径。未完成的代码、阶段快照（例如冻结时点的板块记录）、调试产物和草稿留在对应板块的 worktree 与 `area/*` 分支上，不为了“存档”而进 main。
- **合并时机**：一个变更组完成、做完相关检查，就开 PR 合入 main。板块分支不必等“全部做完”，也不会自动进 main。
- **本地 main**：只做 fast-forward 镜像。脏了或分叉了就停下来人工处理，不自动 merge/rebase/reset。
- **发布 ≠ 部署**：合入 main 不代表 VPS 已经部署；生产状态以带日期的观测为准。

## 3. 板块划分

| 板块 | 分支 / worktree | 负责路径 |
|---|---|---|
| program 总控 | `area/program` | `README.md` `AGENTS.md` `docs/` `.github/` |
| core | `area/core` | `core/` |
| 秘书界面 | `area/secretary` | `deploy/hermes/` `deploy/caddy/` `adapters/{lark_status,share_intake,ai_daily}/` |
| Google | `area/google` | `adapters/{gcal_projection,google_sources}/` |
| 采集管道 | `area/ingest` | `adapters/{spool,spool-node,drain,mapping,secretary_tick,usage_bridge,ops_bridge}/` |
| 签到 / Moodle | `area/attendance` | `attendance/` |
| 网络基础设施 | `area/infra` | `infra/`（另守 `infra/AGENTS.md` 的更严格规则） |
| 旧兼容层 | `area/legacy` | `ops/` `bridge/` `db/` `vps/` |
| 运维（维修利亚的秘秘） | `area/sre` | `sre/`；VPS 状态镜像写在分支 `state/vps`（只由 VPS 写） |

规则：一个板块同时只有一个主要写入者；跨板块共享的文件按上表归属，改别人的文件要在 PR 里写明。新建 worktree：

```bash
git -C ~/Documents/Codex/assisthub worktree add .worktrees/<板块> area/<板块>
```

`.worktrees/` 已在 `.gitignore` 中忽略。

## 4. 文档分层

| 目录 | 放什么 | 进 main 的条件 |
|---|---|---|
| `docs/architecture/` | 现行架构、仓库模型、原始需求条款（`CAPABILITY_COVERAGE.md`） | 已生效 |
| `docs/program/` | 施工队列 `NEXT.md`、决策记录 `LEDGER.md`、ADR | 已生效 |
| `docs/plans/` | **尚未落地的规划**：已提出或已批准但还没实现/部署的设计，以及待决事项 | 规划本身定稿即可，状态写在索引里 |
| `docs/history/` | 被取代的架构、旧基线、已执行完的方案、带日期的旧观测 | 只读档案，不再维护 |
| `docs/SERVER_STATE.md` | 最近一次带日期的生产观测 | 每次观测后更新 |
| 板块 worktree | 阶段快照、施工草稿、冻结记录 | 不进 main，除非转为现行文档 |

一份规划落地以后：把结论写进现行文档（architecture / NEXT / 组件 README），规划文件移到 `docs/history/`，并从 `docs/plans/README.md` 的索引中删去。

## 5. 最低权限与安全默认值

这些是默认值，不是审批流程：

- **密钥不进 Git，也不由代理代填。** 凭据、会话、订阅链接、`.env` 只放在服务器 `/etc/runcaihub/secrets/`（root 0600）或本机钥匙串。仓库里只放 `*.example` 模板和变量名。代理遇到需要密钥的步骤，停下来写明需要哪个变量、放在哪里，由润本人填写。
- **最低权限交付。** 新集成先申请只读或最窄的 scope（例如 Google 只要 `calendar.app.created`）；需要写权限或外发消息时单独说明理由。
- **外部动作单独批准。** 推送代码不等于允许：VPS 重启、部署、数据库清理、网络变更、改凭据、真实对外发送。
- **不做破坏性 Git 操作。** 不 force push，不改写共享历史，不静默删除仍有独有内容的分支。
- **归档而不是删除。** 旧仓库、旧分支先归档或打 `archive/*` 标签，确认没有独有内容后再考虑删除。

## 6. 工程债处理原则

先让结构生效，再逐步还债。每个 PR 只做一组可回退的改动，只跑受影响的检查；纯文档改动只看 diff 和链接。已知的遗留问题记在 [../plans/pending-decisions.md](../plans/pending-decisions.md)，不为了追求一次做完而反复全量复查。
