> **2026-12-01 · VNext18 FINAL 现行收口入口（STATIC_GUIDANCE / NOT_RUN）：** [VNEXT18_FINAL](VNEXT18_FINAL.md) 统一恢复已确认产品缺口、严格交付与原验收；[FINAL_WORK_PACKAGES](FINAL_WORK_PACKAGES.md) 与 [FINAL_DISPATCH](FINAL_DISPATCH.json) 沿原32逻辑席、S01–07及真实账本滚动分工。此处替代相冲突的旧“仅验收”范围限制及旧派工优先顺序；最新 R2/V4.1/V4.2、冻结移动参数、全部原有效功能/验收、权限/预算不变。先对账实际 host、owner/epoch、claims、最新双仓及在途成果，不重做、不另立权威、不把静态文件算执行或PASS。Android 是否阻塞首个 Alpha 待用户明确决定；无正式发布/生产授权。

# WORK_PACKAGES · 32席准入、写集与依赖

> **下一阶段实际启动：** [EXECUTION_HANDOFF](EXECUTION_HANDOFF.md) 统一0级指令、#481/#482三方合流、既有32席滚动分工、全量增量合同、原失败复验及双仓交付。已有效主控移交直接继承；本说明不创建第二权威或宣称实施完成。

预置静态合同 / NOT_RUN。席位名称、总目标服从 [MASTER_CONTROL](MASTER_CONTROL.md)；启动方式见 [START](START.md)。1 T0 + 24 W + 3 E + 4 T 是同一工程的逻辑责任分工。表中路径是固定 V17R 已知接缝与建议责任边界，不是允许修改整个目录的 grant。T0 在实际 checkout 内核对 producer/consumer，冻结每个 attempt 的精确文件级 write set、版本、接口和测试；新增文件由对应 owner 明确登记。公共文件一时只有一个 owner；没有全局等待锁。若实际源码/接口与表不一致，先对账，按当前事实微调写集及依赖，不复制旧文件覆盖新实现。

## 1. 共享接口冻结点

以下是已有合同的冻结工作，不新增多个协议或调度权威；尽可能复用既有字段与行为。实际 schema 由对应 owner 读取当前代码后与消费端联合确定；未经实现不声明新字段已经存在。

| 冻结点 | 唯一协调 owner | 必须一起核对并交付的 producer/consumer |
|---|---|---|
| S01 主控与工程任务 | T0；W01/W02 提案 | 原账本/lease/epoch、trusted host binding、固定 GPT 主控身份、请求幂等、task/attempt/result 引用；W03、W22、W24 消费。旧 C0 停止新增派工并移交的真实回执。 |
| S02 环境与 Guest | W09；T0 审核公共合同 | 现有 mimi_environment.py/mimi_vm_runtime.py、environment/session/node/lease、capability、guest lifecycle；W05/06/10/11/13 的实际环境解析一致，禁止 VM→host fallback。 |
| S03 浏览器与 GUI | W06；W07/08/10/13 共同核对 | 旧 BrowserTransportPort 的 CDP 假定、WPE native guest 与 Linux/Mac GUI；observe/act/batch/verify/workspace/handoff/resume 的引用、场景代次、坐标、动作结果、未知效果。WPE 不做虚假 CDP 兼容层。 |
| S04 画面、输入、状态 | W11；W12/13/22 消费 | 同一环境/window/session/input owner/generation 的 capture、传输、解码、帧尺寸/scale/坐标映射、重连/keyframe 与状态恢复；普通/性能热切换不改业务状态。 |
| S05 Vault 与授权 | W16；W14/15 提案 | 现有 CredentialBroker/HostAuthority/RevocationFence、account/origin/scope/grant/expiry、opaque handle、受控密码输入及 cookie 导入、MGRS 实际适用条款；W08/13/18/22 消费；密钥不进入模型。 |
| S06 消息、GenUI 与材料 | W17；W18/19/20/22 消费 | 现有 v17m-turn-context/1、v17m-plain/1、SSE cursor、material/artifact/version/ref、committed UI state 与队列冻结、实际模型请求与用户可见内容；历史附件与引用预览接入 DSH 资源系统（`ui-sidebar-documentpreview` / `mimi-resource://`）；不新建 renderer。 |
| S07 客户端与发行 | T0/I0（同一 T0 可指定单文件集成人，不是第二 Agent 主控） | W21/22/23/24 的共享 shell/locale/style/feature registry/manifest/payload、原生桥/资源锁、签名和配对；所有 producer/consumer 使用同一固定构建，双主题不改任务授权。 |

