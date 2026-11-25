# VNext15-UI · Mimi D0 Visual & Interaction Polish

日期：2026-11-25。预置施工指引，只有用户明确启动后才执行；本文件提交不等于开始派工、批准部署、公开发行、付费请求或第三方授权。它不替代根 AGENTS、NEXT、VNext15 原控制/验收矩阵及原 run 账本。

## 1. 目标与边界

在现有 Swift/AppKit/WKWebView + HTML/CSS/JS 产品中完成品牌图标、MCP 能力中心视觉、GPT 式思考摘要与实时活动动画、搜索来源、工具调用及外部 Agent 进度呈现。交付实际产品界面，不交独立 demo 代替接线。不迁移 React/Electron、不引入第二个 UI 框架或事件总线、不重构已集成的后端，不新增与本轮无关的服务、数据库或设计文档。保留现有 GenUI 交互、人格、认证语义及产品范围。

开发仓：mor765504-gif/assisthub。目标集成分支：integration/vnext15-rc-20261124。已知代码候选 5025d3a3d05d9886a3f150b580111e229fc7c810；预置本文件前远端记录提交 229cc116874e6d4bf051f6dfc649bbc4b44e0142。启动时重新核对实际 HEAD、在途修复及本地独有变更，不回退到历史候选，不从旧 SHA 覆盖新代码。

