# U01 · 岗位 @ 与定向发言施工指导

> 状态：指导已准备；功能代码尚未实现/未验收。本文件与 Draft PR 只交付施工依据。

- 功能 ID：`target_role`；分支：`feat/ui26-u01-target_role`；PR 目标：`main`，保持 Draft。
- 本线目录：`docs/worklines/U01/`；机读任务见 [task.json](task.json)。
- 范围：完成审阅版全部承诺行为；同线必要后端差量关联 `assisthub` companion PR。

## 1. 开工前必读

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工边界、共享写入、差量验证与停止条件。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：前端窄拆分、既有后端和状态归属。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：用户行为、证据分层和组合验收。
- [source-lock.json](../../../source-lock.json)：固定 UI、Core、Hermes 和分支候选来源；由 I0 更新。
- 本文引用的源码只读检查相关符号、直接调用者和既有测试；无需重新全仓调查。

## 2. 目标与完整承诺行为

把现有 @菜单、岗位跳转、输入框与说话者头像接到稳定 seat_id/role_id；复用原生会话发送和 run 状态，补可信岗位定向派发。负责直接复用的公共聊天适配，最小页面拆分由I0处理。

- 保留岗位 @ 菜单、岗位跳转、输入框、说话者头像与发送后的 run 状态；以稳定 `seat_id` 定向，不按显示名猜目标。
- 主聊读取原生会话列表、消息历史，创建一次真实回合并消费流式增量、终态和失败状态。
- 切换主聊、岗位聊和侧聊后，迟到事件仍归原 session/run；草稿目标与消息目标一致。
- 断线后先回读 run status 与 session history；确认未知时保持未知，不因重连创建第二个回合。
- 正式岗位不可用、无权或已变更时显示后端理由；保留重选与重试交互，成功标签必须来自真实派发回执。
- 直接复用归属：主聊会话与消息流（原生会话/消息/run/SSE接线与重连回读）

## 3. 固定源码与精确入口

下表是已审设计及缓存源码的固定引用；代码存在、候选 PR 存在、宿主已部署和验收通过分别记录。

