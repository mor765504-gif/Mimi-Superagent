# U17 · 先放着与停止 Worker · 施工指导

> 当前是施工指导 Draft。功能代码尚未实现，真实应用和外部 live 尚未验收；本文件不是完成回执。

- 分支：`feat/ui26-u17-workshop_hold_stop`；PR base：`main`。
- 本线任务卡：[task.json](task.json)。
- 功能承诺沿已审阅 UI26 设计；本文新增适配字段/接点均按 proposed 待施工实现。

## 1. 先读共用约束

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工顺序、最小差量、共享写入与跨仓协作。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：lab 薄适配、Hermes/Core/控制宿主的权威边界。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：fixture、真实应用、外部 live 与候选证据规则。
- [source-lock.json](../../../source-lock.json)：固定源码与特殊分支版本；与下列引用不符时报告具体差异。

## 2. 完整交付行为

- 保留“先放着”、恢复、停止 Worker、总览与 Worker 列表/搜索/详情；控制动作绑定真实 task/attempt/process。
- hold 阻止 READY 任务再次调度，并保存暂停原因/恢复规则；对在跑 attempt 不声称进程已停。
- 停止发送中显示请求中，收到取消准入回执后显示 CANCEL_REQUESTED；随后以可信宿主退出证明更新，UNKNOWN 继续占资源并允许查询。
- 恢复遵守 Store 的合法状态边；旧 attempt 未终止或仍占资源时不能强推 BLOCKED→READY。
- 总览/Worker 读模型标明观察时间和来源，unknown 字段不填成正常；监控 HTTP 的只读数据不被当成权威写接口。

原任务卡验收：hold 阻止 READY 再调度但不假称停止现进程；停止先显示 CANCEL_REQUESTED，确认退出后显示已停；UNKNOWN 仍占资源并可继续查。

## 3. 固定源与准确复用点

