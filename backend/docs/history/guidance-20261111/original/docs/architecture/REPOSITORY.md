# 仓库架构与总控模型

日期：2026-10-02（长期并行工程规则更新）

适用范围：`mor765504-gif/assisthub`（秘秘 / AssistHub / RuncaiHub 全部代码与文档）

本文件规定代码和文档的归属、并行施工、集成与验收流程。产品架构见 [LEAN_CORE.md](LEAN_CORE.md)，施工队列见 [../program/NEXT.md](../program/NEXT.md)，生产现状见 [../SERVER_STATE.md](../SERVER_STATE.md)。这里不创建第二套施工队列或 workflow 文档。

## 1. 一个仓库，一个总控

`assisthub` 是唯一的事实源。原来的三个仓库已整合：

| 原仓库 | 现在位置 | 状态 |
|---|---|---|
| `assisthub` | 仓库根 | 总控仓库 |
| `assisthub-attendance` | `attendance/` | 2026-09-22 带历史导入；独立仓库的全部分支都已包含在 main 中。独立仓库 2026-09-24 已删除（删除前逐文件核对：三个分支 119 个文件全部在此） |
| `runcaihub-infra` | `infra/` | 2026-09-22 带历史导入（去除私有订阅文档，哈希已改写）；之后的提交已按补丁同步到 `infra/`。独立仓库 2026-09-24 已删除（删除前逐文件核对；原提交在本仓库历史中以改写哈希保留，如 `3cad58f`→`5ab57b4`、`561ccbf`→`8b02869`） |
| `research-agent-v2` | `research/research-os/` | 按 2026-11-07 用户全账户私有归并决定纳入实验仓；保留独立入口。当前迁移状态见根目录 `REPOSITORY-MODEL.md`。 |

独立仓库归档后仍可读取、克隆和拉取，只是不再接收推送。以后所有修改都在 `assisthub` 里做。需要恢复写入时，`gh repo unarchive` 即可。

> VPS 上如果还有从 `runcaihub-infra` 克隆出来的 checkout，它继续能读，但下一次部署 infra 时要改为从 `assisthub` 的 `infra/` 目录取。这是部署动作，不随本次仓库整合自动发生。

## 2. main 是总控中心，worktree 是施工现场

```
GitHub main（集成真相）
   ▲  PR 合并（一个变更组一个 PR）
   │
独立工作包分支 ──── 本地 worktree：.worktrees/<板块或唯一包名>
   │                 （施工、快照、草稿、半成品都留在这里）
   └─ area/<板块> 或唯一任务分支（Codex 默认 codex/<任务>）

本地 ~/Documents/Codex/assisthub（main 的干净镜像，不在上面开发）
```

- **main**：只放已经落地、可以作为下一轮起点的内容——现行代码、现行架构、施工队列、未落地规划的索引、历史档案。main 上的东西都应该能回答“现在是什么样”。
- **worktree**：每个独立施工包使用隔离 branch/worktree；一个包一个主要施工 owner。未完成的代码、阶段快照、调试产物和草稿留在工作包现场，不为了“存档”而进 main。
- **合并时机**：总控按 Build DAG 集成已完成变更组，检查必要 diff 和受影响路径，再通过 PR 合入 main。板块不必等“全部做完”，worker 不自行 merge。
- **本地 main**：只做 fast-forward 镜像。脏了或分叉了就停下来人工处理，不自动 merge/rebase/reset。
- **发布 ≠ 部署**：合入 main 不代表 VPS 已经部署；生产状态以带日期的观测为准。

## 3. 板块划分

| 板块 | 单包时的分支示例 | 负责路径 |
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

area 是责任边界，不是全局施工锁。同一 area 内允许多个写集独立的包并行；上表不授予 worker 整个目录的写权限。每个包必须明确允许路径，每个共享文件或共享接口同一时刻只有一个 owner。跨板块或共享接口改动须由总控先确认归属与交接，不能先越界修改、再仅在 PR 中补说明。

从已核对的集成基线建立独立工作包，例如（占位符需替换）：

```bash
git -C ~/Documents/Codex/assisthub worktree add -b codex/<任务> .worktrees/<包名> <已确认基线>
```

`.worktrees/` 已在 `.gitignore` 中忽略。

### 3.1 默认规模与设计前置

普通小改动仍默认一个主 implementer、一个 focused branch 和一次 focused review。大型、多独立工作包工程允许并行；并发上限由依赖 DAG 和独立写集决定，不按固定 worker 数量、模型等级或 monitor/worker 比例决定。不能为增加 agent 数而拆包。

