# VNext18 · 总施工合同：完整执行环境、统一主控与 Alpha 交付

> **下一阶段实际启动：** [EXECUTION_HANDOFF](EXECUTION_HANDOFF.md) 统一0级指令、#481/#482三方合流、既有32席滚动分工、全量增量合同、原失败复验及双仓交付。已有效主控移交直接继承；本说明不创建第二权威或宣称实施完成。


> **用户最新视觉基准：** 施工必须先读 [DESIGN_REFERENCE](DESIGN_REFERENCE.md) 与 [MOTION_REFERENCE](MOTION_REFERENCE.md)，查看仓内实际原图/关键帧预览；恢复中央悬浮整板和 iOS26 原生浮动玻璃/选中透镜，独立深色语义token，移除丸子可见UI及其素材依赖。旧指导中保留丸子/像素角色或补画表情的要求以此为准；不改Persona和业务能力。完整素材按 [assets/README](assets/README.md) 所列边界取得，实际视觉和真机验收仍NOT_RUN。
2026-11-28。PLANNED / NOT_RUN。此文件把本日用户明确决定与此前 V18 子计划合流；不宣称已施工。名称 VNext18 指 2026-11-28 这轮，不复活 10-18 历史 vNext18 run。

实际启动读 [START.md](START.md)，每席准入、写集/接口冻结及依赖见 [WORK_PACKAGES.md](WORK_PACKAGES.md)，滚动集成、交付门禁与故障回滚见 [INTEGRATION.md](INTEGRATION.md)。32 个逻辑席位沿用本文件总范围；上述文件是施工执行合同，不另建任务权威。

> **下一阶段用户新增目标（2026-11-28）：** [NEXT_STAGE.md](NEXT_STAGE.md) 是本 VNext18 的增量施工与验收合同，包含 Mac Confidential Workspace、原生服务与 0 级 API、支付、用户自有云电脑接入、图标组件库匹配、工坊组间讨论及跨窗口交接；[RELIABILITY.md](RELIABILITY.md) 为独立可靠性施工与验收合同，涵盖扩充题库、五模型真实同 Harness 对照、完整 MGRS 机制及故障回归。保留本轮已实现候选和有效证据；新增项全部 NOT_RUN，不另开 VNext19。新增 [UI_FIDELITY.md](UI_FIDELITY.md)，独立收敛跨端组件比例、恢复原细线派工动画并验收真实端到端状态映射。

## 1. 目标与用户决定

秘秘作为 0 级唯一入口与唯一工程主控（T0=C0=秘秘），固定 GPT 主控，优先复用本人已登录的官方 Codex 客户端/允许的订阅用量。由同一逻辑主控负责自主开发、7×24 自主维护、日常任务跟进；不增加负责转述的第二 C0，不在工程中动态切换主控，DeepSeek/GPT 原生 Harness 对照测试独立于控制权。Hermes 仅为继承/参考底座，允许直接修改或替换不符合产品目标的代码。真实旧 owner 移交前由原授权施工者完成 bootstrap，不能同时运行两个主控。

