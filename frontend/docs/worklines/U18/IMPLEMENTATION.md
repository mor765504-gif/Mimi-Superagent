# U18 · 换思路重派与新尝试 · 施工指导

> 当前是施工指导 Draft。功能代码尚未实现，真实应用和外部 live 尚未验收；本文件不是完成回执。

- 分支：`feat/ui26-u18-workshop_redo`；PR base：`main`。
- 本线任务卡：[task.json](task.json)。
- 功能承诺沿已审阅 UI26 设计；本文新增适配字段/接点均按 proposed 待施工实现。

## 1. 先读共用约束

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工顺序、最小差量、共享写入与跨仓协作。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：lab 薄适配、Hermes/Core/控制宿主的权威边界。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：fixture、真实应用、外部 live 与候选证据规则。
- [source-lock.json](../../../source-lock.json)：固定源码与特殊分支版本；与下列引用不符时报告具体差异。

## 2. 完整交付行为

- 保留任务和 Worker 的“换思路重派”，最终启动真实的新 attempt；保留旧尝试、结果、失败原因和证据。
- 旧 attempt 未确认退出或 UNKNOWN 时不与新 attempt 同占资源；先完成核验/发布/释放，再取得新 claim。
- 当前任务可合法重启时按既有状态回 READY，再 claim/start；ACCEPTED/CANCELLED 或 TaskSpec 需变化时创建关联的新任务并实际启动。
- 任务列表、依赖与阶段时间线使用权威 TaskRecord/Attempt/Event；不用 TASKS.at 或固定八阶段冒充实际进度。
- 收集 Worker 结果走 durable terminal 核验、reconcile、publish_control，必要时合法推进 REVIEW_READY；不发明 COLLECTED 权威状态。

原任务卡验收：旧attempt未退出或UNKNOWN时不同时占同一资源；成功重派得到不同attempt_id并保留旧证据；原任务状态不允许重启时，本线按既有规则创建关联的新任务/新尝试，使“换思路重派”最终完成，不只显示需新任务提示。

## 3. 固定源与准确复用点