| 来源文件（固定 SHA） | 符号与复用范围 | 来源限制 |
|---|---|---|
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `send / renderHead / mention-menu / mention / oseat-go`；保留现有布局、样式、丸子与交互入口；样例对象不是领域状态权威。 | UI 固定源 |
| [adapters/capability_contracts/models.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/capability_contracts/models.py) | `EngineeringRole / resolve_role`；Python 角色契约：role、model_id、effort、available、verified_at | main；岗位唯一性、可用性与验证状态已有；不是浏览器 @ 派发接口。 |
| [engineering/parallel_control/service.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/service.py) | `ControlClient`；宿主绑定后的 AF_UNIX 命名读写请求 | main；真实工程任务须经过已有调度和控制链。 |
| [gateway/platforms/api_server.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server.py#L2829) | `APIServerAdapter._handle_list_sessions / _handle_session_messages / _handle_session_chat_stream`；GET/POST /api/sessions；GET /api/sessions/{session_id}/messages；POST /api/sessions/{session_id}/chat[/stream] | 上游固定版本 |
| [gateway/platforms/api_server_runs.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server_runs.py#L188) | `_handle_runs / _handle_get_run / _handle_run_events`；POST /v1/runs；GET /v1/runs/{run_id}；GET /v1/runs/{run_id}/events | 上游固定版本 |
| [deploy/hermes/patch_hermes_session_profile.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/patch_hermes_session_profile.py) | `patched_source`；可信 runtime_profile / SessionIdentity 注入；非浏览器登录 API | main；default/school 已有可信入口，浏览器须绑定已认证身份。 |

## 4. 写集与唯一所有者

| 允许本线写入 | 用途 |
|---|---|
| `web/features/target_role/` | 本线专属适配/动作/行为验证 |
| `server/features/target_role/` | 本线专属适配/动作/行为验证 |
| `tests/features/target_role/` | 本线专属适配/动作/行为验证 |
| `web/shared/chat/session.js` | U01 唯一维护原生会话、SSE/transport 语义与发送适配。 |
| `web/shared/chat/stream.js` | U01 唯一维护原生会话、SSE/transport 语义与发送适配。 |
| `web/shared/chat/send.js` | U01 唯一维护原生会话、SSE/transport 语义与发送适配。 |


- I0 独占 `index.html`、`web/shell/**`、`web/styles/**`、`web/shared/http.js`、`server/app.py`、`server/auth/**`、`server/shared/transport.py`、`contracts/common/**`、根依赖与 CI；本线提交挂载需求，由 I0 集成。
- C0 独占 `control/ui26` 的运行账本与公共控制文档；本线回报证据，不手改第二份总状态。
- U15 唯一维护 `contracts/seats.json`；U02 拥有 `web/shared/chat/sides.js`；U13 仅消费本线消息事件解析 UI 块。U07 提供可信身份，I0 公共转发不另实现聊天状态机。
- `server/features/` 仅转发、绑定身份、转换字段和投影回执；Core/Hermes 继续拥有领域状态，不在 lab 另建领域数据库。
- 同线 companion PR 落点：`adapters/capability_contracts/`；`engineering/parallel_control/（定向派发接点）`。拟新增/接点不是现有文件事实；共享注册、迁移编号由 I0 单一写入。

## 5. 消费与产出契约

下列契约在本线既有 feature 路径或本指导中固定；公共契约缺口提交其 owner，不主动新增公共 contracts 目录。既有字段按原名引用，新增投影不得冒充当前已有 HTTP 路由。

| 方向 | 最小契约 | owner / 消费者 |
|---|---|---|
| 消费 | 可信 owner/profile/session 绑定与鉴权结果；浏览器 payload 不决定 owner、凭据或权限。 | U07 + I0 |
| 消费 | `seat_id`、角色/模型声明、可用性、验证时间及允许派发范围；引用 `contracts/seats.json`。 | U15 |
| 消费 | 本轮优先 `POST /api/sessions/{session_id}/chat/stream`；history 与 run status 回读保留原生身份。 | Hermes Session API |
| 产出 | 发送输入为 session、正文、可选目标与附件/引用；返回实际派发目标、run 身份和回执。 | U02/U06/U09/U11/U14/U23/U25/U26 |
| 产出 | 标准事件明确映射 Session 具名 SSE：assistant.delta、assistant.completed.content、run terminal；保留 session/run/message、seq 和轮转后的 session。 | U13/U12 及消息装饰消费者 |
| 产出 | 历史重放与流式更新共享同一身份归并规则；未知发送结果只回读，不盲目重发。 | 聊天壳与全部会话消费者 |

## 6. 必须消除的设计歧义

- U01 是唯一聊天传输 owner；U13 只消费标准事件。本轮选 Session chat stream 为优先入口，服务器流式特性适配由本线提供，I0 负责公共挂载。
- Session SSE 的 assistant.delta 是增量，assistant.completed.content 是权威全文，done 不等于 run 成功。Runs SSE 使用另一套结构，不能套用或混读。
- Session chat stream 不宣称支持 Idempotency-Key；未知 POST 先回读已有 run/history，不自动重发。只有明确选择 POST /v1/runs 时才沿用其已有 Idempotency-Key；本轮不为此另开第二套传输。
- SSE 不是持久日志；断线可能中断当前 run，按真实终态恢复，不承诺后台持续执行或 Last-Event-ID 无限重放。EngineeringRole/ControlClient 仍需补可信岗位绑定。

## 7. 可执行施工步骤

### 步骤 1：冻结 Session 事件边界

以本轮优先的 Session chat stream 固定具名事件、权威全文、终态、session rotation 与未知提交处理；给 U02/U13 同一份成功、拒绝、断线 fixture。
产出检查：标准事件由 Session 结构明确映射，没有与 Runs 混用，也没有假设 Session 原生幂等。

### 步骤 2：接通主聊读写与唯一传输

session.js/stream.js/send.js 接原生 session/history 与 Session SSE；assistant.completed.content 校准最终全文，run terminal 决定状态。服务端保留 bearer、流式输出和原会话身份。
产出检查：先锁定发送目标，busy 拒绝时保留草稿；样例 reply 不污染真实模式。

### 步骤 3：完成岗位定向与后端缺口

将 mention-menu/mention/oseat-go 的选择保留为 seat_id；后端验证当前岗位、权限与会话上下文后通过既有控制/调度原语派发，关联同线 companion PR。
产出检查：服务端回执能证明实际目标和 run；同名岗位、不可用岗位均有确定结果。

### 步骤 4：恢复会话并接下游消费者

以原生身份归并迟到事件和轮转后的 session；断线、刷新及提交未知时回读原 run/history，不重发未知 POST。U13 使用标准事件，其他线使用同一发送桥。
产出检查：断线后的 cancelled/failed/unknown 如实恢复，终态全文与历史一致，无重复 run。

### 步骤 5：验收真实回合并交付

运行本线协议/浏览器行为，记录真实测试宿主一次岗位回合与重连回读。给 I0 提供聊天/岗位/群组合场景及必要挂载差量。
产出检查：只给已执行层级出具结果；真实派发/模型不可用时保留具体受阻节点。

## 8. 必要用户行为验证

所有 fixture 均经过本线实际 renderer / adapter / action 入口；不能测试复制的业务逻辑或用源码字符串匹配代替行为。

| 层级 | 用户动作 / 边界 | 必须观察的结果 |
|---|---|---|
| fixture | 选两个同名不同 ID 岗位，发送后迅速切换聊天。 | 动作携带正确 seat_id；迟到事件不进入新会话，头像与实际目标一致。 |
| fixture | Session SSE 分段、权威全文校准、done、session rotation 与断线。 | 按具名字段归并；run terminal 决定成功/失败，未知 POST 不自动重发，事件归原会话。 |
| fixture | 拒绝、未知 run 状态和不可用岗位。 | 明确状态与原因；不把接受请求、执行成功和未知混成成功。 |
| 真实应用测试环境 | 通过现有 UI 创建/读取主聊并发一条消息，再重载。 | 原生 session/message/run 可关联，历史保留且不落到样例 THREADS。 |
| 真实应用测试环境 | 岗位发送与真实测试 registry/ControlClient 配合。 | 目标岗位实际收到请求并产生 run；无权身份被服务端拒绝。 |
| 真实应用测试环境 | 让 U13 消费同一真实流与历史。 | UI 块与普通文本同属一个会话；未额外建立传输或第二次 run。 |
| 外部 live | 在授权的真实模型/岗位宿主执行一次完整回合。 | 记录来源 head、实际目标与回执；缺服务或权限仅标本节点未验收。 |

施工后应提供以下本线命令；当前脚手架/测试文件尚未建立，下面是待建立的调用形态，未执行：

```sh
python -m unittest discover -s tests/features/target_role -p 'test_*.py'
npx playwright test tests/features/target_role
```

若 I0 已选定其他现有 runner，登记等价且实际可运行的命令、工作目录与环境变量名称；不为本文另造测试框架。外部 live 单列必要授权与服务条件，不在日志保存凭据。

## 9. 真依赖与并行边界

| 条件 | 本线实际要求 |
|---|---|
| `start_requires` | 固定 session/seat/dispatch 契约、拒绝结果与独占写集即可；U15/U02 页面完成不是启动条件。 |
| `integration_requires` | U07/I0 可信身份和流式同源挂载、U15 正式 seat 提供者、同线定向派发接点可用。 |
| `acceptance_requires` | 隔离真实 Hermes + ControlClient 宿主、可派发岗位与必要模型可用；群联合行为再组合 U02，U13 只消费事件。 |

- 其他前端页面未 `ACCEPTED` 不等于后端不可调用；冻结契约和 fixture 足够即可开始本线施工。
- 只阻塞缺少真实提供者的接线/验收节点。相同根因两轮没有新证据时报告最小解除条件，其余就绪工作继续。

## 10. 交付条件与结束标准

- 本节是后续功能交付标准；当前指导 PR 不勾选、不宣称功能完成。
- 上述承诺交互和分配的直接复用接线可在真实应用入口操作，刷新与回读符合权威状态。
- 必要 companion PR 与实际使用 head 已关联；保留原修复 owner 和已有可复用证据。
- 每份回执记录候选 SHA、环境层级、实际命令、expected / actual / evidence 和未验证边界；未执行验收不写 PASS。
- 完成本线及直接受影响检查，保留既有必需 CI；一次有范围审查集中返回问题，修复后仅检查差量和受影响路径。
- 不以禁用/隐藏承诺按钮、只读替代写动作、吞异常、skip 或弱化断言换取完成。
- 回退有意义提交；持久数据走兼容回退，已产生外部效果依据真实取消/补偿回执处理。
- 向 C0/I0 交付代码、接线需求、必要组合场景、证据位置和具体未验证部分；原完成定义满足后停止扩展。
