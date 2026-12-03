<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/guide/assets/mimi-logo-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="docs/guide/assets/mimi-logo-light.png" />
    <img src="docs/guide/assets/mimi-logo-light.png" alt="秘秘" width="160" />
  </picture>
</p>

<h1 align="center">Mimi · 秘秘</h1>

<p align="center"><strong>你的工作，你的智能体，由你掌控。</strong></p>

<p align="center">
  面向研究、工作与日常生活的个人超级智能体。
</p>

<p align="center">
  <a href="https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1"><img src="https://img.shields.io/badge/Alpha_01-Developer_Preview_(Pre--release)-8B5CF6?style=flat-square" alt="Alpha 01 · Developer Preview (Pre-release)" /></a>
  <a href="https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1"><img src="https://img.shields.io/badge/macOS_arm64-Notarized_Pre--release-16A34A?style=flat-square" alt="macOS arm64 Notarized" /></a>
  <a href="docs/releases/v18.0.0-alpha.1-evidence.md#ios-internal-testflight-status"><img src="https://img.shields.io/badge/iOS_TestFlight-Pending_Xcode_Cloud-D97706?style=flat-square" alt="iOS TestFlight Pending Xcode Cloud" /></a>
</p>

<p align="center">
  <a href="https://github.com/mor765504-gif/MGRS"><img src="https://img.shields.io/badge/Governance-MGRS-2563EB?style=flat-square" alt="MGRS" /></a>
  <a href="docs/guide/OVERVIEW.zh-CN.md"><img src="https://img.shields.io/badge/Docs-Available-16A34A?style=flat-square" alt="Documentation" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2563EB?style=flat-square" alt="MIT 许可证" /></a>
</p>

<p align="center">
  <strong>简体中文</strong> · <a href="README.zh-Hant.md">繁體中文</a> · <a href="README.en.md">English</a> ·
  <a href="https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1"><strong>下载 Alpha 01</strong></a> ·
  <a href="docs/guide/OVERVIEW.zh-CN.md">产品文档</a> ·
  <a href="https://github.com/mor765504-gif/MGRS">MGRS</a>
</p>

秘秘是一个个人智能体 Harness，旨在将你的意图转化为有组织的行动。它将对话、研究、知识、工具和多个协作智能体汇聚到同一个工作区。

向秘秘提出一个目标，查看工作的进展，在需要时调整方向，并审阅最终结果及其依据。重要决定始终由你掌控。

## 下载安装 · macOS Developer Preview（Pre-release）

- **macOS（Apple Silicon `arm64`）**：前往 [Mimi · 秘秘 Alpha 01 | Developer Preview（`v18.0.0-alpha.1`）](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) 下载 **`Mimi-v18.0.0-alpha.1-macos-arm64.zip`** 与 `SHA256SUMS.txt`（已完成 Developer ID 签名、Apple 公证与离线 Staple），解压后拖入 `/Applications` 或 `~/Applications` 双击启动。
- **iOS（内部 TestFlight）**：当前为 `WAIT_USER_XCODE_CLOUD_LINK`（Xcode 16.4 本地测试 41/41 通过，待一次性完成 Xcode Cloud 免费通道绑定后推送至内部测试组，不开放公开 Beta；ASC 旧版 `1.8.0 (61)` 并非 Alpha 01）。

## 源码启动 · CLI 安装

当前提供源码准备方式，适用于获授权的开发者和测试人员。进入已审查的配套源码导出目录后，在终端执行以下命令。需要 Python 3.11–3.13、venv、pip 和网络；使用尚未安装的私有目录。

```sh
export MIMI_SOURCE="$(pwd -P)"
export MIMI_HOME="$HOME/Mimi-Web"
export MIMI_STATE_ROOT="$MIMI_HOME/state"

"$MIMI_SOURCE/mac/setup_runtime.sh" "$MIMI_SOURCE" "" python3
export PYTHONPATH="$MIMI_SOURCE/backend:$MIMI_SOURCE/backend/core"
```

启动本地工作区：

```sh
"$MIMI_HOME/runtime/bin/python3" -m deploy.mimi_cli.mimi_harness start \
  --state-root "$MIMI_STATE_ROOT" \
  --frontend-root "$MIMI_SOURCE/frontend" \
  --config "$MIMI_HOME/config.json" --port 18260
```

