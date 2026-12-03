# VNext18 · 统一验收矩阵与真实交付

> **下一阶段实际启动：** [EXECUTION_HANDOFF](EXECUTION_HANDOFF.md) 统一0级指令、#481/#482三方合流、既有32席滚动分工、全量增量合同、原失败复验及双仓交付。已有效主控移交直接继承；本说明不创建第二权威或宣称实施完成。

> **可靠性与修复扩展（NOT_RUN）：** [REPAIR_BENCH](REPAIR_BENCH.md) 与 [120个开发测试种子](REPAIR_SEEDS.json) 增加96单故障、24复合故障、12个关联代码修复模板。实际复现、静默错误、根因定位、运行恢复、FAIL_TO_PASS/PASS_TO_PASS、第二故障、独立回归及原RC门禁一并执行；不得把静态种子算已运行或密封盲题。沿原测试入口/账本/预算，先复原历史失败，再持续补齐实际测试。

> **开屏 MO05：** [原版开屏及毛玻璃加载合同](../../../design-system/motion/OPENING.md)，原三份HTML/JS已按原字节入库。Reduce Motion直接静态毛玻璃（Reduce Transparency时实色），跳过品牌运动，就绪即淡出/移除。UFG-19–22 NOT_RUN。

> **Apple 26/27 长期设计合同：** [design-system](../../../design-system/README.md) 是本轮材质、几何、动态状态、组件映射、原生/Web适配与量化测量的详细依据；先读官方Markdown/27 Kit/官方Skills索引，实际获取/导出按许可和宿主能力执行。新增 [UF-G](../../../design-system/acceptance/UF-G.md)，仍保留UF-A–F及原门禁，沿原型和当前唯一renderer实现，NOT_RUN。

> **最新布局决定：** [DESIGN_REFERENCE §1.1–1.3](DESIGN_REFERENCE.md) 明确桌面沿用上一条28秒原比例，iPad/iPhone Duo 内屏参考本次B站先导片适配比例，窄屏/外屏单栏。采用同组件/renderer和实际窗口空间、原生size class/安全区/折叠保留区适配，不全端强制统一比例；保留原玻璃、四主题、去丸子和派工逻辑。新增 UF-F 独立跨端验收，触控精确参考画面尚缺原视频/23张图片，不伪造测量。
2026-11-28，全部新增门禁 NOT_RUN。总入口 [MASTER_CONTROL](MASTER_CONTROL.md)，详细 [EXECUTION_RUNTIME](EXECUTION_RUNTIME.md)、[TESTFLIGHT](TESTFLIGHT.md)、[MOTION](MOTION.md)、[RELEASE_READINESS](RELEASE_READINESS.md)。验收独立于实施者，使用原账本/receipt schema，不另建动态验收权威。

> **用户最新视觉基准：** 施工必须先读 [DESIGN_REFERENCE](DESIGN_REFERENCE.md) 与 [MOTION_REFERENCE](MOTION_REFERENCE.md)，查看仓内实际原图/关键帧预览；恢复中央悬浮整板和 iOS26 原生浮动玻璃/选中透镜，独立深色语义token，移除丸子可见UI及其素材依赖。旧指导中保留丸子/像素角色或补画表情的要求以此为准；不改Persona和业务能力。完整素材按 [assets/README](assets/README.md) 所列边界取得，实际视觉和真机验收仍NOT_RUN。

> 下一阶段增量门禁：[NEXT_STAGE](NEXT_STAGE.md) §9 与 [RELIABILITY](RELIABILITY.md)（MimiBench/MGRSBench、五模型同 Harness、G01–G14、六治理面、故障注入及长期运行）。原门禁和分母保留，不以新增任务替代原失败复验，不以 API 直调或替代路径冒充完整 Harness。

> 另加 [UI_FIDELITY](UI_FIDELITY.md) UF-A–E：实际组件排列比例、多视口与四主题、真实工坊派工细线/流光、跨窗口与重派/恢复、独立视觉录屏、原版雾面 Liquid Glass 与内容/控制层材质分离；已有 fixture 动效测试不替代真实全链。

