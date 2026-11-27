# V17M · Personal Migration & Interaction

日期：2026-11-27。状态：PLANNED（仅施工前置文件，不启动 worker，不代表代码、验收或发布已经完成）。

目标：让已经深度使用 AI 的用户将实际工作环境迁入秘秘，使其成为研究、开发、办公、创作及持续委托的统一入口。保留外部 Agent 原生 Harness 与应用 MCP；学习、脑爆、研究、执行在同一工作上下文中自然切换。交互重构优先减少重复解释、找工具、查状态和续作的负担，而非增加独立模式、架构层或卡片数量。

## 固定输入

- 开发仓：mor765504-gif/assisthub，进入本轮的代码基线 [3c6a6066](https://github.com/mor765504-gif/assisthub/commit/3c6a60665c67e96920abe18450517de72cb87886)，分支 integration/vnext17-plugin-ecosystem；V17P 实测冻结候选 c802ff9946174f18585beb332753dd427acfea58。启动前刷新远端，若有后继提交，先审查差异及证据失效范围，不静默改基线。
- [NEXT 当前记录](https://github.com/mor765504-gif/assisthub/blob/3c6a60665c67e96920abe18450517de72cb87886/docs/program/NEXT.md)：V17P 12/12 + I0 集成；21/21 宿主套件为既有记录，不是本轮复跑；RC_ACCEPTED=UNVERIFIED，PRODUCTION_ACCEPTED=NOT_RUN。P11 真实 OAuth、P17 付费模型、P19 Linux 洁净构建及 V16/V17 外部未决项不清零。最新基线 check-runs 查询为 0；11-25 main 的 required/engineering/product 自动检查失败，日志步骤不可见，原因尚未确认。
- 主线 8225a72744ce1d6a79a55505433ec2a887a04544；Mimi-Superagent main 56b5466c98b712c9cea70b9bf3a7012fb783cb78，sources.lock.json 的 release_mapping.source_commit 指向上述 V15 主线，不能把候选当成已发布版本。
- MGRS [PR #9](https://github.com/mor765504-gif/MGRS/pull/9) 为治理补充 Draft；不在本轮修改治理仓。沿用原有治理合同。
- [原 V17P 指引](https://github.com/mor765504-gif/assisthub/tree/9a0ec5d70e93da2c4b9eaf28a0925317eb3f61e9/docs/plans/2026-11-26-vnext17-plugin-ecosystem) 与 [V17 指引](https://github.com/mor765504-gif/assisthub/tree/a282a36d2596b5051a4b518abea73f0311d520be/docs/plans/2026-11-26-vnext17) 是继承合同和历史验收的来源。根 AGENTS 与实际 NEXT 为当前权威。

## 阅读与开工

1. [CONTROL.md](CONTROL.md)：目标、权威、席位、依赖和停止条件。
2. [SEAMS.md](SEAMS.md)：生产者/消费者契约、共享文件归属和接线。
3. [WORK_PACKAGES.md](WORK_PACKAGES.md)：逐席施工、写集、依赖、交付。
4. [MIGRATION_MATRIX.md](MIGRATION_MATRIX.md)：已有能力迁移与上游研究映射。
5. [ACCEPTANCE.md](ACCEPTANCE.md)：场景验收、真实证据、发布闸门。
6. [ROLLBACK.md](ROLLBACK.md)：保存原环境、恢复与三仓晋级。
7. [MASTER_PROMPT.md](MASTER_PROMPT.md)：交给具备实际宿主访问权限的 C0 的自包含入口。
8. [SEATS.json](SEATS.json)：静态计划清单，仅供 C0 对账，不是运行账本、不代表可直接提交给未知 dispatcher。

## 本轮交付补充（用户明确要求）

施工完成后必须实际执行本地 CI 测试验收、上传固定源候选至 AssistHub GitHub、同步配对源码至私有 Mimi-Superagent 发布仓，并在本地洁净配对检出上复验、回读两个远端提交和来源锁。不能停留在本地代码、报告或配对提案。具体执行次序和验收门禁见 CONTROL、WORK_PACKAGES W11 和 ACCEPTANCE A10。此次授权范围为本轮代码的正常 Git 提交、上传和配对同步；不等于公开发布、Tag/Release 或生产部署授权。

建议文档分支 docs-vnext17-personal-migration-20261127；正式开工由 C0 从本文件所在固定提交派生 integration/vnext17-personal-migration，保留父候选及历史证据。不得在本轮前置阶段创建/伪造运行 claim、改 NEXT、启动计费调用、改 main、晋级产品仓或部署。
