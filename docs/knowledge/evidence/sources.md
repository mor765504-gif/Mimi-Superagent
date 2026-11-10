---
title: "来源索引与阅读范围"
reviewed_at: "2026-11-10"
document_role: evidence
publication: internal-review
---

# 来源索引与阅读范围

[知识导航](../README.md) · [版本记录](versions.md) · [能力矩阵](capability-matrix.md)

本次以项目自有资料、固定源码和原始 GitHub 记录为主要依据。用户此前的讨论用于理解产品方向；可对外追溯的设计契机优先连接到已存在的决定、规范和研究文件。没有把检索返回的旧助手结论自动当成当前实现，也没有编造未留档事故或作者动机。

## 已有公开文档

以下均固定在 MGRS 提交 `d51d7933269c56f94957337b4e02aea3611caaa8`，本次实际读取其相关全文，保留历史限定。

| 资料 | 主要用途 |
| --- | --- |
| [Mimi 总览](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md) | 产品哲学、系统分工、个人与企业路径及商业模式 |
| [决定记录](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/DECISIONS.md) | 区分已确认主张、助手提议和待确认权限边界 |
| [MGRS 规范](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md) | 六治理面、十四不变量及 ContextEnvelope / ResultCapsule 设计 |
| [研究说明](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/RESEARCH.md) | 问题来源、设计比较和已有架构推理 |
| [七篇导读导航](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/README.md) | 保留既有阅读结构与解释 |
| [自研搜索策略](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/006-search-strategy.md) | 复用已有独立概念页，不另造竞争版本 |
| [11 月 9 日来源基线](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/sources/2026-11-09-system-baseline.md) | 识别旧实现观察的版本范围 |
| [开放问题](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/OPEN-QUESTIONS.md) | 保留尚未定稿的治理边界 |

这些文档支持“为什么这样设计”和“规范要求什么”。源码和运行结果另有依据，不能由文档措辞直接推出。

## 私有产品源码与实现说明

[PR #12](https://github.com/mor765504-gif/Mimi-Superagent/pull/12)、[PR #15](https://github.com/mor765504-gif/Mimi-Superagent/pull/15)、[PR #17](https://github.com/mor765504-gif/Mimi-Superagent/pull/17)、[PR #14](https://github.com/mor765504-gif/Mimi-Superagent/pull/14)及[实验仓 PR #462](https://github.com/mor765504-gif/assisthub/pull/462)均在本次重新读取元数据。所有 head、base、真实 merge 和临时测试对象分别记录，详见[版本页](versions.md)。

| 概念 | 实际读取的主要源码位置 | 阅读目的 |
| --- | --- | --- |
| Harness | `backend/deploy/mimi_cli/mimi_harness.py`、`mimi_product_runtime.py`、`mimi_kernel.py` | 确认生命周期与 Core / Hermes / SessionDB 归属 |
| Persona | `plugins/mimi_tavern/{engine,runtime,compiler}.py` 及版本观测测试 | 确认加载、预算、编译阶段与压缩边界 |
| Memory | `core/assisthub_core/context.py`、`plugins/mimi_memory/{provider,projection}.py` 及选择测试 | 确认事实权威、新鲜快照与本轮选择 |
| MCP | `native_mcp_authority.py`、`bound_mcp.py`、Core `tools/{authority,mcp_server}.py` | 确认显示名、连接与调用授权的区别 |
| Skill | `mimi_skill_features.py`、`plugins/mimi_skills/__init__.py`、`skills_release/{service,runtime}.py` | 确认 P6 发布基础和新宿主接线 |
| 多 Agent / 网关 | `mimi_orchestration/{runtime,input_adapter,execution_port,executor_router,process_bridge,inference_port}.py` 及依赖测试 | 确认任务端口、结果正文、请求包含与后端边界 |
| GenUI | `frontend/web/shared/genui/`、`genui-state.js`、U13 / U14 / U26 及 `ui26_blocks.py` | 对照已有渲染与 v1.1 设计差距 |
| 零访问研究 | `backend/docs/program/NEXT.md` 与 2026-10-28 相关研究报告 | 确认 DESIGN_ONLY 与实验未执行的限定 |

本表路径用于概览，完整固定 SHA 链接位于每篇概念页。相应文件多从 PR #17 固定 head 读取，是否已经存在于 RC 则结合 PR 变更清单核对。源码阅读没有读取真实私人会话库、凭据或生产配置。

## 已有测试与真实运行材料

本次直接阅读 PR #17 的五个成功 job、一个首次失败 job，以及 PR #15 的四个成功 job。日志中的 checkout 对象、fixture、跳过项和测试数在[版本记录](versions.md)完整说明。它们属于历史 CI 证据，不称作本轮新运行的产品测试。

[INTEGRATION-PLAN](https://github.com/mor765504-gif/Mimi-Superagent/blob/1dd86db66894ecabcd518be1e5cb1aac8d9fc462/docs/guide/INTEGRATION-PLAN.md)和相关 MCP 生命周期文档包含旧版本受限真实运行及受控旅程记录。本次复读其适用范围，未重新取得或公开私人原始转录。源码、fixture、真实模型、设备和生产验收的证据层级持续分开。

## GenUI 定案的原始文件

本次完整读取两份既有文件：

- [Mimi-GenUI-改造定案-20261107.md，v1](https://chatgpt.com/library?file_id=libfile_85f60c7069cc8191a8826a1204e34c09&account_id=personal)。
- [2026-11-07-genui-streaming-rendering.md，v1.1](https://chatgpt.com/library?file_id=libfile_7bf97a9adc048191a7cb5c30fbdd2b2a&account_id=personal)。

v1.1 明确为 DESIGN_READY，并取代 v1 的相关施工细节。它要求 SSE 不等待 UI 投影，按需通过认证读回形成最终投影；不能继续把 v1 的逐最终事件同步投影写作最新定案。两份文件均不是产品改造完成回执。

这些原文件链接沿用其现有访问权限。团队无法打开时，应由所有者按已有权限提供可分享的设计副本；链接本身不授予访问，也不意味着本次已经将原文件公开。

## 外部资料的使用边界

零访问页补充核对 Apple 和 Google 的英文官方资料，用于解释远程证明、受保护计算边界与信任链。具体网址与访问范围在该页列明。外部平台能力不能转移为秘秘已经实现的能力，也不能由某种芯片或 SDK 名称推导整个系统符合“零访问”。

没有使用未经授权的外部中文网站，没有把百科或社区转载当成关键技术事实依据。项目自有中文 GitHub 文档与用户提供文件属于本次明确要求对照的材料。

## 怎样续接这份证据结构

新增实现时，把实际 commit、PR、测试对象、环境、场景、失败及运行限制写入对应证据页，再更新概念页。新增产品想法时，先注明属于用户决定、设计提议还是待确认问题。原始记录保留在其原位置；概念页负责解释，不替代来源。

