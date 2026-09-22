# AssistHub Lean Core — 下一阶段施工入口

日期：2026-09-22  
目标设计：[LEAN_CORE.md](../architecture/LEAN_CORE.md)

本文件取代旧 v4 86/89 工作包作为下一阶段默认施工入口。旧计划、证据和分支继续保留为历史与可复用材料，不自动删除，不自动合并。

## 当前原则

1. 飞书是日常主入口，Hermes 是秘书主体。
2. AssistHub 是薄业务后端，不重建第二套 Agent / 会话框架。
3. 新规范状态以 SQLite 单写 Core 为目标；旧 PostgreSQL 在切换完成前保持可回退、可审计。
4. 复用现有 WhatsApp、Moodle、Attendance、DeepSeek、Ops 的有效逻辑。
5. 不全量迁移旧业务表；只显式带入必要未完成事项、用户设置、外部事件映射、动作回执和去重边界。
6. 一次只推进能独立验收的交付，不因长期 112 能力全部未完成而阻塞首条秘书闭环。
7. 常规改动只做针对性测试和一次合并审查；高风险迁移、权限、外部动作增加对应检查。
8. AH-037 RA 岗位监测继续退役。

## 十个交付包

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
| 9 | Hermes 总控 | 系统地图、功能/工程模式、健康、成本、审批 | 每个绿灯有 freshness；可下钻到组件与事故 |
| 10 | 生产切换与恢复 | 新旧权威边界、旧库快照、回滚、异地备份 | 切换无双写歧义；回滚不丢新动作；恢复演练通过 |

这些是交付边界，不是十个独立微服务，也不是必须全部完成后才允许上线任何功能。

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

## 第一批只做什么

第一批工程只允许同时打开以下窄范围：

### A. Core skeleton
- 新 SQLite schema v1。
- 单写 Core 进程。
- ingest 幂等键。
- jobs 表和短租约。
- snapshot + restore smoke。
- 不迁医疗、财务、科研专用模型。

### B. Feishu/Hermes first-use
- 核验已安装 Hermes 版本与 Feishu 长连接能力。
- 建个人用户白名单。
- 接 get_attendance / get_source_health / get_system_overview。
- 仅只读；不借飞书接入顺手做外发动作。

### C. Source adapters
- 先定义一个统一 ingest envelope。
- WA / Moodle / Attendance 分别改存储出口。
- 增加小型持久 spool。
- 不在这一步重写抓取器或模型逻辑。

### D. Usage ledger
- 统一真实 provider/model/usage。
- Attendance 纳入。
- unknown billing 不记 0。
- 先提供 get_ai_cost，不做复杂 Dashboard。

## 明确暂缓

以下内容不作为第一条秘书闭环前置条件：

- Baileys capture-before-upstream-ACK 的协议补丁。
- Hermes 自动自愈全部事故。
- 全 112 能力重新逐项验收。
- 所有旧 PG schema 逐表移植。
- 医疗/财务/科研完整领域模型。
- 飞书日历双写。
- ChatGPT 主入口 Actions/MCP 跨端优化。
- Claude subscription native provider 化。
- 大型向量库、Redis、Kafka、Temporal、Kubernetes。

如真实负载或需求证明需要，再增加。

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

以后只用这几类指标：

- 新增了哪个用户可直接使用的工作流。
- 修复了哪个实际故障。
- 哪个风险仍开放。
- 哪条端到端链已通过真实验收。
- 运行成本与工程消耗是否可观测。

不再用“完成了多少 work package”代表秘书系统价值。
