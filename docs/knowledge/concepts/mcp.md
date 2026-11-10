---
title: "MCP：工具连接怎样进入秘秘的权限与生命周期"
reviewed_at: 2026-11-10
document_role: concept
publication: internal-review
---

[返回知识目录](../README.md) · [能力与证据矩阵](../evidence/capability-matrix.md)

# MCP：工具连接怎样进入秘秘的权限与生命周期

当秘秘需要查询任务、读取资料或使用外部服务时，模型必须把一个意图交给能实际执行的接口。MCP在当前产品里承担工具发现和调用的连接角色。真正影响用户的，是连接是否指向正确账号、当前会话是否有权调用、切换身份后旧请求是否失效，以及返回内容能否回到原工作。只证明工具可被列出，还没有回答这些问题。[1] [2]

秘秘的设计记录确认复用Hermes已有的MCP能力。项目新增的工作主要发生在宿主接线、当前调用授权、连接归属与界面生命周期上。MCP和[Skill](skill.md)由此形成清晰分工：工具连接提供可调用操作，Skill提供任务方法；[Harness](harness.md)把两者放进具体运行环境，[MGRS](mgrs.md)规定其权限与效果必须如何被解释和核对。[3]

## 当前产品到底接上了什么

ProductRuntime先创建自己的CoreServer与InvocationHost，再把assisthub-core配置为一个受管MCP子进程。这个子进程通过本地socket代理到当前Core，携带宿主签发的私有绑定引用；引用不会作为浏览器输入、模型提示或普通业务参数传入。Hermes负责发现原生工具，而被发现的Core工具最终仍回到既有Core服务和业务存储。[1]

因此，“MCP服务”不能与“新的业务事实仓库”画等号。当前Core MCP入口暴露已有查询与命令，实际写入经过Core的受控writer。外部MCP连接也需要可信连接拥有者提供当前身份，而不是仅凭启动配置里写了哪个账号就承认连接已经属于该账号。InvocationHost保留明确的子进程关闭与绑定撤销路径，连接的建立、使用和退役属于同一宿主责任。[2] [4]

这种做法将两件容易混在一起的事情分开：一种是模型能否看到某项工具，另一种是这次调用是否仍被授权。减少可见工具可以改善选择负担，但不能代替调用边界。即使模型记住了工具名、构造出参数，或某个页面仍然显示按钮，实际调用也要经过当前权限检查。[2] [5]

## 权限来自当前绑定，不来自名称

当前HostIdentity包含principal、profile、account、task_scope和generation。宿主注册绑定时提供当前身份读取器与操作许可判断；调用时检查绑定是否有效、是否过期、当前身份是否仍相同，以及精确的domain/operation是否被允许。generation使一次身份退出后再进入同名账号也能与旧会话区分，避免仅比较名字就接受旧引用。[5]

工具的显示名与授权名也有区别。Hermes生成的mcp__名称用于发现和呈现；秘秘不从这种字符串反推身份或权限，而由可信宿主明确登记原始server/tool pair到capability的映射。一个名称相似的新工具不能借旧映射获得权限。对于Core读写，Core还会重新检查原始能力，写入经过已有writer与记忆fence。[4] [5]

原生适配器把检查放在多个时间点：进入调用、取得连接证明、实际RPC前、结果返回后，都重新确认绑定或连接当前性。原因是工具调用会等待网络或子进程，在等待期间可能切换账号、撤销权限或替换连接。第一次检查只能证明进入时的状态，不能覆盖整个等待窗口。[4]

返回后的检查也有明确限度。它能拒绝把已经失去授权的结果继续交给当前调用者，但不会自动撤销外部服务已发生的副作用。涉及外发或其他非幂等操作，还需要业务层的审批、请求身份和回执对账。MCP连接层与业务效果层分别承担责任，才能准确解释“请求被拒绝”“请求发出但结果未知”和“效果已被确认”。[4] [6]

## 一个任务查询的说明性过程

假设用户请求“列出我今天待处理的事项”。这是依据实现重建的例子，并非本次新增实测。模型在当前profile选择Core的任务查询工具。原生handler先通过宿主登记的原始工具映射找到能力，确认当前调用绑定；再核对实际MCP连接确属这份绑定，而不是仅依据预期配置继续发送。Core收到查询后，解析受控引用、检查权限并调用原有任务接口。[1] [4] [5]

如果查询过程中用户切换了身份，旧绑定的当前性会失效，旧请求不能自动升级为新身份的请求。若需要重新执行，应通过新会话明确建立新的调用关系。若页面只是关闭了某个专业视图，情况又不同：释放视图和监听器不天然等于取消全局任务或聊天。任务是否继续由实际宿主状态决定，不能由一个组件卸载事件顺便改写。[6]

如果工作涉及写入，例如把确认后的事项记录到Core，则还要经过Core命令端口和业务约束。某个工具成功返回一段文字，不足以替代实际写入回执；如果结果丢失，应先按业务键回读。这里的要求也适用于通过[统一执行网关](execution-gateway.md)完成的工作：不同执行路径必须接上已有权限和回执，不能因为换了传输方式就丢掉原合同。[5] [6]

## 发现、界面加载和执行是三层工作

