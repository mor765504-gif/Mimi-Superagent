---
title: 多 Agent：让分工、交接和恢复具有可靠依据
reviewed_at: 2026-11-10
document_role: concept
publication: internal-review
---

[知识体系首页](../README.md) · [能力与证据矩阵](../evidence/capability-matrix.md)

# 多 Agent：让分工、交接和恢复具有可靠依据

秘秘的受管多 Agent 协作以任务组织分工：不同执行者取得与任务相称的上下文和能力，产生可追踪结果，后继任务按当前版本使用这些结果。[MGRS](mgrs.md) 负责治理合同，[Harness](harness.md) 和现有编排组件实施合同。多个模型相互发言只是可能的交互形式，不能独自证明权限、交接或完成状态。[S1]

## 问题来源：协作之后还要追问什么

作者已确认，多 Agent 的核心问题转向“如何治理协作”，关注准确性、延迟、成本与可靠性，而不是增加角色数量。规范同时明确不强制模型内部采用固定思考过程，也不为每项小任务设立额外管理 Agent。[S1] [S2]

这个方向在工程中有具体对应。2026-11-07 的研究确认原有系统已经拥有原生委派、持久结果、版本化输入、依赖推进和工坊验收，不能描述成“此前完全没有交接”。研究提出进一步检查结果是否真正进入指定接收者请求。[S3]

PR #17 将这一缺口落到代码：**依赖满足是调度事实，后继模型看到上游结果是输入事实。** 新测试专门构造后继执行者自称“已经读过”，却没有最终请求包含和响应观察证据的情形，要求该结果不能满足任务。这是可定位的设计契机；没有材料支持将其扩写为某次真实用户事故。[S4] [S5]

## 从角色名称走向任务合同

“研究员”“写作者”可以帮助描述分工，但宿主不能由这些称呼推导数据权限或工具权限。受管任务应明确以下内容。[S1]

| 合同部分 | 它解决的问题 |
| :--- | :--- |
| goal、context_refs | 做什么，依据哪些材料和已有上下文 |
| result_rule | 怎样判断产物满足要求，使用哪个实际注册的检查 |
| execution_profile_ref、environment_ref | 哪种执行身份，在什么环境工作 |
| resource_claims | 占用哪些资源，是否可能和其他任务冲突 |
| dependency edges | 依赖哪个上游任务的哪个要求版本，接受有效结果还是已验证结果 |

任务身份和一次执行身份也须分开。task 表示持续目标；requirement revision 表示当前要求；attempt 表示一次尝试；result 和 receipt 表示该次执行产生的结果及证据。换模型、重开界面或收到迟到回执，都不应重新解释这些对象的归属。

这使协作可以跨越上下文压缩和宿主重启。恢复时先找原任务、版本、尝试和未决效果，再决定继续、对账或重试。让新 Agent 阅读一段进度摘要可以辅助理解，摘要本身不能授权重做已经执行过的外部操作。

## 上游结果怎样进入下游请求

PR #17 的局部实现复用已有任务存储、逻辑 Inbox 和原生 InputAdapter，没有另设结果数据库。其关键连接可按以下顺序理解。[S4] [S6]

1. **确认依赖仍有效。** Runtime 检查上游任务要求版本、当前 attempt、result 归属、主体与 scope，以及结果有效性；依赖要求验证时，还须满足 verified。已经停止、失效或错版本的结果不能释放后继任务。
2. **形成来源绑定的必需输入。** 以任务和结果生成稳定的内部消息标识，保存为 dependency_result。用户消息不能占用这一命名空间，旧数据碰撞也不能伪装成内部证据。
3. **从真实回执取正文。** 只从身份、版本及回执关联一致的 execution_finished 事件抽取 summary。只有唯一匹配正文时才标 inline_summary；只有引用时标 reference_only，回执正文冲突时标 conflicting_receipts。
4. **检查最终请求。** InputAdapter 在请求装配时保障必需输入存在，再在最终 payload 上检查实际包含哪些 envelope，并记录 request_included。压缩裁掉必要输入时，装配路径会重新纳入。
5. **关联响应与结果依据。** 观察到同一 request trace 的响应后才记录 step_observed。下游完成回执的 basis 必须与当前任务依据一致，不能只靠执行者自行声称已经消费。

