# Mimi VNext18 · Final Release Closure

版本：2026-12-02 施工总合同建议稿（STATIC_GUIDANCE / NOT_RUN）

## 0. 任务目标与权威

完成最后一轮产品施工、外部服务接入、实际运行、修复、独立验收、脱敏及发行准备；交付可发布的固定 Release Candidate，不再另起版本或框架。用户已明确 Apple Developer Program 会员开通，继续以内部 TestFlight 真机交付为当前 iOS 分发目标。公开发行、外部 TestFlight 放量、正式 App Store 上架、付费采购、真实交易支出、第三方协议签署及新增权限分别按既有授权处理，本合同不自动授予这些权限。

保留唯一 T0=C0=Mimi、Core、Harness、MGRS、原 ledger、owner/epoch/lease、AGY 并行施工机制、原 32 逻辑席位、S01–07 共享接缝、W01–W24、原 T01–T24 重型验收包和既有全部有效设计决策。原独立 T01–T04 验收席位与重型验收包 T01–T24 使用各自原命名空间，禁止混淆、覆盖或重置。原有功能、门禁、预算、权限、用户确认的设计权威继续有效。不得将本合同视为新的运行账本或完成证据。

先读取根 AGENTS、NEXT、VNEXT18_FINAL、FINAL_WORK_PACKAGES、FINAL_DISPATCH、FULL_CLOSURE_GATES、原始施工/重型验收合同、VNext18 增量登记及最新版设计资产。实际宿主的原 ledger 是动态状态权威。所有在途任务先对账后接续，保留有效未推送成果、失败证据和原有任务 ID；共享文件单 writer。以最小修复和真实回执滚动合流，不重新发一遍所有任务，不以写文档代替施工。

## 1. 已核对的远端基线与已知问题

- 开发仓 PR #481：ab68506df2420d9599b44844b7bd08e4a582d965；5 个 workflow 中 2 成功、3 失败。
- 配对发布仓 PR #27：5773bdc1e2f0bf6fa94d5b00a6f1670602dce3ee；3 个 workflow 均失败。两 PR 尚未合并。
- 实际施工分支 v18/plan-int、release/vnext18-plan-rc 均可读取。配对分支 sources.lock.json 的 release_mapping.source_commit 为 6c5109624a6bdb168d43a1fc0fc4aa078d27c893，已读取该提交的 Apple Maps card/panel 更新；该锁不等于最新分支 HEAD 或已安装制品。
- 增量注册文件 VNEXT18_FINAL_INCREMENTAL_REGISTRY.md 已登记 PAY03、Mimi Life、Apple Services、25 个 GenUI 标签、Affiliate/Cloud 与 Early Access/Website。不得另建第二实现。PAY03 是登记的支付及认证接力命名空间，不使用未经核实的 PAY08。
- 固定源码中 search_offers 查询 SQLite catalog_offers，不能证明真实跨平台搜索；需追踪真实 provider dispatcher 和消费端。
- Early Access apply 接口接受请求提供的 github_id、github_created_at、email_verified；应从服务端已验证身份与邮箱记录派生，不能接受客户端自证。检查 OAuth callback、state/PKCE、申请状态读权限、后台管理权限、邮件送达及邀请真实读回。
- Affiliate ledger/clawback 接口接受请求提供的确认、结算、冲销信息；须证明管理员/供应商授权、所属主体隔离、独立可信回执与幂等，否则修复并阻止晋级。
- Apple 会员已开通，废止笼统的 WAIT_APPLE_DEVELOPER_PROGRAM 作为会员未开通理由；逐项核验密钥、账号、证书、签名、宿主、设备、审核与服务真实可用性。
- 本次计划制定时本地 Codex 连接失败，不能确认本地实时 claims、未推送成果、实际构建环境及耐久测试已运行时长。T0 必须在宿主直接读回，不因本计划重复启动或覆盖。

源码入口（私有内部）：
- https://github.com/mor765504-gif/assisthub/pull/481
- https://github.com/mor765504-gif/Mimi-Superagent/pull/27
- https://github.com/mor765504-gif/assisthub/blob/v18/plan-int/docs/program/NEXT.md
- https://github.com/mor765504-gif/assisthub/blob/v18/plan-int/docs/plans/2026-11-28-v18-ios-testflight-motion/VNEXT18_FINAL_INCREMENTAL_REGISTRY.md
- https://github.com/mor765504-gif/Mimi-Superagent/blob/release/vnext18-plan-rc/sources.lock.json
- https://github.com/mor765504-gif/assisthub/blob/6c5109624a6bdb168d43a1fc0fc4aa078d27c893/frontend/server/features/early_access/feature.py#L247-L269
- https://github.com/mor765504-gif/assisthub/blob/6c5109624a6bdb168d43a1fc0fc4aa078d27c893/frontend/server/features/affiliate/feature.py#L243-L308
- https://github.com/mor765504-gif/assisthub/blob/6c5109624a6bdb168d43a1fc0fc4aa078d27c893/deploy/mimi_cli/mimi_life.py#L1313-L1357

## 2. 执行顺序：并行滚动，不设第二队列

### P0-A 接续与前置清理

T0 对账全部工作树、未推送提交、远端 PR、分支差异、发布锁、任务 claims、实际 worker、设备/宿主、预算、缺失参考资料和历史评测归档。核验实际原有证据能否继承到最终候选；不将旧 SHA 重标为新候选通过。优先定位 CI 失败根因、真实审批与隐私反例，以及当前三个已识别的业务信任边界问题。立即启动或接续已经批准的 24h Harness、72h WPE 和 1/4/8/16 Task Spaces 实测；不得以虚拟时钟或累计多个短测试代替实际连续运行。

### P0-B 开发环境与外部授权（与内部施工并行）