当前MCP相关改造还包含首页与专业模块的生命周期治理。历史验收记录把普通首页启动的浏览器模块收敛到必要入口，财务作为首个专业域按需加载，并在退出时释放视图、watch、viewer等资源。该记录同时明确，多数旧模块首次加载后仍保留，不能泛化为所有模块都已独立卸载。[6]

这些界面工作与工具调用授权相互配合，却不是同一个机制。一个页面尚未加载，只说明没有启动该展示模块；工具是否可以使用，仍由宿主权限决定。一个页面可见，也不允许它以浏览器字段自行声明profile或账号。将这三层区分开，团队才能分别优化首屏成本、模型可见目录和实际执行边界。[1] [5] [6]

| 问题 | 当前主要依据 | 不能替代什么 |
|---|---|---|
| 模型知道有哪些工具 | Hermes发现结果与宿主允许的目录 | 当前调用授权 |
| 用户何时加载专业界面 | 前端模块与资源生命周期 | 后端权限和业务状态 |
| 操作是否能真正执行 | 当前身份、连接证明、精确能力及Core检查 | 外部效果的最终回执 |
| 操作是否已完成 | 业务持久记录、执行观察与回读 | 模型对结果的口头描述 |

全面工具按需检索仍属于后续范围。当前有目录过滤和模块按需加载的事实，不足以证明已经实现一套面向所有工具的语义检索或动态最小目录。对外说明应使用已实现的具体词语，而不把不同层次的优化合并成一个完成状态。[7]

## 与其他技术做法的关系和取舍

直接在产品中调用一个固定API，可以减少协议适配层；通过MCP接入，则可以复用现有发现与调用机制。当前秘秘选择复用Hermes MCP，并在宿主上补齐身份和生命周期，而没有为每个工具重新实现一套模型循环。这里是技术路径的比较，不构成对其他产品内部实现的判断。[1] [3]

这个选择的成本是适配必须跟随固定内核接口。native_mcp_authority.py在受审的Hermes handler上应用补丁，并核对来源摘要；如果上游实现变化，不能继续假定旧补丁仍在正确位置。明确pin、来源校验与安装后导入检查有助于避免“测试用的是新代码，运行加载的是旧缓存”这类版本错位。[4]

另外，绑定引用属于受信本地通道中的能力凭据。当前检查保护的是所接入的调用边界，不能推导同一系统用户下任意程序都被操作系统隔离，也不能证明所有旧业务表已成为多租户行级数据库。后续若扩大到不同租户、远端托管或[机密推理](confidential-inference.md)，需要另外核对相应威胁模型与部署证据。[5] [6]

## 当前证据能支持到哪一步

本文源码基线为Mimi-Superagent@2ef4555d3e28c4c5de454eb3ace7b71c02bec880，属于尚未合并的PR17；现有MCP边界主要继承已合入release的实现。PR12依然是组合Draft，PR17的通过不等于产品main已接收全部运行改造。版本关系见[能力与证据矩阵](../evidence/capability-matrix.md)。[7] [10]

历史VALIDATION记录了临时真实Core/App/MCP/Chrome链路，包括MCP写入、读回与同键重放；外发端是synthetic ACK，真实模型、生产gateway和实际生产重启不在那次范围。本次没有重跑该历史测试，也不把文档中的旧通过数量当作最新候选新增验收。[6]

本次独立读取的PR17 Paired最终job通过了必须执行的MCP阶段和HTTP边界检查，HTTP记录明确production_verified=false。同SHA的首次Paired运行曾在meetings子进程失败，随后重跑通过；安全摘要不足以确定原失败根因。因此团队可以使用“固定候选的受控MCP门禁已通过”这一表述，同时保留该稳定性问题。不能据此承诺所有第三方账号、真实外发和长期运行都已验收。[8] [9]

## 证据与适用范围

| 来源 | 适用范围 |
|---|---|
| [1] ProductRuntime | 受管Core MCP子进程与主产品接线 |
| [2] InvocationHost | 绑定注册、续期、实际连接身份与关闭 |
| [3] DECISIONS D08、D13 | 复用Hermes与产品分层的设计依据 |
| [4] native_mcp_authority.py | 原始工具映射、连接证明和前后检查 |
| [5] HostAuthority | 当前身份、能力、代次与受控writer |
| [6] MCP VALIDATION | 历史隔离旅程和明确未覆盖范围 |
| [7] 实施记录、[10] PR17 | 当前候选边界及后续工具检索范围 |
| [8] Paired成功日志 | 当前候选受控门禁，非生产 |
| [9] Paired原失败日志 | 同SHA首次meetings失败，根因仍未知 |

[1]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/mimi_cli/mimi_product_runtime.py
[2]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/mimi_cli/invocation_bootstrap.py
[3]: https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/DECISIONS.md
[4]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/mimi_cli/native_mcp_authority.py
[5]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/core/assisthub_core/tools/authority.py
[6]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/docs/plans/2026-11-04-mcp-lifecycle/VALIDATION.md
[7]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/docs/plans/2026-11-10-context-governance-wiring.md
[8]: https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544365/job/129385951442
[9]: https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544365/job/129384192401


[10]: https://github.com/mor765504-gif/Mimi-Superagent/pull/17
