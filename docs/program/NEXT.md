# AssistHub Lean Core — 下一阶段施工入口

日期：2026-09-22  
目标设计：[LEAN_CORE.md](../architecture/LEAN_CORE.md)

本文件取代旧 v4 86/89 工作包作为下一阶段默认**施工入口**，但不取代完整产品需求基线。原 AH-001…AH-112 的原始条款仍以 `docs/v4-architecture/CAPABILITY_COVERAGE.md` 为历史来源；旧计划、证据和分支继续保留为历史与可复用材料，不自动删除，不自动合并。

## 当前原则

1. 飞书是日常主入口，Hermes 是秘书主体。
2. AssistHub 是薄业务后端，不重建第二套 Agent / 会话框架。
3. 新规范状态以 SQLite 单写 Core 为目标；旧 PostgreSQL 在切换完成前保持可回退、可审计。
4. 复用现有 WhatsApp、Moodle、Attendance、DeepSeek、Ops 的有效逻辑。
5. 不全量迁移旧业务表；只显式带入必要未完成事项、用户设置、外部事件映射、动作回执和去重边界。
6. 112 项是完整交付基线。除用户明确修订/退役外，不能因为没有排进当前 slice 就从路线图消失，也不要求重新证明“是否需要”。
7. 每项能力按可用增量推进：已具备条件的进入就绪队列；缺少条件时只暂停具体增量并记录阻塞，不冻结整个领域。
8. 常规改动只做针对性测试和一次合并审查；高风险迁移、权限、外部动作增加对应检查。
9. AH-037 RA 岗位监测继续退役；原 ChatGPT 主入口已按用户决定修订为飞书 → Hermes。

## 首批交付主线（10 个包）

| # | 交付包 | 核心产出 | 结束条件 |
|---|---|---|---|
| 1 | Core + SQLite | 单写 Core、schema 版本、幂等、队列、基础权限、备份入口 | 空环境可建库；重复写不重复；非法范围被拒；一致快照可恢复 |
| 2 | 飞书 → Hermes → 真实工具链 | 私聊白名单、Hermes 长连接、至少 3 个真实只读工具 | 私聊能查签到码、来源健康和系统状态；空/未知/不可用区分 |
| 3 | 现有采集接入 | WA、Moodle、Attendance 改为 spool → ingest | Core 暂停后恢复可 replay；重复消息不重复；来源故障可见 |
| 4 | 最小秘书状态 | Task / Event / Deadline / evidence / relation | 一项真实来源事项能形成个人任务与时间约束 |
| 5 | 命名查询与成本 | brief、schedule、tasks、usage/cost | Hermes 查询当前状态无需任意 SQL；真实模型调用进入统一账本 |
| 6 | 自动排程 | FIXED / SEMI_FIXED / MOVABLE、tentative、容量与滚动重排 | 排得下自动安排；排不下报告缺口；旧输入结果不能覆盖新计划 |
| 7 | Google Calendar 投影 | 稳定映射、更新、取消、幂等、回读、漂移 | 自动工作块不重复；写后回读一致；外部编辑显示 drift |
| 8 | Waiting / Commitment / Closure | 等待、催办草稿、审批、回复解析、分级结案 | “已收到 / 处理中 / 补件 / 完成”正确区分 |
| 9 | Hermes 总控 | 系统地图、功能/工程模式、健康、成本、审批；以 Lark 状态卡推送呈现（不做 Web 前端） | 每个绿灯有 freshness；可下钻到组件与事故 |
| 10 | 生产切换与恢复 | 新旧权威边界、旧库快照、回滚、异地备份 | 切换无双写歧义；回滚不丢新动作；恢复演练通过 |

这些是**首批主线的交付边界**，不是十个独立微服务，也不是完整产品范围，更不是其他已就绪能力的施工白名单。某项 AH 能力没有出现在这十包里，不代表被删除或变成可选需求。

## 推荐顺序

```text
1 Core + SQLite
├── 2 Feishu/Hermes tool chain
├── 3 collectors ingest
└── 5 cost/usage

3 + 4 minimal secretary state
        ↓
6 scheduler
        ↓
7 Google Calendar

4 + 8 waiting/closure

2 + health/capability data
        ↓
9 Hermes control center

成熟的业务链
        ↓
10 production cutover
```

包 2 可以在包 1 未完成前先接现有可靠只读接口做过渡，但每个业务对象只能有一个权威写入者；不得隐式双写 SQLite 和 PostgreSQL。

## 初始重点 + 就绪队列

首轮优先建立以下共享基础和用户可见链路；这是优先级，不是“只允许做这些”的白名单。