新增系统拆分（用户本日其他对话及本次提供的方案）：
- 不采用 Chromium 作为新 Mimi Browser 的正式内核；以 WPE WebKit 2.54 系列/WPEPlatform 为首选实现；完整 GUI 操作与语义/DOM/视觉感知并存。此处“不用插件”指不依赖逐网站插件/API 替代完整 GUI，不废弃已有产品 MCP/Skill/Plugin 生态。
- 成熟开源组件提供网页内核、虚拟化、远程 GUI、编解码、密码学；仅自主开发秘秘 Agent 特化感知/执行/持续委托、状态/权限/业务协议及实际必要适配。Lima 为本地 Linux VM 首选；仅在实际部署需要时接云端 QEMU/KVM/libvirt，不新增当前并行生产服务。已有 Cua Driver macOS 原生能力保留；VM 不允许自动逃回宿主。
- 无专用服务器时以用户授权的常在线本地宿主+Linux VM 提供执行连续性，手机/桌面是客户端；VM 可持久但不能让关闭/休眠/断电的 Mac 继续运行；手机不能作为永久虚拟机宿主。实际网络可达性按现有受权 ingress 或必要最小配对接入，常驻云端节点是部署选择，不是首版必买服务。
- 普通模式（低设备占用）/性能模式（利用本地算力优先优化呈现与交互延迟）两种，作用于图形呈现与资源策略，不改变当前浏览器/VM/账户/任务/权限，不自动切换执行宿主。与颜色、深浅外观、脑爆/学习模式独立。
- Mimi Vault 统一凭证管理，优先系统密钥库、本地受控协议、成熟 WebAuthn/Passkey 与密码学库；MGRS 决定何人何时在哪个范围使用凭证。用户明确授权范围内的 Cookie 导入及 GUI 操作可持续执行，当前 grant 有效不重复确认；超出账户/站点/动作/期限/预算或第三方要求交互时才接管/追加授权。不是把凭证交给模型或绕过网站验证。
- 同一 App 自由切换云雾蓝 #5C7CF6（默认原版）与静谧紫 #72246C（中大官方网页色），独立深浅。iOS TestFlight、九类动效、前端全面产品化清理、AI 信息甄别提示与隐私/支持/条款按原已确认文本，不让内部工程语言充斥用户界面。
- 既有 GenUI/真实交互、插件生态、个人工作环境迁移、学习和脑爆继续以真实用户工作流收敛，不重复建设已通过的能力；文件交付、图像/视频分析、现实 GUI 操作与已授权交易按实际支持范围验收。Jeon 模型训练、自建超大集群、支付清算基础设施不在 VNext18。

## 2. 固定依据与合同层级

- AssistHub #478 V17R 源码 `e252817c36253128622a8606dd32c2b31810a947`，Mimi-Superagent #26 配对候选；GitHub 实际状态 OPEN、未合并。最新读回 V17R CODE_INTEGRATED PASS，RC_ACCEPTED UNVERIFIED，PRODUCTION_ACCEPTED NOT_RUN。根 [AGENTS](../../../AGENTS.md) 的单 owner、预算、受权执行、独立验收、Git/发布规则及实际 [NEXT](../../program/NEXT.md) 继续有效；用户本日新决定仅替代旧的 T0/C0 分离、动态主控选型和坚持原样继承 Hermes 的部分。
- #479 固定指导 `245e0d5719d3ce35250d0d032f840af5a3ba449f`：[统一主控/维护合同](https://github.com/mor765504-gif/assisthub/blob/245e0d5719d3ce35250d0d032f840af5a3ba449f/docs/plans/2026-11-28-t0-maintenance/README.md)，包括 KB 771/1106/1402、24回归种子、22待复现风险及 T0-01–12。完整原始研究包此前找回，但实际工程宿主导入/收据仍待核实；不把 locator index 当原证据正文。
- 本 PR #480 其余 [移动端与双主题](README.md)、[MOTION](MOTION.md)、[TESTFLIGHT](TESTFLIGHT.md)、[RELEASE_READINESS](RELEASE_READINESS.md) 继续作为细化合同；此前 M01–M08 由下面统一 W 包覆盖，不能另开一套施工席位或独立总控。
- 新 [EXECUTION_RUNTIME](EXECUTION_RUNTIME.md) 定义 Browser/CU/VM/Vault 与现有工程接缝；[V18_ACCEPTANCE](V18_ACCEPTANCE.md) 汇总纵向门禁，不替代原有矩阵。MGRS #9（806f567436d3c5dbea264999cdca6bf57ab49649）是治理草案、尚未合并和完整离线验证；先核实当前规范及草案适用范围，产品实现留在私有工程仓，不将公开规范当运行时验收。
- 启动时先检查两兄弟计划 PR、V17R 实际最新候选、在途本地工作树与原账本；原授权 C0 以正常分支/PR 集成两份指导合同和实际源，核对新冲突并处理。禁止直接覆盖 main、强推、跨库盲同步；本次文档提交不启动 worker/host、合并或生产。

## 3. 32 席位容量规划