| 固定源文件 | 现存符号/入口 | 版本边界 |
|---|---|---|
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `taskDetail / renderPanel / logTo / advance`；动作 `wredo / task=redo` | UI 固定源；演示行为须替换真实接线 |
| [assisthub/engineering/parallel_control/store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/store.py#L496) | `ClaimTask / ReleaseResources / Transition(BLOCKED→READY)` | main |
| [assisthub/engineering/parallel_control/supervisor.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/supervisor.py#L327) | `Supervisor.reconcile / cancel_controlled / publish_control / start_controlled` | main |
| [assisthub/engineering/parallel_control/contracts.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/contracts.py) | `TaskSpec / TaskRecord / StateView / Event` | main |
| [assisthub/engineering/parallel_control/store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/store.py) | `Store.snapshot / Store.events / Store.event_payload` | main |
| [assisthub/engineering/parallel_control/service.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/service.py) | `ControlClient.snapshot / ControlClient.events / ControlClient.event_payload` | main |
| [research-agent-v2/tools/agent-monitor/monitor_view.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/monitor_view.py) | `build_execution / build_pipelines` | main（已核验固定源） |
| [assisthub/engineering/parallel_control/supervisor.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/supervisor.py#L372) | `Supervisor.inspect / reconcile / publish_control` | main |
| [assisthub/engineering/parallel_control/store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/store.py#L541) | `Store._apply / Transition(task, REVIEW_READY)` | main |

- Store 只有既定合法边：BLOCKED→READY 前旧 attempt 须终止且无 claims；终态任务不能直接改回 READY。
- ClaimTask 原子产生新 attempt_id/generation；start_controlled 的 StartUnknown 必须回查原尝试，不能再 spawn 一次。
- publish_control 不自动释放资源；收集成功不等于验收通过，REVIEW_READY 与 U19 的 ACCEPTED 分开。
- 重派关联不是执行依赖：原任务为 CANCELLED 时，不能把它塞进必须 ACCEPTED 的 dependencies；用同线拟新增关联记录保留追溯。

## 4. 写集、唯一所有者与 companion PR

本线在 lab 的独占写路径：

- `web/features/workshop_redo/`
- `server/features/workshop_redo/`
- `tests/features/workshop_redo/`
- `web/shared/workshop/tasks.js`
- `web/shared/workshop/collect.js`

- U18 独占 web/shared/workshop/tasks.js 与 collect.js；U17 唯一维护 server/shared/workshop_control.py、monitor.js/workers.js。
- U19/U20/U21 消费新旧 task/attempt、结果和决定关联；它们不反向修改本线任务/收集模块。
- assisthub companion PR 在 engineering/parallel_control/ 补重派编排及必要新任务关联，复用 RegisterTask/ClaimTask/Supervisor。
- I0 负责公共注册和跨线合并；lab 仅展示/请求适配，不复制任务状态机或直接写 Core/控制数据库。

共享文件变更给对应 owner 提供具体 patch/接口需求，由唯一 owner 接线；不通过复制实现绕开所有权。

## 5. 消费与产出契约

| 方向 | 最小内容 | 来源/规则 |
|---|---|---|
| 消费 | 原 task_id/attempt_id/TaskSpec/revision 与重派意图 | 读取权威 snapshot，明确哪些目标/指令发生变化。 |
| 消费 | 原 ProcessRef、terminal/result refs、confirm_exit 与 claims | 旧尝试事实全部保留，未知时继续查询。 |
| 产出 | new attempt_id/generation、claim/start 结果 | 真正获得新尝试与进程身份后才显示已重派。 |
| 拟新增 | new task 与原 task/attempt 的重派关系（proposed） | 既有 TaskSpec 无已确认 retry_of 字段；关系接点须在 companion PR 实现。 |
| 产出 | 任务依赖与事件时间线 | 使用 Event.occurred_at/seq 与源 ID；观察投影与权威状态分开。 |
| 产出 | 收集结果与合法 REVIEW_READY 回执 | 基于 verified terminal/result_refs，不把收集按钮直接变成已验收。 |

这里的 proposed 是待实现的窄接点，不是已存在 HTTP API；编码时记录实际符号、字段与注册位置，不编造可调用路由。

## 6. 可执行施工步骤

1. **固定重派状态分支。** 按旧任务/attempt 状态定义可重试、需等待和需关联新任务路径，冻结请求去重、旧证据及新任务关系 fixture。

2. **接旧尝试结束与收集。** 复用 U17 控制绑定调用 cancel/reconcile/publish_control，登记 confirm_exit，再显式释放旧 claims；保留结果证据。

3. **实现真正的新尝试。** 合法旧任务转 READY 后 ClaimTask/start_controlled；不能重启或 TaskSpec 改变时 RegisterTask 建关联任务，再完成 claim/start。

4. **接任务和 Worker 界面。** 提取 tasks.js/collect.js，以权威状态、事件时间和新旧身份展示；重复/未知请求回查同一编排结果。

5. **验证两条真实重派路径。** 在隔离宿主跑旧任务→新 attempt 及终态任务→关联新任务；刷新能读旧证据、新进程和完整时间线。

## 7. 必要验证与环境边界

| 层次 | 执行内容与可以证明的事实 |
|---|---|
| Fixture | 覆盖未退出、UNKNOWN、已退出、资源未释放、合法 READY 和需新任务；检查请求重试与启动未知不重复执行。 |
| 真实应用测试环境 | 真实隔离 Store/ControlClient/Supervisor 与无害 runner，经应用完成退出/资源释放/claim/start 和结果收集。 |
| 外部/目标宿主 live | 可信宿主与 runner 实际可达即可验证；不要求真实生产代码任务或外部业务副作用，缺 launcher 则具体记录阻塞。 |

至少证明下列行为，复用已有正确测试；不机械增加条数、覆盖率或全仓回归：

- 旧 attempt 未退出、UNKNOWN 或仍持资源时不能新占同一资源，UI 仍可续查而非显示已重派。
- 合法重试得到不同 attempt_id/generation 并真实开始；旧结果、失败和输出引用继续可读。
- ACCEPTED/CANCELLED 或改变 TaskSpec 的重派创建有关联的新任务并启动，不能只提示“需要新任务”结束。
- 重复点击/回执丢失/StartUnknown 不产生第二次 spawn；回读返回同一重派请求对应结果。
- 收集依 verified terminal/result_refs，任务时间线来自实际事件；收集不会自行赋予 ACCEPTED。

测试数据、端口、临时目录/数据库按本线隔离；只跑本线和直接受影响路径及仓库既有必需 CI。

**命令状态：待施工实现。** 本 Draft 不提供虚构的启动或测试命令；I0 可运行壳就绪后，将实际命令、工作目录、环境变量名称和退出结果补入本线回执。
真实环境缺项记具体 ENVIRONMENT/BLOCKED；fixture 通过不能替代真实应用或外部 live 通过。

## 8. 开工、集成、验收条件

| 条件 | 本线真实依赖 |
|---|---|
| start_requires | 现有状态边、attempt/资源/claim/start 及新任务关联契约冻结即可；不等待 U17 按钮验收。 |
| integration_requires | U17 唯一宿主适配、真实 Store/Supervisor 和本线重派编排 companion PR；U19–U21 使用同一对象身份。 |
| acceptance_requires | confirm_exit、资源释放、ClaimTask/start_controlled 与真实 runner 已绑定；两种重派路径及收集均有应用证据。 |

跨线引用是接口/组合验收交点，不以另一条前端尚未 ACCEPTED 构造启动环；可用同版 fixture 先行施工。

## 9. 交付与停止条件

- 本线承诺行为完整保留；不隐藏原按钮、不改弱断言，也不引入无需求依据的平台/框架。
- 应用代码、契约、必要行为测试、真实后端 companion PR 与公共接线需求形成一个可核对变更组。
- 证据标明候选 head、环境层次、对象 ID、预期/实际、命令和输出引用；未执行项与具体阻塞单列。
- 交出旧/新 attempt 与关联 task 对照、真实启动/资源证据、任务/收集直接复用结果和启动未知恢复记录。
- 完成功能与直接边界复核后只修真实缺陷并补验受影响路径；不另加多轮审查或每线全仓测试。
- C0 更新唯一账本；单份指南或 Draft PR 发布不等于 CODE_INTEGRATED、RC_ACCEPTED 或生产部署。

**本次文档状态：** 仅依据已核验固定源编制施工包；尚未运行产品测试、尚未取得本线 live 证据。
