# U14 · 生成式 UI 按钮、应用块与纯文降级 · 施工指导

> 当前是施工指导 Draft。功能代码尚未实现，真实应用和外部 live 尚未验收；本文件不是完成回执。

- 分支：`feat/ui26-u14-gu_actions`；PR base：`main`。
- 本线任务卡：[task.json](task.json)。
- 功能承诺沿已审阅 UI26 设计；本文新增适配字段/接点均按 proposed 待施工实现。

## 1. 先读共用约束

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工顺序、最小差量、共享写入与跨仓协作。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：lab 薄适配、Hermes/Core/控制宿主的权威边界。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：fixture、真实应用、外部 live 与候选证据规则。
- [source-lock.json](../../../source-lock.json)：固定源码与特殊分支版本；与下列引用不符时报告具体差异。

## 2. 完整交付行为

- 保留 Slider/Choice/Checklist 本地 S 修改，不为每次拖动调模型；Button.turn 在点击时使用当前状态形成下一轮普通用户消息。
- turn 始终绑定原 session/message/block 与 state revision，在途去重；页面切换、重复点击、未知响应不能造成串会话或盲目重发。
- Button.copy 只复制对应内容，不发送聊天消息；剪贴板失败显示真实结果，不先提示已复制。
- 保留 App sandbox iframe、受限 CSP 与高度通信；小工具不获得宿主工具权限，普通消息刷新不能意外重启其运行。
- 原始标记、控件状态与动作身份可恢复；纯文字投影保留实际可回复的 turn 含义和 copy 内容，不把按钮标题假装成命令。

原任务卡验收：turn 将当前状态绑定到原 session/message/block 并只发一次普通用户回合；copy 不发消息；App 无宿主工具权限；纯文包含可理解的真实动作含义，不能用标题冒充命令。

## 3. 固定源与准确复用点

