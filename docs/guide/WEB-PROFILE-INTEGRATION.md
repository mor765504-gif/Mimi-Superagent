# 网页席位接入候选 / Web seat integration candidate

2026-11-04 · Tested frontend source `99250451e084308303cdfa9bfcbadb5517e01a5c`. **DRAFT integration; no deployment.** 配套 Core 产品基线 `c619120`，消费检查和报告到 `e21171e`；Core已通过上游PR456，部署仍单列。

Mimi/default 与维修/maint 现在通过当前登录身份和同一个 Core Store 创建、绑定、读取各自会话。创建前持久预留 SID；重试固定原 SID，明确404后可利用原生同ID原子创建恢复，避免 mark 后、POST 前崩溃永久卡住初始槽位。它不授权重放聊天或外部效果。未知结果、冲突和撤权均保持各自状态。

Mimi/default and Repair/maint now use current host identity and the same Core Store for session creation, binding and history. A durable reserved SID survives retries and a pre-send crash. Only an exact404 permits retrying native creation with that same ID; this does not authorize chat/effect replay. Unknown, conflict and revoked states remain distinct.

U01继续独占发送、SSE和草稿。运行回读绑定已授权会话，按其 profile 查询并核对结果所属路由；任意 run ID 不决定 profile。可信 lineage 验证支持同一 origin 下 A→B→C，旧边和外国会话不能认领。一席位历史失败不会阻止另一席位使用，也不会丢弃原草稿。

U01 remains the sole send/SSE/draft owner. Run readback uses an authorized session's profile and verifies the returned route. Verified lineage supports A→B→C with a stable origin. History failure on one seat does not block the other or discard drafts.

当前席位标题旁显示紧凑的中英文状态；原侧栏保留导航。会话已绑定与消息入口未配置分开呈现，只在需要时提供连接或回读重试。配置标志不冒充网络、模型、搜索或调度健康。窄屏、深色、切换语言、切席位和刷新保留草稿已检查。

The current seat header shows compact bilingual status. Session binding is distinct from message-entry configuration. Retry controls appear only when needed; configuration is not a model/search/intake health claim. Narrow/dark layouts, language and seat changes, reload and draft preservation were checked.

## 已验证 / Verified

- 总控复跑15项实际 HTTP/Core/协议替身检查，通过：当前身份、固定槽位、并发幂等、丢回执、Store重开、错误200不创建、撤权、lineage、分页原生消息校验、严格路由、精确最终请求字节及缺接入时拒绝。Coordinator reran15 focused tests successfully.
- 实际 Chrome20项通过：两个席位绑定/新建/刷新/草稿、中英/深色/窄屏、未配置入口、真实 ChatSender 流式结束后回读、default历史失败时maint继续使用、键盘重试及无额外初始槽位。Native HTTP/admission/provider responses are explicitly synthetic.
- 直接受影响的原 U01适配器6项通过；先前普通模式的草稿/发送及单条完整旧宿主聊天检查也通过。These are scoped regressions, not all-feature production acceptance.
- 八并发测试使用显式 backlog32 的测试监听器，仅证明已进入服务的请求共享同一预留，不证明默认服务器的八连接突发容量。

## 仍需完成 / Still required

本候选保持Draft，不能当作已接通生产：

1. C3真实原生接纳/执行器需接入实际 I0启动。复核已发现真实构造器 cwd/身份、旋转后恢复和撤权后内部 quiet 回收缺口，正在修复；现有替身通过不能覆盖这些问题。
2. C4需修复富交互消息的同 Store锁重入，并在最终提交/返回时校验同库路由授权。然后运行组合的 canonical U13实时消息与控件路径。当前浏览器证据只覆盖保存历史中的身份。
3. 群/侧聊、jobs/routines、审批和会话修改等路由族仍需要明确宿主策略，当前缺少策略时拒绝，不回退default。旧普通宿主模式保持原行为。
4. 全站中英、本机与VPS真实搜索/派工、三执行器回归、Mac壳及发布候选仍未由本包完成。

C3 needs actual startup composition and verified real-constructor, continuation and resource-release behavior. C4 needs the shared-Store locking and final authorization fence, followed by combined canonical live-message/control checks. Other native route families require explicit host policy. Full localization, live provider/intake acceptance, three-runner testing, Mac and release work remain open.

回退可移除可选 profile_config，保留原普通宿主；不要删除或降级已使用的 Core 路由与接纳记录。Rollback preserves the Core authority ledger.
