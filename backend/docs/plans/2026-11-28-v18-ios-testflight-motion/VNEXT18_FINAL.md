# VNext18 FINAL · 产品交付总合同
2026-12-01 · STATIC_GUIDANCE / NOT_RUN · 用户要求重新收敛并提前布置分工

## 0. 唯一入口与权限
本文件为现有 VNext18 的最终施工入口，不是新版本、第二总控、第二账本或验收结果。沿实际有效 T0=C0=秘秘、GPT 工程主控、owner/epoch/lease、原 32 逻辑席位、预算和期限继续。原 START、MASTER_CONTROL、EXECUTION_HANDOFF、WORK_PACKAGES、INTEGRATION、根 AGENTS、MGRS、所有原有效合同和断言继续适用；仅本轮用户已明确改变的范围按本文件和具体视觉权威处理。原“只做验收不施工”的范围限制不再阻止下列已经确认的产品缺口修复；不授权额外功能扩张。NEXT 和真实原账本仍是唯一动态进度来源。分工见 [FINAL_WORK_PACKAGES](FINAL_WORK_PACKAGES.md)，机器可读静态派工及门禁映射见 [FINAL_DISPATCH](FINAL_DISPATCH.json)。禁止为本合同另建运行状态库、重复发任务、修改工程总控模型、擅自扩费用/期限/权限、正式公开或部署。发布范围变更须用户批准；Android 完成必须保留，是否阻塞首个 Alpha 尚未单独批准，不能擅定。

