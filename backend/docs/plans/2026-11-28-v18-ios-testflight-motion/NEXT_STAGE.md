# VNext18 · 下一阶段实施合同

> **可靠性与修复扩展（NOT_RUN）：** [REPAIR_BENCH](REPAIR_BENCH.md) 与 [120个开发测试种子](REPAIR_SEEDS.json) 增加96单故障、24复合故障、12个关联代码修复模板。实际复现、静默错误、根因定位、运行恢复、FAIL_TO_PASS/PASS_TO_PASS、第二故障、独立回归及原RC门禁一并执行；不得把静态种子算已运行或密封盲题。沿原测试入口/账本/预算，先复原历史失败，再持续补齐实际测试。


> **用户最新视觉基准：** 施工必须先读 [DESIGN_REFERENCE](DESIGN_REFERENCE.md) 与 [MOTION_REFERENCE](MOTION_REFERENCE.md)，查看仓内实际原图/关键帧预览；恢复中央悬浮整板和 iOS26 原生浮动玻璃/选中透镜，独立深色语义token，移除丸子可见UI及其素材依赖。旧指导中保留丸子/像素角色或补画表情的要求以此为准；不改Persona和业务能力。完整素材按 [assets/README](assets/README.md) 所列边界取得，实际视觉和真机验收仍NOT_RUN。
2026-11-28。用户确定继续 VNext18，不新增 VNext19。以下各项均为实现目标，不仅调研。新增目标 PLANNED / NOT_RUN。基线 AssistHub #481 当次实际读回 head ead9fcb3c4dc3f9f6b0ec5ee532b78c0fc9be064；PR 正文较早 fa831a6a 为历史候选。实际开工重新核对当前 integration、配对发布仓、原运行账本和未提交工作；继承有效证据、不覆盖独有成果。沿原 [MASTER_CONTROL](MASTER_CONTROL.md)、[START](START.md)、[WORK_PACKAGES](WORK_PACKAGES.md)、[INTEGRATION](INTEGRATION.md)、[V18_ACCEPTANCE](V18_ACCEPTANCE.md) 执行，不另立总控、账本或 runtime。

> **独立可靠性施工线：[RELIABILITY.md](RELIABILITY.md)**。保留 V17R H01–H08，扩充 MimiBench/MGRSBench，真实同 Harness 五模型对照，覆盖 G01–G14、六治理面及所有新增模块；故障注入、独立盲测、永久回归与发布晋级一并执行。

> **UI 比例与原派工细线恢复：[UI_FIDELITY.md](UI_FIDELITY.md)**。直接沿用户已有细线/流光实现补齐原生任务状态、真实事件、跨窗口身份及组件排列比例；依据用户早期视频/原型和 Apple iOS 26 官方规范恢复雾面 Liquid Glass，保持已有组件，不重新设计派工动画。

## 1. 冻结用户决定

- 秘秘开源、自主部署。原生服务内置，不要求用户安装 Skill。永恩出售独立的 0 级入口 API（理解、推理、编排、调用及执行）；客户端允许自带模型和服务凭证。商业 API 不是转售上游数据或账号。
- 云电脑为用户自有常在线工作环境，不是永恩初期自行出租服务器。用户导入自己的 Mac/服务器或按月直接向云厂商购买；秘秘协助购买及部署，用户最终付款。个人腾讯云 CPS 可选返佣，不垫资、不承诺续费返佣、不硬编码历史价格、不默认长周期购买。与 GenUI、支付生态、收费 API 分开施工、独立选择。
- Mac Confidential Workspace 为优先实现目标；完整安全基础设施直接复用成熟实现。普通 VPS 基础加密、Mac 物理设备可信及硬件 SNP/TDX 机密 VM 共用部署契约而不是相同安全等级。真正硬件机密 VM 要验证证据，不静默降级。
- MCP first。官方 MCP 直连、官方 API/SDK/CLI 自封装、社区 MCP 均作为原生适配方式。来源、上游许可、授权、状态可辨。未开放能力不得伪造可用，不以 GUI 默认替代所有互联网服务。
- 微信、QQ、Telegram、WhatsApp、LINE 等私人社交软件仅作人与秘秘的交互渠道，不作为读取私人聊天/通讯录/朋友圈、模拟私人社交操作的服务。企业微信、飞书、钉钉可同时作为办公服务与渠道。微信读书、QQ邮箱、QQ音乐等独立业务分别评估。
- 银行账户全面操控和证券交易不接；正式银行卡结账 GUI、支付 API/MCP 和开放 Agent 支付生态纳入。MGRS E3/G12 不改，最终支付由用户本人完成。
- 继承 VNext15 的图标与组件库，完成品牌、功能、状态、GenUI 标签跨端匹配；不引入第二 UI framework/renderer。
- 工坊组间讨论、跨会话/多窗口消息、Agent 自主 handoff 参考 Grok Bot 的真实产品语义，作为正式功能缺口与验收面推进；先复现实情，不把用户体验判断直接当已定位代码故障。不能让用户承担日常消息中转。

