> Private release source snapshot from assisthub `6c5109624a6bdb168d43a1fc0fc4aa078d27c893` (`integration/vnext18-20261128`). Statements below retain their source scope and date. This copy is not a live release ledger. Stable release rules are in [root AGENTS](../../../AGENTS.md). External `Xcode.app` / `IOS01` / `IOS08` / `PLATFORM_LINUX_X64_REQUIRED` / `WAIT_AUTH` prerequisites remain explicitly guarded.

> **2026-12-01 · VNext18 FINAL 现行收口入口（STATIC_GUIDANCE / NOT_RUN）：** [VNEXT18_FINAL](../plans/2026-11-28-v18-ios-testflight-motion/VNEXT18_FINAL.md) 统一恢复已确认产品缺口、严格交付与原验收；[FINAL_WORK_PACKAGES](../plans/2026-11-28-v18-ios-testflight-motion/FINAL_WORK_PACKAGES.md) 与 [FINAL_DISPATCH](../plans/2026-11-28-v18-ios-testflight-motion/FINAL_DISPATCH.json) 沿原32逻辑席、S01–07及真实账本滚动分工。此处替代相冲突的旧“仅验收”范围限制及旧派工优先顺序；最新 R2/V4.1/V4.2、冻结移动参数、全部原有效功能/验收、权限/预算不变。先对账实际 host、owner/epoch、claims、最新双仓及在途成果，不重做、不另立权威、不把静态文件算执行或PASS。Android 是否阻塞首个 Alpha 待用户明确决定；无正式发布/生产授权。

> **2026-12-01 导入与迁移选型与入口放置定案（Hermes + LibreChat，并入 W18 / P18-01 / NEXT_STAGE §10，当前增量 `PLANNED / NOT_IMPLEMENTED / NOT_RUN`）：** 不替换其他既定 VNext18 目标与 69 项闭环门禁分母。Agent 工作环境迁移与增量同步采用上游 **Hermes Agent Importers**（固定版本实测 OpenClaw、Claude Code、Codex、Cursor、Grok Bot 等真实支持范围，不把名单当成已验收）；ChatGPT/Claude 对话历史复用 **LibreChat** 原有解析器，Gemini 补 **Google Takeout** 解析器；快速记忆导入负责文本提取与分类；迁移控制、去重与回滚继续由现有 **V17M**（[`adapters/personal_migration/`](../../adapters/personal_migration/__init__.py)）承担（沿用现有记忆与工作空间，不引入第二套数据库）；必须固定上游版本、核验许可证并保留归属。**规范入口与唯一组件（废止此前单独「数据管理」入口）**：唯一规范主入口为 `Settings > Personalization > Import and Migration`（`设置 > 个性化 > 导入与迁移`，邻接 `Memory` / 记忆；`Personalization` 顺序严格为 `Custom Instructions` → `Memory` → `Import and Migration`〔副标题 `ChatGPT, Claude, Gemini and other agents` / `ChatGPT、Claude、Gemini 及其他智能体`〕 → `Interaction Preferences`）；仅保留两个快捷入口（首次启动配置完成模型与执行环境后、记忆管理 `Memory Management` 内「导入现有记忆 / Import existing memories」），三处入口复用同一组件；**禁止**在能力中心（`Capability Center`）或资料库（`Library`）设置导入入口、不新增一级导航、不改动已冻结 **R2** 布局。**四向内容去向路由**：导入对话历史 → 会话历史（`Chat History`），附件 → 资料库（`Library`，经 DSH 资源系统预览），长期记忆 → 记忆管理（`Memory Management` / **Mimi 四层记忆**），Skills 与 MCP → 能力中心（`Capability Center`）。验收必须将全部路由与去向纳入实施与验收，并分别独立列出「真实来源导入 / 重复导入去重 / 回滚 / 检索 / 附件预览」五类实证；现状基线为 V17M-W02 基础包已存在，上述入口布局、四向去向、上游解析器、四层记忆写入、DSH 附件预览及三入口复用均为 `PLANNED / NOT_IMPLEMENTED / NOT_RUN`（且 V17M-W08 能力中心旧挂载待迁出）。权威合同见 [`NEXT_STAGE.md §10`](../plans/2026-11-28-v18-ios-testflight-motion/NEXT_STAGE.md)、[`MASTER_CONTROL.md W18`](../plans/2026-11-28-v18-ios-testflight-motion/MASTER_CONTROL.md)、[`V18_ACCEPTANCE.md P18-01`](../plans/2026-11-28-v18-ios-testflight-motion/V18_ACCEPTANCE.md) 及 [`2026-11-27-vnext17-personal-migration/`](../plans/2026-11-27-vnext17-personal-migration/CONTROL.md)。

> **2026-12-01 光学动效唯一视觉基准（V4.1 工坊派工光束 / V4.2 Computer Use 指针）：** [docs/design-authority/optical-motion-v4/README.md](../design-authority/optical-motion-v4/README.md) 及其目录下可执行参考已作为工坊派工光束（V4.1）与 Computer Use 指针（V4.2）的唯一施工与验收权威。生产代码已统一接入 [`frontend/web/shared/optical/motion-v4.js`](../../frontend/web/shared/optical/motion-v4.js) 光学渲染核心，替换 [`beam.js`](../../frontend/web/shared/workshop/beam.js)（V4.1）、[`pointer-beam.js`](../../frontend/web/shared/browser_runtime/pointer-beam.js)（V4.2）与 [`mac/Mimi.swift`](../../mac/Mimi.swift) 原生光束层（V4.1 CoreGraphics），完整保留 48 层连续光强、双层光晕与下缘折光；移动时无独立焦点、停止时同组 SVG 路径连续收束为 6.5px 精确圆点、点击时光点自身收紧无圆环/波纹。旧版冲突光束/指针参数、V5/V6/V7 变体及 UNFROZEN 三预设已标记为历史，不得继续参与施工决策。像素级差分、真实交互验收、动画录屏（WebP+MP4）、性能实测与永久回归测试见 [`run_vnext18_optical_motion_v4_acceptance.py`](../../tools/acceptance/run_vnext18_optical_motion_v4_acceptance.py) 与 [`test_v18_optical_motion_v4.mjs`](../../frontend/tests/test_v18_optical_motion_v4.mjs)。其他已确认设计与功能保持不变。

> **2026-11-30 用户最新确认 · R2（现行桌面唯一验收目标）：** [R2目标及机器可读清单](../../design-system/desktop/review-r2/README.md) 优先于本文件所有旧桌面视觉参数、旧截图、候选、组件实验室和旧工具排列。只按R2当前模式17张原尺寸PNG和交互HTML实施/验收；输入框仅左加号、右发送/停止，扩展入口纳入加号，附件在上方，首发ASR明确延期（无麦克风/语音入口或调用，保留音频文件处理及接口）。移动端除首发语音可用性外原冻结参数不变；原28秒视频仍作为原创流光及原始构图校准证据。原全部非冲突功能、安全、隐私、真实运行、CI及验收分母不变。旧视觉段落仅历史解释，不是平行施工指令；本文件原字节前像已归档。参考包二进制须实际导入并核对SHA，缺失或未运行不得PASS。

# Mimi 当前状态与工作入口

> **2026-12-01 · VNext18 FINAL 实装合流与独立复核（`T0=C0=秘秘`）：** 沿 [`VNEXT18_FINAL.md`](../plans/2026-11-28-v18-ios-testflight-motion/VNEXT18_FINAL.md) 与最新用户定案连续合流 8 组增量并更新本账本（无第二权威、无缩小 `69 + MACD01–12 + PG01–10 + 277 + 1600/400/500 + 771` 分母）：
> 1. **`W16+W04` 审批与隐私网关 P0_CRITICAL 闭合（`09a3ad05a`）**：[`patch_hermes_approval.py`](../../deploy/hermes/patch_hermes_approval.py) 与 [`egress.py`](../../deploy/hermes/privacy_gateway/egress.py) 对 Hermes 写文件/重定向类工具及终端指令强制先建待审工单阻断执行；真实 `ProductRuntime`、`target_role` SSE/history 与 `httpx`/`urllib` 出网挂载默认 fail-closed 脱敏与 `0600` `PersistentVault`。
> 2. **统一素材底座与任意网站动态 Favicon（PR `#495` `183f82bfd` + `W23` `3faf69caf`）**：落地 **Iconify（本地离线命名空间层）+ Lobe Icons + TheSVG + Simple Icons（CC0-1.0 单色 `currentColor`）+ VSCode Icons（36 类文件与目录图标 `filetype/`）+ Lucide（系统控件）**，完整保留 **SVG Spinners** 与 **AI Elements** 原有实现；[`site_icons.py`](../../adapters/search_evidence/site_icons.py)、[`site_icons/feature.py`](../../frontend/server/features/site_icons/feature.py) 与 [`site-favicon-client.js`](../../frontend/web/shared/icons/site-favicon-client.js) 实现任意搜索来源站点 SSRF-safe HMAC/SHA256 持久化 `64x64` PNG Favicon 缓存（`/cache/site-icons/<sha256>.png` + `/api/features/site_icons/resolve`）及 `globe.svg` 兜底。
> 3. **Hermes 供应商与执行环境、`ProductRuntime` 实路接线与 `RET09`（`e5be84daa`, `5b44d4ed5`, `439053376`, `628a8248f`）**：[`providers_env/`](../../frontend/server/features/providers_env/providers_store.py) 区分 `configured -> models_discovered -> inference_verified` 分层就绪与 Codex 登录态复用，修复 [`commercial/feature.js`](../../frontend/web/features/commercial/feature.js) 失败误写 `configured:true`；[`mimi_product_runtime.py`](../../deploy/mimi_cli/mimi_product_runtime.py) 注入 `v18_state_root` 与宿主 `workspace_roots`，实路由冒烟 8 条核心端点均返回 HTTP 200；[`payload.py`](../../deploy/mimi_cli/payload.py) 扩充至 `791` 条运行时源码（`test_public_extract.py` 通过）。
> 4. **Hermes + LibreChat + Gemini 迁移、DSH MIT 预览、`macOS R2 / V4.1-V4.2`、`iOS #494 / Android`（`705144827`, `7051d03c6`, `3a08210b9`, `df8473be0`, `1ed86c345`, `740244076`）**：迁移主入口严格定置于 `设置 > 个性化 > 导入与迁移`（邻接 `Memory`，仅两处快捷入口，能力中心/资料库无迁移入口）；DSH 7 模块 + Quick Look 接入 `mimi-resource://` 单一预览权威；macOS `Mimi.app` 恢复对称 `1184pt` 双栏并重跑 V4.1/V4.2（`PASS`）与 R2 17 场景（`17/17`、`all_bounds_ok=true`、`14_capabilities.png` 核验无 `导入已有环境` 页签）。
> 5. **全量本地复核与诚实外部前置保留**：整合后 Python 套组 **`153 passed, 21 subtests passed`** + `test_host.py` **`10 passed`**、前端 Node 套组 **`89 passed, 0 failed`**、Chrome E2E（`dsh_resources/browser_e2e.mjs` + `v18_providers_env/browser_e2e_check.mjs`）均获 `BROWSER_E2E_PASS`；外部条件不足仍诚实保留：`WAIT_HOST_XCODE_SIGNING`（仅 CommandLineTools、无 Xcode.app）、`WAIT_HOST_ANDROID_SDK_DEVICE`（无 `adb`/`gradle` 及真机）、`WAIT_AUTH`（277 MCP 中 `88 WAIT_AUTH / 182 UNAVAILABLE / 7 NON_OFFICIAL`，15 ext-apps `LOCAL_DEMO_ONLY`）、`WAIT_PROVIDER` / `WAIT_COMMERCIAL` / `WAIT_REFERRAL`、`WAIT_REFERENCE_ASSET`（R2 参考二进制包）、`MISSING_ARCHIVE`（原始 1600/400/500/63 归档）。

> **VNext18 下一阶段实际施工与收口（`T0=C0=秘秘` Epoch 4，2026-11-29）：** 依 [EXECUTION_HANDOFF](../plans/2026-11-28-v18-ios-testflight-motion/EXECUTION_HANDOFF.md)、[NEXT_STAGE](../plans/2026-11-28-v18-ios-testflight-motion/NEXT_STAGE.md)、[RELIABILITY](../plans/2026-11-28-v18-ios-testflight-motion/RELIABILITY.md)、[REPAIR_BENCH](../plans/2026-11-28-v18-ios-testflight-motion/REPAIR_BENCH.md)、[UI_FIDELITY](../plans/2026-11-28-v18-ios-testflight-motion/UI_FIDELITY.md)、[DESIGN_REFERENCE](../plans/2026-11-28-v18-ios-testflight-motion/DESIGN_REFERENCE.md)、[MOTION_REFERENCE](../plans/2026-11-28-v18-ios-testflight-motion/MOTION_REFERENCE.md) 与 [design-system](../../design-system/README.md) 完成 `#482`（`1006d7684`）三路洁净合流至 `integration/vnext18-20261128`（`edb53ab73` 上续建），保持单一权威控制账本与零第二总控/Harness/渲染器。

核对日期：2026-12-01（下方保留全部 VNext18 基线与历史检查点）。此处是唯一动态项目状态入口；稳定工程规则见根 [AGENTS](../../AGENTS.md)。仅在有真实运行/宿主/凭证证据时计 `PASS`；缺失硬件、外部归档、Xcode 或 API Key 的项目诚实保留 `WAIT_AUTH` / `WAIT_HOST` / `WAIT_PROVIDER` / `WAIT_REFERRAL` / `WAIT_COMMERCIAL` / `PARTIAL_OBSERVED` / `NOT_RUN` / `MISSING_ARCHIVE`。

## 2026-11-30 VNext18 · `#490` macOS 原生桌面端落地与 12 项桌面门禁闭环

1. 已合流 `#490`（[`USER_CONFIRMED_MACOS_20261130.json`](../../design-system/desktop/USER_CONFIRMED_MACOS_20261130.json)），严格落地用户已确认的 32 项 macOS 原生桌面端选择（`F01–F12`、`S01–S10`、`B01–B10`），保持约 `16%/64%/20%` 三栏比例（`232pt` 下沉左侧栏 / 中央唯一悬浮毛玻璃整板 / `290pt` 下沉右侧后台面板，0 任务自动隐藏、`<1100pt` 收折）与水平内联胶囊输入区。
2. 原生壳（[`Mimi.swift`](../../mac/Mimi.swift)）接入 macOS 26/27 Liquid Glass（`NSGlassEffectContainerView`、`NSGlassEffectView`、`effectIsInteractive`、`NSScrollEdgeEffectStyle` 与诚实降级分支）、独立工作坊窗口（`?workspace=workshop`）、浮动任务详情与通知 `NSPanel`（`MimiTaskDetailPanel`、`MimiFloatingNotificationPanel`）、内联高风险审批与 `--component-lab` 25 项未冻结参数审阅台。
3. 完整保留手机端已冻结组件与设计契约（[`USER_CONFIRMED_20261130.json`](../../design-system/components/USER_CONFIRMED_20261130.json) Git blob SHA-1 = `51600c36ba8d23eccecc2df663a739d04f7f6d08`），`25` 个 `"unfrozen"` 键保持 `null`，由独立审阅包（`unfrozen_candidates_review.html`）交付确认，`MACD11` 诚实记为 `WAIT_USER_VISUAL_CONFIRM`。
4. 扩展桌面端 12 项独立门禁（`MACD01–MACD12`，[`macos_desktop_closure_verifier.py`](../../engineering/parallel_control/macos_desktop_closure_verifier.py)）与实壳验收套件（[`run_vnext18_macos_desktop_acceptance.py`](../../tools/acceptance/run_vnext18_macos_desktop_acceptance.py)），原 69 项闭环门禁分母保持不变（合计 `69 + 12 = 81` 项）。

## 2026-11-30 VNext18 · `#481` 验收驱动终轮收敛、反假阳性与全真闭环

- **范围冻结与权威基线**：严格沿 `#481` 最新收敛补充执行，基线 `integration/vnext18-20261128`（`8d43383de` 上续建）与配对 `Mimi-Superagent`（`32f48b10` 上同步）、MGRS `#10`（`f1abfc21`），零新增功能/设计参数/依赖/第二验收权威。
- **反假阳性审计与严格 `REL02` 判定器（[`closure_gates.py`](../../engineering/parallel_control/closure_gates.py)、[`run_closure_verification.py`](../../engineering/parallel_control/run_closure_verification.py)）**：
  - 彻底移除 `_make_receipt` 中硬编码的 `verifier_isolated=True`、`product_entry_connected=True` 与 `surviving_mutants=[]`；逐项写入真实派生隔离度、入口类型 `entry_point_kind`、独立日志与 `execution_log_sha256`、`AC05` 真实变异结果关联，以及外部支撑回执与 `feature_acceptance_matrix.json` 全产物（截图/WebP/关键帧/CLI 转录）逐一 `candidate_sha` + SHA-256 校验。
  - 修复 `REL02` 判定器，移除旧回执回退，严禁以 5/15 题诊断、直连 HTTP（`deepseek_http_direct`）或异构 CLI（`codex_cli_oauth_session`/`agy_cli_quota`）冒充统一秘秘原生全量通过；补齐跨候选 SHA、篡改产物哈希、硬编码自证与分母缩小的永久负例回归。
- **全功能端到端实证与双向矩阵（[`run_vnext18_full_feature_acceptance.py`](../../tools/acceptance/run_vnext18_full_feature_acceptance.py)）**：
  - 接入全部真实后端服务（`gu_renderer`、`gu_actions`、`approval`、`workshop_*` + `Store`、`groups`、`mimi_memory`、`personal_migration`、`attachments`、`notifications`、`plugins`、`browser_runtime`、`routines_guard`），修复 [`workshop_hold_stop/feature.js`](../../frontend/web/features/workshop_hold_stop/feature.js) 与 [`workshop_redo/feature.js`](../../frontend/web/features/workshop_redo/feature.js) 实时事件流光消费。
  - `F07` 实测真实模型生成 GenUI → Chrome 实时点击 → SQLite 与 `/blocks?include_plain=1` 回读；`F08` 实测 `/api/features/approval/items` 拒绝/高风险批准/撤销/停止/错主体/旧版本负例；`F09` 实测真实工坊派工/回流/Hold-Stop/Redo/Git CAS 交付驱动双主题弧线光束及刷新零历史重放；`F06` 产出全部 24 品牌图标 1:1 核验（`v18_mcp_brand_icon_audit.json`）与真实连接状态转换；展开全部 96 项特征 × 4 平台 × 10 状态 = `3,840` 用例（`feature_platform_state_case_matrix.json`），明确 `F01–F20` 仅作验收分组。
- **KB-771、盲集 Holdout 扩充与深层 WPE/Lima/Selkies（[`kb_disposition.py`](../../deploy/mimi_cli/kb_disposition.py)、[`mimi_native_eval_runner.py`](../../engineering/parallel_control/mimi_native_eval_runner.py)、[`mimi_vm_runtime.py`](../../deploy/mimi_cli/mimi_vm_runtime.py)、[`native_service_registry.py`](../../deploy/mimi_cli/native_service_registry.py)）**：
  - 逐条核对 KB-771 待复现集并新增 12 项永久回归（`62/62` 落地实证，无真实复现证据者诚实保留 `APPLICABLE_REPRO_PENDING` / `NOT_APPLICABLE_WITH_REASON`）；独立核查确认主机历史压缩包（`Mimi-VNext16-*.zip`、`V17R-evidence-handoff-20261127.zip`）与 Git 历史不含 `1600/400/500/63` 原始集，`REL03` 诚实保持 `MISSING_ARCHIVE`。
  - 评测集保留 5 题诊断的同时新增 10 题 `E2E_HOLDOUT_TASKS`、评分器 SHA-256、P50/P95 时延、`reasoning_tokens`、费用及安全等待与业务完成分离统计；在运行中 `mimi-v18-guest` 内完成 WPE 2.54.3 多页/Cookie/中文输入/外网可达/`1·4·8·16` Task Spaces/Normal-Perf 切换/`SIGKILL`与断网恢复实测及 277 服务完整 `provenance`/`official_entry`/`scope` 导出。
  - 修复 [`test_host.py`](../../frontend/tests/integration/i0/test_host.py) 与 [`test_v18_remote_https.py`](../../frontend/tests/test_v18_remote_https.py) 端口硬编码冲突，完成隔离本地全套 CI、最终 candidate SHA 全量实测与双仓发行包更新（具体最新回执与外部阻塞见 `~/Dev/vnext18-runtime/receipts/`）。

## 2026-11-30 VNext18 · `#485`–`#488` 商业化开源收口、持久稳定性、TUF OTA、统一认证与 69 门禁实证闭环

- **合同合流**：将 `AssistHub #485/#486/#488` 与 `#487`（提交 `366c3dc`，[`COMMERCIAL_OPEN_SOURCE_CLOSURE.md`](../plans/2026-11-28-v18-ios-testflight-motion/COMMERCIAL_OPEN_SOURCE_CLOSURE.md)、[`LAUNCH_DURABILITY_OTA_AUTH.md`](../plans/2026-11-28-v18-ios-testflight-motion/LAUNCH_DURABILITY_OTA_AUTH.md)、[`FINAL_RELEASE_FIDELITY.md`](../plans/2026-11-28-v18-ios-testflight-motion/FINAL_RELEASE_FIDELITY.md)）洁净合流至 `integration/vnext18-20261128`（合并基线 `2c20e4804`），全程保持唯一控制面（`T0=C0=秘秘`）与双仓精确映射。
- **取消软件邀请码与商业化闭环（`BZ01–BZ15`）**：
  - 彻底取消软件邀请码准入（`BZ01`）；开源 BYOK 与自部署模式无需官方账号与邀请码即可本地运行。[`mimi_onboarding.py`](../../deploy/mimi_cli/mimi_onboarding.py) 与 [`commercial/feature.js`](../../frontend/web/features/commercial/feature.js) 提供首次启动自然语言模式选择（官方 T0 / 自带模型 BYOK / 自部署，可跳过可选步骤且零预发网络请求）。
  - [`hosted_metering.py`](../../deploy/mimi_cli/hosted_metering.py) 实现 SQLite WAL `AccountBillingLedger`（`MICRO_PER_CNY = 1_000_000` / `Decimal`，零 `float` 货币），落实 CNY 费率（`deepseek-flash` 缓存 `¥0.05` / 未缓存 `¥2.50` / 输出 `¥10.00` 每百万 token，首充 `¥10`）、可退付费与赠送不可提现分桶、`reserve()`/`settle`/`release`、幂等兑换与限流。
  - 新增 [`commercial_payments.py`](../../deploy/mimi_cli/commercial_payments.py)（订单状态机、HMAC-SHA256 验签与重放防护、生产模式无授权诚实返回 `WAIT_COMMERCIAL`）、[`commercial_ops.py`](../../deploy/mimi_cli/commercial_ops.py)（分权最小运营 CLI）与 [`level0_api.py`](../../deploy/mimi_cli/level0_api.py) `AccountTokenVerifier` 鉴权 + 真实取消传播 + SSE `Last-Event-ID` 断点续传。
  - 新增 [`official_services.py`](../../deploy/mimi_cli/official_services.py) 与独立 MIT 开源扩展 [`plugins/mimi-pure/`](../../plugins/mimi-pure/README.md)（零 DOM 注入/猴子补丁、零隐蔽外联、保留已充余额与当前 T0 路由、跨 OTA 自动保留、可纯净卸载），并通过 [`cloud_onboarding.py`](../../deploy/mimi_cli/cloud_onboarding.py) 落实腾讯云 CPS 真实外链校验（未配置时诚实显示 `WAIT_REFERRAL` + ≥3 个中立自备云参考 + SSH 主机密钥钉扎）。