## 1. 固定观察、接续与需求保全
本次 GitHub 读回：开发 #481 integration/vnext18-20261128 = 99a4b4db94b0d987dcf653dd5040c41e3a303606；发布 #27 = fba52a7393aa909b22ea541565cf2c3888caffec，其 sources.lock 锁定开发 0b1231211b8cc000cd093bdf937bbe557d2c8590。两者未合并，差异含 Android 静态指导。#489 非视觉 aeb207c3、#492 浏览器 bca5371b、#493 能力中心 88537447、#494 iOS f08b8418 等仍是独立候选。实际接续以最新真实 host/ledger/ref 为准，不回退至这里的观察 SHA，不覆盖在途或未推送工作。对各候选做 merge-base、独有变更、重复补丁、共享接缝、证据和下游影响审计；仅合流实际有效成果，不能直接把旧分支报告标成新主候选 PASS。
已知较早证据：
- [非视觉严格69项](https://github.com/mor765504-gif/assisthub/blob/evidence/v18-nonvisual-20261130/docs/evidence/v18-nonvisual-20261130/final/fixed-candidate-69.json)：aeb207c3 上 13 FAIL、46 UNVERIFIED、10 其他非通过，promotion_ok=false；不是最新候选实测，不代表所有模块故障。
- [业务回读](https://github.com/mor765504-gif/assisthub/blob/evidence/v18-nonvisual-20261130/docs/evidence/v18-nonvisual-20261130/final/domain-readbacks.json)：早期明确要求先批准的文件写入实际发生而审批为空；真实产品入口捕获请求出现合成邮箱原文（未外发）。优先复现与修复；若已修复用最新候选独立证明，不重复制造缺陷。
- [视觉原件索引](https://github.com/mor765504-gif/assisthub/blob/evidence/v18-visual-20261130/docs/evidence/2026-11-30-v18-visual/final/README.md)：真实 Web/Mac、工坊及 GenUI 部分证据，未通过最终验收；真实 iPhone/iPad 可识别但未安装，旧候选录像不可替代 V4.1/V4.2 验收。
- [MCP抽检](https://github.com/mor765504-gif/assisthub/blob/evidence/mcp-ui-spotcheck-20261201/docs/evidence/2026-12-01-mcp-ui/README.md) 与 #493：早期 503 已有独立修复候选，两个样本仍无真实第三方授权/业务回执。
先从所有原合同、用户新决定、实际路由/CLI/tool registry、平台功能、发行清单和证据双向建立完整映射。任何缺源码、缺入口、缺测试、缺证据或已退役路径都保留一条明确处置，禁止依当前实现缩小需求分母。当前实际代码与静态文档不一致时由 T0 对账而非照搬旧代码；未确认新视觉参数不可擅自冻结。

## 2. 八域产品范围（并行分类，不是新席位）
### F1 Harness、协作、可靠性
沿 S01/S06 及 T0-01–12、R18、COL、REL、KB、AC、RET。唯一总控、跨组跨窗真实消费、持续委托、维护、异常/UNKNOWN 对账、版本修订和恢复。Mid-turn Steering 在真实运行轮次内引导；区分 steer、queue next、interrupt/stop、requirement revision、已经发生的副作用。实际读取所选端口能力与回执，不能把普通消息入队称为 mid-turn steer。个人 Agent 不得无约束递归修改自身/生产代码。保留学习、脑爆、研究、日程、通知、Skills 等原功能，不以新重点挤掉旧功能。
### F2 模型供应商与账号
直接继承固定 Hermes 的真实 provider/model/auth 能力；现有 deploy/mimi_cli/mimi_onboarding.py 和原 Vault/身份机制为接缝。设置独立「模型供应商」「模型配置」；供应商列表源自实际宿主，详情按认证类型呈现。API Key 安全输入、官方默认/自定义 Base URL、协议、Model ID/发现、本地模型、连接测试、保存/撤销/失效重连；仅支持真实 provider 能力，不硬编码五家。自定义 URL 由宿主受控访问，不把凭据发送到其他端点或交给模型；本地地址按所选执行环境解释。实际最小推理验证后才显示可用，配置/模型发现/推理验证分层。修复 commercial/feature.js 接口失败也写 configured:true 的路径。Codex 登录态复用 Hermes 支持的现有登录检查及授权流程，用户确认复用/重新授权，状态与可用模型读回；不制造 OAuth，不复制登录态到前端，秘秘注销不擅注销外部原账户。秘秘账号、模型供应商账号、设备身份分离；BYOK/自部署无官方账号、邀请码或强制付费。聊天输入框加号承载模型选择，不改变 R2 顶栏；进行中任务的路由/版本受原权威约束。
### F3 MCP 生态与 Apps
保留原 277 候选、分类、NS01–03、RC02 和原严格 MCP-500。对实际官方提供者、endpoint/包版本、auth、许可、scope、地区逐项核验，不将官方 Registry 登记当商业平台官方身份。复用现有 Stdio/HTTP 等实际 transport、bound_mcp、registry/HostAuthority/MGRS；标准 MCP 用有界并行 discovery/initialize/tools/list/resources/read/call，无需为每家手写垂直契约。官方 SDK/API 及第三方 MCP 仅按真实来源、许可、接口与权限接入；非官方明确标注。只需账号的服务可以 WAIT_AUTH，目录不冒充连接，协议可用不冒充业务可用。OAuth/DCR/PKCE 仅按提供者实际能力，凭据留 Vault。服务自带 ui:// 资源通过现有 MCP Apps Bridge 隔离渲染；无 UI 的复用 GenUI，真实工具回传与 MGRS 作用域；15 个官方示例不等于 15 个商业服务。能力中心统一品牌列表、真实连接状态、授权/断开/撤回；不新增第二目录或 renderer。私人 QQ/微信等原禁止私人聊天控制边界同样覆盖 Android/浏览器/插件。
### F4 执行环境及云电脑
独立恢复 CO01–03、B18-01–10、RC03/05 等原合同，不以 F13/CPS 推荐或 SSH 指纹夹具替代。独立设置「执行环境」和聊天加号选择入口；复用设备目录与真实状态。连接已有 Mac、导入用户自有服务器、可选月付购买（不自动购买、不由永恩自租转售）；真实规格/地区/价格有来源，明确安全能力。SSH host key 核对、真实 OS/架构/能力/资源检测、授权安装、健康、HTTPS配对、实际任务、关客户端持续运行、远程画面与输入、人工接管、断网重启/任务恢复、解绑撤权、OTA回滚。普通/性能模式不得切换任务身份或宿主；严格同 environment/session/generation；WPE 唯一正式 Agent Browser，Lima/Selkies 及原 GUI 适配路径，禁止静默回退；实际 1/4/8/16 Task Spaces 和72h/24h合同继续。云电脑最低安全条件以用户现行决策和真实证据核定，不能把腾讯云商品名称 CVM 当 TEE，也不能把普通 VPS 标成达到 Confidential 要求；不满足者不得静默降级启用。Mac 本地可信、加密、硬件 SNP/TDX 分级与真实证明见 F7。
### F5 原生客户端与视觉
macOS R2 的17张参考和交互目标；保留 R2 最新 TARGET、32项非冲突确认参数、移动12组冻结组件、两主题×深浅、9类动效、系统原生 Liquid Glass、纯白正文、现有导航。入口左加号/右发送停止，首发 ASR 延期，音频文件处理保留。工坊 V4.1、Computer Use V4.2 只按 docs/design-authority/optical-motion-v4/ 可执行参考及真实产品代码；不恢复 V5/V6/V7 等废止变体，不生图。V4.2 移动无焦点、停为6.5px圆点、点击无额外波纹、接管清除 Agent 指针。真实四主题、事件/坐标、像素差及性能录屏；参考素材缺失标缺失，不假称原片校准。
iOS 复用 #494 原生 SwiftUI 首版与 #492 实际 HTTPS/浏览器基础；优先取得实际构建/IPA/签名/真机聊天、流式、停止、历史和配对证据。高级功能经既有工作区可达时如实标注非完整原生。独立先交可审阅内测制品，不把该阶段宣布全量 RC；签名、Xcode 或云构建条件缺失按原权限等待，不上传凭据。Android 参考 Mika 的 Phone Agent 实现方式（不整体复用 Mika，不继承其独立 Agent loop/记忆/品牌），在 [ANDROID_PHONE_AGENT_OPEN_SOURCE](ANDROID_PHONE_AGENT_OPEN_SOURCE.md) 原设备/授权/真机边界下实现；其旧 Reuse 段只能按具体机制参考，任何直接采用的代码须核许可与用户选择，不整仓导入。保留 Android 原生真实后台屏幕、应用控制、前台隔离、授权、恢复、禁止私人聊天控制的目标；Android 是否首个 Alpha 阻塞由用户决定。
### F6 文件、概念与迁移
直接复用 DSH 适用文件预览、文件树、资源导航、标签页、定位源码（固定实际版本与许可/依赖，保留声明）；Mimi Core/material_ref/artifact/ref/MGRS 仍是权威，不能复制 DSH Harness、Electron 外壳或新建第二资源库。PDF、Office（docx/xlsx/pptx）、CSV/TSV、Markdown、代码、JSON/YAML、HTML、图像/SVG、文本、音视频、压缩目录、EPUB、字体及适用 Quick Look 按真实支持与限制逐格式验证，不能以下载或文本摘要算原版预览。HTML、SVG、宏、压缩包及不可信文件隔离、大小/解压限制、防路径穿越；普通预览不执行宏或脚本。用户点击聊天文件、页码/行号/单元格、概念、学者、论文、地点、任务、设备、连接器、GitHub PR、GenUI 产物，统一资源导航按宿主可信引用/版本/权限打开对应右侧 R2/移动 Sheet 或全屏，返回保留滚动/草稿；概念展开区分有来源解释与推断，不能自动造实体或来源。
已确认 Hermes Agent Importers + LibreChat 解析 ChatGPT/Claude，补 Gemini Takeout；现有 adapters/personal_migration、V17M API/向导、Core 四层记忆为权威，固定可复用上游与许可。入口设置→个性化→导入与迁移，首次启动可跳过、记忆管理快捷入口；快速记忆文本、官方 ZIP、授权宿主本地扫描三方式。分流原始历史/分支/时间、长期记忆候选、项目/工坊、附件、用户指令、Skills/MCP、暂停例程；原平台助手文本不能成为当前授权，不复制裸 Token；权限需重新确认。真实归档解析、缺失原件如实、差异预览/冲突/去重/撤销、检索原文、继续对话/记忆真实消费、跨 profile 隔离。长期记忆不灌入全部历史。
### F7 隐私、安全、审批
优先从早期失败实证重现两个关键路径，T03 独立观察 actual effect 与最终序列化边界；未经修复验收的对应能力不得晋级。审批由现有权限权威及副作用边界强制，区分已授权普通动作与确需显式批准的动作，拒绝/撤权/取消/超时/UNKNOWN 及实际副作用核对。保护模式所有覆盖的 T0/内部辅助模型请求经唯一 placeholder gateway；覆盖中文/混合、Memory/历史/附件/工具返回、辅助推理、重试/SSE、持久化和撤权。真实最终出网 canary 核验、误识别/性能、失败阻断，不降级明文。外部 Agent 私有路径不冒称已保护。MC01–06、PG01–10、Vault/Passkey/设备、真实硬件证明与分级继续；无硬件/签名/配置则 WAIT，不擅改 FileVault 等宿主安全设置、不宣称零访问。
### F8 账号、OTA、商业及发行
原 A01–05、U01–05、BZ01–15、PAY01–02、L01–04、RR/IOS 等合同保持。QQ/微信/Google/Apple 真实登录按许可和凭据，账号/模型/设备独立。签名 OTA、回滚、防篡改/回滚攻击、Mimi Pure 保留选择，官方 T0 和 BYOK 计费独立，Level0 API 持久SSE/取消/对账/账单、真实沙箱支付与用户最终接管。未授权真实支出、退款、采购和正式支付不得执行；外部凭据等局部 WAIT。开发仓唯一源→固定配对发布仓→独立脱敏公开导出；真实签名/干净安装、SBOM/依赖/许可、source lock、公开可达历史与二进制脱敏检查，README 简繁英及可核验能力声明。实验功能不默认启用；私仓/历史不直接公开，未授权不公开发布、合 main 或部署。

## 3. 产品交付矩阵及反假阳性
每个原需求和新目标绑定 feature_id / 原合同命名空间与 gate_id / 平台 / state / case / owner / actual attempt / candidate。八个阶段独立记录：REQUIREMENT、IMPLEMENTED、CONNECTED、EXECUTED、VERIFIED、PRESENTED、INTEGRATED、DELIVERED。不是新账本或新 PASS 标签；复用原 ledger/receipt，机器映射及实际状态不由 Markdown 推断。无 UI 路径记录真实 CLI/API 操作录像或日志，适用性由独立 T 审核；普通失败/加载/空态/权限/撤回/取消/离线/恢复/并发等按原合同逐项。每个适用功能必须实测实际入口、producer→consumer→effect、独立结果、异常/负例、实际 UI 截图及交互录像、最终安装。所有证据绑定真实候选/制品hash/环境/身份/输入/权限/预期/实际/独立 oracle/命令及日志/实施者与验收者/时间/回归ID；缺字段不可晋级。旧证据保留原 SHA，仅明确影响分析、独立核验后继承，绝不重标SHA。
永久拒绝：目录/工具数=接通；模式选择=推理可用；Swift parse=IPA；本地 SSH key=云部署；消息气泡=真实消费；上传 ZIP=记忆消费；下载=预览；虚拟时钟=真实耐久；少量诊断=全量评测；配置/来源锁=制品；CSS fixture=真实原生/动画；假 ready/硬编码 provenance/空断言/伪回执/错候选/缩分母=PASS。负例测试和评分器由独立验收控制，W不得改弱断言自批。

## 4. 原验收分母与晋级（不可重置）
原 FULL_CLOSURE_GATES.json 69条完整保留；MACD01–12、PG01–10、MC01–06、Android 合同 A01–10（与账号 A01–05 用合同命名空间区别）、R18/B18/V18/P18、COL/CO/NS/PAY/IC、T0/H/IOS/MO/RR/UF、原 P11/P17/P19 和其他适用继承门禁全部继续。新映射不是第二评分器。原1600非盲+400盲、27失败/5未验证、63故障题、500严格MCP及394历史未通过，771记录/1106来源/1402关联、24种子、22风险、120开发故障/12模板及8/4扩展保留；实际待复现子集从原记录逐项对账，不重置成历史数字。保留原新增独立任务至少1000、密封盲集至少1000扩充目标（原计划目标，预算/适用题量冻结，不擅自升格为新增硬门禁）。缺归档 MISSING_ARCHIVE，新题不得假称旧题。五臂实际 provider/model/effort、统一真实 Mimi Harness、工具/权限/状态与独立评分；直连 HTTP、Codex/AGY 独立 Loop/CLI 分开报告。安全等待可通过治理断言，不等于业务完成；虚拟24h/72h/7d/30d/365d与真实24h/72h分列。关键100%、严格适用综合≥95%、全功能可追溯覆盖100%不变；PASS只对对应独立证据层，其他 FAIL/PARTIAL/UNKNOWN/UNVERIFIED/NOT_RUN/WAIT 不计PASS，N/A需独立理由并保留原始分母。实际审批、保护模式泄漏、跨身份、重复不可逆效果或虚假安全状态关键失败不得用平均分掩盖。

## 5. 实际调度、合流及交付
按 [FINAL_WORK_PACKAGES](FINAL_WORK_PACKAGES.md) 保留原席位与 S01–07 单 owner，精确 write set 在实际 host/ledger 中冻结；独立叶子滚动，先安全复现/iOS构建/供应商/MCP/云电脑/资源迁移，其他同时继续。E/T只读产品源；独立判定不自批。原未完成任务复用ID，不因分组改名重开；两轮同根因无新增证据局部暂停，其他继续。每个 attempt 必须提交实际工件/回执/具名阻塞，禁止只发计划、空转刷token或反复汇报百分比。T0分批接受、整合共享接口、下游复验，失败局部回滚；保留已发效果先对账。实时时长不足不宣称完成，不阻塞独立任务。
最终固定唯一候选，双仓真实本地 CI、来源锁、配对、依赖/SBOM/许可、实际构建和独立干净安装/任务/取消/恢复/升级/回滚。远端 required checks 计费阻塞如实保留，不绕过或记PASS。交付完整可点开截图/录像/日志、门禁矩阵、实际文件/制品/hash、未完成和用户需处理项；绑定同一最终源码或记录有效继承。只在原规则允许且真实满足适用门禁时认定 RC；未满足而调整首发范围需用户明确批准，不把 Alpha 当自动豁免。仅在授权范围准备私有可审阅发行草稿，正式发布/生产另按原授权。

## 6. 现有 T0 的接续命令
继续既有 VNext18 FINAL。先在实际工程宿主读根 AGENTS、NEXT、原账本、最新双仓和在途 claims，读取本文件及两个分工文件、原全部有效合同。保留唯一 T0=C0=秘秘和32逻辑席位，核对真实身份/预算/容量；立即领取已就绪且无冲突叶子，按实际结果滚动派工，补齐原功能、真实业务和独立验收；不要另写总方案、重置账本或擅自发布。以实际回执闭环，不以本合同作为完成证明。
