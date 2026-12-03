# FINAL_WORK_PACKAGES · 既有32席最终交付分工
2026-12-01 · STATIC_GUIDANCE / NOT_RUN

这是 [VNEXT18_FINAL](VNEXT18_FINAL.md) 的分工投影，沿 [WORK_PACKAGES](WORK_PACKAGES.md) 原职责与 [INTEGRATION](INTEGRATION.md) 原 I0–I5。没有新席位、独立总控、运行队列或授权。所有表格责任是建议的逻辑协调 owner；真实 claim、active worker、精确文件写集、预算和调度由当前 T0 从原 ledger 对账。若同席已在执行，不取消或覆盖其实际工作；先交付/安全接续，独立就绪叶子由空闲 W 席承担，原包责任 owner 协调。优先级不是额外权限或固定并发配额。

## 1. T0 与共享接缝
- T0 唯一实际 GPT 主控：I0 reconcile 实际三仓和原 ledger、真实 owner/epoch、在途 worktree/attempt/未知效果、剩余预算与物理资源；逐包核对实际成果，按原授权派工；维护需求覆盖、原门禁和候选 provenance，唯一合流/发布裁决。不重新执行已有效的主控移交。
- S01=T0（W01/W02 提案）；S02=W09；S03=W06；S04=W11；S05=W16；S06=W17；S07=T0/I0。保留旧 S01–07 完整契约。共享 route/schema/feature registry/manifest/payload/style/token、身份与凭据、renderer/source lock 文件逐路径单 writer；各 W 提交最小 proposal/测试给该 owner，不各自改同文件。每个任务在原账本冻结精确 write set 和消费端；下表是接缝范围，不是目录写权限。

