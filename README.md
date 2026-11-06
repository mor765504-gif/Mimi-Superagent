# Mimi-Superagent · 秘秘发布仓

**2026-11-07 用户决定：`assisthub` 是实验/开发仓，`Mimi-Superagent` 是发布仓。** 新功能、架构实验、前后端及 Mac 开发统一进入 [`mor765504-gif/assisthub`](https://github.com/mor765504-gif/assisthub)。本仓只承接固定来源的发布候选、经过相应验证的发布源码与交付文档。

[双仓分工与迁移边界](REPOSITORY-MODEL.md) · [实验仓统一入口](https://github.com/mor765504-gif/assisthub/blob/main/REPOSITORY-MODEL.md)

> **源码回迁尚未完成。** 本次只落实仓库角色，不合并产品 PR。现有 PR15 `71411e03` 是待回收到实验仓的开发候选，PR12、PR14、PR16 各自保留实际状态。当前 main 不应被称为最新已验收发行版。

> **Public publication withdrawn (2026-11-03).** This repository remains private. Its imported history contains personal and operational information. Designating it a release repository does not authorize making that history public. Continue to use reviewed sanitized exports and independent publication history. See [privacy withdrawal](docs/PRIVACY-WITHDRAWAL.md).

## 发布流向

`assisthub` 固定候选 → 对应验证与脱敏审查 → 本仓 `release/*` 候选 → 明确批准的版本 tag / Release。

修复先回实验仓，再生成新候选；不在两个仓库并行维护同一功能。实验提交存在、候选打包成功、实际业务验收和正式公开发布分别记录。

## 当前资料入口

- [产品与技术总览](docs/guide/OVERVIEW.en.md) / [中文总览](docs/guide/OVERVIEW.zh-CN.md)。
- [已有功能清单](docs/guide/FRONTEND-INVENTORY.md)、[界面与动效清单](docs/guide/FRONTEND-MOTION-INVENTORY.md)。
- [安装与运维](docs/OPERATIONS.md) / [中文运维](docs/OPERATIONS.zh-CN.md)。
- [候选与验收入口](docs/guide/INTEGRATION-PLAN.md)、[发布边界](docs/PUBLICATION.md)。
- [后端历史状态与具名部署](backend/docs/program/NEXT.md)。

这些文档按其具体 ref/日期理解，不把旧 main 的说明覆盖 PR15 源码或 RC4 的交付记录。

## 当前源码布局

| 路径 | 内容 |
|---|---|
| `backend/` | AssistHub Core、适配器、Hermes 扩展与历史来源 |
| `frontend/` | Web 工作区、宿主适配、契约与测试 |
| `tools/`、`tests/` | 原有组合准备、检查与版本工具 |
| `docs/` | 发布、运维、用户指南与历史证据 |
| `sources.lock.json` | 原始导入来源，不是当前发布版本清单 |

原始 backend 导入点为 `90d1adc2e885c0a6f62f27a57f31347ccaca0320`，frontend 导入点为 `bb351475eec57a0c4b0c72c74ff41acf2cf87722`。现有 Git 历史、未合并 PR 和候选源代码本次均未删除或改写。

运行命令与依赖以选定版本的运维指南为准。只读检查与合成 fixture 不等于真实供应商、Mac 实机或生产验收。既有组件许可证和 NOTICE 保持原样，仓库角色变化不产生新的开源授权。