## 2. MC · Mac Confidential Workspace（第一优先）

真实候选已有 Vault (adapters/plugin_gateway/security/vault.py：AES-GCM/HKDF、MacOSKeychainBackend、测试 backend)、CredentialBroker、deploy/mimi_cli/mimi_environment.py、mimi_vm_runtime.py、mac/Mimi.swift、Lima/WPE/Selkies 和既有 HTTPS ingress。复用这些接缝。继承 [Apple 研究](../../reports/零访问网关-苹果技术调研-20261028.md) 与 [综合选型](../../reports/零访问网关-技术选型综合-20261028.md)，不复制旧设计为新安全证明。

MC01 真实探测 Apple Silicon/Intel、OS、资源、FileVault/APFS、SIP、Secure Boot/SSV 可读取范围、签名及 Hardened Runtime、虚拟化可用性。实现 Mac mini/Studio/MacBook 等设备统一能力检测；不支持的硬件/OS 功能标明；无权限或无证明标 UNKNOWN。不未经用户授权修改系统安全设置。

MC02 Secure Enclave + CryptoKit/Security/Keychain：非导出设备密钥、真实 challenge-response、workspace/device/nonce/audience/epoch 绑定、配对/撤回/轮换/恢复。Vault 仍是唯一业务凭证入口；不另建密钥库。Managed Device Attestation 在官方支持的 OS/设备/注册条件成立时实现验证 adapter；未满足条件不强制 MDM，不把设备属性证明冒充应用完整运行证明。软件签名不冒充硬件 attestation。

MC03 FileVault + workspace 级 AEAD envelope encryption，按 principal/profile 隔离实际 Core/SessionDB/Memory、文件、MCP 凭证、browser profile、缓存、日志及备份。成熟加密库、DEK/KEK 版本、原子迁移与回滚、用户密钥恢复、崩溃/SQLite WAL/temp/guest disk/导出泄漏测试。保留唯一事实写入者和原任务权威。无人值守解锁需要显式用户策略；要求本人时 WAIT_USER；适用 macOS 上 FileVault SSH 解锁按真实官方支持实现，不通过禁用加密解决。运行中可解密数据不保证抵御宿主管理员。

MC04 复用 Lima + Apple Virtualization Framework、现有 WPE/GUI/串流，隔离浏览器、第三方工具和不可信代码；默认不共享宿主 HOME、Keychain 或整盘；受控目录、guest identity、最小文件交换和网络/凭证授权、无 guest→host 静默回退。apple/container 与 apple/containerization 仅在有实际必要及兼容性时复用相应代码/能力，不并装第二默认 VM 管理器。需要 Metal/GPU 的 MLX 推理保留 macOS 原生路径，现有 Core/Vault 的权威留在可信宿主。

MC05 安全连接与原生推理：沿现有配对、HTTPS/TLS、受控 ingress，必要时复用 WireGuard。无裸 VNC/控制端口公网暴露，不给永恩保留管理账户。复用成熟 MLX 本地推理服务与 GPU 加速；固定运行制品身份、真实数据流、最小外发与 MGRS 授权；外部模型/MCP 明文处理风险与本机保护分开。不可宣称普通 Mac 等价 Apple PCC 专用节点或硬件隔离的零访问推理。