设计阶段必须先固定目标、非目标、接口及版本、Build DAG、写路径 ownership、验收条件与 rollback，同时定义 Acceptance DAG。每个 build package 给出基线、输入/输出、依赖、允许路径、owner、验收节点和停止条件；每个 acceptance package 给出要证明的断言、输入基线、前置节点、环境/权限、证据与回滚要求。普通改动可在同一简短任务说明中表达，不另建重复规格或台账。

施工 worker 不重新设计架构。接口或边界确需变化时，交总控综合判断、更新受影响契约和两条 DAG 后再施工；不让各包各自演化出不兼容的设计。

### 3.2 隔离、ownership 与依赖解耦

- 每个可独立施工包一个隔离 branch/worktree，只写明确允许路径；独立工作树不代表共享接口可以有多个 owner。
- 共享文件、接口、迁移编号、工具注册表等由一个明确 owner 处理。其他包通过交付说明提出接线需求，或使用已约定的独立片段；总控按集成顺序安排合入和 ownership 交接。迁移可用包内 pending 片段独立验证，最终版本号及顺序由集成 owner 统一分配。
- 可通过 ports/fakes/fixtures 固定契约并解耦依赖；独立包不要因另一个包未完成而空等。fake 只证明该契约下的局部行为，真实 provider 接线后仍须验证双方和跨边界路径。
- worker 不 merge、不 push 别人的分支、不修改未授权路径；可提交自己的 scoped 改动，最终 push/PR merge 由总控负责。共享文件有冲突时只停相关写入，不冻结无关包。

### 3.3 Integration 与 Release Candidate

总控按 Build DAG 的依赖顺序集成，独立包可先完成各自施工。集成时检查 scope、必要 diff、共享接口和迁移顺序，替换已约定的 fake 接线，运行受影响检查；契约变化检查双方并做一次跨边界 smoke。不重新串行实现各 worker 已交付的工作。

形成 Release Candidate（RC）时固定提交、配置/环境标识及证据基线，让验收结果能追溯到实际对象。后续修复产生新 RC，只失效受影响证据，保留其他节点的原始基线及复用理由，不把旧结果改标成新提交实测。代码已集成、验收通过、生产已部署是不同状态。

### 3.4 确定性监测与阻塞处理

进度监测优先由程序采集 process alive、log growth、git status、commit、off-scope 路径和 test result；不以 worker 自述或“进程还活着”代替交付证据。无变化等待交给进程/定时器，模型只在状态变化、异常或需要语义判断时介入，不周期性询问“还活着吗”，不设置常驻高频模型监工链。

同一失败两轮没有新证据即记为 `BLOCKED`，保存已完成部分、证据、阻塞点和恢复条件，停止该项重复尝试；独立任务继续。后台 CLI 必须关闭 stdin（例如 `codex exec … < /dev/null`），避免等待输入空转；需要人工输入时作为显式阻塞交回总控。

### 3.5 Acceptance DAG：设计时定义，RC 后按依赖验收

Acceptance DAG 是独立于 Build DAG 的第二条依赖图，节点映射到 build package、接口或风险断言；不能等施工结束后临时决定测什么。RC 形成后，将可以独立证明的验收面并行展开，有依赖的验收按 wave/DAG 执行，不为了并行强行同时跑。共享测试账户、数据或环境有副作用冲突时，须隔离或建立依赖边。

按范围选择可并行验收面：contract/API、state/persistence、migration、permissions/security、usage/cost、live read-only path、deployment/drift、UX/Lark。它们是可选验收面，不是每次改动都必须跑一遍的清单。