W21/W24 安装并固定 Xcode 与实际需要的 SDK，校验许可证、工具链、模拟器、真机和签名环境。Xcodes、ASC CLI、DeviceKit、SFSafeSymbols 作为已选候选，先检查上游版本、许可、实际命令支持及本地已有安装，能复用则不重装。Android 补 SDK/Gradle/JDK/ADB、可复现构建及真机。苹果会员无需重新注册，优先完成受保护的账号登录、Team ID、App ID、App Store Connect 应用、自动签名、必要密钥。W20/W24 同时建立完整外部平台注册及授权表；按平台处理 OAuth Client、API 权限、商业资格、收款主体、推广条款及人工确认。不能让外部审批阻断不依赖该审批的内部工作。

### P0-C 实现、接线、修复

并行领取可独立施工叶子，先冻结共享契约与精确写集：核心、Persona、设备、MCP、GenUI、交易、营销、网站和客户端。优先复用现有产品路径、上游真实 SDK/CLI/MCP/Skills 与合法的浏览器操作。修复未注册、未挂载、默认关闭、旧代码覆盖新代码、跨仓遗漏及模型不可消费等问题。按证据逐步合流，不另造核心系统。

### P0-D 独立验证与实物交付

E/T 验收人员不修改被测生产实现、不自签，通过原评分器和真实 oracle 复验每个候选。所有功能采用实际产品入口、实际调用、实际效果回读与对应截图/录像；失败生成永久回归。最后固定唯一源码、配对锁与制品 hash；执行双仓本地 CI、适用远端 required checks、洁净安装及更新回滚、二进制和公开历史脱敏。待独立门禁通过后输出发布清单，交由用户确认放量/公开。

## 3. 产品施工范围与验收合同

### 3.1 核心、模型、工坊、长期任务

- 保留统一 T0、任务状态机、实际调度、跨 Agent 协作、跨窗消费、工坊任务树、派工、暂停/继续/停止/Redo、结果交付、冷恢复。Mid-turn Steering 区分正在运行轮次的即时引导、下一轮队列、停止和已经发生的副作用，不以普通入队冒充即时引导。
- 全量继承 Hermes provider/model/auth 能力，BYOK、本地/自部署不强制官方登录或邀请码。实际模型发现、连接验证、真实最小推理、失败重试及撤销。Codex 登录态按 Hermes 官方支持的路径复用，不复制凭据到前端，不伪造 OAuth。
- 维持既有官方 T0、Level0 API、SSE、实际取消传播、账单及独立计费；官方推理充值与消费者第三方支付分离。现有 Mimi Pure 继续保留，禁止强制商业入口或隐性外联。
- 持续委托、周期任务、维护、通知、断电/重启/网络恢复、幂等与真实副作用核对；维护 KB-771、故障修复、旧任务所有未闭环项；无任务时空闲不烧模型 token。
- 学习、研究、脑爆、日程、邮件、通知、历史既有产品功能继续保持实际可消费，不能以本轮新增商业功能为由退役。

### 3.2 Persona 与公共人格

- 沿用 mimi_tavern、Character Card V3、动态 prompt 装配、原有模型适配与持续关系记忆设计；参考现有 MaiBot-inspired 表达学习与历史盲测 PR #380，比较原卡、候选和实际已授权用户偏好，避免未经确认地把私人人格直接改写为另一种风格。
- 公开默认 Mimi 保留成熟、细心、有判断力、自然交流、轻松适度的秘书气质；移除创始人身份、团队名单、个人称谓、私人对话、VPS 假设和私人组织权限。私人实例通过本地独立 overlay 保留现有资料与记忆，不随公开发行被重置。
- 权限、角色、商业行为由 MGRS/HostAuthority 与真实授权约束，不把高权限、组织邀请或付款资格写进可编辑 Persona；动态用户偏好、关系记忆与真实情境分离，不制造真实发生的经历。
- GPT 减少无意义防御、说教与机械纠正；Gemini 减少无依据迎合；跨模型保持身份和适宜语气。严肃研究、执行、日常、工具失败的表达随场景变化；GenUI 的使用由任务需要决定。去重、预算、长上下文压缩、工具轮次、恢复、失败降级和实际出网 prompt 独立验收。人格预算不足时必须如实记录，不宣称仍保持完整人格。
- 设置项、人格偏好调整/重置、用户隔离、历史提示词迁移与公共/私人打包边界全验证；不将用户真实个人材料纳入公开评测。

### 3.3 苹果开发生态与设备目录

