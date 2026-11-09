# 既有成果与新知识页的接续关系

[知识体系首页](../README.md) · [固定版本](../evidence/versions.md) · [能力与证据矩阵](../evidence/capability-matrix.md) · [编辑规则](editing-guide.md)

本知识体系增补独立概念页，供私有产品仓内讨论与审稿。公开 MGRS 仓已有的总览、七篇导读、规范、研究、决定和归档继续保留。本页记录二者的对应关系，以及增加导航所需的最小文字改动。候选README的两份完整本地覆盖文件已另附，其他补丁仍为建议；本页及本地文件均未据此修改远端。

核查时间为2026-11-09 21:30 UTC。GitHub时间统一按UTC记录；PR17实施记录使用北京时间11月10日，二者不冲突。

## 1. 先认清四个版本

| 阅读对象 | 固定版本和状态 | 适用范围 |
|---|---|---|
| 公开 MGRS 文档 | `d51d7933269c56f94957337b4e02aea3611caaa8`，main，public | 11月9日03:28 UTC的七导读、十二部分总览与来源基线 |
| 私有产品仓 main | `98a9891f5f13b29a059440ec1187698775dd95d2` | 11月6日23:43 UTC的主线；有后补的仓库分工说明，产品代码不代表最新候选 |
| PR12产品候选 | `1dd86db66894ecabcd518be1e5cb1aac8d9fc462`，Open / Draft | 已合入PR15执行网关的release候选，尚未合入main |
| PR17后续实现 | `2ef4555d3e28c4c5de454eb3ace7b71c02bec880`，Open、非Draft、未合并 | 基于PR12 head，补记忆选择、P6接线、依赖结果消费及Persona观测 |