### A. Core skeleton
- 新 SQLite schema v1。
- 单写 Core 进程。
- ingest 幂等键。
- jobs 表和短租约。
- snapshot + restore smoke。
- 先建立共享对象与接口，不要求在这里一次性建完所有领域专用模型。

### B. Feishu/Hermes first-use
- 核验已安装 Hermes 版本与 Feishu 长连接能力。
- 建个人用户白名单。
- 先接 get_attendance / get_source_health / get_system_overview。
- 先从只读链验证入口；外发动作按 P2/P3 独立推进。

### C. Source adapters
- 定义一个统一 ingest envelope。
- WA / Moodle / Attendance 分别改存储出口。
- 增加小型持久 spool。
- 不在这一步重写已经有效的抓取器或模型逻辑。

### D. Usage ledger
- 统一真实 provider/model/usage。
- Attendance 纳入。
- unknown billing 不记 0。
- 先提供 get_ai_cost，不以复杂 Dashboard 阻塞可用查询。

### E. Ready Queue

除 A–D 外，任何已确认能力的**具体增量**满足以下条件即可进入施工队列：

- 用户预期结果明确；
- 输入、样本或数据来源已知；
- 实现路径足够清楚；
- 依赖已经具备，或缺失依赖不阻塞可独立完成的部分；
- 有可执行的验收方式；
- 不与当前共享接口/生产资源发生未协调的写冲突。

典型可以提前准备的增量包括：科研检索记录与 Claim–Evidence、会议/申请材料与截止跟踪、医疗报告索引和就诊时间线、真实账单格式导入与去重、订阅/续费记录、证件和行程提醒、工程工作记录与 Resume。具体是否当周开工由价值、紧迫性、依赖和施工冲突排序，而不是由领域名称决定。

### 只暂停具体阻塞项

下列内容可以不作为首条秘书闭环的前置条件，但它们不能被解释为删除所属需求：

- Baileys capture-before-upstream-ACK 协议补丁：只影响更强的上游无损保证。
- Hermes 全自动事故自愈：不阻塞健康监控与人工/半自动诊断。
- 所有旧 PG schema 逐表移植：不阻塞按新业务语义重建。
- 飞书日历双写：当前日历权威仍采用 AssistHub → Google → Apple。
- ChatGPT 主入口跨端优化：已被飞书/Hermes 的运行入口修订替代，历史需求修订记录保留。
- Claude subscription native provider：可用 CLI 委派不必等待原生 provider。
- Redis、Kafka、Temporal、Kubernetes 等基础设施：只有测量到的需求才引入。

医疗、财务、科研等**不允许整体出现在“暂缓领域”列表**。只能写明具体未就绪子功能及其阻塞原因。

## 测试与审查规则

### 必测
- schema from zero。
- 同一来源事件重复提交。
- Core crash + spool replay。
- 两个 Worker 同时提交时无未处理 busy/重复。
- stale attempt result 不覆盖新版本。
- 快照可恢复。
- 权限 P2/P3 不被 Hermes 绕过。
- Google 写超时后回读再决定重试。
- 工具不可用时不回答成“没有任务”。

### 默认不做
- 未变化代码重复跑全套。
- 一个小改动连续开多个 reviewer。
- 为普通文档产生多份 evidence JSON。
- 为了填并发槽拆任务。
- 用测试数量、工作包数量或文档行数作为进度指标。

每个交付包结束时只需：变更摘要、实际运行的测试及结果、已知限制、下一步。完整日志由程序保存，需要时再读。

## Git 与分支策略

- `main` 暂作为已知生产历史基线，不在 Lean Core 文档阶段改运行代码。
- PR #5 保留为 v4 实现与验证记录，冻结 PostgreSQL persistence 方向，不直接 merge。
- 新实现从后续独立的小功能分支开始；一个 PR 聚焦一个可验收交付。
- v4 子分支暂不删除，待 Lean Core 首条闭环稳定后再决定清理。
- 文档和生产操作的授权分开。批准本文件不等于批准清库、切换、重启或外发。

## 进度衡量

以后同时看“产品范围覆盖”和“真实可用价值”，不能只看其中一边：

- 112 项需求中：完整 / 部分 / 未开始 / 具体受阻 / 已批准修订或退役；

- 新增了哪个用户可直接使用的工作流。
- 修复了哪个实际故障。
- 哪个风险仍开放。
- 哪条端到端链已通过真实验收。
- 运行成本与工程消耗是否可观测。

不再用“完成了多少 work package”代表秘书系统价值；但也不能停止追踪 112 项完整需求覆盖。