- 固定完整 Xcode、必要平台 SDK/模拟器、ASC CLI 与所需自动化工具；先读官方帮助及实际上游版本再选命令，避免过度下载无用 SDK。保留原有 iOS 工程 Bundle ID（若已注册则复用，冲突时按实际决定同步迁移），真实 Team 与自动签名。Xcode Cloud 先完成必要账号/仓库授权及 workflow；控制触发频率，不擅自购买额度。完成 Developer ID 签名、公证、macOS OTA、iOS Build/Test/Archive/Upload、内部 TestFlight 安装更新与反馈。测试版不等同正式上架。
- 原生 MapKit（iOS/macOS）、MapKit JS（Web/Android）、Apple Maps Server API（宿主地理查询）及适用快照服务；Apple Maps 是首版唯一地图供应商。不重复采购腾讯/Google 地图或构建全球地图数据库。实际地图主题、手势、地点卡片、地点选择、路线、坐标、商家联动与合法授权数据展示；地图请求和视觉呈现独立验证。无密钥、区域不支持或服务失败时真实显示不可用/官方跳转，不用假瓦片或其他品牌伪装；Apple 数据按许可使用，不任意持久化为独立数据库。
- WeatherKit：原生及 REST 调用、实时天气、逐小时/每日、归属标注及适用地区功能；无实时数据不得显示合成预报。APNs：真实通知 token/推送/撤销、生产与测试环境隔离；ActivityKit：真实订单和任务短期状态、过期/结束。Sign in with Apple：与原 Apple/Google/QQ/微信登录体系共存，账号与设备、模型账号隔离。LocalAuthentication、Keychain、App Attest/DeviceCheck（适用端及设备）、Quick Look、Vision、EventKit、Contacts、Core Location、App Intents、Handoff、WidgetKit 按原已确认场景逐项接线并验证实际系统权限及降级。
- CloudKit、Core ML/Foundation Models、HomeKit/Matter、HealthKit 等只做适用性登记；未确认的扩展不替换已有 Core、模型和记忆，不自动升格首发功能。
- Device Catalog：结合 DeviceKit、Apple 官方型号资料、Xcode SDK/Simulator 和真实设备探测；公开静态机型信息与授权后实际设备清单分离。iPhone、iPad、MacBook Air/Pro、Mac mini、Mac Studio、iMac、Mac Pro 等覆盖实际支持的型号代际、硬件标识、系统版本、屏幕/比例/可访问性、芯片与可探测能力；Android/Windows/Linux/自有服务器/云电脑以对应平台合法可得数据探测。未知型号诚实标未知，不能推测具体配置。Apple Watch、Vision Pro 可登记类别，不擅增客户端。
- 图标用 SFSafeSymbols/系统符号及可合法使用的资产，按系统版本检查；苹果营销产品图片不默认可用于客户端。不能读取未授权个人设备、序列号、硬件唯一标识等信息。设备目录只收集运行需要的数据，实际系统能力由运行态判断。

### 3.4 全端原生与设计、Computer Use

- macOS 保留用户冻结 R2、32 项桌面确认参数和三栏业务逻辑；以当前权威 R2 原件与实际交互为准，禁止用不同旧设计覆盖。原生 AppKit/SwiftUI 标题栏、工具栏、导航材质、滚动边缘、减少透明度、深浅色和窗口缩放，正文阅读宽度、输入胶囊和工具放置遵循冻结参数。iOS 保持原生 SwiftUI 聊天、历史、侧栏、设置、设备选择、审批和实际 HTTPS 配对；iOS 17 等实际支持版本降级路径诚实呈现。Android 保留 Kotlin/Compose、Phone Agent（参考 Mika 机制，不整仓复用独立 loop、记忆及品牌）、系统入口、后台执行、可访问性授权和屏幕观察输入，验证真实权限及适用商店政策。
- 工坊光束 V4.1；Computer Use 采用用户最新确认 V4.5 Continuous Sweep 05（#497），核对是否已经合流；不得把旧 V4.2 或废止变体覆盖最新设计。实渲染、事件坐标、高刷/60Hz、长拖影、彗星尾、曲线运动连续性、停留/点击/接管、深浅蓝紫四主题；像素差、真实截图、帧时间与录屏，不用示意图或单独实验室替代产品。
- WPE WebKit + Lima + Selkies 保持正式执行路径，禁止静默切 Chromium/CDP/宿主；实际 DOM/AT-SPI/视觉观测、输入/坐标验证、媒体、中文输入、Cookie、会话、并发 1/4/8/16 Task Spaces、Normal/Performance、故障恢复、人工接管、原始文件和证据。浏览器预览位于现有右侧交互结构；全程同 environment/session/generation，暂停和恢复保持任务身份。
- 保留用户冻结首发 ASR 延期，不加入未选语音服务；音频文件处理继续。所有视觉须以真实产品窗口与设备执行，尚未冻结设计参数提交用户审阅，不擅自定稿。官方参考原件缺失记录实际缺口，不用猜测代替原件。

### 3.5 执行环境、云电脑与远程安全

- 统一设备中心、聊天加号、执行环境设置；本地电脑、自有服务器、腾讯云独立采购三种路径。用户直接向第三方购买并拥有服务器账号；不转售、不建设 Mimi Cloud 订阅，不强制某云供应商。推荐按真实地区/规格/价格/安全能力，CPS 仅在真实资格及用户选项下启用，保留无返佣方案。iOS 云采购外链/微信小程序入口按实际地区与审核结果控制，不预设全球获准。
- 真实 SSH host key、最小权限安装、OS/架构/资源探测、健康检查、HTTPS 配对、远程画面/输入、跨设备任务和支付接力、关闭客户端仍运行、网络/重启/断线恢复、解绑撤权、升级回滚。用户自有设备与官方服务之间的权限、凭据、费用界限明确。
- Confidential VM 与本地可信执行：硬件证明、密钥释放、加密、设备身份、撤权和负例；普通 VPS 不能标成硬件级机密计算。没有实际硬件或证明按 WAIT 记录，不降低安全要求，不宣称硬件级零访问。Vault/Passkey/浏览器账号与 Cookie 复用严格按用户授权，严禁凭据进入模型请求/公开包/日志。

### 3.6 全量 MCP、Skills、Apps 与图标