MC06 TEE-ready provider/evidence contract：现有 environment/provider 接缝统一表示普通加密、Mac 整机可信、SNP/TDX 硬件机密等级、实际 evidence 与失败原因；Linux 复用 KVM/QEMU/libvirt、LUKS2/dm-crypt、dm-verity/Secure Boot、Confidential Containers Trustee/KBS 等适配场景；必要的密钥管理沿现有 Vault，不默认强制 OpenBao 或 K8s。真实 SNP/TDX 模式校验 nonce、签名/证书链、measurement、TCB/安全版本、策略和对端公钥绑定，按证明释放密钥，失败不降级。无硬件标 WAIT_HOST/NOT_RUN，不以模拟证明冒充真实。Apple Hypervisor guest 内存仍可由受权宿主访问，Mac 模式信任物理设备与 OS；不以软件安装获得不存在的硬件隔离。

官方/上游核验入口（实际实现锁定所选 tag/commit、许可及支持版本）：https://developer.apple.com/documentation/cryptokit/secureenclave ; https://developer.apple.com/documentation/virtualization ; https://support.apple.com/guide/security/welcome/web ; https://security.apple.com/documentation/private-cloud-compute/ ; https://github.com/apple/container ; https://github.com/apple/containerization ; https://github.com/lima-vm/lima ; https://github.com/confidential-containers/trustee ; https://github.com/ml-explore/mlx ; https://libvirt.org/kbase/launch_security.html 。这些为技术入口，不能替代真实 host 测试。

## 3. NS · 原生服务生态 / 0 级入口 API

NS01 沿 deploy/mimi_cli/capabilities.py、frontend/web/shared/capabilities/catalog.js、capability-center.js 和现有 MCP gateway/lifecycle，建立单一规范化 service identity 与 capability/action 映射，复用原后端 catalog 权威，Channel Registry 独立类型/投影而非第二数据库。候选、已实现、已连接、已授权、真实联调和发布分别标记。历史调查 [NATIVE_SERVICE_CANDIDATES](NATIVE_SERVICE_CANDIDATES.md) 含 277 名称记录，非独立平台数/已可用数/穷尽全球；保留 A 官方 MCP、B 官方受限、C 官方 API 自封装、D 第三方、E 待调查分类并更新支付和云端边界。逐项核对官网、endpoint、传输、凭证、API scopes、地区、适用条款、许可证、维护者、工具效果、可测试性。目录不得硬编码成 READY。

NS02 先直连官方 MCP（知乎、地图、滴滴、飞书、Google Workspace、Shopify 等实际合格服务），再封装官方 API/SDK/CLI（京东/拼多多/淘宝开放接口、企微 CLI 等）。第三方 MCP（尤其小红书、B站、12306 等）核实上游/来源，明确非官方；小红书站内 MCP 与外部 OAuth 权限不同，不把第三方数据服务当官方。禁止把非公开/无授权能力伪装成官方直连。静态工具按需发现，不将所有工具定义注入每回合。连接状态、scope、撤销、到期、成本、缓存及 E0–E3 按原 MGRS。公开免登录、用户自带 API Key、OAuth/PKCE（实际支持 DCR 才用）、企业批准等分别实现，不需要的登录不强求。无凭证/许可时状态明确；已授权范围内免重复确认。

NS03 业务闭环：中文社区搜索（知乎/小红书/微博/抖音/B站）、购物（淘宝/京东/拼多多/1688/Shopify）、地图出行、餐饮、办公、文件、媒体、研究等按实际可用接口滚动验收。检索结果保留来源、更新时间、链接；商品 SKU/地区/价格/库存/优惠、商家订单等必须从真实接口取得，去重与比较不造数据。不按佣金影响自然排序。渠道仅传本人委托/回执；共享办公账号依实际身份/作用域。0 级 API 合同提供受权 task/session、按需路由、流式结果、真实动作回执、幂等、取消、预算与跨端恢复；复用原 Harness 及网关，用户自部署不强制购买。对外商业凭证/计费尚需单独确认，不把计划写成已上线付费产品。

## 4. PAY · 原生支付与消费 GenUI

