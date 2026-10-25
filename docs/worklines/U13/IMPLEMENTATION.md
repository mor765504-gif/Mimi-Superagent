# U13 · 生成式 UI 目录与流式渲染 · 施工指导

> 当前是施工指导 Draft。功能代码尚未实现，真实应用和外部 live 尚未验收；本文件不是完成回执。

- 分支：`feat/ui26-u13-gu_renderer`；PR base：`main`。
- 本线任务卡：[task.json](task.json)。
- 功能承诺沿已审阅 UI26 设计；本文新增适配字段/接点均按 proposed 待施工实现。

## 1. 先读共用约束

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工顺序、最小差量、共享写入与跨仓协作。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：lab 薄适配、Hermes/Core/控制宿主的权威边界。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：fixture、真实应用、外部 live 与候选证据规则。
- [source-lock.json](../../../source-lock.json)：固定源码与特殊分支版本；与下列引用不符时报告具体差异。

## 2. 完整交付行为

- 保留 GU_CAT 现有 16 标签、解析/校验、受限表达式、本地状态与 DOM patch；按原生模块提取并接真实消息，不替换语言或重写 renderer。
- 唯一手写目录是 web/shared/genui/catalog.js；U26 只从它导出 prompt/说明，catalog.json 如存在只为生成物。
- 只消费 U01 的统一消息事件：同一会话选定 session chat SSE，以 assistant.delta 增量和 assistant.completed.content 最终内容接入。
- 文本与 UI 块更新原 session/message/block，完整和分段输入最终一致；未完成、失败、取消的块不启用动作。
- 保存原始 markup、块身份与控件状态引用；刷新历史进入同一 renderer，非法内容保留诊断及明确纯文降级。

原任务卡验收：完整与分段内容得到一致最终卡片；半成品不误激活动作；流中失败不报完成；刷新重放同一标记；非法内容按既有诊断和明确纯文降级处理。

## 3. 固定源与准确复用点