| 固定源文件 | 现存符号/入口 | 版本边界 |
|---|---|---|
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `taskDetail / renderPanel / logTo`；动作 `hold / wstop` | UI 固定源；演示行为须替换真实接线 |
| [assisthub/engineering/parallel_control/store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/store.py#L533) | `Transition(task, BLOCKED) / ReleaseResources / Store._apply` | main |
| [assisthub/engineering/parallel_control/supervisor.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/supervisor.py#L405) | `Supervisor.cancel_controlled / cancel / _guard / publish_control` | main |
| [research-agent-v2/tools/agent-monitor/agent_monitor.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/agent_monitor.py) | `Monitor.collect_once / Monitor.get_snapshot / make_handler` | main（已核验固定源） |
| [research-agent-v2/tools/dash-gateway/dash_gateway.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/dash-gateway/dash_gateway.py) | `DEFAULT_ROUTES / GatewayHandler._dispatch / POST_ALLOWED_SUFFIX` | main（已核验固定源） |
| [research-agent-v2/tools/agent-monitor/monitor_view.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/monitor_view.py) | `unbound_authority` | main（已核验固定源） |
| [research-agent-v2/tools/agent-monitor/agent_monitor.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/agent_monitor.py) | `load_registry_sources / collect_workers / bind_worker_processes / collect_execution` | main（已核验固定源） |
| [research-agent-v2/tools/agent-monitor/monitor_view.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/monitor_view.py) | `activity_receipt / task_state / describe / build_execution` | main（已核验固定源） |
| [research-agent-v2/tools/agent-monitor/worker_digest.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/worker_digest.py) | `digest / summarize / terminal_state` | main（已核验固定源） |
| [assisthub/engineering/parallel_control/service.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/service.py#L97) | `ControlClient.dispatch / snapshot / events` | main 固定源；须宿主绑定 |

- Transition(task, BLOCKED) 不会终止进程；Transition 现有字段没有 hold reason，原因/恢复元数据需同线 companion 补齐。
- Supervisor.publish_control 调用可信 Authority.confirm_exit 回调登记终止事实，但不会释放 claims；ReleaseResources 是独立操作。
- monitor_view 的 unbound_authority 说明当前 HTTP 观察可未绑定 ControlClient；/api/refresh 也不是任务控制接口。

## 4. 写集、唯一所有者与 companion PR

本线在 lab 的独占写路径：

- `web/features/workshop_hold_stop/`
- `server/features/workshop_hold_stop/`
- `tests/features/workshop_hold_stop/`
- `web/shared/workshop/monitor.js`
- `web/shared/workshop/workers.js`
- `server/shared/workshop_control.py`

- U17 唯一写入 server/shared/workshop_control.py，向 U18–U21 提供同一可信宿主控制适配；禁止各线复制 Supervisor/P1 状态机。
- U17 独占 web/shared/workshop/monitor.js 和 workers.js；任务/收集由 U18，验收/交付/决定各由其原 owner。
- I0/U07 负责公共身份与服务注册；浏览器只传操作意图和真实对象 ID，不传自造绑定 token、PID 或宿主权限。
- assisthub companion PR 在 engineering/parallel_control/ 补 hold/resume 元数据和宿主接点；沿既有 Store/Supervisor，不在 lab 建控制权威。

共享文件变更给对应 owner 提供具体 patch/接口需求，由唯一 owner 接线；不通过复制实现绕开所有权。

## 5. 消费与产出契约

| 方向 | 最小内容 | 来源/规则 |
|---|---|---|
| 消费 | repo_id/task_id/attempt_id、expected_revision、ProcessRef | 来自可信 snapshot，进程身份含既有启动校验，不按 PID 猜。 |
| 拟新增 | hold reason、恢复条件与持久操作引用（proposed） | 元数据与 BLOCKED 语义关联；不假称现有 Transition 有 reason 参数。 |
| 消费/产出 | cancel_controlled 请求与 CancelReceipt | 权限/身份拒绝、UNKNOWN、请求接受和确认停止分开。 |
| 产出 | publish_control/confirm_exit 与资源释放结果 | confirmed terminal 先入权威账本；claims 释放单独有回执。 |
| 产出 | 总览/Worker 模型与来源时间 | executor/task/attempt、模型、当前工作、输入输出及历史按已有字段投影。 |
| 拟新增 | 共享 workshop_control 适配调用边界（proposed） | 供 U18–U21 复用 snapshot/events/受控动作；实际浏览器路由由 I0 注册。 |

这里的 proposed 是待实现的窄接点，不是已存在 HTTP API；编码时记录实际符号、字段与注册位置，不编造可调用路由。

## 6. 可执行施工步骤

1. **冻结 hold 与共享控制契约。** 列出 READY/运行中/BLOCKED/UNKNOWN 的可用操作与恢复条件，给 U18–U21 相同 fixture 和绑定接口。

2. **补宿主持久 hold/resume。** 在 assisthub 保存原因和规则；真实 Transition/版本检查决定能否 BLOCKED 或 READY，不改变既有资源事实。

3. **接停止和退出回读。** 通过 cancel_controlled 发请求，经 reconcile/publish_control 和可信 confirm_exit 读回；确认终态后再请求 ReleaseResources。

4. **接总览与 Worker 复用项。** 提取 monitor.js/workers.js，接来源时间、搜索、详情与原 task/attempt；停止只用服务端绑定身份。

5. **验证真实受控进程。** 在隔离测试宿主启动无害进程，验证 hold 不发终止信号、停止请求/退出/资源释放各自准确，并检查 UNKNOWN。

## 7. 必要验证与环境边界

| 层次 | 执行内容与可以证明的事实 |
|---|---|
| Fixture | 状态机回执覆盖 hold、恢复冲突、取消请求、退出、UNKNOWN 和旧观察；仅验证 UI/适配规则。 |
| 真实应用测试环境 | 真实隔离 Store、ControlService、Supervisor 与无害受控子进程，经应用完成 hold/resume/stop 并读终止证明。 |
| 外部/目标宿主 live | 须有可信目标宿主绑定和进程身份核验；本线不要求无关第三方服务或生产 Worker 停机作为测试。 |

至少证明下列行为，复用已有正确测试；不机械增加条数、覆盖率或全仓回归：

- READY hold 后不可被 claim；恢复按合法边重新可调度；有活 attempt 的 hold 不显示已停。
- 点击停止先显示请求中，准入回执后为 CANCEL_REQUESTED；确认退出后才显示已停，缺 confirm_exit 不能释放资源。
- UNKNOWN/身份不符时不发送无依据的信号、不释放 claims，后续查询仍显示真实不确定状态。
- 重复停止或过期 expected_revision 不作用于新 attempt；浏览器切换任务不会改变原请求目标。
- 总览和 Worker 搜索/详情保留原功能，历史/观察时间与 task/attempt 关联准确，缺绑定显示实际原因。

测试数据、端口、临时目录/数据库按本线隔离；只跑本线和直接受影响路径及仓库既有必需 CI。

**命令状态：待施工实现。** 本 Draft 不提供虚构的启动或测试命令；I0 可运行壳就绪后，将实际命令、工作目录、环境变量名称和退出结果补入本线回执。
真实环境缺项记具体 ENVIRONMENT/BLOCKED；fixture 通过不能替代真实应用或外部 live 通过。

## 8. 开工、集成、验收条件

| 条件 | 本线真实依赖 |
|---|---|
| start_requires | task/attempt、hold/resume 与取消/退出回执契约固定即可；U18 不需等本线页面完成才能用既有后端原语。 |
| integration_requires | 真实 ControlClient/Supervisor 绑定、共享 workshop_control 适配及本线 hold/resume companion PR 可接线。 |
| acceptance_requires | 隔离宿主可启动并核验真实进程，confirm_exit 可登记，claims 释放可读；未知状态不得被计作停止通过。 |

跨线引用是接口/组合验收交点，不以另一条前端尚未 ACCEPTED 构造启动环；可用同版 fixture 先行施工。

## 9. 交付与停止条件

- 本线承诺行为完整保留；不隐藏原按钮、不改弱断言，也不引入无需求依据的平台/框架。
- 应用代码、契约、必要行为测试、真实后端 companion PR 与公共接线需求形成一个可核对变更组。
- 证据标明候选 head、环境层次、对象 ID、预期/实际、命令和输出引用；未执行项与具体阻塞单列。
- 交出共享控制适配契约、hold/恢复状态表、请求—退出—资源回读证据，以及总览/Worker 直接复用验证。
- 完成功能与直接边界复核后只修真实缺陷并补验受影响路径；不另加多轮审查或每线全仓测试。
- C0 更新唯一账本；单份指南或 Draft PR 发布不等于 CODE_INTEGRATED、RC_ACCEPTED 或生产部署。

**本次文档状态：** 仅依据已核验固定源编制施工包；尚未运行产品测试、尚未取得本线 live 证据。
