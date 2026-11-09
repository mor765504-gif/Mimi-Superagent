---
title: "秘秘 Mimi 产品知识体系"
reviewed_at: "2026-11-10"
document_role: navigation
publication: internal-review
---

# 秘秘 Mimi 产品知识体系

这套材料帮助团队说明：秘秘希望解决什么问题，为什么作出这些设计选择，现有系统怎样工作，以及哪些结论已经有证据、哪些仍在验证或设计中。读者可以从产品问题进入，也可以直接打开一个概念继续深入。

**秘秘面向个人与企业，围绕持续交互、长期上下文、记忆和跨工具任务组织 AI 工作空间。Mimi Harness 负责把模型判断接到实际环境；MGRS 规定协作中的权限、事实、版本、交接、效果与恢复责任。** 治理面向可观察行为与实际效果，保留模型选择方法的自主性。[产品哲学与依据](product-philosophy.md)

本次核验日期为 **2026 年 11 月 10 日，北京时间**。新增材料用于内部团队审稿，保留现有公开 MGRS 规范、七篇导读和产品总览。工程源码引用指向固定提交；本次没有把源码复制到公开仓，也没有进行生产部署。仓库公开状态与当前能力状态是两件不同的事。

## 从你的问题开始

| 你想先弄清什么 | 从这里进入 | 下一步可以读 |
| --- | --- | --- |
| 为什么要做一个长期个人 Agent？ | [产品哲学](product-philosophy.md) | [贯穿一个任务看系统](walkthrough.md) |
| 不同窗口和专业任务怎样仍是同一个秘秘？ | [Persona](concepts/persona.md) | [Memory](concepts/memory.md) |
| 为什么“保存过”不代表“这次能正确想起”？ | [Memory](concepts/memory.md) | [上下文治理](concepts/context-governance.md) |
| 模型已经很强，运行系统还需要做什么？ | [Harness](concepts/harness.md) | [MCP](concepts/mcp.md) |
| 工具连接、工作方法和执行后端是什么关系？ | [MCP](concepts/mcp.md) | [Skill](concepts/skill.md)、[统一执行网关](concepts/execution-gateway.md) |
| 多个 Agent 怎样真正接续彼此的工作？ | [多 Agent 协作](concepts/multi-agent.md) | [上下文治理](concepts/context-governance.md)、[MGRS](concepts/mgrs.md) |
| 为什么可点击的界面还需要区分显示与提交？ | [GenUI](concepts/genui.md) | [MGRS](concepts/mgrs.md) |
| 云端便利与数据自主权怎样同时成立？ | [零访问加密推理](concepts/confidential-inference.md) | [当前能力矩阵](evidence/capability-matrix.md) |
| 哪些内容可以拿去介绍，依据在哪里？ | [当前能力矩阵](evidence/capability-matrix.md) | [版本记录](evidence/versions.md)、[来源索引](evidence/sources.md) |

## 三条连续阅读路径

**第一次了解秘秘。** 先读[产品哲学](product-philosophy.md)，再用[贯穿任务](walkthrough.md)理解整体关系，最后读[能力矩阵](evidence/capability-matrix.md)。这条路径足以形成准确的项目介绍，不要求读者先掌握全部缩写。

**关心长期使用体验。** 从 [Persona](concepts/persona.md) 进入 [Memory](concepts/memory.md)，再读[上下文治理](concepts/context-governance.md)和 [GenUI](concepts/genui.md)。前面三页解释连续性来自哪些材料与状态，最后一页解释用户怎样看见、理解和操作工作结果。

**关心工程与治理。** 依次读 [Harness](concepts/harness.md)、[MCP](concepts/mcp.md)、[Skill](concepts/skill.md)和[统一执行网关](concepts/execution-gateway.md)，再进入[多 Agent](concepts/multi-agent.md)与 [MGRS](concepts/mgrs.md)。[零访问加密推理](concepts/confidential-inference.md)单独解释更强隐私目标所需的信任边界与证据。

阅读路径只是导航，同一概念可以出现在多条路径中。文件按稳定概念命名，避免把彼此交叉的职责硬塞进互斥分类。

## 十一个独立概念页

| 概念 | 本页主要解释的关系 | 当前最需要保留的状态区别 |
| --- | --- | --- |
| [Persona](concepts/persona.md) | 稳定身份、场景切面、会话状态与表达连续性 | 原有装配已存在；PR #17 新版本观测未合并 |
| [Memory](concepts/memory.md) | 事实权威、有效性、授权与本轮选择 | Core 事实路径与新词面选择器分别说明 |
| [Harness](concepts/harness.md) | 模型、宿主、Core、Hermes 与实际执行 | 发布候选有实现，不能替代整体生产验收 |
| [MCP](concepts/mcp.md) | 工具连接与当前调用授权 | 接口可见、调用获准、效果确认逐层区分 |
| [Skill](concepts/skill.md) | 工作方法、批准发布与原生发现 | 已有 P6 与 PR #17 新宿主接线分开 |
| [上下文治理](concepts/context-governance.md) | 材料、版本、预算及实际请求 | 已有局部机制与完整 ContextEnvelope 设计分开 |
| [多 Agent](concepts/multi-agent.md) | 分工、依赖、输入消费、验收与恢复 | 请求包含与语义理解不能等同 |
| [MGRS](concepts/mgrs.md) | 六个治理面、十四条不变量与实现映射 | 规范为设计候选；部分机制有实现 |
| [统一执行网关](concepts/execution-gateway.md) | 任务执行端口、路由、权限和持久回执 | PR #15 已合入 RC；供应商 CLI 与生产范围另验 |
| [GenUI](concepts/genui.md) | 可理解展示、本地交互和权威动作 | 现有渲染已实现；流式渐进改造仍是设计 |
| [零访问加密推理](concepts/confidential-inference.md) | 部署选择、明文边界、证明与密钥绑定 | 研究状态，不作已交付隐私保证 |

## 现有材料继续在哪里使用

既有 [MGRS 公开总览](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md)保留产品背景，[七篇导读](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/README.md)保留规范入门路径，[MGRS.md](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md)仍是当前规范正文，[原始归档](https://github.com/mor765504-gif/MGRS/tree/d51d7933269c56f94957337b4e02aea3611caaa8/archive)保留形成过程。本体系补充深度概念页与更新后的状态，不制造另一份竞争性规范。

[秘秘自研搜索策略](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/006-search-strategy.md)已经有独立说明页，因此直接纳入阅读关系，不重复改写。它与 MCP 的检索接口、Skill 的工作方法和上下文中的证据选择互相联系，设计归属仍是秘秘自研策略。

原文件与新页面的逐项对应见[已有工作保留与扩展映射](maintenance/existing-work-map.md)。

## 使用和维护

对外介绍前，先查看[能力矩阵](evidence/capability-matrix.md)中对应表述的适用范围。团队成员可以复制各概念页末尾的介绍段落，但应连同“候选”“待合并”“设计”或“研究”限定一起使用。源码或资料需要权限时，链接无法被外部读者访问并不等于可以自动公开其内容。

更新时依照[编辑指南](maintenance/editing-guide.md)，使用[页面模板](maintenance/page-template.md)，在[变更记录](maintenance/CHANGELOG.md)写明哪些判断和证据发生变化。当前等待补证的具体问题已集中在[能力矩阵](evidence/capability-matrix.md)，不需要重新开启已经有明确证据的局部实现。