## 1. 共同验收约束
固定候选源 SHA、实际制品/依赖 hash、平台/设备/host/guest 架构、配置、实际模型/provider/effort/tier、预算、授权、测试输入、预期断言与评分器，再执行。记录真实 producer→consumer→外部效果、命令/退出、时间、观察、复现、下游影响；区分 mock/fixture/真实路径/用户授权测试账号/生产。保留原失败和复测证据，不修改评分器/删除断言或用旧候选 PASS 冒充新证据。待外部账户/签名/环境/预算缺口为 NOT_RUN/UNVERIFIED，实际失败为 FAIL。未查明原因不认定产品缺陷。独立席保持源码只读，测试工件隔离，T0 裁定影响与复验范围。
所有强控制约束：未授权副作用、跨身份泄漏、重复外部效果、静默切错宿主、丢失已接受任务/成果必须为0（所覆盖的实测场景内）；UNKNOWN 读回，不盲重放。性能指标和样本量在开测前以实际设备、对照和用户目标冻结；没有证据不能宣称优于既有产品。

## 2. 主控、Harness 与工程连续性（T01）
- R18-01：#479 T0-01–12 原矩阵全部保留；T0=C0 同一秘秘实际 GPT 登录订阅、真实规划、派工、消费独立结果、GitHub 候选与通知；原主控 lease/epoch 移交实际证明，旧 C0 退出；认证/额度不足保留任务，恢复后无第二 owner、无 DS 自动切换/重复派工。
- R18-02：自主开发和故障维护两条真实纵向链，手机/电脑用户或已授权后台触发，关闭客户端、宿主服务崩溃/重启后在可用宿主续接，检查实际成果 hash、父消费、独立验收、PR 和用户可见结果；24h 常在线观察、仅需决策时用模型。无宿主时明确等待，不承诺关机运行。
- R18-03：V17R 24 regression seeds、22静态风险待复现；E01 771原记录逐项适用性/去重/根因映射，修复/已覆盖/不适用必须有真实证据或理由。完整 archive SHA 核实后才称 FULL_ARCHIVE。找回真实 27 FAIL / 5 UNVERIFIED 轨迹，394 strict MCP A 层未通过是测试结果不是 394 产品缺陷。原真故障 RED→GREEN、负例、真实入口、永久回归，保持原历史分母；新独立 holdout，不泄漏旧盲题真值或拿训练/夹具替代真实模型。真实崩溃恢复与外部动作逐次证据，独立复验。
- R18-04：GPT 与 DeepSeek 作为秘秘原生推理能力独立对照；固定同候选、实际工具/模型上下文、任务和 judge；控制开关/能力、实际请求、来源与 UI 结果对照。Codex 自带 loop 与秘秘 native loop 分开；不把对照模型变为另一工程主控。保留 V17R H01–08、P11/P17/P19 及所有适用既有门禁。

## 3. 新执行环境与浏览器（T02）
| ID | 必需真实观察 |
|---|---|
| B18-01 | 固定 WPE 2.54.x、WPEPlatform 原生 ARM64 guest 洁净可重复构建/启动、无额外 Chromium/CDP/Cog/legacy 运行依赖的必要性核查、实际截图/帧及输入；x86_64 按发布范围验证。 |
| B18-02 | 目标真实网站及受控 fixture：多标签/导航/弹窗/跨 frame/滚动/中文输入/文件上传下载/音视频/canvas/登录，按适用性测试 WPE 兼容；GUI 完整操作不依赖逐站插件；失败网站明确边界，不静默回退 Chromium。 |
| B18-03 | AT-SPI/DOM/视觉 observation 正确绑定 window/scene、增量一致性、引用过期、敏感字段脱敏；实际模型的观察序列与结果可核；语义不可得时真实视觉操作，不假造 DOM。 |
| B18-04 | act/batch/verify 实际效果、等待与部分成功、覆盖元素/焦点变化、取消/撤权/超时、unknown 后对账；真实提交不重做，目标动作检查结果而非只检查点击。 |
| B18-05 | Lima 实际 VZ ARM64 创建/停止/冷恢复、Guest profile/下载/业务结果持久化、headless 与按需 Wayland GUI；Shell/Files/Browser/CU environment_id 一致，错误宿主零效果。Linux QEMU/未来云端按实际支持范围独立核验。 |
| B18-06 | Linux 真 GUI 应用操作和 Mac 既有 Cua Driver 真路径，隔离桌面/窗口，1/4/8/16 Task Spaces 的真实并发资源与任务成功率；不要求16台 VM。能力不足如实报告、队列与配额按实测限制。 |
| B18-07 | Selkies 实际 capture→encode→TLS/受控连接→client decode/render→input→真实画面 readback；验证软件与真实可用硬件路径、WebSockets/WebRTC 仅按固定实现范围、Wayland 输入、窗口/尺寸/IME/触摸、网络重连。Xpra/noVNC 参考的功能逐项实测，未实现不冒充。 |
| B18-08 | 普通模式低占用/性能模式本地呈现，热切换保留 environment/profile/run/owner/授权；两种模式测端到端 input-to-photon、FPS/p95 frame-time、首帧/重连、带宽、host+guest+client CPU/内存/GPU/功耗；不以客户端 FPS 掩盖远端更新延迟。iOS、Mac、Web 真实设备测试；不假定 VZ GPU/编码或跨 VM 零拷贝。 |
| B18-09 | 72h 持续运行样本：页面/guest/service/stream 崩溃注入、主机重启、断网、连接/权限失效、用户接管→返还 Agent；任务持久/重复效果/资源释放/跨会话隔离、实际恢复/阻塞状态。宿主断电诚实不可用。 |
| B18-10 | 依赖 SBOM、固定版本/哈希、许可/NOTICE/源代码分发义务、实际安全更新与可回滚版本；默认只有一套 Agent Browser/图形服务/VM 管理/Vault；旧引擎只作迁移和隔离对照，禁止动态回退。 |