建议总逻辑席位 32（1统一 T0 + 24 W + 3 E + 4 T），允许滚动扩容。不是要求立即启动32个模型进程、32个 VM 或购买额外服务。沿用现有容量、预算与 launcher；D0 读真实 host/账本、活动 claims、模型/账号并发额度、RAM/CPU/磁盘/IO、网络、测试资源及授权。先独立 leaf 滚动派，实际可达时上调并发；低容量排队，预留 T0/验收席。物理 GUI 会话、账户、目标网站与同一写集不能并发冲突。施工/取证/验收模型与 effort/tier 由秘秘按真实宿主选择，固定 GPT 主控不参与动态选型。E/T 产品源码只读、测试工件隔离；T 席独立于同一变更实施者。下表角色为静态计划，不是已分派的活跃 worker。原 M01–08 不叠加。

| 席位 | 施工责任 | 起始写集/依赖（启动前根冻结具体文件） |
|---|---|---|
| T0 | 秘秘统一 GPT 工程主控；原权威移交、接口冻结、共享装配、Git、CI、发布、后续闭环 | 根 AGENTS/NEXT/实际账本；公共 schema、入口、注册、payload、release mapping 单 owner；未完成移交前原 C0 仅负责 bootstrap |
| W01 | GPT 官方登录/实际额度、固定模型调用与结构化决策接缝 | engineering/parallel_control/runners.py 与实际受权宿主适配；不复制账号凭据；先 T0-09 |
| W02 | T0=C0 admission/计划/派工/接管/持续工程状态 | engineering/parallel_control 现存控制端口、mimi_orchestration 计划/状态 seam；依赖 W01，旧 owner 移交 |
| W03 | KB、持续维护触发、故障聚类与永久回归 | #479 bootstrap、已有 routine/scheduler/receipt 引用；无第二调度权威 |
| W04 | V17R 真实失败根因收敛、恢复与 MCP/上下文/结果异常 | 原 27/5 轨迹、394 严格 MCP 发现不通过项、22风险与24种子；按确认根因拆精确写集，与 W03/E01 配合；允许同组后续滚动占用释放的 W 席 |
| W05 | WPEPlatform ARM64/x86_64 可重复最小 guest browser 构建 | 新受控 guest 浏览器适配/依赖锁；禁止为 WPE 附加 Chromium/CDP；D0 可先隔离 build |
| W06 | WPE browser transport、会话/Task Space、下载与持久 profile | adapters/browser_runtime/engine.py、profiles.py 的既有 authority 接缝；W05 合流 |
| W07 | AT-SPI/DOM/视觉感知、稳定引用和增量快照 | 新 observation 叶子/guest 语义适配；W05/W09 真树；不擅自读取秘密字段 |
| W08 | act/batch/verify 与 Browser Harness 特化 | 统一 Computer Use action 叶子与状态变化/实际结果验证；W06/W07，W16 授权 |
| W09 | Lima Linux Guest provisioning、持久盘/资源/环境生命周期 | deploy/mimi_cli/mimi_vm_runtime.py、mimi_environment.py 原 provider seam；native ARM64 起步 |
| W10 | Linux GUI 与现有 Mac Cua Driver 同一执行协议 | deploy/mimi_cli/native_gui_runtime.py、guest AT-SPI/Wayland 输入叶子；W09；无 host fallback |
| W11 | Selkies 真 capture/input/codec/串流，选定单一生产传输 | 固定版本、实际 Wayland/CPU/GPU 能力；W05/W09，先隔离试验 |
| W12 | 客户端本地呈现/低占用与性能模式 | 前端独立 GUI view/输入投影、Xpra/noVNC 行为参考；W11 接流；不新建第二 renderer |
| W13 | Guest/节点持续连接、跨端接管、文件安全传输与冷恢复 | 既有 BrowserHostService/NativeBrowserBridge/takeover/环境绑定；W06/W09/W10；共享写集由 T0 单写 |
| W14 | Mimi Vault 系统密钥库、Cookie/账号凭证引用与持久化 | adapters/plugin_gateway/security/credential_broker.py 及原凭证端口；库级 keyring/libsodium 选型；W16 合同 |
| W15 | Passkey/设备配对、登录/人工接管、密码输入及真实会话恢复 | 既有登录/接管端口，成熟 WebAuthn 验证库；W14/W16；第三方 Passkey 不冒充自有 RP |
| W16 | MGRS 统一授权/撤销/账户与作用域、隐私占位符接线 | HostAuthority、原 grant/RevocationFence、privacy_gateway；对 W08/W13/W14/W15 冻结权限合同 |
| W17 | GenUI/IUI 模型生成与四类状态、富界面/文本同态、普通续问 | V17M turn-context/plain-projector/renderer 既有接缝；不增加第二渲染器 |
| W18 | 个人环境迁移/MCP/Skills/Agent 账号真实使用；**导入与迁移选型与入口放置定案（2026-12-01 补充，PLANNED / NOT_RUN）**：复用上游 Hermes Agent Importers（固定版本实测 OpenClaw/Claude Code/Codex/Cursor/Grok Bot 等支持范围）+ LibreChat 原有解析器（ChatGPT/Claude 历史）+ Gemini Google Takeout 解析器 + 快速记忆导入（文本提取与分类）；迁移控制/去重/回滚由现有 V17M 承担。**规范入口与唯一组件**：主入口为 `设置 > 个性化 > 导入与迁移`（邻接 `记忆`；个性化排序：`自定义指令 / Custom Instructions` → `记忆 / Memory` → `导入与迁移 / Import and Migration`，副标题 `ChatGPT、Claude、Gemini 及其他智能体` / `ChatGPT, Claude, Gemini and other agents` → `交互偏好 / Interaction Preferences`）；仅保留两个快捷入口（首次启动配置完成模型与执行环境后、记忆管理内的「导入现有记忆 / Import existing memories」），三路由复用同一组件，**废止此前单独的「数据管理」入口**。**禁止与冻结边界**：能力中心与资料库不设导入入口、不新增一级导航、不改动已冻结 R2 布局。**四向内容去向**：导入对话→会话历史，附件→资料库（接 DSH 预览），长期记忆→记忆管理（Mimi 四层记忆，单库无第二套 DB），Skills 与 MCP→能力中心 | adapters/personal_migration、frontend/web/features/personal_migration、设置/个性化、记忆管理、资料库、会话历史、DSH 资源系统、能力中心；W14/W16；不把 GUI 无插件决定误用为废弃生态，不把待选来源名单当成已验收 |
| W19 | 脑爆/学习真实对话质量与概念学习依据 | mimi_tavern/learning domain 既有实现；保留同一会话，独立模式测试 |
| W20 | 端到端个人业务工作流：研究/视觉/视频、文档成果、GUI 操作和持续任务 | 使用既有 search/material/artifact/multimodal 接缝，缺能力按真实场景修；实际发送/支付受权并读回；依赖 W08/W17/W18 |
| W21 | iOS 原生宿主/构建、文件/分享/音频与移动布局 | M01/M04/M07 客户端部分；复用 UI26/GenUI，Xcode 实际环境 |
| W22 | 安全远程接入、跨设备会话恢复、通知及手机 T0 入口 | M02/M03/M04；与 W02/W13/W15 共用实际身份/状态，保留 loopback 安全；通知按 APNs 实际配置 |
| W23 | 双主题、九类动效及 GUI 呈现体验 | M05/M06；原 motion/activity/CSS/偏好，W12/W17 共享入口由 T0 单写 |
| W24 | 上架产品化清理、实际 TestFlight 与双仓配对发行/安装 | M07/M08；真实 build/签名/ASC 元数据与 payload/SBOM/许可、既有 Linux/Mac CI；依赖相应 W |
| E01 | 771 历史证据/真实失败轨迹/回归与适用性，缺陷归类 | 只读；原件哈希、失败 transition、已覆盖理由；W03/W04 逐项接收 |
| E02 | WPE/Lima/Selkies/Xpra 等版本、源码/许可、ARM64/GPU/兼容性证据与测量基线 | 只读源；隔离评测；不靠 README 宣称实际可用 |
| E03 | 账户/宿主/MGRS/第三方依赖/Apple 签名、真实业务任务与原生 IUI/学习研究回查 | 只读并脱敏；不索要私有密钥；真实授权与测试条件交 T0 |
| T01 | 主控、可靠性、独立新盲集、真实 crash/restart、故障闭环 | 只读产品源；T0-01–12、V17R H01–08 等 |
| T02 | Browser/GUI/VM/双呈现模式的性能、任务完成与恢复 | 只读产品源；隔离真实 WPE/Lima/Selkies 及 OSWorld/ego 对照 |
| T03 | Vault/MGRS、授权 Cookie/Passkey、撤权、跨身份/未知效果与隐私 | 只读产品源；隔离账户/测试站点，真实授权范围 |
| T04 | iOS/Mac/Web/GenUI/主题/动效/迁移/学习、真实签名与双仓发布 | 只读产品源；独立真机/真实端到端及发行回执 |

