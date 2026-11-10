---
title: "Skill：把可复用方法接入可撤回的发布与读取"
reviewed_at: 2026-11-10
document_role: concept
publication: internal-review
---

[返回知识目录](../README.md) · [能力与证据矩阵](../evidence/capability-matrix.md)

# Skill：把可复用方法接入可撤回的发布与读取

用户希望秘秘重复处理一类工作时，不必每次重新描述全部方法。例如，一份材料该怎样提取证据、哪些情况需要停止、怎样组织输出，都可以形成可复用的指引。Skill承载这类方法。它与[记忆](memory.md)保存的事实不同，也与[MCP](mcp.md)提供的实际操作不同：一份Skill可以指导模型怎样使用工具，但文字本身不会授予工具权限。[1] [2]

秘秘沿用Hermes原生的技能发现和读取能力，并为受管技能增加发布、来源、版本与撤回合同。公开决定D08支持这种复用；当前P6实现则回答更具体的问题：一份由已有学习记录产生的指引，怎样在经过验证和批准后进入模型，来源撤回时又怎样停止继续使用。这里对设计收益的说明来自代码关系，不补造作者当时的个人动机或研发经过。[1] [3]

## 为什么“目录里有文件”还不够

普通技能文件可以被发现，并不等于它已经完成秘秘受管发布流程。来源可能变更，批准可能针对旧字节，某个同名文件可能遮蔽真正的发布版本，读取期间也可能发生撤回。若只检查文件是否存在，模型实际看到的文本就可能与Core批准的版本不同。[3] [4]

因此，当前受管Skill围绕“已批准的哪个版本、来自哪些仍有效的记录、在哪个profile可见、实际读到了哪些字节”建立合同。P6的SkillReleaseService运行在既有Core写入进程内，复用Core Store的连接和锁；不可变版本文件属于发布产物，Core中的head、批准记录与执行回执负责描述它们的状态。这里没有另建一个可独立决定批准状态的技能数据库。[3]

这也保留了[Persona](persona.md)、Skill与上下文的区别。Persona规定持续交互的身份与表达配置，Skill提供特定工作的方法，记忆提供可授权使用的事实。它们都可能进入模型上下文，但更新规则、适用范围和撤回含义不同，不能只因为最终都是文字就共用一个无差别的注入入口。[2] [4]

## 从候选方法到可读版本

现有P6流程包含保存候选、形成发布提案、取得与具体内容绑定的用户确认、执行发布和观察回执。候选使用已有学习记录与当前来源revision，还要求可信场景程序给出触发、跳过和停止的观察证据。模型说“这个技能经过测试”不能替代实际场景观察；普通approve_action也不能单独授权这条专用发布路径。[3] [5]

发布动作先持久化意图，再在事务外执行文件操作，随后保存实际观察到的回执。版本产物包含SKILL.md与对应的manifest、provenance；目标profile通过当前版本视图读取。多profile文件切换不能被当成单次文件系统事务，因此中途结果不明时保留unknown及锁。恢复以读回对账为主，不自动再执行一次不确定的发布。[3]

撤回也遵循明确状态。来源授权撤销会影响后续可见性；对已发布版本执行撤回，沿用原有专门批准与恢复规则，回到仍获批准且来源有效的上一版本，或移除当前版本。历史批准与回执继续保留，不能为了看起来“恢复正常”而删除先前事实。撤回能阻止后续读取，却无法从已经发送给模型的旧消息里收回文字，也不能撤销此前工具造成的效果。[2] [3]

## PR17新增了什么产品接线

P6发布机制早于PR17存在。PR17把已有release_factory挂入ProductRuntime创建的同一个CoreServer，并在原生配置缓存之前准备default和ai-daily两个profile的视图。SkillRuntime.bind还检查服务所用Store就是产品Core的Store，避免安装了第二份发布权威却误称接线成功。[4] [6]

启用依赖真实私有skills-release.json，要求现有源生产者的操作系统身份、允许使用的工具和可信场景程序。源生产者必须是区别于发布者的非特权身份，不能让负责提交学习来源的一方同时任意替换发布路径。缺少配置时，运行时明确报告disabled；配置存在但不合法时拒绝启动，不用fixture或占位程序伪装为已配置。[4] [5]

这个限制体现的是发布边界。它不意味着普通用户需要理解所有内部身份字段，也不意味着每次读取都要增加一道确认。用户可读的技能名称、版本和发布目标应由既有流程呈现；发布批准仍使用原有合同。日常读取只检查当前状态，不能把新增接线解释为自动发布、自动获得工具权利或增加无限审批层。[2] [4]

## 模型实际读取时检查什么

模型侧插件只覆盖skills_list和skill_view，并要求显式的工具覆盖配置。ManagedSkillReader在读取前后查询Core状态，核对profile、当前head和来源授权；再检查Hermes实际选中的路径、技能名、文档正文以及manifest和provenance的哈希。批准了A版本但原生加载器选中了另一个同名文件时，会拒绝返回，而不是只凭名字认定正确。[2] [4]

所有P6已知名称都会被保留，包括尚未发布或已经撤回的名称。同名原生副本、插件别名和引用文件不能成为另一条绕过批准的读取路径。当前P6只批准SKILL.md正文，因此受管技能的reference正文不开放读取。这个边界与“普通技能也不能有引用文件”不同：不属于P6受管范围的原生技能继续保留原有读取行为。[2] [4]

