# U11 · 等待点头、批准与停止 · 施工指导

> 当前是施工指导 Draft。功能代码尚未实现，真实应用和外部 live 尚未验收；本文件不是完成回执。

- 分支：`feat/ui26-u11-approval`；PR base：`main`。
- 本线任务卡：[task.json](task.json)。
- 功能承诺沿已审阅 UI26 设计；本文新增适配字段/接点均按 proposed 待施工实现。

## 1. 先读共用约束

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工顺序、最小差量、共享写入与跨仓协作。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：lab 薄适配、Hermes/Core/控制宿主的权威边界。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：fixture、真实应用、外部 live 与候选证据规则。
- [source-lock.json](../../../source-lock.json)：固定源码与特殊分支版本；与下列引用不符时报告具体差异。

## 2. 完整交付行为

- 保留等待点头、批准、拒绝、停止和撤销卡片，使用真实 run 与待审批请求，显示动作摘要、允许选择及期限。
- 批准回执只证明授权；只有对应动作的结果回执才能标已完成。拒绝、过期和未执行要与执行失败分开。
- 重复点击或重放同一审批不双执行；服务端已不待批时回读真实结果，不能把 409 当作又一次批准成功。
- 停止只作用于原 run，先呈现 stopping/取消请求，按真实终态更新；不得停止当前页面后来切换到的另一 run。
- 撤销在未执行时真实取消/撤回；已执行动作按领域支持的补偿/更正处理，保留原事实及新回执，不能隐藏撤销代替补齐承诺。

原任务卡验收：对同一审批重复点击不会双执行；过期显示未执行；批准先显示已授权，收到动作结果后才显示完成；停止绑定真实 run。 原型承诺的撤销在规定状态下真实生效；已执行且不可逆的事实不能伪造回滚，界面如实说明结果。

## 3. 固定源与准确复用点