- 对原 277 候选逐条盘点（保留原分母及已知处置），登记来源、官方身份、许可、固定版本/endpoint、transport、auth、地区、scope、开发者注册要求、用户授权、工具列表与真实业务用例。区分公开 MCP、用户 OAuth/API Key、永恩开发者应用注册、企业合作；官方 Registry 收录不等于提供者官方身份。认证采用提供者实际支持的规范，验证预注册/CIMD/DCR 兼容性，不为每家虚构授权。
- 走现有 registry/HostAuthority/MGRS 和实际 transport，完整执行 discovery/initialize/tools/list/call/resources/read、结果消费、失败/取消、更新、安装/卸载、断开/撤回、跨身份隔离；MCP Apps ui:// 走唯一现有 Apps Bridge，非 App 工具由统一 GenUI 呈现。15 个官方示例不算15个真实第三方业务。不得接入私人 QQ/微信聊天控制；企业协作服务按已确认边界。自有可发行 MCP/Skills 准备合规的标准 metadata、版本、文档与注册材料，公开提交按原授权。
- 图标统一沿现有 Iconify 离线命名空间 + Lobe Icons + TheSVG + Simple Icons + VSCode Icons + Lucide 以及原 SVG Spinners/AI Elements；苹果系统符号用适用原生库。覆盖所有模型、MCP、Skills、支付品牌、生活服务、联盟、云服务、设备、操作系统、文件类型、站点 favicon。每个注册项映射真实资产或明确的通用回退；不伪造品牌 Logo、不重复散落 CSS/图标源、不擅自使用限制授权资源。
- 动态 Favicon 实际外网抓取、域名及来源校验、SSRF/重定向限制、大小/超时、SVG 清理、缓存/失效、失败回退、主题与分辨率、各客户端显示；本地 mock 或环回测试只作为诊断，不能代替真实公网验收。全量资产生成 coverage/许可/来源/失败清单。

### 3.7 文件、概念、迁移与记忆

- 复用 DSH 适用预览与资源导航，不引入第二资料库/renderer/Harness。PDF、Office、表格、Markdown、代码、JSON/YAML、HTML、图像/SVG、音视频、压缩包、EPUB、字体及 Quick Look 适用文件逐格式验收，保留原件、定位、标签/右侧视窗、跨端 Sheet、返回滚动状态；HTML/SVG/压缩包隔离，不自动执行脚本/宏，防路径穿越。实体、概念、地点、学者、论文、PR、任务、设备、连接器、GenUI 等统一可信引用与资源联动，不自动伪造来源。
- Hermes Importers + LibreChat + Gemini Takeout：真实来源 ZIP/文本/授权本地扫描。入口严格保持 Settings→Personalization→Import and Migration（邻接 Memory），仅首次启动和记忆管理快捷入口，禁止能力中心/资料库新建导入入口。历史→历史，附件→资料库，长期记忆候选→记忆管理，Skills/MCP→能力中心；适用项目/工坊、用户指令、暂停例程按原合同处理。实际去重、冲突、回滚、撤销、查询、原件预览、真实记忆消费、跨用户隔离，旧平台对话不自动变成当前授权，凭据不随归档迁移。

### 3.8 Mimi Life 真实消费服务

- 唯一业务域包含 Delivery、Shopping、Ride，复用已有搜索、地图、比较、地址、购物车、订单、支付、履约、售后和审批接缝。搜索、交易、支付分离，购物车按平台真实结算，金额、地址、商品/车型/数量及费用均由可信实际报价决定。自然排序不按返佣率调整。
- 现有21项候选登记继续保留：apple_maps、dsh_shopping_mcp、shopify_shop_cli、shopify_ucp_cli、1688_utp、mcp_dealfinder、didi_official_skill、uber、grab、meituan、eleme、jd_waimai、foodpanda、grabfood、ubereats、deliveroo、shopee、lazada、coupang、temu、computer_use。此21项包含工具与基础能力，不等于21家已接通商户。
- 复用 DSH Shopping MCP、Shopify Shop/UCP CLI、1688 UTP、DealFinder、滴滴官方 Skill 的实际许可、固定版本与接口；国内外卖/打车/国际电商按官方消费者接口优先，商家管理 API 不冒充消费者接口；缺消费端接口则使用合法、用户授权的现有 Computer Use 或官方跳转。不得绕过访问控制或伪造真实订单。
- 实际商品搜索、规格/同款匹配、到手价、税费/运费、优惠、真实餐厅菜单、服务区域、出行估价、上下车点、用户批准、真实下单、订单回读、追踪、取消退款与费用变化；实时车辆/骑手位置来自授权商户数据，不由路线计算或本地状态机编造。清理默认 sandbox offers 或本地模拟履约在生产路径的误展示；无真实来源标不可用/手动接管。
- 先验证无资金真实搜索、预结算与报价，再在用户明确批准的账户、金额及预算下验证每类关键真实交易，其他外部未获授权项目保持诚实状态。

### 3.9 PAY03 与官方 Agent Pay

- 复用现有 PAY01/PAY02/PAY03、Remote、审批、Vault、任务恢复。消费者交易由真实商户生成订单与收银台/链接/二维码；永恩不创建虚假商户订单，不代收货款、不储存完整银行卡/密码。永恩自身 T0 充值和订阅独立。
- iOS UIApplication.open/Universal Links，Android Intent/App Links，macOS 原始收银台、扫码或发送至已配对手机，WPE/云电脑捕获合法商户跳转并保持原任务。参考 Capacitor App Launcher/App、Flutter InAppWebView、Firefox Android 的适用原生实现，不引入整框架。支付和 OAuth/短信/银行认证/Passkey 复用通用接力；用户自行认证，敏感输入期间停止非必要观察及日志，防止进入模型。
- 微信、支付宝、Apple Pay、Google Pay、商户保存银行卡、商户原始二维码；Visa Intelligent Commerce 与 Mastercard Agent Pay 官方接口及适用资格核验、官方授权范围、真实交易/失败回读；无资格不得冒称已接通或自造卡组织协议。微信小程序支付仅在真实商户、实际客户端和适用规则允许时使用。
- 接力绑定 principal/profile、设备、订单、origin、nonce、金额/币种、过期、授权上下文及任务身份；对外链/二维码来源、重定向与应用身份校验；防伪造、重放、跨用户、金额变化与重复下单。App 打开/回跳不是支付成功；最终通过独立真实商户订单状态/回执确认、UNKNOWN 对账、必要时重新批准；不兼容保留原收银台/扫码/人工接管，不能强行跨设备搬运不允许共享的会话。
- 可靠性矩阵：本机→本机、本地电脑→iPhone/Android、云电脑→iPhone/Android、App 未装、链接过期、跳转失败、设备/域名/会话绑定、网络中断/切后台/杀进程、恢复、取消、退款、重复点击/回跳、金额变化、恶意 origin、伪造回执、部分支付、UNKNOWN。逐场记录实际渠道、设备、系统、商户、任务、成功率、失败原因、延迟、回读结果与重复副作用数量；关键安全负例必须全通过。真实支付须在用户批准预算内执行，未授权不支出。