冻结的实际工件写原 run/工作区（或既有受权工程文档约定的位置）：当前源引用、字段/兼容策略、错误/UNKNOWN/撤权行为、生产者消费者、精确写集、最小正负合约测试及验收映射。无新接口时直接引用旧合同和已有证据；不能为冻结而改已正确实现。临时 fixtures 仅用于独立叶子开发；共享接线完成必须跑真实路径。S01–S07 可按领域并行，T0 只协调共享边界，不要求亲自实现所有叶子。

## 2. 施工席滚动准入矩阵
“可先做”指在已授权实际容量内，不需要等待其他包的产品代码；写共享接口前仍须冻结对应合同。“合流前提”指必须有实际可用产物/合约证明，不以 worker 自称完成替代。

| ID | 可先做（D0） | 合流前提 | 交付物与独立 gate |
|---|---|---|---|
| W01 | 官方 Codex 登录/额度/模型能力与原 runners.py 实际路径预检 | 实际批准 GPT/认证/预算，S01 | 固定 binding、真实小型只读订阅调用回执，T0-09/R18-01；无实际认证标待验证 |
| W02 | 工程主控 admission/状态/决策/停止接缝、原 owner 状态核查 | W01 真调用、S01、实际 lease 移交 | T0=C0=秘秘自身计划派工、持久恢复、结果消费与原 owner 退出；T0-01/02/05/06/10、R18-01/02 |
| W03 | 找回 archive、bootstrap 实测、771索引与原账本关联设计；现有 routine 探针 | S01；完整原件才能 FULL_ARCHIVE；自动触发须 W02 权威接线 | 原 KB 数据/适用性/回执索引，确定性触发/停机/恢复；R18-02/03 |
| W04 | E01 供给真实失败，V17R 回归与22风险复现（不盲改） | 确认根因后按相关 S 点与 owner 获得写集 | 失败指纹、最小 RED/GREEN/负例、真实路径与永久回归；R18-03、原 H01–08 |
| W05 | WPE 2.54.x 固定来源/ARM64 最小 guest 构建与输入/帧探针 | S02/S03；真实 W09 环境贯通时合流 | 可重建 WPE guest、真实截图/输入、依赖锁/许可；B18-01/02 |
| W06 | 旧 CDP producer/consumer 清点、profile 兼容、WPE port 设计 | W05 最小 native 接口、S02/S03 | native transport、隔离 profile、下载/会话恢复；B18-02/04/05/09 |
| W07 | 真实 AT-SPI 可访问树/DOM/截图试验，ref 增量格式与敏感字段 | W05/W09 实际树、S03/S05 | 同一 scene/window 观察、增量、过期 ref 与缺失路径；B18-03 |
| W08 | action/batch/verify 的受控 fixture 与效果合同 | W06/W07/S03/S05 | 可取消/部分成功/真实验证/UNKNOWN，B18-04/V18-03 |
| W09 | Lima/Guest 实际宿主预检与最小镜像，已有 env registry 对账 | S02；真实 provider 能力 | 持久 guest/资源/生命周期、隔离挂载、无静默 host fallback；B18-05/09 |
| W10 | Mac Cua Driver 已有能力和 Linux Wayland/AT-SPI 输入探针 | W09/S02/S03/S05 | Linux GUI adapter 接同一协议，Mac 保持、环境不串线；B18-03/06 |
| W11 | 固定 Selkies 版本，独立 capture→decode 基线与许可核查 | W05/W09 实际可见帧、S04 | 单一候选图形服务、真实输入/编码/断线恢复；B18-07/08 |
| W12 | 现有 client 画面/输入叶子、普通/性能模式和 Xpra/noVNC 行为评估 | W11/S04/S07 | 本地解码/合成/光标/手势、模式不丢状态；B18-08 |
| W13 | 原 BrowserHostService/Profile/Takeover/Native bridge 的回执与冷恢复审查 | W06/W09/W10、S02/S03/S04/S05；实际传输 W11 | Guest/节点会话续接、单 input owner、文件传输 hash、原未知效果对账；B18-05/07/09 |
| W14 | 原 CredentialBroker 持久化/系统密钥库实际能力、原有合法会话引用审查 | S05 | Vault 存储/opaque handle 与隔离、无明文外泄；V18-01 |
| W15 | 自有 RP/设备配对的成熟库预研；现有登录接管和安全输入链审查 | W14/S05，第三方站点/GUI 实测依赖 W06/10/13 | 自有 Passkey、设备撤权、合法 Cookie 导入/密码/真实站点接管；V18-01/02/03 |
| W16 | 既有权限、MGRS 草案/现行适用条款、placeholder gateway 真实模型请求入口取证 | S01/S05；实际 GPT/DS/GUI 链 | 现有权威扩展与撤权/持续委托/数据流回执，V18-03/04、T0-11 |
| W17 | 现有 GenUI、v17m 状态/材料/文本映射及模型样例实测 | S06/S07；实际模型/工具能力 | 普通续问/队列/跨端一致、局部数据更新、真实图文/成果交互；P18-02 |
| W18 | 授权内真实用户宿主资产清点，已迁能力与尚缺绑定区分；**导入与迁移选型与入口/去向施工（2026-12-01 补充，PLANNED / NOT_RUN）**：复用固定版本 Hermes Agent Importers（实测 OpenClaw/Claude Code/Codex/Cursor/Grok Bot 等增量同步与真实支持范围）+ LibreChat 原生解析器（ChatGPT/Claude 历史）+ Gemini Google Takeout 解析器 + 快速记忆导入（文本提取与分类）；迁移控制/去重/回滚由现有 V17M 承担；固定上游版本、核验 LICENSE 并保留归属。**入口放置（废止原单独“数据管理”入口）**：主入口 `设置 > 个性化 > 导入与迁移`（个性化内固定顺序：`Custom Instructions` → `Memory` → `Import and Migration`〔副标题 `ChatGPT, Claude, Gemini and other agents`〕 → `Interaction Preferences`），仅两个快捷入口（首次启动模型与执行环境配置之后、记忆管理内 `Import existing memories` /「导入现有记忆」），三路由复用同一组件；能力中心与资料库禁止设导入入口，不新增一级导航，不改冻结 R2 布局。**四向去向路由**：导入对话→`Chat History`（会话历史）、附件→`Library`（资料库 / DSH 资源系统预览）、长期记忆→`Memory Management`（记忆管理 / Mimi 四层记忆，单库无第二套 DB）、Skills 与 MCP→`Capability Center`（能力中心，仅作为已迁能力使用去向，不放导入入口） | S05/S06；W14/16 账号能力；V17M `personal_migration`、Mimi 四层记忆、DSH 资源系统 | 实际 Agent/MCP/Skill/项目/持续任务及对话历史/快速记忆迁移、三入口路由、禁入位置与 R2 冻结校验、四向去向验证（分项列出真实来源导入/重复去重/回滚/检索/附件预览五类证据，未实施/未实测明确标注）；P18-01、P11 |
| W19 | 已集成学习/脑爆路径与研究复核，先跑实际对话场景 | S06、W17 对象状态、实际模型 | 可自然解释/探索/切换、概念证据、持久学习与有效追问；P18-02 |
| W20 | 文件、研究、视频/视觉、现实业务现有路径与真实场景固定 | S03/S05/S06；W08/17/18 对应能力可用 | 端到端任务→工具→结果→续作，真实文档/来源/操作效果；P18-01/02、V18-03 |
| W21 | Xcode/现有工程盘点、真实 iOS target/scheme、独立壳及文件/分享/权限 | S07；真实移动服务 W22 | clean iOS build、原生宿主、移动交互；IOS01/03/06/07 |
| W22 | 既有 HTTPS ingress/身份/会话远程恢复、APNs 能力核查 | S01/S04/S05/S06/S07；W02/W13/W15 按功能 | 安全远程真实登录、跨端同任务、通知/接管、手机统一主控入口；IOS02/04/05/06 |
| W23 | 前端现有 token/motion/主题/动效清点与隔离叶子 | S07；W12/W17 等共享消费接线 | 同 App 四组合、9 类动效、实机性能/Reduce Motion，MO01–09/IOS07 |
| W24 | 全 UI 工程字样清点、产品文案、签名/发行配对预检；M07/M08 并行叶子 | S07；实际 W21/22 的可安装范围；正式发布另需相关 T gate | RR01–06、IOS08–10、真实 TestFlight 与双仓配对 CI/来源锁；未就绪功能如实限制 |