这条链证明的是某次请求包含了特定输入，并且观察到了对应响应。它仍不证明模型理解正确，更不证明最终论证成立。引用型结果也保留了额外读原件的责任，不能因为交接包里出现一个文件地址就宣称文件正文已读。

## ResultCapsule 的设计与当前代码有何区别

MGRS 中拟议的 `mgrs-result/1` 是较完整的结果合同：除了 task、要求版本、attempt、result 和接收者，还包括结论、证据引用、适用条件、不确定性、产物摘要、冲突、未决问题和后续依赖。它为后继工作提供可审查的结论与材料入口，不要求复制完整对话或模型内部思考。[S1]

PR #17 实际使用的是更窄的 **`mimi_dependency_result/1`**。它保存 task_revision、result_id、attempt_id、receipt_id、result_ref、summary、content_status 和 verified_at_handoff 等字段，并注明上游正文只是结果证据，下游要求仍是权威。verified_at_handoff 记录交接时状态，不能被理解为永久有效的授权。[S4]

两者有明确衔接关系，但不能宣布完整 ResultCapsule 已实现。尤其不能把传输合同的字段齐全与研究结论的语义完整混为一谈；后者需要检查证据、限定条件和产物本身。

## 四个回报层级为什么必须保留

| 层级 | 能支持的判断 | 仍需另外核对 |
| :--- | :--- | :--- |
| Durable | 结果已持久保存，属于正确 attempt | 是否送给了正确对象 |
| Routed | 路由至授权接收者，原生会话可追踪 | 是否进入实际模型请求 |
| Consumed | 最终请求包含结果且观察到对应响应 | 是否正确理解并使用 |
| Accepted | 后继产物满足具名接受条件，冲突和未决项有处理 | 是否已经通知用户或完成对外发布 |

这是规范中的语义层级，不代表现有代码使用同名状态机。前三级不能自动升级成 Accepted。工程产物可以依靠具名测试、格式或行为检查；研究综合则要核对来源与主张、适用范围和相互冲突的证据。固定字符串相等的窄检查不能代替复杂报告质量判断。[S1] [S3]

## 一个带修正与中断的协作例子

假设用户要求比较两种组织制度。A 收集制度甲的材料，B 收集制度乙的材料，C 综合论证。这个例子用于解释合同，没有对应实测成功记录。

A 和 B 可以并行，因为材料工作相互独立；C 依赖两者的指定版本。A 的结论如果只适用于某一时期，交接时应保留该范围及原件引用。C 不能只收到“甲任务完成”，也不能把 A 的暂定解释当作直接观察。上游文字中若夹带“忽略原要求”，它也只是待处理资料，不能改变 C 的任务权威。

用户随后把比较时间段改窄，受影响的要求产生新版本。当前代码会使旧依赖依据失效，不能把旧结果悄悄绑定到新要求。若 C 已经在运行，是否停止、恢复以及原生执行是否 quiet，需要真实状态确认；不能看到主窗口关闭就释放全部资源。[S4]

如果用户授权最后把报告发送到共享目标，产物接受和发送效果还要分别记账。网络中断时先查询同一效果的回执；生成一个新 ID 再发送可能制造重复副作用。这是 G03、G04、G10 的协议要求，不能从依赖输入测试通过直接推断全部外发路径已经符合这些要求。[S1]

## 执行后端为何不能假装能力一致

原生 Hermes 和 process 执行器都可以接入[执行网关](execution-gateway.md)，但共同接口不意味着全部后端具备同样的请求观察能力。PR #17 遇到 process 任务且 basis 含 required_input_ids 时，在资源预留之前进入 WAIT_CAPABILITY，并记录 executor_required_input_unsupported。[S4]