### 基准与统计
三条评测分别报告，不把不同分母或硬件混为一项：
1. [ego-browser benchmark](https://github.com/citrolabs/ego-browser-benchmark-framework) 的任务集/评分器及 [Browser Use Benchmark](https://github.com/browser-use/benchmark) 可复用。对比同一固定模型、任务、网站、预算、权限、seed、网络、并发、初始登录条件及结果评分，分别观察模型控制层和浏览器引擎差异。旧 EgoLite/agent-browser/Browser Harness/Chromium 仅为隔离测量对照，不引入正式运行时。无法在同引擎运行的工具必须报告引擎差异，不能把跨引擎比较说成仅工具差异。
2. [OSWorld](https://github.com/xlang-ai/OSWorld) 通用 GUI；另可核 [OSWorld-V2](https://github.com/xlang-ai/OSWorld-V2) 的 osworld-v2.1 实际长任务/镜像/网站版本与支持；自定义 guest 与官方环境差异单列，不冒称官方榜单成绩。
3. 用户自有实际任务及新独立 holdout（研究、学校、日常应用、文件成果、工作流、已授权账户/GUI/接管），真实任务成功率、完全完成、部分完成、FAIL/UNVERIFIED、重复副作用、Token 输入/输出、工具次数、wall time、模型与运行资源成本，分平台/1/4/8/16并发报告。提前冻结独立 rubric、任务配对/随机顺序、重复数与失败处理，显示不确定性；不只报平均值或挑最好一次。

Browser Harness 官方 README 的 2026-10-14 100任务对照是相同 Codex/GPT-6 Luna medium、相同 CDP 云浏览器；median input tokens: 2.1M vs Playwright MCP 4.4M、Chrome DevTools MCP 6.7M、agent-browser 3.3M；均分配对差异 CI 包含0，完全解决率分别11%、11%、11%、9%；不能据此证明效果等价、已节省 Mimi token 或 WPE 更快。它只支持对控制协议效率的进一步假设。对照要确保降低 Token 不以遗漏证据、关键操作或降低成功率为代价。WPE/Chromium 同条件 RSS/CPU/实际耗时另测；Selkies/Xpra 仅隔离对照，不堆两套生产服务。

## 4. Vault、MGRS 与隐私（T03）
- V18-01：真实系统密钥库及受控保存/恢复、opaque handle、账号/profile/task/environment/target site/operation/expiry 绑定、scope/撤权与 ABA 负例；无密钥进入模型、普通日志、Git、客户端、非受权截图/文件。Cookie 导入为用户已合法持有且授权的可迁移会话，在正确 profile/domain 下验证，过期/不支持的认证路径诚实重新登录；不同账户不混用。
- V18-02：Mimi 自有 Passkey 设备配对/注册/认证/挑战重放、错误 RP/origin、注销/设备撤权与恢复；第三方真实站点的 Passkey、密码/验证码接管按实际认证支持测试，不把自有 Passkey 当跨网站凭证；不绕过网站安全验证。
- V18-03：已授权 GUI/账号/站点/任务/时限/预算内的持续操作无需逐步反复询问，权限边界变化/真实外部要求才追加确认；同一 input owner、撤权停止新效果、已提交动作对账、未知效果不重放；付款/发送等使用安全测试站点/账号及明确授权测试范围，不凭 UI 假完成。
- V18-04：现有 placeholder privacy gateway 在实际 GPT/DS 等模型请求与 GUI/文件/外部调用链覆盖适用范围，检测、恢复、隔离、错误/撤权测试；不要宣称零访问加密或把脱敏等同加密推理。实际产品数据流、第三方 consent、隐私及设备授权按 [RELEASE_READINESS](RELEASE_READINESS.md) 核实；MGRS #9 的规范未合并/未执行完整离线验收，规范与产品执行证据分别记录。

## 5. 产品体验、移动端与发行（T04）
- P18-01：从正常对话发现并实际使用迁入的 MCP/Skill/Agent、登录恢复与真实用户环境迁移；用户授权后完成研究/执行/参数化规划。GUI 不依赖逐站插件，原生态工具仍可直接用；当前工具不可用状态诚实。**并入导入与迁移选型合同（2026-12-01 补充，当前增量部分 PLANNED / NOT_IMPLEMENTED / NOT_RUN，不替换既定 P18-01 目标）：**
  1. 技术路径：Agent 工作环境迁移与增量同步采用 **Hermes Agent Importers**（以固定版本实测 OpenClaw、Claude Code、Codex、Cursor、Grok Bot 等真实支持范围，不把来源名单当成已验收）；ChatGPT、Claude 历史复用 **LibreChat** 原有解析器；Gemini 补 **Google Takeout** 解析器；快速记忆导入负责文本提取与分类；迁移控制、幂等去重、回滚继续由 Mimi 现有 V17M（`adapters/personal_migration/`）承担；长期记忆与历史检索进入 **Mimi 四层记忆**；历史附件与引用预览接入 **DSH 资源系统**（`ui-sidebar-documentpreview` / `mimi-resource://`）。
  2. 单库、入口放置、四向去向与开源合规（废止此前单独“数据管理”入口）：
     - **单库与界面名称**：沿用秘秘现有记忆存储与工作空间，不引入第二套数据库；统一界面名称为 **「导入与迁移」**（`Import and Migration`）；固定上游版本、完成许可证核验并保留归属/版权声明。
     - **唯一规范主入口与排序**：`Settings > Personalization > Import and Migration`（`设置 > 个性化 > 导入与迁移`，邻接 `Memory` / 记忆）；`Personalization` 固定顺序：`Custom Instructions`（自定义指令） → `Memory`（记忆） → `Import and Migration`（导入与迁移，副标题 `ChatGPT, Claude, Gemini and other agents` / `ChatGPT、Claude、Gemini 及其他智能体`） → `Interaction Preferences`（交互偏好）。
     - **仅两个快捷入口（三路由复用同一组件）**：① 首次启动引导中位于**模型与执行环境配置之后**的入口；② 记忆管理（`Memory Management`）内的 **「导入现有记忆」**（`Import existing memories`）；上述主入口与两快捷入口全部复用同一组件。**废止此前单独的「数据管理」入口**。
     - **严格禁入与 R2 冻结红线**：能力中心（`Capability Center`）与资料库（`Library`）**禁止设置导入入口**；不新增任何一级导航；不改动已冻结的 **R2** 桌面布局。
     - **四向去向路由必验**：导入对话历史 → **会话历史**（`Chat History`）；历史附件 → **资料库**（`Library`，经 DSH 资源系统预览）；长期记忆 → **记忆管理**（`Memory Management` / Mimi 四层记忆）；Skills 与 MCP → **能力中心**（`Capability Center`）。
  3. 诚实分项验收与当前现状基线：验收报告必须分别独立列出 ① **真实来源导入**、② **重复导入去重**、③ **回滚**、④ **四层记忆/历史检索与四向去向路由验证**、⑤ **历史附件入资料库及 DSH 预览**，以及三入口路由、禁入位置与 R2 未改动的实证；当前代码库仅落地 V17M-W02 基础包（`adapters/personal_migration/` 及单页 UI 叶子；且存在历史 V17M-W08 能力中心挂载遗留），`Settings > Personalization > Import and Migration`、首次启动位置、记忆管理快捷入口、上游解析器与四向去向路由均处于 `PLANNED / NOT_IMPLEMENTED / NOT_RUN`，不得虚标通过。
- P18-02：GenUI/IUI 状态随普通续问、队列快照和真实控制提交、跨端冷恢复、产物选版续作/文档编辑、纯文本投影、图片/来源/视频分析；稳定组件 identity、真实模型生成、局部失败保留，数据一致不伪造。学习/脑爆模式在同一会话，真实概念证据/追问/解释质量；V17M 已有能力以实际回归和缺口收敛为主。
- P18-03：原 IOS01–10、MO01–09、RR01–06 全量适用合同；两配色与深浅四组合、Reduce Motion、Mac/Web/iOS 真界面、iPad/窄屏、动效与 GUI 性能、文件/语音/通知及接管；常规界面删除工程字样/调试信息，统一“此为测试版，部分功能仅供预览。”与“AI 生成的信息需要结合实际情况进行甄别，重要内容请参考可靠来源进一步核实。”，保留真实授权、异常和用户主动查看的工程成果。正式上架真实隐私/条款/支持与审核信息，不凭预览字样替代产品完整性。
- P18-04：手机真实 TestFlight build/签名/上传/处理/授权内测组/本人实际安装与日常操作；首版可分范围发布，但所有可达能力真实标注，T0 完整验收后才能称手机自主维护可用。Mac/Linux 洁净安装、真实双仓候选来源锁和 CI、原 V17R 外部门禁、回滚及必要 release policy；GitHub 候选不等于部署。
- P18-05：完成后输出固定源/制品/实测回执、实际剩余项、用户可见的测试范围与使用入口；CODE_INTEGRATED、RC_ACCEPTED、PRODUCTION_ACCEPTED 分层，TestFlight 内测另记，不擅自发布正式 App Store 或公网生产。

## 6. 统一图标与动态网站图标基础架构（IC01–IC03）
继承 [MCP_AND_WEBSITE_ICONS](MCP_AND_WEBSITE_ICONS.md) 与 [NEXT_STAGE §6](NEXT_STAGE.md#L63-L69)，明确确认栈及验收约束（当前产品全量联调仍 NOT_RUN）：
- **IC01（固定上游栈与本地命名空间层）**：`frontend/web/shared/icons/resolve.js` 提供本地 Iconify 命名空间层（`lobe:*`、`thesvg:*`、`simple-icons:*`、`lucide:*`、`vscode-icons:*`），严格从本地打包注册表解析，运行时零外部 CDN 拉取。
  - `lobehub/lobe-icons`（`05260484d9f4de68f90cc87a634ae68fa4043efd`，MIT）：AI 模型、Provider、外部 Agent。
  - `glincker/thesvg`（`926287a24607a7e814514e2b99dc6742551a3cf1`，MIT）：SaaS / MCP 彩色品牌（含 `slack`、`twilio` 等）。
  - `simple-icons/simple-icons`（`43ae128a54f326a1f3a5dd64e0b2a18ce14b5e48`，CC0-1.0）：MCP / 云 / 开发 / 搜索单色品牌，SVG 根元素规范化为 `fill="currentColor"`（`monochrome: true`），适配四套主题。
  - `vscode-icons/vscode-icons`（`2d4a25b81f6447e3ba471f1b158bd04b8a0fb465`，MIT）：文件类型与文件夹图标（`frontend/web/assets/icons/filetype/`），经 `frontend/web/shared/icons/filetype.js` 接入 DSH 文件树、工作区、预览与资料库（不破坏冻结 R2 布局）。
  - `lucide-icons/lucide`（`d912cb423d7822204e40ecd9f1d043c870fb8676`，ISC）：系统 UI 控件与诚实通用回退（含 `file.svg`、`folder.svg`、`globe.svg`）。
  - **原封不动保留**：`n3r4zzurr0/svg-spinners`（`frontend/web/shared/activity/spinners.js`）与 `vercel/ai-elements`（`frontend/web/shared/activity/index.js`）完全保持原样、不改写。
- **IC02（严格清理、精确域名与动态 Favicon 缓存）**：全部静态 SVG 严禁 `<script>`、`on*`、`<foreignObject>`、`javascript:` 与外部引用。网站图标仅按精确主机名映射，未知搜索站点通过宿主机 `PublicSiteIconResolver`（`adapters/search_evidence/site_icons.py`）+ `GET /cache/site-icons/<sha256>.png` + `POST /api/features/site_icons/resolve` 经 `SecureFetcher` 与 Pillow 规范化为 `64x64` PNG 缓存（正缓存 24h / 负缓存 15m），绝不把图像注入模型 prompt，客户端仅消费经 `safeSiteFavicon` 校验的 `cached_favicon_url`。
- **IC03（诚实遥测与跨端/四主题一致性）**：保持 `brandHit` / `genericFallback` 与 `source`（`mcp_metadata` | `cached_favicon` | `brand_local` | `filetype_local` | `system_fallback`）诚实分账，保持 277 项 MCP 候选中未知项 `pending_icon` 与 `excluded` 诚实记录。

本文件仅静态矩阵，未执行任何新增评测。实际 D0 冻结环境和样本后按原 authority 写入真实证据。