| 固定源文件 | 现存符号/入口 | 版本边界 |
|---|---|---|
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `renderThread / reply`；动作 `decide / undo` | UI 固定源；演示行为须替换真实接线 |
| [hermes-agent/gateway/platforms/api_server_runs.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server_runs.py#L1072) | `_handle_run_approval / _handle_stop_run / _handle_run_events` | 上游固定版本 |
| [assisthub/deploy/hermes/patch_hermes_approval.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/patch_hermes_approval.py) | `_describe_gated_call / _build_resolved_approval_card` | main |

- 原生审批 POST /v1/runs/{run_id}/approval 接收 choice 和 request_id；UI 的 approval_id 必须显式映射到原生 request_id。
- room 作用域只允许 once/deny 且要求精确 request_id；普通作用域也只展示后端返回的允许选项。
- 现有审批 patch 提供摘要和卡片文案，不等于通用撤销/补偿服务；该缺口由本线同仓后端差量补齐。

## 4. 写集、唯一所有者与 companion PR

本线在 lab 的独占写路径：

- `web/features/approval/`
- `server/features/approval/`
- `tests/features/approval/`

- U01 唯一维护会话/run 身份、消息事件和传输；本线消费它的审批事件，不新建另一套会话。
- U07/I0 提供可信 profile 与同源认证；server/app.py、公共注册和根依赖由 I0 接线。
- assisthub companion PR 落在 deploy/hermes/patch_hermes_approval.py 及必要同目录接点；沿既有动作服务补取消/补偿，不把领域执行器复制到 lab。

共享文件变更给对应 owner 提供具体 patch/接口需求，由唯一 owner 接线；不通过复制实现绕开所有权。

## 5. 消费与产出契约

| 方向 | 最小内容 | 来源/规则 |
|---|---|---|
| 消费 | session_id、run_id、原生 request_id 与 UI approval_id 映射 | 事件来自已绑定会话，不取全局当前页面猜目标。 |
| 消费 | choice、allowed_choices、deadline、动作摘要 | once/session/always/deny 依真实权限和当前请求决定。 |
| 产出 | 授权结果与 action receipt 分离 | 授权已接受、执行中、成功、失败、未执行分别回读。 |
| 产出 | stop 请求与原 run 的终态 | POST /v1/runs/{run_id}/stop 返回 stopping 不代表已结束。 |
| 拟新增 | 撤销/取消/补偿结果与原 approval/action 关联（proposed） | 冻结适用状态和冲突结果；不宣称原生已有 undo 端点。 |
| 边界 | 重试身份及版本检查 | 复用原生请求身份；需要新去重字段时由 companion PR 实现。 |

这里的 proposed 是待实现的窄接点，不是已存在 HTTP API；编码时记录实际符号、字段与注册位置，不编造可调用路由。

## 6. 可执行施工步骤

1. **冻结审批映射。** 用真实字段建立 run/request/approval 映射和允许选项 fixture，明确 deadline、已解决及房间作用域的回执。

2. **接批准和拒绝。** 提取 decide 入口，调用原生 approval 适配；在途去重，冲突回读，卡片先显示已授权或未执行。

3. **接执行结果和停止。** 从同一消息/run 事实接 action receipt；stop 绑定原 run，持续查询真实终态，切换页面不改目标。

4. **补齐撤销行为。** 对原 UI 承诺的动作确定未执行撤回和已执行补偿路径；在 assisthub 实现缺失接点，按状态返回可解释结果。

5. **完成动作闭环验证。** 在隔离应用制造待批动作，验证批准、超时、撤销、失败与停止；收集授权和执行各自回执。

## 7. 必要验证与环境边界

| 层次 | 执行内容与可以证明的事实 |
|---|---|
| Fixture | 回放待批、授权、动作成功/失败、过期、撤销冲突和重复响应；只证明 UI/映射逻辑。 |
| 真实应用测试环境 | 真实 Hermes 测试 profile 与测试动作跑完整审批，核对持久历史和原 run；外发动作可使用隔离接收器。 |
| 外部/目标宿主 live | 只有验收涉及真实外部动作时使用已授权测试目标和既有审批链；页面成功文案或模拟收件不能冒充实际外发。 |

至少证明下列行为，复用已有正确测试；不机械增加条数、覆盖率或全仓回归：

- 同一 request 连点/重试仅执行一次；过期或已解决请求不会重新执行，刷新呈现相同决定。
- 批准后延迟或失败的动作仍分别显示已授权/执行失败，不能提前出现已完成。
- 等待执行时撤销确实阻止执行；已经执行时显示真实补偿/更正结果或不可逆事实。
- 跨会话、错误 run、过期审批与受限 room 选项被服务端拒绝；stop 只影响绑定 run。

测试数据、端口、临时目录/数据库按本线隔离；只跑本线和直接受影响路径及仓库既有必需 CI。

**命令状态：待施工实现。** 本 Draft 不提供虚构的启动或测试命令；I0 可运行壳就绪后，将实际命令、工作目录、环境变量名称和退出结果补入本线回执。
真实环境缺项记具体 ENVIRONMENT/BLOCKED；fixture 通过不能替代真实应用或外部 live 通过。

## 8. 开工、集成、验收条件

| 条件 | 本线真实依赖 |
|---|---|
| start_requires | 原 run/approval 事件、request_id 映射和 action receipt 契约冻结即可独立开工。 |
| integration_requires | U01 会话事件、U07 身份与宿主 approval patch；本线撤销接点需要相同候选的 companion PR。 |
| acceptance_requires | 真实 Hermes approval/stop 可访问，测试动作能产生可追溯执行结果，原承诺撤销路径已实现。 |

跨线引用是接口/组合验收交点，不以另一条前端尚未 ACCEPTED 构造启动环；可用同版 fixture 先行施工。

## 9. 交付与停止条件

- 本线承诺行为完整保留；不隐藏原按钮、不改弱断言，也不引入无需求依据的平台/框架。
- 应用代码、契约、必要行为测试、真实后端 companion PR 与公共接线需求形成一个可核对变更组。
- 证据标明候选 head、环境层次、对象 ID、预期/实际、命令和输出引用；未执行项与具体阻塞单列。
- 交出状态与动作适用表、ID 映射、授权/执行/撤销各自证据，列出需要宿主启用的 patch。
- 完成功能与直接边界复核后只修真实缺陷并补验受影响路径；不另加多轮审查或每线全仓测试。
- C0 更新唯一账本；单份指南或 Draft PR 发布不等于 CODE_INTEGRATED、RC_ACCEPTED 或生产部署。

**本次文档状态：** 仅依据已核验固定源编制施工包；尚未运行产品测试、尚未取得本线 live 证据。
