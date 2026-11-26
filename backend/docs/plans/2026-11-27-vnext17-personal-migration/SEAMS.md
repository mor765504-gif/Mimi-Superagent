# V17M · Shared seams and authority

本文件是开工前置合同，字段为拟议语义；C0 开工时将其映射到真实既有结构和持久化机制，核对所有消费者再冻结实际 wire version。不得新增重复事实源。

## S1 · 可调用能力与单一宿主

W01 负责 Plugin Gateway 与 Hermes 工具目录接入。真实 tool schema、原始 provider/server/tool identity、installation/generation、当前主机/账户/profile/task scope、有效 grant 一起绑定。复用 CanonicalMcpManager、HostAuthority、CredentialBroker、RevocationFence。启用+探测+当前授权才进入可调用目录；禁用、撤权、更新、断线使旧代次不可调用。session-frozen capability 声明与动态工具可用性必须区分，不能只注入 plugins_summary 文案。工具调用经原宿主权威再检查，不能注册到静态 Core NAMED_TOOLS 绕权。
已观察字段错配：frontend/server/features/plugins/feature.py 保存 credential_ref，而 adapters/plugin_gateway/gateway.py 构造 MCP config 读取 credential_ref_id。统一为已有 broker 可验证引用，旧字段的兼容与冲突处理要有测试，禁止通过明文 token 传递。核验 grant/enable/probe 与重启恢复、CLI 新建 Gateway 的现状；管理和调用共享一个逻辑 owner，不能两端各自启动服务。cold hydration 不直接恢复 READY，必须重新探测/核验授权。C0 拥有产品 runtime 启动装配及跨宿主注入。
W02 导入器只使用公开的管理/配置端口；生成 proposal→用户审核→应用→探测的过程，保留已有 source/scope/alias/version，不写原客户端配置。W03 外部 Agent 共享工具只在其支持的协议与授权范围内接入，不将所有工具全局暴露。

## S2 · 执行器与原生续接

W03 拥有现有 ExecutionCatalog、ProcessBridge、ExecutorRouter、OAR adapter。ProcessProfile 明确 live_input=false、resume=false；OAR 已有 external_session_id、--resume 路径但当前 gateway 构造只传 native/process adapter。补适用路由与实例能力投影，保持 inference-only AGY 与实际 Agent 区别。执行绑定应包含可信 executor_ref、profile、工作目录/环境、attempt/native session 关系及真实能力；开始、读取、停止、补充、恢复均经原权威。取消回执、失联 UNKNOWN 和真实任务终态不同，禁止假续接或静默 fallback。允许不支持中途输入的执行器用明确的排队/停止重开方案，不伪称 steer 已消费。
W03 不负责新增聊天发送协议；从 W04 的当前对象上下文消费经过校验的材料/版本，成果走已有 ResultCapsule / MaterialRef 与 Activity。

## S3 · Turn Context（W04 主合同，W05 UI 生产者）

目标：让“按现在的安排继续”与点击按钮、普通打字、队列、运行中补充具有明确且一致的对象语义。拟议内部字段名 turn_context（最终由 C0 冻结）：仅包含最小必要的 typed locators，不信任浏览器提供的授权、raw host path 或任意 instructions：
- 来源：origin session、有效 native message path/branch、message_id、block_id、expected state revision / content generation、request key。
- 对象：已授权 MaterialRef / output_ref / source_ref / artifact version + checksum（适用时）、当前 task/ref；选择的对象优先，必要时当前工作对象，再其次当前路径最近的合格 assistant UI，非全历史快照。
- 状态：Core 服务端读取已确认状态；尚未确认草稿只在用户明确讨论草稿时作为未保存数据单列。界面可等待原 control queue flush/readback；状态冲突或失联时明确提示，不默默使用旧值。
- 模式：normal / brainstorm / study 为用户可改的帮助倾向，在接收时绑定当前回合，切换不新建会话、不重置任务。业务课程/探索状态由对应域持有；不把模式当成权限。
- 入队与中途引导：入队时冻结具体已确认值与对象版本、引用/授权元数据；执行时重新校验当前权限及对象可用性，不因后来 UI 改变自动修改任务。修改排队任务必须显式产生新修订。steer 只在 executor 真支持且回执确认时生效。
- Core 权威：server 通过已验证会话/分支、state revision、真实对象解析；使用已有 store/锁与事务，网络在锁外；不把模型猜测当作状态，不把 UI 状态写成长期记忆。UI/CLI 接口携带的是对象定位和版本，不是自授许可。旧请求缺字段应保持原行为；增加 schema/版本兼容测试。
现有证据：Button.turn 通过 ui26_actions.py 从权威块读取 state；gu_actions/feature.js 发 chat:feedback-note；target_role/feature.js 在 executeDirectTurn 消费一次性摘要。当前发送/队列接口白名单没有完整对象字段；队列和 steer 要一起纳入。保留原 feedback 的兼容行为，避免同一信息重复注入。Artifact follow-up 当前传输丰富 detail，main.js 主要消费 prompt_hint；新对象绑定经统一入口去重。