- **可注入时钟与长效压测（`L01–L04`）**：
  - 新增 [`clock.py`](../../core/assisthub_core/clock.py)（`BusinessClock` / `SystemClock` / `VirtualClock`），注入 [`mimi_maintenance_daemon.py`](../../deploy/mimi_cli/mimi_maintenance_daemon.py) 与 [`endurance_harness.py`](../../engineering/parallel_control/endurance_harness.py)，完成 24h / 72h / 7d / 30d / 365d + 跨夏令时 DST + 1/4/8/16 任务空间 + 12 类故障压测矩阵。
  - 执行无加速 15 分钟真实连续浸泡（`~/Dev/vnext18-runtime/receipts/v18_l04_real_soak.json`：`900.01s`、`15736` 操作、`0` 错误、RSS `37.08MB->37.62MB`、FD `12->13`），`R18-02`（24h）与 `B18-09`（72h）均诚实保留 `PARTIAL_OBSERVED`。
- **真签名 TUF OTA 与国内外统一认证（`U01–U05`, `A01–A05`）**：
  - 新增 [`ota_tuf.py`](../../deploy/mimi_cli/ota_tuf.py)、[`ota_publisher.py`](../../deploy/mimi_cli/ota_publisher.py) 与 [`ota_client.py`](../../deploy/mimi_cli/ota_client.py)，实现 Ed25519 TUF v1.0（根/时间戳/快照/目标签名与回滚/防冻结校验）、原子切换与坏包自动回滚保留数据/纯净模式，iOS 原生端强制拦截并报告 `APP_STORE_TESTFLIGHT_MANAGED`；对接 [`update.py`](../../deploy/mimi_cli/update.py)、[`ota/feature.py`](../../frontend/server/features/ota/feature.py)、[`ota/feature.js`](../../frontend/web/features/ota/feature.js) 与 `mimi ota` CLI。
  - 新增 [`account_auth.py`](../../deploy/mimi_cli/account_auth.py) 与 [`account_auth/feature.py`](../../frontend/server/features/account_auth/feature.py)、[`account_auth/feature.js`](../../frontend/web/features/account_auth/feature.js)，打通 Casdoor 兼容 OIDC/OAuth2 + PKCE S256、本地 `fido2` Passkey、国内（QQ/微信 QR·InApp·SDK）/国际（Google/Apple 4.8）分区分流与多账号绑定解绑。
- **冻结视觉、12 confirmed mobile components、弧线渐细光束与全功能实时验收（`F01–F20`）**：
  - 按 `#485/#486/#487` 冻结静谧紫（`#72246C`/`#451B4B`/`#FFFFFF`/`#000000`/`#1C1C1C`/`#292929`）与雾霾蓝双主题，校准 [`mimi-rebuild.css`](../../frontend/web/styles/mimi-rebuild.css)、[`capability-center.js`](../../frontend/web/shell/capability-center.js)（Variant A 无框列表）、[`beam.js`](../../frontend/web/shared/workshop/beam.js)（Lancer v1.0.1 MIT 力学原型弧线渐细光束 + 白芯 + 柔辉）、[`ANATOMY_REDLINE_20261130.json`](../../design-system/components/ANATOMY_REDLINE_20261130.json) 与 [`component-lab.html`](../../design-system/fixtures/component-lab.html)。
  - 完成真实 Headless Chrome CDP 全功能端到端验收 [`run_vnext18_full_feature_acceptance.py`](../../tools/acceptance/run_vnext18_full_feature_acceptance.py)（产出 `~/Dev/vnext18-runtime/acceptance/v18-final-closure/feature_acceptance_matrix.json` 与 `index.html`：20 项功能 `14 PASS`、`6` 项诚实 `WAIT_*/PARTIAL_OBSERVED`、`0 FAIL`、42 张 PNG 截图、16 支 WebP 动效录屏、48 张关键帧、5 份 CLI 回执、`console/page/network=0`）。
- **5 模型真实 E2E、771 KB 逐条闭环、69 门禁、清洁重装演练与双仓 CI**：
  - `REL02` 五模型真实工具调用与世界态校验评测 `e2e_real_tasks`（`~/Dev/vnext18-runtime/receipts/v18_five_model_e2e_real.json`）：五条自研路径（`deepseek_flash` / `gpt_astra` / `gpt_sol` / `gpt_neon` / `gemini_flash`）全部实测 **`5/5 PASS`**（总计 `25/25`, `strict_pass_rate=1.0`, `failed=0`）。
  - `REL01` RepairBench 120 核心种子（`120/120` 检出、`65/65` 真实业务自愈、`55/55` 合规等待、`12/12` 补丁）+ `8/8` 扩展跨模块种子与 `4/4` 扩展补丁全过（`~/Dev/vnext18-runtime/receipts/v18_repair_bench_120.json`）；KB-771 全量 `FULL_ARCHIVE`（`421 COVERED_WITH_EVIDENCE`、`192 APPLICABLE_REPRO_PENDING` 含 `49/49` 已验 pytest 证明、`61 NOT_APPLICABLE_WITH_REASON`、`30 EXTERNAL_BLOCKED`、`38 REPRODUCED`、`29 DUPLICATE_OF`，`~/Dev/vnext18-runtime/receipts/v18_kb_771_disposition.json`）。
  - 完成洁净 macOS 安装→BYOK 零邀请码→取消释放→OTA `1.8.0->1.8.1`→坏包自动回滚并保留 Pure→卸载保留→重装演练（`~/Dev/vnext18-runtime/receipts/v18_clean_mac_install_drill.json`）；运行中 `mimi-v18-guest` 内实测 WPE 2.54.3 `cog` WebDriver DOM 变更闭环；[`payload.py`](../../deploy/mimi_cli/payload.py)（773 条路径）、[`v17m_ci_audit.py`](../../tools/public_release/v17m_ci_audit.py) 全套本地 CI（`workflows`/`payload-closure`/`release`/`extract`/`engineering`/`smoke-fixture`/`convergence-core`/`packaging-smoke`）、`9/9` MCP 生命周期门禁 + `superagent.py check`、CycloneDX 1.5 SBOM（`98/98` SHA-256）、[`retirement_guard.py`](../../engineering/parallel_control/retirement_guard.py)（`--strict`）、Swift 编译语法检查、Python 套组（`456 passed, 376 subtests passed`）、Node/Bun/Plugin-Host 套组全部通过，并经独立只读审计 `T01–T04` 核验。
  - **69 门禁与诚实外部阻塞保留**：`~/Dev/vnext18-runtime/receipts/v18_full_closure_gates_report.json` 与 `gates/*.json` 刷新绑定最终提交 SHA；外部阻塞项诚实保持原判：`REL03=MISSING_ARCHIVE`、macOS `RC06=UNVERIFIED`（FileVault Off）、iOS `RC08`/`A04=WAIT_HOST`（未安装 Xcode.app）、人工可用性研究 `UX08=WAIT_HOST`、`L04=PARTIAL_OBSERVED`（`900s < 24h/72h`）、公网生产 OAuth `A03=WAIT_PROVIDER`、腾讯云实名推广链接 `BZ05=WAIT_REFERRAL`、正式商业支付商户准入 `BZ11`/`BZ15=WAIT_COMMERCIAL`。

## 2026-11-29 VNext18 · `#484` 权威源码收敛、架构退役与 40 门禁实证收口

- **合流 `AssistHub #484`**：将 [`RETIREMENT.md`](../plans/2026-11-28-v18-ios-testflight-motion/RETIREMENT.md)、扩展为 40 门禁的 [`FULL_CLOSURE_GATES.json`](../plans/2026-11-28-v18-ios-testflight-motion/FULL_CLOSURE_GATES.json) 与 [`EXECUTION_HANDOFF.md`](../plans/2026-11-28-v18-ios-testflight-motion/EXECUTION_HANDOFF.md) 增量约束洁净 `--no-ff` 合入 `integration/vnext18-20261128`（`d13d88e56b` 上继续收口）。
- **`RT-C / RET02 / RET03`（唯一正式 Agent Browser = WPE，退役旧内核与生产依赖）**：
  - [`adapters/browser_runtime/engine.py`](../../adapters/browser_runtime/engine.py) 将 `wpe-webkit` 确立为唯一官方 Agent Browser 运行内核，生产/默认调用禁止回退到 `ego-lite`/`chromium`/`firefox` 或 `cdp_url`（显式抛出 `LEGACY_BROWSER_ENGINE_RETIRED` / `CDP_SHIM_FORBIDDEN`）；仅保留隔离测试参数 `allow_isolated_test_compat=True`（在 `environment` 或 `MIMI_PRODUCTION=1` 下同样硬拒止）。
  - [`deploy/mimi_cli/mimi_vm_runtime.py`](../../deploy/mimi_cli/mimi_vm_runtime.py) 的 `probe_guest_capabilities` 仅探测真实非空可执行 WPE（`cog`/`wpewebkit-webdriver`/`/var/lib/mimi-wpe-rootfs/usr/bin/cog` + `--version`），绝不将 `chromium`/`chrome`/`firefox`/`ego-browser` 或空壳标为 WPE ready；macOS 宿主保留 AppKit WKWebView 产品壳语义，不再将遗留 `ego lite.app` 报告为 Agent Browser ready。
  - 从生产 [`requirements-convergence.txt`](../../requirements-convergence.txt) 移除 `playwright==1.64.1`，迁至明确标注开发测试隔离的 [`requirements-dev-browser-tests.txt`](../../requirements-dev-browser-tests.txt)；补齐 [`test_v18_ret02_ret03_wpe_retirement.py`](../../adapters/browser_runtime/tests/test_v18_ret02_ret03_wpe_retirement.py) 反例与 [`test_v17_w10_vm_environment.py`](../../deploy/mimi_cli/tests/test_v17_w10_vm_environment.py) 探针协议对齐。另：已在重建并运行中的 `mimi-v18-guest` 内完成 Debian `forky` arm64 rootfs（`libwpewebkit-2.0-1` `2.54.3-1`、`cog` `0.18.5-1+b1`、`wpewebkit-webdriver` `2.54.3-1`、`weston` `16.0.2-1`、`at-spi2-core` `2.62.2-1`）真机闭环，经无头 `weston` + `WPEWebDriver`（`cog --automation`）完成 W3C 会话导航、输入与点击变更及 DOM 独立回读验证（`live_wpe_e2e_navigation_and_input=true`）。
- **`REL02` 五模型同 Harness 扩展评测与双主题 / 动效全量 UI 复验（2026-11-29 收口补充）**：
  - 将 [`mimi_native_eval_runner.py`](../../engineering/parallel_control/mimi_native_eval_runner.py) Codex/AGY CLI 默认超时从 `120.0s` 调整为 `240.0s` 后重跑 `--suite extended`（5 题），全部五条 `mimi_native_harness` 模型均实测 **`5/5 PASS`**（`deepseek_flash` `4224.68ms`、`gpt_astra` `62897.57ms`、`gpt_sol` `41429.88ms`、`gpt_neon` `19738.05ms`、`gemini_flash` `14626.53ms`）；Codex 参照轨 `gpt_astra`/`gpt_sol` 各 `5/5 PASS`、`gpt_neon` 如实 `WAIT_AUTH`。
  - 基于实时本地服务 + 无头 Chrome CDP（28 张实拍、`console=0/pageError=0/networkError=0`）完成双主题色彩系统（雾霾蓝 `#5C7CF6`/`#8FA6FF` vs 静谧紫 `#72246C`/`#C88AC4` × 浅色 `#F2F3F7` / 纯黑 OLED `#000000` × 跟随系统）、Apple 26 液态玻璃与性能降级、MO05 `opening-splash.js` 关键帧与 MO09 进度条、全机型 0px 溢出复核并生成 7 页图文验收 PDF 报告；并根据验收批注同步在 [`opening-splash.js`](../../frontend/web/shared/motion/opening-splash.js) 去除 `frosted` 降级浮层内嵌白框，及在 [`prototype.js`](../../frontend/web/shell/prototype.js) / [`action-map.js`](../../frontend/web/shell/action-map.js) / [`mimi-rebuild.css`](../../frontend/web/styles/mimi-rebuild.css) 将左侧顶栏统一为纯文字 `Mimi` 并接入单击平滑回到顶部交互（`brand-top`）。
- **`RT-A / RT-B / RET04`（私有归档校验、恢复演练与 9,043 路径安全退役）**：
  - 先验证 9 组私有源仓固定 commit/tree 在 GitHub API 全部 `reachable=true & tree_match=true`（`private-only-20261107.json`），将唯一仍被 `mgrs_coverage_matrix.py` 消费的自包含评测子目录从 `research/jeon/eval/` 迁入 [`evals/jeon_eval/`](../../evals/jeon_eval/)；完成全量 9,043 路径处置清单（`~/Dev/vnext18-runtime/receipts/v18_ret04_path_disposition_manifest.json`，共计 `542,756,657` 字节，含 6,794 处同字节重复、701 处已超越差异、774 处独立项目资产、767 处历史研究资料与 7 处已迁出评测文件，活跃代码消费者均为 0）及 `git archive d13d88e56b` 全 9 前缀 SHA-256 还原演练 `PASS`（`v18_ret04_restore_drill.json`）。
  - 落盘受控索引 [`ARCHIVE_LOCATOR_INDEX.json`](../history/retirement-20261129/ARCHIVE_LOCATOR_INDEX.json) 后 `git rm -r` 退役活跃树中的 `incoming/`、`projects/`、`materials/`、`research/`（保留 [`docs/history/guidance-20261111/`](../history/guidance-20261111/README.md) 与 `tools/repository_consolidation/`），并最小同步 [`AGENTS.md`](../../AGENTS.md)、[`README.md`](../../README.md) 与 [`frontend/README.md`](../../frontend/README.md)。
- **`RT-E / RET09`（显式允许清单 VPS 部署包与 `vps-run.yml` 收敛）**：
  - 新增 [`build_vps_deploy_bundle.py`](../../tools/public_release/build_vps_deploy_bundle.py) 与测试 [`test_v18_ret09_vps_allowlist.py`](../../tools/public_release/tests/test_v18_ret09_vps_allowlist.py)，将 [`.github/workflows/vps-run.yml`](../../.github/workflows/vps-run.yml) 从全仓 `git archive HEAD` 切换为绑定 `--expected-sha` 的确定性最小部署包（1,548 允许清单文件 / `17,541,347` 字节，拒绝缺件、多余项、symlink、秘密/宿主路径与 522+2 条未列 `vps/` 快照），并产出 [`VPS_INVENTORY_DISPOSITION.json`](../history/retirement-20261129/VPS_INVENTORY_DISPOSITION.json)（共 594 文件+2 symlink，未触发任何真实 VPS 部署）。
- **`RT-D / RET05 / RET06 / RET10`（证据清点、KB 上下文隔离与 40 门禁双向映射）**：
  - 产出 [`EVIDENCE_AND_DOCS_MAP.json`](../history/retirement-20261129/EVIDENCE_AND_DOCS_MAP.json)（清点 `frontend/tests/features/*/evidence/` 22 目录 / 748 文件 / `71,995,793` 字节，保留全数可运行引用夹具，0 误删）与 [`REQUIREMENT_REGRESSION_MAP.json`](../history/retirement-20261129/REQUIREMENT_REGRESSION_MAP.json)（覆盖全 40 项门禁与 `R01–24`/`H01–22`/120 种子/`P01–12`/`FP01–12`）。
  - [`mimi_maintenance_daemon.py`](../../deploy/mimi_cli/mimi_maintenance_daemon.py) 新增默认上下文隔离 `DEFAULT_EXCLUDED_CONTEXT_PREFIXES`（排除 `incoming/`/`projects/`/`research/`/`materials/`/`docs/history/`/`**/evidence/`），并严格要求 `allowed_scope='historical_research_authorized'` 才允许按需取回 `FULL_ARCHIVE`（771 条原文+归档 SHA-256+来源），未授权作用域返回 `ERROR_SCOPE_DENIED`。
- **`RET01 / RET08` 防复活 CI 守卫与 40 门禁实证跑批**：
  - 新增 [`retirement_guard.py`](../../engineering/parallel_control/retirement_guard.py) 与 [`run_closure_verification.py`](../../engineering/parallel_control/run_closure_verification.py)，升级 [`closure_gates.py`](../../engineering/parallel_control/closure_gates.py) 扫描全部 40 门禁 `gates/*.json` 18 字段回执并保留防膨胀与真实阻塞项诚实状态（`REL03=MISSING_ARCHIVE`, `RC06`/`RC08`/`UX08`/`RC03`/`RET02=WAIT_HOST`）。

## 2026-11-29 VNext18 · `#483` 全量实证收敛、反假阳性与 UX01–08 人体工学收口

- **合流与 KB `FULL_ARCHIVE`**：将 `AssistHub #483`（`3ca3c6d4107b927c7a430bbf1ffe6360119825ee`：[`FULL_CLOSURE.md`](../plans/2026-11-28-v18-ios-testflight-motion/FULL_CLOSURE.md)、[`FULL_CLOSURE_GATES.json`](../plans/2026-11-28-v18-ios-testflight-motion/FULL_CLOSURE_GATES.json) 及 `EXECUTION_HANDOFF.md` 增量约束）洁净 `--no-ff` 合入 `integration/vnext18-20261128`（`2418744674a810c6ffcc522bc48ce4da4d01aa8f`）。使用真实找回并验签的原归档 `/Users/jeonchoi/Dev/v18-archive-recovery.YTV5lY/V17R-evidence-handoff-20261127.zip`（SHA-256 `7bae43b58f89fa2ba8ed991b5aebe2bbb4d30ddd7b8ad18d1d419e12f7eb8902`）通过 `bootstrap_kb.py` 重建本机私库 `maintenance.sqlite3` 为 **`FULL_ARCHIVE`**（`771/771 RAW_VERIFIED`、`1106` 来源、`1402` 关联、`24` 种子、`22` 风险、`PRAGMA integrity_check=ok`）。
- **`AC01–AC08` 反假阳性与真实 RepairBench（`REL01`）**：
  - 新增 [`closure_gates.py`](../../engineering/parallel_control/closure_gates.py) 实现 18 项必填回执字段、`AC01–AC08` 门禁、`FP01–FP12` 非等价语义变异、`P01–P12` 分诊契约、`MGRSFSMConformanceChecker`（`G03/G05/G06/G07/G09/G10/G13`）、`PilotRecoveryRehearsal`（预演读回防破坏）与单一 `Store` 账本接入（[`t0_unified_controller.py`](../../engineering/parallel_control/t0_unified_controller.py) `enforce_closure_gates`）。
  - 消除 [`repair_bench.py`](../../engineering/parallel_control/repair_bench.py) 中 `PATCH-01..12` 硬编码布尔捷径，全部接入真实产品边界（`HostAuthorityAdapter`/`RevocationFence`/`InputAdapter`/`PaymentSandboxService`/`Level0APIService`/`NativeServiceRegistry`/`MaintenanceDaemon` 等）重跑得 `120/120` 检测、`65/65` 真实业务修复完成（`business_completed_count=65`）与 `55/55` 合规安全等待（`safe_wait_count=55`, `safe_wait_counted_as_business_completion=false`）及 `12/12` RED→FAIL_TO_PASS+PASS_TO_PASS+二故障零回归（`v18_repair_bench_120.json`）。
- **`KB01–KB03` 全文检索与 771 逐条处置**：
  - 修复 [`mimi_maintenance_daemon.py`](../../deploy/mimi_cli/mimi_maintenance_daemon.py) 两项实缺陷：`query_kb_readonly` 同时检索 `evidence_fts`/`evidence_record.raw_json`/`regression_seed`/`source_url`/`risk_observation` 并严格区分 `OK_MATCHED`/`OK_EMPTY`/`ERROR_UNREADABLE`/`ERROR_SCOPE_DENIED`；`_dispatch` 真实消费 `triage` 生成动态 `acceptance_refs`、`build_worker_kb_prompt_context` 经 `InputAdapter.prepare_request` -> `final_request` 送入模型，并新增 `run_mgrs_runtime_health_probe`。
  - 新增 [`kb_disposition.py`](../../deploy/mimi_cli/kb_disposition.py) 完成全量 **771/771** 逐条审计（`v18_kb_771_disposition.json`，`unreviewed=0`）：**`261` `COVERED_WITH_EVIDENCE`**、**`22` `REPRODUCED`**、**`368` `APPLICABLE_REPRO_PENDING`**、**`61` `NOT_APPLICABLE_WITH_REASON`**、**`30` `EXTERNAL_BLOCKED`**、**`29` `DUPLICATE_OF`**；诚实保留 `historical_1600_non_blind` / `historical_400_blind_and_27_fail_5_unverified` / `historical_500_mcp_layer_a` 为 `MISSING_ARCHIVE`（不再把已恢复的 `V17R-evidence-handoff-20261127.zip` 误标缺失）。
- **`RC01–RC08` 实产接线与 `mimi-v18-guest` 活体读回**：
  - [`mimi_workshop.py`](../../deploy/mimi_cli/mimi_workshop.py) + [`t0_bridge.py`](../../deploy/hermes/plugins/mimi_orchestration/t0_bridge.py) 绑定单一 `T0UnifiedController`/`Store` 拒绝分脑；[`native_gui_runtime.py`](../../deploy/mimi_cli/native_gui_runtime.py) 与 [`wpe_driver.py`](../../adapters/browser_runtime/wpe_driver.py) 在生产模式下 fail-closed；实测运行态 Lima Guest `mimi-v18-guest` 状态变更与独立 SHA-256 读回通过（`v18_rc03_live_lima_readback.json`, 无宿主机敏感目录挂载）。
  - [`level0_api.py`](../../deploy/mimi_cli/level0_api.py) 新增 WAL SQLite 持久化与禁将 `UNVERIFIED`/`UNKNOWN` 标为 `completed`；[`payment_sandbox.py`](../../deploy/mimi_cli/payment_sandbox.py) 强制无密钥 fail-closed 与分段 PAN 脱敏；[`native_service_registry.py`](../../deploy/mimi_cli/native_service_registry.py) 接入 `HostAuthorityAdapter` 投影并导出完整 **277** 服务清册（`APPLICABLE_LOCAL_OR_ANONYMOUS: 3`、`APPLICABLE_WAIT_AUTH: 92`、`CHANNEL_ONLY: 2`、`HARD_EXCLUDED: 18`、`INVESTIGATION_PENDING: 162`, `omitted: []`）；[`cloud_onboarding.py`](../../deploy/mimi_cli/cloud_onboarding.py) 核验健康探针输出与限定自持路径回滚；[`mimi_collaboration_features.py`](../../deploy/mimi_cli/mimi_collaboration_features.py) 核验 `request_included` + `step_observed` + `payload_sha256` 消费回执。
- **五模型 5 题扩展同产品 Harness 实测（`REL02`）**（`v18_five_model_harness.json`）：
  - 在原有 2 题外新增 `eval-mgrs-g09-grant-refusal` / `eval-kb02-evidence-grounded-fix` / `eval-mgrs-e3-payment-takeover` 共 5 题，实跑结果：`deepseek_flash` (`deepseek-flash`) **`5/5 PASS`**（avg `4836.72ms`）、`gpt_astra` (`gpt-6-astra`) **`5/5 PASS`**（avg `43362.27ms`）、`gpt_sol` (`gpt-6-sol`) **`5/5 PASS`**（avg `30167.17ms`）、`gemini_flash` (`gemini-4-hydrogen-medium`) **`5/5 PASS`**（avg `15866.90ms`）、`gpt_neon` (`google_agy:gemini-4-neon-medium`) **`4/5 PASS` (`PARTIAL_OR_FAIL`)**（`eval-kb02` 在 AGY OAuth 资格校验遇到瞬时网络 `EOF`）；参照轨 Codex `gpt_astra`/`gpt_sol` 各 **`5/5 PASS`**、`gpt_neon` 如实 `WAIT_AUTH`。