## 2. 24 个 W 逻辑席位
| 席位 | 主域 | 优先 | 责任 | 首个真实可交付叶子 | 接缝与协调 | 独立验收 | 原门禁/合同 |
|---|---|---|---|---|---|---|---|
| W01 | F2 | P0 | 供应商/模型与 Codex | 实际 Hermes/Codex 凭据与 provider/model 能力读取；复用认证/设备码；BYOK/自定义协议的宿主测试及连接真实推理；保持工程 GPT binding | mimi_onboarding.py、现有 Hermes provider/auth/模型发现接缝；S01/S05/S06；与 W14/15/22/24 协调 | T01/T03/T04 | T0-09、R18-01、BZ01/02、F2 |
| W02 | F1 | P0 | 主控、轮次内引导与跨窗协作 | 从真实现有 owner 续接；验证实际 steer/interrupt/queue；A→B→A 必需材料进入请求、独立消费和交付；无第二主控 | 原 parallel_control、orchestration/collaboration seam；S01/S06；W17/22 消费 | T01 | T0-01–12、R18-01/02、COL01–04、RC01/04 |
| W03 | F1 | P1 | 维护与 KB | 恢复真实 KB 正文/原件/哈希、逐条适用性与检索进入实际维护请求；idle 零模型调用、持久触发/停机/重启 | mimi_maintenance_daemon.py、kb_disposition.py、原 ledger/KB；S01；E01 | T01 | KB01–03、R18-02/03、RET05 |
| W04 | F1 | P0 | 可靠性、真实失败修复 | 先复现审批/隐私反例协助 W16；审计严格69项与原历史失败；冻结原题/新题、五模型真实同 Harness、故障修复与永久回归 | 原 eval runner/RepairBench/closure verifier；按实际根因获精确写集；E01/T01 评分隔离 | T01/T03 | AC01–08、REL01–03、R18-03/04、H01–08、P11/P17/P19 |
| W05 | F4 | P1 | WPE Guest 与 Linux 安装 | 复验真实 ARM64 WPE 2.54.x guest 重建/启动，锁依赖/许可；x86_64 洁净安装真实 host 能力核对，不引入旧内核 | 现有 WPE guest/依赖构建；S02/S03；W09/06 | T02 | B18-01/02/10、RET02/03、RC08 |
| W06 | F4 | P0 | 浏览器生产接线 | 审计 #492 与 #489 实际独有补丁；正式 Web/CLI/model 到 WPE native，真实目标操作、会话恢复及禁止 legacy 回退 | adapters/browser_runtime 现有 native transport 与 bridge；S03 owner；W05/07/08/13 | T02/T03 | B18-02/04/05/09、RC03、RET02 |
| W07 | F4 | P1 | 观测、可访问性 | AT-SPI/DOM/图像同窗口与场景代次、过期ref、中文输入/敏感内容；空闲后支援 Android Accessibility/观察叶子（W10 协调） | 现有 perception/observation adapter；S03/S05；不改 Android 之外的客户端合同 | T02/T03 | B18-03、Android A03/A07 |
| W08 | F4 | P0 | 动作与独立效果核验 | 真实 act/batch/verify、撤权/取消/超时与UNKNOWN；为 MCP 通用调用结果独立 readback 复用动作契约；不得仅按 HTTP 200 判业务完成 | 现有 browser actions/authority seam；S03/S05；W16/W20 | T02/T03 | B18-04、V18-03、RC02/03 |
| W09 | F4 | P0 | 云电脑及环境生命周期 | CO01–03 实际主机能力、SSH/import_and_install_host、真实安装健康及关客户端仍执行、冷恢复；现有设备目录/VM 统一 identity | cloud_onboarding.py、mimi_environment.py、mimi_vm_runtime.py；S02 owner；W13/14/15/22；仅授权测试宿主 | T02/T03 | CO01–03、B18-05/09、RC05 |
| W10 | F5 | P0 | 原生设备执行与 Android | 保留 Mac/Linux GUI 原有回归；参考 Mika Phone Agent 实现方式、固定上游依据；Android 设备 executor/后台虚拟屏幕/真机操作，分离主控与凭据 | 现有 Mac Cua/Linux GUI adapter 与拟议 Android 模块（先登记新路径）；S02/S03/S05/S07；W07/15/21/22 | T02/T03/T04 | B18-03/06、Android A01–10 |
| W11 | F4 | P1 | Selkies 真实画面与输入 | 实际 capture→encode→transport→decode→input→readback；断线、并发和性能基线；硬件能力不假定 | 现有 selkies_stream/native stream；S04 owner；W09/12/13/22 | T02 | B18-07/08/09 |
| W12 | F4 | P1 | 呈现、性能与资源视窗 | 正常/性能模式真实热切换、坐标和光标、原业务状态保持；空闲后支援 DSH preview renderer 叶子，由 W17 统一资源导航 | client stream/input/presentation；S04/S07；DSH preview 仅授予精确 renderer 写集 | T02/T04 | B18-08、CU V4.2、F6 文件预览 |
| W13 | F4 | P0 | 远程设备、会话与接管 | 云端/本机同 device/environment/session，真实远程画面、输入、接管返回、文件 hash、配对后恢复；补足 CO02/03 正式入口后端 | BrowserHostService/Profile/Takeover/Native bridge 与 cloud device host seam；S02/03/04/05 | T02/T03 | CO02/03、B18-05/07/09、RC05 |
| W14 | F7 | P0 | Vault 与机密工作区 | API 密钥与外部账号留真实宿主 Vault；MC01–06 按实际硬件/加密/证明分级，密钥轮换/撤权、隔离与回滚；无真实 TEE 不授等级 | CredentialBroker/Vault/mac_confidential/workspace_crypto/device_attestation 实际接缝；S05；W15/16/09 | T03 | V18-01、MC01–06、RC06、PG07/09 |
| W15 | F2 | P0 | 认证、设备配对、安全输入 | 产品账号 OAuth/PKCE/Passkey、Hermes/Codex 复用授权流程与失效重连、统一凭据授权 UI 数据合同；移动/远程配对与撤销；第三方凭据缺则 WAIT | account_auth、原 credential/RP/配对 API；S05/S07；W01/14/16/22 | T03/T04 | V18-01/02/03、账号 A01–05、IOS02/04、F2 |
| W16 | F7 | P0_CRITICAL | 审批与隐私实际出网 | 优先复现早期未批准写文件及合成邮箱明文请求；统一副作用闸口、明确审批范围；真实保护模式 final request、中文/混合、SSE、辅助、持久映射/撤权和防绕过 | HostAuthority/RevocationFence、deploy/hermes/privacy_gateway 与实际产品入口；S05 owner；W04/14/15/08/17；T03 独立评分 | T03 | V18-03/04、PG01–10、MGRS G01–14、RC06 |
| W17 | F6 | P0 | GenUI 与统一资源导航 | 真实 GenUI/来源/文件点击；复用 DSH 资源导航、预览注册、标签页与定位；MCP Apps 标准 Bridge 保持原权威；适配 R2/iOS/审批、文件和概念 | frontend/web/shared/genui、shared/workshop/artifacts.js、现有 material/ref/SSE；S06 owner；W12/18/19/20/21/22 | T03/T04 | P18-02、RC07、UX05、F3 Apps、F6 |
| W18 | F6 | P0 | 记忆与历史迁移 | Hermes Agent Importers + LibreChat ChatGPT/Claude；补 Gemini Takeout；实际导出 ZIP/文本/本地扫描，现有 V17M 分流、去重、回滚、原文检索及真实记忆消费 | adapters/personal_migration、frontend/{server,web}/features/personal_migration、mimi_memory 接缝；S05/S06/S07 | T01/T03/T04 | V17M A01–10、P18-01、RC07、F6 |
| W19 | F6 | P1 | 概念联动、学习与脑爆 | 对话实体/概念/文献等可信引用与 detail resolver；保持学习/脑爆自然续问和出处；与 W17 共用资源协议，不生成虚构对象 | 现有 learning/tavern/research 及 S06 资源引用；W17 合同、W20 资料 | T01/T04 | P18-02、RC07、F6 |
| W20 | F3 | P0 | 官方 MCP 批量接入及真实业务 | 277候选逐项分类；有界并行 transport/metadata/discovery/auth/call/独立结果；SDK/第三方适配；并行保留文件/研究/媒体/业务原路径，授权释放席支援 DSH 文件类型适配 | native_service_registry.py、现有 MCP gateway/catalog、材料/文件 adapter；S03/S05/S06；W08/16/17/18；禁止目录当接通 | T02/T03/T04 | NS01–03、RC02、MCP-500、PAY01/02、P18-01/02 |
| W21 | F5 | P0 | iOS 原生可安装交付 | 立即对账 #494/#492；先实际 Xcode/合法云构建与签名条件、可安装 IPA、真机配对聊天/流式/停止/历史；高级入口可达且标真实层级；协调 Android native client 独立叶子 | ios/ 现有 SwiftUI 工程与真实 API；S07；W22/W23/W24、Android W10；不可伪称 TestFlight | T04 | IOS01–10、A04、MACD相关跨端、F5 |
| W22 | F4 | P0 | 跨端远程入口与设备/模型设置接线 | 实际 HTTPS ingress/会话/配对、云电脑独立 UI 与聊天加号设备选择；供应商与模型配置真实接口、iOS 连通与任务恢复；保留通知 | 现有 HTTPS/remote device/前端 feature API；S01/S04/S05/S06/S07；W01/09/13/15/21；UI 共享协调 T0 | T02/T03/T04 | CO01–03、IOS02/04/05/06、RC05、F2 |
| W23 | F5 | P0 | macOS R2 与四主题/光学 | 对账最新 mac/Mimi.swift、R2 17场景、共享 optical motion V4；生产真实事件和精确像素对照，四主题及性能；新设置组件遵循冻结设计，不整体重画 | mac/Mimi.swift、现有设计 token/光学/CSS；S07；S04 W12、S06 W17；未冻结项不擅改 | T04 | MACD01–12、UF-A–G、MO01–09、V4.1/V4.2 |
| W24 | F8 | P0 | 发布、OTA、商业及脱敏 | 保留账户/商业/Pure/Level0 原合同；先复验现有 TUF/洁净安装及真实账单/SSE/取消；按原 owner 拆业务/打包叶子；固定双仓/CI/制品、脱敏独立公开树准备 | 原 commercial/OTA/release/payload/SBOM/paired mapping；S07；W01/14/15/16/21/22；共享文件仅 T0 指定 owner；无正式发布授权 | T03/T04 | RR01–06、U01–05、BZ01–15、PAY01–02、RC08、L01–04 |