### 3.10 Affiliate 营销与第三方分发

- 沿用 affiliate_engine 及原账本，不另建独立财务真相。现有18个具体条目：淘宝联盟、京东联盟、多多进宝、Amazon Associates、eBay Partner Network、Temu Affiliate、Shopee Affiliate、Lazada Affiliate、Involve Asia、Coupang Partners、Awin、CJ、Impact、Rakuten Advertising、foodpanda、Uber Eats、Uber、腾讯云 CPS；travel/hotel/saas 3个预留保持预留。补入已讨论的 DigitalOcean、腾讯云国际 Referral Partner、Apple Services Performance Partner Program（仅合格媒体/服务，不存在 App Store 下载返佣）、软件开发商直接 CPA/CPS 合作；未找到明确开放计划的滴滴/Grab/国内外卖等作为企业合作候选，不编造持续佣金。
- 优先联盟聚合 Awin/CJ/Involve Asia/Impact，仍按各商家申请实际资格；直接联盟及企业合作并行。每平台核实 Agent/移动 App/浏览器自动化、地区、推广媒介、归因窗口、准入、费率、退款、税务与收款主体。不得把商家目录/注册链接/合作意向当成已开通，不擅自注册虚假公司、代签法律协议、使用未授权个人资料或创建收款账号。
- 后台实际可操作：渠道列表/品牌图标、注册与审核状态、凭据配置、推广计划/活动、地区、链接/Deep Link、归因、CPS/CPA/持续分成、佣金账本、退款冲销、结算批次、报表导出、管理员权限、审计和撤权。预计/确认/结算实际到账分离；所有确认与结算只能由有权限的操作及供应商权威回执触发，验证签名/来源/幂等/金额/币种/身份；普通消费者、模型、客户端不得自行确认佣金。实际收款到账与供应商回执分别验证，尚未到结算日期不能伪造到账。
- 自然排序独立于返佣；用户选定后生成符合实际条款的推广链接，保持必要披露，Mimi Pure 无返佣、无隐蔽跟踪。腾讯云为第三方独立采购，不是秘秘订阅。官网独立分发、iOS App Store/TestFlight 等渠道按适用地区和支付/外链规则控制。

### 3.11 GenUI、全产品 UI 与交互

- 保留已有全部 GenUI 与 MCP Apps Bridge，核对原目录及新增25个标签：PlacePicker、Weather、HourlyForecast、DailyForecast、ProductCarousel、ProductCompare、RestaurantCard、Menu、FoodOptions、RideOptions、FareCompare、DriverCard、Cart、TransactionApproval、PaymentHandoff、AuthenticationHandoff、DevicePicker、LiveActivity、DeliveryStatus、RideStatus、Cancellation、RefundStatus、AffiliateDisclosure、ServerCompare、EnvironmentSetup。与已有 MapView、PlaceCard、RouteView、ProductCard、CheckoutSummary、UserTakeoverGate、PaymentReceipt 等一起完整接线。一个 renderer，一个实际宿主动作权威；模型输出不能自行制造签名、支付成功、外部回执或高权限操作。
- 从原需求+实际前端路由+页面/组件+操作控件+后端 API+工具注册+安装包双向建立全量功能矩阵。逐个一级/二级页面、导航、标签、菜单、按钮、表单、输入框加号、模型/设备选择、切换项、搜索筛选、详情、弹窗、确认/取消、空态、错误、加载、断网、权限、键盘、辅助功能、深浅色、主题、缩放、屏幕及系统版本。必须覆盖聊天历史、工坊、持续委托、资源视窗、能力中心、个人化/记忆、资料库、设置、账号、通知、浏览器、生活服务、审批、商业后台、官网与发行；实际业务成功和真实异常回退分别验证，不仅截图。
- 原真实 R2/移动冻结参数、原图标与排版、组件和性能要求保持。未冻结参数需按原授权审阅；不以重新生成设计图替代实现。

### 3.12 Early Access 与官网运营

- GitHub OAuth 是唯一社区内测申请入口；邮箱仅用于 TestFlight 邀请。复用已选 pleasehold 候选与 ASC CLI（核实实际是否已经复用，若只是 inspired 的本地实现不冒充上游；检查 AGPL 等许可及既有后台边界）。不另建产品内部强制账号/邀请码，不要求 Star、付费、宣传、好评换资格。
- 公共申请者真实 GitHub OAuth callback/token exchange/user fetch、服务端验证 github_id/created_at、state/PKCE/回调白名单；真实邮箱验证（邮件挑战或可信提供方已验证且经用户确认的邮箱），不能由 checkbox/POST 自证；唯一有效 GitHub ID/邮箱、90天账号年龄自动审核参考、新号人工复核、IP/身份限流、重复申请幂等、批量邀请上限、拒绝/撤销、后台隔离、申请者只能读取自己的记录。保留公开站点可访问性与私有管理接口区分，不需要申请者拥有内部宿主身份。
- Internal 先完成用户本人实际真机安装；Alpha 100、Community Beta 1000、Public Beta 最大10000为建议分批目标，真实放量由用户批准且满足外部 Beta App Review 等条件；不公开可无限转发的链接。邀请通过官方 ASC API/CLI 或 CSV，真实读取测试组、邀请/接受/安装/反馈与实际限制，不能伪造邮件或立即回收名额。保留分发与 GitHub Issues/应用内授权脱敏诊断反馈闭环。
- 官网/下载/文档/隐私/状态/内测/商业后台，简中、繁中、英文。复用现有8页站点及可配置 MIMI_SITE_BASE_URL；域名尚未最终确认则不硬编码、不擅自购买；正式站点 TLS、DNS、管理权限、OAuth 回调、部署回滚、可访问性、真实下载链接/版本/hash、隐私与许可证说明。独立管理员区域不暴露名单和商业数据。Apple、GitHub 等登录实际配置，不将 Demo 页面认作上线。

