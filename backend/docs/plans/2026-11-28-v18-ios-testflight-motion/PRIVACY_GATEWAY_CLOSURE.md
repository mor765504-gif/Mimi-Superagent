# VNext18 · 隐私网关真实接线与机密工作区收敛
2026-11-30 · STATIC_GUIDANCE / NOT_RUN。用户追问隐私网关；本轮与 macOS 原生桌面并行恢复隐私网关实际施工，而非仅补验收。保留原 V18-04、SEAM-01、MC01–06、69项增量门禁、MACD01–12、原全部有效合同、32逻辑席位、唯一 T0=C0、授权/预算及权威账本。此合同不是第二隐私代理、业务控制器、存储权威或授权面。

## 1. 范围与基线
- 本轮的产品目标是秘秘自身总控及其内部辅助模型的占位符隐私保护。覆盖历史、Memory、工具/MCP返回、辅助推理/标题/压缩/MoA、SSE、重试及provider切换中实际进入总控模型的内容。沿现有显式隐私模式/授权语义；在保护模式内全路径强制通过网关，禁止 PassthroughPrivacyHook、静默关闭、异常明文重试或失败降级。盘点实际默认路径及用户选择，不擅自改变用户授权或给未保护模式标记已保护。
- OAR、第三方Agent自己的模型和独立工具网络不由此网关接管，不做全局网络隔离；第三方数据外发仍受现有MGRS/consent约束。普通模型API脱敏不等于匿名、端到端加密或运营方零访问。
- 固定远端开发候选 8d43383dee7e17a85fa4c460eb70d30255ca5bc1（#481）。已有 deploy/hermes/privacy_gateway/{gateway.py,adapters.py,seam01.py,README.md,tests/}。实际源码：gateway.Vault 是内存映射；seam01 的 _ScopedVaultState 与 MimiPrivacyHook 有 generation fencing/撤权和流式处理；具体scope/lineage/并发语义及持久化需按实际授权逐项审计。test_v18_privacy_vnext18.py 的 detector 是 _offline_regex_detect，手工构造 SSE chunk，工具授权采用测试 HostAuthority；这些是模块证据，不是实际 GPT/DS provider 出网证明。原 NEXT.md 报告已有隐私模块测试及依赖安装复验，保留各自真实范围，不以旧 README 的候选状态抹消新实现。
- 现有 piighost/Presidio 复用路径继续使用，先核查真实版本、目标平台依赖闭合、许可与本地中文识别模型；不另引未经批准的远端检测器。保持已有权限、秘密处理、Secure Input 与 Vault 的区分。
- Mac Confidential 已有 mac_confidential.py、device_attestation.py、workspace_crypto.py、Vault/Keychain 与 Lima 集成；NEXT.md 的实际记录是 FileVault Off、MLX 未安装、SNP/TDX WAIT_HOST。继续原 MC01–06，实际只读核对设备、加密、隔离、证明及MLX；不擅自打开FileVault、下载收费模型、购买云或变更宿主安全设置。硬件级零访问是独立技术目标，按真实硬件证明与密钥释放验收，不把本地脱敏、TLS 或普通 Mac/VPS 升级宣传为零访问。

## 2. 施工及验收（PG01–PG10，初始全部 NOT_RUN）
| 门禁 | 实际施工及必需证据 |
|---|---|
| PG01 真实入口和防绕过 | 从真实产品入口到最终序列化/出网边界，逐项列举实际总控及内部辅助模型、provider/transport、Codex等支持路径；保护模式所有可用路径接统一已有hook，不支持的路径明确拒绝。绕过/直接发网/异常fallback负例。不能把SDK内部不可见请求标记已保护。 |
| PG02 本地检测 | 固定真实依赖、中文/英文/混合、姓名地址证件邮箱电话等合成语料，结构字段/重叠/长文本/多轮/错漏识别，报告分类precision/recall及盲集；不假造100%识别或以预置姓名证明泛化。真实敏感秘密拒绝，非文本/无法安全转换的输入明确阻断或受控处理。 |
| PG03 最终线上请求 | 现有 Hermes request assembly/transport 与实际 T0 provider 入口；用合成canary、获授权账号和测试环境捕获最终发送的完整请求体/实际transport，GPT/DeepSeek等实际支持provider真实调用及响应/独立读回，证明未发送原始canary，证据脱敏；不以 mock payload 或仅调用 redact_request 替代。缺provider授权/额度标WAIT_AUTH，不发送真实用户秘密。 |
| PG04 上下文与全部辅助路径 | 验证 Memory/历史/附件提取、工具定义与工具返回、辅助模型及压缩/标题/MoA、重试/provider切换、结构化参数；适用全路径清单与负例，失败不明文外发。 |
| PG05 SSE/还原 | 实际流式响应、任意chunk边界、部分/伪造/未知marker、取消、断连、重试、重放及并发撤权；还原仅对获授权显示/工具作用域，已还原内容不得自动回灌模型明文。 |
| PG06 授权及副作用 | 现有 Core/HostAuthority/MGRS 在真正执行边界再核身份、generation、目标、字段及效果，拒绝跨账号/任务/站点/权限；仅精确字段受控还原，不对任意代码/shell/URL/JSON整体解密。使用真实可回读安全测试操作与独立oracle，禁止无授权真实发送/支付。 |
| PG07 持久化/隔离 | 沿现有可信状态owner和Vault完成适用的加密映射、跨轮/跨worker/重启恢复、scope/lineage/generation、撤权/失效/删除；不能静默恢复过期权限或跨profile/account泄漏。密钥/明文不进日志、缓存、报告和发行物。若不支持安全恢复，明确拒绝而非明文降级；不宣称已实现跨重启功能。 |
| PG08 产品入口与安全状态 | 真实桌面及移动现有设置/隐私入口、保护选择、范围说明、失败状态/撤权及实际配置读回；继承用户确认的无框设置及主题，不增加工程调试常驻UI，不伪造保护徽章。仅说明自身总控请求保护；保留全部功能与实际可用边界。 |
| PG09 Mac Confidential/TEE | 继续原MC01–06各门禁及安全/吞吐实证；实际宿主、Keychain/加密/隔离、MLX能力、普通API外发边界；硬件机密路径需真实nonce/measurement/证书链/TCB与对端公钥绑定、证明后释放密钥、失败不降级。真实缺条件分别WAIT_HOST/UNVERIFIED，不阻独立PG工作。 |
| PG10 发行及回归 | 真实出网证据、负例、独立安全验收、性能/延迟及误拒报告、原版本配对和双仓本地CI、干净安装、开源隐私网关的实际许可与可验证代码、用户可审阅脱敏回执及功能截图/录屏。不得公开canary映射、凭据、用户数据、未公开盲题。 |

## 3. 执行
沿原 T0 与现有写集/32席滚动并行，隐私网关、Mac Confidential、桌面原生和原未闭合验收分别独立推进，跨写集协调，E/T独立只读验收；局部缺凭据、依赖、宿主或用户安全设置只阻相关叶子。先对账最新实际候选与在途claims，保留旧有效回执，受影响项复验，不重建架构、不擅自扩费用/权限。PG门禁按原账本与机器可读验收体系接入，保留原门禁及分母，不把新10项替代原 V18-04/MC。证据绑定候选SHA、运行环境、真实provider身份、实际请求/响应的脱敏摘要及hash、测试命令、独立验收者、结果、未通过项和永久回归ID；缺证据不PASS。实际原生/隐私模式未验收前不宣传已实现。本指导不修改产品源码或启动实际worker，不产生任何PASS。