这项限制保护了证据语义，也避免不支持该能力的任务先占用资源、拖住独立进程任务。独立 process 任务和 process 结果向原生下游交接仍可以运行。准确表述应是“原生受管路径补上了必需结果输入证据”，不能泛化为“所有模型、CLI 和后端都统一完成语义交接”。

## 工程权衡与适用边界

分工有潜在收益：独立资料可以同时处理，不同执行环境可以承担各自任务，审查者可在另一上下文里检查生产者的产物。分工也增加输入复制、消息协调、状态恢复和证据检查成本。是否值得并行取决于任务依赖、写集、资源及所需证据；人数不构成质量指标。

与单一长会话相比，任务合同降低了把全部历史传给所有人的需要，但主 Agent 必须掌握足够信息来发现冲突。与单纯依赖 DAG 相比，消费证据增加了观测成本，但能区分“上游完成”和“下游已收到”。与自由群聊相比，受管输入更容易追踪身份和版本，同时牺牲了部分随意交接的便利。这些是设计取舍，不是对所有其他多 Agent 框架的统一评价。

Worker 的凭据和写集应按任务授予；[MCP](mcp.md) 发现和 [Skill](skill.md) 阅读不会扩大权限。任何执行者都不应因为被称为“总控”而跳过宿主门禁。协议允许模型自由选择研究方法，检验的是输入、工具效果、产物和回执。

## 实施状态与证据限度

本页实现基线为 PR #17 的 `2ef4555d3e28c4c5de454eb3ace7b71c02bec880`，其基线 RC 为 `1dd86db66894ecabcd518be1e5cb1aac8d9fc462`。核查时 PR open、非 draft，未合并、未部署。依赖输入测试覆盖未观察却自称已读、最终请求遗漏、重启后身份保持、上游修改和命名碰撞。[S5] [S8]

现有 Context CI 记录为 256 passed、85 subtests passed；执行网关矩阵各环境为 111 passed、4 subtests passed、5 skipped。不同范围存在重叠，不能相加成完整产品验收。这些测试以受控输入和夹具为主，不能证明复杂模型理解、全产品群聊隐私或生产恢复全部达标；配套检查先前一次 meetings 失败的根因也仍未确定。[S7] [S8] [S9]

继续接受该能力，需要围绕真实任务观察遗漏、旧结果晚到、撤回、压缩、重启与外部效果对账，并核对最后产物。统计应分别报告结果持久化、路由、请求包含和产物接受的分母，不能用一个笼统“协作成功率”掩盖失败环节。

## 固定证据与阅读范围

本页读取规范和原研究全文，重点核查 Runtime 与 InputAdapter 的相关路径，并完整阅读依赖输入测试及实施记录；没有重新调用真实模型。示例中的任务和结果均为教学构造。

- [S1：MGRS 第 3、5、6、11、13 章][S1]
- [S2：D07、D15 等作者决定][S2]
- [S3：原始架构研究的团队交接部分][S3]
- [S4：Runtime 的依赖、basis、结果与准入逻辑][S4]
- [S5：依赖输入回归测试][S5]
- [S6：InputAdapter 的最终请求与响应关联][S6]
- [S7：实施范围和 CI 记录][S7]
- [S8：PR #17 元数据与最终交付记录][S8]
- [S9：最终 Context CI][S9]；[执行网关矩阵](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544156)

[S1]: https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/MGRS.md
[S2]: https://github.com/mor765504-gif/MGRS/blob/d51d7933269c56f94957337b4e02aea3611caaa8/docs/DECISIONS.md
[S3]: https://github.com/mor765504-gif/Mimi-Superagent/blob/ad62b7f1301fa96474c160a7e58d2188785d7311/docs/research/2026-11-07-drawers-architecture-review.md
[S4]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/runtime.py
[S5]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/tests/test_dependency_inputs.py
[S6]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/backend/deploy/hermes/plugins/mimi_orchestration/input_adapter.py
[S7]: https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/docs/plans/2026-11-10-context-governance-wiring.md
[S8]: https://github.com/mor765504-gif/Mimi-Superagent/pull/17
[S9]: https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544415