PAY01 适配真实开放接口 Visa Intelligent Commerce、Mastercard Agent Pay、Stripe、PayPal、支付宝 AI 付、AP2/UCP/ACP、MPP/x402 等可用协议；先核生产/沙箱准入，开放协议与实际商户/支付 provider 分开。支付准备、订单核对、正式 checkout、用户本人最终确认/核身、独立回执/退款/履约查询。机器支付也不取消最终用户负责原则；不新增自主资金支付授权、不自行经营清算/托管。沙箱先验证，真实付费/金额/商户由用户明确批准。
PAY02 延续现有 GenUI catalog、renderer、plain-projector、gu_actions、可信 host action/接管接口；拟新增/复用 ProductCard、ProductComparison、CartCard、OrderCard、SecureForm、PaymentMethod、Checkout、UserTakeover、PaymentReceipt、ShipmentCard、ServiceConnect、BookingCard、MediaPlayer。按现有命名规范决定真实标签，不宣称这些是 Grok Bot 私有标签。模型只传宿主可验证 order_ref、状态/动作引用；订单金额、商户、币种、收货信息、expiry 从 provider readback。官方支付页/PSP hosted fields/原生安全表单处理卡号、CVV 等，不进入模型请求、普通 GenUI state/序列化、日志、截图流、回放或聊天。敏感输入时暂停 Agent 观察与串流，可信用户接管，不自行保存 CVV。最终付款控件宿主绑定，禁止模型伪造按钮、金额、回执；结果 UNKNOWN 查同 effect_id/order，不重付。真实退款和撤销同等受权。
参考 Grok Bot 官方文档与真实公开交互，使用现有 renderer，不复制未公开源码。

## 5. CO · Cloud Onboarding（独立于 GenUI）

原文「秘秘还有最重要的另一半能力没有解锁哦！」两个平等选择：导入自有符合标准的 24/7 Mac/服务器；按月购买云服务器（显示实时官方价格与推广关系），GUI 辅助选购，用户本人最终支付。初始部署能力必须在未连接远端时可用。明确可跳过、本地功能仍可用；不承诺后台关机工作。复用已有部署 CLI/脚本、SSH 密钥/受权远程接入、Lima/环境 provider 和 MC 安全验收，不新建云租赁/结算平台。
CO01 用户导入 / 云厂商选择；真实规格、区域、月付、网络、OS、架构、磁盘、安全能力检查；2C4G 为基础测试候选而非全功能最低承诺。低价 VPS 不标 hardware confidential，购买前展示真实保护级别。腾讯云 CPS 个人链接可由用户配置，未取得推广资格不发明 tracking ID，不以返佣锁定平台。
CO02 用户付款后的 provider readback / SSH host key 验证、最小部署 grant、可重复安装、真实 service readiness、设备配对及用户持有控制权；密钥不进模型。失败可续接、撤权、卸载、回滚，不盲买第二台。
CO03 冷恢复、断网、重启、休眠、迁移、退出、通知；持久任务与未知效果对账。按 MC evidence 展示当前安全级别和工作空间状态；真实证据不足不能显示解锁/通过。

## 6. IC · 图标及组件库匹配

继承 [VNext15 CONTROL](../2026-11-25-vnext15-ui/CONTROL.md)。现有 frontend/web/shared/icons/resolve.js 已含 BRAND_REGISTRY、BRAND_ALIASES、SYSTEM_REGISTRY 和 resolveIcon/renderIconHTML；capability-center.js、capabilities/catalog.js、shared/activity/index.js 已消费；shared/genui/renderer.js 另用 svg symbol（ic 函数），因此优先统一映射/生成资源与消费接口，不新建一套解析器。
IC01 库选择固定：Lobe Icons 模型/Provider/Agent；TheSVG 服务/品牌；Lucide 系统和 GenUI 通用功能；SVG Spinners 状态；AI Elements Shimmer/Reasoning/Chain of Thought/Tool/Sources 原生 HTML/CSS/JS 移植。沿旧源锁（当前 resolver 已固定 Lobe、TheSVG、Lucide commit），实际核查版本/许可/NOTICE，国内缺少的品牌采用符合规则的官方素材或诚实通用图标。开源图标许可不等于商标授权。无需引入 React、Electron 或第六个主要依赖。
IC02 按实际 canonical service_id/tool namespace/provider/model/Agent/channel/payment/cloud identity 对齐名称、别名（中文/英文/地域）、品牌图标和功能图标；品牌身份由可信目录匹配，模型给 Lucide 名或批准 icon token，不凭任意字符串/URL 伪造品牌。来源匹配顺序保持可信校验的 MCP icons 元数据→本地品牌 SVG→已验证缓存 favicon→本地 Lucide。图标资产按需静态生成、包内存在性检查、缓存与来源锁；不启动时批量联网。严格 SVG allowlist 或成熟清理库、限制大小/外链/CSS url()/脚本/foreignObject/on*/不可信 URI/编码绕过/SSRF，不能只以旧正则视为安全证明；远程素材受控获取后缓存、不给第三方传用户凭据。
IC03 所有 native catalog、能力中心、工坊 Agent/group/window、聊天工具/来源、GenUI 商品/订单/支付/预约、云厂商、Mac/iOS/Web、四种主题组合使用同一身份映射及对应现有渲染路径。系统图标跟主题，品牌保留合适原色/单色版本；视觉状态不冒充授权/连接事实。提供动态缺省、中文无资产回退、离线、a11y/键盘/Reduce Motion。固定版本一致性与渲染 diff，不破坏原已通过的 GenUI 组件/消息状态。