| 固定源文件 | 现存符号/入口 | 版本边界 |
|---|---|---|
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `guDoc / guHTML / guPlain / guPlainText / guSrcHTML / send`；动作 `gu-btn / m-src / m-copy` | UI 固定源；演示行为须替换真实接线 |
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html#L1667) | `guDoc / guPlainText / gu-btn` | main；workshop-panel.html 与已核验源相同 |
| [hermes-agent/gateway/platforms/api_server.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server.py#L3311) | `_handle_session_chat / _handle_session_chat_stream` | 上游固定版本 |

- 源 gu-btn 直接读取动作并调用全局 send，需替换成绑定原会话的 U01 发送入口。
- 源 guPlain 的 Actions 仅输出按钮标题；本线必须补真实 turn 值与当前状态语义，不能把现有预览当已完成渠道降级。
- 原 guDoc 的 sandbox="allow-scripts" 没有同源权限；保留该隔离及 e.source 校验，不能给 App 传宿主 token。

## 4. 写集、唯一所有者与 companion PR

本线在 lab 的独占写路径：

- `web/features/gu_actions/`
- `server/features/gu_actions/`
- `tests/features/gu_actions/`
- `contracts/genui/actions.json`

- U14 唯一写入 contracts/genui/actions.json；U13 唯一写 catalog.js、blocks.json、renderer 与状态容器，本线通过其扩展接口接行为。
- U01 提供真实普通用户回合和会话历史；U26 从 U13 目录和本线动作契约导出说明，禁止另写第二目录或发送器。
- I0 注册公共入口；assisthub 的 deploy/hermes/ 同线 companion PR 只补动作 envelope/渠道纯文接点，不复制业务服务。
- U12 负责外发通知回执；纯文生成和浏览器预览不直接产生外发授权，也不能冒充实际渠道接收。

共享文件变更给对应 owner 提供具体 patch/接口需求，由唯一 owner 接线；不通过复制实现绕开所有权。

## 5. 消费与产出契约

| 方向 | 最小内容 | 来源/规则 |
|---|---|---|
| 消费 | session_id/message_id/block_id、catalog version、终态 gate | 来自 U01/U13；未完成或校验失败的块不可执行 turn。 |
| 消费 | 当前 S、state revision、动作 key 与已验证属性 | 点击时重新求值，发送所见状态，不使用旧渲染缓存值。 |
| 拟新增 | action envelope（proposed） | actions.json 冻结来源身份、turn/copy 类型、state revision、请求身份与结果。 |
| 产出 | turn 的普通用户回合、消息/run 回执 | 经 U01 发送，保持原有审批/工具链；未知结果先查询。 |
| 产出 | copy 结果、纯文字内容和可回复动作 | copy 无网络发送副作用；降级使用真实 turn 字符串和当前控件值。 |
| 边界 | App 高度/生命周期与状态保存 | 高度事件校验实际 iframe source；App 没有宿主执行能力，保存经 U13 状态端口。 |

这里的 proposed 是待实现的窄接点，不是已存在 HTTP API；编码时记录实际符号、字段与注册位置，不编造可调用路由。

## 6. 可执行施工步骤

1. **冻结动作和状态引用。** 与 U13/U01 固定 action envelope、state revision、原会话绑定和 gate；冲突的 turn/copy 声明明确诊断语义。

2. **接当前状态下一轮。** 提取 gu-btn/本地控件事件；点击时求值并调用 U01 send，在途去重，保留未知结果的请求身份。

3. **接复制与恢复。** 按真实剪贴板结果反馈；通过 U13 保存当前 S/引用，刷新后动作仍绑定原块和会话。

4. **保持 App 生命周期。** 保留 guDoc/iframe/CSP/高度处理；与 U13 约定稳定节点 patch，验证聊天更新和控件变化不重建 App。

5. **补渠道纯文闭环。** 修正 guPlain/guPlainText 的动作说明；经真实渠道适配输出代表性内容，与 U12 回执联调后记录证据。

## 7. 必要验证与环境边界

| 层次 | 执行内容与可以证明的事实 |
|---|---|
| Fixture | stub send 与剪贴板覆盖当前状态求值、在途去重、失败/未知、纯文动作；只证明局部交互。 |
| 真实应用测试环境 | 真实会话发送与历史、浏览器控件/iframe/剪贴板和同源服务；修改状态后点击并刷新验证原会话归属。 |
| 外部/目标宿主 live | 与 U26/U13 完成真实生成和下一轮；渠道外发仅在已授权测试通道验证，预览不能代替远端接收。 |

至少证明下列行为，复用已有正确测试；不机械增加条数、覆盖率或全仓回归：

- 改 Slider/Choice/Checklist 后点 turn，下一轮携带修改后的值且归属原 session/message/block；连点只提交一次。
- copy 不调用 send，复制失败如实提示；未知 turn 结果先回读，不自动再发一条用户消息。
- 刷新后状态/动作身份恢复；切换会话不会把原卡片按钮发送到新会话。
- App 的 iframe 仍无同源/宿主工具权限；伪造高度事件不生效，普通重绘不重启计时等小工具。
- 纯文保留真实可回复 turn 文字与当前值；copy 内容和 App 说明可理解，未提供的动作不被凭空许诺。

测试数据、端口、临时目录/数据库按本线隔离；只跑本线和直接受影响路径及仓库既有必需 CI。

**命令状态：待施工实现。** 本 Draft 不提供虚构的启动或测试命令；I0 可运行壳就绪后，将实际命令、工作目录、环境变量名称和退出结果补入本线回执。
真实环境缺项记具体 ENVIRONMENT/BLOCKED；fixture 通过不能替代真实应用或外部 live 通过。

## 8. 开工、集成、验收条件

| 条件 | 本线真实依赖 |
|---|---|
| start_requires | catalog、blocks、action envelope 和 stub send 冻结后可独立开发；不等待模型 live。 |
| integration_requires | U13 renderer/state/gate、U01 普通发送和历史、渠道适配及本线 companion 接点可用。 |
| acceptance_requires | 同一候选真实生成后改状态并回发下一轮；必要渠道项有真实接收证据，App 隔离和稳定性在浏览器证明。 |

跨线引用是接口/组合验收交点，不以另一条前端尚未 ACCEPTED 构造启动环；可用同版 fixture 先行施工。

## 9. 交付与停止条件

- 本线承诺行为完整保留；不隐藏原按钮、不改弱断言，也不引入无需求依据的平台/框架。
- 应用代码、契约、必要行为测试、真实后端 companion PR 与公共接线需求形成一个可核对变更组。
- 证据标明候选 head、环境层次、对象 ID、预期/实际、命令和输出引用；未执行项与具体阻塞单列。
- 交出 actions.json 版本、控件→turn 的原/新值证据、App 生命周期结果与渠道纯文样例。
- 完成功能与直接边界复核后只修真实缺陷并补验受影响路径；不另加多轮审查或每线全仓测试。
- C0 更新唯一账本；单份指南或 Draft PR 发布不等于 CODE_INTEGRATED、RC_ACCEPTED 或生产部署。

**本次文档状态：** 仅依据已核验固定源编制施工包；尚未运行产品测试、尚未取得本线 live 证据。