### 3.13 隐私、权限与脱敏发行

- MGRS/HostAuthority、RevocationFence、用户审批、权限撤销与已发生副作用统一。优先复现并修复原未批准写文件和最终出网明文问题；覆盖中文混合语言、历史/记忆/附件/工具输出、辅助模型、重试、SSE、最终序列化、持久化映射/撤销、跨身份和网络故障。真实保护模式出网核验，失败阻断，不静默发明文。保护范围与外部插件路径如实说明。
- 两仓保持私有，不直接公开原有历史。公开版以现有 allowlist/public-extract 机制独立净化导出；扫描代码、提示词、配置、路径、Git 可达历史/refs/提交元数据、文档、夹具、运行记录、数据库、压缩包、截图/录像、OCR/EXIF、安装包与二进制字符串、SBOM、网站、Release 说明和资源。保留原私人实例、私人记忆、个人资料与私有证据，不执行破坏性历史重写。公开模板使用合成数据及运行时用户变量；保留必要第三方版权与许可证，不以脱敏为由删除合法归属。
- 禁止任何真实个人账号、联系方式、私人关系、日程、家庭/学业资料、团队私有身份、内网/设备信息、真实密钥/凭据及可还原数据进入公开制品。发现真实凭据泄漏仅生成脱敏处置单并由权威方撤销/轮换，禁止暴露秘密值。开发者个人账号正式 App Store 发行的公开姓名由苹果规则决定；用户本人内测和未来公开发行主体分别核实，不宣称开发者姓名已经隐匿。

## 4. 外部注册与凭据统一清单（W20/W24 协调，W14/W15 接线）

对每个平台建立一行实际记录：provider_id、官方注册链接、服务地区、申请主体与资格、注册状态、审核状态、必需材料、已授权操作范围、账号 owner、凭据引用（不含秘密值）、最近真实调用/回执、失败原因、用户必须参与事项、下一步。状态分层：未申请、待本人认证、已提交待审核、已批准待配置、凭据已配置、实际调用验证、真实业务完成、可发行。不能将“已注册”直接标成 READY。一次性汇总人工操作，自动填充非敏感资料仅在用户授权范围内；不提交虚假资料、不代签协议、不擅自购买资源或授予额外权限。

| 批次 | 事项 | 当前处理 |
|---|---|---|
| A | Apple Developer 会员 | 用户已确认开通；无需重复注册，核验实际 Team 与账号可访问性 |
| A | Apple App ID、ASC 应用、Xcode 登录、签名、TestFlight、Maps/WeatherKit/APNs/ASC API Keys | 复用已有资源；本人完成2FA/必要协议及授权；Agent 通过官方工具和 Vault 完成配置，真实联测 |
| A | GitHub OAuth App、邮箱验证服务、站点域名/TLS | 核对现有部署和回调；域名购买/付费服务须用户确认 |
| B | Awin、CJ、Involve Asia、Impact、Rakuten | 聚合网络申请及实际商家审批，官方英文条款优先 |
| B | 淘宝联盟、京东联盟、多多进宝、腾讯云 CPS | 资格、地区、推广链接和归因；具体中文官方资料使用须遵守用户既有来源要求 |
| C | Amazon、eBay、Temu、Shopee、Lazada、Coupang | 各市场和移动 App/Agent 许可、推广 ID、数据接口、实际归因 |
| C | foodpanda、Uber Eats、Uber、DigitalOcean、腾讯云国际 Referral Partner | 实际 CPS/CPA/持续分成及合同条件，不虚构费率 |
| C | Visa Intelligent Commerce、Mastercard Agent Pay | 官方开发者/合作准入、用户授权及实际接口，不自行代替卡组织 |
| D | Apple Services Performance Partner Program、软件合作、其他生活服务合作 | 核实真实可申请性，未邀请/未开放按实记录 |
| 并行 | 277 MCP 所有需开发者注册项目与模型/业务凭据 | 按实际 provider 契约申请；用户自己 OAuth/Key 的项目无需永恩重复开户 |

凭据安全：不得将账号密码、验证码、恢复码、完整卡号、CVV 或 .p8/私钥写入聊天、提交、公开客户端、命令日志。不同 Apple/商业用途按权限分离。App Store Connect API 和 Apple Developer 服务密钥并非同一凭据；现有 APPLE_* 与 ASC_* 环境接口收敛到同一可信 Vault/secret reference，避免重复配置和不一致状态。自动化仅取得完成任务所需权限。外部审核、设备、证书等未实际完成时，保留具名 WAIT 和恢复条件。

## 5. W01–W24 施工分工（保持原 owner，不新增席位）

下列是原职责上的最终收口投影，不授予目录写权限。共享 S01–07 仍由原 owner 协调；W20/W17/W21/W24 重包滚动拆成独立叶子，空闲席支持，T0 唯一分配写集。不得取消已在执行的有效任务。

