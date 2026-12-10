# U12 · 通知排队、投递与回执 · 施工指导

> 当前是施工指导 Draft。功能代码尚未实现，真实应用和外部 live 尚未验收；本文件不是完成回执。

- 分支：`feat/ui26-u12-notifications`；PR base：`main`。
- 本线任务卡：[task.json](task.json)。
- 功能承诺沿已审阅 UI26 设计；本文新增适配字段/接点均按 proposed 待施工实现。

## 1. 先读共用约束

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工顺序、最小差量、共享写入与跨仓协作。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：lab 薄适配、Hermes/Core/控制宿主的权威边界。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：fixture、真实应用、外部 live 与候选证据规则。
- [source-lock.json](../../../source-lock.json)：固定源码与特殊分支版本；与下列引用不符时报告具体差异。

## 2. 完整交付行为

- 保留消息与 Feed 的明确分享/通知入口，提供通知中心及持久已读状态；浏览或打开卡片不会自行外发。
- queued 只表示进入队列；sent、deduplicated、failed、rejected、delivery_unknown 按实际回执展示。
- 只有有效 remote ACK 能显示送达；缺回执、未知或本地成功日志不能替代远端收讫。
- 相同明确动作按 dedupe_key 合并；重试复用身份，未知结果不能盲目产生第二次外发。
- 已读状态与通知投递状态分开，按可信用户和 notification_id 持久化，刷新后恢复。

原任务卡验收：排队只显示 queued；失败、delivery_unknown 与 sent 分开；只有有效 remote ACK 显示送达；重复请求按 dedupe_key 合并，已读刷新后保留。

## 3. 固定源与准确复用点