## 7. COL · 工坊组间讨论、多窗口信息传递（独立核心能力）

依据用户指定 Grok Bot；官方 https://docs.x.ai/grok-bot/chat-and-collaboration 与 https://x.ai/news/designing-grok-bot 说明多 Bot 群聊、指定成员、自主应答、异步 handoff/唤醒、角色记忆与项目上下文。https://docs.x.ai/grok-bot/computer-and-apps 说明同用户共享 computer、各 Bot 独立操作屏幕；这不是 Bot 间安全边界。采用其交互和信息路由方式，保留 MGRS 的授权分域，不照搬无条件共享凭证、文件、全记忆的策略或固定 2–6 人限制。

现有源码接缝（已读固定候选）：frontend/server/features/target_role/feature.py ChatService.group_chat/chat/enqueue_message/steer_run/TrustedObservation；frontend/web/features/target_role/feature.js session/queue/quote/capsule 投影；deploy/mimi_cli/mimi_workshop.py NativeWorkshop/NativeOrganization；deploy/hermes/plugins/mimi_orchestration/runtime.py Runtime、ResultCapsule 校验，input_adapter.py InputAdapter.deliver/prepare_request/required_input_ids；Core GroupsService 及实际 dispatch_group producer/consumer 路径由 owner 在 checkout 核定。既有实现并非空白；先在真实产品复现组间讨论与跨窗口传递的体验缺口，保留已有效证据。

COL01 群组讨论：同一工坊的组、席位、个人对话与讨论窗口具有稳定身份，组内/跨组允许按任务受权讨论。自然消息时由模型决定回应者（可无人/一个/多个），支持 @成员、@组、明确回复、谨慎 @everyone；维护实际发言者、回复对象、引用、来源、参与成员与权限版本。无需每次拉全体模型开会；常规会话不升级为正式工程 DAG。可改变参与成员、静音、停止转发、只在本组回复。展示真实会话事件，不用虚拟对话动画替代模型交流。权限、批准、敏感登录/付款仅到有权用户/对应任务的接管窗口，不广播。
COL02 跨组/跨窗口异步交接：Agent 作为已授予的角色，可以向具体 Agent、组或已有会话发送任务、问题、进度、阻塞、可读结论与结果引用；目标 Agent 实际入队、按需唤醒并回复，路由原生 session/task/attempt；保存 source_session/message、target_session/group/recipient、关联 task、requirement_revision、grant、稳定 message/delivery id、reply_to 与 causality。自由对话的直接消息和正式任务委派分开：只有涉及持续依赖/责任/正式验收才用现有 managed task。引用保留附件/证据/产物的不可变 ID/hash 与版本，按目标权限在源处读取，不复制全历史、不凭摘要替代原件。用户可在来源/目标窗口点击跳转、引用、继续问，群组共享部分上下文，个人角色记忆仍独立；不同身份或 profile 的内容不默认互通。
COL03 真正信息消费：Durable→Routed→Consumed→Accepted 分开证据。直接复用原 InputAdapter 的真实请求装配/required_input_ids、ResultCapsule 读取/验证及结果回执；目标窗口出现气泡不等于模型已读，API ack 不等于语义理解。检查真实最终模型请求包含正确版本的必要内容，目标实际用其得出受控任务结果；对长文、附件、图像用可授权 reference，证据缺失时明确请求/阻塞。用户在任一受权窗口修改要求/撤回授权，通过原 task revision/Grant/事件传播影响的接收者及未决交接；旧版本不得继续作为当前依据，不让本来独立的私人会话被广播覆盖。已外部提交的效果先对账。
COL04 可靠性与体验：持久 inbox/outbox 或既有可靠输入端口扩展、稳定键幂等、ACK/UNKNOWN reconciliation、断线/重启/切窗口恢复、并行消息排序、活动 turn 的 steer/queue 边界、真实 unread/状态与通知（遵守免扰），同一动作单执行，不递归自激/无限互聊。每次派生唤醒有授权、目的、原因链、预算/终止条件；重复无进展按现有失败规则局部停止，不让日常讨论全局等待 T0。主控仍能跨组协调但不要求每条同组消息经独立总控重写；不新增消息权威/第二账本/第二规划控制器。