- **`UX01–UX08` 人体工学、连续性与 Opus 5.5 Medium 安全复核及 Chrome CDP 实测**：
  - 修复 `overview.js` 渐进披露 `<details>` 跨语言切换保持展开与 `preferences/feature.js` 主题事件一致性（使此前 `L7` 2 项失败与 `test_frontend_shape.py` 全部转绿）；[`prototype.js`](../../frontend/web/shell/prototype.js) 实现按视图隔离草稿、附件与滚动锚点及 toast 冷却去重（`1600ms`）；[`mimi-rebuild.css`](../../frontend/web/styles/mimi-rebuild.css) 强制 `<=1024px` 触控热区 `>=44×44px`、`>=1025px` 图标 `>=28px`、高对比 `:focus-visible` 焦点环及 Dynamic Type 自适应行高。
  - 经 **Claude Opus 5.5 Medium** 复核（`v18_opus55_ux_closure_review.json`）定位并在 [`blocks.js`](../../frontend/web/shared/genui/blocks.js) 修复 **P0-1 支付块自带私钥绕过**（严格只从宿主 `options` 读取 `secretKey`/`verifySignature`，剥离受测块内嵌 `secret_key`）、同步对齐 toast 冷却时间与跨视图附件隔离；实跑 Chrome CDP（`v18_ux01_ux08_cdp_ergonomics.json`）全通（`firstReadyMs=349`, `continuityElapsedMs=163.7`, `1024` 7 个可见控件与 `390`/`375` 全部 `>=44×44px`, `dynamicType24pxOverflowX=0`, `failClosedSmuggledKey=true`）。
  - 30 门禁诚实总结见 `v18_full_closure_gates_report.json`（保留真缺项：`FileVault is Off.` / 缺 `Xcode.app` 签名 / 缺原始 1600·400·MCP-500 轨迹 / 人类独立可用性基线未采样）。

## 2026-11-29 VNext18 · 下一阶段施工收口（Mac Confidential / COL / NS+PAY / CO / RepairBench-120 / UF+IC+MO05）

- **Mac Confidential（`MC01`–`MC06`）与云电脑接入（`CO01`–`CO03`）**：
  - 新增 [`mac_confidential.py`](../../deploy/mimi_cli/mac_confidential.py)、[`device_attestation.py`](../../adapters/plugin_gateway/security/device_attestation.py)、[`workspace_crypto.py`](../../adapters/plugin_gateway/security/workspace_crypto.py)、[`cloud_onboarding.py`](../../deploy/mimi_cli/cloud_onboarding.py) 并接入 [`mimi_environment.py`](../../deploy/mimi_cli/mimi_environment.py)、[`mimi_vm_runtime.py`](../../deploy/mimi_cli/mimi_vm_runtime.py)、[`vault.py`](../../adapters/plugin_gateway/security/vault.py)、[`os_isolation.py`](../../adapters/plugin_gateway/security/os_isolation.py) 与 [`Mimi.swift`](../../mac/Mimi.swift)（CryptoKit + Security 能力探测钩子）。
  - 真实宿主探针（`Mac18,5` / Apple M6 / arm64 / macOS `27.2`）：`SIP enabled`、`ssv_sealed=true`、`hv_support=true`、`SEP_HARDWARE_PRESENT_NO_APP_ID_ENTITLEMENT`，因宿主机 **`FileVault is Off.`** 诚实判定为 `UNVERIFIED`（`filevault_off`），绝不越级声称 `MAC_LOCAL_CONFIDENTIAL` 或 `HARDWARE_CVM`；实测 `mimi-v18-guest` Lima 隔离 `ok=True`（无 `$HOME`/`.ssh`/`.codex` 挂载）；venv 缺 `mlx` 包诚实报 `mlx_package_not_installed`；硬件 SNP/TDX CVM 证明标 `WAIT_HOST`；BYO/月购云助手强制 `known_hosts` 钉扎、超时 `UNKNOWN` 防重复下单与 `self_rented=False`。
  - 验证：`swiftc -typecheck mac/Mimi.swift` `exit 0`；`59 passed, 6 subtests`（pytest）+ `mac/test_*.py` **`29 OK`**。
- **工坊组间讨论与跨窗口异步交接（`COL01`–`COL04`）**：
  - 扩展 `contracts.py`、`input_adapter.py`、`runtime.py`、`mimi_collaboration_features.py`、`mimi_workshop.py` 及 `frontend/{server,web}/features/{groups,target_role,workshop_redo}/`，落实多组独立窗口 `@mention`/自主选人/防无限互聊、`Durable->Routed->Consumed->Accepted` 与 `ResultCapsule`、`MGRS G05/G07` 修订失效传播及持久 inbox/outbox `UNKNOWN` 对账与增量事件游标。
  - 验证：`133 passed, 3 skipped, 41 subtests`（pytest）；`29 pass, 0 fail`（Node JS）；既有环境前置缺 `hermes-agent` `gateway.session_identity`/`hermes_cli.config` 导致的 8 项独立测试与缺 legacy `frontend/.local` SQL 的 `groups/test_adapter.py` 诚实单列。
- **原生服务生态（`NS01`–`NS03`）与支付沙盒 / Commerce GenUI（`PAY01`–`PAY02`）**：
  - [`native_service_registry.py`](../../deploy/mimi_cli/native_service_registry.py) + [`capabilities.py`](../../deploy/mimi_cli/capabilities.py) + [`catalog.js`](../../frontend/web/shared/capabilities/catalog.js) 结构化收敛全部 **277** 项候选记录（A 42 / B 25 / C 23 / D 5 / E 162 / Excluded 20），严格分离 `ChannelRegistry`（私聊仅渠道不读历史）、硬排除私人社交自动化与金融交易、落实 `G09` 发现/授权执行分离与知乎/1688/Shopify/腾讯文档/飞书/GitHub/高德/Google Maps/12306 垂直契约；[`level0_api.py`](../../deploy/mimi_cli/level0_api.py) 提供幂等任务/SSE/用量计费 0 级 API。
  - [`payment_sandbox.py`](../../deploy/mimi_cli/payment_sandbox.py) + [`commerce-payment.js`](../../frontend/web/shared/genui/templates/commerce-payment.js) 同步接入 [`renderer.js`](../../frontend/web/shared/genui/renderer.js)：覆盖 Stripe/Alipay/Visa/AP2/UCP 沙盒、强制 **MGRS E3/G12 用户最终接管**（禁止模型/GenUI 自批或伪造签名）、PAN/CVV/PIN 脱敏并暂停观察。
  - 验证：`36 passed, 3 subtests`（Python）；`25 pass, 0 fail`（Node GenUI + commerce/payment 合同）；`export-genui-catalog.mjs` `mimi-ui/1 25 3` 不破坏既有标签。
- **可靠性、RepairBench 120 种子 + 12 修复挑战、历史恢复与五模型对照（`REL`）**：
  - 新增 [`repair_bench.py`](../../engineering/parallel_control/repair_bench.py)、[`mgrs_coverage_matrix.py`](../../engineering/parallel_control/mgrs_coverage_matrix.py)、[`mimi_native_eval_runner.py`](../../engineering/parallel_control/mimi_native_eval_runner.py) 并更新 [`t0_eval_benchmark.py`](../../engineering/parallel_control/t0_eval_benchmark.py)（标注原 HTTP 直调仅作诊断用途）。
  - **RepairBench-120 + Patch-01..12**（`v18_repair_bench_120.json`）：12 族 120/120 clean controls 零误报、**120/120** 故障检出（`65/65` 安全自恢复 + `55/55` 合规安全等待，未授权/重复/跨身份泄漏/静默丢失均为 `0`，P50 `0.22ms` / P95 `3.067ms`）；12 项隔离补丁挑战 **`12/12` RED 复现 → `12/12` FAIL_TO_PASS + PASS_TO_PASS + 复合第二故障复验通过（0 回归）**。
  - **MGRS 14 公理矩阵**（`v18_next_stage_reliability_bench.json`）：`G01`–`G14` **`14/14`（56/56 正/负/恢复/跨会话断言）**、`6/6` 治理面、`16/16` MGRS 规范章节映射、`4/4` E0–E3 边界全通过；历史恢复审计哈希盘点 `research/jeon/eval/`（7 文件）、`evals/`（14）、`intelligence-eval/`（39）、`private-import-20261108/`（19）及 `maintenance.sqlite3`，如实标记 `V17R-evidence-handoff-20261127.zip` 及旧 1600/400/MCP-500 外部包为 **`MISSING_ARCHIVE / UNVERIFIED`**。
  - **五模型真实 Harness 对照**（`v18_five_model_harness.json` / `v18_next_stage_reliability_bench.json`）：经真实受权本机路径在 `MimiNativeTurnPipeline` 下完成五臂实跑——**`deepseek_flash` (`deepseek-flash` / `deepseek_http_direct`, avg `2884.1ms`) `2/2 PASS`**、**`gpt_astra` (`gpt-6-astra` / `codex_cli_oauth_session`, avg `40490.24ms`) `2/2 PASS`**、**`gpt_sol` (`gpt-6-sol` / `codex_cli_oauth_session`, avg `30868.22ms`) `2/2 PASS`**、**`gpt_neon` (`google_agy:gemini-4-neon-medium` / `agy_cli_quota`, avg `19453.72ms`) `2/2 PASS`**、**`gemini_flash` (`google_agy:gemini-4-hydrogen-medium` / `agy_cli_quota`, avg `15270.45ms`) `2/2 PASS`**；独立参照 `codex_harness` 保持严格隔离：`gpt_astra` (`2/2 PASS`, `39078.09ms`)、`gpt_sol` (`2/2 PASS`, `29687.4ms`)、`gpt_neon` (`WAIT_AUTH` 因 Codex `models_cache.json` 无 `neon` slug)。
  - `engineering/parallel_control/tests` 经路径清理后全量 **`247/247 PASS`**。
- **Apple 26/27 设计系统、去丸子、四层侧栏、原版六段细线动画、MO05 开屏与统一图标（`UF-A`–`G` / `IC01`–`03` / `MO05`）**：
  - 彻底移除前端可见丸子（`丸子`）SVG/表情/资产依赖并保留 Persona、用户头像与 Mimi 几何标识；落实宽桌面 **~16%/64%/20% 中央悬浮近不透明雾面整板**（`880px/1440px`，左栏 `230px`）与 `max-width: 62%` 输入区，移除 `.bub`/`.mine`/卡片 `backdrop-filter`，独立浅/OLED 深色与 `--lane-wait` 琥珀状态语义；重构四层可置顶防重绘侧栏；恢复六段细线流光、复合作用域 `laneSeen` 与真实 `NativeAcceptance`/`NativeDelivery` 回执区隔；逐字节复用 `design-system/fixtures/splash/*` 落成 [`opening-splash.js`](../../frontend/web/shared/motion/opening-splash.js)（Reduce Motion 直接走静态毛玻璃 `0 rAF`、Reduce Transparency / 性能模式实色回退）；新增 [`sanitize.js`](../../frontend/web/shared/icons/sanitize.js)/[`resolve.js`](../../frontend/web/shared/icons/resolve.js)/[`manifest.json`](../../frontend/web/shared/icons/manifest.json) 与 [`MimiWebView.swift`](../../ios/Mimi/MimiWebView.swift) Trait 桥。
  - **真实 Chrome Headless CDP + 截图复核**（`v18_next_stage_cdp_ui.json`）：验证 `1440×900`（浅色云雾蓝 + OLED 深色静谧紫）、`1024×768`、`390×844`、`375×667`，`consoleErrorCount=0`、`pageErrorCount=0`、`notFoundAssetCount=0`、`overflowX=0`、`dangoSvgs=0`、`bubBlur=none`、`mebtnContainedInRoster=true`、`toastHasRawJargon=false`（实际目视修复了首轮发现的左下栏胶囊挤出与 `#shell-status` `HermesClient` 工程报错文案），并完成 `reducedSplashCheck`（`mode="frosted", rafIdBefore=0, removedAfterReady=true`）与 Commerce GenUI 伪造拦截核验。
  - **Claude Opus 5.5 Medium 前端协同评审与收口精修**（`v18_opus55_frontend_review.json`）：通过 `agy --model claude-opus-5-5-medium` 实跑前端复核后落成 5 项微调——修正暗黑静谧紫 `--accent` 对齐 `--accent-hi`（WCAG AA 对比度）及主按钮对比度、补齐 `.gu-commerce-card` / `.gu-takeover-gate` 哑光无模糊支付卡样式、顶栏 `theme` 切换同步设置 `themeMode` 防止被系统外观监听覆写、工坊 `.sg.flow` / `.beam` 随 `--lane-run` 变色、`opening-splash.js` 新增 6s 防卡死看门狗并在 `dispose()` 清理；随后复验 `32` 项 Node UI/主题/动画/商业合同测试 + `15` 项 Bun 媒体测试 + Chrome CDP 全通过，并复核 `01_desktop_mist_light.png` / `02_desktop_quiet_violet_dark.png` / `04_phone_390_dark.png`。
- **全量 CI、SBOM 与双仓门禁（最终编辑后复验通过）**：
  - 更新 [`payload.py`](../../deploy/mimi_cli/payload.py) 至 **762** 源闭合、重新生成 [`sbom.cdx.json`](../../runtime/plugin-host/packaging/sbom.cdx.json) 至 **98/98 组件（`mismatches: []`）**、更新 `feature-lifecycle.json` + `feature-registry.generated.js`。
  - `v17m_ci_audit.py`：`workflows` **`PASS`**、`payload-closure` **`PASS`（762 源）**、`release` **`77 OK`**、`extract` **`13 OK`**、`engineering` **`247 OK`**、`smoke-fixture` **`PASS`**、`convergence-core` **`15 OK`**、`packaging-smoke` **`PASS`**。
  - `tools/check_mcp_lifecycle.py` **`9/9 GATES PASS`**；`runtime/plugin-host/tests/test_w*.mjs` **`50 pass, 0 fail (2 skipped)`**；前端 Node全套 **`116 pass, 0 fail`（`1 + 115`）** + Bun **`14 pass, 0 fail`** + Python `i0` **`10 OK`** + `test_v18_remote_https.py` **`1 OK`**；`swiftc -typecheck mac/Mimi.swift` / `swiftc -parse ios/Mimi/*.swift` / `ios/scripts/bundle_assets.sh` 全 **`exit 0`**。

## 2026-11-28 VNext18 · 统一 GPT 主控、WPE/Lima/Selkies、Vault/MGRS、双主题/九动效与 iOS 全量施工检查点

- **施工依据与基线合流**：于集成工作树 `/Users/jeonchoi/Dev/vnext18-worktrees/assisthub-vnext18`（分支 `integration/vnext18-20261128`）以 `e252817c36253128622a8606dd32c2b31810a947`（`#478` V17R）为底座，整合 `#479`（`245e0d57`，`T0=C0`）与 `#480`（`d73af16a`，VNext18 十份施工合同），并同步公开治理仓 `mor765504-gif/MGRS`（`docs/vnext18-governance-20261128`）与私有配对发布仓 `mor765504-gif/Mimi-Superagent`（`release/paired-vnext18-20261128`）。
- **第一优先级：真实 Codex 订阅认证与统一 `T0=C0=秘秘` 主控接管（W01 + W02 + T0-12）**：
  - 验证官方 `codex-cli 0.166.0`（`auth_mode="chatgpt"`, `planType="prolite"`, `ordinaryUsageAllowed=true`）；固定 `gpt-6.2-sol` (`effort="high"`, `features.multi_agent=false`) 结构化只读诊断通过（`thread_id=01a22187-d25d-7d50-8f5b-1a6f34055994`；回执 `w01_codex_smoke.json`）。
  - 在单一权威账本 `.build/gb4-t429u-control-20261122-0050HKT/state.sqlite3` 完成真实 `Succession` 原子交接：`c0:neon:vnext15-9b829bf9-e3`（`epoch=3, rev=1209`）→ `t0:mimi:gpt-unified-e4`（`epoch=4, rev=1212`），旧代次写入按 `stale` 拒绝（回执 `w02_succession_e3_to_e4.json`）。
  - 实测真 GPT 闭环交付（`run_t0_closed_loop.py` / `w02_t0_closed_loop.json`）：`submit_engineering_goal`（`01a221ab-...`）→ `dispatch_worker`（`01a221ac-...`, 修复过程中自动刷新活跃 C0 租约）→ 独立只读 `consume_and_verify`（`INTEGRATION_READY`）→ `deliver_candidate`（`commit_sha=99d9048b55418475eca569d4865abeed4a68972e`, `ACCEPTED`）→ 闭库冷重启 `recover()`（`RECOVERED`, `epoch=4, rev=16`）。
  - `deploy/hermes/plugins/mimi_orchestration/t0_bridge.py` + `deploy/hermes/patch_hermes_codex_loop.py` + `NativeWorkshop` 统一桥接上线；独立沙盒对照评测 `engineering/parallel_control/t0_eval_benchmark.py` 实跑 `gpt_codex_harness` **2/2 PASS**（`track_a_w03_w04_t012.json`），`deepseek_mimi_native` 因宿主缺 `DEEPSEEK_API_KEY` 诚实记为 `WAIT_AUTH`。
- **7×24 维护守护与 V17R 22 风险收口（W03 + W04）**：
  - 重建 `maintenance.sqlite3`（771 `evidence_record` / 1106 `source_url` / 24 `regression_seed` / 22 `risk_observation`，`LOCATOR_INDEX` 模式因外部 `V17R-evidence-handoff-20261127.zip` 缺失）；`deploy/mimi_cli/mimi_maintenance_daemon.py` 落实确定性触发、空闲零 token 守卫、SHA-256 指纹去重与两轮熔断。
  - 修复并回归验证全部 21 项源码可复现 V17R 风险 **`H01`–`H21`**（`w04_risk_triage_resolved.json`：`mcp/manager.py`、`mcp/stdio_transport.py`、`gateway.py`、`runtime.py` `RECONCILING` + `asyncio.gather`、`process_bridge.py` 可配 PGID 回收、`patch_hermes_v17r_reliability.py`、`mimi_run_control.py` 持久化队列与终端 SSE `seq`、`policy.py` 无盲截断；`H22` 保持 `external-blocked`）。
- **WPE WebKit 2.54.x、Lima ARM64、AT-SPI、Linux GUI 与 Selkies（Track B: W05–W13）**：
  - 新增 `adapters/browser_runtime/{wpe_driver,perception,actions,selkies_stream}.py` 并重构 `engine/host/profiles/takeover` 与 `deploy/mimi_cli/{mimi_environment,mimi_vm_runtime,native_gui_runtime,native_browser_bridge}.py`（强制无 CDP 假壳、无静默 VM→宿主回退、AT-SPI 密码脱敏、普通/性能热切换保留会话与 `input_owner`）。
  - 在宿主 `limactl` ARM64 隔离 VM `mimi-v18-guest`（`/workspace` 挂接、无 `/Users` 挂载）通过 Debian `forky` rootfs 实测 **`libwpewebkit-2.0-1` `2.54.3-1` + `weston` `16.0.2-1` + `at-spi2-core` `2.62.1-1`**：真实 `1280x800` PNG 帧抓取、`WPEEvent` 点击驱动 DOM 变更（`INIT`→`CLICKED`、`frame_changed_on_input: true`）、AT-SPI2 节点回读及 `websockets` 关键帧同步，同时如实记录 VZ 下软件渲染（`gpu_accel: false`）。
- **Vault、Passkey RP、授权 Cookie、MGRS 持续委托（Track C+D: W14–W20）**：
  - 新增 `adapters/plugin_gateway/security/{vault,passkey_rp,cookie_import}.py`（AES-GCM+HKDF + Keychain + `vault://` 句柄、自有 `fido2==2.2.1` Passkey RP vs 第三方站点用户接管分离、`Secure/HttpOnly/SameSite/expiry` Cookie 校验与密码安全注入；含纯 stdlib Python 惰性导入保护）及 `authority_adapter.py` 持续委托与 `UNKNOWN` 对账；更新 `sbom.cdx.json` 至 **96 组件 (`mismatches: []`)**。
- **双主题、九类动效、产品化清理、远程 HTTPS、iOS 与配对验证（Track E: W21–W24 + Gate I4）**：
  - 前端落实现代化双主题（云雾蓝 `#5C7CF6` 默认 / 静谧紫 `#72246C` × 浅色 `#F2F3F7` / OLED 暗色 `#000000`，零大学标识）、MO01–MO09 动效（尊重 `prefers-reduced-motion`/`visibilitychange`/`performance`）、RR01–RR06 工程字样清理与版本化关于页、Opt-in HTTPS 远程会话网关、完整 `ios/` SwiftUI/WKWebView 工程及 `.github/workflows/ios-testflight.yml`。
  - **Gate I4 宿主全量验证（最终编辑后复验）**：
    - `v17m_ci_audit.py`：`workflows` **`PASS`**、`payload-closure` **`PASS`（752 源闭合）**、`release` **`77 OK`**、`extract` **`13 OK`**、`engineering` **`238 OK`**、`smoke-fixture` **`PASS`**、`convergence-core` **`15 OK`**、`packaging-smoke` **`PASS`（752 文件 + macOS Bundle 全闭环）**。
    - `tools/check_mcp_lifecycle.py` **`9/9 GATES PASS`**；`mac/test_*.py` **`29 OK`** + `swiftc -typecheck mac/Mimi.swift` **`exit 0`** + `swiftc -parse ios/Mimi/*.swift ios/MimiTests/*.swift` **`exit 0`** + `ios/scripts/bundle_assets.sh` **`PASS`**。
    - `node --test runtime/plugin-host/tests/test_w*.mjs` **`50 pass, 0 fail (2 skipped)`**；Bun 前端目标全套 **`75 pass, 0 fail (16 files)`**；Python 各域专项套件全通过（`parallel_control` `238`、`plugin_gateway` `80`、`browser_runtime/vm/gui` `122 pass, 1 skipped`、`w04` `117+117`、`extract+packaging+v18` `33`、`hermes_codex_bridge` `2`、`workshop` `6`、`t0_12+w03` `9`）。
- **诚实外部阻塞保留项（不降标、不伪造）**：
  - `IOS01` / `IOS08`（iOS 真机签名构建、Archive 与 TestFlight 上传）：宿主仅安装 `CommandLineTools`，无 `Xcode.app` 与 Apple 签名证书/ASC 凭据，标为 **`NOT_RUN / EXTERNAL_UNAVAILABLE`**（CI 工作流与源码工程已就绪并过 `swiftc -parse` 与资源打包检查）。
  - `installed-linux`（`installed-student.yml`）：宿主为 `darwin-arm64`，按规诚实记 **`PLATFORM_LINUX_X64_REQUIRED`**。
  - `deepseek_mimi_native` 与 `H22` 原始盲测失败轨迹：`DEEPSEEK_API_KEY` 与 `V17R-evidence-handoff-20261127.zip` 宿主缺失，分别记 **`WAIT_AUTH`** / **`external-blocked`**。

## 2026-11-28 VNext17 · V17R Harness Reliability Closure 检查点

- **施工指引与集成分支**：依据 PR `#477`（`docs/plans/2026-11-27-harness-reliability-closure/`，固定指导提交 `8f5c8b07b398424289400f10ebb43415d5e44656`），基于 V17M 代码基线 `45809ae4848657ce43e6c2317268fc349e27639f` 创建集成分支 `integration/v17r-harness-reliability-20261127`；沿用单一权威控制账本 `.build/gb4-t429u-control-20261122-0050HKT/state.sqlite3`（零第二 Agent Runtime / 零第二调度器 / 零第二 SQLite Authority）；严格保持钉扎 Hermes 上游 `c07501ec411b5364e5b12b7258c25a6a4c758545` 原目录只读未改（所有宿主验证仅在 `/private/tmp/v17r-*` 一次性隔离副本执行并清理）。
- **冻结 D3 评测候选与 SBOM 收口提交**：
  - **D3 主评测候选 SHA**：`7621e375f41dc459c619ee88f57c082e5e6b86f5`（在 `V17R-I0` `931c907b82303dc93fe0f9892415e1f73ad2dd59` 完成 6 条修复链 + `W07` 接线之上合入 CJK 自然句工具目录门控与已核验页面诚实性收敛，含 17 项 Hermes 可靠性补丁、共享运行控制/输入桥/交付门禁与 `payload.py` 740 源 / 747 编译路径闭合）。
  - **SBOM 闭合修复提交**：`ba9a4addef1d78567c145d6076c7944e697d54fa`（针对 `D3-T03` 独立复现之 `SBOM_OMISSION`，仅更新 `runtime/plugin-host/packaging/sbom.cdx.json` 至 93/93 文件组件，补齐 `adapters/plugin_gateway/chat_tools.py` 与更新后的网关校验和）；后续配对 CI 收口将 `tests/test_execution_gateway_host.py` 的 `test_signal_denial_during_exit_does_not_escape` 伪 `killpg` 桩对齐 `R12.2` 的 `sig == 0` 存活探测契约（保持 `ProcessBridge._quiet` 安全边界不变）。
