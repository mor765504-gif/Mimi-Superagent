# Mimi-Superagent

[English](README.md) · **简体中文**

[中文产品知识体系（团队审稿）](docs/knowledge/README.md)：截至 2026-11-10（北京时间）的设计与证据说明，包含 PR #17 未合并补充。

> 当前是候选而非完成发布：[已验证范围与已知限制](docs/PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制)。最终组合源码和脱敏 Mac 包尚未冻结及验收，也尚无下载地址或发布哈希。

![秘秘](frontend/web/assets/mimi/default.png)

秘秘是自有的个人 Agent harness：自己启动固定版本的 Hermes 内核和 Core，提供统一工作区，并管理本地配置与状态；使用者不需要另行运行 Hermes 服务。可以提交问题与资料，查看任务进度、审批、结果及回执。

Mac arm64 候选从[安装、首次配置与登录](docs/OPERATIONS.zh-CN.md#macos-秘秘准备版)开始，同一指南还包括更新、备份、恢复和故障诊断。必须先从审查后的导出源码准备软件包；本仓本身不是最终安装包。[功能指南](docs/guide/OVERVIEW.zh-CN.md) · [发布历史与边界](docs/PUBLICATION.md)。

原私有仓及其导入历史不得直接公开。公开源码须使用独立历史、单独审查的脱敏导出。如有 `sources.lock.json`，它记录导入来源，并非最终配套发布版本；第三方声明仍然适用。