## 8. 分包与共享接缝（沿用既有逻辑席位）

| 目标 | 现有 owner / 可滚动释放的 W 席 | 冻结接缝与独立验收 |
|---|---|---|
| MC01–06 | W09 环境、W14 Vault、W15 pairing、W16 authority、W13/W22 remote、W20 MLX 实际接缝；独立 leaf 滚动 | S02/S05/S07，E02/E03 许可/证据；T02/T03 |
| NS01–03 | W18 能力目录/MCP、W16 权限、W20 业务/API，W17 UI 投影 | 目录与 tool/credential/result contract 单 owner；S05/S06，T03/T04 |
| PAY01–02 | W20 provider、W14/16 secure handle/auth、W17 renderer、W13 用户接管 | S03/S05/S06，支付回执与输入边界；T03/T04 |
| CO01–03 | W09 provider/deploy、W13/W22 pairing/remote、W24 onboarding 文案及发布 | S02/S05/S07，T02/T03/T04 |
| IC01–03 | W23 资源/主题、W17 renderer、W18 service catalog、W21 native | S06/S07，单 resolver/资产 manifest owner；T04 |
| COL01–04 | W02 原编排/任务接缝、W04 真实故障、W16 authority、W17/18/20/22 产品与跨端；可独立分 leaf | S01/S05/S06，真实群组/会话路由单 owner；T01/T03/T04 |
| MIG01–05 | W18 `adapters/personal_migration`、W17 `frontend/web/features/personal_migration`、Mimi 四层记忆、S06 DSH 资源系统 | S05/S06，V17M 迁移控制与单库边界单 owner；P18-01 / T01/T03/T04 |

T0 先保护当前 #481 及配对候选，按实际 checkout 和证据调整文件级 write set；不把上述 owner 当作实际已派 worker。W09/W14/W17 等多子包按独立文件和依赖滚动拆给已释放 W 席，不强制全部同一人串行，也不新增 32 席之外的固定数量。研究/安全测试、适配器叶子、组件/群聊原型可在共享接口冻结前用隔离 fixture 并行；真实端到端必须接实际 producer/consumer。实际主控通过原 lease/账本，模型/预算/权限服从原合同。

## 9. 增量验收矩阵（全部 NOT_RUN；独立验收，不重复原已有效门禁）