版本依据：[MGRS最新文档提交](https://github.com/mor765504-gif/MGRS/commit/d51d7933269c56f94957337b4e02aea3611caaa8)、[产品main提交](https://github.com/mor765504-gif/Mimi-Superagent/commit/98a9891f5f13b29a059440ec1187698775dd95d2)、[PR12](https://github.com/mor765504-gif/Mimi-Superagent/pull/12)、[PR17](https://github.com/mor765504-gif/Mimi-Superagent/pull/17)。当前两个仓库的元数据均为 `has_pages=false`、`homepage=null`，本知识包不声称已经部署网站。

main与PR12 head的共同祖先是 `dd9ae5c0720f8db78ac953ac99a770295de844d6`。固定比较返回 `diverged`，PR12候选 ahead 115、behind 2。main独有的两个提交为 `c42e23a7...` 和 `98a9891f...`，更新README、AGENTS与REPOSITORY-MODEL的仓库角色说明。RC的根README和AGENTS仍是另一版本，也没有main新增的REPOSITORY-MODEL。新页的证据应分别标注这些ref，不借导航编辑合并整份README或仓库规则。[固定比较](https://github.com/mor765504-gif/Mimi-Superagent/compare/98a9891f5f13b29a059440ec1187698775dd95d2...1dd86db66894ecabcd518be1e5cb1aac8d9fc462)

PR17以 `release/mimi-rc-20261105@1dd86db6` 为base，既不以当前main为base，也没有包含尚未合并的MGRS设计PR14。独立MGRS仓从PR14固定原稿继续维护，公开文档版本与产品PR编号分别记录。

## 2. 十一概念逐项从哪里接续

| 新页面 | 对应的既有内容 | 保留旧文件的职责；新页增加什么 |
|---|---|---|
| [Persona](../concepts/persona.md) | [总览第4节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-4)、[003](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/003-context-and-memory.md)、[研究第6节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/RESEARCH.md#research-6)、[规范第9章](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md#mgrs-9) | 保留人格与记忆的关系及既有规范；独立解释身份连续性、装配、更新与压缩中的取舍，再标注PR17的compiled观测。 |
| [Memory](../concepts/memory.md) | [总览第4节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-4)、[003](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/003-context-and-memory.md)、[研究第3节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/RESEARCH.md#research-3) | 保留Core权威、只读投影与首版预算；展开事实形成、使用和撤回，区分PR12投影与PR17本轮选择。 |
| [Harness](../concepts/harness.md) | [总览第3节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-3)、[002](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/002-architecture.md) | 保留整套系统图；解释模型进入真实环境所需的宿主职责、复用内核及生命周期取舍。 |
| [MCP](../concepts/mcp.md) | [总览第5节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-5)、[规范第7章](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md#mgrs-7)、[候选MCP生命周期记录](https://github.com/mor765504-gif/Mimi-Superagent/blob/1dd86db66894ecabcd518be1e5cb1aac8d9fc462/docs/plans/2026-11-04-mcp-lifecycle/VALIDATION.md) | 保留工具治理与实测记录；解释连接协议、发现、调用、生命周期与授权为何必须区分。 |
| [Skill](../concepts/skill.md) | [总览第5节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-5)、[003](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/003-context-and-memory.md)、[研究第7节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/RESEARCH.md#research-7)、[规范第8章](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md#mgrs-8) | 保留原生方法复用与P6历史成果；独立说明发现、读取、执行、发布和撤回，新增PR17有界宿主接线。 |
| [上下文治理](../concepts/context-governance.md) | [总览第4节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-4)、[003](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/003-context-and-memory.md)、[研究第3至5节入口](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/RESEARCH.md#research-3)、[规范第4章](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md#mgrs-4) | 保留不同来源共同进入请求的解释；展开预算、必需输入、选择/省略与压缩，不把拟议ContextEnvelope写成已发布API。 |
| [多Agent协作](../concepts/multi-agent.md) | [总览第6节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-6)、[004](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/004-execution-and-evidence.md)、[规范第5章](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md#mgrs-5) | 保留虚构教学示例和四层交接；独立讨论分工条件、成本及PR17依赖正文消费。示例继续标为示例。 |
| [MGRS](../concepts/mgrs.md) | [公开首页](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/README.md)、[000](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/000-philosophy.md)、[完整规范](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md)、[005](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/005-review-and-conformance.md) | 保留全部16章、14不变量与0.1设计候选状态；新页给出治理对象、动机和阅读入口，不新造一份规范。 |
| [统一执行网关](../concepts/execution-gateway.md) | [总览第5节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-5)、[002](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/002-architecture.md)、[固定运行时来源](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/sources/2026-11-09-system-baseline.md#source-runtime) | 保留已合并PR15的候选证据；独立说明Hermes/process任务端口、AGY推理端口与回执的边界，追加PR17后续限制。 |
| [GenUI](../concepts/genui.md) | [总览产品哲学](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-1)、[总览架构](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-3)、[前端功能清单](https://github.com/mor765504-gif/Mimi-Superagent/blob/1dd86db66894ecabcd518be1e5cb1aac8d9fc462/docs/guide/FRONTEND-INVENTORY.md)、[规范第12章](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md#mgrs-12) | 现有公开说明较简；新页解释生成式呈现、注册组件和事实状态的关系，保留原前端清单的清点职责。 |
| [零访问与机密推理](../concepts/confidential-inference.md) | [总览第7节](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md#overview-7)、[005](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/005-review-and-conformance.md)、[隐私来源](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/sources/2026-11-09-system-baseline.md#source-privacy) | 保留三条部署路径及未验收状态；独立说明威胁模型、证明、密钥释放和可验证边界，不从私有部署推导零访问。 |

## 3. 其他既有文件继续负责什么

| 既有文件 | 新知识包中的接续入口 | 维护关系 |
|---|---|---|
| [MGRS docs/MIMI-OVERVIEW.md](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/MIMI-OVERVIEW.md) | [产品哲学](../product-philosophy.md)、[知识首页](../README.md) | 保留十二部分的系统叙述；新页提供单概念阅读深度。 |
| [MGRS docs/README.md](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/README.md) | [知识首页](../README.md) | 原目录继续组织协议导读；新目录组织十一概念。 |
| [MGRS docs/001-domain-model.md](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/001-domain-model.md) | [MGRS](../concepts/mgrs.md)、[上下文治理](../concepts/context-governance.md)、[多Agent](../concepts/multi-agent.md) | 继续维护协议术语及ID关系，概念页引用，不各自重定义。 |
| [MGRS docs/006-search-strategy.md](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/006-search-strategy.md) | [Skill](../concepts/skill.md)、[上下文治理](../concepts/context-governance.md)、[Harness](../concepts/harness.md) | 独立保留秘秘自研搜索策略。当前以pre_llm_call插件注入，不能因为“方法层”相近就写成Skill loader加载的普通Skill。 |
| [RESEARCH](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/RESEARCH.md)、[PROVENANCE](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/PROVENANCE.md)、[11月9日来源基线](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/sources/2026-11-09-system-baseline.md) | [来源索引](../evidence/sources.md)、[固定版本](../evidence/versions.md) | 保留原访问范围与历史结论，新版本另加证据，不覆盖历史记录。 |
| [DECISIONS](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/DECISIONS.md)、[OPEN-QUESTIONS](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/OPEN-QUESTIONS.md) | [编辑规则](editing-guide.md)、各概念的取舍与未决部分 | 已决定方向和未决边界分别保留；解释性编辑不自动作出新决定。 |
| [archive](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/archive/README.md)、[source-manifest.json](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/source-manifest.json) | 本页及[来源索引](../evidence/sources.md) | 保留逐字原稿和校验值，不把新稿写回archive。 |
| [Mimi main README](https://github.com/mor765504-gif/Mimi-Superagent/blob/98a9891f5f13b29a059440ec1187698775dd95d2/README.md)、[仓库分工](https://github.com/mor765504-gif/Mimi-Superagent/blob/98a9891f5f13b29a059440ec1187698775dd95d2/REPOSITORY-MODEL.md) | [知识首页](../README.md) | 保留开发/发布仓分工；知识页属于可审阅文档，不据此迁移源码或改变可见性。 |
| [RC README](https://github.com/mor765504-gif/Mimi-Superagent/blob/1dd86db66894ecabcd518be1e5cb1aac8d9fc462/README.md)、[中文README](https://github.com/mor765504-gif/Mimi-Superagent/blob/1dd86db66894ecabcd518be1e5cb1aac8d9fc462/README.zh-CN.md)、[中文指南](https://github.com/mor765504-gif/Mimi-Superagent/blob/1dd86db66894ecabcd518be1e5cb1aac8d9fc462/docs/guide/OVERVIEW.zh-CN.md) | [知识首页](../README.md) | 保留候选安装和工作区使用入口，追加短链接即可。 |
| [MIMI-PREVIEW.html](https://github.com/mor765504-gif/Mimi-Superagent/blob/1dd86db66894ecabcd518be1e5cb1aac8d9fc462/docs/guide/MIMI-PREVIEW.html) | [GenUI](../concepts/genui.md)中的历史材料定位 | 原静态预览保持原样；不将它表述为新的线上站点或当前端到端验收。 |
| [INTEGRATION-PLAN](https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/docs/guide/INTEGRATION-PLAN.md)、[NEXT](https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/docs/program/NEXT.md) | [能力与证据矩阵](../evidence/capability-matrix.md) | 既有验收入口继续记录工程状态；知识页引用状态，不新增另一套产品验收账本。 |

## 4. 公开11月9日基线之后需要补充什么

公开工程基线固定在PR12的 `1dd86db6`。以下新信息来自[PR17元数据](https://github.com/mor765504-gif/Mimi-Superagent/pull/17)、[31项改动](https://github.com/mor765504-gif/Mimi-Superagent/pull/17/files)及[固定实施记录](https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/docs/plans/2026-11-10-context-governance-wiring.md)。它们应注明“PR17未合并补充”，不能改写成main或已发布产品的能力。

| 主题 | 旧记录需要保留的范围 | PR17增加的信息 | 仍然不能据此声称 |
|---|---|---|---|
| Memory | 1dd86db6按read_scopes和subject_key次序投影，没有本轮query排序 | 当前查询参与授权scope间的确定性词法相关性、重要性与稳定ID排序，2000字符内保留来源/版本和省略元数据 | 已证明语义召回质量提升、长期记忆整体完成 |
| Skill | P6治理和历史发布/消费已有成果，当前整合宿主装配尚需核查 | ProductRuntime接同一Core的P6工厂；default和ai-daily预建native views；读取时检查当前head、授权、路径与字节 | 所有Profile均启用、任意自动学习直接发布、真实生产配置已就绪 |
| 多Agent与Context | Durable/Routed/Consumed/Accepted为协议区分；旧结果持久不等于下游消费 | 复用inbox/journal/InputAdapter，将上游结果变成必需输入；检查最终请求包含与对应响应 | 自动证明结论正确或Accepted；完整ResultCapsule API已发布 |
| 执行网关 | Hermes/process是任务后端，AGY infer_once独立；PR15已合入RC | process无法确认必需输入消费时在资源预留前WAIT_CAPABILITY；独立process和process到native交接仍保留 | process已支持所有带依赖输入的任务、所有供应商CLI已验收 |
| Persona | 既有bundle、编译与压缩侧状态存在 | 报告实际加载字节SHA、revision、profile、session，证据标记compiled；新会话识别更新/回滚；未结束压缩轮保留原bundle/workspace | 模型实际按人格工作、十年连续性效果、全面行为评价已完成 |
| Harness与安装 | PR12的装配与有限安装清单 | 将新增selector和Skill插件纳入有限安装清单，补源码目录之外的导入检查 | RC5完成、生产部署或实体Mac整体验收完成 |
| 验证范围 | 公开基线保留当时的PR15/候选CI及历史记录 | PR17记录新的Context检查、execution矩阵和paired-source checks；应在版本页逐个链接实际run | 将重叠测试数相加为完整验收，或把一次重跑通过解释为原失败根因已修复 |

PR17正文和实施记录报告的测试数字属于该PR的具名证据；本维护页没有重新运行它们。其最终Paired source首次尝试曾在MCP meetings子进程失败，同SHA重跑成功；原失败根因仍未确定。更新知识页时同时保留这一限制，具体证据以[能力矩阵](../evidence/capability-matrix.md)为准。

## 5. 私有仓的最小导航补丁建议

只在对应分支已经加入 `docs/knowledge/README.md` 后应用。以下各段用固定原文生成，目标分支更新后应先核对上下文；main与RC版本二选一，不把两组混合套用。

### 5.1 main@98a9891f 的 README

```diff
--- a/README.md
+++ b/README.md
@@ -16,6 +16,7 @@
 
 ## 当前资料入口
 
+- [秘秘知识体系](docs/knowledge/README.md)：十一概念的设计背景、运行关系、取舍与版本证据。
 - [产品与技术总览](docs/guide/OVERVIEW.en.md) / [中文总览](docs/guide/OVERVIEW.zh-CN.md)。
 - [已有功能清单](docs/guide/FRONTEND-INVENTORY.md)、[界面与动效清单](docs/guide/FRONTEND-MOTION-INVENTORY.md)。
 - [安装与运维](docs/OPERATIONS.md) / [中文运维](docs/OPERATIONS.zh-CN.md)。
```

main的中文README仍保留早期产品介绍，可单独在“认识秘秘”下加入口：

```diff
--- a/README.zh-CN.md
+++ b/README.zh-CN.md
@@ -6,6 +6,8 @@
 
 ## 认识秘秘
 
+[秘秘知识体系](docs/knowledge/README.md)：按概念了解设计背景、运行关系与版本证据。
+
 [原生前端进展与实测](docs/guide/NATIVE-FRONTEND-PROGRESS.md) · [功能清单](docs/guide/FRONTEND-INVENTORY.md) · [动效与布局清单](docs/guide/FRONTEND-MOTION-INVENTORY.md)
 
 [图文功能与技术总览](docs/guide/OVERVIEW.zh-CN.md) · [English overview](docs/guide/OVERVIEW.en.md) · [完整集成路线](docs/guide/INTEGRATION-PLAN.md)
```

### 5.2 PR12@1dd86db6及PR17继承的候选README

本次交付包根目录的 `README.md` 与 `README.zh-CN.md` 已包含以下最小改动。生成前重新读取release分支，ref仍为 `1dd86db66894ecabcd518be1e5cb1aac8d9fc462`，两文件blob分别为 `963f9c03d979f5ecd7d0408091bb1316db7f5e8a`、`34cca21acd2d54a3e9a6b04d63b8aa4c3617a578`。仅新增入口句与其分隔空行，其余内容保持原字节。

```diff
--- a/README.md
+++ b/README.md
@@ -2,6 +2,8 @@
 
 **English** · [简体中文](README.zh-CN.md)
 
+[中文产品知识体系（团队审稿）](docs/knowledge/README.md)：截至 2026-11-10（北京时间）的设计与证据说明，包含 PR #17 未合并补充。
+
 > Current candidate, not a finished release: see [scoped checks and known limitations](docs/PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制). Final combined source and the sanitized Mac package are not frozen or accepted. No download or release hash is available yet.
 
 ![Mimi](frontend/web/assets/mimi/default.png)
```

```diff
--- a/README.zh-CN.md
+++ b/README.zh-CN.md
@@ -2,6 +2,8 @@
 
 [English](README.md) · **简体中文**
 
+[中文产品知识体系（团队审稿）](docs/knowledge/README.md)：截至 2026-11-10（北京时间）的设计与证据说明，包含 PR #17 未合并补充。
+
 > 当前是候选而非完成发布：[已验证范围与已知限制](docs/PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制)。最终组合源码和脱敏 Mac 包尚未冻结及验收，也尚无下载地址或发布哈希。
 
 ![秘秘](frontend/web/assets/mimi/default.png)
```

### 5.3 候选中文工作区指南

```diff
--- a/docs/guide/OVERVIEW.zh-CN.md
+++ b/docs/guide/OVERVIEW.zh-CN.md
@@ -2,6 +2,8 @@
 
 > 当前为候选：[已验证范围和已知限制](../PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制)。最终组合源码及 Mac 包尚未冻结或验收；先前结果仅适用于实际测试过的版本和流程。
 
+[秘秘知识体系](../knowledge/README.md)进一步解释系统概念、设计取舍与各版本的证据范围。
+
 ![秘秘](../../frontend/web/assets/mimi/default.png)
 
 先[安装、配置并打开秘秘](../OPERATIONS.zh-CN.md#macos-秘秘准备版)。秘秘自己启动固定的 Hermes 内核和 Core，在 Mac 应用中打开同一工作区。首次使用时配置服务商和已有工作目录，应用自动完成本地登录，无须另行运行 Hermes 服务。
```

main同路径的文件标题是“功能与技术总览”，内容和候选不同。若先接入main，可在其标题后的空行加入同一入口句；先保留原2026-11-04日期和历史能力范围，不把候选指南全文覆盖进去。

## 6. 公开仓未来的导航建议

以下三段只适用于将来另行形成公开可读版本、并按 `docs/knowledge/` 路径放入MGRS仓的情形。当前审稿包留在私有产品仓，因此这些链接目标尚未在公开仓存在，现阶段不应用这些补丁。

### 6.1 MGRS公开首页

```diff
--- a/README.md
+++ b/README.md
@@ -6,6 +6,8 @@
 
 [产品与系统总览](docs/MIMI-OVERVIEW.md) · [设计理念](docs/000-philosophy.md) · [架构关系](docs/002-architecture.md) · [自研搜索策略](docs/006-search-strategy.md) · [完整规范](MGRS.md)
 
+[十一概念知识体系](docs/knowledge/README.md)按概念展开背景、机制、取舍与版本依据。
+
 **协议版本：0.1，设计候选。** 本仓库公开保存规范、研究记录和技术讨论材料，首先服务于秘秘内部，并允许外部开发者参与讨论与审查。实现和验证的范围见[当前状态与证据](docs/005-review-and-conformance.md)，许可说明见 [NOTICE.md](NOTICE.md)。
 
 ## 产品、实现与协议
```

### 6.2 MGRS十二部分总览

```diff
--- a/docs/MIMI-OVERVIEW.md
+++ b/docs/MIMI-OVERVIEW.md
@@ -2,6 +2,8 @@
 
 [首页](../README.md) · [文档导航](README.md) · [MGRS 规范](../MGRS.md) · [自研搜索策略](006-search-strategy.md)
 
+[十一概念知识体系](knowledge/README.md)提供独立阅读入口，本总览继续保留完整系统叙述。
+
 **更新日期：2026-11-09，北京时间。** 本文整理项目所有者确认的产品方向、现有系统分工和 MGRS 0.1 的治理主张。工程状态以本次固定源码与 GitHub 记录为依据；设计目标、拟议合同和需要继续验证的能力在对应位置说明。
 
 ## 三个相互关联的对象
```

### 6.3 MGRS文档导航

```diff
--- a/docs/README.md
+++ b/docs/README.md
@@ -10,6 +10,10 @@
 
 总览中的当前状态以[2026-11-09 工程与来源基线](sources/2026-11-09-system-baseline.md)为依据；原研究记录继续保留历史版本。
 
+## 按概念深入阅读
+
+[十一概念知识体系](knowledge/README.md)按 Persona、Memory、Harness、MCP、Skill、上下文治理、多 Agent、MGRS、执行网关、GenUI 与机密推理分别展开。
+
 ## 按顺序了解 MGRS
 
 | 顺序 | 文档 | 重点 |
```

公开路径若采用另一布局，先统一目标路径再生成补丁。总览正文、规范条款、归档和旧工程基线均不需要为了增加入口而整体改写。

## 7. 本次核对与以后维护

已在公开MGRS固定版本的完整副本上实际执行 `python3 scripts/verify_archive.py`，结果为2份原始Git blob、16章、14不变量、24个Markdown文件、391个本地链接/锚点通过；30个取回文件的Git blob SHA也全部匹配远端树。这是文档完整性检查，没有运行产品、模型、设备或部署验证。

维护本知识包时，先更新[版本页](../evidence/versions.md)与[能力矩阵](../evidence/capability-matrix.md)，再修订受到影响的概念判断。历史固定版本结论保留原适用范围；新实现使用新来源链接。公开MGRS若以后增加文件，应按其既有[PUBLISH说明](https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/PUBLISH.md)维护发布清单与变更记录，并继续校验归档、链接和锚点。
