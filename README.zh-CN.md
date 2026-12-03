<p align="center">
  <img src="frontend/web/assets/mimi/default.png" alt="秘秘" width="132" />
</p>

<h1 align="center">Mimi · 秘秘</h1>

<p align="center"><strong>你的个人智能体，由你掌握。</strong></p>

<p align="center">
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Mimi-Alpha_01-8B5CF6?style=flat-square" alt="Mimi Alpha 01" /></a>
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Status-Developer_Preview-F59E0B?style=flat-square" alt="开发者预览" /></a>
  <a href="https://github.com/mor765504-gif/MGRS"><img src="https://img.shields.io/badge/Governance-MGRS-2563EB?style=flat-square" alt="MGRS 治理框架" /></a>
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong> ·
  <a href="docs/guide/OVERVIEW.zh-CN.md">产品指南</a> ·
  <a href="docs/PUBLICATION.md">发行状态</a>
</p>

秘秘是一个面向研究、日常工作和长期任务的个人智能体 Harness。它将对话、资料、工具和多个协作智能体组织在同一个工作区中，并自行管理固定版本的 Hermes 运行时与 Core。

你可以交给秘秘一个目标，由它根据可用工具组织工作。执行过程中，你仍然可以修改要求、决定哪些操作需要自己批准，以及在之后回来查看结果与依据。

我们想做的是一种更自然的委托关系：**把工作交给智能体，但不必把对工作的控制权一起交出去。** 秘秘应该减少你在工具与任务之间来回协调的负担，同时保留你对重要决定和授权范围的掌控。

## 我们正在构建什么

Alpha 01 的研发范围覆盖以下产品能力。具体可用性与验收情况取决于候选版本、模型服务、设备及授权条件。

| 能力 | 用途 |
| --- | --- |
| <img src="frontend/web/assets/mimi/search.png" alt="" width="36" /> **对话与研究** | 搜索、阅读来源、处理资料，追溯回答所依据的证据。 |
| <img src="frontend/web/assets/mimi/workshop.png" alt="" width="36" /> **多智能体工坊** | 委托与协调多个 Agent，查看执行进度、介入过程并审阅结果。 |
| <img src="frontend/web/assets/mimi/lit.png" alt="" width="36" /> **Library 与记忆** | 在用户授权范围内管理对话、文档和持续工作的上下文。 |
| **Computer Use 与远程环境** | 在 API 无法满足任务要求时，借助浏览器与远程计算环境开展工作。 |
| **GenUI 与原生客户端** | 在工作区内呈现交互结果、资源预览和审批；Alpha 客户端目标为 macOS 与 iOS。 |
| <img src="frontend/web/assets/mimi/report.png" alt="" width="36" /> **Skills 与连接器** | 通过可复用技能及 MCP 集成扩展工作区能力，按配置与授权使用。 |

## 智能体该怎么替人做事

[MGRS（Mimi Governed Runtime Standard）](https://github.com/mor765504-gif/MGRS) 来自开发秘秘时遇到的实际问题：智能体可以替人决定哪些事情？执行中的新指令怎样传到每一个 Agent？多个 Agent 如何分工？什么样的结果才算真正完成？

秘秘尝试通过明确的审批边界、持久化任务状态、隐私控制和可查验的执行回执，把这些原则落实到运行时。MGRS 同时是一项独立、公开的治理讨论；规范中提出的设计并不代表秘秘已经全部实现或通过验收。

## Developer Preview · Alpha 01

> Alpha 01 正处于集成与验收阶段，功能范围已冻结，尚非正式发行。源码合流、实体设备安装、外部服务验证和生产验收分别计量。本仓目前没有已验收的最终安装包或已确认的 TestFlight 分发。

默认分支是私有发布源码基线，不一定等同于最新施工候选。已有测试只证明实际验证过的版本和流程。详见[发行与已知限制](docs/PUBLICATION.md)、[源码晋级规则](docs/SOURCE-PROMOTION.md)及[开发仓](https://github.com/mor765504-gif/assisthub)。

## 开始使用

获授权的开发者与测试人员可阅读 [macOS arm64 准备版指南](docs/OPERATIONS.zh-CN.md#macos-秘秘准备版)，了解配置、首次启动、模型服务接入、更新、备份与恢复。秘秘自行启动固定 Hermes 运行时，无须另行运行 Hermes 服务。

这是候选版本的准备指南，并非正式版下载入口。配置的模型和工具可能接收所选资料，使用前请阅读[数据与隐私说明](docs/PRIVACY-WITHDRAWAL.md)。

## 文档

- [01 · 产品指南](docs/guide/OVERVIEW.zh-CN.md)：工作区及主要使用流程
- [02 · MGRS 治理框架](https://github.com/mor765504-gif/MGRS)：设计理念、治理规范与开放问题
- [03 · 安装与运维](docs/OPERATIONS.zh-CN.md)：配置、安装与维护
- [04 · 发行与已知限制](docs/PUBLICATION.md)：验证范围、发行状态及数据边界
- [05 · 源码晋级](docs/SOURCE-PROMOTION.md)：固定源码映射及发行工程
- [06 · 工程指南](AGENTS.md)：仓库与验证约定

## 开发与致谢

[assisthub](https://github.com/mor765504-gif/assisthub) 是开发与集成仓，Mimi-Superagent 承接经过审查、固定来源的发布与维护源码。实现与修复先进入开发仓，再按固定版本晋级。

秘秘以 Hermes 为运行底座，并借鉴包括 DeepSeek Harness 在内的智能体生态。项目自有原创内容采用 [MIT 许可证](LICENSE)，第三方组件保留原有许可及[声明](NOTICE.md)。

原私有仓及导入历史继续保持私有；公开源码须采用单独审查、独立历史的脱敏导出。MGRS 的公开规范与产品源码发行是两件不同的事。