| 席位 | 施工目标与最小实际交付 |
|---|---|
| W01 | Hermes 真实 provider/model/auth、BYOK、Codex 登录态、模型发现和实际推理；模型适配接口与 Persona 配合 |
| W02 | T0/跨 Agent、工坊、Mid-turn Steering、持久任务与公开/私人人格注入，真实消费和恢复 |
| W03 | KB-771、维护、周期任务、真实恢复、零模型空闲；原学习与维护功能 |
| W04 | CI/架构清理、已知安全反例、RepairBench、全量产品入口矩阵及永久回归；协助独立评测但不自签 |
| W05 | WPE/Lima Guest、锁定依赖、Linux/x86_64 真实洁净安装与复建 |
| W06 | 正式 WPE/浏览器入口、真实业务页面、支付/认证跳转捕获、禁止静默回退 |
| W07 | AT-SPI/DOM/视觉/OCR、同窗口观察、Android Accessibility 支援 |
| W08 | 动作验证、MCP 真实效果、订单/支付/佣金独立 readback、重复效果与 UNKNOWN |
| W09 | 执行环境目录、真实主机探测、SSH 安装、云电脑配对与恢复、设备能力 |
| W10 | Android Kotlin/Compose、Phone Agent、真机后台屏幕/动作、Intent 与支付接力、平台设备数据 |
| W11 | Selkies 真实 capture/encode/transport/decode/input、断线/并发/性能 |
| W12 | 右侧资源视窗、浏览器 Normal/Perf、光学与坐标表现，DSH 预览叶子 |
| W13 | Remote 会话、HTTPS 远程执行、人工接管、跨设备支付与认证接力、会话恢复 |
| W14 | Vault、Keychain 接缝、Confidential VM、Apple/联盟/模型凭据最小权限与轮换、脱敏边界 |
| W15 | Apple/Google/QQ/微信账号实际认证、GitHub OAuth、邮箱验证、设备配对、Passkey、App Attest 适用验证 |
| W16 | 审批/隐私实际出网、支付授权、防重放、商户回读及商业账本权威、跨身份与撤权 |
| W17 | 统一 GenUI、Apple Maps/WeatherKit、真实品牌图标、MCP Apps Bridge、DSH 资源导航、生活服务与后台 UI 接缝 |
| W18 | Hermes/LibreChat/Gemini 迁移、四向分流、真实记忆消费/隐私隔离，Persona 个性化持久化 |
| W19 | 概念联动、学习、研究、脑爆、可信资源引用和原功能恢复 |
| W20 | 277 MCP 真实 discovery/auth/call、生活服务候选21项逐个接线、Visa/Mastercard 官方适配、联盟网络真实 API |
| W21 | 完整 Xcode、iOS 原生 Build/Test/Archive、签名、TestFlight 内部真机、Apple 框架/设备适配、ActivityKit 与 WidgetKit |
| W22 | 跨端设备/环境/模型设置、远程 HTTPS、APNs/通知、地图/天气服务跨端调用、真实设备目录 |
| W23 | macOS 原生 R2/Liquid Glass、V4.1/V4.5、全主题与真实录屏、设备及系统图标、Developer ID |
| W24 | Affiliate 商业管理、外部注册总表、Early Access/官网、ASC CLI/Xcode Cloud、发行/OTA/依赖锁/SBOM/公开脱敏和配对制品 |

E01：历史原件、需求及评测分母、证据矩阵、盲题隔离。E02：上游许可、版本、MCP/商业官方身份、设备/素材来源。E03：真实宿主/账户/签名/凭据/预算/缺档案与用户授权边界。独立验收席 T01（核心/Persona/可靠性/评测）、T02（真实运行/浏览器/设备/耐久）、T03（安全/隐私/商业与权限）、T04（视觉/客户端/业务 UI/安装/发行）按原合同滚动执行；E/T 保持生产源码只读，实际否决权继续有效。

## 6. 原24个重型验收包（按原始记录对账，名称为此前讨论的任务投影）

以下编号属于原重型验收包，不与独立验收席混淆；T0 必须对照原始表复核精确标题、门禁与在途状态，如有历史差异以原表为准而非重发或改号。

| 包 | 验收目标 |
|---|---|
| T01 | 24h Harness 真实连续耐久与任务恢复 |
| T02 | 72h WPE 真实连续耐久 |
| T03 | 8/16路浏览器并发压力，保留1/4/8/16实际矩阵 |
| T04 | 365天虚拟时间、调度及恢复，独立于真实时钟耐久 |
| T05 | 原1600+400题及证据恢复，不以新题冒充旧题 |
| T06 | 五模型同一真实 Harness 对照，实际 provider/model/effort/成本/时延 |
| T07 | 严格 MCP-500 业务评测及原失败子集 |
| T08 | 277项真实服务发现、注册、授权、工具调用及处置 |
| T09 | 登录、购物、地图、叫车、App 唤起、PAY03 真实支付和商户回读 |
| T10 | KB-771 逐条原件、检索和适用复现 |
| T11 | RepairBench 与历史故障永久回归 |
| T12 | 多 Agent 派工、真实消费、交付、冷恢复 |
| T13 | Persona 长期一致、跨模型、身份及私人数据隔离、最终 prompt |
| T14 | Memory 导入、回查、更正、遗忘及四向迁移 |
| T15 | Skill 发现、调用、撤权及实际宿主消费 |
| T16 | Plugin 安装、隔离、更新、卸载及 MCP Apps |
| T17 | GenUI、真实宿主动作、25增量标签与原有组件 |
| T18 | PDF/代码/浏览器/全格式预览及资源视窗联动 |
| T19 | 开屏、思考、调用、缩放、工坊 V4.1 与 CU V4.5 实际录屏 |
| T20 | 四主题、品牌/设备/文件图标全覆盖、真实动态 Favicon |
| T21 | BYOK、真实登录态、跨端重连、Apple/第三方授权 |
| T22 | OTA、断电、篡改、版本回滚、防回滚攻击 |
| T23 | 干净安装、卸载、迁移、双仓真实 CI、签名、TestFlight 与公开包 |
| T24 | 框架清理后全部原业务与新增业务全回归、运营与隐私边界 |