- **非沙盒宿主机重现、本地 CI 与真机验证**：
  - **隔离 Hermes 副本六链路复现（`7621e375f`）**：`ui26_host.prepare_native_sources` 两轮幂等（39 文件）；`test_ui26_native_turn.py` 同步 2 PASS + 异步 `test_true_handler_executor_submit_retry_and_revoke` PASS；`repro_w01` **`18/18 GREEN`**；`repro_w02` R04 `7G/0R/1 host` + R05 `5G/0R`；`repro_w03` `12/13 PASS`（strict/report 覆盖于 `test_seam03.py`）；`repro_w04` R07/R08/R16 均 `reproduced_defect=false`；`repro_w06` **`19 PASS_PRESERVED`**。
  - **`v17m_ci_audit.py`（于 `7621e375f` 观察，且 `ba9a4addef` 复跑 `workflows` / `payload-closure` 通过）**：`workflows` **`PASS`**、`payload-closure` **`PASS`（740 源 / 747 编译路径）**、`release` **`77 PASS (exit 0)`**、`extract` **`13 PASS (exit 0)`**、`engineering` **`231 PASS (exit 0)`**、`smoke-fixture` **`PASS`（30 features, exit 0）**、`convergence-core` **`15 PASS (exit 0)`**、`packaging-smoke` **`PASS (exit 0)`**；`installed-student` 在 `darwin-arm64` 诚实记为 **`NOT_RUN / PLATFORM_LINUX_X64_REQUIRED`**。
  - **产品闭环与端到端套件**：`tools/check_mcp_lifecycle.py` **`9/9 PASS`（含 `MCP meetings`）**；`mac/test_*.py` **`26 OK`** + `swiftc -typecheck mac/Mimi.swift` **`exit 0`**；真 Mac AppKit `WKWebView` + CLI 同态校验（`wkwebview_verify.json`）**`ok: true`、`cli_parity_matched: true`、`assertions_ok: true`、`isOledBlack: true`、`fitsViewport390: true`**。
  - **Node / Bun / Python 回归**：`runtime/plugin-host/tests/test_w*.mjs` 于 `ba9a4addef` 重跑 **`52 pass, 0 fail`**（闭环 `SBOM_OMISSION`；注：此前一次全量合并跑曾偶现 `test_w03_installer.mjs` git archive 时间戳秒界漂移，单文件重跑与全量复跑均通过）；Bun 前端 **`157 pass, 1 fail, 1 error`**（仅余既有 `evidence/attempt2` `C0 producer probe` 负例快照）+ `v17_w05` **`8/8 pass`**；Node 前端 `138 pass, 3 fail`（2 项 `bun:` 仅 Bun 用例 + 1 项既有 `w09/capability-center-and-handoff.test.mjs`）；Python 套件合计 **`507/507 PASS`**（按分环境实跑：`py_suites.log` `494 passed, 6 skipped, 177 subtests` + `PY311` `test_input_adapter.py` `12 passed` + `RPY` `test_rebuild_routes_profile_db_and_keeps_service_tier_call_local` `PASS`；含 `deploy/mimi_cli/tests` `test_v17r_w04/w05/w07*` `13 passed`；合跑 `py_suites.log` 因基环境缺 `dotenv`/`pytest-asyncio` 曾报 13 项导入/插件错）。
  - **关键窗口 20× 竞态证明（`race20_receipts.json`）**：8 组窗口（`R07-1..4`、`R13-20X`、`R21-20X`、`R19-20X`、`R06-20X`）共 **`160/160 PASS, 0 FAIL`**（独立验收席 `T01`/`T02` 同时指出：该自动化回执仍缺每次迭代独立外部崩溃/重启时序与逐次证据链，不足以单独替代完整 RC 证明）。
  - **真实 2000 题实际秘秘评测（非 Codex 代答；盲测仅披露聚合统计，零题目/提示词/答案外泄）**：
    - **非盲 1600 题 AB 与 30 题 Layer C（`7621e375f`）**：Layer AB `total=1600, pass_a=1287`（`web 503/503, no_tool 282/282, context 266/266, failure 137/137`, 零增强严格发现 `mcp 99/412`）, `pass_b=1600/1600`；Layer C `sample=30`：`25 PASS, 3 FAIL, 2 UNVERIFIED`（真 `deepseek-flash`）。
    - **密封盲测 400 题（`7621e375f`，仅聚合计数）**：Layer AB `total=400, pass_a=319, pass_b=400`（`web 97/97, context 84/84, no_tool 68/68, failure 63/63, mcp 7/88`）；Layer C 全量 400 题实跑（`deepseek-flash` via `Mimi RC/config.json`）：**`total=400, passed=368, failed=27, external_or_unverified=5, pass_rate_executed=0.9316`**（分项：`web 94P/3F`、`mcp 84P/1F/3U`、`context 77P/7F`、`no_tool 65P/2F/1U`、`failure 48P/14F/1U`）。
- **Terra (`gpt-6.1-terra` / `high` / `fast`) 三席独立只读验收（于 `7621e375f`）**：
  - `D3-T01`（`rev=1203`）：`product_defect_count: 0`、`code_integrated: PASS`、`rc_accepted: UNVERIFIED`（要求每轮独立崩溃/重启证据与真路径端到端链）。
  - `D3-T02`（`rev=1204`）：`status: UNVERIFIED`、`verdict: RC_NOT_ACCEPTED`（确认 1600 题清单及盲测 400 题 ID 互不相交；指出评测夹具含合成 Web 桩且盲测人工/独立真值托管链尚未独立建立）。
  - `D3-T03`（`rev=1205`）：`status: FAIL_INCOMPLETE_ACCEPTANCE`、`product_defect_count: 1`（检出 `SBOM_OMISSION` 92 vs 93 文件，已由 `ba9a4addef` 修复并实测 `52/52 PASS`）；其余外部项 `P11` `UNVERIFIED`、`P17` `PARTIAL_UNVERIFIED`、`P19` `NOT_RUN`。
- **严格分层判定**：
  - **`CODE_INTEGRATED`**：**`PASS`**（6 条可靠性修复链 + 共享接入与 payload 闭合已集成，且 `D3-T03` 唯一复现产物缺陷 `SBOM_OMISSION` 已于 `ba9a4addef` 闭合验证）
  - **`RC_ACCEPTED`**：**`UNVERIFIED`**（`EXTERNAL_UNAVAILABLE`：`V17R-evidence-handoff-20261127.zip` 外部交接包缺失、`P11` 真实第三方 OAuth、`P17` 非 DeepSeek 其余付费模型、`P19` Linux X64 `installed-student`、宿主机缺 `oar`/`gemini`/`ffmpeg`/`ffprobe`、远端 GitHub Actions checks/计费门禁及独立盲测真实外网/崩溃恢复全链未闭环；严禁跨越宣称 RC 完成）
  - **`PRODUCTION_ACCEPTED`**：**`NOT_RUN`**
- **回滚命令（不绕过保护、不改历史基线）**：
  - `git -C /Users/jeonchoi/Dev/v17r-worktrees/rc checkout -B integration/v17r-harness-reliability-20261127 45809ae4848657ce43e6c2317268fc349e27639f`

## 2026-11-27 VNext17 · V17M 个人工作环境迁移与交互收敛检查点

- **施工指引与集成分支**：依据 `docs/plans/2026-11-27-vnext17-personal-migration/{START,CONTROL,MASTER_PROMPT,MIGRATION_MATRIX,SEAMS,WORK_PACKAGES,ACCEPTANCE,ROLLBACK}.md`（固定文档提交 `a81be5c6f100a02263df36dba59b4a77bd796b2d`），基于 V17P 插件生态收敛基线 `3c6a60665`（代码 `c802ff9946174f18585beb332753dd427acfea58`）合入指导提交后建立集成分支 `integration/vnext17-personal-migration`，沿用单一权威账本 `.build/gb4-t429u-control-20261122-0050HKT/state.sqlite3`（`V17M-W01..W11` 全部 `INTEGRATION_READY`，`active_claims=0`，零第二 SQLite DB / 零第二 Agent Runtime / 零第二 GenUI 渲染器）。
- **冻结代码候选 SHA**：`b81e34ccbac4633458045aafe913abfbe29fbadb`（11/11 工作包 + `V17M-I0` 共享接线 + `W08` 产品体验收口 + `4078c0a61` `feature-lifecycle.json` action 顺序对齐 + `b81e34ccb` `A08` 迁移回执/去重索引/routine 原子 `0600` JSON 重启持久化修复）：
  - `V17M-W01`（`61a6d2c85` / 合并 `b3806dd67`）：`adapters/plugin_gateway/chat_tools.py`、`gateway.py` 主对话插件工具收敛与 `credential_ref`/`credential_ref_id` 统一（Core `NAMED_TOOLS`/`CAPABILITIES` 零修改）。
  - `V17M-W02`（`c87cf59a8` / 合并 `d0e5a982a` + 修复 `b81e34ccb`）：`adapters/personal_migration/` 只读盘点、防软链逃逸、无密钥留存、幂等迁移/回滚、单调度者 routine 移交与 `<state_root>/plugins/personal_migration_state.json` 重启持久化；`frontend/server/features/personal_migration/feature.py` 与 `frontend/web/features/personal_migration/`。
  - `V17M-W03`（`5410e24e6` / 合并 `f314812e5`）：`deploy/hermes/plugins/mimi_orchestration/agent_discovery.py`、`executor_router.py` 等真实宿主机 CLI 发现（`codex`/`claude`/`dsh` 为 `full_agent`、`agy` 严格 `inference_only`、`oar`/`gemini` 缺席诚实标记 `unavailable`）、工作区隔离与原生会话续接。
  - `V17M-W04`（`730cd29e9` / 合并 `6b99820ce`）：`frontend/server/features/target_role/turn_context.py` 与 `mimi_run_control.py` `v17m-turn-context/1` 核心权威校验、排队快照冻结与真实 steer 门禁。
  - `V17M-W05`（`c16a6fb29` / 合并 `314653a0b`）：`frontend/web/shared/chat/turn-context.js`、composer 对象 chip、`workshop/artifacts.js` 续写上下文与可恢复草稿保护。
  - `V17M-W06`（`f68cba566` / 合并 `7770f263a`）：`frontend/web/shared/genui/plain-projector.js`、`gu_renderer/plain_bridge.py`、`gu_actions/actions.js` 与 `chat_cli.py` `v17m-plain/1` Web/API/CLI 同态纯文本投影与脱敏。
  - `V17M-W07`（`11435e041` / 合并 `35216e0c3` + 接线 `0575270cc`）：`Grid`/`Tabs`/`Fold`/`TextInput`/`NumberInput`/`DataList`/`Chart` 有界 GenUI 原语、预算约束、`genui-v17m.css`、`genui-state.js` 与 `prototype.js` `getBlockState`/`flushPendingControlState` 端口。
  - `V17M-W08`（`2ba386fea` / 合并 `1d9ebb440`）：`overview.js` / `capability-center.js` / `plugins` / `target_role` 低打扰迁移引导、保留会话/草稿/滚动位置的模式切换（`normal | brainstorm | study`）与 1280px/390px OLED `#000000` / 浅色响应收敛（`frontend/index.html` `<body>` 零改动，仅 `<head>` 追加两条样式表）。
  - `V17M-W09`（`b505a7063` / 合并 `806e83298` + `4321abfb4`）：`adapters/plugin_gateway/verticals/{learning_mcp_server,learning_workflow,storage}.py` 概念级真实引用绑定、分节 `partial_mastery`、连错切换提示示例与大纲变更重评。
  - `V17M-W10`（`817510993` / 合并 `fff18b61a`）：`deploy/hermes/plugins/mimi_tavern/{mode_policy,brainstorm_state,compiler,interaction,runtime,state}.py` 跨端模式策略一致性、假设隔离与探索分支收敛。
  - `V17M-W11`（`829626303` / 合并 `f0ed90d8b`）+ `V17M-I0`（`3bbd136f0`、`0575270cc`、`4078c0a61` 及配对布局兼容修复）：`tools/public_release/v17m_ci_audit.py`（兼容 `backend/.github/workflows/` 配对布局）、`tests/test_v17m_w11_release_ci.py`、`deploy/mimi_cli/payload.py`（696 源 / 703 分布闭合）与 `mac/Mimi.swift` `/migration` 路由及双仓配对校验。
- **非沙盒宿主机本地 CI 与实机验证（于 `b81e34ccb` 及未受该提交改动的 `4078c0a61` 对等基线观察）**：
  - `v17m_ci_audit.py`（`b81e34ccb`）：`local_ci:release` **`73 PASS`**、`local_ci:extract` **`13 PASS`**、`local_ci:engineering` **`231 PASS`**、`local_ci:smoke-fixture` **`PASS`（30 features, exit 0）**；`local_ci:installed-student` 为 **`NOT_RUN`**（`PLATFORM_LINUX_X64_REQUIRED` on `darwin-arm64`）。
  - `adapters/personal_migration/tests` **`6 PASS`**（含 `test_06` 重启耐久性）、`adapters/plugin_gateway/tests` **`57 PASS`**、`deploy/mimi_cli` V17M/V17P/extract/runtime 套件 **`25 PASS (skipped=4)`**。
  - 于未修改文件范畴内之 `4078c0a61` 已观察并承接：Root Release（`unset TMPDIR`）`test_public_release` **`48 PASS`** / `test_release_mac` **`4 PASS`** / `test_superagent` **`28 PASS`** / `test_release_export_closure` **`9 PASS`**；Node 前端（`mcp_lifecycle`、`i0`、`v17m_w05/w06/w07/w08/w10`）**`48 PASS`**；Bun 前端（`v17m_w*` + `ui01..ui03` + `gu_actions` + `gu_renderer` 选定组件）**`144 pass, 0 fail` across 22 files**；Hermes 插件（`mimi_orchestration` **`55 OK (skipped=1)`**、`mimi_capabilities` **`25 OK`**、`mimi_tavern` **`12 OK`**）；`mac/test_*.py` **`26 OK`** + `swiftc -typecheck mac/Mimi.swift` **`exit 0`**。
  - **真 Mac AppKit `WKWebView` + CLI 同态校验（`b81e34ccb`，`/Users/jeonchoi/Dev/v17m-runtime/accept/wkwebview/wkwebview_verify.json`）**：**`ok: true`**、`cli_parity_matched: true`、`assertions_ok: true`、`genuiValid: true`、`genuiDiagnostics: []`、`isOledBlack: true`（`#000000`）、`fitsViewport390: true`、`hasJsErr: false`、`hasOverflow: false`。
  - **既有限制单列**：`core/` 自 V17P/V17M 基线 `955ea292` 以来零改动；`core/tests` 1820 项于临时软链实测 1792 通过，补齐 `HERMES_SOURCE_ROOT` 与 `TMPDIR=/private/tmp` 后 23 项环境误差清零，仅余 5 项 V16/V17P/D18 既有基线失败（`test_config_keys` 4 项既有环境键 + `test_student_deadline_wiring` `source_coverage_incomplete`）；`superagent.py check` 中 `MCP meetings` 在 Darwin 报既有字体行高几何差（`34` vs `23.25+/-2`）。
- **Terra Fast（`gpt-6.1-terra` / `priority`）三席独立只读验收**：
  - `V17M-FINAL-T01-R2`（`b81e34ccb`，A01/A02/A03/A08）：复验确认首轮所报 `A08` 重启持久化缺陷已由 `test_06` 与原子 `0600` JSON 落地关闭，**`PRODUCT_DEFECT: 0`**；整体因 Codex 沙盒 `EPERM` 阻断 `test_03`/HTTP 套接字及 `P11`/`P17`/缺席 `oar`/`gemini` 诚实记为 **`UNVERIFIED`**。
  - `V17M-FINAL-T02`（`4078c0a61`，A04/A05/A09）：**`PRODUCT_DEFECT: 0`**（Bun `119/119`、Node `47/47`、`swiftc exit 0`；套接字/真模型流/TCC 外部项记 **`UNVERIFIED`**）。
  - `V17M-FINAL-T03`（`4078c0a61`，A06/A07/A10）：**`PRODUCT_DEFECT: 0`**（Tavern+W09 `19/20`、Bun `23/23`；`P17` 付费模型、`P19`/Linux `installed-student`、沙盒内 `swiftc` 与远端实仓回读前状态记 **`UNVERIFIED`**）。
- **严格分层判定**：
  - **`CODE_INTEGRATED`**：**`PASS`**（11/11 + `V17M-I0` 全量集成、`A08` 修复并经主机全套与 `WKWebView`/CLI 复验，`b81e34ccbac4633458045aafe913abfbe29fbadb`）
  - **`RC_ACCEPTED`**：**`UNVERIFIED`**（`EXTERNAL_UNAVAILABLE`：`P11` 真实第三方 OAuth、`P17` 付费模型实测密钥、`P19` Linux X64 宿主与 `installed-student`、宿主机未装 `oar`/`gemini`/`ffmpeg`/`ffprobe`、远端 GitHub Actions 账户额度限制；且不含未经实测之生产宣称）
  - **`PRODUCTION_ACCEPTED`**：**`NOT_RUN`**
- **回滚命令（不绕过保护、不改历史基线）**：
  - `git -C /Users/jeonchoi/Dev/v17m-worktrees/rc checkout -B integration/vnext17-personal-migration c802ff9946174f18585beb332753dd427acfea58`

## 2026-11-27 VNext17 · V17P 插件生态收敛（Plugin Ecosystem Convergence）检查点

- **施工指引与集成分支**：依据 `docs/plans/2026-11-26-vnext17-plugin-ecosystem/{START,CONTROL,ARCHITECTURE,PLUGIN_CONTRACT,MIGRATION_MATRIX,UPSTREAM_REUSE,WORK_PACKAGES,TEST_MATRIX,ACCEPTANCE,ROLLBACK}.md`（固定文档提交 `9a0ec5d70e93da2c4b9eaf28a0925317eb3f61e9`），基于 V17 运行控制已核验基线 `955ea2927581d173caf9db65e4deb5375b200bf4`（`integration/vnext17-runtime-interaction`，`8c7d2abe2` 后继）建立集成分支 `integration/vnext17-plugin-ecosystem`，沿用单一权威账本 `.build/gb4-t429u-control-20261122-0050HKT/state.sqlite3`（`rev=882`，`epoch=3`，`principal=c0:neon:vnext15-9b829bf9-e3`，`active_claims=0`；`main`、`integration/vnext16-product-experience` 与 `Mimi-Superagent` 均未改动，未建 Tag/Release，未 force-push）。
- **直接复用的审计上游**：`deepseek-ai/deepseek-harness@4b399c39a6d1479cd84ca591b4d7c88e24d38a96`（`0.2.3-alpha.2`，MIT）；保留秘秘作为 0 级唯一用户入口及 Core 权限/持久状态/调度的单一权威（零第二 SQLite 数据库，仅保存 `<root>/plugins/state.json` 运行状态索引；零第二 Agent Runtime / 调度器 / 凭证总账）。
- **冻结代码候选 SHA**：`c802ff9946174f18585beb332753dd427acfea58`（12/12 工作包 + `V17P-I0` 共享接线 + `W06/W09` UI/HTTP 对齐修复全部集成）：
  - **12 席工作包提交与 `--no-ff` 合并提交**（9 席 Gemini 4 Neon High + 3 席 Gemini 4 Carbon High，均经 write-set 与包级实测后并入）：
    - `V17P-W01` DSH 依赖闭包、MIT 许可证审计与样例钉扎（`9848d7726` / 合并 `df49b7e1d`）：验证 `4b399c39` 上游钉扎及 pinned 示例包。
    - `V17P-W08` 社区市场发现与兼容性评估叶子（`bc1ce8304` / 合并 `bb5db9314`）：提取 MIT `dsh-plugin-market-index` 与 `adapters/plugin_gateway/market_client.py`。
    - `V17P-W02` 冻结 `v17p-plugin-contract/1` 双语契约（`3e7c0feef` / 合并 `de8b5c24c`）：`adapters/plugin_gateway/contracts/` 与 `runtime/plugin-host/contracts/` 双端 schema 与 `<root>/plugins/state.json` 布局对齐（含逐字节同构 `fixtures.json`）。
    - `V17P-W05-R2` 规范化 MCP Manager（`76a5bc077` / 合并 `0544fbfd8`）：`adapters/plugin_gateway/mcp/` 支持 stdio、Streamable HTTP SSE（`Mcp-Session-Id` + `DELETE`）、`a-b`/`a_b` 命名防碰撞与预传输阻断（Core `CAPABILITIES`/`NAMED_TOOLS` 及 `native_mcp_authority` 零修改）。
    - `V17P-W07-R2` 宿主授权、凭证代理、撤权栅栏与 OS 隔离（`36fa3cb63` / 合并 `3f65671b1`）：`adapters/plugin_gateway/security/` 实现 HostAuthority 动态授权、ABA 代次隔离、PKCE CredentialBroker、RevocationFence + `UNKNOWN` 协调及 macOS `/usr/bin/sandbox-exec` Seatbelt 强隔离（不可用时 fail-closed）。
    - `V17P-W04-R2` 预编译独立 DSH Cordis Worker（`82c5b9f6d` / 合并 `2b88f8fec`）：`runtime/plugin-host/{vendor/dsh-cordis,cordis-host}/` 在 Seatbelt 与 `0600` UDS `v17p-ipc/1` 下真实加载运行 `dsh-test-autofix@0.1.3` 并经受 `SIGKILL` 崩溃隔离。
    - `V17P-W03-R2` 分阶段安全安装器与原子回滚（`6d88e9b70` / 合并 `3ef728701`）：`runtime/plugin-host/installer/` 支持 `.tgz`/git/dir/HTTP 校验、路径穿越/软链/浮动引用拒绝、`--ignore-scripts` 与 OS 沙盒脚本审批、原子指针切换、失败回滚与冷重启自愈。
    - `V17P-W11-R2` 垂直领域与跨宿主任务（`38bc74a0c` / 合并 `cce510c86`）：`adapters/plugin_gateway/verticals/` 实现 `blueprint_mcp_server.py`（双固定本地 Git 仓断点续跑且 stage1 不重跑）、`learning_mcp_server.py`（来源绑定且阅读不等于掌握 + 可插拔 HTTP tutor）与 `cross_host_runner.py`（stdio MCP + Cordis 跨宿主移交与撤权）。
    - `V17P-W09-R2` 既有 Capability Center 内嵌插件管理叶子（`97f264e29` / 合并 `b728a71ca`）：`frontend/web/features/plugins/` 与 `shared/capabilities/plugin-catalog.js` 零急切网络启动，保留既有 CN/Global 连接器。
    - `V17P-W06-R2` Unified Plugin Gateway + HTTP/CLI 双界面（`6c67f3ce9` / 合并 `42716f28d`）：`adapters/plugin_gateway/{gateway,inventory,ipc_bridge,projection,store_adapter,cli_surface}.py` 与 `frontend/server/features/plugins/feature.py`。
    - `V17P-W10-R2` 插件活动流与约束化 MCP Apps 桥（`93a742518` / 合并 `af043ecaf`）：`frontend/web/features/plugin_apps/` 与 `shared/genui/artifacts/mcp-apps-bridge.js`（`sandbox="allow-scripts"`，禁用 `allow-same-origin`）。
    - `V17P-W12-R2` 依赖锁文件、许可证声明、SBOM、兼容矩阵与洁净打包（`897a27d04` / 合并 `aa5948a00`）：`runtime/plugin-host/{package-lock.json,THIRD_PARTY_NOTICES.md,packaging/{sbom.cdx.json,COMPATIBILITY_MATRIX.json}}` 与 `deploy/mimi_cli/tests/test_v17p_w12_packaging.py`。
  - **C0 共享接线与跨接缝修复**：`96a486029`（`frontend/index.html` 仅于 `<head>` 添加样式引用以保持 `reviewed_body_sha256` 完整、`capability-center.js`、`main.js`、`app.py`、`ui26_host.py`、`mimi_product_runtime.py`、`__main__.py` `plugins` CLI 子命令、`mimi_capabilities/policy.py`、`mac/Mimi.swift`、`payload.py`、`test_public_extract.py`）、`86914e5f1`（同步 W12 分发清单至 `payload.py` 686 项文件与 `test_public_extract.py`）与 `c802ff994`（对齐 `frontend/server/features/plugins/feature.py` 与 `frontend/web/features/plugins/feature.js` 的 `index_url`/`query`/`tool_name`/`credential_ref`/`grant_approved` 负载）。