W04、W20、W24 不是要求由一位 worker 顺序做完所有子项。由 T0 将独立的已确认根因/端到端场景/文案与发行工作拆成互不重叠的子任务，复用已释放 W 席；不增加并行总控或重置任务身份。单文件冲突、同账户外部效果及同 GUI session 严格排队；其他无依赖包继续。每个包内只读研究、隔离 fixture/build 和写入共享合同分开，不能将前置探索未结束当全局锁。

## 3. 取证与独立验收的交接

| 席 | 交付给原账本/施工者的实际证据 |
|---|---|
| E01 | 原研究 ID/原文或 locator、访问范围、触发条件、局部适用性、失败 transition、候选根因与 repro；不能将 771 记录或 394 严格 MCP 失败冒充同数产品缺陷。 |
| E02 | WPE/Lima/Selkies/AT-SPI/Vault 等实际版本与许可/分发义务、依赖闭包与安全更新、目标 OS/ARM64/实际 GPU/codec、网站/基准与可重复测量；对照只在隔离环境。 |
| E03 | 实际宿主/账号/用户资产及授权、MGRS/隐私适用性、真实 Apple/Xcode/签名/服务入口与用户任务/学习 IUI 研究证据；缺项标具体 gate。 |
| T01 | 独立固定 #479 T0-01–12/R18-01–04、V17R H01–08；主控接管/真实故障/新 holdout、实际模型与恢复；未执行不计 PASS。 |
| T02 | B18-01–10；固定 WPE/VM/GUI/图形真实路径，对照与 72h 稳定性，先冻结样本和环境。 |
| T03 | V18-01–04；授权、跨身份、凭证/Passkey/Cookie、未知效果、隐私；同变更实施者不可自验。 |
| T04 | P18-01–05、IOS01–10、MO01–09、RR01–06 及既有发布门禁；按可验收叶子拆独立子任务，已释放的合格 T 资源可协助，不降低只读/独立要求。 |

测试证据统一按 [V18_ACCEPTANCE](V18_ACCEPTANCE.md) 与原 AGENTS/receipt 契约填写；每个席的验收回执指出具体 candidate SHA/artifact、实际环境与断言，保留未执行及外部阻塞。T 席可并行早验收已固定、彼此独立的叶子，并在最终集成后复验受影响及下游，不等全部 W 完工才开始，也不重复全量已有效验收。