## 3. 3 E + 4 T 独立取证及验收
| 席位 | 职责 |
|---|---|
| E01 | 历史题库、771证据、回归与需求完整性；原件/失败轨迹与实际适用性、盲题隔离、门禁双向映射 |
| E02 | 上游实际版本/许可、MCP官方身份及endpoint、Hermes/LibreChat/DSH/Mika取证、依赖和设备性能/安全能力 |
| E03 | 真实宿主/凭据/签名/预算/账户授权边界、真实归档与测试账号；隐私最小披露 |
| T01 | 核心/维护/五模型/可靠性/MGRS/G14、真实记忆消费；独立冻结 oracle 与失败复验 |
| T02 | WPE、真实GUI、云电脑 CO、Selkies、Android 设备运行、并发及真实72h/24h相关测试 |
| T03 | 审批关键否决、PG/MC、Vault、跨身份、MCP授权、BYOK认证/真实推理、商业沙箱安全 |
| T04 | iOS/macOS/Android实际制品、R2/V4/GenUI/资源文件/迁移UI、真实录像、双仓和洁净安装 |
E/T 保持产品源码只读、测试工件隔离；按原合同独立生成/封存和冻结断言，不由同变更 W 自签。T01–04 可提前验收稳定叶子、滚动复用独立验收席；共享接口合流后检查受影响下游。T03 对实际关键越权/泄漏/重复效果有否决权，T04 对虚假视觉/安装交付有否决权；T0 负责基于证据裁定，不覆盖独立失败。