- MC-A：真实 Apple Silicon Mac 安全能力读回、Secure Enclave challenge/设备撤销、签名/版本；无 SEP/无 MDM/证明伪造/重放/签名错误的负例；不可证明属性不升级。真实 Mac/普通 VPS/硬件 CVM 三种标注；后者必须用真 SNP/TDX 验证器与硬件，拒绝错误 nonce/measurement/key/过期报告。不能以普通 Mac 或虚拟化截图通过硬件 CVM 门禁。
- MC-B：真实工作空间加密与旧数据迁移、回滚/损坏/恢复/未解锁/重启；检查实际文件、WAL/temp/log/backup/guest disk；泄漏测试、跨 profile/guest/host/设备边界。MLX 原生 GPU 运行与数据路径；外部推理与 MCP 边界可审查。普通用户的合法恢复与撤销可用。
- NS-A：目录完整率按实际记录与能力分母；每项连接/auth/调用/readback 独立，官方/自研/第三方标签正确；真实知乎及至少一条可用购物、办公、地图/出行的纵向路径；未获得真实权限不能通过相应项目。按实际 available providers 继续全目录逐项施工，不用少数 smoke 冒充全量。
- NS-B：首次授权、复用、撤销、过期、跨用户隔离、拒绝访问；真实请求工具发现/上下文/参数、幂等及账单。私聊渠道不读取私人聊天历史；官方服务准入与自部署/商业 API 区分。
- PAY-A：真实沙箱订单、可信金额、超时/过期、价格变动、用户拒绝/接管、付款结果 readback、UNKNOWN 对账；验证卡号/CVV/密钥不进模型/日志/GenUI 历史/截图，伪造支付组件无法产生效果；最终用户确认不可跳过。
- CO-A：自有 Mac/服务器导入，以及真实云商选购流程（真实购买须本人批准，不擅自消费）；无云时仍能安装、配置验收、配对、关客户端/宿主重启/断网恢复、证据等级显示、撤销、失败回滚；价格/返佣使用实际依据，非测试不计实际成交。
- IC-A：所有已注册服务/角色/模型/支付/云 provider 的匹配矩阵，记录品牌资源命中与通用回退分别计数；资源/许可/哈希、未知名称、别名、SVG 注入/外链/SSRF/超尺寸、离线、四主题、Mac/Web/iOS、键盘/Reduce Motion、普通续问/历史渲染，实际同一 catalog/renderer 接线。合法未知图标回退不是缺功能，禁止假品牌。
- COL-A：至少两个工坊组、多个独立 Agent 窗口，用户自然发言、@、回复、跨组讨论、A→B 异步唤醒→B 实际结果→A/组使用，来源及回复跳转，用户不手动复制文本；实测真模型，固定任务和判据。
- COL-B：传真实文件/图片/引用结果，隔离两组私有记忆；故意将旧版/错组/错 profile/无权附件传入，宿主拒绝；用户在窗口 A 修改要求/撤回后 B/C 消费当前修订或安全停止。捕获实际最终请求与受控语义检查，区分 Durable/Routed/Consumed/Accepted；不能只看 UI。
- COL-C：多窗口并行、消息重复/乱序、重启/网络中断/窗口关闭、目标 busy、反馈/回复归属、停止讨论/预算耗尽/无限互聊防护，真实无重复外部效果、无跨身份泄漏、无任务丢失；同组讨论不要求创建工程任务，正式委派沿现有任务合同。
- MIG-A（`PLANNED / NOT_IMPLEMENTED / NOT_RUN`）：分别独立取证 ① **真实来源导入**（固定版本 Hermes Agent Importers 实测 OpenClaw/Claude Code/Codex/Cursor/Grok Bot 真实支持范围 + LibreChat ChatGPT/Claude + Gemini Google Takeout + 快速记忆导入）、② **重复导入幂等去重**（V17M planner/applier 去重键、零重复记忆与附件记录）、③ **安全回滚**（V17M rollback 恢复原工作区/记忆且原客户端零修改）。
- MIG-B（`PLANNED / NOT_IMPLEMENTED / NOT_RUN`）：分别独立取证 ④ **四向去向与检索验证**（导入对话历史→会话历史 `Chat History`、长期记忆→记忆管理 `Memory Management` / Mimi 四层记忆且完成真实检索命中、Skills 与 MCP→能力中心 `Capability Center`、核验单库无第二套 DB）及 ⑤ **附件与引用预览**（历史附件路由至资料库 `Library`，通过 DSH 资源系统 `ui-sidebar-documentpreview` / `mimi-resource://` 预览）；同时独立验收 **入口规范与禁入红线**（仅 `Settings > Personalization > Import and Migration`〔`Custom Instructions` → `Memory` → `Import and Migration`（副标题 `ChatGPT, Claude, Gemini and other agents`）→ `Interaction Preferences`〕+ 首次启动模型/执行环境配置后 + 记忆管理「导入现有记忆」三路由复用同一组件；已废止单独「数据管理」入口；能力中心与资料库无导入入口、无新增一级导航、R2 冻结布局零变更）及固定上游版本/LICENSE 归属声明。
- 集成：新目标与原 R18/B18/V18/P18、iOS/MO/RR 按实际改动回归；源、版本、证据、真实模型与宿主、权限、失败和未测项可追溯。T0 按原机制提交候选、独立测试、本地 CI 与 GitHub Actions，隐私/许可证复核后才同步固定 release candidate 至 Mimi-Superagent；保持原 source mapping、排除私有资产、真实 paired verify。无真实 Mac/Xcode/硬件/凭证标实际阻塞；不因文档发布声称产品已实现或已部署。

## 10. MIG · 导入与迁移选型合同（Hermes + LibreChat，2026-12-01 补充，PLANNED / NOT_RUN）

