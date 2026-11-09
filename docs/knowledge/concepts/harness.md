---
title: "Harness：把模型能力组成可持续运行的秘秘"
reviewed_at: 2026-11-10
document_role: concept
publication: internal-review
---

[返回知识目录](../README.md) · [能力与证据矩阵](../evidence/capability-matrix.md)

# Harness：把模型能力组成可持续运行的秘秘

用户交给秘秘一项工作后，关心的不只是模型能否生成一句回答，还包括工作在哪个会话继续、读了哪些资料、需要的权限是否仍有效、关闭页面后任务是否保留，以及出错以后能否恢复。Harness承担这些运行责任：它组织模型调用所依赖的环境、工具、状态与生命周期，使一次回答能够进入持续使用的工作空间。秘秘的公开设计记录将产品、Mimi Harness与[MGRS](mgrs.md)分开：产品是用户使用的工作空间，Harness是技术宿主，MGRS约束它们之间的权限、交接、事实与效果。[1]

这一分层也解释了为什么不能用“接上一个模型”概括秘秘的架构。模型生成内容；实际加载哪个Persona、从哪里取记忆、能调用哪个MCP工具、任务能否进入执行器、结果怎样进入界面，都需要宿主作出可检查的安排。MGRS不增加一个常驻“超级管理Agent”，Harness也没有必要为每个请求强制插入固定轮数的规划和复核。公开决定D15把自主性保留在方法选择，把约束落在权限和可观察结果。[1]

## 为什么复用Hermes，同时由秘秘拥有宿主

公开决定D08确认复用Hermes的MCP、Skill、心跳与Agent Loop，并用记忆投影、Persona装配和工坊隔离补充协作合同，保留既有Core。这里的设计理由可以从实现分工理解：成熟的模型循环、原生会话与工具接口继续复用，秘秘集中处理自己的产品配置、身份、事实存储、业务入口和恢复关系。这样的组合减少重复维护，但要求每次内核升级重新核对接口和补丁，不能默认任意新版Hermes都兼容。[1] [2]

当前代码固定使用官方Hermes提交c07501ec411b5364e5b12b7258c25a6a4c758545。mimi_harness.py下载对应归档并校验摘要，准备受控的工具副本和私有状态目录。启动时，配置尚未完成就进入秘秘自己的配置页面；配置齐备后启动ProductRuntime。ProductRuntime再创建Core、原生内核、本地MCP代理与前端App。因此，用户面对的是秘秘拥有的运行入口；“还要单独运营一个Hermes服务”不符合这段产品代码的组合方式。实际模型供应商、密钥和工作区仍是必需配置，配置存在也不自动证明运行已就绪。[2] [3]

这种“拥有”指生命周期与产品接线责任，并不表示Hermes被改写成秘秘自研内核。准确的归属是：秘秘提供Harness、Core业务系统与适配；Hermes提供固定版本的模型循环、GatewayRunner、API适配器及原生会话机制。相关补丁只在受审来源上准备，来源漂移会被拒绝。这个边界有助于团队明确升级责任，也避免把上游能力和本项目新增能力混写在功能说明里。[2] [4]

## Core与SessionDB分别保存什么

“只有一个权威来源”应按数据领域理解。当前运行时并不是所有内容共用一个物理数据库。ProductRuntime创建CoreServer，使用私有状态目录中的core.db与blobs；MimiKernel创建Hermes GatewayRunner，并取得其SessionDB。编排插件随后复用该SessionDB的连接和锁保存任务、attempt、输入与执行回执。统一执行网关没有再建立另一套调度数据库。[3] [4] [5]

| 层次 | 当前主要责任 | 阅读结果时应注意什么 |
|---|---|---|
| Core与Core Store | 业务事实、记忆服务、材料授权、动作与Skill发布权威、受控写入 | Core中的一项事实与模型聊天中的一句陈述不同 |
| Hermes原生运行态与SessionDB | 会话、原生消息及运行状态；被现有编排插件复用 | 会话历史不能自动当成业务动作已经发生 |
| 编排Runtime与执行回执 | 任务要求、attempt、依赖输入、执行绑定与观察证据 | 任务被接受、进程退出、结果可用是不同状态 |
| 前端工作空间与GenUI | 展示、交互与经过授权的读回 | 页面上的“完成”应能追溯到实际权威记录 |

这一划分尤其影响恢复。如果页面重新打开，前端应回读已接受任务和权威状态，而不是重新提交原工作；如果执行结果未知，编排层应先观察和对账，而不是仅凭聊天中的完成宣称把任务置为成功。对跨领域动作，Harness连接这些权威接口，但不会通过一个统一标签抹掉证据差异。具体执行语义见[统一执行网关](execution-gateway.md)，状态与依赖见[多Agent协作](multi-agent.md)。[3] [5]

## 一次普通请求怎样进入运行时

下面是依据源码重建的说明性路径，不是本次新跑的用户旅程。用户在工作空间提交一个需要查询现有任务的请求。前端使用已绑定的会话与身份进入秘秘宿主；原生模型循环在对应profile运行。请求所需的[Persona](persona.md)、[记忆](memory.md)和[上下文治理](context-governance.md)由相应适配器提供，不能由浏览器自行声明“我属于另一个账号”来替换。模型选择查询工具后，调用进入[MCP](mcp.md)边界，宿主验证当前权限，Core再读取业务数据。[3] [6]

