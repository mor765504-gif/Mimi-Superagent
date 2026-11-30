<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/mimi-dark.png" />
    <img src="docs/assets/mimi-light.png" alt="Mimi" width="84" height="84" />
  </picture>
</p>

<h1 align="center">Mimi Superagent · 秘秘</h1>

<p align="center">你的智能体，你的模型，你的工作空间。</p>

<p align="center">
  <a href="docs/PUBLICATION.md"><img alt="Status: Preview Candidate" src="https://img.shields.io/badge/Status-Preview_Candidate-72246C?style=flat-square"></a>
  <a href="docs/guide/OVERVIEW.en.md"><img alt="Harness: Mimi" src="https://img.shields.io/badge/Harness-Mimi-3855FF?style=flat-square"></a>
  <a href="https://github.com/mor765504-gif/MGRS"><img alt="Governance: MGRS" src="https://img.shields.io/badge/Governance-MGRS-8B5CF6?style=flat-square"></a>
</p>

<p align="center">
  <a href="docs/OPERATIONS.md"><img alt="Models: BYOK" src="https://img.shields.io/badge/Models-BYOK-64748B?style=flat-square"></a>
  <a href="docs/guide/OVERVIEW.en.md"><img alt="Docs: Available" src="https://img.shields.io/badge/Docs-Available-16A34A?style=flat-square"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-64748B?style=flat-square"></a>
</p>

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong> · <a href="README.zh-HK.md">繁體中文</a></p>

秘秘是一个面向个人的 Superagent Harness，围绕模型互操作、持续委托与用户自主控制设计。它将对话、资料、任务、审批与结果组织在统一工作空间中。秘秘自行启动固定版本的 Hermes 内核与 Core，无须另外运行 Hermes 服务。

项目围绕统一模型入口、自带 API（BYOK）、受治理的任务执行，以及可扩展的工具与交互界面构建。[MGRS](https://github.com/mor765504-gif/MGRS) 记录秘秘的治理原则。

[使用指南](docs/guide/OVERVIEW.zh-CN.md) · [安装与维护](docs/OPERATIONS.zh-CN.md) · [版本说明](docs/PUBLICATION.md)

## 开发者预览

秘秘仍在积极开发中，接口和配置格式可能发生不兼容变更。当前源码为预览候选，并非已经验收的公开发布或最终安装包。公开源码须通过单独审查、脱敏导出，并使用独立提交历史。

运行前请阅读[已知限制与发布边界](docs/PUBLICATION.md)及[安全说明](SAFETY.md)。

## 运行

参阅 [macOS arm64 准备、配置及维护指南](docs/OPERATIONS.zh-CN.md)，配置自己的模型服务与现有工作空间。最终安装包与校验摘要将在验收并公开发布后提供；目前没有已确认的最终下载地址。

## 社区与支持

拟通过 GitHub Discussions 集中收集使用反馈、故障报告、功能建议及扩展作品。分享兼容扩展时可使用 `mimi-plugin` 主题，便于社区发现。初期贡献政策见[贡献指南](CONTRIBUTING.md)。

## 贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。初期预览阶段拟集中通过 Discussions 接收外部反馈，暂不接收外部 Pull Request。

## 开发

从[使用指南](docs/guide/OVERVIEW.zh-CN.md)、[运维文档](docs/OPERATIONS.zh-CN.md)与[版本说明](docs/PUBLICATION.md)开始。评测与验收证据的披露规则见[评测说明](BENCHMARK.md)。

## 引用

科研引用时，请注明实际公开的仓库地址、版本或提交，以及所评测的具体制品。正式公开后将补充稳定的引用信息。

## 许可

项目自有原创软件采用 [MIT](LICENSE) 许可证。第三方组件保留各自许可，详见[第三方声明](THIRD_PARTY_NOTICES.md)。MGRS 规范文本另行授权。品牌资源见[品牌指南](BRAND_GUIDELINES.md)。
