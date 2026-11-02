# UI26 架构与接口归属

## 边界

浏览器继续使用既有 Mimi 原生 HTML/CSS/JS 与 16 个生成式 UI 标签。lab 承担可运行 UI、薄浏览器适配和对接验证；Hermes 管会话、模型、工具与 run；AssistHub Core 管业务状态、权限约束和持久化；原工程控制宿主管 Worker 生命周期与回执。

I0 从固定原型原样导入，只拆页面壳、样式、领域挂载、action 分发和已明确的共享模块。前端展示模型可以映射后端数据，不能在 lab 复制一套领域业务权威。

## 共享路径

| Owner | 唯一负责内容 |
|---|---|
| I0 | 根入口、shell、公共样式、通用 HTTP/服务挂载、公共认证 middleware、依赖/CI、共享注册、Core 迁移顺序 |
| U01 | `web/shared/chat/session.js`、`stream.js`、`send.js`，唯一 Hermes 会话/SSE/发送桥 |
| U02 | `web/shared/chat/sides.js`，侧聊与群映射 |
| U03 / U04 | tracking 的 schedule / waiting 视图接线 |
| U06 | Feed 内容与稳定 content_id 来源 |
| U07 | 各来源认证 / 健康适配与可信 host/profile 接口；公共 middleware 由 I0 接入 |
| U09 | `web/shared/materials/`、`server/shared/materials.py`，MaterialRef 与原件/预览 |
| U13 | `web/shared/genui/`、`web/shared/genui-state.js`、`contracts/genui/blocks.json`；唯一手写 `web/shared/genui/catalog.js` |
| U14 | `contracts/genui/actions.json`，Button、App、纯文动作语义 |
| U15 | `contracts/seats.json`，稳定 seat_id 与可用性 / 权限字段 |
| U17 | Workshop monitor/workers 和 `server/shared/workshop_control.py` |
| U18 / U20 / U22 | Workshop tasks+collect / artifacts / quota 各自共享模块 |
| U26 | `prompts/genui/`、`tools/export-genui-catalog.mjs`，从 U13 目录导出注入说明 |

机器可读归属在 `docs/ownership.json`，各线具体允许写集在自己的 `task.json`。拟新增文件在施工前尚不存在，路径清单不代表已经实现。

## 11 项直接复用的接线归属

| 功能 ID | 功能 | 负责线 |
|---|---|---|
| `mimi_chat` | 主聊会话与消息流 | U01 |
| `mimi_side` | 侧聊创建、分叉与删除 | U02 |
| `mimi_waiting` | 等待回复与追踪状态 | U04 |
| `mimi_schedule` | 日程、每日计划与日历投影 | U03 |
| `links_preview` | 链接收取、原件与预览 | U09 |
| `workshop_overview` | 工坊总览与监控读接口 | U17 |
| `workshop_tasks` | 任务列表、依赖与阶段时间线 | U18 |
| `workshop_workers` | Worker 列表、搜索与执行详情 | U17 |
| `workshop_collect` | 收集 Worker 结果 | U18 |
| `workshop_quota` | 额度、容量与用量 | U22 |
| `workshop_artifacts` | 产物、运行结果与 GitHub 交付证据 | U20 |

这些复用项仍需要真实浏览器接线和行为验证，不另开 11 条工作线。22+3 的 25 个原功能加这 11 项正好覆盖原 36 项；U26 是额外的注入支撑。

## 会话与消息

优先接 Hermes 原生 session API。已检查的 Session chat stream 使用具名 SSE 事件，`assistant.delta` 增量、`assistant.completed.content` 权威全文、run terminal 结束。另一 Runs API 的 event 格式和终态字段不同，不能混用。中断、session rotation 和历史恢复按选定真实入口处理，不自行承诺 exactly-once 或无限重放。

提交前锁定目标 thread/session，异步完成后回写原会话；当前 view 切换不能移动消息。busy 导致拒绝发送时保留草稿。现有 dashboard gateway 会缓存整个上游响应且不是通用 chat proxy；不能直接用于流式透传。保持专用 frugal ingress 的既有隔离范围。

浏览器不持有后端 API key。可信身份、profile、允许的 session/seat 由宿主绑定；浏览器 display name 不能授权。公共 transport 挂载由 I0 提供，U07 提供源认证事实，U01 维护聊天事件处理。

## 生成式 UI

保留 Card、Row、Stat、Text、Slider、Choice、Checklist、Item、Table、Tr、Bars、Bar、If、Actions、Button、App 和已有受限表达式解释器。U13 将现有 renderer 从原型提取，消费 U01 消息事件，处理 UI block、增量、恢复和失败保持。`mimi-ui` 外层包裹是本项目拟定协议，须由 U13/U26 固定，不伪称 Hermes 自带格式。

U14 保持滑块/选择/勾选在本地状态中更新，Button.turn 用当前状态构造真实下一轮，copy 仅复制；App 保持既有 iframe 沙箱与高度桥，修复整条消息重绘导致 iframe 重启的问题。纯文渠道保留动作语义。

U26 用 Node exporter 导入 **唯一手写目录**，生成提示说明、必要属性、表达式边界、动作规则与有效例子，再附加到可信 instructions / ephemeral_system_prompt。不能覆盖已有 persona/tools，不能由用户文本伪造宿主能力，也不建立第二份手写 catalog 或新的 JS 解析器。

U13/U14/U26 可按同一契约并行施工，联合验收才依赖真实组合。最终用一个代表性真实模型输出证明注入→渲染→操作→下一轮；不将全模型评测或自动修复平台加为门禁。

## 新 Core 领域

U23 goals、U24 feed_state、U25 chat_feedback 的领域逻辑放 AssistHub Core。lab 只做路由、身份绑定和投影。复用 Core request 去重与版本规则。目标推进进入真实聊天，不伪造步骤完成；Feed 已读针对点击时明确集合；消息反馈绑定 owner/session/message，保存反馈不证明模型训练。

新迁移按 `core/assisthub_core/schema_v<N>.sql`、`store.py:MIGRATIONS`、`contracts.py:SCHEMA_VERSION` 的当前机制，I0 在实际集成时分配唯一版本。不要写旧 `db/migrations/`，不要在 26 分支预占 20/21/22。

## 并发依赖

| 关系 | 处理 |
|---|---|
| U01 / U02 / U15 | 先固定身份和 seat/group 契约可并行；最终验证真实定向发言与成员权限 |
| U09 → U10 | ASR 可先用稳定 MaterialRef fixture；真实验收依赖材料入口 |
| U06 → U24 | 状态 UI 可先写；真实状态关联依赖稳定 content_id |
| U13 / U14 / U26 | 单一 catalog 与动作/块契约；并行实现，联合链路验证 |
| U17 → U18–U21 | 控制适配单点；各线可直接基于已有后端原语开发，不等待 hold UI 先验收 |
| U03 与 U23/U24/U22 | 摘要消费真实业务投影；不以其他前端页面完成作为启动条件 |

30 天聚合如现有记录不足，应显示实际覆盖区间；不能等待 30 天才开发，也不能用零冒充完整历史。