内部检查也避免制造新的副作用。为了确认路径而探测技能时，不应触发凭据设置、预处理或“模型已阅读”的标记；只有最终获准并真正返回的目标才能计入相应读取记录。普通技能获准读取后，仍保留固定Hermes版本的准备、预处理、去重和使用统计语义。这使治理适配主要约束受管发布，不顺便改写全部原生技能的工作方式。[2] [4]

## 一次受管Skill使用的例子

设想一个“材料证据摘要”技能已经走完既有批准流程，准备在default profile使用。这只是说明性例子，不是本次执行结果。模型先通过目录发现技能；目录返回前，适配器确认该名字的当前版本和来源仍有效。模型随后请求正文，适配器对照Core批准记录与实际文件字节，核对读前、读后状态没有变化，再把文本交给模型。[4]

如果来源在两次检查之间撤回，或当前版本发生切换，旧文本会被丢弃；如果同名副本遮蔽了批准文件，也不会返回副本。模型拿到技能后仍须通过MCP或[执行网关](execution-gateway.md)完成具体操作，当前调用权限照常检查。技能要求“读取某资料”并不能让模型取得尚未授权的资料。[2] [4]

再假设该技能产生的结果将交给另一个Agent。Skill已经读取，只能证明某段方法文本被允许进入上下文；下游是否消费了上游结果，仍要看[多Agent](multi-agent.md)的输入与请求证据。批准方法、实际读取、正确执行和任务成功分别需要证据，不能由一个“Skill可用”状态全部代替。[2] [7]

## 工程收益与适用边界

与把所有方法长期塞进固定系统提示相比，技能发现与按需读取可以将方法限定到具体任务。秘秘当前继续利用Hermes原有机制，并未宣称已经完成所有技能的全面三级披露。受管Skill的引用内容尚未获批，恰好说明目录、主文档和附件的授权边界需要分别处理，不能仅以“分层加载”这个名称代替实现。[2] [7]

更严格的版本和来源核验会增加读取逻辑，也会在发布结果未知或来源失效时减少可用技能。这是选择可解释状态的代价。系统保留unknown、disabled或拒绝结果，使维护者能够针对配置、来源、产物或权限排查，而不是让模型在不明版本上继续执行。[3] [4]

当前写保护约束已经接入的skill_manage名称与路径，并不构成同UID任意终端程序的操作系统沙箱。测试中的触发、跳过和停止场景也不能保证任意模型、任意任务都会遵循技能，更不能直接证明技能提高了语义质量。是否有效，需要另设任务样本和结果评估；P6首先使发布和消费过程可追溯。[2] [5]

## 已有证据与当前状态

PR17仍未合并，head为2ef4555d3e28c4c5de454eb3ace7b71c02bec880，base为已合入release的1dd86db66894ecabcd518be1e5cb1aac8d9fc462。新增接线因此应标为候选实现。本文没有把P6历史服务、这次产品接线和生产启用写成同一个完成状态。[7] [10]

本次独立读取Context工作流日志，确认临时合并对象99a1929ba06ffa88faa4acd13d9aca66ed4d2502上的18个测试文件共256 passed、85 subtests passed。测试直接使用固定Hermes的PluginContext、registry与hooks，并包含真实HermesDiscovery子进程的发布/撤回读回；场景与确认仍是明确fixture，没有调用真实模型。[8] [9]

这些证据支持固定接口与受控发布消费边界。它们不证明用户生产环境已经提供真实配置、不证明全部技能效果已经评估，也不关闭RC5、物理Mac或整体产品验收。当前能够对团队承诺的，是已有P6机制被明确接入候选产品，并有对应源码及受控回归；启用与效果验收仍按实际宿主条件记录。[7] [8]

## 证据与适用范围

| 来源 | 适用范围 |
|---|---|
| [1] DECISIONS D08 | 复用Hermes技能能力的设计方向 |
| [2] mimi_skills README | 受管读取、普通技能兼容和撤回边界 |
| [3] P6服务与合同 | 发布、批准、unknown及恢复的既有机制 |
| [4] mimi_skill_features.py | PR17运行时配置和模型侧读取检查 |
| [5] skills_release/runtime.py | 学习记录、可信确认和场景程序端口 |
| [6] ProductRuntime | 将release_factory挂到同一个Core |
| [7] 实施记录、[10] PR17 | 候选范围、配置条件和未完成事项 |
| [8] Context实际日志 | 固定临时合并对象上的既有回归 |
| [9] 原生Skill测试 | 真实原生接口与fixture边界 |

[1]: https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/DECISIONS.md
[2]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_skills/README.md
[3]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/core/assisthub_core/skills_release/service.py
[4]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/mimi_cli/mimi_skill_features.py
[5]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/core/assisthub_core/skills_release/runtime.py
[6]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/mimi_cli/mimi_product_runtime.py
[7]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/docs/plans/2026-11-10-context-governance-wiring.md
[8]: https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544415/job/129384191784
[9]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/tests/test_mimi_skills_native.py


[10]: https://github.com/mor765504-gif/Mimi-Superagent/pull/17