## S4 · Rich content 与可读投影

W06 提供共享、纯语义投影接口（基于 U13 规范块、confirmed state、作用域 refs、实际结果元数据；确切文件由 C0 分配）。复用 research/templates/artifacts 现有 plain converter，输出可理解值、选择、出处标题和链接、文件名/版本、未核验/失败语义及适用的可用动作；没有真实 ref 不补造。按任务只返回必要内容，避免转储原始 JSON、凭据或全部历史。不同视图可格式不同，但语义一致。W07 独占 renderer/catalog/validator/shared state/生成提示，将 W06 接口接入浏览器与 validate.mjs 的规范编译；W06 负责服务端 plain API / CLI 消费，不直接改 renderer.js。W05 绑定当前对象和动作请求不重写文本转换。历史未升级的块应可按旧协议读回。

## S5 · GenUI 增量扩展

W07 维护 mimi-ui/1 兼容性；如果新增标签/状态类型需要版本升级，由 C0 决定 schema 兼容与协商，不改变已存块解释。优先 Grid / fold or Tabs / text-number inputs / bounded read-only list and chart，按真实场景取舍；不为视觉效果引入无边界 eval、任意网络或原始 HTML 执行。结构和数据分别有明确更新；异步叶子 pending/resolved/failed，稳定 key/作用域/refs，晚到数据只更新有关节点；部分失败有可读 fallback。流式期间已有效局部控件可编辑草稿，实际 action 提交仍满足完成、版本与权威校验。生成指引对齐实际行为，区分文字、比较表、图、图片、控件、文件与工具结果。组件测试覆盖修改/复制/恢复/下一轮，真实模型评价另列。
原生研究只用可观察行为、公开归档及测试推导自身实现，不复制闭源 JS、内部组件协议或服务端行为假设。

## S6 · 思考与学习

W10 在现有主模型上下文/Persona 引导、会话侧记录中提供薄策略：明确任务直接答；真正缺信息才问具体问题；卡住或要求解释则换方式；开放探索提出少量可修正方向；适时整理并转任务。无强制循环、无额外每轮模型调用、无独立 mimi-air。使用已有原始消息定位/版本机制，区分用户原话、暂定解释、选定/搁置分支，临时假设不写长期记忆。用户反问、改口、拒绝分类时优先回应，允许自然语言和可选 GenUI 操作。
W09 拥有 learning_workflow 和 learning MCP：复用现有材料授权与核验；章节/概念级 read、assessment、mastery evidence 绑定 material hash/revision、outline revision、question、actual answer 或可回查受权引用；一次通过不代表全课掌握。修订大纲/材料变更或后来反证触发相应结论失效/重评，不删除历史。明确是否用户真实阅读/独立回答，生成讲义不算读完。W09 负责教学业务状态，W10 负责共用回应策略与探索记录，W04 负责 mode 传输，W05/W08 负责可见入口。

## Shared writes：C0 冻结路径与唯一 owner

C0：根入口与 feature registry，frontend/index.html，frontend/web/shell/main.js，shell/runtime.js，全局样式入口，deploy/mimi_cli/mimi_product_runtime.py，mimi_kernel.py，__main__.py，跨模块 host/app.py/ui26_host.py 装配，新增 schema 迁移编号，根文档/NEXT、Git 与来源锁；W11 可提交打包清单 proposal，C0 决定共享文件最终接线。
W01：plugin_gateway 除 verticals 和 W02 独立导入叶子、mimi_capabilities、server plugins 管理端、需要的 host 边界测试；W03 不碰这些。
W04：server target_role、ui26_actions、当前 run-control/queue server 和 Core 相关接口（先列确切文件）；W05：Web target_role、shared/chat、gu_actions/feature.js 及 Artifact/source 续作 action；与 W06 若涉及相同叶子文件，以 W05 为既有 UI 动作文件 owner，W06 用独立 helper/提交接线 patch 给 owner。
W06：独立 semantic helper + plain API、chat_cli.py 及独立测试；W07：catalog.js、renderer.js、validate.mjs、genui-state.js、gu_renderer/feature.js、gu_injection 生成合同；W05 需改变状态访问则使用 W07 提供的只读 port。
W08：shell/overview.js、prototype.js、capability-center.js、Web plugins/feature.js、对应 CSS；W02 的导入 UI 做独立 leaf，W08 挂载；W05 独占 composer 内部逻辑；W07 独占 GenUI 样式/控件。W09/W10 各自范围不得交叉写入 memory provider/learning/renderer。
W11：CI、发布工具与打包/回归测试（共享 manifest、payload 变动由 C0 串联）。各包只写自己新增专属 tests。实际路径或合同冲突先回 C0 缩小写集，独立任务不全局停工。
