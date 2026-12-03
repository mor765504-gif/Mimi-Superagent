<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/guide/assets/mimi-logo-dark.png" />
    <img src="docs/guide/assets/mimi-logo-light.png" alt="秘秘" width="160" />
  </picture>
</p>

<h1 align="center">Mimi · 秘秘</h1>

<p align="center"><strong>你的工作，你的智能体，由你掌控。</strong></p>

<p align="center">
  面向研究、工作与日常生活的个人超级智能体。
</p>

<p align="center">
  <a href="docs/PUBLICATION.md"><img src="https://img.shields.io/badge/Alpha_01-Developer_Preview-8B5CF6?style=flat-square" alt="Alpha 01 · 开发者预览" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2563EB?style=flat-square" alt="MIT 许可证" /></a>
</p>

<p align="center">
  <strong>简体中文</strong> · <a href="README.zh-Hant.md">繁體中文</a> · <a href="README.en.md">English</a> ·
  <a href="docs/guide/OVERVIEW.zh-CN.md">产品文档</a> ·
  <a href="https://github.com/mor765504-gif/MGRS">MGRS</a>
</p>

秘秘是一个个人智能体 Harness，旨在将你的意图转化为有组织的行动。它将对话、研究、知识、工具和多个协作智能体汇聚到同一个工作区。

向秘秘提出一个目标，查看工作的进展，在需要时调整方向，并审阅最终结果及其依据。重要决定始终由你掌控。

## 从提出问题到完成工作

| 能力 | 产品设计 |
| --- | --- |
| **研究** | 探索问题、检索与阅读来源、分析文档，并追溯研究发现的证据。 |
| **多智能体工坊（Agent Workshop）** | 将复杂任务委托给多个协作智能体，协调分工、查看进展，并在需要时介入。 |
| **Computer Use** | 在工具与 API 无法满足任务需要时，将智能体的工作延伸到浏览器和远程计算环境。 |
| **Library 与记忆** | 汇集文档、对话与相关工作上下文，使工作能够跨会话延续。 |
| **生成式界面（GenUI）** | 在对话和工作区内直接呈现交互式结果、资源预览和审批控件。 |
| **Skills 与连接器** | 通过可复用技能、MCP 工具及已配置的外部服务扩展秘秘。 |
| **原生客户端** | 将工作区带到 macOS 与 iOS，保持工作的连续性和用户的控制权。 |

以上是 Alpha 01 的产品能力范围。具体可用性取决于构建版本、设备、服务配置及授权条件。

## 为持续进行的工作而设计

复杂工作很少在一次回答后结束。秘秘围绕持久化任务状态、协作执行，以及随时审阅和调整正在进行的工作而设计。

其架构由统一工作区、管理任务与授权状态的 Core、智能体运行时，以及工具与远程执行接口组成。秘秘自行管理固定版本的运行时，无须另行运行 Hermes 服务。

## 治理是运行时的一部分

[MGRS（Mimi Governed Runtime Standard）](https://github.com/mor765504-gif/MGRS) 是与秘秘同步发展的智能体治理框架，关注一个基本问题：智能体应当如何代表人开展工作？

其核心设计原则包括：

- **明确授权：** 重要操作受明确的权限与审批边界约束。
- **用户介入：** 用户能够修改指令，并调整正在进行的工作。
- **可查验的执行：** 通过任务状态、结果与执行回执审阅工作过程及成果。
- **有依据的完成：** 任务完成应当有证据支持，部分完成与失败状态应当被明确呈现。

MGRS 作为独立规范发布，秘秘是这些治理原则逐步落实到产品中的实践。

## Alpha 01

首批客户端面向 macOS 与 iOS。Alpha 01 为正在进行集成和验收的开发者预览版本，最终安装包及 TestFlight 分发尚未确认。

- [产品指南](docs/guide/OVERVIEW.zh-CN.md)
- [macOS 安装与配置](docs/OPERATIONS.zh-CN.md#macos-秘秘准备版)
- [版本状态与已知限制](docs/PUBLICATION.md)
- [隐私与数据控制](docs/PRIVACY-WITHDRAWAL.md)

## 许可证与致谢

秘秘以 Hermes 为运行时基础。项目自有原创内容采用 [MIT 许可证](LICENSE)，第三方组件保留各自的许可证及[声明](NOTICE.md)。