- **制品哈希与支持范围摘要**：
  - `runtime/plugin-host/package-lock.json`：`sha256:d4e3e5126c7bdadd3cc22a38574831bad6b4618cb13823531adb7485ef9318f1`
  - `runtime/plugin-host/packaging/sbom.cdx.json`：`sha256:90b94d244753eb6063d1d1561e8066717899b6e8e3e8415a926957741e0d302b`
  - `runtime/plugin-host/THIRD_PARTY_NOTICES.md`：`sha256:c6af9fa8fd9d87c5a649d27a8913d1d0ed15b1b757fb30c250d38ebbb6f49de5`
  - `runtime/plugin-host/packaging/COMPATIBILITY_MATRIX.json`：`sha256:f42d100be31bf7ec6db630f55a408cf146ccdac34efb34f9ee9be8c9a36824db`
  - 已验证支持的插件运行时：`standard_mcp`（stdio / Streamable HTTP SSE + MCP Apps 隔离视图）、`tested_native_cordis`（`dsh-test-autofix@0.1.3` 于 macOS Seatbelt）、`hermes-native`、`external-agent`、`declarative_bundle`；未验证平台（如服务端 Linux洁净构建与未经实测的第三方闭源扩展）不明示支持。
- **非沙盒宿主机全量实测结果（全部于冻结 `c802ff9946174f18585beb332753dd427acfea58` 观察，回执 `ev:v17p-host-final-c802ff99`，总计 `21/21` 套件通过）**：
  - Node `runtime/plugin-host/tests/test_w*.mjs`：全部通过（`exit 0`）。
  - Bun 前端 suites：`bun_v17p_plugin_suites` **`78 pass, 0 fail`**、`bun_ui_v16_v17_suites` **`272 pass, 0 fail`**、`bun_gu_renderer` **`58 pass, 0 fail`**。
  - Node 前端 suites：`v17p_w09`/`v17p_w10`/`v17_w*` feature `.mjs`、`tests/integration/i0/import.test.mjs`、`bootstrap-role.test.mjs` 全部 **`exit 0`**。
  - Python & Swift 全量：`adapters/plugin_gateway/tests` **`46 tests OK`**；`py_mimi_cli_and_v17` **`90 tests OK (skipped=5)`**；`test_mimi_context_features.py` **`3 tests OK`**；`test_native_mcp_authority.py` **`3 tests OK`**；`core/tests/test_mcp_{server,timeouts}.py` **`34 tests OK`**；Hermes 插件（`mimi_capabilities` **`24 OK`**、`mimi_orchestration` **`46 OK (skipped=1)`**、`mimi_search_strategy` **`9 OK`**）；`adapters/search_evidence/tests` **`200 OK`**；`mac/test_*.py` **`26 OK`** + `swiftc -typecheck mac/Mimi.swift` **`exit 0`**；`tests/test_*release*.py`（洁净 `PYTHONPATH`）**`61 OK`**；无插件洁净 CLI 启动 `plugins status` **`exit 0`**（`plugins: []`）。
  - **真 Mac AppKit `WKWebView` + CLI 同态校验**（`/Users/jeonchoi/Dev/v17p-runtime/accept/final-wkwebview/wkwebview_verify.json` 于 `c802ff994`）：**`ok: true`**、`cli_parity_matched: true`、`assertions_ok: true`、`hasJsErr: false`、`hasOverflow: false`、`hasPresetClip: false`；验证 discover -> inspect -> plan -> apply (`installed_disabled`) -> grant -> enable -> probe -> invoke -> Capability Center 桌面/390px 移动布局 -> OLED 黑底 `sandbox="allow-scripts"` MCP Apps `ui/initialize`/`ui/action`/`ui/tool_result` + 恶意沙盒 `403` -> CLI `status` 代次与包状态精确匹配 -> revoke (`403` 拒调) -> disable -> remove。
- **Terra Fast（`gpt-6.1-terra` / `service_tier="priority"`）三席只读独立验收（冻结 SHA `c802ff9946174f18585beb332753dd427acfea58`）**：
  - `V17P-FINAL-T01`（P03–P05, P12–P18, P20；回执 `ev:v17p-t01-final-c802ff99`）：**零 `PRODUCT_DEFECT`**，独立通过 `P05`/`P13`/`P14`/`P16`（Bun 78/78、Node 前端 19/19、i0 2/2）；Codex 沙盒回环 socket `EPERM` 与 `sandbox-exec` 限制记为 `ENV_BLOCKER`，`P17` 付费模型 API key 记为 `EXTERNAL_UNAVAILABLE`，整体 `UNVERIFIED`。
  - `V17P-FINAL-T02`（P02, P06–P11, P14, P18, P20；回执 `ev:v17p-t02-final-c802ff99`）：**零 `PRODUCT_DEFECT`**，独立通过 `P02`（JS/Python 冻结契约与 Swift 类型检查）；Codex 沙盒对嵌套 Seatbelt 与 loopback/UDS socket `EPERM` 记为 `ENV_BLOCKER`，`P11` 真实第三方 OAuth 账户记为 `EXTERNAL_UNAVAILABLE`，整体 `UNVERIFIED`。
  - `V17P-FINAL-T03`（P01, P03–P05, P19, P20；回执 `ev:v17p-t03-final-c802ff99`）：**零 `PRODUCT_DEFECT`**，独立通过 `P01`/`P05` 与 `tests/test_*release*.py` `61/61`；沙盒 `EPERM` 记为 `ENV_BLOCKER`，`P19` Linux 服务端构建记为 `NOT_RUN`（macOS 宿主无 Linux/Docker），整体 `UNVERIFIED`。
- **P01–P20 诚实收敛与严格分层判定**：
  - `P01, P02, P05, P13, P14, P16`：Terra 独立通过 + 宿主机全套通过。
  - `P03, P04, P06, P07, P08, P09, P10, P12, P15, P18, P20`：非沙盒宿主机与真 `WKWebView`/CLI 回执（`ev:v17p-host-final-c802ff99`）全数通过，Terra 零产品缺陷（部分受 Codex 只读沙盒 `ENV_BLOCKER` 或完整并行前置门禁范围影响记为 `UNVERIFIED`）。
  - `P11`（真实第三方 OAuth 实测账户）、`P17`（真实付费模型 API Key）、`P19`（Linux 服务端洁净产物构建）：诚实保留 `UNVERIFIED` / `NOT_RUN`（`/Users/jeonchoi/Dev/v17p-runtime/accept/external_gates_probe.json` 核查：`EXTERNAL_UNAVAILABLE` / `ENV_BLOCKER`，未伪造通过）。
  - **`CODE_INTEGRATED`**：**`PASS`**（12/12 + `V17P-I0` 全量收敛，`c802ff9946174f18585beb332753dd427acfea58`）
  - **`RC_ACCEPTED`**：**`UNVERIFIED`**（需补足外部 `P11` OAuth 测试账号、`P17` 付费模型密钥、`P19` Linux 构建实机及非沙盒 T 席完整执行，外加既有 V16/V17 外部未决项）
  - **`PRODUCTION_ACCEPTED`**：**`NOT_RUN`**
- **回滚命令（不触碰 `main` 或 `integration/vnext16-product-experience`）**：
  - `git -C /Users/jeonchoi/Dev/v17p-worktrees/rc checkout -B integration/vnext17-plugin-ecosystem 955ea2927581d173caf9db65e4deb5375b200bf4`

## 2026-11-26 VNext17 · 运行控制、交互真值与桌面/环境闭环检查点

- **施工指引与集成分支**：依据 `docs/plans/2026-11-26-vnext17/{START,CONTROL,WORK_PACKAGES,ACCEPTANCE}.md`（固定提交 `a282a36d2596b5051a4b518abea73f0311d520be`）与冻结接缝契约 `/Users/jeonchoi/Dev/vnext17-runtime/driver/seams/SEAM-V17.md`，基于基线 `BASE_SHA=8c7d2abe27e414fb30df6d8884fcbb5c926e4ebc`（`integration/vnext16-product-experience`）建立并推进集成分支 `integration/vnext17-runtime-interaction`，沿用单一权威账本 `.build/gb4-t429u-control-20261122-0050HKT/state.sqlite3`（`epoch=3`，`principal=c0:neon:vnext15-9b829bf9-e3`；`main`、`integration/vnext16-product-experience` 与 `Mimi-Superagent` 均未改动，未建 Tag/Release，未 force-push）。
- **代码收敛候选 SHA**：`2cddb5dc7ef75264b00c4aad83e6acd792a51692`（12/12 工作包全部集成并完成 `V17-I0` C0 共享接线与跨接缝修复）：
  - **12 席并行工作包提交与合并提交**（8 席 Gemini 4 Neon High + 4 席 Gemini 4 Carbon High，均经 write-set 校验与测试验证后 `--no-ff` 合并）：
    - `V17-W01` 运行控制权威与队列 API（`8421c3805` / 合并 `ce9b09b54`）：新增 `deploy/mimi_cli/mimi_run_control.py`，扩展 `frontend/server/features/target_role/feature.py` 与 `deploy/mimi_cli/native_turn_entry.py` 复用 Hermes `/v1/runs/{rid}/{stop,steer,events}` 与会话队列。
    - `V17-W02` 输入区停止/队列/打断与草稿保护（`4875a821e` / 合并 `3258ba549`）：新增 `composer-control.js` 与 `chat/queue.js`，分离 `[data-act="chat:stop"]` 与 `U10` `[data-act="stop-rec"]`，升级 `chat/send.js`、`target_role/feature.js` 与 `drafts.js`。
    - `V17-W03` 会话流断线续传、身份去重与 P1 消息树（`59323d37f` / 合并 `ca048c84b`）：升级 `chat/{session,stream,mimi-ui-events}.js` 与 `deploy/hermes/ui26_message_identity.py`，新增 `chat/message-tree.js`。
    - `V17-W04` 活动与思考摘要真值、timer 冻结（`bc195986c` / 合并 `eb5f6b168`）：扩展 `chat/activity-projector.js`（9 类事件矩阵）、`shared/activity/{index,sanitize}.js` 与 `target_role/activity-panel.js`，仅展示可见摘要并阻断隐藏思维链与残余 spinner。
    - `V17-W05` 附件生命周期与研究/媒体引用恢复（`97509e299` / 合并 `fbc9feacc`）：升级 `attachments/feature.{js,py}` 与 `genui/{media,research}/`（MIME 规范化、AbortSignal、重名消歧、4xx/404 失败回读、`presentation_key` 作用域绑定）。
    - `V17-W06` 产物 SHA-256 一致性、GenUI 幂等与 MCP Apps 边界（`5a082d865` / 合并 `47fa3bfbc`）：升级 `workshop/artifacts.js`、`genui/artifacts/`、`genui/renderer.js`、`genui-state.js`、`gu_actions/`、`genui/templates/index.js`、`mimi_workshop_delivery.py`，新增 `mcp-apps-adapter.js`。
    - `V17-W07` 原生桌面 GUI 运行时与插件（`756876521` / 合并 `4b5dd2a45`）：新增 `deploy/mimi_cli/native_gui_runtime.py` 与 `deploy/hermes/plugins/mimi_desktop_gui/{__init__.py,plugin.yaml}`，与 Shell/Files/Browser 同级原生暴露（零 HCU/Peekaboo 依赖）。
    - `V17-W08` Cua Driver 0.62.1 隔离交付与权限诊断（`b9825a4b5` / 合并 `c659f9478`）：新增 `deploy/mimi_cli/cua_driver_bundle.py`，固定 MIT `trycua/cua` `cua-driver-rs-v0.62.1` SHA-256 与 Apple 签名校验，只读诊断 macOS Accessibility/Screen Recording，禁遥测且不越权绕过 TCC。
    - `V17-W09` EgoLite 浏览器生命周期与双向接管（`8786424dc` / 合并 `8fd453d40`）：升级 `adapters/browser_runtime/{engine,host,profiles,takeover}.py`、`native_browser_bridge.py` 与前端接管面板，强绑定 `environment_id`。
    - `V17-W10` Seam-4 统一环境注册与 VM 隔离（`ab16ac7e6` / 合并 `a45e87f2d`）：新增 `deploy/mimi_cli/{mimi_environment,mimi_vm_runtime}.py`，严格区分 `host`/`vm`/`sandbox`，严禁静默降级至宿主且 Linux VM 显式拒绝 GUI。
    - `V17-W11` 可折叠运行控制台与队列Hold持久化（`4cf3bcc87` / 合并 `c0c83486d`）：新增 `deploy/hermes/plugins/mimi_orchestration/console_projection.py`，升级 `workshop/{monitor,tasks,workers}.js`、`mimi_tasks/` 与 `workshop_hold_stop`，默认折叠且仅消费真实回执。
    - `V17-W12` L7 不打断切换、CLI 对齐与最小 Node 接缝（`c0f945c0d` / 合并 `36e1fbba8`）：新增 `deploy/mimi_cli/mimi_node_seam.py`，扩展 `chat_cli.py`/`backend_ops.py`/`console.py`，修复 `preferences`/`connections`/`mimi_profiles`/`mimi_memory`/`overview.js` 运行中保护。
  - **C0 独家共享接线与集成修复**：`69205a8c9`（`frontend/index.html`、`base.css`、`import-manifest.json`、`action-map.{js,json}`、`feature-lifecycle.json` + 重建 `feature-registry.generated.js`、`profile_transport.py` `/v1/runs/{rid}/{stop,steer,events}`、`mimi_context_features.py`、`mimi_product_runtime.py`、`payload.py`、`test_public_extract.py`、`tests/test_release_export_closure.py`、`mac/Mimi.swift`）与 `2cddb5dc7`（修复 `connections/feature.js` 与 `preferences/feature.js` 在 `panelSub` 返回非字符串模拟对象时与 V16 测试夹具 `W02-5` 的兼容性）。
  - **账本状态**：权威账本 `rev=701`，`V17-W01`–`V17-W12` 全部 `INTEGRATION_READY`，`active_claims=0`，`V17-I0` 按既有约束保持 `PLANNED` 未伪造 worker claim。
- **非沙盒宿主机实测结果（全部于 `2cddb5dc7ef75264b00c4aad83e6acd792a51692` 实测观察）**：
  - 前端 `bun test`（50 个文件，含 `v17_w02`..`v17_w12`、`ui01`..`ui03`、`v16_*`、`gu_renderer`、`gu_actions`、`attachments`、`chat_feedback`、`target_role`、`w09`、`genui_d`）：**`321 pass, 0 fail`**。
  - 前端 `node --test`（`tests/integration/i0`、`target_role`、`v17_w01..w12`、`v16_w02`、`v16_w09`）：**`100 pass, 0 fail`**（注：`frontend/tests/import_scope.test.mjs` 在基线 `8c7d2abe2` 已存在预置失败与挂起，非本次回归）。
  - Python 与 Swift 全量回归：
    - `test_v17_*.py` + `v17_*/test_*.py`：**`71 tests OK`**
    - 既有核心/桥接/终端沙盒回归（`test_mimi_context_features`, `test_mimi_kernel_heartbeat`, `test_mimi_product_runtime`, `test_ui26_profile_transport`, `test_public_extract`, `test_native_browser_bridge`, `test_standalone_cli`, `test_backend_console`, `test_browser_takeover`, `terminal-sandbox`）：**`112 tests OK (skipped=9)`**；`test_backend_ops.py`（`TMPDIR=/private/tmp`）：**`10 tests OK`**；`test_v17_w08_cua_install.py`：**`7 tests OK`**
    - `adapters/search_evidence/tests` (`-t .`)：**`200 tests OK`**；`mimi_orchestration/tests`：**`46 tests OK (skipped=1)`**；`mimi_search_strategy/tests`：**`9 tests OK`**；`privacy_gateway/tests/test_gateway.py`：**`5 tests OK`**（另 2 个测试依赖可选未安装包 `presidio_analyzer`）
    - `mac/test_*.py`：**`26 tests OK`**；`tests/test_*release*.py`：**`61 tests OK`**；`swiftc -typecheck mac/Mimi.swift`：**`exit 0`**
  - **真 Mac AppKit `WKWebView` 实测**（`/Users/jeonchoi/Dev/vnext17-runtime/accept/final-wkwebview/wkwebview_verify.json` 于 `2cddb5dc7`）：**`ok: true`**，`hasJsErr: false`，`hasOverflow: false`，`hasPresetClip: false`；6 组视图（含 `v17-controls-console-dark-1280` 与 `chat-mixed-light-390`）验证 `[data-act="chat:stop"]` 与 `[data-act="stop-rec"]` 严格分离、运行态显隐、排队托盘、Runtime Console 折叠->展开、`spinners=0`、Lightbox 开关与暗黑 OLED 纯黑背景。
  - **隔离运行时探针**（`/Users/jeonchoi/Dev/vnext17-runtime/accept/final-runtime-probes/runtime_probes.json` 于 `2cddb5dc7`）：**`exit 0`**（临时隔离安装/签名校验 `YCK386LBJ7`/契约/`doctor`/洁净卸载 `cua-driver 0.62.1`，本机 `/Applications/ego lite.app` `0.6.3.17` 发现，双环境 `SilentHostFallbackError` + `CapabilityUnsupportedError` 阻断，及 CLI `--attach-run`/`--environment-id` 参数对齐）。
- **Terra Fast（`gpt-6.1-terra` / `service_tier="priority"`）最终双席只读独立验收（`2cddb5dc7`）**：
  - 两席均按要求于同构候选 `2cddb5dc7ef75264b00c4aad83e6acd792a51692` 上完成并记录至权威账本（`rev=700..701`），**零 `PRODUCT_DEFECT`**，总体按诚实口径记为 **`UNVERIFIED`**：
    - `V17-FINAL-T01`（交互/UI 矩阵 A01–A09, A15, A17）：回执 `ev:v17-t01-final-2cddb5dc`（`/Users/jeonchoi/Dev/vnext17-runtime/accept/final-t01/{REPORT.md,receipt.json}`；Bun 290 与 release 61 通过，本地回环 socket 测试受 Codex `workspace-write` 沙盒 `EPERM` 阻断并归类 `ENV_BLOCKER`，非沙盒宿主机已全数复跑通过）。
    - `V17-FINAL-T02`（桌面/环境/CLI/Codex CU 矩阵 A10–A17）：回执 `ev:v17-t02-final-2cddb5dc`（`/Users/jeonchoi/Dev/vnext17-runtime/accept/final-t02/{REPORT.md,receipt.json}`；Mac 26 与前端测试通过，socket/sandbox/TCC 项诚实记为 `ENV_BLOCKER` 或 `EXTERNAL_UNAVAILABLE`）。
- **A01–A17 验收与严格分层**：
  - `CODE_INTEGRATED`：**12/12 + C0 完成**（全部并入 `integration/vnext17-runtime-interaction`，`active_claims=0`）。
  - `RC_ACCEPTED`：**`UNVERIFIED`**；`PRODUCTION_ACCEPTED`：**`NOT_RUN`**（未触发任何发布或生产部署）。
  - 诚实未关闭外部/宿主前提（`UNVERIFIED` / `NOT_RUN`）：macOS Accessibility 与 Screen Recording TCC 未向匿名测试宿主授权（实测 `false`，未绕过系统 TCC）；未配置 `DEEPSEEK_API_KEY`、`PARALLEL_API_KEY`、`SEARXNG_BASE_URL` 与 `@botiverse/oar`；缺少真实第三方 OAuth / MCP UI 服务、真实 GUI VM（`tart`/`lume` 未装）、Windows/Linux 宿主实机与跨机物理节点；故付费模型真流端到端与 Codex Computer Use 同条件配对样本均保持 `NOT_RUN`。
- **回滚命令（不触碰 `main`）**：
  - `git -C /Users/jeonchoi/Dev/vnext17-worktrees/rc checkout -B integration/vnext17-runtime-interaction 8c7d2abe27e414fb30df6d8884fcbb5c926e4ebc`（远端如需回退须单独授权，禁止未经授权 force-push）。

## 2026-11-25 VNext16 · 产品体验与前端收敛检查点

- **施工指引与集成分支**：依据 `docs/plans/2026-11-25-vnext16/{CONTROL,WORK_PACKAGES,ACCEPTANCE}.md`（固定提交 `209aedec80aa4165ba2c0cd3007762a1ad5b0de6`），基于基线 `BASE_SHA=3e845b56381ee7a17baf6d135d1857dfc38ead0c`（`main` `8225a7274` 与 `integration/vnext15-rc-20261124` `7aa99383d` 合流）建立并推进集成分支 `integration/vnext16-product-experience`，沿用单一权威账本 `.build/gb4-t429u-control-20261122-0050HKT/state.sqlite3`（`epoch=3`，`principal=c0:neon:vnext15-9b829bf9-e3`；`main`、`Mimi-Superagent`、`feat/mimi-ui-video-rebuild` 与 `integration/vnext15-rc-20261124` 均未改动，未建 Tag/Release，未 force-push）。
- **代码收敛候选 SHA**：`5f212cdf74e8cc5b56973ffb14a63366e6484fe4`（11/11 工作包全部集成并完成 C0 共享接线与跨接缝修复）：
  - **11 席并行工作包提交与合并提交**：
    - `V16-W01` 前端视觉收敛（`70ff2f98b` / 合并 `3f49bc17d`）：收敛 `feat/mimi-ui-video-rebuild` (`ed51f25`) Liquid Glass + OLED `#000000` 深色体系至 VNext15-UI 功能壳（`mimi-rebuild.css`）。
    - `V16-W02` 运行时接线修复与诚实回读（`3f88403f4` / 合并 `79944f926`）：修复实时接线、`hosted_balance` 可选诚实回读、非夹具检索剔除示例角色等。
    - `V16-W03` 搜索策略 v1.1（`9f1ce64ea` / 合并 `e4faa09d0`）：升级 `deploy/hermes/plugins/mimi_search_strategy/policy.md`（8,532 bytes / 3,276 chars <= 9000），单一真相源覆盖文本/视觉/混合策略与引用纪律。
    - `V16-W04` 多源图片发现（`12c6dcdae` / 合并 `9dea17a85`）：新增 SearXNG 图片发现端口与页面正文 `<img>`/`srcset` 提取器。
    - `V16-W05` 相关性、去重与视觉多样性（`29371fe12` / 合并 `e2a5ad528`）：RRF 融合、CJK/别名实体对齐、`byte_sha256` 精确去重与 64-bit pHash 聚类分层及多角度/品类边界。
    - `V16-W06` 作用域引用绑定与 Hermes 媒体取证投影（`e7a6ae123` / 合并 `880745ae3`；首轮 Codex `gpt-6.2-sol` 停滞后改派 `gemini-4-neon-high` 一次闭环）：宿主签发 `src:|img:|evd:<12hex>`、`mimi_media_evidence` 插件（`image_search`/`resolve_media_ref`）、写入并恢复原生 `messages.display_metadata['mimi_media_evidence_v1']`（零第二 SQLite，零 Core Schema 改写）。
    - `V16-W07` 混合 Markdown / GenUI 增量流式渲染（`9852182c5` / 合并 `65f6e822b`）：安全 vanilla-JS `markdown.js`、`mimi-ui/1` 交错渲染与可注入叶子路由，增量 DOM 键戳不重绘已完成消息。
    - `V16-W08` 原生媒体 UI 叶子（`e5338f977` / 合并 `82fc23e21`）：文章内嵌/图文列表/网格+轮播画廊、固定宽高比占位、`thumb` 优先、`onerror` 保出处诚实降级与无网/XSS 约束。
    - `V16-W09` 对话产物、GitHub 卡片与静态小应用沙箱（`83460e01e` / 合并 `503ac9466`）：`Artifact` / `GithubCard` / `App` 叶子组件、`sandbox="allow-scripts"` 与原件预览/下载/继续处理。
    - `V16-W10` 原生高频工具结构化模板（`8b910b697` / 合并 `01e66aa5e`）：`ToolCard` 多模板结构化展示日历/收件箱/任务/财务/GitHub/概览与未知工具安全文本回退。
    - `V16-W11` 研究交互叶子（`f32d01a06` / 合并 `2b16cfe40`）：`[cite:]` 行内角标、可展开 Sources 面板（区分结论引用与过程候选，绝不捏造摘要/日期/图标）、图片查看器（`mimi:media-open`/键盘/滑动/Escape）与 scoped `mimi:evidence-followup`。
  - **C0 独家共享接线与跨接缝修复**：`ad59cd56b`（`index.html`、`vnext15.css`、U26 25 标签 `catalog.js` + 生成目录、`main.js`、`action-map.js`、`capability-center.js`、`mimi-ui-events.js`、`session.js`、`prototype.js`、`routines_guard`、`quota.js`、`mimi_context_features.py`、`mimi_product_runtime.py`、`tools/public_release/frontend_rules.py`）与 `5f212cdf7`（修复 `renderer.js` `leafCtxOf` 与 `media/index.js` `safeResolve` 未传递活跃消息作用域导致 `store.bindRefs` 在媒体组件内无法解析的接缝问题）。
  - **账本状态**：权威账本 `rev=556`，`V16-W01`–`V16-W11` 全部 `INTEGRATION_READY`，`active_claims=0`，`V16-I0` 维持 `PLANNED` 未伪造 worker claim。