## 4. 并行波次与不可越过的接缝

D0 不重写已经有的模块。E01–03、W01、W05、W09、W11、W14 的隔离预研、W17/W19/W21/W23/W24 的现有源只读清点可同时开始，T 席先冻结断言。以原实际容量动态填充；W05/09/11 先证明最小 guest→画面→输入链，不等全部源调查完成。T0 单独冻结共享 authority、环境/任务身份、observation/action/receipt、credential/handoff 及前端投影接口。
D1 完成 W01 真实订阅 smoke 和 W02 原 owner 移交，**由同一秘秘主控接续**；W03/04 的故障链并行。W05/W09/W06/W10 合流，建立 WPE+Linux GUI 的实际最小路径，W14/16 固定授权后 W07/08/15 接入；W11/12/13 与实际 Guest/用户接管合流。现有 Browser/CUA 路径只在新路径验证后按目标切换，不保留双生产浏览器引擎。W21–24 首轮并行，TestFlight 首版不必等待全部视觉增强或新浏览器所有边缘网站通过；未就绪能力按真实状态处理，不伪造可用。
D2 统一主控推进三条真实用户路径：手机交代工程任务并持续交付；浏览器/GUI 使用已授权账号完成实际工作并能接管恢复；学习/研究/GenUI/文档成果跨端继续修改。固定候选、并行独立 T01–04，遇失败局部修复及下游复验。
D3 完成实际 TestFlight 版本、Mac/Linux 洁净安装、paired Mimi-Superagent、两仓真实 CI/回读及已有授权下的发布。V17R 残余 P11/P17/P19、Linux x64 installed-student、真实 OAR/Gemini/ffmpeg 等需求、盲测/重启证据缺口逐项处理，不因 iOS 内测可用即宣称完整 RC。
D4 启用通过 T0-01–12 的自主开发维护机制；已授权长期触发、按实际预算、原 run/ledger/checkpoint/UNKNOWN 对账继续。72h 新 Browser/VM soak 与 24h 主控观察可并行或从实际连续样本覆盖；不是让所有席位等候空跑。

## 5. 约束与交付
保留现有单权威工程/产品状态、现有业务接口、授权与恢复；依赖选择以可实测、许可适配、最小维护成本为准（导入与迁移确定复用 Hermes + LibreChat + Google Takeout 上游而非重写，必须固定上游版本、核验许可证并保留归属；沿用秘秘现有四层记忆与工作空间，不引入第二套数据库）。一个逻辑 GUI/Browser 运行时、一个 VM provider 管理入口、一个 Vault 业务 owner、一套权限、一个产品 renderer；允许不同平台适配器/多受权隔离实例，不按字面把 Apple WKWebView、测试基准或外部执行器算成第二 Agent browser engine。无未经证据支持的速度/内存/安全承诺；基准与对照公平。详细运行时、验收矩阵见子文件。仅固定用户目标和施工合同，所有新功能/真实门禁均 NOT_RUN，具体依赖 tag/commit/宿主容量/账号/授权/签名必须由实际施工确认；未实施或未实测项必须明确标注，不得以来源名单冒充已验收。
