# Publication and version information / 发布与版本说明

[English operations](OPERATIONS.md) · [中文运维](OPERATIONS.zh-CN.md) · [English overview](guide/OVERVIEW.en.md) · [中文总览](guide/OVERVIEW.zh-CN.md)

## Current candidate and known limitations / 当前候选与已知限制

This is a candidate, not a completed release. The combined source and final Mac package have not been frozen or accepted. No final download link or package digest is available. Earlier checks cover only the versions and journeys actually tested; they do not establish acceptance of the final package or production deployment.

Earlier real workspace checks exercised conversation, search, tasks, approvals and recovery in limited scenarios. Observed issues included empty tool bubbles, a finance original-viewer failure and narrow-screen header overlap; subsequent changes need verification on the final combined candidate. Other feature and external-service journeys remain scoped or unverified. A successful approval or service health check does not establish external delivery. Real provider, controlled-fixture and physical-device results are separate.

当前仅为候选，并非完成发布。组合源码和最终 Mac 包尚未冻结及验收；尚无最终下载地址或软件包摘要。先前检查只覆盖实际测试过的版本与流程，不代表最终包或生产部署验收。

先前真实工作区已在限定场景下检查对话、搜索、任务、审批与恢复。观察到的问题包括空工具气泡、财务原文查看失败和窄屏标题重叠；后续修改仍需在最终组合候选上验证。其他功能与外部服务流程仍仅有局部验证或尚未验证。审批或服务健康检查成功不等于外部交付成功；真实 provider、受控样例及物理设备结果分别计量。

## Installation and versions / 安装与版本

Mimi owns startup of its pinned Hermes kernel and Core; it does not need a separately operated Hermes service. Follow the [Mac installation and maintenance guide](OPERATIONS.md#macos-mimi-preparation) for arm64 preparation, configuration, login, updates and same-home backup and restore. The package manifest records the actual paired source tree, kernel pin, architecture and dependencies; `sources.lock.json`, when present, records import provenance and is not the final release version. The preparation app is ad hoc signed and not notarized. Final physical installation, file, notification and lifecycle checks remain pending; cross-home and cross-user restore are unsupported.

秘秘自己启动固定 Hermes 内核和 Core，无须另行运行 Hermes 服务。请按 [Mac 安装与维护指南](OPERATIONS.zh-CN.md#macos-秘秘准备版)完成 arm64 准备、配置、登录、更新及同目录备份恢复。包清单记录实际配套源码树、固定内核、架构和依赖；如有 `sources.lock.json`，它记录的是导入来源，不是最终发布版本。准备应用使用 ad hoc 签名且未公证，最终实体设备安装、文件、通知和生命周期检查仍待完成；不支持跨目录或跨用户恢复。

## Source and data scope / 源码与数据范围

A public source package is a separately reviewed, sanitized export with independent history. The original private repository and its history remain private. Publication, deployment and customer acceptance are separate. Provider calls and selected tools may send material to configured services; ordinary encryption does not establish zero-access inference. Keep credentials, local sessions, databases and backups outside published source.

公开源码包应为单独审查、独立历史的脱敏导出；原私有仓及历史继续保持私有。源码发布、部署和客户验收分别计量。模型调用及所选工具可能把资料发送给配置的服务；普通加密不构成零访问推理保证。凭据、本地会话、数据库和备份应放在公开源码之外。