打开终端显示的本地设置地址，按[命令行 Web 指南](docs/OPERATIONS.zh-CN.md#命令行-web-入口)完成模型配置和登录，保存后按 Ctrl+C 停止，再执行上述启动命令。

完成模型配置后，也可以直接在终端与秘秘对话（沿用上述环境变量，使用独立 CLI 会话目录）：

```sh
"$MIMI_HOME/runtime/bin/python3" -m deploy.mimi_cli.chat_cli \
  --config "$MIMI_HOME/config.json" \
  --state-root "$MIMI_HOME/cli-state"
```

上述为源码与 CLI 入口；已公证的 macOS Apple Silicon 桌面安装包请直接前往 [`v18.0.0-alpha.1` Releases 下载页](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1) 获取。已有安装请勿重复执行初始化。终端对话入口不代表完整工作区能力均已接入 CLI。[CLI 文档](backend/deploy/mimi_cli/README.md) · [已知限制](docs/PUBLICATION.md)

## 为什么做秘秘

秘秘最早来自一个很具体的需求：日程太多，邮件、资料和正在做的项目又分散在不同软件里。一个助手如果只能回答问题，最后还得由人自己在各个工具之间来回协调。

比如周日晚上请秘秘整理下周的日程。它可以查找邀请原文、整理冲突、提出调整方案。如果你突然想起周五那场会改为线上，只需要在主对话中补一句。负责读邮件和安排时间的智能体都应该基于新安排继续工作。至于是否发出改期邮件、修改日历，以及哪些私人资料可以读取，则由你决定。

[秘秘的产品哲学](https://github.com/mor765504-gif/MGRS/blob/main/docs/MIMI-OVERVIEW.md)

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
| **Persona** | 适应交互方式和表达偏好，与权威事实及任务状态分开管理。 |
| **日程、目标与 Routines** | 整理日历、待办、等待事项及周期性任务，跟进长期目标。 |
| **专业工作区** | 面向会议记录、财务资料及组织协作的专门工作流。 |

以上是 Alpha 01 的产品能力范围。具体可用性取决于构建版本、设备、服务配置及授权条件。

## 不同的任务，同一个工作区

**研究。** 研究者提出问题、确定标准，秘秘帮助检索、阅读原始来源、组织资料和核查证据。研究的重点是找到什么证据、怎样支持结论，而不仅是返回更多链接。[检索策略](https://github.com/mor765504-gif/MGRS/blob/main/docs/006-search-strategy.md)

**Agent Workshop。** 多个智能体围绕同一个目标分工；工坊展示任务、依赖、执行者、产物和验收状态。修改目标时，应当把新指令传达给受影响的执行者，而不必重做已经有效完成的工作。

**日常生活。** 秘秘希望连接用户已经使用的邮箱、日历、知识库及专业软件，购物、出行和配送是进一步扩展的方向。实际服务可用性取决于地区、接口及授权；涉及支付等重要步骤，用户可以保留最后的操作权。

## 为持续进行的工作而设计

复杂工作很少在一次回答后结束。秘秘围绕持久化任务状态、协作执行，以及随时审阅和调整正在进行的工作而设计。

其架构由统一工作区、管理任务与授权状态的 Core、智能体运行时，以及工具与远程执行接口组成。秘秘自行管理固定版本的运行时，无须另行运行 Hermes 服务。

| 架构层 | 职责 |
| --- | --- |
| Workspace | 主对话、工坊、Library 与执行界面 |
| Persona | 个性化交互与表达 |
| Core | 身份、记忆、任务、授权与持久化状态 |
| Agent runtime | 模型调用、工具使用与协作执行 |
| Tools & Remote | Skills、MCP、浏览器与远程环境 |
| GenUI | 结构化结果、资源预览与交互 |

Persona 负责如何与人交流，Core 负责可追溯的事实与状态。长期记忆与短期任务上下文应当区分。切换会话、智能体或模型时，工作应尽可能从权威状态继续。

[架构与主对话](https://github.com/mor765504-gif/MGRS/blob/main/docs/002-architecture.md) · [上下文与记忆](https://github.com/mor765504-gif/MGRS/blob/main/docs/003-context-and-memory.md)

## 治理是运行时的一部分

[MGRS（Mimi Governed Runtime Standard）](https://github.com/mor765504-gif/MGRS) 是与秘秘同步发展的智能体治理框架，关注一个基本问题：智能体应当如何代表人开展工作？

其核心设计原则包括：

- **明确授权：** 重要操作受明确的权限与审批边界约束。
- **用户介入：** 用户能够修改指令，并调整正在进行的工作。
- **可查验的执行：** 通过任务状态、结果与执行回执审阅工作过程及成果。
- **有依据的完成：** 任务完成应当有证据支持，部分完成与失败状态应当被明确呈现。

MGRS 作为独立规范发布，秘秘是这些治理原则逐步落实到产品中的实践。

[MGRS 六部分规范](https://github.com/mor765504-gif/MGRS/blob/main/MGRS.md) · [治理准则](https://github.com/mor765504-gif/MGRS/blob/main/spec/01-purpose-and-boundaries.md#mgrs-1) · [开放讨论](https://github.com/mor765504-gif/MGRS/blob/main/docs/OPEN-QUESTIONS.md)

## 模型、部署与隐私

秘秘允许用户配置模型服务。macOS 准备指南列出 OpenAI、OpenRouter、Anthropic、DeepSeek 与 Google 等服务商的配置入口。产品设计支持自有设备部署及用户管理的工作目录；配置外部模型和工具时，所选资料可能发送给相应服务。机密计算与零访问推理是独立的技术目标，当前不宣称已经实现。

[模型与部署配置](docs/OPERATIONS.zh-CN.md) · [隐私与数据控制](docs/PRIVACY-WITHDRAWAL.md)

## Alpha 01（`v18.0.0-alpha.1` · Developer Preview）

首批客户端面向 macOS 与 iOS，当前已发布 **Pre-release**：[**Mimi · 秘秘 Alpha 01 | Developer Preview（`v18.0.0-alpha.1`）**](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1)。

| 维度 | 当前状态 |
| --- | --- |
| **唯一冻结双仓 RC** | `assisthub` `95174ed79444` ↔ `Mimi-Superagent` `dd3bd7cac2d1`（MGRS `8398bd96dec8`） |
| **macOS ARM64 安装包** | 已签名、Apple 公证（`ff49041f-8d76-406a-ad3c-ac5769550e2d`）并离线 Staple；独立只读终审 `GO_WITH_SANDBOX_CAVEAT` |
| **iOS 内部 TestFlight** | `WAIT_USER_XCODE_CLOUD_LINK`（Mac 本地 41/41 通过；ASC 旧版 `1.8.0 (61)` 为 pre-RC-2，非本版） |
| **Full V18 GA** | `NO-GO`（完整保留 69 项基础门禁、295 项 Audit295 分母与 17 项 Post-Alpha 延期项） |

工程验收记录已与用户下载入口分离；2026-11-28 至 2026-12-01 的冻结前历史候选已完整归档且不删除原始证据：

- [Releases 下载页（`v18.0.0-alpha.1`）](https://github.com/mor765504-gif/Mimi-Superagent/releases/tag/v18.0.0-alpha.1)：唯一验收安装包、校验文件与脱敏公开证据包
- [Alpha 01 公开工程验收报告](docs/releases/v18.0.0-alpha.1-evidence.md)：七闭环实测数据、同 SHA 证明与三轮独立终审轨迹
- [历史候选归档索引](docs/releases/HISTORICAL-ARCHIVE.md)：冻结前候选归档清单（不作为最新版本）
- [版本状态与已知限制](docs/PUBLICATION.md) · [产品指南](docs/guide/OVERVIEW.zh-CN.md) · [macOS 运维指南](docs/OPERATIONS.zh-CN.md#macos-秘秘准备版) · [隐私与数据控制](docs/PRIVACY-WITHDRAWAL.md)

## 许可证与致谢

秘秘以 Hermes 为运行时基础。项目自有原创内容采用 [MIT 许可证](LICENSE)，第三方组件保留各自的许可证及[声明](NOTICE.md)。