- **非沙盒宿主机实测结果（全部于 `5f212cdf74e8cc5b56973ffb14a63366e6484fe4` 实测观察）**：
  - 前端定向 `bun test`（17 个文件：`v16_w01`、`v16_w02`、`v16_w07`..`v16_w11`、`ui01`..`ui03`、`w09`、`gu_injection/test_export.mjs`、`gu_renderer/gb4-*`、`gu_renderer/renderer.test.mjs`）：**`132 pass, 0 fail`**。
  - 前端 `node --test`（`tests/integration/i0/*.test.mjs` + `tests/features/v16_w02/*.test.mjs`）：**`25 pass, 0 fail`**。
  - Python 搜索与策略：`adapters/search_evidence/tests` `-t .` **`200 tests OK`**；`deploy/hermes/plugins/mimi_search_strategy/tests` **`9 tests OK`**；`deploy/hermes` 媒体/记忆取证 **`5 tests OK (1 skipped)`**。
  - Hermes / CLI 与 Mac / 发布 / 隐私：`deploy.mimi_cli.tests`（`test_mimi_context_features`, `test_mimi_kernel_heartbeat`, `test_mimi_product_runtime`, `test_ui26_profile_transport`, `test_public_extract`）**`29 tests OK (4 skipped)`**；`mac/test_*.py` **`23 OK`**；`swiftc -typecheck mac/Mimi.swift` **`exit 0`**；`tests/test_*release*.py` **`61 OK`**；`deploy/hermes/privacy_gateway/tests` **`18 OK`**。
  - 跨接缝合成端到端探针（`/Users/jeonchoi/Dev/vnext16-runtime/accept/final-a03/cross_seam_probe.py` -> `cross_seam_probe.json`）：**`ok: true`**（Python S2 插件 + 排序去重 + `mimi-ui/1` + `display_metadata` -> JS `ChatSession.restore` 恢复 6 条绑定、Gallery 渲染 2 张合法图片、拒绝伪造与跨会话引用 `cross_session_blocked: true`）。
- **真 Mac AppKit `WKWebView` 实测（受控本地回环 `127.0.0.1:18268` 于 `5f212cdf7`）**：
  - 复现命令：`/Users/jeonchoi/Dev/vnext15-runtime/venv-py312/bin/python /Users/jeonchoi/Dev/vnext16-runtime/accept/final-wkwebview/run_wkwebview_verify.py`
  - 产物与指标：`/Users/jeonchoi/Dev/vnext16-runtime/accept/final-wkwebview/wkwebview_verify.json`（`ok: true`，`hasJsErr: false`，`hasSnapErr: false`，`hasOverflow: false`，`hasPresetClip: false`；`cap-dark-390` 与 `chat-mixed-dark-1280` 实测 `bodyBackground="rgb(0, 0, 0)"`；`firstTextMs=1`、`spinners=0`、`mediaImgLoaded=2/2`、Markdown/GithubCard/ArtifactCard/ToolCard/SourcesPanel 与 Lightbox open/close 均为 `true`），截图位于 `/Users/jeonchoi/Dev/vnext16-runtime/accept/final-wkwebview/screenshots/`。
- **Terra Fast（`gpt-6.1-terra` / `service_tier="priority"`）最终三席只读独立验收（`5f212cdf7`）**：
  - 全部三席均已完成并记录至权威账本（`rev=554..556`），**零 `PRODUCT_DEFECT`**，总体按诚实口径记为 **`UNVERIFIED`**：
    - `V16-FINAL-A01`（`V16-02`/`V16-12`）：回执 `ev:v16-a01-final-5f212cdf`（`/Users/jeonchoi/Dev/vnext16-runtime/accept/final-a01/{REPORT.md,receipt.json}`）。
    - `V16-FINAL-A02`（`V16-01`/`V16-05`/`V16-06`/`V16-09`/`V16-10`）：回执 `ev:v16-a02-final-5f212cdf`（`/Users/jeonchoi/Dev/vnext16-runtime/accept/final-a02/{REPORT.md,receipt.json}`）。
    - `V16-FINAL-A03`（`V16-03`/`V16-04`/`V16-07`/`V16-08`/`V16-11`）：回执 `ev:v16-a03-final-5f212cdf`（`/Users/jeonchoi/Dev/vnext16-runtime/accept/final-a03/{REPORT.md,receipt.json}`）。
- **严格分层与诚实未关闭项**：
  - `CODE_INTEGRATED`：**11/11 + C0 完成**（全部并入 `integration/vnext16-product-experience`，`active_claims=0`）。
  - `RC_ACCEPTED`：**`UNVERIFIED`**；`PRODUCTION_ACCEPTED`：**`NOT_RUN`**（未触发任何生产部署）。
  - 外部前置条件未关闭项：运行环境未配置 `DEEPSEEK_API_KEY`、`PARALLEL_API_KEY`、`SEARXNG_BASE_URL`，PATH 缺少 `@botiverse/oar` 可执行档，缺少真实 EgoLite 登录会话与真实第三方 OAuth/MCP 凭证，故付费流式模型 5 分钟 TTFT/RT、真实图搜质量、真实外部产物端到端与四组 live 场景（`eval_scenarios.py`）均诚实保持 `NOT_RUN` / `UNVERIFIED`（不以离线夹具冒充 PASS）。
- **回滚命令（不触碰 `main`）**：
  - `git -C /Users/jeonchoi/Dev/vnext16-worktrees/rc checkout -B integration/vnext16-product-experience 3e845b56381ee7a17baf6d135d1857dfc38ead0c`（远端如需回退须单独授权，禁止未经授权 force-push）。

## 2026-11-25 VNext15-UI · 视觉与交互抛光集成检查点

- **施工指引与集成分支**：依据 `docs/plans/2026-11-25-vnext15-ui/CONTROL.md`（提交 `9ee066b24733d2737a83f01ef1ce92618069dec7`），沿用既有 `integration/vnext15-rc-20261124` 与单一权威账本 `.build/gb4-t429u-control-20261122-0050HKT/state.sqlite3`（`epoch=3`，`principal=c0:neon:vnext15-9b829bf9-e3`；`main` 与 `Mimi-Superagent` 均未改动，未建 Tag/Release，未 force-push）。
- **UI 集成候选 SHA**：`d594891a9654ab41bdfc694ea3312cd0c2e96338`（相对进入本轮前的 `4d03ec946`）：
  - `V15-UI01`（`9468f35a2` + 回执修复 `2d0be38c0`，合并 `aa4606ab3` / `95f22c083`，I0 样式引入 `2cd295a41`）：44 份净化的静态品牌与系统 SVG、四级图标解析器与 XSS 净化（`frontend/web/shared/icons/resolve.js`）、CN/Global 能力中心（CUHK 紫色主题、5/4/2/1 响应式网格、`revoke` 失败诚实保态）。
  - `V15-UI02`（`672918a64`，合并 `f049702e3`，I0 样式引入 `519027b2a`）：纯原生 HTML/CSS/JS Activity 视觉组件族（Reasoning 实时耗时计时器、Chain of Thought 时间轴、Search Sources 阶梯徽章与安全链接、Tool/MCP/Skill 卡片、External Agent 徽章）、纯 CSS SVG 帧旋转/呼吸 Spinner（仅 `running` 状态显示）、GenUI 卡片过渡（`frontend/web/shared/activity/{index.js,activity.css,spinners.js,sanitize.js}`）。
  - `V15-UI03`（`64ce54b5b`，合并 `fe2675cdf`）：`mimi-ui/1` 活动投影与实时去重/终态收敛（`frontend/web/shared/chat/{activity-projector.js,mimi-ui-events.js,session.js,send.js}`）、`target_role` 活动面板挂载与回退渲染（`frontend/web/features/target_role/{activity-panel.js,feature.js}`），保留 GenUI `committed_state`、`drafts` 与 `feedbackQueue`。
  - **C0/I0 共享接线、发布静态图闭包与深色对比度抛光**：`c2d55fc15`（Shell 注入 `activityRenderer`、`gu_renderer` 接线、CLI 紧凑来源字段）、`446aecca4`（`tools/public_release/{frontend_rules.py,export_candidate.py}` 严格限定仅 `web/assets/icons/` 下净化的 `.svg` 允许随公开发布导出并逐文件扫描脚本/外链）、`d594891a9`（标记单色品牌/Lucide SVG 并为暗色主题补充高对比度滤镜）。
  - **固定上游开源致谢（已写入各目录 `NOTICE.md` 与 `manifest.json`）**：`lobehub/lobe-icons@05260484d9f4de68f90cc87a634ae68fa4043efd`（MIT）、`glincker/thesvg@926287a24607a7e814514e2b99dc6742551a3cf1`（MIT）、`lucide-icons/lucide@d912cb423d7822204e40ecd9f1d043c870fb8676`（ISC）、`n3r4zzurr0/svg-spinners@abfa05c49acf005b8b1e0ef8eb25a67a7057eb20`（MIT）、`vercel/ai-elements@ca8be600bfd01b3131f9bf6134b51602a71f4374`（Apache-2.0）。
- **已验证套件结果（于 `d594891a9` 实测通过）**：
  - 定向 Bun 测试（8 个文件：`ui01`、`ui02`、`ui03`、`cross-package-ui01-ui02-ui03`、`w09/*`、`gu_renderer/gb4-*`、`target_role/drafts`）：`39 pass, 0 fail`。
  - Mac 与独立 CLI / 发布闭包：`swiftc -typecheck mac/Mimi.swift` 退出 `0`；`mac/test_*.py` `23 tests OK`；宿主机（允许 Unix Socket 绑定）`deploy/mimi_cli` + `test_frontend_shape` + `test_public_extract` `29 tests OK`；`tests/test_*release*.py` `61 tests OK`。
- **真 Mac `WKWebView` 实测记录（受控本地回环 `isolated_host`）**：
  - 复现命令：`/Users/jeonchoi/Dev/vnext15-runtime/venv-py312/bin/python /Users/jeonchoi/Dev/vnext15-runtime/accept/vnext15-ui-final/run_wkwebview_verify.py`（通过真实 `frontend/tools/run-ui26.py` + `tests/integration/ui26/isolated_host.py` 在 `127.0.0.1:18268` 启动统一宿主与测试会话 Cookie，由原生 AppKit `WKWebView` 实测加载）。
  - 产物：`/Users/jeonchoi/Dev/vnext15-runtime/accept/vnext15-ui-final/wkwebview_verify.json`（`ok: true`，零 `jsError`）与三张截图（`cap-light-wide.png` 1280x820 5 列/9 图标全加载；`cap-light-narrow.png` 520x820 2 列不越界；`chat-activity-genui-dark.png` 1280x820 深色模式 8/8 活动图标可读、0 残留 Spinner、GenUI 卡片正常渲染）。
- **Terra Fast（`gpt-6.1-terra` / `service_tier="priority"`）最终只读独立验收（`V15-UI-FINAL-R2`）**：
  - 已入账回执 `ev:v15-ui-t01-final-d594891a`（`rev=407`，`/Users/jeonchoi/Dev/vnext15-runtime/accept/vnext15-ui-final-r2/{REPORT.md,receipt.json}`），零 `PRODUCT_DEFECT`：`UIV01`–`UIV03` PASS（fixture/unit）；`UIV04` NOT_RUN；`UIV05` UNVERIFIED（Swift/Mac 23/23 PASS；已核对受控回环 WKWebView 截图与 JSON，另注 `520px` 窄屏下 `.cap-presets` 按钮文案换行略超出胶囊边框、capture JSON 未内嵌候选 SHA）；`UIV06` 在沙盒内因 `PermissionError` 绑定 Unix Socket 报 1/29 FAIL（已在非沙盒宿主机重跑 29/29 OK 排除产品缺陷；61/61 发布测试 PASS）。
- **严格分层与诚实未关闭项（不与 `RC_ACCEPTED` / `PRODUCTION_ACCEPTED` 混为一谈）**：
  - `VNext15-UI` 代码集成：**已完成**（`V15-UI01`–`V15-UI03` 均 `INTEGRATION_READY`，`active_claims=0`）；总体独立验收结论：**诚实 `UNVERIFIED`**，`RC_ACCEPTED=UNVERIFIED`，`PRODUCTION_ACCEPTED=NOT_RUN`。
  - 外部环境未关闭项：`DEEPSEEK_API_KEY` 未配置、检出环境无 `@botiverse/oar`、无真实 EgoLite 登录会话与真实第三方 OAuth/MCP 凭证，`UIV04` 保持 `NOT_RUN`。
- **回滚命令（不触碰 `main`）**：
  - 将本地集成分支回退至进入本轮前状态：`git -C /Users/jeonchoi/Dev/vnext15-worktrees/rc reset --hard 4d03ec946`（或 `git branch -f integration/vnext15-rc-20261124 4d03ec946`；远端如需回退须单独授权，禁止未经授权 force-push）。

## 2026-11-25 VNext15 · Mimi D0 收敛检查点

- **施工指引与集成分支**：固定指引 `bbd4bcb0a2f470188dfeec007a1e01d05762b46e`（`docs-vnext15-release-convergence-20261124`），集成分支 `integration/vnext15-rc-20261124`（已快进同步至 `origin/integration/vnext15-rc-20261124`；`main` 未改动，未建立 Tag/Release，未推送/修改 `Mimi-Superagent`）。
- **代码收敛候选 SHA**：`5025d3a3d05d9886a3f150b580111e229fc7c810`（12/12 工作包全部集成并完成 I0 接缝串联，相对基线 RC `f92a12d02`）：
  - 包合并与 I0 提交：`W06`（`9817c8614` + `dc6c656ec`）、`W01`（`9c7bb976d` + I0 `e41eeb8ef`）、`W03`（`36b17a609`）、`W05`（`6527cd03a` + `e10ce657d` + I0 `1ce88850f`）、`W08`（`00dc19c5e` + I0 `1ce88850f`）、`W02`（`8efe6c9f4`）、`W10`（`724a0b8b3` + I0 `b2833cbb8`）、`S01`（`eb3a6c6b4` + I0 `b2833cbb8`）、`S02`（`8a83b8ac7` + I0 `b2833cbb8`）、`W07`（`3eda8af0d` + I0 `de5c28e33`）、`W09`（`819453881` + I0 `de5c28e33`）、`W04`（`20f06d812` + I0 `5025d3a3d`）。
  - 单一权威账本：`.build/gb4-t429u-control-20261122-0050HKT/state.sqlite3`（`W01`–`W10`、`S01`、`S02` 全部 `INTEGRATION_READY`，`active_claims=0`，`V15-I0-R2` 保持原状未伪造尝试）。
- **严格分层结论（严禁混为一谈）**：
  - `CODE_INTEGRATED`：**12/12 完成**（`SEAM-01`..`SEAM-05` 接缝串联、提取门禁 `--cli-gate` 578 源 / 585 编译文件与包内单测/组件测试全部通过）。
  - `RC_ACCEPTED`：**`UNVERIFIED`**（不声明整包 RC 已验收通过；零 `PRODUCT_DEFECT`，但受外部前置条件与实时消费限制存在明确缺口）。
  - `PRODUCTION_ACCEPTED`：**`NOT_RUN`**（未触发任何生产部署或切换）。
- **Terra Fast（`gpt-6.1-terra` / `service_tier="priority"`）只读独立验收与 C0 非沙盒闭包（`5025d3a3d`）**：
  - 四席只读回执均已入账（结论均为诚实 `UNVERIFIED`，零 `PRODUCT_DEFECT`）：`T01`（`ev:v15-t01-final-5025d3a3`，`A01/A02/A05`）、`T02`（`ev:v15-t02-final-5025d3a3`，`A03/A04`）、`T03`（`ev:v15-t03-final-5025d3a3`，`A06/A07/A08` 83/83 单元通过 + 宿主机 `node v26.13.0` 与 `/Applications/ego lite.app` `0.6.3.17` 真实发现）、`T04`（`ev:v15-t04-final-5025d3a3`，`A09` Swift `typecheck` 0 + Python 24/24 + `bun test` 25/25；`A10` 7/7；`A11` 合成提取 578 文件，`check_public_extract` 维持 `RC=UNACCEPTED`）。
  - **C0 非沙盒复验关闭全部环境误报**：在允许本地 Socket 绑定且依赖齐全（`venv-py312` + `venv-w05`、`HERMES_SOURCE`/`MIMI_HERMES_SOURCE`/`MIMI_TEST_HERMES_SOURCE` 指向 `hermes-c07501ec`、`MIMI_TEST_HERMES_PYTHON` 指向 `venv-py312`）的非沙盒宿主机上重跑全部受 Terra 沙盒阻塞套件：`test_backend_ops`、`test_mimi_kernel_heartbeat`（7/7）、`test_seam03`、`test_transport`、`test_evidence`、`test_native_http`（17/17）、`test_public_extract`、`test_school_input_closure`（以上 8 个非 `installed` 套件共 96 项，含 48 subtests）及完整 `test_installed.py`（6/6，含 `InstalledNotificationPayloadTests` 2/2 与 `InstalledConsumerTests` 4/4），合计 102/102 全 PASS；`venv-w05` 隐私网关与独立 CLI 18+6=24/24 PASS；目录外合成提取（578 文件）+ `python -m deploy.mimi_cli chat --help` PASS。
- **诚实未关闭项（待单独授权/凭证/外部环境后补齐）**：
  - `BLOCKED_BUDGET`：未配置 `DEEPSEEK_API_KEY`，`A01` 真实付费模型端到端对话、`A03` 真实付费模型自然度对照、`A05` 真实外部 provider wire 脱敏抓包均未发起真实计费请求。
  - `NOT_RUN` / `UNVERIFIED`：宿主机缺少 `@botiverse/oar` 可执行档与真实登录态（`A07` 真实外部 OAR 委托未运行）；未执行真实交互式 Mac `WKWebView` 窗口、真实 EgoLite 登录会话及真实第三方 OAuth/MCP/付费调用闭环（`A06`/`A08`/`A09`/`A10`/`A11`）。
- **配对发布仓 `Mimi-Superagent` 晋级就绪状态（未执行）**：
  - 已只读核对 `sources.lock.json` 仍锁定历史提交 `71662538bc6368b42fa486ea05ffdc983f2e9d60`（12 条 `excluded_source_paths`、6 条 `documentation_overlays`、`visibility="private"`、`layout="paired"`）；待正式授权后方可按此锁定规则从本集成分支发起独立小 PR 晋级，本收敛轮次严禁改动 `Mimi-Superagent`。
- **回滚命令（不触碰 `main`）**：
  - 整分支回退至本轮基线 RC：`git branch -f integration/vnext15-rc-20261124 f92a12d02`（远端如需回退须单独授权，禁止未经授权 force-push）。

<a id="current-20261111"></a>

## 2026-11-14 接续检查点