在不替换本文件 §§1–9 与既定 R18/B18/V18/P18 目标的前提下，VNext18「导入与迁移」能力正式并入以下权威技术选型与施工边界：

- **MIG01 · Agent 工作环境迁移与增量同步（`PLANNED / NOT_IMPLEMENTED / NOT_RUN`）**：直接复用上游 **Hermes Agent Importers**，不重新编写扫描/同步框架；必须锁定具体上游 tag/commit 后逐一实测 **OpenClaw、Claude Code、Codex、Cursor、Grok Bot** 等来源的实际支持范围与增量同步能力，严禁把来源名单直接写成已验收。注：仓库现有 `adapters/personal_migration/` 仅实现 V17M-W02 基础扫描/规划/回滚（Claude/Codex/Cursor/Hermes profile）及单页 UI 叶子，尚未接入上游 Hermes Agent Importers 全量解析与增量同步。
- **MIG02 · 对话历史与快速记忆导入（`PLANNED / NOT_IMPLEMENTED / NOT_RUN`）**：ChatGPT 与 Claude 对话历史直接复用 **LibreChat** 原有解析器；Gemini 对话历史补充 **Google Takeout** 解析器；**快速记忆导入**承担非结构化文本提取与分类。
- **MIG03 · V17M 控制核、单库与四向去向路由（部分 V17M 基座已存在，下游桥接 `PLANNED / NOT_IMPLEMENTED / NOT_RUN`）**：迁移控制、幂等去重、安全回滚由 Mimi 现有 **V17M**（`adapters/personal_migration/`）统一承担；全程沿用秘秘现有记忆存储和工作空间，**禁止引入第二套数据库**。导入内容必须按规范四向路由并在实施与验收中逐项覆盖：
  - 导入对话历史 → **会话历史**（`Chat History`）；
  - 附件 → **资料库**（`Library`，并接入 **DSH 资源系统** `ui-sidebar-documentpreview` / `mimi-resource://` 预览）；
  - 长期记忆 → **记忆管理**（`Memory Management` / **Mimi 四层记忆**，供持久化管理与检索）；
  - Skills 与 MCP → **能力中心**（`Capability Center`，作为迁入能力管理/使用去向）。
- **MIG04 · 规范入口、唯一组件复用、废止旧入口与 R2 冻结红线（`PLANNED / NOT_IMPLEMENTED / NOT_RUN`）**：统一用户可见功能名称为 **「导入与迁移」**（`Import and Migration`），必须将全部路由与去向纳入 VNext18 实施与验收：
  - **唯一规范主入口**：`Settings > Personalization > Import and Migration`（`设置 > 个性化 > 导入与迁移`），邻接 **Memory**（记忆）。`Personalization` 页面项顺序严格固定为：① `Custom Instructions`（自定义指令） → ② `Memory`（记忆） → ③ `Import and Migration`（导入与迁移），副标题 **「ChatGPT, Claude, Gemini and other agents」**（`ChatGPT、Claude、Gemini 及其他智能体`） → ④ `Interaction Preferences`（交互偏好）。
  - **仅两个快捷入口（三路由复用同一组件）**：① 首次启动（`first-run setup`）且严格位于**模型与执行环境配置之后**；② 记忆管理（`Memory Management`）内的 **「导入现有记忆」**（`Import existing memories`）。上述三处入口全部复用同一个共享组件（基于 `frontend/web/features/personal_migration/` 演进），不得复制多套割裂弹窗或重复逻辑。
  - **废止与禁止规则**：本更新**废止并取代此前单独的「数据管理（`Data Management`）」入口**；**Capability Center（能力中心）与 Library（资料库）内禁止出现导入入口**（须清理/不得在能力中心暴露导入触发，注意现有 V17M-W08 能力中心旧挂载尚未按本规范迁出，须纳入实施改造）；**不新增任何一级导航**；**严禁修改已冻结的 R2 桌面布局**。
- **MIG05 · 固定版本、许可证核验与诚实证据账本（`PLANNED / NOT_RUN`）**：接入 Hermes Agent Importers 与 LibreChat 前必须固定具体上游版本/commit、完成开源许可证兼容性核验并在仓库保留完整归属与版权声明；验收账本必须分五项独立给出实证（真实来源导入 / 重复导入去重 / 回滚 / 四层记忆检索 / DSH 附件预览），任何未实施或未实测能力必须明确标注，不得虚报。