如果这次工作需要一个独立执行任务，编排层将要求、资源和执行绑定持久化，再选择Hermes原生或明确配置的进程执行器。用户返回工作空间时，进度接口读取同一条任务与回执链。关闭某个专业视图主要影响展示资源的生命周期，并不天然取消已接受的工作。若权限在等待期间失效，后续调用和返回处理须重新检查；入口处检查一次不能代表整段执行持续获得授权。[5] [6]

若回答带有[GenUI](genui.md)，浏览器可以展示模型生成的受限组件，但持久控件状态、原生消息身份与下一轮动作仍由相应Core接口确认。这样，一次操作穿过不同层次时都有明确归属。模型生成的界面、Skill文字或工具名称都不能自行成为授权凭据。[3] [6]

## 组合式宿主带来的工程取舍

由秘秘统一创建和关闭组件，能使配置、实际来源和生命周期更容易对应到同一个候选版本；它也增加了组合层的责任。启动一半失败时，需要释放已经拥有的资源；关闭时，需要分别处理API监听、lineage服务、运行中进程和原生profile句柄。mimi_kernel.py按这些对象分别清理并保留关闭错误，而不是只把一个全局状态改成“已停止”。[4]

另一个取舍是复用与隔离。不同profile可以采用不同配置和上下文视图，但逻辑profile并不自动获得操作系统级安全隔离。当前Core调用边界、私有文件权限和App沙箱分别保护各自的接口，不能据此推导同UID任意程序都受到约束，更不能直接宣称[机密推理](confidential-inference.md)已实现。理解每一层保护什么，才能为后续部署选择合适的运行环境。[2] [6]

固定内核版本提升了可复核性，也使升级成为显式工程工作。记录“产品SHA、Hermes pin、配置模式和验证范围”比只写一个产品版本号更有用：同一源代码可能处于缺少供应商配置、受控fixture或真实用户运行等不同状态；这些差异会直接影响一个功能是否可用。[2] [7]

评审Harness时，需要从用户旅程判断组合是否完整：配置页能否把用户带到真实模型，会话重进能否找回已接受工作，停止能否取得实际退出证据，升级后是否仍加载声明的源码。这些问题分别需要运行记录支持。模块数量、测试总数和架构图可以帮助定位实现，却不能替代同一版本上的连续操作；也不能把单宿主持续运行的产品目标直接写成已经测得的容量或可靠性。

## 当前实现、验证和未完成范围

截至2026-11-10，PR15已合入release/mimi-rc-20261105，候选为1dd86db66894ecabcd518be1e5cb1aac8d9fc462；组合PR12仍为未合并的Draft。PR17的2ef4555d3e28c4c5de454eb3ace7b71c02bec880是在该候选之上的记忆选择、Skill接线、依赖输入与Persona观测改造，仍未合并。本文用该固定SHA说明最新候选中的组件关系，并不把它称为已部署版本。[7] [8] [10]

本次文档工作独立读取了已有CI日志。PR17的Context工作流报告256项测试和85项subtests通过，执行矩阵三个环境各111项通过、5项跳过、4项subtests通过。测试实际checkout的是99a1929ba06ffa88faa4acd13d9aca66ed4d2502，即head与release基线组成的临时合并对象。Paired检查的HTTP结果明确标为EXTERNAL_PROTOCOL_FIXTURES、production_verified=false。[9] [11] [12]

已有验收表另保存了特定旧版本上的真实模型和浏览器旅程，仍有最终组合、物理Mac及发行包范围未关闭。已有真实证据应继续按原版本使用；不能因为新源码通过受控回归，就把所有旧体验自动升级为最新候选的完整现场验收。Harness的源码组合已经可以明确说明，完整产品验收仍需对准确版本、配置与用户旅程逐项确认。[7]

## 证据与适用范围

| 来源 | 适用范围 |
|---|---|
| [1] 公开DECISIONS，D08、D13、D15 | 已归档的产品分层与复用方向，不是实现验收 |
| [2] mimi_harness.py | 固定内核来源、配置入口、启动与关闭职责 |
| [3] mimi_product_runtime.py | 同一产品宿主中的Core、内核、工具、App组合 |
| [4] mimi_kernel.py | Hermes GatewayRunner、SessionDB及生命周期的实际接线 |
| [5] orchestration/gateway.py | 复用SessionDB连接和锁，编排与执行器挂载 |
| [6] authority.py | 当前调用身份和能力授权，不证明OS沙箱 |
| [7] INTEGRATION-PLAN | 保留的真实旅程、验收缺口与历史版本 |
| [8] PR17、[10] PR15 | 合并关系及候选状态 |
| [9] Context、[11] Execution、[12] Paired日志 | 已有受控测试的实际checkout和结果，本次未重新运行 |

[1]: https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/DECISIONS.md
[2]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/mimi_cli/mimi_harness.py
[3]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/mimi_cli/mimi_product_runtime.py
[4]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/mimi_cli/mimi_kernel.py
[5]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/gateway.py
[6]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/core/assisthub_core/tools/authority.py
[7]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/docs/guide/INTEGRATION-PLAN.md
[8]: https://github.com/mor765504-gif/Mimi-Superagent/pull/17
[9]: https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544415/job/129384191784


[10]: https://github.com/mor765504-gif/Mimi-Superagent/pull/15
[11]: https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544156
[12]: https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544365/job/129385951442