| 固定源文件 | 现存符号/入口 | 版本边界 |
|---|---|---|
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `guParse / guCheck / guInit / guEval / guBuild / guMorph / guPaint / guStream`；动作 `gu-tab / gu-pick / gu-tick` | UI 固定源；演示行为须替换真实接线 |
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html#L1539) | `GU_CAT / guParse / guCheck / guEval / guMorph / guPaint` | main；workshop-panel.html 与已核验源相同 |
| [research-agent-v2/docs/ui/workshop-panel.md](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/docs/ui/workshop-panel.md) | `All data is sample data; no backend calls` | main（已核验固定源） |
| [hermes-agent/gateway/platforms/api_server.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server.py#L3356) | `_handle_session_chat_stream / assistant.delta / assistant.completed` | 上游固定版本；本线只读，由 U01 接传输 |

- 原 guStream 以随机切片播放 GU_EX，是演示，不是 SSE 传输；移除其演示依赖时保留作为明确 fixture 的用途。
- mimi-ui fenced block 是 proposed 外层分界，内部仍用现有标签；不能混入 OpenUI Lang 或另建通用 UI 编译框架。
- assistant.completed 可以携带失败/取消相关字段，仍须结合真实 run 终态；不要混用 runs API 的 message.delta/run.completed.output 结构。

## 4. 写集、唯一所有者与 companion PR

本线在 lab 的独占写路径：

- `web/features/gu_renderer/`
- `server/features/gu_renderer/`
- `tests/features/gu_renderer/`
- `contracts/genui/blocks.json`
- `web/shared/genui-state.js`
- `web/shared/genui/`

- U13 唯一写入 web/shared/genui/（含 catalog.js 与 renderer）、web/shared/genui-state.js、contracts/genui/blocks.json。
- U14 唯一维护 contracts/genui/actions.json 和动作执行；U26 唯一维护 prompts/genui/ 与导出工具，二者只读本目录。
- U01 唯一拥有 chat/session.js、stream.js、send.js；本线不建 SSE 客户端。I0 维护 shell/公共服务注册与 source-lock.json。
- 若需服务端块校验/历史元数据接点，在 assisthub 的 deploy/hermes/ 同线 companion PR 实现最小差量；lab 只做适配。

共享文件变更给对应 owner 提供具体 patch/接口需求，由唯一 owner 接线；不通过复制实现绕开所有权。

## 5. 消费与产出契约

| 方向 | 最小内容 | 来源/规则 |
|---|---|---|
| 消费 | U01 的 session_id/message_id/run_id、seq/事件身份与终态 | 异步更新使用请求绑定身份，不读取变化中的全局 view。 |
| 拟新增 | mimi-ui 外层边界与 block envelope（proposed） | 冻结块序号/稳定 block_id、catalog 版本、raw markup、完成状态。 |
| 产出 | canonical catalog 与 renderer 导出 | U26 以同版本目录生成说明；U14 从目录/blocks 读取支持能力。 |
| 产出 | message.ui.src、S/state revision、诊断和状态引用 | 延续现有 renderer 语义，新增持久字段在 blocks/state 契约中明示。 |
| 消费/产出 | 原生历史文本及 UI 元数据 | 历史读取仍走 U01；缺失存储接点由同线后端补，不假设 Hermes 原生已有 block CRUD。 |
| 边界 | 动作可用性与重复事件 | 完整且通过目录校验、终态成功才授权给 U14；仅按已有 seq/ID 去重，不承诺无限重放。 |

这里的 proposed 是待实现的窄接点，不是已存在 HTTP API；编码时记录实际符号、字段与注册位置，不编造可调用路由。

## 6. 可执行施工步骤

1. **冻结最小块与目录契约。** 与 U01/U14/U26 固定同一消息样例、16 标签目录、块/状态身份和完成标志，记录版本。

2. **提取现有 renderer。** 将 GU_CAT、guParse/guCheck/guEval/guMorph/guPaint 等按所有权移入模块；保留现有表达式限制与诊断。

3. **接统一流与终态。** 订阅 U01 标准事件，分离文本/块并更新同一消息；完成时以最终 content 校正，失败/取消保留可解释状态。

4. **接历史和状态恢复。** 保存原 markup 与 stable block/state 身份，刷新后通过同一 renderer 重放；避免全消息重绘重启 App。

5. **组合真实生成验证。** 用固定切片先验证等价性，再与 U26/U14 在同一候选完成模型生成、控件修改及下一轮回传。

## 7. 必要验证与环境边界

| 层次 | 执行内容与可以证明的事实 |
|---|---|
| Fixture | 完整/多种切片、截断、非法标签/属性/表达式、重复事件与失败终态；验证最终树、诊断及动作状态。 |
| 真实应用测试环境 | 真实应用 SSE 适配与历史存储，确定性模型响应仍经同一入口；切换会话、刷新重放及 App 节点保持可观察。 |
| 外部/目标宿主 live | U26 真实模型通道收到同版本能力说明并输出合法块；记录原消息、raw markup、catalog 版本与最终 run。 |

至少证明下列行为，复用已有正确测试；不机械增加条数、覆盖率或全仓回归：

- 同一输入完整/切片渲染的最终卡片和状态一致；未闭合块与失败/取消终态不会激活动作。
- 切换到另一会话后旧流继续完成，更新仍属于原 message，不串写当前视图。
- 刷新历史保留原 markup 与已保存 S，重复事件不多建块；断流按 U01 status/history 能力恢复。
- 非法内容显示现有诊断并可读降级；App 在普通消息更新及本地控件变化时不意外重启。
- 目录只有 catalog.js 一份手写权威；U26 导出与前后端验证引用同一版本。

测试数据、端口、临时目录/数据库按本线隔离；只跑本线和直接受影响路径及仓库既有必需 CI。

**命令状态：待施工实现。** 本 Draft 不提供虚构的启动或测试命令；I0 可运行壳就绪后，将实际命令、工作目录、环境变量名称和退出结果补入本线回执。
真实环境缺项记具体 ENVIRONMENT/BLOCKED；fixture 通过不能替代真实应用或外部 live 通过。

## 8. 开工、集成、验收条件

| 条件 | 本线真实依赖 |
|---|---|
| start_requires | 固定 U01 事件、blocks、catalog 和 state 身份即可并行；不等待真实模型稳定生成。 |
| integration_requires | U01 真实流/history、已冻结 U14 动作契约与必要服务端历史接点；U14 契约 fixture 即可消费，不等 U14/U26 全功能完成。 |
| acceptance_requires | 同一候选/目录版本下与 U26 提示导出、U14 动作组合完成真实生成—展示—回传—刷新恢复；不以 GU_EX 冒充模型接入。 |

跨线引用是接口/组合验收交点，不以另一条前端尚未 ACCEPTED 构造启动环；可用同版 fixture 先行施工。

## 9. 交付与停止条件

- 本线承诺行为完整保留；不隐藏原按钮、不改弱断言，也不引入无需求依据的平台/框架。
- 应用代码、契约、必要行为测试、真实后端 companion PR 与公共接线需求形成一个可核对变更组。
- 证据标明候选 head、环境层次、对象 ID、预期/实际、命令和输出引用；未执行项与具体阻塞单列。
- 交出目录版本、标准消息/块 fixture、原始消息与分段等价证据，注明 U14/U26 所消费导出。
- 完成功能与直接边界复核后只修真实缺陷并补验受影响路径；不另加多轮审查或每线全仓测试。
- C0 更新唯一账本；单份指南或 Draft PR 发布不等于 CODE_INTEGRATED、RC_ACCEPTED 或生产部署。

**本次文档状态：** 仅依据已核验固定源编制施工包；尚未运行产品测试、尚未取得本线 live 证据。