先读 [根 AGENTS](../../../AGENTS.md)、[NEXT](../../program/NEXT.md)、[原 VNext15 CONTROL](../2026-11-24-vnext15/CONTROL.md)、[WORK_PACKAGES](../2026-11-24-vnext15/WORK_PACKAGES.md)、[ACCEPTANCE](../2026-11-24-vnext15/ACCEPTANCE.md)；如原计划文件只存在独立指引分支，使用固定提交 [bbd4bcb0a2f470188dfeec007a1e01d05762b46e](https://github.com/mor765504-gif/assisthub/tree/bbd4bcb0a2f470188dfeec007a1e01d05762b46e/docs/plans/2026-11-24-vnext15) 读取。继续使用原 VNext15 run/任务账本、期限、预算和回执，不重启原 C0，不新建并行进度账本，不取消真实 RC 验收。

## 2. 已决定的开源选型

| 项目 | 用途 | 复用方式 |
|---|---|---|
| [Lobe Icons](https://github.com/lobehub/lobe-icons) | 模型、Provider、外部 Agent | 按需静态 SVG |
| [TheSVG](https://github.com/glincker/thesvg) | MCP、应用、服务品牌 | 按需静态 SVG |
| [Lucide](https://github.com/lucide-icons/lucide) | 系统功能图标、通用回退 | 原生 SVG |
| [SVG Spinners](https://github.com/n3r4zzurr0/svg-spinners) | 执行与等待动画 | SVG/CSS |
| [AI Elements](https://github.com/vercel/ai-elements) | 思考摘要、搜索、工具与来源交互 | 移植实际组件设计与所需实现，不引入 React runtime |

AI Elements 参考组件：Shimmer、Reasoning、Chain of Thought、Tool、Sources。启动时核验仓库/组件实际可访问状态、固定采用的 commit、适用许可证与各素材来源；如上游迁移，追溯固定历史源码，不跟随未经审查的 HEAD。只引入必要素材和代码，保存相应许可/NOTICE 与来源清单。开源库许可不自动授权第三方商标；品牌素材缺失时使用适当通用图标，不阻塞主流程。不增加第六个主要依赖，国内缺失品牌可按官方素材使用规则补齐。

## 3. 席位与编排

本轮建议最多 5 席（计入原 run 的实际总容量，而非额外固定 5 席）：原 C0 1，施工 3，独立验收 1。现有 I0 如仍持有共享写集，由其接线，不新建第二个 I0/C0；协调和集成能力从原可用容量调配。

| 席位 | 任务 | 建议模型/档位 |
|---|---|---|
| C0 | 原总控；冻结接口、分配唯一写集、滚动集成、验收裁决 | Gemini Neon / 高 |
| UI01 | 图标系统、MCP 能力中心 | Gemini Hydrogen / 中 |
| UI02 | 动效与展示组件 | Gemini Neon / 高 |
| UI03 | 真实事件、聊天消息与活动状态接线 | Gemini Carbon / 高 |
| T01 | 独立验收，产品源码只读 | GPT Terra Fast（实际支持时 priority） |

型号简称为建议，按宿主实际 CLI ID、模型、档位、工作树与预算绑定并记录，不静默换模型。C0 是 Git/PR 与授权操作唯一权威，worker 仅在隔离 worktree 修改指定文件，不递归派工，不自行 merge/push，不跨写集。依原控制面唤醒、补位、交接及失败对账规则执行。三个施工包可立即并行；T01 在组件就绪即验收，不等待所有施工完成。

## 4. 工作包及写集

### UI01 · Brand Icons / Capability Center

- 读取实际 MCP、Skill、Provider、外部 Agent 目录，生成身份与图标映射，仅纳入实际需要的静态资源。AI 品牌优先 Lobe Icons，应用优先 TheSVG，系统功能用 Lucide。
- 图标解析顺序：可信且经校验的 MCP icons 元数据、本地品牌 SVG、已有可信缓存 Favicon、通用功能图标。远程素材按现有受控获取/缓存机制处理；不执行外部 SVG 脚本、外链或不可信 HTML，不把用户凭据或会话信息附带发送给第三方。无网络或素材缺失时有稳定回退，不为图标在启动时批量联网。
- 保留国内/国际双目录、五列快速点选及原认证队列；窄窗口合理降列。加入选中、取消、待授权、已连接、已失效、禁用状态的可辨识视觉。品牌图标保留原色，系统选择/交互使用既有中大紫主题；不改变认证状态机，不将目录存在等同于 READY。
- 主要写集：frontend/web/shell/capability-center.js、frontend/web/shared/capabilities/catalog.js；新增独立图标资源目录、解析模块、局部 CSS 与测试。实际资源放置路径由 C0 按现有打包规则冻结。
- 输出：可点选的产品能力中心、图标解析模块和素材/许可清单；测试覆盖双目录、缺失回退、认证状态与点击逻辑。

### UI02 · Native Activity Visuals / Motion

- 研究固定 AI Elements 的 Shimmer、Reasoning、Chain of Thought、Tool、Sources 源码，结合 SVG Spinners，以原生 HTML/CSS/JS 移植，不搬整个框架。
- 实现 Shimmer 文字渐变扫光，摘要折叠/展开与真实计时，搜索来源标签和 Favicon 渐次出现，运行/成功/失败/等待用户/取消/未知状态，步骤内容过渡、外部 Agent 活动动画和 GenUI 卡片插入/状态过渡。展示组件按 UI03 的数据更新，同一组件可更新和销毁，不积累定时器。
- 视觉参数初始建议：点击 120–180ms，展开折叠 180–250ms，淡入 150–200ms，Shimmer 1.8–2.4s，Spinner 0.9–1.2s。实际 WKWebView 上调整，不人为延迟正文或结果。深浅主题、prefers-reduced-motion、键盘/焦点、可读状态文本、滚动稳定性均保留。
- 主要写集：新增 frontend/web/shared/activity/ 纯展示模块、独立 activity CSS 与组件测试。若现有 GenUI renderer 共享写集有冲突，交 C0/I0 统一接线。不得修改 ChatSession、后端事件生产或工具调度。
- 输出：原生组件、动画 CSS/SVG、可在现有页面消费的更新/销毁接口。允许独立 fixture 预验收，不用 demo 替代实际产品。

### UI03 · Live Activity / Chat Wiring

- 读取 frontend/web/shared/chat/mimi-ui-events.js、session.js、send.js、实际消息渲染器和现有 Hermes Session SSE、mimi-ui/1、搜索/MCP/Skill/Orchestration/Browser Handoff 事件生产端。
- 复用真实事件展示思考摘要、记忆检索、网页搜索、来源读取、MCP、Skill、外部 Agent 委派/进度/结果、授权等待、任务恢复、完成/失败/取消。没有真实事件时仅显示已观察到的通用运行状态，不虚构阶段、站点、耗时、工具结果或进度。只显示可公开展示的模型摘要与真实活动，不从原始隐含推理或凭据拼接 UI 文案。
- 保持同一 session/run/activity 的稳定身份。并行工具调用可分组，同一调用更新原卡片；重放/重连幂等，历史恢复、切换会话、取消/失败后不残留 spinner，不把 unknown 当作完成。保留用户滚动位置、正在输入内容、GenUI feedback、Browser Handoff 原语义。
- 搜索来源使用实际站点域名和可展开来源列表；外部 Agent 使用实际身份/任务摘要/已观察状态；UI01 的图标解析与 UI02 的视觉组件由 I0 接线。已有事件充分时直接消费；缺少必要字段由 C0/I0 与实际 producer 最小兼容扩展，测试双方及真实消费，不另建事件协议或伪造活动。
- 主要写集：上述三个 chat 文件、经 C0 核实的实际消息渲染器和相关测试。新建活动投影/适配器可放 chat 独立模块，不能与 UI02 展示模块重叠。
- 输出：实际聊天会话中可操作的活动区域与状态投影、回放/重连/终止测试、真实 producer 缺口及最低必要修复。

## 5. 共享接口与集成顺序

C0/I0 启动时冻结最小接口，并收窄每包到精确文件级写集：

- UI01：resolveIcon(identity, options) -> 安全可渲染的图标资源或通用回退。
- UI02：renderActivity(activity, container) -> 可更新、销毁的显示实例（实际签名按现有组件规范确定）。
- UI03：以现有事件契约投影 activity 对象，建议最少 session_id、run_id、activity_id、type、title、status；provider、sources、started_at、finished_at 仅在确有数据时提供。状态/身份以真实契约为准，保留 unknown 和等待用户。
- 允许 UI01/UI02/UI03 用接口 fixtures 并行开发；fixtures 不证明端到端通过。
- 全局入口/import、共享 CSS（包括 frontend/web/styles/vnext15.css）、index、打包清单、跨包注册、producer 协议调整由 C0/I0 单写，核对发布提取包含静态资源。任何共享路径冲突先收窄写集，不允许两个 worker 同时修改同一文件。
- 独立叶子完成即集成；最终固定同一候选 SHA，组合检查 UI01→UI02/UI03 与 UI03→UI02，保留 VNext15 原有真实验收与回归证据。

## 6. T01 独立验收

Terra Fast 对产品源码只读。固定候选 SHA、实际工件、环境、主题、窗口尺寸、事件来源，逐项记录真实结果。验收不能增加未授权产品范围。

| 编号 | 必须观察 |
|---|---|
| UIV01 | 实际目录图标、本地回退、离线启动；国内/国际选择、五列布局/窄窗口、批量点选、授权状态与撤权保持正确。 |
| UIV02 | 浅/深色、Shimmer、Spinner、摘要折叠、来源标签、键盘/减少动态效果，无阻塞正文、持续布局跳动或永久计时。 |
| UIV03 | 实际 SSE 驱动活动变化；并行调用去重、失败、取消、等待授权、unknown、历史/重连/会话切换。 |
| UIV04 | 真实搜索来源、实际 MCP/Skill 与外部 Agent 事件按各已授权环境验证；没有相应真实环境时按原矩阵记录 NOT_RUN/UNVERIFIED，不能用合成数据宣布通过。 |
| UIV05 | 实际 Mac WKWebView 配对工件展示；GenUI 控件提交、结果与活动同时正确呈现；保存实际截图或短录屏及复现命令。 |
| UIV06 | 受影响的原 W09/SEAM-01/SEAM-04/SEAM-05 与发布提取/静态资源闭包回归；不降低原断言。 |

先组件、回放及跨接口 smoke，再实际产品场景；区分 fixture 与真实运行。遇缺陷反馈原 owner 修复，仅复验受影响节点与下游。按 AGENTS 原 receipt 字段记账：status、stage、expected、actual、evidence（command、exit、candidate、environment、time）、suspected_class、reproducibility、downstream_impact。未执行为 NOT_RUN，证据不足为 UNVERIFIED，真实断言执行为假才 FAIL。

## 7. 交付与回滚

- C0 归档固定集成 SHA、三个包的实际 diff/测试、素材来源和上游版本/许可、真实 Mac 截图或短录屏、Terra 回执、具体剩余缺陷和回滚方式；写入原账本和 NEXT，不建立第二套动态状态文件。
- 提交按有意义的可回滚变更组组织；原分支保留，不改 main、不强推、不建立 Tag/Release、不自行晋级 Mimi-Superagent。回滚本轮变更使用可审查 revert，不丢弃原 VNext15 成果。
- 本轮 CODE_INTEGRATED/UI 验收状态与原 RC_ACCEPTED/PRODUCTION_ACCEPTED 分开。已有 RC 真实模型、OAR、EgoLite、OAuth、脱敏请求、桌面运行等未关闭项继续独立执行；不因 UI 完成而关闭。保留现有真实验收修复，不将本轮变为新一轮全量建设。

## 8. 启动入口（给现有 C0）

用户明确启动后：读取本文件及原权威入口，核对现有 run、远端与本地工作树；冻结共享接口和精确写集，使用原账本立刻并行派 UI01/UI02/UI03，滚动接入 T01；可验收叶子立即测试，具体缺陷局部修复，最后固定候选并更新原状态记录。不要输出新的方案代替实际施工。