| 固定源文件 | 现存符号/入口 | 版本边界 |
|---|---|---|
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `renderThread / mimiPanel`；动作 `share / mark-read` | UI 固定源；演示行为须替换真实接线 |
| [assisthub/adapters/notify/factory.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/notify/factory.py) | `get_notifier` | main |
| [assisthub/adapters/notify/outbox.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/notify/outbox.py) | `WecomOutboxNotifier` | main |
| [assisthub/deploy/hermes/plugins/wecom_outbox/consumer.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/plugins/wecom_outbox/consumer.py) | `OutboxConsumer` | main |
| [assisthub/adapters/notify/receipts.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/notify/receipts.py) | `read_receipt` | main |
| [assisthub/adapters/notify/receipts.py](https://github.com/mor765504-gif/assisthub/blob/dbb2856a91266847e2d4f10c726ed036f702a28b/adapters/notify/receipts.py) | `successful_receipt` | PR 369；open，未合入 main |

- get_notifier/WecomOutboxNotifier 提供已有队列接口，不提供已完整接通的浏览器通知中心。
- PR369 固定源增加 successful_receipt 的 remote_receipt_id 与 dedupe alias 校验；设计快照中不属于 main。
- 通知已读归 U12；Feed 内容已读/有用评价归 U24，不能共用一个本地 read 布尔值混淆对象。

## 4. 写集、唯一所有者与 companion PR

本线在 lab 的独占写路径：

- `web/features/notifications/`
- `server/features/notifications/`
- `tests/features/notifications/`

- 消费 U01 消息身份与 U07 来源/接收通道绑定；U24 的 Feed 状态保持独立权威，仅按内容引用联动显示。
- I0 唯一处理公共路由、认证、迁移编号及 CI；本线目录实现通知读模型、动作与状态投影。
- assisthub companion PR 在 adapters/notify/、deploy/hermes/plugins/wecom_outbox/ 补通知中心读模型和 read_at 持久化；复用 outbox/consumer，不新建第二发送队列。

共享文件变更给对应 owner 提供具体 patch/接口需求，由唯一 owner 接线；不通过复制实现绕开所有权。

## 5. 消费与产出契约

| 方向 | 最小内容 | 来源/规则 |
|---|---|---|
| 消费 | notification_id、outbox_id、原消息/内容引用 | 通知与排队条目建立稳定关系，不使用列表下标。 |
| 消费 | dedupe_key、目标通道、明确触发动作 | 凭据与目标授权由可信宿主校验。 |
| 消费 | receipt status、remote_receipt_id、duplicate_of | 沿现有 read_receipt/successful_receipt 的实际字段解释。 |
| 产出 | queued/投递状态/送达证明与来源时间 | 缺回执保留 unknown，不能凭 HTTP 2xx 推导送达。 |
| 拟新增 | 通知中心列表与用户 read_at 持久读写（proposed） | 具体服务入口待本线/I0 注册，不声称已有通知 CRUD 路由。 |
| 边界 | 外发去重与已读重试独立 | 重复标已读不重新投递；重查回执不创建通知。 |

这里的 proposed 是待实现的窄接点，不是已存在 HTTP API；编码时记录实际符号、字段与注册位置，不编造可调用路由。

## 6. 可执行施工步骤

1. **固定通知身份和状态。** 用原 outbox/receipt 样例冻结 notification 映射、dedupe alias、ACK 与 read_at 契约。

2. **补领域读模型和已读。** 在 assisthub 以原队列/回执建立通知投影，补可信用户的已读持久化；迁移交 I0 编号与注册。

3. **接前端入口与真实回执。** 分享/通知显式提交后展示 queued，回读 receipt；打开通知只更新已读，不重发。

4. **接严格送达判定。** 引用包含 PR369 修复的实际代码版本校验 remote ACK 和 alias；不只检查 receipt status 字符串。

5. **验证重复和恢复。** 同一动作重试、未知结果续查、刷新读回已读；真实通道就绪后验证代表性远端 ACK。

## 7. 必要验证与环境边界

| 层次 | 执行内容与可以证明的事实 |
|---|---|
| Fixture | 回放所有队列/receipt 状态、有效与无效 ACK、alias 链及 read_at，证明投影和去重处理。 |
| 真实应用测试环境 | 真实隔离 outbox、consumer、通知持久层与应用入口；用测试传输回执检验读写和重启恢复。 |
| 外部/目标宿主 live | 可用且已授权的实际通知通道返回 remote ACK；若宿主缺 PR369 对应修复或通道凭据，该项不能报通过。 |

至少证明下列行为，复用已有正确测试；不机械增加条数、覆盖率或全仓回归：

- 排队与 delivery_unknown 不显示送达；sent 缺有效 remote_receipt_id 不能显示已送达。
- deduplicated 只沿可验证 alias 对应原 ACK；错误目标或缺原回执不能继承成功。
- 同一 dedupe_key 重复提交不产生第二外发；UNKNOWN 续查保留原 outbox_id。
- 标已读后刷新/重新登录同一用户仍为已读；另一用户的状态不被覆盖，Feed 内容读状态不被串改。

测试数据、端口、临时目录/数据库按本线隔离；只跑本线和直接受影响路径及仓库既有必需 CI。

**命令状态：待施工实现。** 本 Draft 不提供虚构的启动或测试命令；I0 可运行壳就绪后，将实际命令、工作目录、环境变量名称和退出结果补入本线回执。
真实环境缺项记具体 ENVIRONMENT/BLOCKED；fixture 通过不能替代真实应用或外部 live 通过。

## 8. 开工、集成、验收条件

| 条件 | 本线真实依赖 |
|---|---|
| start_requires | notification/outbox/receipt/read_at 契约固定即可 fixture 开工，不等待通知通道上线。 |
| integration_requires | 原 outbox/consumer 可读、U07 可信通道绑定和本线读模型/已读 companion PR 完成接线。 |
| acceptance_requires | 严格送达需要包含 PR369 修复的测试宿主及有效 remote ACK；已读持久化必须通过真实应用入口。 |

跨线引用是接口/组合验收交点，不以另一条前端尚未 ACCEPTED 构造启动环；可用同版 fixture 先行施工。

## 9. 交付与停止条件

- 本线承诺行为完整保留；不隐藏原按钮、不改弱断言，也不引入无需求依据的平台/框架。
- 应用代码、契约、必要行为测试、真实后端 companion PR 与公共接线需求形成一个可核对变更组。
- 证据标明候选 head、环境层次、对象 ID、预期/实际、命令和输出引用；未执行项与具体阻塞单列。
- 记录实际 receipt 版本、通知/队列/ACK/已读映射证据及外部通道尚未执行项。
- 完成功能与直接边界复核后只修真实缺陷并补验受影响路径；不另加多轮审查或每线全仓测试。
- C0 更新唯一账本；单份指南或 Draft PR 发布不等于 CODE_INTEGRATED、RC_ACCEPTED 或生产部署。

**本次文档状态：** 仅依据已核验固定源编制施工包；尚未运行产品测试、尚未取得本线 live 证据。