acceptance worker 默认只读，不改产品代码。总控依据各任务所需能力、风险、延迟和实际可用资源，动态指定所有角色的模型、推理强度与服务档位；不按角色预设型号或高低档。完整规则见 [PRO_FIRST_ENGINEERING.md](PRO_FIRST_ENGINEERING.md#4-current-orchestration)。需要写入才能证明的持久化、迁移、权限或外发检查，须使用已授权的隔离环境或明确授权范围，并保留 readback、idempotency 和 rollback；“验收”不新增生产或外发授权。

每个 acceptance worker 统一返回下列字段，不能只报“测试通过”：

| 字段 | 要求 |
|---|---|
| `status` | `PASS` 或 `FAIL`；无法证明断言不能报 PASS |
| `stage` | 验收 node/package、所处阶段及验证层级 |
| `expected` | 设计阶段定义的可观察断言 |
| `actual` | 实际观察；未执行、阻塞与不符合断言须明确区分 |
| `evidence` | 可定位的命令/结果/回执，RC commit、环境和观测时间；私有原始数据不进 Git |
| `suspected_class` | 下表分类；是待核实归因，不是根因已确认。无异常的 PASS 可为 null |
| `reproducibility` | 复现步骤、频率/尝试次数；未复现或未执行明确说明 |
| `downstream_impact` | 受影响的下游节点、接口或用户路径及阻塞范围 |

`suspected_class` 至少区分：

| 分类 | 含义 |
|---|---|
| `PRODUCT_DEFECT` | 产品实现或契约行为缺陷 |
| `ENVIRONMENT` | 配置、权限、资源或环境条件不满足 |
| `TEST_HARNESS` | 验收脚本、fixture、断言或驱动自身错误 |
| `EXTERNAL_TRANSIENT` | 外部服务暂时性失败，保留尝试及时间证据 |
| `STALE_STATE` | 旧数据、旧部署、缓存或过期证据造成状态不一致 |
| `ACCEPTED_EXCEPTION` | 有明确接受依据、范围及责任人的已接受例外 |

`BLOCKED` 是任务调度状态，不新增第三种验收结果：必需节点受阻时返回 FAIL，并在 actual/evidence 写清未执行或无法验证的原因，不能据此直接认定产品缺陷。`ACCEPTED_EXCEPTION` 也不自动把失败变成 PASS；保留原始结果和接受依据，由总控决定该例外对发布 gate 的影响。

### 3.6 Root cause 聚类与 Repair Wave

不要发现一个 FAIL 就立即启动一条串行修复链。总控先合并可收集的独立验收证据，按共同 root cause 聚类多个症状，区分产品、环境、harness、外部暂态、过期状态与已接受例外，再形成 Repair Wave；仍可执行的独立验收继续，不必等待阻塞节点。

每个 repair package 绑定根因假设和证据、owner、允许路径、受影响 acceptance node 及 downstream dependency、修复验收与 rollback。互不冲突的 root cause 可由按任务选定的施工 worker 并行修复；共享文件/接口仍保持单一 owner。acceptance worker 提交证据和 triage，不转身修改产品代码。

修复后只重跑受影响 acceptance node 及其下游依赖闭包，不机械重跑整个验收树；接口或数据语义变化时据此更新影响范围。若证据推翻根因假设，先重新聚类，不把多个同源症状各开一条修复链。同一失败两轮无新证据仍按 BLOCKED 处理。

### 3.7 最低足够验证层与发布门槛

验证选能证明该断言的最低足够层：

`deterministic/unit → socket/API → connector/protocol → browser automation → Computer Use → human acceptance`

这不是每次都从头跑到尾的阶梯。不要因为有 Computer Use 就把所有修复重新跑一次 UI；Computer Use 主要用于 UI 特定问题和最终 last-mile canary。fixture、socket/API 或服务端回执不能冒充真实 connector、用户 UI 或人类验收。

产品发布前保留一次与风险相称、针对最终候选版本的 E2E/canary。外部发送、权限、持久化、migration 继续执行更强的 readback/idempotency/rollback 检查及必要负向/恢复检查；Git revert 不能抹掉外部副作用或新写入的状态。必需但受阻的 gate 明确保留未验收，不能以并行或低层 PASS 宣布发布完成。纯文档修改只检查 diff、链接、范围和一致性，不启动产品测试或部署。

### 3.8 效率指标与历史适用范围

优先记录以下实际指标，可在现有任务状态/交付回执中简记；不为指标另建重复 workflow 或监控平台：

| 指标 | 记录口径 |
|---|---|
| time to first integrated verification | 开始施工到首次集成验证的耗时 |
| build width / acceptance width | 两条 DAG 各自就绪可并行节点数与实际并行宽度 |
| engineering worker utilization | 有效施工时间与等待/空转时间 |
| integration rework ratio | 集成引入的返工占比，注明采用的时间或工作量口径 |
| incident MTTD / MTTR | 异常发生到发现、发现到恢复的时间；未知起点不编造 |
| controller intervention / decision load | 总控介入次数、决策数及耗时 |
| targeted revalidation 次数 | 修复后的定向复验次数及覆盖节点 |
| FAIL → root cause 收敛速度 | 首次 FAIL 到有证据支持的根因所需时间/轮次 |

agent 数量不是效率指标。[2026-09-29 COORDINATION](../history/2026-09-29-mimi-upgrade/COORDINATION.md) 保持历史原样，不恢复其施工权；这里吸收其已验证的一包一 worktree、共享 owner、端口解耦与关闭 stdin 经验，以本节确定性、事件驱动的监测规则替换旧的周期性模型判定。历史部署顺序、具体模型和固定监工比例不成为长期规范。

[2026-10-01 convergence CONTROL](../plans/2026-10-01-convergence/CONTROL.md) 是该次收敛工程的特定记录；其中“一个 writer／共享代码区一个主要写入者”是该工程的局部约束，不扩展为全仓或整个 area 的并发上限。该记录保持原样，不改造成永久规范。[LEAN_CORE](LEAN_CORE.md) 的一个主 implementer 是普通工程默认值；其单一 SQLite writer 是产品运行时不变量，与工程 worker 并发不同，仍须遵守。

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