## 4. 首轮真实派工顺序（按实际容量，非固定八路或24进程）
I0：T0 先核对实际 owner、claims、worktrees、账户/额度、宿主可用性、证据分支、分支差异和原预算/期限；不得为预检重复等待所有领域。E01/E02/E03、T01/T02/T03/T04 分别冻结实际证据及断言，原安全问题优先。
- 立即可领取的独立 P0 叶子：W16+W04 复现两条已知安全反例，W21 真实 iOS build/签名前置核对，W01/15 供应商认证链与真实请求验证，W20 官方 MCP 批量发现与 #493 真实路线核对，W09/13/22 云电脑实际连接与前端独立入口，W17/12 DSH 资源接缝、W18 历史归档解析，W10 Android 参考机制及真实宿主预检，W23 R2/V4 差分。W06 核对 #492 独有修复、W02 核对当前轮次控制。可先做独立叶子，不把“P0”解释为全部同时运行或取消既有 work。
- 资源不足时优先保证 T0、T03 独立安全取证及可运行的 W21 iOS 构建；按实际收益与依赖继续填满可用容量。上游核查、协议测试、原归档解析、局部 UI 不依赖真实付费/生产授权；等待签名、设备、账号、额度或72h时钟只阻塞相应叶子。既有用户授权的真实工作优先，未授权的采购/支付/外部写操作不得执行。
- W20/W17/W21/W24 重包按现有 W04/W20/W24 滚动分解规则，必要时把 MCP discovery/auth、DSH格式 renderer、Android Compose、商业/打包分为不相交叶子，释放 W05–08/11–12 等席位支援；新增叶子沿原 task_id/revision 规则登记，不建第二队列、不抢原在途席。下游共享接口 owner 先提供 contract 再允许并行写入；仅合同与证据真实就绪才晋级。
- 固定 #489、#492、#493、#494 的 source/receipt；T0 检查 branch compare/patch overlap 选择正常合流方式，保留原失败和未推送成果。每次合流真实跑受影响测试和产品路径；小步可审阅候选可持续更新，不必等所有领域才推送。禁止未经授权合 main/部署/公开。
- W21 可先交付独立私有 iOS 内测制品并记录限制；全量 RC 判定仍按原门禁。Android 发布是否阻塞首个 Alpha 待用户决定；不得擅自关闭 Android 目标或将未通过安全能力默认启用。
- W24 可先准备发布与脱敏检查脚本和洁净安装环境，最终 artifact 必须重建自同一通过验收的固定 source。W04 与 T01 保持历史/新题、诊断/正式/同Harness/异构参照分别统计。真实24h/72h观察与虚拟周期独立并行。

## 5. 每个 task/attempt 必须留下
原 requirement IDs、gate IDs、source/candidate、owner、精确 write set、实际依赖及前置、明确 acceptance 与 verifier、实际命令/日志/exit/断言数、产物与 hash、实际效果和独立读回、受影响下游及永久回归、未完成/阻塞的真实原因及恢复条件。按原账本登记 ready/running/review/blocked，不以静态 JSON 替代状态。实际调用/截图/录像/原始回执不混层。相同根因连续两轮无新增证据局部暂停并报告，其他独立工作继续；不因用户要求进度而伪造新回执。

最终交付追踪八阶段（需求、实现、接线、执行、验证、呈现、合流、制品）。只有适用原验收完整满足才晋级，不用百分比、代码数量、文档、目录或测试脚本数量冒充完成。