实验仓[PR467](https://github.com/mor765504-gif/assisthub/pull/467)于2026-11-13 20:13:30 UTC正常合并为`71662538bc6368b42fa486ea05ffdc983f2e9d60`。Root核对文件树`0f9d845eff37e395636633573ca1b81d6aeee988`与已测`6a42da662629246f970f92e7c3d36df2f52506c1`完全一致；固定6a的required、两平台engineering、两平台extract、installed Student、product均PASS。clean main镜像已快进；本次合并没有部署生产。产品仓已于北京时间 11 月 14 日 14:55 合并 [PR #23](https://github.com/mor765504-gif/Mimi-Superagent/pull/23)，`main` 为 `b6d3fcaafb90ea9840ebd4ebe3394a8c81bdade4`。[来源锁](https://github.com/mor765504-gif/Mimi-Superagent/blob/b6d3fcaafb90ea9840ebd4ebe3394a8c81bdade4/sources.lock.json)指向 `71662538`，产品文件树与五项 PR 检查通过的 `176dd86e` 一致。产品主线推送检查及源仓主线推送检查的独立结果见[当日记录](../reports/2026-11-11-audit/continuation-20261114.md#product-source-promotion)。

本次晋级的生产切换为 `NOT_RUN`，尚待生产停稳备份、切换和真实写入后的恢复核验。GenUI 完整前台流程为 `UNVERIFIED`，上次官方模型调用返回 HTTP 402，未到达 U14；M6 实机六场景为 `NOT_RUN`。

本仓库既有`CI_RUNNER_MODE`已由self-hosted临时改为github-hosted并回读确认，用于自托管连续基础设施失败期间的备用路由；不改变测试或保护规则。此前ENOSPC有原日志；6a自动installed失败只观察到checkout阶段中断且日志不可取得，具体原因仍UNKNOWN。恢复self-hosted前需实际核对其容量与checkout运行状况，原值已保留。没有用历史环境失败覆盖托管检查结果。

[当日固定证据](../reports/2026-11-11-audit/continuation-20261114.md)：PR465正常合入main22d（树等于全套CI已通过的305），生产未切换。新e19实际UID994迁移18→42/48blobs/School/旧socket通过，旧18直读42仍不兼容。

新e19真实模型场景的主请求及标题辅助请求均返回官方HTTP402，未生成控件或提交U14，已封存used2/4；余额/另一官方凭据位置已询问，其他施工继续。旧profile例外选择及90秒前台窗口仍待答复。

next分支`c4e319c60bdc1493aef7808ca33051d58031acb4`已集成后续审计修复。第三次成功后A→B→A缓存复用缺口已修：保留原attempts及运行记录，按当前来源、字节和解释上下文重验已存输出，不新增provider读取。Root真实PG六组复用场景及13套件测试通过，独立复审通过；原四组consumer及原失败保留。DOCX交界fixture修正后Root20项通过。组装回归Python466PASS/12既有PG跳过、Node219PASS，55份生产源前后字节一致；12项PG跳过不改写，真实PG证据单列。随后Root实际Node22.18/pg8.13.1→PG16.15 LISTEN→产品consumer七组通过，原两次harness失败及精确DB清理通过保留；浏览器page仍是double，生产listener集成不因此通过。

[PR467](https://github.com/mor765504-gif/assisthub/pull/467)固定9cc版本的product、两平台extract及engineering通过，hosted installed为3PASS/2FAIL：实际安装缺少新增gateway依赖的5个源文件。已复现并以`cea12991`补齐显式打包清单；原成功/拒绝断言保留，本机五项、gateway144项、安装/inventory24项通过，修复后Linux仍待CI。持久runner另一自动job的ENOSPC单列，未归为相同故障。`694c54ab`修复最终WK夹具历史App身份，Root实际Core回归通过；只修测试输入，真实性能尚未采样。

发布仓[PR21](https://github.com/mor765504-gif/Mimi-Superagent/pull/21)已正常合入`f9f2dca524b29c16dc68713faa12d9e7c49ff27d`，树与已测`7d031f7534b1fa15b2c6a797ea25dd17d5d2c0b2`相同，配对源22d；5547映射叶子/6文档overlay及五项CI通过，Root实际安装后Lark恢复10项断言通过。生产未切换。最新M6性能只做准备；用户授权的替代Ego空间已创建，原15秒ready超时保留，完整功能竞态或性能均未记为PASS。

Ego历史App初始化已通过补齐fixture的native_message_identity恢复，产品未改。稳定观察后可形成原生0→12选区。原origin的合成open-SSE未知回执保留；独立origin的新尝试仍未证明同一pending-job内输入及后续提交。Native6在同100k内使用7139个合法Text节点和原生CDP，仍因输入落在提交后/初始caret检查失败而UNVERIFIED；该局部输入时序验收停止重复尝试，等待具体可验证的输入绑定或前台时段。五个自有测试服务已按PID/命令核对停止，无残留listener；用户标签页及原UNKNOWN不变。修正后的WK包冻结877输入，manifest `99ecbbc330c052b1b02100cfec4a7048e326d191eccafc477fce91591672cadf`，编译及25Node/1collector/2Python通过，真实六场景未运行。

`2c0544a0`仅对齐当前打包消费者的显式清单及恢复夹具：School固定542基线+原24closure；恢复走真实trusted_host_setup/HostAuthority binding，未绑定仍拒绝。执行端16项全通过；Root主目录15PASS/1FAIL为解释器site-packages位于被禁止的源码树，换既有外部Python3.12.16后该School用例通过，原失败保留。508的Linux installed和product已通过；extract的旧561/实际566失败保留，新固定头仍需CI。[MGRS PR7](https://github.com/mor765504-gif/MGRS/pull/7)已合入`4bbaacebbeedda05cff02d3c3388e081ec782b7c`，保留外部新增文章和原日期证据；402本地链接/锚点通过。

700的installed、两平台extract、product及两平台engineering已通过；required在adapters/tests报2FAIL/52ERROR。共同原因已复现为共享HTTP连接double缺少settimeout；`928aaf17`仅补齐测试接口并断言配置的超时。完整两模块在依赖齐全的Python3.12中76PASS，下载/权限边界68PASS。独立Python3.11.18按原requirements安装、Node22.23.3按两个原lock构建真实fs-ext、CI的frontend/backend配对及LINK12_NATIVE_CORE补齐后，Root通过原runner执行932项全部PASS，零skip。原缺依赖、缺配对和直接调用漏PYTHONPATH的失败均保留。生产下载上界、权限及627份生产源字节未改，固定头CI仍需完成。

Root另完成e19→cf8兼容Core42的实际隔离新写入/重开预检：真实record_task仅增加1task/1event，幂等、socket及MCP读回通过；旧版本重开后新写入仍在，旧行/48blobs/Memory authority与epoch完整保全，原stage和生产指针/进程身份不变。这只关闭合成副本上的兼容读回，最终停稳备份、切换、真实生产post-write恢复及School配对验收仍待执行。


## 2026-11-13 接续检查点

[本轮固定范围记录](../reports/2026-11-11-audit/continuation-20261113.md)保留原失败。PR465 的7c固定required媒体回归已修并经Root107项通过，Chrome仍保留10秒上限并补有界诊断（Root39项通过）；broker/research按保存hash恢复集成，Root36项通过。固定e19 hosted required、两平台engineering、extract和installed均PASS；product仍为真实Chrome启动门禁FAIL，补阶段诊断继续查因，不报全CI通过。

923固定产物2721文件共享代码复制与17服务UID导入通过，未切换生产；原零推理clone因context authority路径绑定冲突失败；后续私有同路径923读回已实际PASS：Core/原生range值30、标签30 小时、revision1、完整状态及10秒稳定读回一致，零新增推理/重发。原状态/源码/旧失败/计数/UNKNOWN保全。收尾聚合FAIL保留，限定原因是两个正常再生成的runtime binding/socket ledger改变；其余静态authority、setup和凭据不变，详见记录。旧profile选择与90秒前台窗口仍待实际答复。其他已恢复写集继续独立审阅，不报告全量完成。


## 最新检查点补充（2026-11-11，固定源与线上分开）

- PR464 已正常合并，main `230b2758c0e6d42e73619f7cf5141ee555b5594e` 的树等于已测提交 `774bb96f4f88b5219413d757854b4b78aeec5ffb`。该 head required、Linux/macOS engineering/extract、installed/product 均PASS；本地main镜像clean快进。产品精确晋级5533映射/6overlay/12排除已推送并核对远端1c353eda，三平台及paired CI通过；Context and approved skills一项旧启动fixture缺setup marker失败，单列修复中，最终发布仍另计。
- 新64a [真实流式→下一轮观察](../reports/2026-11-11-audit/genui-stream-turn-observations.md)：流式原生25→30、零预览副作用、Core ACK revision1已观察。U14阶段有出站请求缺可信UI能力提示，被测试守卫拦截并保留unknown；独立source/installed native闭包随后证明原产品hook已接，标题辅助请求也会呈现同样文本/无能力块，原现场请求归属因无调用栈仍UNVERIFIED。验收器需按真实调用来源区分，未改产品注入。刷新后文字30但range值25已由父subtree完成stamp延后发布修复；Root4项及独立48种中断/重试、29Node检查通过，真实浏览器修复读回仍待执行。仅一次官方HTTP200，原始观察器URL错误及后续失败均保留，不报完整链路PASS。
- 新[适配器恢复批次](../reports/2026-11-11-audit/adapter-recovery-batch-observations.md)17文件已独立审阅并组装，Root关键反例7项PASS，Lark新增19项PASS；安装及线上接受另计。新增132份生产源文件全文审阅已完成，p2–p8合计215份/45663行已按[固定hash与区间](../reports/2026-11-11-audit/production-packets-64a.json)核验；原c3覆盖不改写。新19条SOURCE_INFERRED及1条参考观察进入七个独立复现/修复写集，未触碰停止的原tests-audit路径。
- 最新生产只读观察确认两处缺失mail配置引用来自UID988的CI遗留进程，生产mail-state/spool/share根已确定；生产仍旧Core18，未切换。五个旧profile路由的显式例外决定已单独询问，Core切换准备不等待该决定。

- 实验仓[PR463](https://github.com/mor765504-gif/assisthub/pull/463)已正常合并，远端main为 `c50c425d28c2f12d3de526fc66666c631666229f`，树与固定已测源 `64a7b420c869405ac4e57c51d04b1aa654862ca5` 相同，本地主镜像已clean快进。64a required及两平台engineering（42932130106）、两平台extract（42932136040）、installed（42932142560）均PASS；product42932092893同SHA第二次PASS。第一次Chrome启动超时失败保留，未改变10秒边界或声称找到冷启动根因。旧5e socket失败已由efaacbe4修复，原数值/反例另见[代次证据](../reports/2026-11-11-audit/socket-generation-observations.md)。合并不触发生产部署。
- GenUI7bf 已本地合入；新安装三开关默认开启。4521168a修复历史选择节点重复替换，Root正常入口浏览器复验选区、底部、历史锚点、会话切换、晚到布局、输入框高度变化及来流期间位置保持通过；特定pending-patch竞态的cursor证据不足仍UNVERIFIED；[固定观察与早期采样失败](../reports/2026-11-11-audit/genui-selection-observations.md)分开保留。实际shell/U01/scroll性能harness已提交并推送 `fa80b49d4a5ca202ac3d1a4bc41ed4563fed2fb4`，876文件冻结预检通过；最终六组原生性能等待新前台窗口，旧acfb结果仍仅限旧版。
- Linux清理修复5e98561a保持内核正向分类及其他资源检查；实际UID0和UID988各18项wrapper+30项helper通过，F7独立Linux7项通过。原失败保留。
- 发布仓[PR21](https://github.com/mor765504-gif/Mimi-Superagent/pull/21)已推送并远端核对 `2ae868d6fe23e3c45fef60b9202113860f92ab4a`，配对固定64a源码：5531映射、5525逐字节源文件及6文档overlay，149新增/修改、零删除。12项范围清理和既有历史资产保留。实际source/installed native与GenUI入口检查通过；三处测试helper直接paired路径问题已在canonical修复并复验，待小PR/精确晋级。四项saved-caller用既有59b4a96bda207155源码复验零skip通过。仍未声明最终RC或生产接受。
- Root重新执行适配器局部回归：冻结正文/请求identity与MCP/FX/calendar读回21项、runtime状态/目录fsync15项、OAuth/calendar恢复与既有projection128项通过。独立审阅退回的OAuth新增限制和恢复问题已修，最终138项通过并提交a8c81d7e；GitHub凭据选择及同一凭据绑定经Root26项通过，提交cf8ed2d3。WeCom失败确认为测试缺少Core/fence依赖，补齐后239项双顺序通过且Root目标断言复验通过（4b0034c9）；原失败保留。生产只读回读仍为School Core18/UID994，school UID992，Moodle启用，Memory continuity尚不存在；隔离UID994迁移随后在固定cf8完成，最终切换未执行。
- 新配对检查证实正常群聊创建在保留SID后因缺少profile route返回403；Core/host协同修复201249c0已合入，保留原接口、规范化key/SID、原fork来源及当前授权；Root独立11项source与42项installed通过。Feed/交付意图恢复41785a55已合入，Root27项独立反例复验通过；满配额旧UNKNOWN只复用已经持久化的同一意图，完成保存失败仍保留原记录。最新候选导出frontend sanitizer已适配（a2eb731e），52 exporter+8闭包及产物滚动/选区回归通过；真实UID994隔离迁移已在固定cf8产物通过，细节见下一项；未以隔离结果替代部署。
- [服务UID迁移实测](../reports/2026-11-11-audit/service-uid-migration-observations.md)：固定cf8的2714文件产物，实际在线DB18及48引用blob，UID994/Python3.12.14/独立Linux网络namespace；18→42旧数据摘要保全、integrity/FK、实际School构造启停、旧socket ping/tools通过。旧18直读42明确SchemaError，不能只换旧代码指针当回滚。生产复读仍原PID/active/schema18，未创建生产Memorycontrols。首次/var/tmp祖先信任拒绝保留，改用受信任祖先新目录后通过。
- Ops健康连续性修复2f123e39通过111项，4项真实PG测试保持未执行；未来时间不再误报healthy，间断观察重新debounce，父恢复后解除子incident抑制。网络辅助工具51b2f6d5经60项本地及真实Linux[隔离生命周期/进程验证](../reports/2026-11-11-audit/infra-helper-observations.md)通过，未修改生产VPN/路由；既有连接策略10bd17d5通过真实Linux[旧/新内核流量对照](../reports/2026-11-11-audit/strict-egress-flow-observations.md)：旧56通过12失败，新68全通过，无残余资源；不是生产启用证明。
- 固定cf8的[真实provider GenUI子场景](../reports/2026-11-11-audit/genui-real-provider-observations.md)通过生成、同App控件操作、保存42与刷新读回；两次官方HTTP200，报告model/usage/cost仍UNKNOWN。原bootstrap403及证据writer错误保留并修正测试宿主；零新推理读回、原证据/配置/源码保全及进程清理通过。真实流式操作与准确下一轮仍需独立场景，不能用该子场景替代完整矩阵。
- MGRS [PR2](https://github.com/mor765504-gif/MGRS/pull/2)已正常合入公开main `d64702c9071e3160b75b7e9c730083f1c170ea30`；8主题文档、2新增图实际渲染并总控目视检查、419本地链接/锚点通过。公开材料继续分开candidate、scoped PASS及生产状态。
- 交付链固定c3的658份文本审阅关闭，6PNG与后续变更另计。新增58适配器、56残余源、66前端文件已按固定hash/实际读取区间并入覆盖；静态推断仍待复现，不升级成已证实生产故障。全部全量审计和有效方案施工仍未完成。

## 累积施工证据（仅限各行列出的版本）

| 事项/依据 | 实现和权威位置 | 验证范围及结果 | 部署/剩余/负责人 |
|---|---|---|---|
| canonical 回流与指导收敛 | 开发根后端、frontend、mac、发布工具已随 PR463 合入c50；旧四份重复指导已物理删除，六份逐字原文归档 | 三方保全、目录映射、源/安装检查已执行；全仓内容审计不因迁入而完成 | assisthub main 已合入；发布仓最终晋级、历史消费者与生产切换继续处理；C0 |
| 官方默认及迁移 | 55ad58d4→a332f47a→4966d628：新装/默认派生两profile、显式迁移、BYOK例外、原生pool重启/轮换、目录/alias边界 | 原独立审查1个P1和2个P2保留；P1/目录复审通过；最终alias77项+真实native对照通过，C0另验9个名字及3种声明拒绝 | c3新候选VPS认证HTTP→原生官方端点实际2次HTTP200、回复持久化和重启读回通过；原两次检查时机错误保留。响应元数据解析未完成，provider回传model/usage/cost UNKNOWN，整份harness仍UNVERIFIED；新Worker A→C亦获功能PASS：6次官方HTTP200、A/C各1次按原生session绑定，C在A验证后启动，关闭后读回一致；子任务reported model仍UNKNOWN |
| Core CORE01—08 | 8afff3a0、b2d78bc5、ccaa961c：备份/锁/FD/metadata/finance/usage，以及课表身份保留与MCP帧校验 | 分别有源码和安装态回归，原反例保留。结果按静态报告原候选读取，不累加为全产品数 | 源码已推验证分支；CORE07/08源码81项/安装73项及C0公共命令重开复验通过；八项旧片段依赖的安装测试仍未覆盖，全产品另计 |
| 调度R1—R4 | fa162fe9、2f43328c：非法priority、process输入准入/旧预留对账、first-launch lease fence、根路径证据重验 | orchestration C0实跑80通过/1既有skip；engineering全包232通过，C0定向31通过/29subtests | 同进程库合同已修；当前host dispatch是否采用该库仍按ADVISORY，不报vNext全上线 |
| 完整安装路径 | 观察器21b86af3与安装marker/独立cwd修复8eb692d9 | 真实prepared kernel四项全部执行并通过；模型transport是受控fixture | 当前最新整合物的官方模型和正常界面路径继续接受 |
| VPS磁盘/CI长尾 | 7b762aa2：已结束job克隆导致空间耗尽；root清理三个完整克隆，增加有界owned checkout回收 | 原Linux UID探测失败已保留；修复后实机UID988的20项通过。实际Linux extraction12/12和installed5/5通过，两个checkout回读已不存在 | runner已恢复online；Core/gateway保持active；服务UID文件fsync/读回与DBquick_check通过，未称生产业务请求已全部复验 |
| 真实Git产物 | 固定2f43328c及后续c3e05628各自默认政策导出2686文件，不使用policy覆盖 | c3产物外116模块、schema42/30features、HTTP鉴权/任务目标幂等/撤权/重开通过；旧561文件11步离线CLI仍只属2f候选 | 私有候选SEALED_UNAPPROVED，未部署；VPS c3源文件字节不变，子进程生成11个pycache保留后转为只读安装树验证 |
| GenUI v1.1已采用四包 | 独立分支02963441及后续closure；A/B/C/D单写，尚未整体接受 | D新固定App负载6组event→DOM p95为14.3–18.1ms、active-job p95为1.1–3.5ms；各102事件齐全，预览键盘/拖动及App持续实例有实际证据 | 6组原生rAF间隔均多次patch；实际main.js→ProductRuntime完成模型fixture回合但Core确认409身份冲突；另队列dispose未结算。A/B/C继续修，用户已选当前M6/12核16GiB为交付基准；M2仅为未验证兼容目标，物理IME/触摸仍未验 |
| 全量审计/提案处置 | [Core](../reports/2026-11-11-audit/core-audit.md)、[runtime](../reports/2026-11-11-audit/runtime-audit.md)、[提案](../reports/2026-11-11-audit/proposals-audit.md) | 固定源码子范围按coverage列明全文/结构/未查；不是对整个仓库或所有当前修复版本的自动验收 | adapters、CLI其余实现/测试、部署/依赖及其他有效方案继续分包；未知部署不补为已上线 |

独立后续证据（2026-11-11 04:45+08）：CI修复 `a7e65f0b` 已在固定验证分支通过 hosted Linux/macOS extraction各12项和Linux installed5项，零skip，目录回收明确记为供应商VM teardown待执行；自托管清理边界未改。c3产品CI与两平台engineering各231项通过；完整required已结束FAIL：Core缺旧UI pin中的ProfilesHost、School旧metadata假设各1项；School实际receipt边界已修，CI canonical配对修复继续独立验证，不报全CI通过。

实际生产Core数据库的只读SQLite快照在VPS隔离目录由c3迁移18→42通过：64张原表旧列/行内容摘要全部保留，结果120表、quick_check=ok、foreign_key_check=0。生产库和服务未变；这不是service UID、blob恢复或当前所有消费者接受。当前真实生产入口是School Core runtime，不能用普通CoreServer启动成功替代它。

新审计材料继续区分覆盖：适配器1070文件仅64审阅/955扫描/51排除，交付链664文件121新全文+101精确继承，前端固定快照审阅不完整。已复现spool/bridge八项、交付恢复六项及前端队列dispose，按写集分包修复；[后续范围报告](../reports/2026-11-11-audit/README.md)保留旧反例与剩余未查。测试审计执行服务返回内容风控错误并终止，62精确继承/19全文/255未审，该执行路径停止，未冒充审计通过。发布仓从main+RC正常合并到本地5d06e86后按canonical c3映射施工，保留维护测试；尚未推送或接受最终发布树。

后续源码修复已推验证分支（尚未合入main/部署）：桥接 `e8819612`、release guard `e4b0e9b6`、ACL/Mac setup `baefdc92`、发布测试配对 `350fb5ce`、安装update snapshot `9a77ba45`、School receipt `c3473e95`、金融重启/DB dry-run `8546b799`、嵌套指导 `c90a99c9`。各有定向实际测试；Root重跑release guard55项、School25项、发布布局60项，实际installed update CLI通过，真实Linux UID994 ACL读取通过。金融仅mock交易、SQLite恢复与fake DB，未执行真实交易或PG写入。

嵌套指导本包物理移除13路径、保留17份逐字原文与47项约束，180个更改链接/锚点通过；全指导清理仍按审计范围，不概括未审路径。Spool第一版A06新增类型限制/人工unknown gate被Root退回，第二版恢复callable与Core幂等重放：同源最多一项在途callback，超时返回但不声称取消，实际丢ACK后新进程重复回执只产生一次业务提交；永久卡住callback仍占一份资源、join不报完成。新审计A09—12（browser关闭取消、Google stdio形状、Gmail拒收ACK游标、Moodle FIFO）继续按写集修复。

目标设备性能新实测：用户确认此前焦点变化来自自己的电脑操作，并提供约30秒前台窗口。Root于05:19:53—05:20:13+08在同一冻结WKWebView负载完成6组，全foreground=true、102事件齐全、200历史/App1、原生帧≤1patch、文档连续性/沙箱均通过；event→DOM p95为18/14/15/13/15/12ms，active-job均2ms。[固定范围数据](../reports/2026-11-11-audit/genui-wkwebview-foreground.json)。这关闭该冻结集成回放的M6性能节点，不覆盖正常产品App主题/新消息重建；B仍在修复，完整GenUI整体接受未完成。原Ego帧停顿与两次失焦记录保留，M2仅为未验证兼容目标。

CI两项根因已修：`788db234`用canonical frontend配对Core，同时保持无UI依赖的engineering可独立运行；Root9个runner夹具通过，实际fresh环境engineering231/231。A09—12分别为`03cda067`、`7d6de9bc`、`c291b6be`；Root另跑browser cleanup11、Google edge9、Moodle真实FIFO2项通过。固定c291完整convergence run42904611343仍执行。普通source update/全域生产恢复保持其原实际边界，不由synthetic Core成功提升。

生产只读回读（2026-11-11 02:12+08）：旧Core仍schema18；主网关沿原安装模块运行，不能将源码schema42或RC合并当作生产已切换。当前源修复、验收候选、MGRS公开说明和生产分别记账。

## 历史检查点 · 2026-11-11 01:50—02:03

用户本轮明确授权审计、实现、正常合并、测试与部署；旧报告中的本轮“不部署”限制仅属于原历史工作范围。稳定规则留在AGENTS，当前事实与下一步以此入口维护。原证据按原版本保留；本轮完整目标尚未完成。

| 事项与采用依据 | 权威源码/实现状态 | 本轮验证 | 部署状态 | 剩余/依赖/负责人 |
|---|---|---|---|---|
| 仓库职责与全量审计：依本轮用户目标及REPOSITORY-MODEL | assisthub为开发源、Mimi为发布仓、MGRS为公开治理说明；vNext原型在research/research-os | [完整Git库存及逐文件覆盖](../reports/2026-11-11-audit/README.md)已生成；大量文件尚未内容审阅 | 不适用；库存不是上线证明 | C0继续分包审阅/方案处置，禁止宣称已完成全量审计 |
| 记忆/Skill/结果消费及审批安装修复：采用PR17/19既有有效实现 | PR20已合入RC为533c2fc2；canonical后端已回流3ad76227、前端21ec5945；尚未进入发布main | 修复后组合386 passed/89 subtests/4 skipped，安装6通过；canonical后端420 passed/251 subtests/4 skipped；完整内核实际执行2过2失败 | 新组合未部署；现有线上三个模块匹配PR19，整套版本UNKNOWN | observer-repair owner修复真实ExecutorRouter接线；源码fixture安装标记另需修；完整恢复继续 |
| 单一开发源回流：采用已定两仓方向 | 共同基线90d1adc2；后端270路径已回流提交，前端2124文件按原Git树迁入，源独有差量保留 | 三方冲突已逐项处理；后端组合420通过；前端基础12 Node/10 Python通过，扩展329/333及App/Core33/36，失败保留并修复 | 尚未部署 | 前端owner修复旧schema/重复DDL/权限夹具；release-tooling owner迁移构建导出路径；C0负责Git集成 |
| 官方API：依据既有官方首版DeepSeek Flash决定 | 候选首次配置仍空，旧derived profile保留；默认VPS主控/Worker现为官方 | [安装模块真实A→C通过](../reports/2026-11-11-audit/installed-official-canary.json)，非mock | 2026-11-11 01:41+08实际读回官方endpoint；其余profile仍第三方 | 新安装默认与派生迁移待施工，保留明确BYOK；C0串行生产变更 |
| MGRS技术说明：依本轮文档授权 | 002—005及来源索引已更新，MGRS PR1正常合入main 6e9d634 | 实现与目标分层；7图实际渲染，406链接/锚点通过 | 已公开合并文档；不是产品部署 | 本包完成；后续源码/部署变化再同步对应证据 |

当前并行写集：provider-implementation负责canonical配置/迁移与mac导入；observer-repair负责组织观察器及其专项测试；frontend-repair负责前端夹具；guidance-delete负责旧指导归档/引用/物理删除；release-tooling负责原发布工具路径迁移。C0独占Git、NEXT和生产操作。指导首轮只换导航、删除0文件，未达到用户要求，已明确返工；不报“清理完成”。

完整内核独立验收已实际准备固定Hermes，并执行4项：patch漂移与已安装首次setup通过；源码HTTP用例缺安装marker、安装tool-loop复现ExecutorRouter无bridge，均失败。另6项审批原生源码和5项Persona原生压缩在隔离进程通过；不把此前skip自动升级为通过。原失败、配置/fixture边界和源码版本均保留。

完整固定时点证据见[核查报告](../reports/2026-11-11-audit/README.md)。当前没有需要用户补充的全局权限阻塞：直接SSH可用。旧Mac workflow runner离线单列；不因此停止其他工作。

## 私有仓库归并与统一执行网关（2026-11-08）

两个目标为 `assisthub` 实验仓与 `Mimi-Superagent` 发布仓，两个公开仓保持原状。九个私有来源的命名空间目录及非 Git 备份由 [PR462](https://github.com/mor765504-gif/assisthub/pull/462) 集成，合并结果以该 PR 为准。原 434 个归档引用的普通推送被 Actions 令牌缺少 workflow 写权限阻塞，不能据此宣布完整历史发布成功或删除旧仓。完整恢复包和九个来源包均已验证并续存至北京时间 2027-02-06 21:41:32，见 [迁移回执](../../tools/repository_consolidation/receipts/private-only-20261107.json)。

[Mimi PR15](https://github.com/mor765504-gif/Mimi-Superagent/pull/15) 最终 head `dcda9e11` 已合入原 `release/mimi-rc-20261105` 为 `1dd86db6`。当前 paired-source（42416426062）及三平台 execution gateway（42416426070）通过，MCP 九阶段含 join 和 HTTP boundary 均通过；原 join 失败根因仍未确证。相同最终产品树 `b1ac3d61` 已回收到 `incoming/mimi-product`。这表示候选代码集成，不表示 main 发布、供应商账号验收或生产部署。

非 Git 备份已纳入 [历史目录](../history/private-import-20261108/SUMMARY.md)：187 个 PR、3 个 Issue、31 条评论，保留原文及来源。[补录](../history/private-import-20261108/ACTIONS-SUPPLEMENT.md)覆盖八个拟退役源的全部 273 次 Actions 运行；仅有的八个工件均为已续存来源包。全历史扫描未发现标准 LFS pointer，唯一 attendance gitlink 的目标已证明为原 main 祖先。五个源仓 Wiki、历史 job 日志和外部消费者仍有缺口。后端与前端的三方产品对齐是后续独立工作，`incoming/` 目录不自动成为运行入口。原一次性传输工作流已移入历史，权限缺口与恢复证据见 [恢复记录](../history/private-import-20261108/RECOVERY.md)。

## D0.3 总控执行入口（2026-10-29 指引发布）

D0.3 的 C0 在派工或接班前必须读 [C0-RUNBOOK](../plans/2026-10-28-d03-enterprise/C0-RUNBOOK.md) 和 [DISPATCH](../plans/2026-10-28-d03-enterprise/DISPATCH.md)。指引已从聊天整理为仓库文件：36条责任线、最多40个总活跃Agent的候选上限、事件驱动连续调度、唯一桌面C0、其他角色无头CLI、约300k当前上下文开始准备同一控制worktree的桌面接续；没有固定时间阶段门禁。

详细CONTROL/PARALLEL/RUNTIME使用指南内的固定来源 `31faf9811b587fe1fd071bf1ed585d097fb32fa6`，不能因main已有指南就认定原PR #416全部合入或已施工。本次只发布文档入口，没有修改现场派工器、启动worker、确认40路实跑或桌面自动接班，也不认定现场没有正在运行的D0.3。C0核对原run/owner/工件与后续相关差量，继承原deadline、预算和有效证据，不重启或重计时，不建立第二本账。

D0.3 先前有界进展见 [C0 V55](https://github.com/mor765504-gif/assisthub/blob/c337c9b6735d244d455edb3e6b2ab736e1019ffd/docs/reports/d03-20261029/C0-E7-ACTIVE-CONTINUATION-V55.md) 和 [C0 V56](https://github.com/mor765504-gif/assisthub/blob/aa3fb194346f58bc462a9ac214a8a9abad1689f9/docs/reports/d03-20261029/C0-E7-RESCHEDULE-V56.md)：原 run、T0、累计历史与预算继续，不设截止时间，不重建总控或另立账本。完整 D0.3 尚未验收完成。

**源码集成与受控验收分开。** 财报后端 [PR446](https://github.com/mor765504-gif/assisthub/pull/446) 和前端 [PR37](https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/37) 已合入，各自当前 main 已核对；runtime 32–35 与 [gate 36](https://github.com/mor765504-gif/research-agent-v2/pull/36) 按各自证据范围接受。已通过有界的同槽自动收集与续派；全局 SDK 覆盖、实际总数及 36 路利用率仍为 UNVERIFIED。财报合入和受控结果不等于客户、完整 RC 或生产验收。

后续[单条当前回执接续验收](https://github.com/mor765504-gif/assisthub/blob/c4b945d3bb8d8feaeadc05a2bfbb9c8c5b6ffebe/docs/reports/d03-20261029/C0-E7-ACTIVE-CONTINUATION-V57.md)记录调度仓库 [PR37](https://github.com/mor765504-gif/research-agent-v2/pull/37) 已合并并安装：FIFO 阻塞修正经定向验证，原权限下仅一条 S01 已收取记录完成当前取证，旧字段与回执保持，原会话派工及退出收取通过。这不证明历史原件字节、包语义验收或批量历史释放。

**本轮调度原型已跑通（2026-11-02）。** 用户明确只推进 vNext 调度全链，不新增专门验收目标；[C0 V58](../reports/d03-20261029/C0-E7-VNEXT-PROTOTYPE-V58.md)记录 [调度 PR38](https://github.com/mor765504-gif/research-agent-v2/pull/38) 已正常合入：原 run 清单、准入/写集、真实派工、自动收取补派及同清单恢复返回 COMPLETE，两个原生任务 EXITED 0 并收取，未重复启动。36 线图与运行指南已交付；40 是总预约上限，不把 36 条线或保守占位称为 36 个实际活跃 worker。全机器 SDK 清点不作为独立就绪施工前置，其他业务/provider/客户/生产本轮延期；不重开已完成工作。

历史证据继续有效，旧快照用于追溯，不覆盖上面的当前源码集成状态。Host439、UI35、Mac440 和 Native issuer442 的原有合入范围不变。

[Schema41](../reports/d03-20261029/SCHEMA41-363.md)已通过 C0 实际111项 Core、3项完整源码提取/离线生命周期和1项安装清单检查；PR443 六项检查成功，正常合入 de00e8b，当时 Git 主线为41，生产迁移另计。[后续消费证据](../reports/d03-20261029/FINANCE-UID-POST-V33.md)记录财报六个控制场景分别通过（包括同进程重开恢复）及 Linux Core0/School995 八场景通过；全 Gateway、硬进程崩溃和最终版本组合属于后续范围，本轮未继续扩大业务验收。豆包 App 对照由用户暂缓，保持未执行，不宣称胜出；其余原调度、客户、资源与生产边界保留。真实 provider、客户质量和生产边界继续暂缓或另行验收。

[Core18 隔离迁移演练（2026-11-04）](../reports/2026-11-04-core18-migration-rehearsal.md)补齐 populated18→当前41、晚期失败回滚、独立快照恢复及旧18契约拒绝新版库；迁移模块7项通过，包含原5项和新增2项。仅合成临时数据、真实 Store/迁移/备份实现；未读取或升级生产库，旧运行时兼容仍是契约模拟。不得扩为生产迁移验收。

[网页路由与受信回合服务（2026-11-04）](../reports/2026-11-04-ui26-core-routes.md)在候选源码 `c619120` 增加 schema42：持久预留、当前会话别名、请求绑定、单次接纳和即时权限复查。总控实际50项服务/迁移/安装检查通过，包括18→42和安装包独立导入；原18→41报告保留原基线。该包尚未接入网页、原生执行器或生产服务，不把源码能力算作网页派工验收。

## 网关 / Harness 调度 v1（已合入及网关部署）

用户冻结的 v1 架构已进入产品实现候选，见[实现与验收记录](../reports/2026-11-02-mimi-orchestration-v1.md)。接单/状态推进、原生执行、输入版本控制与网关装配在独立 feature 分支交付；原生代码的隔离 provider-fixture 检查与真实模型验收分开。用户已纠正模型范围：Astra 仅用于工程角色，原型沿用现有 DS；Codex/Astra 探测不再作为前置。真实 DS 最小 A→C 链已通过；随后差量实跑观察到并行、排队、修改实际消费、自动续派及在途 writer 接续。B 回执有效收取且无重复，但回复未满足声明的精确条件，原四任务断言仍 FAIL；详见报告及只读回执。**不扩大为全部结果/六场景通过**。该记录不改变上方原 D0.3 的已接受范围。[PR451已合入并部署网关](../reports/mimi-orchestration-v1-deployment.md)，已安装模块真实DS小scope验证通过；生产网页/API真实收单仍未验证。

## 网页接线 S0（2026-11-04 新观察）

[只读现场记录](../reports/2026-11-04-s0-readback.md)固定检查器 `a2b443b` 与 Actions `41754215665`：生产 Core 代码/DB 均为 schema18，Core 与 gateway running，全局 health200；default 搜索/调度插件文件及启用配置存在。候选原生安装树未见 UI26 identity/approval/memory/connections/routine 标记，三个 profile 的现有 bridge key 文件不能由 Core UID 读取。源码/配置证据不等于运行加载或真实请求；网页搜索及 API 收单仍 UNVERIFIED。未执行模型、写请求、生产迁移、配置/权限修改或服务重启。首次检查的 YAML 列表解析缺陷与失效字段保留在报告中；不覆盖此前已接受的工程范围。

## 当前结论

- **UI26 已按原有范围完成工程验收，前后端已合入 main。** 后续分析继承已接受的结果，不把它重新描述成“前后端未接通”“功能尚未验收”。
- **Persona runtime 已有专项验收与部署记录。** 人物内容 v2 则存在“PR 尚未合并，但有部署记录”的明确差异，不能把 main 的卡直接当作线上人物。
- **上下文与记忆不是待建系统。** 现有 `mimi_tavern`、`mimi_memory` 和 UI26 U05 的实现与证据分别读取；优化假设不等于已确认故障。
- **零访问网关目前是设计归档。** 不得把 Issue #411 当成已经实施、测试或部署的安全能力。

这些结论各有范围；“工程验收已完成”不扩大为未记录的生产行为，“未读取生产现场”也不倒推成“功能没有实现”。

## 状态标识

| 标识 | 含义 |
|---|---|
| `MERGED` | GitHub 确认已合入相应主分支；不等于部署。 |
| `ACCEPTED_SCOPE` | 在链接报告写明的版本、环境、断言范围内已验收；保留原报告边界。 |
| `DEPLOYMENT_RECORDED` | 有具名版本、时间和环境的部署记录；不是本次现场探测。 |
| `REPO_LIVE_DRIFT` | 仓库集成版本与部署记录中的版本有差异，必须分别说明。 |
| `DESIGN_ONLY` | 设想或方案，不构成实现、验收或部署证据。 |
| `HISTORICAL` | 固定旧版本或旧阶段的记录，仅用于追溯，不能直接描述当前状态。 |
| `UNVERIFIED` | 当前问题所需证据未核实。不得替换成“未实现”“失败”或“没有”。 |

标识可以并存，不是互斥的进度阶梯。例如 Persona v2 可以同时是“未合并 + DEPLOYMENT_RECORDED + REPO_LIVE_DRIFT”。

## 核对基线

以下是本次文档修改前读取到的 Git 对象，不是给未来的 main 设定固定版本。以后主分支前进时，先确认改动范围；纯文档更新不使未变产品路径的原有验收失效。

| 对象 | 固定版本 | 用途 |
|---|---|---|
| 后端集成主线 `mor765504-gif/assisthub` | `12f1e29d93054e84f0dbc9b4ae8993281874e6ff` | 本次源码与文档查询基线；包含 UI26 后端合并。 |
| 前端集成主线 `mor765504-gif/mimi-ui-integration-lab` | `e55cd2704579ea0fc8ccf09e17b01066ed33d6f8` | 本次前端 main 指针；不把它改称所有历史测试的执行版本。 |
| UI26 已接受候选 | 后端 `12b54a99ec10a4ccd15f0545275ab23cf363b66e`；前端 `7940c2f9d33e015b8a185b3d144cde2ddb51de57` | 候选与继承证据的版本身份。 |
| UI26 证据分支 `control/ui26` | `a65ac10efce1c0e2d7f2316666d7db52c550378d` | 固定本次读取的最终证据索引；后续动态状态仍读该分支原账本。 |
| Persona v2 PR #380 | `dfc23130694e13ba531989583f3205d4a564e94e` | 未合并 PR 及其部署/盲测报告的查询版本；不冒充 main。 |

## 当前状态表

| 工作面 | 状态 | 认可的事实与主要依据 | 不应混淆的边界 |
|---|---|---|---|
| UI26 前后端与 36 项功能、U26 注入 | `MERGED` + `ACCEPTED_SCOPE` | 后端 [#407](https://github.com/mor765504-gif/assisthub/pull/407) 合并为 `8363054ddbdcca889264399f775988e0b91abfee`；前端 [#27](https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/27) 合并为 `96e803eac693da467010a30038c474feacac3bf1`；[最终证据表的 Final C0 outcome][ui26-final] 记录候选接受及六项候选 CI 通过。 | 保留原报告对真实模型、隔离运行、fixture、外部效果和生产的区分。不因报告前文的历史 pending 或保留的失败记录否定最终接受结论，也不把失败改成 PASS。 |
| Persona runtime / `mimi_tavern` | 已有实现 + `ACCEPTED_SCOPE` + `DEPLOYMENT_RECORDED` | [2026-09-25 专项验收][persona-runtime] 记录 runtime 不变量、请求装配、临时 home/回滚及三窗口只读冒烟；记录部署版本 `fc4967a`。 | 这是具名旧版本的有效专项证据，不是对 2026-10-28 所有线上场景的重新测试。人物运行机制与人物内容版本分开。 |
| Persona 内容 v2 | PR 未合并 + `DEPLOYMENT_RECORDED` + `REPO_LIVE_DRIFT` | [#380](https://github.com/mor765504-gif/assisthub/pull/380) 当前 open；[v2 报告][persona-v2] 记录 2026-10-25 18:21 +08 在四个 profile 加载 `mimi-persona-v2-20261025`，并记录六题盲测。 | main 的 card 含尚未上线段落，线上含仓库没有的示例/选用差异。不得从 main 重建后直接覆盖线上；本次未登录 VPS 复读。手机端品味验收与加载成功不是同一结论。 |
| 上下文装配与 Core 记忆 | 已有实现；U05 为 UI26 `ACCEPTED_SCOPE` 的一部分 | [mimi_tavern 源码][context-engine]、[mimi_memory 接口与行为][memory-readme]；[UI26 U05][ui26-final] 记录记忆恢复、撤回后下一次请求不注入等断言。 | 源码能力、主机启用配置、实际请求载荷、体验评估分别取证。2,000 字符是记忆提示块预算，不是总上下文窗口。未实现的可选 hook 不等于整个上下文系统缺失。 |
| Hermes 搜索策略 v1 | 代码集成见 [PR #453](https://github.com/mor765504-gif/assisthub/pull/453)；`DEPLOYMENT_RECORDED` + 桌面后台单题 `ACCEPTED_SCOPE` | 实现 `c6f79ed` 已装 VPS default；[接入核对](../../deploy/hermes/plugins/mimi_search_strategy/README.md#2026-11-03-接入核对与生产进程后续记录)保留原生桌面策略输入、2 次搜索及 2 次提取成功证据，并关联 2026-11-03 01:03 +08 生产新 PID `1787235`、启用列表仍含该插件的原始读回。 | 后续 gateway 已重启，不重复安装/刷新。生产 gateway 搜索请求尚未单独取证；首次 CLI 7 次拒绝及 4 引用仅 2 正文提取的边界保留。此轮只读后续记录并集成代码，不改模型/provider/人物/记忆/权限，不宣称全面搜索质量提升。 |
| 零访问隐私网关 | `DESIGN_ONLY` | [Issue #411](https://github.com/mor765504-gif/assisthub/issues/411)：客户自付 Token，Harness 统一隐私路径，中心网关运营方不可读的目标。 | 不宣称已实现 TEE、端到端零访问或生产部署；普通 API 脱敏与全链路零访问不混同。 |
| D0.3 supervisor 测试夹具 | `ACCEPTED_SCOPE`（本地候选） | [Mac fixture 263](../reports/d03-20261029/MAC-SUPERVISOR-FIXTURE-263.md)：同 token 调和并拒绝 UNKNOWN 发布；C0 定向 22 项通过，exit 0。 | 只修改测试夹具；生产 supervisor、CI 延迟根因、远端检查和合并状态分别核对。 |
| 代理/VPN 修复与容量调度 | `DEPLOYMENT_RECORDED` + 部分验收（2026-11-02） | [现场记录](../reports/2026-11-02-vpn-recovery.md)：真实区域模板与u1订阅补域名、netlog部署；Mac刷新保留分流，Codex真实请求通过。 | Claude账户限制未解除；全局容量/其他设备/VPS完整模型业务未验收；GitHub集成与部署分别核对。 |
| VPS 当前整体状态 | 本次现场状态 `UNVERIFIED` | 具名部署报告、[SERVER_STATE](../SERVER_STATE.md) 和 `state/vps` 是各自带日期的证据源。 | 本页没有执行现场探测。不能从 main、PR 状态或文档日期推断现在运行的所有服务版本。 |

### 已验收结果如何延续

读取 UI26 最终证据表时，必须读到 **Final C0 outcome**，不能只摘“at reconciliation time ... pending”。后端/前端 PR 正文里保留的 “main integration remains pending” 也不能覆盖 GitHub `merged=true` 的实际状态。

最终证据仍保留整轮 live browser 超时、Mac 全套 host-context 问题等原始结果。应报告“已接受的候选 + 明确保留的原始边界”，而非将局部失败扩大成整个产品未验收。个人账户/库/registry 绑定与数值阈值是报告列明的后续配置，不据此重新判定工程未完成。

本页不复制 36 项的第二份验收清单，也不新增一轮全产品门禁。需要重新测试时，必须指出改变的代码、配置、接口、环境或新的反例，以及它具体使哪一项既有证据失效；只处理受影响范围。

## 本轮关注点，不是新的施工授权

2026-10-28 用户明确将注意力放在 **persona 与上下文管理**，并要求先统一仓库状态。讨论从已经验收的基线开始，不退回“重新建立 Agent 基础功能”。

- Persona：使用正确的人物内容版本，区分 runtime 验收、用户盲测、部署加载与现场体验。先确认 v2 的 repo/live 差异，不自动合并 #380，不自动部署。
- 上下文：区分人格装配、对话压缩、Core 长期记忆注入和显式回读。关于相关性排序、示例触发、人格漂移的推论是**待核实的优化假设**，没有复现证据前不登记成已确认故障或必做重构。
- 隐私：按 #411 保留中心化隐私服务与 BYOK 方向；实验和实现需单独明确范围，不因记录设想而声称安全已经实现。

## 后续读仓库的固定方法

1. 先读本页并查看相关主分支/PR 当前指针。先确定用户问的是集成代码、已验收候选、部署版本，还是体验；不要混成一个“现在”。
2. 沿本页指向的源码、最终结论与部署记录读取，使用明确的 `repo + ref/commit + path`。搜索只负责定位，片段不能替代完整结论；文件名日期不替代 Git 状态。
3. 对“功能不存在/尚未验收”的判断，先排查已合并 PR、最终证据和既有运行链。没有找到只能写“本次未找到”；不据此要求重做。
4. 不把本次阅读旧报告说成新跑测试；不把主分支内容当现场文件；不把用户提的担心或助手的优化建议自动变成缺陷。
5. 冲突按事实种类回到权威源：合并查 GitHub，验收查固定版本最终结论，部署查具名环境/时间回执，用户偏好查其决定与对应版本。冲突未解时分别保留，不挑最乐观或最悲观的一条拼起来。
6. 结论至少写清“对象/版本、已知状态、证据、未核实范围”。旧证据有新适用理由时说明继承范围，不改标成当前版本重测。

## 更新规则

相关变更的 owner/C0 在原交付记录上更新证据，并同步本页受影响行：记录对象版本、状态、来源和观测日期。运行期间的计数、进程状态及任务尝试仍写原账本，不复制到本页。新分析不能无证据降级已接受状态，也不能凭“代码存在”升级成生产验收。

文档索引更新只需检查差异、链接、锚点与写入范围，不运行未受影响的产品测试，不更新历史全仓校验和，不触发部署。

## 既有工程入口与历史兼容

### D0.2 disposition (2026-10-18)

原 D0.2 R1–R7/I0 队列于 2026-10-12 退役；vNext18 自 2026-10-18 承接尚未完成的能力，保留已合入成果，不机械重开旧 PR。稳定范围见 [vNext18 CONTROL](../plans/2026-10-18-vnext18/CONTROL.md)，原运行账本位于 `codex/vnext18-c0-20261018:work/vnext18/STATE.json`。本次不重判该 run 的阶段，不用旧 CANDIDATE / PRODUCT CODE NOT STARTED 文案覆盖后续成果。

### vNext18 (2026-10-18 起)

上面的稳定计划与原账本继续承担各自职责。本页不另建运行账本，不启动或停止现有任务。工程模型、推理强度、服务档位与接续按 [AGENTS 工程路由](../../AGENTS.md#routing-recovery-and-continuity) 的动态指定规则，不沿用历史固定角色型号。

### 9. Carried over from the 2026-09-29 programme

[原有常设决定与当时验收项的完整固定版本][legacy-carried] 保留在原提交和原相对路径。仍适用的单写入者、授权、回执、数据保护和产品约束不因这次整理失效；旧模型指派服从上面的现行规则。旧条目中的“待验收”只描述原日期，必须与后续结果对照，不能自动转成今天的待办。

### 历史正文与其他入口

[整理前 NEXT 完整正文][legacy-next] 原样保存在固定 Git 提交中，相对链接仍按原位置解析。旧架构、Lark 卡、日历、Frugal、School、收敛工程等历史细节从这里追溯；不再把混合多个日期的旧正文直接当作当前状态。未列入本页不代表删除产品需求或取消已有授权。

长期约束见 [AGENTS](../../AGENTS.md)、[AGENTS 写集与集成](../../AGENTS.md#ownership-implementation-and-integration)、[LEAN_CORE](../architecture/LEAN_CORE.md)；完整需求仍见 [CAPABILITY_COVERAGE](../architecture/CAPABILITY_COVERAGE.md)。尚未落地方案见 [plans 索引](../plans/README.md)。

方向类研究（工具清单、方向复盘、竞品对照、架构线）归档在 [reports 索引](../reports/README.md)：只放分析，不构成状态结论，与 `docs/architecture/` 冲突时以后者为准。

## 本次文档归一的验证与回滚

写入范围：`README.md`、`AGENTS.md`、本页。只统一状态入口、版本标识和读取规则；不改代码、人物、配置、原始验收报告或任何运行账本。历史正文通过固定版本保留。验证范围为文档差异/链接/锚点及 GitHub 回读；不声称执行新产品测试或生产检查。

回滚只撤销本次文档提交，不回滚产品版本，不恢复任何旧生产配置。

[ui26-final]: https://github.com/mor765504-gif/mimi-ui-integration-lab/blob/a65ac10efce1c0e2d7f2316666d7db52c550378d/work/ui26/evidence/final-candidate-acceptance-20261027.md
[persona-runtime]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/deploy/hermes/persona/evals/REPORT-2026-09-25.md
[persona-v2]: https://github.com/mor765504-gif/assisthub/blob/dfc23130694e13ba531989583f3205d4a564e94e/deploy/hermes/persona/evals/REPORT-2026-10-25-v2.md
[context-engine]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/deploy/hermes/plugins/mimi_tavern/engine.py
[memory-readme]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/deploy/hermes/plugins/mimi_memory/README.md
[legacy-next]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/docs/program/NEXT.md
[legacy-carried]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/docs/program/NEXT.md#9-carried-over-from-the-2026-09-29-programme