保留原 FULL_CLOSURE_GATES 69条、MACD01–12、PG01–10、MC01–06、原 Android、R18/B18/V18/P18、COL/CO/NS/PAY/IC、T0/H/IOS/MO/RR/UF、原 P11/P17/P19 等适用门禁；历史 1600/400、MCP-500、63 故障题、27失败/5未验证、394历史未通过、KB-771/1106来源/1402关联、24种子、22风险、120故障及12模板与8/4扩展按原记录对账，不缩分母或将历史统计当作最新状态；原至少1000独立任务、至少1000密封盲题扩充目标保持原约束，不擅自提升为新硬门禁。缺档案保留 MISSING_ARCHIVE，新题不冒充历史；真实/虚拟时钟、诊断/全量、直连HTTP/异构CLI/同Harness 分开报告。关键100%、严格适用综合≥95%、全功能可追溯覆盖100%沿原合同执行，其他待验/WAIT/UNKNOWN/FAIL 不计 PASS。新增业务追加到适用原门禁与叶子，不删除原任务。

## 7. 最终交付账表、否决门禁与发布顺序

每项功能保存 feature_id、原 requirement/gate、适用平台/系统/设备、owner、实际候选、准确 write set、入口、API/工具、授权、真实输入、预期与实际、独立 oracle、退出码、日志/截图/录像及 hash、实际外部结果、异常路径、回归 ID、时间和实施/验收者；原 REQUIREMENT→IMPLEMENTED→CONNECTED→EXECUTED→VERIFIED→PRESENTED→INTEGRATED→DELIVERED 八阶段保持独立。所有 PASS 必须绑定最终候选/制品，前序证据经影响分析和独立核验后才可继承。

最终提交以下可审查产物（沿现有 ledger、receipt、报告路径，避免第二权威）：
1. 全功能逐级入口/动作/平台/状态矩阵，包含原有全部功能与新增业务；真实覆盖率及逐项失败清单。
2. 外部平台与 Apple 服务注册授权总表，附真实申请/配置/调用/资格/审批/地区/结算状态；只显示凭据引用，不显示秘密。
3. 277 MCP/Skills/MCP Apps 真实接入和品牌图标/设备型号/许可覆盖表；每项实际验证与处置。
4. 支付及认证接力可靠性报告，真实商户回读、失败/重试、重复效果、设备路径和实际测试预算。
5. Affiliate 运营后台和真实归因/佣金确认/结算对账证据；未到结算日期或未获资格如实标记。
6. Persona 真实 prompt/盲测/跨模型及隐私隔离报告；公开人格与私人 overlay 的最终 diff 审阅。
7. 原 24/72h、压力、完整评测、永久回归与独立验收报告；归档缺失独立登记。
8. 全端视觉/交互证据、四主题/设备/系统兼容性、真实安装/升级/卸载和 TestFlight 内测回执。
9. 最终双仓锁、CI、SBOM、许可证、制品 SHA-256、签名/公证/OTA、公开净化导出、所有可达历史及二进制的脱敏报告。
10. 可直接操作的发行清单、版本说明、下载文档、用户授权项与明确已知限制。

硬性否决：实际越权审批、明文隐私泄漏、跨用户数据、重复不可逆效果、伪造支付/佣金/邀请/订单/安全证明/READY、错误源码或错制品、削弱原验收、未通过适用关键安全门禁、公开包含私人资料或有效秘密、实际构建/签名/洁净安装失败。目录、静态 UI、mock、HTTP 200、测试脚本存在、旧 SHA 或仅文档都不能算产品交付。无证据的功能不能宣称已经完成。

发布顺序：固定唯一源码候选→独立验收通过→配对发布树/source lock→可复现实际构建与签名→洁净安装和内部 TestFlight→公开净化导出与完整历史/制品扫描→发行清单及用户确认。全部首发范围适用门禁未满足则不宣告可直接发布；外部供应商尚未审批/真实结算未到期等不能承诺本轮必然完成。是否调整首发范围及正式公开/外部 TestFlight/App Store 提交由用户明确决定，不自动豁免 Android 或其他未通过功能。真实72小时验收须满足实际时长，不承诺提前通过。

## 8. T0 启动指令

立即进入现有 VNext18 最终收口。先对账真实主机、账本、最新双仓、工作树、已有 AGY 施工、原合同和在途验收；保留唯一主控、原席位、预算、权限和门禁。按本合同将确认的增量追加到既有任务，不创建第二账本或重复派工。优先接续真实耐久和安全修复，同时完成 Xcode/ASC/Android 环境与苹果服务、平台注册统一待办、MCP 及图标、全量业务接线、Persona、PAY03、官方 Agent Pay、Affiliate 和 Early Access。所有实际完成叶子即时提交可验收工件，由独立席位检查并滚动合流；连续相同根因两轮无新增证据时按原规则局部暂停，其他继续。用户已开通 Apple Developer Program，需本人完成的实际账号/2FA/协议、域名/支出/测试授权集中一次汇总。最后交付一套通过全部适用门禁的固定制品与发行依据，不以再次制定方案结束。

本文件由对话中的规划工作生成，未写入 GitHub、未执行任务、未创建外部账号、未启动付费服务；动态完成情况以真实宿主/账本和独立回执为准。
