> **Historical v4 reference.** This document records the 2026-09-16 architecture/work programme and is no longer the current construction authority. Use [../architecture/LEAN_CORE.md](../../architecture/LEAN_CORE.md) and [../program/NEXT.md](../../program/NEXT.md) for current work. The original AH-001…AH-112 requirement wording remains preserved in [`docs/architecture/CAPABILITY_COVERAGE.md`](../../architecture/CAPABILITY_COVERAGE.md).
>
# AssistHub / RuncaiHub v4.0 工程设计包

2026-09-16。以已经确认的用户原则收敛，停止逐项追问专业工程细节。

**交付的是目标架构和施工规格，不是已部署系统。** 本次没有修改GitHub、VPS、Neon、Google Calendar或Hermes。文件路径为现有资料定位线索和拟定落点，B01先映射真实仓库。

## 先读这四份

|文件|内容|
|---|---|
|[ARCHITECTURE_v4.0.md](ARCHITECTURE_v4.0.md)|总体架构、数据、日程、权限、ChatGPT、Hermes、监控、迁移与发布|
|[SCHEDULE_SPEC.md](SCHEDULE_SPEC.md)|第一条产品闭环：自动任务排程→Google→Apple，冲突/估时/待确认/回读|
|[DELIVERY_PLAN.md](DELIVERY_PLAN.md)|86个工作包、依赖、拟落点、验收与写入责任|
|[CODEX_START.md](CODEX_START.md)|可直接交给Codex的总Controller启动指令|

## 全范围与可追踪施工

[CAPABILITY_COVERAGE.md](../../architecture/CAPABILITY_COVERAGE.md)逐字保留原112条要求与编号；111条仍在需求范围，AH-037 RA岗位监测退役。111是保留需求数，不是当前可用功能数。科研、导师申请、会议资助和其他领域均保留。

[CAPABILITY_REGISTRY.json](CAPABILITY_REGISTRY.json)供导入需求总账；[WORK_PACKAGES.json](WORK_PACKAGES.json)供Controller调度；[ACCEPTANCE_TESTS.json](ACCEPTANCE_TESTS.json)包含86条工作包验收与32条跨链黄金场景，共118条。全部是验收合同，状态not_run，不是118个通过测试。

## 接口、迁移与管理

- [CONTRACTS.md](CONTRACTS.md)：命名读取、用户命令、候选、动作、队列、规划和Health的公共语义。
- [contracts/README.md](contracts/README.md)：六份关键边界JSON Schema与六份人工样例。
- [MIGRATION_RUNBOOK.md](MIGRATION_RUNBOOK.md)：PostgreSQL切换、持久缓冲、单写主、恢复与带新数据回滚。
- [DECISIONS.md](DECISIONS.md)：18项已确认决定与8项明确工程修订。
- [RISK_REGISTER.md](RISK_REGISTER.md)：22项发布风险、证据和责任工作包。
- [SOURCES.md](SOURCES.md)：用户材料、历史交付和官方技术资料；专业要求与工程初值分开。
- [diagrams/README.md](diagrams/README.md)：五份可编辑Mermaid源，包括完整86工作包DAG。

## 核心施工顺序

真实基线→可恢复数据底座与薄核心并行准备→最小Task/Deadline和早期ChatGPT命名读→日程首个端到端产品→等待/承诺/结案→领域逐包接入。Registry完成后即可并行Hermes地图，不等所有领域。W5是客户端加固，W6是受控运维与联合验收。

日程是第一个能用的产品目标，不能把所有资源耗在仪表盘；总控也不能等全部业务开发完才开始登记。两条线共享同一组身份、证据、权限和版本契约。

## 历史证据与本次验证

旧设计包、原112注册表及2026-09-14观测已读取。最新仓库/PR/当前生产状态本轮未重验；此前61测试报告为用户提供的交付者报告，不能替代本轮真实测试。所有运行状态初始为unknown/unassessed。

[PACKAGING_VERIFICATION.json](PACKAGING_VERIFICATION.json)仅记录本包实际执行的文档/JSON Schema/需求覆盖/依赖DAG/文件引用检查。`SHA256SUMS`用于交付文件完整性校验，属于一次性外部制品边界，不是让Agent日常反复hash仓库。

没有进行数据库/Google/Apple/Hermes/ChatGPT客户端的真实集成测试，没有宣称Mermaid已渲染，没有独立外部reviewer验收。部署过程按对应gate另行执行。
