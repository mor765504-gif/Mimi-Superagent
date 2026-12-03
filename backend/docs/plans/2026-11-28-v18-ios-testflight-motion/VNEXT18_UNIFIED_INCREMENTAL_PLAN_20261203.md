# 秘秘（Mimi）VNext18 统一增量施工规划（2026-12-03）

> **规划性质**：本文件基于 **6 路并行只读审计**（未修改任何仓库文件、未执行安装、未开通外部服务、未中断任何现存耐久测试）编制，严格**追加**到现有 VNext18 施工体系，**不替换**原有 12 条施工线（`L01–L12`）、`W01–W24`、`HA01–HA24`（`T01–T24`）、`69` 项不可变收口门控及 277 项能力注册表。所有未决商业选型均保留为 **`UNDECIDED（待用户拍板）`**。

---

## 0. 执行摘要与六大关键审计发现

1. **条目实计核对（93 条，100% 全量对账）**：本轮输入涵盖 7 大领域、9 张需求表，逐表实计为 **`LIFE(9) + PAY(15) + HAND(8) + VAULT(6) + ECO(10) + APPLE(16) + CLOUD(10) + AFF(9) + RELEASE(10) = 93 条`**（输入总述误计为 89 条，差额 4 条）。本规划对全部 **93/93 条编号**逐项对账、分类与收敛，最终收口为 **14 个增量施工包（`INC-01`–`INC-14`）** 挂载进现有 `W01–W24` 与共享接缝 `S01–S07`，绝不机械拆成 93 个包。
2. **唯一权威代码基线已锁定，零遗漏 WIP**：
   - `v18-plan-int`（`v18/plan-int` @ `6c5109624`）与 `v18-plan-paired`（`release/vnext18-plan-rc` @ `a20a3c62`）已通过双仓零漂移校验（`5,977` 字节一致文件、`0` 偏差），是 `183a301ca` / `dde538f2` 再叠加 2 笔 Apple Maps 接线提交（`fa997087c` / `0a6f64dd`、`6c5109624` / `a20a3c62`）后的最新超集。
   - 经 `git cherry` / `patch-id` / `diff` 逐一核验，**全部兄弟工作树**（`assisthub-vnext18-c04-right-pane`、`chat-working-state`、`chat-mcp-receipts`、`dot-v18-capability-toggle`、`dot-v18-payment-fail-closed@726fdb8f7`）的所有提交与本地修改均已被 `v18/plan-int` 完整吸收或超越，**零遗漏独有补丁**，勿重复移植。
3. **现存 `183a301ca` 存在严重“平行子系统蔓延”与两条直接政策违例**：
   - **平行状态蔓延**：`v18-state/` 下已分裂出 **11 个平行 SQLite 库**（脱离 Core `Store` 与 `recovery.py` 备份，且 5 个新服务未在 `mimi_product_runtime.py:562` 停机关闭）；云电脑存在 **4 套互不消费的状态源**；腾讯云 CPS 存在 **3 套互不通气的存储**；能力中心存在 **3 路分裂**（13 项预设 vs 21 项 `mimi_life` 硬编码 vs 277 项注册表）。
   - **政策违例 ①（地图冲突）**：[apple_services.py](../../../deploy/mimi_cli/apple_services.py#L38-L50)、[mimi_life.py](../../../deploy/mimi_cli/mimi_life.py#L42) 与 [AppleEcosystemBridge.swift](../../../ios/Mimi/AppleEcosystemBridge.swift#L153-L158) 硬编码 `SOLE_FIRST_VERSION_MAP_PROVIDER = "apple_maps"` 并把 Google/腾讯地图标记为 `CANCELLED_DUPLICATE_MAP_PROCUREMENT`，同时 [target_role/feature.js](../../../frontend/web/features/target_role/feature.js#L676-L717) 用前端正则强劫位置提问；这直接违背“保留腾讯（内地）+ Google（境外）+ 统筹 Apple Maps + 高德”决策。
   - **政策违例 ②（禁自动化回退）**：[mimi_life.py](../../../deploy/mimi_cli/mimi_life.py#L213-L453) 对全部 **19 个**购物/打车/外卖适配器设置了 `fallback_to_computer_use=True` 并保留已 `EXCLUDED` 的 `dsh_shopping_mcp`，还将 `meituan` 混入 `vertical="delivery"`，直接违背本轮总约束。
4. **“本机 10 项接口正常”与 FP04 断连真相**：本机当前**无运行中的秘秘 API 服务**，`v18-runtime/receipts/` 中也无 10 接口实测日志；`mimi_life`、`payment_handoff`（Web 侧）、`affiliate_engine` 在 `frontend/web/`、`deploy/hermes/`、`mac/`、`ios/`、`android/` 中均为 **0 前端/Agent 调用（典型 FP04 断连）**，`life-apple-cloud.js` 的 **13 个交互按钮全为死按钮**。唯一具真实安装版 E2E 证据的是 macOS `Mimi.app` 的 Apple Maps 静态快照（且实图检出右栏状态文字 CSS 挤压、合成 `Acknowledged:` 回显与 RR01 工程文案泄漏）。
5. **本轮审计暴露 9 个 P0/P1 安全与状态缺陷（必须纳入 Wave 0 优先止血）**：包括支付 HTTP 层硬编码 `user_authenticated=True`、对账缺省返回假 `SUCCEEDED` lambda、`resume_after_reconnect` 在回读前提前解除 WPE 暂停、`/api/features/auth/passkey/verify` 404、`MacOSKeychainBackend` `security -w` 命令行泄密、Android `PaymentHandoffBridge.kt` 非 HTTP scheme 未校验、`environments_store.py:545` 凭 stdout 文本 `"cvm_attested=1"` 伪认硬件 CVM、`early_access/feature.py:_is_admin()` 默认 fail-open、普通用户可直接 POST 写佣金结算账本。
6. **宿主机实时健康与磁盘红线告警**：
   - 本机（macOS 27.2 arm64）剩余磁盘仅 **7.9–8.0 GiB（已用 96%）**，**严禁在本机安装 Xcode**；好消息是 **`xcodes v2.2.1`** 与 **`asc v7.10.0`** + 24 个 `asc-*` skills 已安装就绪，iOS 原生编译与 Xcode Cloud 首次绑定须在**剩余 ~50 GiB 的第二台 Mac** 上按磁盘预算执行。
   - 本机正在运行 2 组旧 SHA 耐久测试（`soak-2fb0d0def` ~15.4h、`soak-ade1bbd7f` ~14.1h，均 Core 健康但 WPE C4/C8 `RUNNING_DEGRADED` 且 C8 存在漏报缺陷），同时存在 **4 个自 12 月 2 日 10:28 起失控占满 ~380% CPU 的僵尸 `node` 测试进程**（PIDs `58019/58173/58198/58240`）和 6+ 孤儿 Lima SSH 进程，需在运维授权下定点清理（不中断有效 Core soak）。

---

## 1. 与现有 VNext18 体系总对账（不替换原有范围）

### 1.1 防混同边界：三个“32”与四个“24”

依据 `vnext18-runtime/receipts/mgrs_architecture_baseline_32.json` 与 `vnext18-runtime/receipts/v18_24_packages_reconciled.json`，本轮规划严守以下边界，禁止概念混同：

| 集合 | 权威落盘来源 | 准确含义 | 与本轮增量关系 |
|---|---|---|---|
| **32 项冻结架构决策（`ADR01–32`）** | MGRS 分支 `docs/architecture-baseline-32` (`d1902463`) + `vnext18-runtime/receipts/mgrs_007_architecture_baseline.md` + `DECISIONS.md#d19` | 单主控 `T0=C0`、唯一 Core `SQLite WAL`（`ADR06=Option B` 禁止双主）、`ADR28` Forward-Fix-First OTA、单隔离 WPE+Selkies、Vault `vault://` 句柄与 RP 隔离、4 层 Core Memory、7×24 确定性调度、发现≠授权≠完成 | **刚性约束**：本轮全部 93 项必须服从（尤其唯一 Core/审批/账本/Vault/MGRS `G01–G14`）；注：`d1902463` 尚未合入 MGRS `main` (`84bb498`) |
| **32 项 macOS 桌面 UI 冻结参数** | [USER_CONFIRMED_MACOS_20261130.json](../../../design-system/desktop/USER_CONFIRMED_MACOS_20261130.json) | `F01–F12` 前台、`S01–S10` 侧栏、`B01–B10` 后台 + R2 17 场景 + Optical Motion V4.1/V4.2；移动端 12 组件冻结 | 本轮新增 GenUI/能力中心/保险库/云电脑 UI 必须嵌入既有壳与四主题，不得破坏 R2 主导航 |
| **32 个逻辑工程席位** | [FINAL_WORK_PACKAGES.md](../../../docs/plans/2026-11-28-v18-ios-testflight-motion/FINAL_WORK_PACKAGES.md) & [FINAL_DISPATCH.json](../../../docs/plans/2026-11-28-v18-ios-testflight-motion/FINAL_DISPATCH.json) | `1 T0 + 24 W (W01–W24) + 3 E (E01–E03) + 4 T (T01–T04)`，7 个单主共享接缝 `S01–S07` | 本轮 14 个增量包直接复派到既有 `W/E/T` 席位与 `S01–S07` 接缝 |
| **四个“24”集合** | `vnext18-runtime/receipts/v18_24_packages_reconciled.json` | ① `W01–W24`（8 域施工包）；② `HA01–HA24`（即规划中所称 **`T01–T24` 重型验收包**，与 `W01–W24` 和 69 门控为多对多关系）；③ `R01–R24`（V17R 回归种子）；④ `MR_COMBO_01..24`（RepairBench-120 复合故障种子） | 本轮新增需求追加映射至既有 `W` 包与 `HA/T` 验收包，不改变既有分母 |

### 1.2 原有 12 条施工线（`L01–L12`）与 69 项不可变门控现状

依据 `vnext18-runtime/receipts/v18_master_ledger.json` 与 `vnext18-runtime/receipts/closure-ade1bbd7f/v18_full_closure_gates_report.json`：

- **`L01–L06`、`L08`、`L11`**：已合入并具验证回执（其中 `L05_A` 浅色光束 `WAIT_USER_VISUAL_CONFIRM`、`L11` 本机 FileVault Off 诚实标 `UNVERIFIED`）。
- **`L07`、`L09`、`L10`**：桌面与本地双仓验证通过，但 iOS / Android 均诚实停在 `WAIT_HOST`（无 Xcode/Android SDK/真机）。
- **`L12`（69 门控不可变分母）**：最近实跑（`ade1bbd7f`）结果 **`promotion_ok = false`** —— **`39 PASS`、`4 FAIL`（`RC03`, `BZ07`, `BZ13`, `BZ15`）、`18 UNVERIFIED`、`3 WAIT_HOST`（`RC08`, `UX08`, `A04`）、`1 MISSING_ARCHIVE`（`REL03`）、`1 NOT_RUN`（`L04`）、`1 WAIT_PROVIDER`（`A03`）、`1 WAIT_REFERRAL`（`BZ05`）、`1 WAIT_COMMERCIAL`（`BZ11`）**。
- **`terra_xhigh` 监督官最新裁决（2026-12-03 01:14 CST）**：**`BLOCK`**（因 `promotion_ok=false`、WPE soak C8 漏报与 C4 退化、6/6 审计未与 69 门控对账、以及旧 SHA soak 不可替代最终候选 `L04`）。

### 1.3 双仓与全部工作树拓扑核实

| 仓库 / 工作树 | 分支 | HEAD SHA | 脏文件 | 与唯一基线关系 | 处置建议 |
|---|---|---|---|---|---|
| `v18-plan-int` | `v18/plan-int` | `6c5109624` | 0 | **开发仓唯一最新权威基线**（线性领先 `9843da43d` 97 笔、`origin/integration` `ab68506df` 3 笔：`183a301ca` → `fa997087c` → `6c5109624`） | 作为全部增量施工起点 |
| `v18-plan-paired` | `release/vnext18-plan-rc` | `a20a3c62` | 仅 `.DS_Store` | **发布仓唯一最新权威基线**（同步 `6c5109624`，`5,977` 映射文件 `0` 漂移，`verify_sources.py PASS`） | 持续与 `v18/plan-int` 双仓同步 |
| `assisthub-vnext18` / `mimi-superagent-vnext18` | `integration/vnext18-20261128` / `release/paired-vnext18-20261128` | `9843da43d` / `e7ce095f` | 0 / `.DS_Store` | 严格祖先（分别落后 97 笔 / 24 笔）；`vnext18-runtime/sync_paired_v18.py` 默认仍指向旧对 | 施工收口时统一推进并参数化 `sync_paired_v18.py` |
| `c04-right-pane`、`chat-working-state`、`chat-mcp-receipts`、`dot-v18-capability-toggle`、`dot-v18-payment-fail-closed` | 5 个历史特性/修补工作树 | `9843da43d` / `415db616c` / `58182ad5d` / `726fdb8f7` | 2 + 7 + 0 + 0 + 0 | **100% 已合入或 patch-id 等价吸收至 `v18/plan-int`**（`726fdb8f7` = `10beeea70`） | 零遗漏补丁，待确认后可归档清理以释放磁盘 |
| `MGRS` | `main` / `docs/architecture-baseline-32` | `84bb498` / `d1902463` | 0 | `d1902463` 含 `D19` 与 `007-architecture-baseline.md`，尚未合入 `main` | 保持只读参照，按治理流程另行评审合入 |

### 1.4 耐久测试（Soak）与宿主机健康保护策略（绝不中断）

| 运行项 | 绑定 SHA | 实时状态（12-03 01:33 CST） | 核心问题与处理要求 |
|---|---|---|---|
| `soak-2fb0d0def` (PIDs `48657/48687`) | `2fb0d0def`（旧 SHA） | Core `RUNNING_HEALTHY`（`15.39h / 24h`，`54,995` ops，`0` err）；WPE **`RUNNING_DEGRADED`**（`C1 682/697` 末 2 轮失败，`C4 457/697`，`C8 0/70`） | **不中断 Core soak**；WPE 存在 `EnvironmentTransportError: session closed` 与 `if concurrency <= 4` 漏报缺陷，须先修 WPE 并发与统计口径 |
| `soak-ade1bbd7f` (PIDs `68124/68132`) | `ade1bbd7f`（旧 SHA） | Core `RUNNING_HEALTHY`（`14.08h / 24h`，`50,315` ops，`0` err）；WPE **`RUNNING_DEGRADED`**（`C1 623/623`，`C4 383/623`，`C8 0/63`） | 与 `soak-2fb0d0def` 争抢同一 `mimi-v18-guest` VM；**最终冻结候选 SHA 仍须独立跑满真实 wall-clock 24h/72h `L04`**（绝不可累加旧 SHA 或用 391 虚拟日替代） |
| 异常主机进程 & 磁盘 | — | **4 个僵尸 `node` 进程**（`test_v18_cu_ptr_01_pointer.mjs`，`58019/58173/58198/58240`）持续占用 **~380% CPU >15h**；6+ 孤儿 Lima SSH；可用磁盘 **7.9 GiB**（96%） | **运维止血前置**：先经确认终止僵尸 `node` 与孤儿 SSH、删空目录 `soak-e8cb04a46`，保证宿主磁盘 ≥3 GiB 安全线以上再启动最终候选 `L04` |

---

## 2. 第 10 节现存施工成果真实核验矩阵

> **关于“本机 10 项接口正常”的实证核查**：`lsof` 证实本机当前**没有任何监听中的秘秘 API 服务**（仅 8765 端口运行一静态预览 `http.server`）；`v18-runtime/receipts/` 下**无任何记录 10 项接口请求/响应的独立回执**，仅在 `vnext18-runtime/receipts/v18_master_ledger.json` 中留有一句摘要 `"live_loopback_http_smoke": "10/10 HTTP 200"`；且宿主环境变量中 `APPLE_*`/`ASC_*`/`GITHUB_*`/`TENCENT_*` 全部为空。因此该说法最多仅对应当时进程内沙盒/静态配置路由的回环 HTTP 200，**不构成产品级或外部联通证据**。

| # | 第 10 节待核功能 | 代码与架构实情 | 前端 / Agent 接线 | 安装版 / 真机 / 外部证据 | 审计裁定（真实状态） |
|---|---|---|---|---|---|
| 1 | **Mimi Life** | [mimi_life.py](../../../deploy/mimi_cli/mimi_life.py)（2,964 行）纯本地 SQLite 沙盒模拟器（7 条硬编码 offer，零外部 HTTP/MCP 调用），且自建平行 DB/注册表并违例设 `fallback_to_computer_use=True` | 路由已挂载，但 Web/Hermes/Mac/iOS/Android **0 调用**，`life-apple-cloud.js` 13 按钮全死 | **无** | `CODE_SANDBOX_ONLY` / `FP04_UNWIRED` / 含架构与政策违例 |
| 2 | **网购** | `native_service_registry.py` 有 `shopify_shop`/`alibaba_1688` 契约但 `_bound_mcp_configs` 为空；`mimi_life.py` 仅 2 条硬编码假商品，无真实只读或下单 MCP 调用 | **0 调用** | **无**（旧 `line7` 仅为本地支付沙盒演示） | `CODE_SANDBOX_ONLY` / 真实只读 MCP 尚未绑定 |
| 3 | **打车** | `native_service_registry.py` 仅 `didi` Tier A 元数据（缺垂直契约）；高德在 `mappers.js:202` 被黑名单屏蔽且全仓 0 代码；`mimi_life.py` 仅假报价与违例 `computer_use` 回退 | **0 调用** | **无** | `METADATA_ONLY` / `WAIT_COMMERCIAL_AUTH` |
| 4 | **Apple 地图** | `fa997087c`+`6c5109624` 补齐了 [Mimi.swift](../../../mac/Mimi.swift) 原生 `MKMapSnapshotter`、[AppleEcosystemBridge.swift](../../../ios/Mimi/AppleEcosystemBridge.swift) 与 [apple-maps-client.js](../../../frontend/web/shared/genui/templates/apple-maps-client.js)（但缺 macOS `maps_route` 且硬编码取消腾讯/Google 地图） | **macOS/iOS WKWebView 已接线**（但用正则劫持聊天且 iOS 主屏 `NativeChatScreen` 无 GenUI） | **有 macOS 实图回执**（`vnext18-runtime/receipts/v18_apple_maps_chat_e2e_acceptance.json` + 3 PNG 确为真实原生瓦片），但检出**右栏加载文字竖排挤压 Bug、合成 `Acknowledged:` 回显、RR01 工程文案泄漏**；iOS 未编译；Web MapKit JS 待 Key | `MACOS_NATIVE_E2E_WITH_BUGS` / `POLICY_CONFLICT` / `IOS_UNBUILT` |
| 5 | **手机支付接力** | [payment_handoff.py](../../../deploy/mimi_cli/payment_handoff.py)（1,884 行）不变量扎实，但 `mac/Mimi.swift` 派发是空壳回显、Android [PaymentHandoffBridge.kt](../../../android/app/src/main/kotlin/com/mimi/android/agent/handoff/PaymentHandoffBridge.kt) 为死代码、iOS 缺 `onContinueUserActivity` 且拒 `weixin://`/`alipays://`、`readback_verifier` 生产从未注册 | **Web 端 0 调用**，`mimi_life.py` 未真正调用 `PaymentHandoffService` | **无真机回执、无跨设备推送、无真实商户回读** | `BACKEND_STATE_MACHINE_ONLY` / 跨端与回读均未闭环 |
| 6 | **Visa Agent Pay** | **未实现**；`payment_sandbox.py:23` 仅一枚举字符串 + Luhn 校验；`~/.agents/skills` 无 `visa/ai`；`d-2-6-visa-portal-https/` 为空目录 | 仅本地沙盒弹窗 | **无**（Portal 产品权限未核验） | `NOT_IMPLEMENTED` / `WAIT_COMMERCIAL_AUTH` |
| 7 | **Mastercard Agent Pay** | **未实现**；连 `PAYMENT_PROVIDERS` 枚举都未收录，仅沙盒卡品牌 Luhn 校验；未装 `@mastercard/developers-mcp` | 仅本地沙盒弹窗 | **无** | `NOT_IMPLEMENTED` / `WAIT_COMMERCIAL_AUTH` |
| 8 | **TestFlight** | `asc v7.10.0` & `xcodes v2.2.1` 已装本机，但本机无 Xcode、0 签名证书、`asc auth` 未登录；`ios/` 从未用 `iphoneos` SDK 编译（仅 `swiftc -parse`）、缺 `.entitlements`；`early_access.py` `asc_cli_inviter=None` | Waitlist SPA 为手动表单（无 OAuth） | **无 `.ipa`、无真机安装回执**（`release/` 下仅 66MB 源码压缩包） | `PREFLIGHT_ONLY` / `WAIT_HOST_XCODE` + `WAIT_APPLE_AUTH` |
| 9 | **Affiliate Gateway** | [affiliate_engine.py](../../../deploy/mimi_cli/affiliate_engine.py)（2,164 行）引擎与四态账本扎实，但与 `mimi_life`/`cloud_onboarding`/`commercial_ops` 割裂成 3 套存储，转链仅朴素 `?aff_id=` 拼接，且前端有 `VERIFIED` 枚举 Bug | **全仓前端与 `mimi_life` 0 调用** | **无开户、无真实推广链接、无外部回执** | `BACKEND_ENGINE_ONLY` / `FP04_UNWIRED` / `UNDECIDED` |
| 10 | **云电脑** | `cloud_onboarding.py` Host-Key 固定扎实，但安装器仅写 `.installed` 占位文件、`environments_store.py` 的 `active_environment_id` 无人消费、启停/运行/桌面帧全为 SQLite 模拟、`pair_cloud_pc` 丢私钥 | 设置 UI 存在但与 Harness/Selkies 断联；`/affiliate/execution_environments` 0 调用 | 仅本地 Lima VM 测试（且 C4/C8 退化）；**无真实远程云主机安装/调度/推流/恢复回执**（`RC03=FAIL`） | `PARTIAL_LOCAL_ONLY` / 远程执行与 Remote/Harness 未接通 |

---

## 3. 防平行架构总收敛蓝图与 P0 安全止血清单

### 3.1 唯一底座收敛架构图（禁止平行子系统）

```mermaid
flowchart TD
    subgraph ClientShell["多端统一交互壳 (macOS / iOS / Android / Web - 冻结 R2 与 4 主题)"]
        Chat["聊天主线程 & 右栏预览 (单 GenUI 渲染器 + HMAC 验签)"]
        CapUI["能力中心 (统一投影 277+ 目录 + 地区过滤 + 自助连接/撤权)"]
        VaultUI["设置 · 本地保险库 (OS Keychain/Keystore + 生物识别)"]
        EnvUI["设置 · 执行环境 (Local / BYO / Cloud 引导 + Selkies 接管)"]
    end

    subgraph Authority["唯一权威底座 (Mimi Core + Harness + Remote + MGRS G01-G14)"]
        Core["唯一 Core Store (SQLite WAL + recovery.py 备份 + 统一停机关闭)"]
        Approval["唯一审批与撤权围栏 (ui26_approvals + HostAuthority + RevocationFence)"]
        Ledger["唯一账本与审计回执 (usage_ledger + action_requests + 幂等对账)"]
        Registry["唯一能力注册表 (NativeServiceRegistry 277+ 增量 + UnifiedPluginGateway)"]
        Router["唯一地区/地图/天气路由 (MapsRoutingService: 腾讯CN + Google境外 + Apple原生 + 高德)"]
        Remote["唯一远程与调度 (RemoteSessionRegistry持久化 + mimi_orchestration GatewayRunner + Selkies)"]
        Privacy["唯一隐私脱敏管线 (PrivacyGateway + MimiVault + 截屏/Memory/日志阻断)"]
    end

    subgraph IsolatedDomains["隔离业务域 (仅做薄适配，零平行权威状态)"]
        Life["Mimi Life 门面 (网购/打车/暂缓外卖 -> 消费 Registry + Router)"]
        PayGW["独立 Mimi Payment Gateway (进程/权限域隔离, 零混合普通MCP)"]
        Handoff["Payment Handoff 协议 (WeChat/Alipay/ApplePay/GooglePay/PayPal/ShopPay + 真实回读)"]
        AffGW["唯一 Affiliate Gateway (统一服务购物/云/出行 + Pure零追踪)"]
    end

    Chat --> Core
    Chat --> Life
    Chat --> PayGW
    CapUI --> Registry
    VaultUI --> Privacy
    EnvUI --> Remote

    Life --> Registry
    Life --> Router
    Life --> Approval
    Life --> PayGW
    Life --> AffGW

    PayGW --> Approval
    PayGW --> Ledger
    PayGW --> Privacy
    PayGW --> Handoff
    PayGW -.->|"官方直连 (mTLS/MLE/OAuth1a/VPP/VI)"| CardNet["Visa VIC / Mastercard Agent Pay"]
    Handoff -.->|"原生唤起/跨端推送 + 真实商户订单回读"| Merchant["第三方商户收银台 / App"]
    AffGW --> Ledger
```

### 3.2 七项平行架构与政策违例强制收敛清单

| 编号 | 现存平行/违例事实（源码实证） | 强制收敛动作（不重写基座，恢复并收敛接线） |
|---|---|---|
| **ARCH-01** | `v18-state/` 分裂 11 个平行 SQLite 库，脱离 Core `recovery.py`，且 [mimi_product_runtime.py](../../../deploy/mimi_cli/mimi_product_runtime.py#L562) 漏关 5 个服务 | 确立 Core `Store` + 明确受管附属库白名单纳入 `recovery.py` 备份/恢复与停机关闭钩子；废除 `mimi_life.sqlite3` 重复支付/审批状态与 `environments_store.py` 假 `env_runs` 表 |
| **ARCH-02** | 3 路地图冲突：`apple_services.py:38` & `mimi_life.py:42` 取消 Google/腾讯地图 vs `maps_routing.py`（腾讯 CN + Google 境外）vs `mappers.js:202` 黑名单屏蔽 `amap` | 废除 `SOLE_FIRST_VERSION_MAP_PROVIDER` 与 `CANCELLED_DUPLICATE_MAP_PROCUREMENT`；统一收归 [maps_routing.py](../../../deploy/mimi_cli/maps_routing.py)（中国内地腾讯/可选高德 + 境外 Google + Apple OS 原生 MapKit 渲染/预览），移除 `target_role/feature.js` 正则劫持 |
| **ARCH-03** | `mimi_life.py:213-453` 对 19 项生活适配器设 `fallback_to_computer_use=True`、收录已排除 `dsh_shopping_mcp`、把 `meituan` 混入外卖 | 彻底移除 Mimi Life 中全部 `computer_use` 回退与 `dsh_shopping_mcp`/`mcp_dealfinder`；分离 `meituan`（本地生活）与 `meituan_waimai`（暂缓外卖）；保持通用 Computer Use 与 Android Phone Agent 独立施工线不变 |
| **ARCH-04** | 能力目录三分裂：`capabilities.py` (13) vs `mimi_life.py::ADAPTER_REGISTRY` (21) vs `native_service_registry.py` (277) | 全部收敛为 [native_service_registry.py](../../../deploy/mimi_cli/native_service_registry.py)（277 项保留 + 增量追加）的单一权威投影，能力中心与 Mimi Life 共用 `UnifiedPluginGateway` 与 `GrantManager` |
| **ARCH-05** | 4 套云电脑状态源：`mimi_environment.py` (Seam-4) vs `environments_store.py` (假运行/假桌面) vs `cloud_onboarding.py` vs `affiliate_engine.py` (静态字典) | 扩展 Seam-4 `mimi_environment.py` 纳管 `local_pc` / `byo_compute` / `commercial_cloud`；让 `active_environment_id` 接入 `mimi_orchestration/gateway.py`；桌面流与人工接管统一走 `SelkiesStreamManager` + `HandoffCoordinator` |
| **ARCH-06** | 3 套腾讯云 CPS 存储（`affiliate_state.sqlite3` / `cloud_onboarding.json` / `commercial_billing.sqlite3`）+ `mimi_life.py` 自建佣金列 | 收口为唯一 `AffiliateEngine`，购物/云/出行出站链接与 Mimi Pure 剥离全走单网关；清理重复 CPS 表 |
| **ARCH-07** | 4 套冲突 ASC API Key 环境变量命名（`APPLE_APP_STORE_CONNECT_*` / `ASC_*` / `APPLE_CONNECT_*` / `APP_STORE_CONNECT_API_KEY_ID`） | 抽离单一凭据解析器（优先 `asc` Keychain / `ASC_*`，兼容旧变量），并在 `early_access.py` 接入真实 `asc` CLI 子进程适配器 |

### 3.3 审计发现的 9 个 P0/P1 安全与逻辑缺陷（Wave 0 必先止血）

| 缺陷 ID | 位置 | 实证问题 | 止血修复要求 |
|---|---|---|---|
| **SEC-01 (P0)** | `payment_sandbox/feature.py:265` & `payment_handoff/feature.py:240` | HTTP 层硬编码 `user_authenticated=True`，完全绕过 Passkey / 生物识别签名校验 | 接入逐笔交易签名校验（绑定 `order_id/origin/amount/currency/nonce/exp`） |
| **SEC-02 (P0)** | `payment_handoff.py:1780-1782` | `resume_after_reconnect` 在商户回读前提前把 `task_resumed=True`、`wpe_paused=False`、`passive_observation_paused=False` | 严格延迟至 `CONFIRMED_PAID` 或显式取消后再解除暂停与恢复任务 |
| **SEC-03 (P0)** | `payment_sandbox/feature.py:291-293` | 未注入对账适配器时默认 lambda 直接返回 `{"status": "SUCCEEDED"}` 假成功 | 改为 fail-closed 返回 `UNKNOWN` / `WAIT_PROVIDER_RECONCILE` |
| **SEC-04 (P0)** | `early_access/feature.py:181-207` & `early_access.py:645` | `_is_admin()` 未配置令牌时**默认返回 `True`（fail-open）**；`apply()` 轻信客户端提交的 `github_id`/`created_at`/`email_verified` | `_is_admin()` 改为 fail-closed (`return False`)；实现服务端 GitHub OAuth callback 与 `/user` 真核验 |
| **SEC-05 (P0)** | `adapters/plugin_gateway/security/vault.py` (`MacOSKeychainBackend`) | 调用 `security -w <master_key>` 将主密钥暴露在进程命令行（`ps` 可窥探） | 改用原生 `SecItem` / Swift helper 或 stdin 交互，严禁 argv 传密钥 |
| **SEC-06 (P0)** | `environments_store.py:545` | `hardware_cvm_attestation_verified` 轻信远端 stdout 文本 `"cvm_attested=1"` | 删除文本快捷判定，强制调用 `AttestationVerifier` 密码学验签 |
| **SEC-07 (P0)** | `android/.../PaymentHandoffBridge.kt:196-209` | 对非 `http/https` 的 `appLinkUrl` 未做 scheme 白名单检查（可注入 `intent:`/`file:`/`javascript:`） | 限制仅允许受控支付 scheme 且绑定官方包名 + SHA-256 签名指纹 |
| **SEC-08 (P1)** | `frontend/web/shared/genui/blocks.js:122` & `validate.mjs:75` | `life-apple-cloud.js` 的 `TransactionApproval`/`PaymentHandoff`/`RefundStatus` 缺少 `host_signature` HMAC 验签 | 补齐与 `commerce-payment.js` 同等的宿主签名校验，防模型伪造支付/退款卡 |
| **SEC-09 (P1)** | `affiliate/feature.py:243,292` & `commercial/feature.js:420` | 普通用户可 POST 写入佣金 `confirm`/`reconcile_settlement`；前端误判 `referralStatus === 'VERIFIED'` 导致合法推广永不显示 | 账本确认/结算收口至 `billing_admin` Ops 角色；前端兼容 `VERIFIED_REFERRAL`/`AUTHORIZED` |

---

## 4. 全部 93 条新增需求全量对账与六分类总表

### 4.0 六类任务汇总统计（严格主分类，总计 93 条）

| 任务类别 | 条目数 | 占比 | 涵盖编号（主分类口径；涉及外部审批/授权的次级门控均在明细表注明） |
|---|---:|---:|---|
| **① 必须施工** | **68** | 73.1% | `LIFE-01..08`(8)、`PAY-01..03,06,11,12`(6)、`HAND-01..08`(8)、`VAULT-01..04,06`(5)、`ECO-01..04,06..10`(9)、`APPLE-04,06..14,16`(11)、`CLOUD-03,05..09`(6)、`AFF-01..06,08,09`(8)、`RELEASE-01..05,07,08`(7) |
| **② 可复用**（含增量补强） | **7** | 7.5% | `PAY-13,14,15`(3)、`VAULT-05`(1)、`APPLE-02`(1)、`RELEASE-09`(1)、`CLOUD-04`(1) |
| **③ 仅需配置** | **3** | 3.2% | `PAY-04,08`(2)、`AFF-07`(1) |
| **④ 商业审批等待** | **4** | 4.3% | `PAY-05,07`(2)、`CLOUD-02`(1)、`RELEASE-06`(1) |
| **⑤ 用户授权等待** | **5** | 5.4% | `ECO-05`(1)、`APPLE-01,03,05`(3)、`RELEASE-10`(1) |
| **⑥ 暂缓调查** | **6** | 6.5% | `LIFE-09`(1)、`PAY-09,10`(2)、`APPLE-15`(1)、`CLOUD-01,10`(2) |
| **合计** | **93** | **100%** | **93 / 93 零遗漏** |

> [!NOTE]
> 部分工程施工项（如 `LIFE-03/04/05/08`、`PAY-02/03/06/11`、`APPLE-09/10`、`RELEASE-04/05`）存在**“工程底座必须施工 + 真实生产联调受商业审批/用户授权门控”**双阶段属性：主分类按**当前工程可立即推进的主导工作**归类，并在“实际阻塞 / 次级门控”列明确标出，确保研发并行施工零空转、生产开关严格 fail-closed。

---

### 4.1 Mimi Life：统一生活服务入口（`LIFE-01` – `LIFE-09`，共 9 条）

| 编号 | 需求摘要 | 主分类 | 次级门控 | 已有实现（真实 vs Mock） | 缺失 / 重复与违例 | 依赖与归属包 | 安装版验收标准 |
|---|---|---|---|---|---|---|---|
| **LIFE-01** | 统一生活服务入口（网购/打车/未来外卖） | **必须施工** | `可复用` (`app.py` 鉴权) | `mimi_life.py`（沙盒模拟）+ `server/features/mimi_life/feature.py`（9 路由已挂） | 缺 Hermes/Core 工具入口与前端调用；平行 `mimi_life.sqlite3` 与 `PINNED_ADAPTERS`；违例 `computer_use` 回退 | `INC-03` (`W20/W17`)；依赖 `ECO-02/06` | 安装版聊天提问购物/打车经统一入口路由，`0` 平行注册表、`0` `computer_use` 回退 |
| **LIFE-02** | 复用统一搜索/商品/订单/支付模型 | **必须施工** | `可复用` (`payment_handoff.py`) | `mimi_life.py` 含自然排序/服务端重算；`payment_handoff.py` 已有 PAY03 但未被调用 | `mimi_life.py` 伪造 `pay03_handoff` 字典且绕过 Core `ui26_approvals`；存在 3 套订单/支付 SQLite | `INC-03` (`W20/W16`)；依赖 `PAY-01`/`HAND-08` | 购物与打车共用统一 Offer/Order DTO，支付接力真走 `PaymentHandoffService` + Core 审批 |
| **LIFE-03** | 对接官方购物服务（Shopify Shop、1688 候选） | **必须施工** | `商业审批等待`(1688) / `用户授权等待`(买家号) | `native_service_registry.py` 有 `shopify_shop`/`alibaba_1688` 契约但未绑定；`mimi_life.py` 仅 2 条假商品 | 缺真实 Shopify Shop MCP 与 1688 UTP MCP 绑定适配；需删 `dsh_shopping_mcp`(`EXCLUDED`) 与 `mcp_dealfinder` | `INC-03` (`W20`)；依赖 `ECO-05`/`LIFE-06` | 境外搜商品命中真实 Shopify Shop MCP（零假库），1688 审批前 fail-closed，结账走官方 PAY03 |
| **LIFE-04** | 对接滴滴官方能力 | **必须施工** | `商业审批等待`(MCP Key) / `用户授权等待` | 仅 `native_service_registry.py:1715` 一行 Tier A 元数据；`mimi_life.py` 假报价+违例回退 | 缺 `VERTICAL_ACTION_CONTRACTS["didi"]`、滴滴官方 MCP 绑定（区分 Beta 跳转 / Pro 叫车取消联系司机） | `INC-03` (`W20`)；依赖 `LIFE-02/06` | 无 Key 时诚实 fail-closed（或经授权走官方 Beta 深链），有 Key 后实测估价→人工审批→真实行程回读/取消 |
| **LIFE-05** | 对接高德官方地图及叫车相关能力 | **必须施工** | `商业审批等待`(高德商业许可与打车合作) | 仅 `native_service_registry.py:280,1728` 元数据；全仓 **0 行高德 API/MCP/打车代码** | 解除 `mappers.js:202` 对 `amap` 黑名单与三方地图冲突；新增高德官方 MCP/REST 及打车独立商业契约 | `INC-03` + `INC-09` (`W20/W23`)；依赖 `APPLE-11` | 与腾讯/Google/Apple 地图统一路由无冲突；未获商业许可 fail-closed，获批后实测 POI/路线/打车卡片 |
| **LIFE-06** | 地区与服务可用性路由 | **必须施工** | `可复用` (`maps_routing.py`) | `maps_routing.py:423` 有成熟中/港澳台/海外地理分类；`mimi_life.py` 用粗糙字符串相等且不传地区时混推京沪+旧金山 | 建统一地区解析器（ISO 国码/城市/经纬度/用户设置），联动 `ECO-04` 区域可用性矩阵 | `INC-03` + `INC-07` (`W20/W22`)；依赖 `ECO-04/08` | 国内查询绝不推荐 Uber/Foodpanda/Grab/Coupang；海外查询绝不推荐滴滴国内/美团/京东外卖 |
| **LIFE-07** | 统一 GenUI 商品/报价/订单/行程/付款卡片 | **必须施工** | `可复用` (`life-apple-cloud.js/.css`) | 25 标签模板+CSS+单测已写，但 `ui26_gu_injection.py` 未注入、`mappers.js` 缺映射、13 按钮全死、无 HMAC 验签 | 补 `mappers.js`、挂载 `[data-lac-action]` 控制器、为交易/审批/支付/退款卡补齐宿主 HMAC 验签 | `INC-03` + `INC-08` (`W17/W16`)；依赖 `SEC-08` | 真实聊天渲染商品/打车/订单/支付卡，按钮可真实触发宿主动作，未签名伪造卡片被 fail-closed 拒收 |
| **LIFE-08** | 订单状态回读、取消、退款及售后入口 | **必须施工** | `商业审批等待` / `用户授权等待` | 仅本地 SQLite 模拟器（`POST /track` 假推进、`sbx-ref-*` 假退款）；**完全缺失售后入口** | 生产禁用假 `POST /track`；对接真实商户订单回读（连 `HAND-08`）、官方取消/退款及商户售后支持直达链接 | `INC-03` + `INC-05` (`W20/W16`)；依赖 `HAND-08` | 无真实回读时诚实显示 `UNVERIFIED/UNKNOWN`；取消走人工确认；每单均有官方售后/订单详情入口 |
| **LIFE-09** | 保留官方外卖接口候选，暂缓专项建设 | **暂缓调查** | `商业审批等待` + 卫生清理(`必须施工`) | `native_service_registry.py` 已分离美团本地生活与美团外卖（`svc_58c2261e`），但缺 Foodpanda/GrabFood/淘宝闪购/京东外卖；`mimi_life.py` 混并美团且挂 `computer_use` | 补齐 6 家外卖候选（`foodpanda`/`grabfood`/`uber_eats`/`meituan_waimai`/`taobao_shangou`/`jd_waimai`）标 `INVESTIGATION_PENDING`；删假外卖 offer 与自动化回退 | `INC-07` (`W20/E02`) | 6 家候选完整落册且美团本地生活/外卖分列；商家 MCP/联盟 API/三方 MCP 均不可标称“消费者可下单”；零假外卖报价 |

---

### 4.2 Visa 与 Mastercard 官方支付直连（`PAY-01` – `PAY-15`，共 15 条）

> **官方事实核实（2026-12）**：① **零 Crossmint**（全仓 `0` 命中）。② **Visa VIC** 通过 `VTS`（网络令牌）+ `TRID` + `VARS`（Agent 注册签名）+ `VPP`（FIDO2 生物识别授权）+ `TAP`（防反爬信任协议）+ `mTLS`/`X-Pay`/`MLE`/`JWE` 运行，经 `Sandbox (sandbox.mcp.visa.com)` → `CTE` 正式认证 → `Production`；香港（HKMA GenA.I. Sandbox++）与韩国（LG Uplus `ixi-O`）均处试点，独立 Agent Provider 进 CTE/生产须商业签约与 PCI 最小化合规。③ **Mastercard Agent Pay** 基于 `MDES Agentic Tokens`（DSRP/DTVC）+ `Agent Registry (KYA)` + `Verifiable Intent (SD-JWT)` + `OAuth 1.0a (RSA-SHA256)` + `JWE`；`@mastercard/developers-mcp` 与 `developers-agent-toolkit` **仅为只读开发文档/规范发现 MCP，并非支付扣款接口**；Agent Connect 面向商户目录暴露且不可假定已覆盖香港/韩国；AP4M 面向高并发 M2M/HTTP 402 微支付。

| 编号 | 需求摘要 | 主分类 | 次级门控 | 已有实现 | 缺失 / 安全缺口 | 依赖与归属包 | 安装版验收标准 |
|---|---|---|---|---|---|---|---|
| **PAY-01** | 自建 `Mimi Payment Gateway` 统一支付网关 | **必须施工** | — | 仅沙盒 `payment_sandbox.py` 挂在 Web 服务内，无独立进程/权限域隔离 | 建独立受限 `Mimi Payment Gateway` 模块/进程，独立密钥域、出站官方域名白名单、与普通 MCP/LLM 物理隔离 | `INC-04` (`W16/W20`, `S05`)；依赖 `VAULT-02` | 普通 MCP 列表不可见任何支付私钥或直付工具；模型直调扣款一律 403 `G12_USER_TAKEOVER_REQUIRED` |
| **PAY-02** | Visa VIC 官方 REST API 适配 | **必须施工** | `商业审批等待` (`PAY-05`) | 仅 `payment_sandbox.py:23` 字符串枚举，0 网络代码 | 实现 mTLS + X-Pay + MLE/JWE + VTS Token 指令 + TAP 签名适配器，`sandbox/cte/prod` 默认 fail-closed | `INC-04` (`W16/W20`)；依赖 `PAY-01/04/05/11` | 无凭据时显式 `WAIT_VISA_SANDBOX_CONFIG`；注入 Visa Sandbox 凭据后实网 mTLS+JWE 往返并落脱敏回执 |
| **PAY-03** | Visa Agent MCP 接入及真实工具清单验证 | **必须施工** | `商业审批等待` (`PAY-05`) | 无（0 `@visa/mcp-client` 代码） | 仅在 Payment Gateway 内部封装 StreamableHTTP Visa Agent MCP，禁止作为普通开放 MCP 暴露给 LLM，拉取真实 `tools/list` 校验 | `INC-04` (`W16/W20`)；依赖 `PAY-01/02/05/12` | 经网关拉取并落盘真实 Visa Agent MCP `tools/list`；无用户 Passkey 审批零出网扣款 |
| **PAY-04** | Visa Developer MCP、官方 Skills 接入施工环境 | **仅需配置** | — | `~/.agents/skills` 与 `~/.codex/config.toml` 均未安装 | 研发环境安装 `npx skills add visa/ai` 与只读文档 MCP `https://sandbox.mcp.visa.com/mcp/doc`（严禁打包进用户 App） | `INC-01` (`W20`)；无外部审批阻塞 | 研发侧可查最新 VIC OpenAPI 规范；核验 App 安装包 `0` 开发期 MCP 残留 |
| **PAY-05** | Visa Agent Provider 注册及 Sandbox 开通 | **商业审批等待** | `用户授权等待`（登录核验） | `d-2-6-visa-portal-https/` 为空目录；Portal 产品权限未登录核验 | 核验 TRID、External App ID、BID、VARS、VTS、VPP、mTLS/MLE/JWE、CTE 认证与 PCI 合规范围；工程侧补环境配置 Schema | `INC-04` (`W16`)；人工/商务主导 | 未持 CTE 认证与 TRID/VARS 凭据时生产开关锁死；获批后白名单账号实测小额认证交易对账 |
| **PAY-06** | Mastercard Agent Pay 官方接口适配 | **必须施工** | `商业审批等待` (`PAY-07`) | `PAYMENT_PROVIDERS` 甚至未列 Mastercard，仅沙盒 Luhn 校验 | 在 Payment Gateway 实现 OAuth 1.0a (RSA-SHA256) + JWKS/JWE + MDES Agentic Token (DSRP/DTVC) 适配器 | `INC-04` (`W16/W20`)；依赖 `PAY-01/07/08/11` | 无凭据 fail-closed `WAIT_MASTERCARD_SANDBOX_CONFIG`；注入 Sandbox `.p12` 后完成 OAuth1a+JWE 往返零密钥泄露 |
| **PAY-07** | Mastercard Agent Registry 注册与认证 | **商业审批等待** | `必须施工`(Verifiable Intent 封装) | 无 KYA 登记，无 Verifiable Intent (SD-JWT) 构造器 | 工程侧实现 Verifiable Intent (SD-JWT) 绑定金额/商户/品类/TTL；商业侧完成 Agent Registry (KYA)、生产报价/初创准入与 APAC 核实 | `INC-04` (`W16`)；依赖 `PAY-06/12/13` | 审批后签发的 SD-JWT 可被验签通过，篡改任意金额/商户字段立即验签失败拒付 |
| **PAY-08** | Mastercard Developers MCP、官方 Skills 接入 | **仅需配置** | — | 未配置 `@mastercard/developers-mcp` 与 `Mastercard/developers-agent-toolkit` | 研发环境安装 `npx skills add Mastercard/developers-agent-toolkit` 与 `npx -y @mastercard/developers-mcp`（只读文档辅助） | `INC-01` (`W20`)；无外部审批阻塞 | 研发侧可调 `get-services-list`/OpenAPI 规范；App 安装包 `0` 开发期 MCP 残留 |
| **PAY-09** | Mastercard Agent Connect 商户聚合评估 | **暂缓调查** | `商业审批等待` | 无 | 调研 Agent Connect 对独立 AI 消费客户端开放政策及香港/韩国实际覆盖，与 Mimi Life 购物模型对齐后再决策 | `INC-04` (`E02/W20`) | 决策前 App 不暴露假入口；产出客观准入与港/韩覆盖评估报告 |
| **PAY-10** | Mastercard Agent Pay for Machines 接入评估 | **暂缓调查** | `商业审批等待` | 无 HTTP 402 或 M2M 微支付代码 | 评估 AP4M 在高并发小额 API/算力采购中的产品价值及港/韩多轨/稳定币监管合规 | `INC-04` (`E02/W16`) | 当前默认关闭零自动扣款；形成合规与硬预算熔断评估结论 |
| **PAY-11** | 银行卡 Tokenization 与凭据生命周期管理 | **必须施工** | `商业审批等待`(真实发卡/VTS/MDES) | `payment_sandbox.py` 内存验卡后丢弃，但 HTTP 曾接收前端明文 PAN/CVV | 建网络 Token 状态机（`PROVISIONING/ACTIVE/SUSPENDED/REVOKED/EXPIRED`）与发卡行事件同步；真实路径严禁后端经手明文 PAN/CVV | `INC-04` (`W16/W14`)；依赖 `PAY-01`/`VAULT-04` | 绑卡后仅存网络 `token_ref` + `last4` + 有效期；磁盘/日志/模型 `0` PAN/CVV；吊销后立即拒付 |
| **PAY-12** | 支付 Passkey、生物识别及逐笔审批 | **必须施工** | `可复用`(`passkey_rp.py`/`LAContext`) | 后端 `passkey_rp.py` 与 Mac/iOS `LAContext` 存在，但 **HTTP 层硬编码 `user_authenticated=True`**、`/passkey/verify` 404、Android 0 生物识别 | 修复 `SEC-01`；将 WebAuthn/生物识别 challenge 与订单哈希绑定；补全 Mac/iOS `ASAuthorization` 与 Android `BiometricPrompt` | `INC-04` + `INC-06` (`W15/W16/W21`)；依赖 `VAULT-02` | Mac/iOS/Android 发起支付审批必弹系统 Touch ID/Face ID/BiometricPrompt；取消则零扣款，篡改金额验签 403 |
| **PAY-13** | 金额/币种/商户/授权期限及防重放校验 | **可复用** | 增量补强(`必须施工`) | `payment_sandbox.py`（明细重算/改价重审/TTL/nonce/KRW-JPY）与 `payment_handoff.py`（持久化 spent nonce/origin 绑定）较扎实 | 补齐单笔/日/月限额、商户白名单、受限 MCC 阻断、完整 ISO 4217 精度表；补齐 `payment_handoff` 漏检 `expires_at` | `INC-04` (`W16`)；依赖 `PAY-01` | 构造改价/过期/重放/超限/跨用户/篡改币种 6 类负例全部 fail-closed 拦截 |
| **PAY-14** | 支付状态、重复扣款防护、退款与争议处理 | **可复用** | 增量补强(`必须施工`) | 11 态支付状态机、`effect_id`/`idempotency_key`、`UNKNOWN` 防重扣、幂等退款已实现；**但有 `SEC-03` 假成功对账漏洞** | 删除假成功对账 lambda；接入真实网络异步对账/Webhook；新增 **争议/拒付（Dispute）** 状态与可验证证据包 | `INC-04` (`W16`)；依赖 `SEC-03` | 超时入 `UNKNOWN` 重复点击零双扣；缺真适配器绝不假成功；退款与争议记录持久化可查 |
| **PAY-15** | 支付品牌图标、绑卡及支付确认 GenUI | **可复用** | 增量补强(`必须施工`) | `commerce-payment.js`（6 签名标签）+ `life-apple-cloud.js` + Visa/Mastercard/银联 PNG 已在仓，但 `resolve.js` 未注册支付 PNG 且把微信/支付宝/Apple Pay 错指 `auth.svg` | 补齐合规品牌图标（核对 `elepay` 商用授权与官方 Brand Guidelines）、接入 `resolve.js`、给 `life-apple-cloud.js` 补 HMAC 验签与点击事件 | `INC-04` + `INC-08` (`W17/W23`)；依赖 `ECO-09`/`SEC-08` | 全品牌图标同源加载无破图、无 `auth.svg` 错配；直付/交接/沙盒标识清晰；伪造卡片拒收 |

---

### 4.3 Payment Handoff：独立于卡组商业审批的原生支付路径（`HAND-01` – `HAND-08`，共 8 条）

| 编号 | 需求摘要 | 主分类 | 次级门控 | 已有实现 | 缺失 / 安全缺陷 | 依赖与归属包 | 安装版验收标准 |
|---|---|---|---|---|---|---|---|
| **HAND-01** | 微信支付官方支付链接及跨设备接力 | **必须施工** | `可复用`(后端协议) | `payment_handoff.py` 已有 `wechat_pay`、`wx.tenpay.com` 重定向规则与原始二维码透传 | iOS `PaymentHandoffBridge.swift:206` 仅放行 `http/https` 拒绝 `weixin://`、`MimiWebView:417` 硬编码 `universalLinksOnly:true`、缺 `LSApplicationQueriesSchemes`；Android 缺 `<queries>` 与 `com.tencent.mm` 指纹接线；商户跳微信官方域易触发 `ORIGIN_MISMATCH` 误拦截；前端缺 QR 图像渲染 | `INC-05` (`W16/W21/W10`)；依赖 `HAND-05/06/08` | 桌面生成真实可扫商户二维码或推手机；手机经用户确认拉起微信支付（未装回退原始收银台）；取消/返回绝不标已付 |
| **HAND-02** | 支付宝官方支付链接及跨设备接力 | **必须施工** | `可复用`(后端协议) | `payment_handoff.py` 已有 `alipay`、`openapi.alipay.com`/`qr.alipay.com` 规则与零永恩托管约束 | 同 `HAND-01`：iOS 放行受控 `alipays://` + `LSApplicationQueriesSchemes`；Android 补 `<queries>` 与 `com.eg.android.AlipayGphone` SHA-256 白名单并修复 `SEC-07`；建立官方支付域白名单防误杀与钓鱼 | `INC-05` (`W16/W21/W10`)；依赖 `HAND-05/06/08` | Mac 扫码/推手机 → 手机拉起支付宝官方 App → 返回秘秘严守 `RETURNED_PENDING_MERCHANT_READBACK` 待回读 |
| **HAND-03** | Apple Pay、Google Pay 商户原生结账 | **必须施工** | — | 仅枚举占位与 `_REDIRECT_RULES` 正则；**0 行 `SFSafariViewController` / Chrome Custom Tabs 代码** | iOS 改用 `SFSafariViewController`/系统 Safari（避免带 `WKUserScript` 的 `WKWebView` 禁用 `ApplePaySession`）；macOS 拉起 Safari/推 iPhone；Android 接 Chrome Custom Tabs，结账期暂停 WPE 观察 | `INC-05` (`W21/W10/W23`)；依赖 `HAND-06/08` | iPhone/Mac/Android 打开测试商户原生结账页正常弹出 Apple Pay / Google Pay 系统面板，返回后经真实回读确认 |
| **HAND-04** | PayPal、Shop Pay 等商户已有支付方式兼容 | **必须施工** | — | 仅 `paypal.svg`/`shopify.svg` 图标；**`PAYMENT_CHANNELS` 与 Swift/Kotlin 枚举完全不含 `paypal`/`shop_pay`** | 全栈新增 `paypal` & `shop_pay` 渠道、官方跳转域白名单（`paypal.com/checkoutnow`、`shop.app/pay`、`pay.shopify.com`）、前端 `payment_handoff` 控制器与 WPE 自动拦截接线 | `INC-05` (`W16/W17`)；依赖 `HAND-01/08` | WPE 命中 PayPal/Shop Pay 结账自动暂停并弹签名接力卡；伪造 `paypal.evil.com` 拦截；完成后真实回读 |
| **HAND-05** | 桌面端向用户手机发送支付请求 | **必须施工** | `商业审批等待`(iOS 后台 APNs 需 `APPLE-13`) | `payment_handoff.py` 仅改 SQLite 状态；`mac/Mimi.swift:1671` **为空壳回显**，未发任何网络/推送；缺设备队列路由 | 复用已配对设备通道（WebSocket/SSE 前台实时 + APNs/FCM 后台唤醒），手机弹确认卡；手机离线/超时自动回落桌面二维码 + 原始收银台 | `INC-05` + `INC-09` (`W13/W16/W21`)；依赖 `CLOUD-08`/`APPLE-13` | Mac 发起“发送到手机”3 秒内配对真机弹出交接确认；断网重试时 Mac 自动回落可扫原商户二维码 |
| **HAND-06** | 手机端支付 App 唤起及返回秘秘 | **必须施工** | `可复用`(Swift/Kotlin Bridge 类) | iOS `MimiApp.swift` 缺 `.onContinueUserActivity` 且 `pendingPaymentHandoff` 仅存内存；Android `PaymentHandoffBridge.kt` **完全未接入 Activity/Manifest**；macOS `build.sh` 未注册 `mimi://` URL Scheme | 补 iOS `onContinueUserActivity` + 持久化待回跳状态抗后台杀进程；Android `MimiPhoneAgentActivity` 接线 `onNewIntent` + Manifest `<intent-filter>`；macOS 注册 `mimi://` 并补全回调参数；新建前端 `payment_handoff/feature.js` | `INC-05` (`W21/W10/W23/W17`)；依赖 `SEC-07` | iOS/Android/macOS 实机唤起支付 App→切回秘秘（含模拟后台被杀冷启），校验单次 nonce 并提交 `/callback`，`canClaimPaid=false` |
| **HAND-07** | 支付超时、取消、断线及恢复 | **必须施工** | `可复用`(WAL & spent nonces) | 持久化防重放与回退机制存在，但存在 **`SEC-02`（提前恢复 WPE/任务）**、缺 `EXPIRED` 状态与 TTL 全入口校验、缺 `/cancel` 路由、前端重启不恢复卡片 | 修复 `SEC-02`；新增 `EXPIRED` 状态与过期扫描；暴露 `/cancel` 路由；客户端冷启/重连自动同步未终结交接卡片 | `INC-05` (`W16/W17`)；依赖 `SEC-02` | 超时自动 `EXPIRED` 拒重派；取消立即 `CANCELLED`；断网/杀进程重启自动恢复待对账卡且绝不重复拉起或误判已付 |
| **HAND-08** | 商户真实订单状态回读 | **必须施工** | `商业审批等待`(部分直连 API) | 严格拒绝把拉起/返回 URL `paid=true`/按钮点击视为已付，但 **`payment_handoff_readback_verifier` 生产从未注册，永远 428** | 实现并注册 `MerchantOrderReadbackVerifier`（优先商户/MCP 官方订单查询 API + 经 origin 强校验的 WPE 只读订单页核验），全字段匹配才迁 `CONFIRMED_PAID` | `INC-05` (`W16/W20/W06`)；依赖 `HAND-06/07` | 伪造 `mimi://...&paid=true` 回跳被无视且真实回读判定未付；真实完成测试商户支付后经商户源核验金额与单号才迁 `CONFIRMED_PAID` |

---

### 4.4 Local Vault：本地凭据与安全存储（`VAULT-01` – `VAULT-06`，共 6 条）

| 编号 | 需求摘要 | 主分类 | 次级门控 | 已有实现 | 缺失 / 安全缺陷 | 依赖与归属包 | 安装版验收标准 |
|---|---|---|---|---|---|---|---|
| **VAULT-01** | 本地密码及账户凭据管理 | **必须施工** | `可复用` (`MimiVault` 1104 行引擎) | `MimiVault` AES-256-GCM + HKDF + 8 维 AAD 极扎实，但 **`mimi_product_runtime.py` 从未实例化**，0 HTTP 路由、0 设置 UI | 在 `ProductRuntime` 挂载单例主机 `MimiVault`、扩展账号凭据 CRUD（读取仅返元数据与 `vault://` 句柄，看明文必经生物识别）、建 `/api/features/vault/*` 与设置页保险库 UI | `INC-06` (`W14/W16/W23`, `S05`)；依赖 `VAULT-02/05` | 安装版新增网站账号密码重启后仍在；磁盘/SQLite/日志 `0` 明文；查看明文必过 Touch ID/Face ID/设备认证 |
| **VAULT-02** | Passkey 与操作系统安全存储集成 | **必须施工** | `可复用`(`passkey_rp.py`) / `用户授权等待`(正式域 AASA) | `passkey_rp.py` 扎实但 **`/api/features/auth/passkey/*` 路由未注册(404)**；`MacOSKeychainBackend` 有 **`SEC-05` `-w` 泄密**；iOS Keychain 缺生物识别 ACL；**Android 0 行 Keystore/Biometric/CredentialManager** | 修 `SEC-05`；补全 `/api/features/auth/passkey/*`；Mac/iOS 接 `ASAuthorization` 与生物识别 ACL；Android 实现 `AndroidKeyStore` + `BiometricPrompt` + `CredentialManager`；严守自有 RP 与第三方站点 Passkey 隔离 | `INC-06` + `INC-09` (`W14/W15/W21/W10`)；依赖 `SEC-05` | Mac 主密钥入 Keychain 且 `ps` 零泄露；iOS/Android 受硬件密钥+生物识别保护；自有 Passkey 配对/认证/吊销闭环，第三方 Passkey 强制用户接管 |
| **VAULT-03** | 本地浏览器凭据安全填充 | **必须施工** | `可复用` (`cookie_import.py`) | `AuthorizedCookieImporter` 与 `PasswordInjectionContract` 已完备（仅单测），但 **`browser_runtime/actions.py:353` 仅存占位字符串未接线** | 在 WPE/Mimi Browser 实现真 `WpeCookieManager`（按 principal/profile 隔离）与宿主直注密码框信道（不走 `type_text` 日志与 LLM 参数），填充期阻断截屏 | `INC-06` (`W14/W06/W08`)；依赖 `VAULT-01/05/06` | 授权后自动填入目标站点密码框登录成功；跨钓鱼域复用句柄返回 `E_GRANT_DENIED`；日志/感知快照/LLM `0` 明文 |
| **VAULT-04** | 银行卡引用、尾号及有效期展示 | **必须施工** | — | `payment_sandbox.py` 仅在订单表存 `last4`；本地 Vault 无卡片元数据模型；`expiry` 被误列敏感拦截键需精细区分 | 建白名单 `CardReferenceRecord`（仅 `card_ref/network/last4/exp_month/exp_year/token_ref/status`），入口与落盘层对 PAN/CVV/PIN 零容忍硬拒；UI 绝不提供存 CVV 或看完整卡号 | `INC-06` (`W14/W16`)；依赖 `VAULT-01/06`、`PAY-11` | 卡片页仅展示品牌+`•••• 4242`+`MM/YY`；提交 `cvv`/`pan` 立即 400 拒绝；全盘扫描 `0` CVV、`0` 完整卡号 |
| **VAULT-05** | 凭据授权、撤销、删除及隔离 | **可复用** | 增量补强(`必须施工`) | 8 维 AAD 隔离、`RevocationFence` 立即清零密文、冷启防复活 tombstone 均已实现 | 接入 `ProductRuntime` 统一 `RevocationFence` 与账号注销整库清理；补用户级“彻底删除元数据+保留不可逆 hash tombstone”与设置页一键撤权 UI | `INC-06` (`W14/W16`, `S05`)；依赖 `VAULT-01/02` | 跨 Profile/跨账号读句柄 100% 403；撤权/删除后在途或下次调用立即 `E_GRANT_REVOKED`，冷启不复活无残留 |
| **VAULT-06** | 防止敏感信息进入模型、录屏、记忆及日志 | **必须施工** | `可复用` (`privacy_gateway`) | `PrivacyGateway` + `payment_sandbox` 脱敏 + WPE/Android 截屏阻断各自存在，但**跨模块断联**：`payment_sandbox/handoff` 暂停位未通知 Selkies/桌面录屏；Mac/iOS 缺窗口隐私保护 | 贯通全局脱敏管线覆盖 LLM 请求/Memory 写入/SSE/本地日志；支付与 Vault 敏感态真实通知 `HandoffCoordinator`/Selkies/桌面捕获暂停；补 Mac `sharingType=.none` / iOS 遮罩 / Android `FLAG_SECURE` | `INC-06` (`W16/W11/W23/W21`, `S05/S04`)；协同 `PG01–10` | 合成金丝雀（Luhn 卡号/CVV/API Key/密码）端到端测试：LLM 请求体/Memory/SSE/磁盘日志 `0` 命中，敏感界面期间截图返回 409 或空帧 |

---

### 4.5 官方 MCP 与开放服务生态（`ECO-01` – `ECO-10`，共 10 条）

> **277 项注册表现状**：[native_service_registry.py](../../../deploy/mimi_cli/native_service_registry.py) 含 **`277` 项**（`Tier A=42, B=25, C=23, D=5, E=162, EXCLUDED=20`）+ `14` 通道 + `10` 垂直契约；但仅 11 个基础字段（`doc_url` 仅 120/277、`auth_spec='待核'` 152/277），且最新实测回执（`vnext18-runtime/receipts/v18_277_services_5state.json`）为 **`REAL_AUTH_VERIFIED=0`、`REAL_CALL_PASS=0`、`EXTERNAL_READBACK_PASS=0`**（`WAIT_AUTH=92, UNAVAILABLE=165, HARD_EXCLUDED=20`）。

| 编号 | 需求摘要 | 主分类 | 次级门控 | 已有实现 | 缺失 / 平行风险 | 依赖与归属包 | 安装版验收标准 |
|---|---|---|---|---|---|---|---|
| **ECO-01** | 复核现有 277 项服务候选 | **必须施工** | Tier E 162 项局部 `暂缓调查` | 277 项注册表 + `BoundedParallelMcpAuditor` + 5 态回执存在 | 修正 Tier E 误标 `official_mcp`/`official_sdk` 膨胀问题（改为 `unverified_candidate`）；规范 `svc_*` 别名；在最终收敛 SHA 重跑 277 处置回执 | `INC-07` (`W20/E02`) | 能力中心与导出目录分母 `≥277`（原 277 零删减），候选/待授权/不可用/已接通严格分层 |
| **ECO-02** | 补充本轮新增官方 MCP/API/SDK/Skill | **必须施工** | 外卖 6 项 `暂缓调查` | 277 基线缺 Apple Maps、WeatherKit、Visa、Mastercard、腾讯云计算、Foodpanda、GrabFood、淘宝闪购、京东外卖 | **仅增量追加（严禁覆盖原 277）**并标注 `record_origin: v18_incremental_20261203`；让 `mimi_life`/`apple_services` 改由单一注册表投影；支付网络执行隔离在 Payment Gateway | `INC-07` (`W20`, `S06`)；依赖 `ECO-01` | 导出含原 277 + 本轮增量项，零重复 ID，外卖标 `INVESTIGATION_PENDING`，地图保留腾讯+Google+Apple+高德 |
| **ECO-03** | 核实官方归属、许可证及商业条款 | **必须施工** | `商业审批等待`(签约类) | 仅自由文本 `scope_notes`/`doc_url`；L11 有 SBOM | 新增结构化必填字段：`official_owner`、`attribution_tier`、`license_spdx`、`commercial_terms_url`、`commercial_resale_allowed`、`commercial_approval_required`、`last_verified_utc`，完成 Tier A–D (95) + 本轮重点服务实证填充 | `INC-07` (`E02/W20`)；依赖 `ECO-01/02` | Schema 校验 100% 覆盖；UI 按字段诚实展示官方/社区徽章与商业条款，零伪造“官方已接通” |
| **ECO-04** | 核实服务国家、地区及账号准入条件 | **必须施工** | `商业审批等待` / `暂缓调查` | 仅二元 `preset`（`cn=188`/`global=89`），无国家码与主体准入字段 | 新增 `supported_regions`（ISO 码 `CN/HK/KR/US/SG/GLOBAL`）、`blocked_regions`、`account_eligibility`（个人/企业/管理员/伙伴）、`oauth_client_type`；逐项核实港/韩/内地/海外准入 | `INC-07` (`E02/E03/W20`)；依赖 `ECO-01..03` | 契约测试覆盖 CN/HK/KR/US/EU 地区与账号资格解析；未核实服务保持 `UNVERIFIED` |
| **ECO-05** | 完成真实服务发现及 `tools/list` 验证 | **用户授权等待** | `可复用`(探针框架) + `商业审批等待` | `CanonicalMcpManager` + `BoundedParallelMcpAuditor`（支持 stdio / streamable_http `initialize -> tools/list`）已就绪 | ① 对真正免鉴权公开官方 MCP（`shopify_shop`、`alibaba_1688` 及开发辅助 MCP）立即跑通真实 `tools/list` 回执；② 92 项 `WAIT_AUTH` 需用户 OAuth/API Key 授权后真测（严禁 mock 或拿 `gh` CLI 冒充 GitHub MCP） | `INC-07` (`W20/T02/T03`)；依赖 `ECO-02` | 安装版执行 `/api/features/plugins/probe` 实测 ≥1 公开官方 MCP + 用户授权后 MCP，展示真实 JSON-RPC `tools/list`，未授权项严格 `WAIT_AUTH` 零假工具 |
| **ECO-06** | 统一 OAuth、API Key、用户授权流程 | **必须施工** | `可复用`(Vault/PKCE) + `用户授权等待` | 存在 `connections/feature.py`（仅 5 源）与 `plugins/feature.py` 两套授权路径；缺通用 MCP OAuth 2.1 + PKCE/DCR 与 API Key 自助输入流 | 收敛至单一 `CredentialBroker` + `MimiVault` + `HostAuthority`；补全通用 MCP OAuth 2.1 + PKCE 回调与安全 API Key 录入（只存 `vault://`，永不回传前端/模型/日志） | `INC-07` + `INC-06` (`W15/W16/W20`, `S05`) | 安装版自助配置 1 个真实 API Key 服务 + 1 个真实 OAuth 服务，重启持久、DOM/日志/Prompt `0` 密钥、撤权即失效 |
| **ECO-07** | 能力中心自助连接、禁用及解除授权 | **必须施工** | `可复用`(13 项切换基础) | `capability-center.js` 仅展 13 预设项，与动态插件面板割裂，未呈现 277+ 目录 | 在不破坏 R2 主导航前提下，由能力中心统一承载 277+ 目录检索、自助连接（官方/自定义 MCP）、启用/禁用（持久化）、断连/撤权（清 `vault://` + 触发 `RevocationFence`），避免每个普通 MCP 独立定制开发 | `INC-07` (`W17/W20/W23`, `S06`)；依赖 `ECO-01/02/06/08` | 安装版 4 主题录屏实测：检索目录→连接→重启保持→禁用（聊天不可调）→重启用→撤权（下次调用 `E_GRANT_REVOKED`） |
| **ECO-08** | 按地区过滤不可用服务 | **必须施工** | `可复用`(二元预设) | 仅 `cn`/`global` 二元切换 | 升级为基于 `ECO-04` + 用户显式可选地区设置（不靠 IP 静默硬锁）的精准过滤，并同步驱动能力中心推荐与 `LIFE-06` 路由 | `INC-07` (`W17/W20/W22`)；依赖 `ECO-04` | 切换 CN/HK/US/KR 实时生效（无需重启），能力中心与聊天推荐均不推当地不可用平台 |
| **ECO-09** | 官方品牌图标、动态 Favicon 及离线素材库 | **必须施工** | `可复用`(84 品牌 SVG + Favicon 代理) | `mcp-service-icon-inventory.json` 277 项中 **211 项 `pending_icon`**；`resolve.js` 未接 `assets/icons/payment/*.png` 致 Visa/Mastercard 退回 `generic.svg` | 将支付 PNG 接入 `resolve.js`；补齐并核验许可证的重点离线品牌图标（Apple/滴滴/高德/1688/美团/饿了么/京东/淘宝/Foodpanda/Grab/Uber/腾讯云/知乎/微信支付/支付宝/Apple Pay/Google Pay）；刷新过时的图标审计回执 | `INC-08` (`W23/W20/E02/T03/T04`) | 断网离线启动安装版 4 主题零破图、零启动外网请求；在线检索未知域动态拉取并缓存 64×64 PNG，拒 SSRF/SVG 脚本 |
| **ECO-10** | 外部服务与 GenUI 渲染、审批机制接线 | **必须施工** | `可复用`(MCP Apps Bridge / GenUI / HostAuthority) | `ui://` MCP Apps 容器与 25+25 GenUI 标签就绪，但普通外部 MCP 工具结果缺 `mappers.js` 映射与统一 `E0–E3` 审批门禁 | 标准外部 MCP 结果经 `mappers.js` 映射到单一 GenUI 渲染器；强制全量外部工具走 `HostAuthority`（`E0/E1` 授权自动、`E2` 内联审批卡、`E3` 强制转 Payment Gateway + 人工接管）+ 独立结果回读 | `INC-08` (`W16/W17/W20`, `S05/S06`)；依赖 `ECO-05/06` | 安装版实测 `ui://` 容器隔离 + 普通外部 MCP 渲染 GenUI + `E2/E3` 审批拒绝 0 副作用、伪造 `model_approved:true` 被拒、同意后单次执行并回读 |

---

### 4.6 苹果开发者生态与全端发行（`APPLE-01` – `APPLE-16`，共 16 条）

> **双机磁盘预算与工具链现实（已实测）**：
> - **当前本机（剩余 7.9–8.0 GiB，96% 满）**：**绝对禁止安装 Xcode**。本机已预装 `xcodes v2.2.1` + **`asc v7.10.0`** + 24 个 `asc-*` skills，继续负责后端/Web 开发、`mac/build.sh` CLT 编译、`asc` 远端触发 Xcode Cloud / TestFlight / Notarization 及耐久测试。
> - **第二台 Mac（剩余 ~50 GiB）磁盘预算**：装 `xcodes` + `asc` (~50 MB) → `xcodes install <Xcode 26.x Apple Silicon> --experimental-unxip`（**仅装 Apple Silicon 版基础 + macOS + `iphoneos` 真机 SDK ≈ 7–8 GiB**；立即删除 `.xip` 或放外接盘；**严禁安装** watchOS/tvOS/visionOS/代码补全 ML 模型/多余模拟器，省下 25–30 GiB）→ 预留 `DerivedData`+单份归档 ~4 GiB → **稳态仍余 ~35–39 GiB**。模拟器单测与 Release 归档/上传主要卸载给 **Xcode Cloud（25 小时/月免费额度）**，仅按 tag/release 分支触发防止空耗。
> - **三方地图融合策略**：在 [maps_routing.py](../../../deploy/mimi_cli/maps_routing.py) 统一路由（不另起平行路由）：**服务端 POI/路线权威保持中国内地腾讯地图（及商业许可后的高德）+ 境外 Google Maps**；在 **iOS/macOS 原生壳**内以零 Key 的 **Apple MapKit** 作为内联原生预览与右栏缩放/图层/路线渲染器及原生跳转选项；Web 端配置 Apple Key 后支持 MapKit JS。
> - **Swift 候选库评审（`APPLE-15`）**：建议**拒绝引入 `DeviceKit` 与 `SFSafeSymbols`**（全仓仅 1 处 `UIDevice.current.name`、4 处 `Image(systemName:)`；引入会拖慢 Xcode Cloud 构建、膨胀 DerivedData 并引入第三方隐私清单，用 15 行 `utsname` + 20 行 typed enum + XCTest 零依赖替代）。

| 编号 | 需求摘要 | 主分类 | 次级门控 | 已有实现 | 缺失 / 阻塞 | 依赖与归属包 | 安装版验收标准 |
|---|---|---|---|---|---|---|---|
| **APPLE-01** | Xcodes 与 Xcode 环境安装 | **用户授权等待** | `仅需配置` | 本机已装 `xcodes v2.2.1`（0 Xcode，本机 8 GiB 禁装） | 在 50 GiB 第二台 Mac 装 `xcodes` + Apple Silicon 精简版 Xcode 26+ 与 `iphoneos` SDK（禁多余平台/模拟器） | `INC-09` (`W21`)；需用户 Apple ID/2FA | 第二台 Mac `xcodebuild -version` ≥ 26、`iphoneos` SDK 与 `devicectl` 可用、安装清理后余盘 ≥ 25 GiB |
| **APPLE-02** | App Store Connect CLI 安装 | **可复用** | `仅需配置`(第二台 Mac) | **本机已装 `~/.local/bin/asc` (`v7.10.0`)** + 24 个 `asc-*` skills | 在第二台 Mac 同步安装 `asc` | `INC-09` (`W21`)；无阻塞 | 双机 `asc --version >= 7.10.0` 且 `asc capabilities --area release` 返回有效 JSON |
| **APPLE-03** | Apple Developer、Xcode、ASC 登录 | **用户授权等待** | — | Apple Developer 账号已开；本地 Keychain 0 凭据、`asc auth` 未登 | 用户本人在第二台 Mac 登录 Xcode Accounts、核认 ASC 协议/Team ID、授权 Xcode Cloud 访问 GitHub | `INC-09` (`W21`)；依赖 `APPLE-01` | Xcode Accounts 显有效 Team；`asc apps list` 授权后返回真实数据；仓库 0 凭据 |
| **APPLE-04** | Bundle ID、App ID、Capabilities 配置 | **必须施工** | `仅需配置`(Portal 注册) | iOS 用 `com.mimi.ios`，macOS 硬编码 `org.mimi.superagent.local`；**0 `.entitlements` 文件** | 新建 iOS & macOS `.entitlements`（APNs/Associated Domains/WeatherKit/Hardened Runtime）；补 `Info.plist` `NSCalendarsFullAccessUsageDescription` 与 `NSSupportsLiveActivities=YES`；核定 `TARGETED_DEVICE_FAMILY`（iPad）与 macOS 正式 Bundle ID | `INC-09` (`W21/W23`)；依赖 `APPLE-03/06` | `asc bundle-ids list` 与产物 `codesign -d --entitlements -`、`plutil` 100% 匹配 |
| **APPLE-05** | 签名证书及 Provisioning Profiles | **用户授权等待** | `仅需配置` | 本机 `0 valid codesigning identities`、0 Profiles | iOS 配 Development/Distribution 证书与 Profiles；**用户本人在 Portal 签发 macOS `Developer ID Application` 证书**（ASC API 不支持创建）并入打包机 Keychain | `INC-09` (`W21/W23`)；依赖 `APPLE-03/04` | 打包机检出有效 `Apple Distribution` 与 `Developer ID Application` 身份且根证书链干净 |
| **APPLE-06** | ASC API Key 安全配置 | **必须施工** | `用户授权等待`(下载 `.p8`) | 4 套冲突环境变量命名，无任何 `.p8` 配置 | 收敛 4 套 env 变量为单一解析器（`ARCH-07`）；用户生成 `.p8` (`chmod 600`) 执行 `asc auth login` 入 Keychain 并配 CI Secret | `INC-09` (`W21/W24`)；依赖 `APPLE-02/03` | `asc auth doctor` 全绿、`asc apps list` 成功；全仓与日志零 `.p8`/私钥泄露 |
| **APPLE-07** | Xcode Cloud 与现有 CI 对接 | **必须施工** | `用户授权等待`(首次 GitHub App 授权) | `ios/ci_scripts/ci_post_clone.sh` 已双仓兼容；`.github/workflows/ios-testflight.yml` 仍用过时 `macos-15`+`altool` | 创建受控 Xcode Cloud Workflow（仅按 tag/release 触发，严控 25h/月免费额度）；将 `ios-testflight.yml` 与 `testflight_local.sh` 从 `altool` 迁至 `asc builds upload` / `asc xcode-cloud run` | `INC-09` (`W21/W24`)；依赖 `APPLE-01/03/04/06` | `asc xcode-cloud run --wait` 返回 `SUCCEEDED`，产物含完整 `WebAssets` 与正确构建号，留存月度时长消耗回执 |
| **APPLE-08** | iOS 真机编译及安装 | **必须施工** | `用户授权等待`(iPhone USB 信任) | 15 个 Swift 文件**从未用 `iphoneos` SDK 编译**（仅 `swiftc -parse`） | 在第二台 Mac / Xcode Cloud 完成首次真实 `xcodebuild archive -sdk iphoneos` 排错与 `bundle_assets.sh` 验证；真机安装并跑通 `IOS01–IOS07` | `INC-09` (`W21`)；依赖 `APPLE-01/04/05` | 固定 SHA 零错编译归档；真机安装启动登录 HTTPS 宿主完成流式对话/附件/深链/4 主题，留真机截图+日志+SHA256 |
| **APPLE-09** | TestFlight 构建上传及测试资格管理 | **必须施工** | `商业审批等待`(仅外部 Beta Review) | `early_access.py` 有队列逻辑但 `asc_cli_inviter=None` | 实现 `early_access.py` 真实 `asc testflight testers invite` 适配器；上传 Release IPA 轮询至 `VALID`；建内部组 `Mimi Internal Alpha`（外测另走 Beta Review）；修正 `release/` 产物为真 `.ipa`+`SHA256SUMS` | `INC-09` + `INC-13` (`W21/W24`)；依赖 `APPLE-06..08` | `asc builds list` 示 `VALID`；真实 iPhone 经 TestFlight 安装升级（`IOS08/09`）；受控邮箱收真实邀请并回读状态 |
| **APPLE-10** | macOS 签名、公证及发行包 | **必须施工** | `用户授权等待`(`APPLE-05` 证书) | `mac/build.sh` 可产 arm64 `Mimi.app`，但为 `ad-hoc`、0 entitlements、`notarized=false`、`v0.1`、缺 `mimi://` plist 注册 | 改造 `mac/build.sh`：正式 Bundle ID、版本号、`CFBundleURLTypes`、macOS `.entitlements`、Hardened Runtime `--options runtime --timestamp`、接入 `asc notarization` 打包/公证/装订/校验 | `INC-09` (`W23/W24`)；依赖 `APPLE-04..06` | `codesign --verify --deep --strict` + `spctl -a -vvv` 报 `Notarized Developer ID` + `stapler validate` 通过；洁净路径双击无拦截且 Secure Enclave `hardware_attested_storage: true` |
| **APPLE-11** | MapKit / Apple Maps 集成 | **必须施工** | `仅需配置`(Web MapKit JS Key) | `fa997087c`/`6c5109624` 已有 macOS 快照 E2E，但硬编码取消腾讯/Google 地图、正则劫持对话、缺 macOS `maps_route`、右栏 CSS 挤压 | 消除 `ARCH-02` 冲突并入 `MapsRoutingService` 统一三方路由；删正则劫持接 Core 工具；补 macOS `maps_route`、`mappers.js` `apple_maps` 与右栏加载状态 CSS 修复 | `INC-09` + `INC-08` (`W23/W21/W17`)；依赖 `ARCH-02` | macOS/iOS 真实对话：国内腾讯/海外 Google 权威 + Apple 原生 MapKit 预览/右栏缩放/路线正常，无文字挤压与工程文案泄漏 |
| **APPLE-12** | WeatherKit 集成 | **必须施工** | `仅需配置`(Portal WeatherKit Key) | `apple_services.py` 已有 ES256 WeatherKit REST 客户端，但 **`mappers.js:195` 把 `weather` 列入黑名单**且未注册 Agent 工具 | 解禁 `mappers.js` 天气工具；与腾讯/Google/彩云天气收敛为单一天气路由接 Hermes 工具；配 WeatherKit Service ID + entitlement | `INC-09` (`W20/W17/W21`)；依赖 `APPLE-04/06` | 配置真实 WeatherKit 凭据后返回真实 Apple 天气（非 mock）渲染 `<Weather>`/`<HourlyForecast>`/`<DailyForecast>`，缺凭据诚实回退既有源 |
| **APPLE-13** | APNs 与跨设备通知、支付接力 | **必须施工** | `仅需配置`(APNs `.p8` & HTTPS AASA) | 仅本地通知 `NotificationManager.swift`；`mac/Mimi.swift` 支付接力无远端推送 | iOS `MimiApp.swift` 补 `UIApplicationDelegateAdaptor`（注册 APNs Token/点击深链）与 `.onContinueUserActivity`；服务端建 APNs HTTP/2 ES256 发送器+设备 Token 绑定表；按需建 Widget Extension 承载 Live Activity | `INC-09` + `INC-05` (`W21/W13/W16`)；依赖 `APPLE-04/06/08`、`HAND-05` | 真机收远端推送点回会话（`IOS06`）；Mac 发起 PAY03 → iPhone 收到唤醒推送 → 返回严守 `RETURNED_PENDING_MERCHANT_READBACK` |
| **APPLE-14** | Passkey、Keychain 等系统安全能力 | **必须施工** | `仅需配置`(AASA & 正式签名) | 后端 `MimiPasskeyRP` 就绪；iOS/macOS 无 `ASAuthorization` 原生客户端；macOS 仍读明文 `local-password` | Mac/iOS 接 `ASAuthorizationPlatformPublicKeyCredentialProvider` 对接 `MimiPasskeyRP`；配 `webcredentials:<domain>`；`AppleKeychainVaultBridge` 接 Vault；macOS 废明文 `local-password` 改 Keychain + SE 签名 | `INC-09` + `INC-06` (`W14/W15/W21/W23`)；依赖 `APPLE-04/05/08/10`、`VAULT-02` | 真机 Face ID/Touch ID 完成硬件 Passkey 注册/登录/吊销，零明文落盘，macOS SE 探针返回 `true`，第三方 Passkey 强制用户接管 |
| **APPLE-15** | DeviceKit、SFSafeSymbols 等候选复用评估 | **暂缓调查** | *(建议零依赖原生替代)* | `ios/` 零第三方 SPM 依赖（全仓仅 1 处 `UIDevice`、4 处 `Image(systemName:)`） | 无需引入这两个 SPM 包；在 `APPLE-08` 按需以 ~15 行 `utsname` + ~20 行 `MimiSymbol` 枚举+XCTest 替代 | `INC-09` (`W21`) | `Mimi.xcodeproj` 维持零冗余 SPM，不增 Xcode Cloud 耗时、50 GiB 磁盘占用与第三方隐私清单 |
| **APPLE-16** | 苹果原生地图、天气及支付 GenUI 验收 | **必须施工** | — | 仅 1 份 macOS Apple Maps 静态快照回执；**iOS 默认首屏 `NativeChatScreen.swift` 无 GenUI** | 打通 iOS 主聊天对地图/天气/支付接力 GenUI 渲染；在公证 macOS + TestFlight 真机完成真实模型（非 `Acknowledged:` 回显）地图/天气/PAY03 四主题+无障碍端到端验收 | `INC-09` + `INC-13` (`T04/W21/W23`)；依赖 `APPLE-08..13` | 双端安装版产出独立证据包（截图+录屏+JSON telemetry+SHA256+真实后端回读日志），0 UI 裁切、0 伪造状态 |

---

### 4.7 云电脑与用户自带执行环境（`CLOUD-01` – `CLOUD-10`，共 10 条）

> **产品线事实澄清**：① **腾讯云虚拟桌面为 CVD（Cloud Virtual Desktop）**；“无影云电脑（EDS）”是**阿里云**产品，严禁混淆。② 腾讯云国内 CPS 推广计划**仅限实名个人主账号**（企业/代理商禁申，主推 Lighthouse/CVM 新客现金首购 20%~35%，不含续费与代金券，CVD 需核实当期返佣目录）；国际站为独立体系（Invite & Earn ~10% 代金券，Referral/Reseller Partner 面向企业）。③ 现存代码已严格区分商业推广与自营算力（`self_rented=False`、`zero_server_reselling=True`），但必须把 **4 套割裂的云电脑实现** 收敛到唯一 Seam-4 + `mimi_orchestration` + `Selkies`。

| 编号 | 需求摘要 | 主分类 | 次级门控 | 已有实现 | 缺失 / 平行与安全缺陷 | 依赖与归属包 | 安装版验收标准 |
|---|---|---|---|---|---|---|---|
| **CLOUD-01** | 腾讯云官方云电脑及云主机产品调查 | **暂缓调查** | *(基础调研已在规划期完成，CVD 实测待确认)* | `cloud_onboarding.py:359` 仅含 `cvm`/`lighthouse`，缺 `cvd` 云桌面区分；`affiliate_engine.py` 仅单条静态 `cvm.s5.small2` | 补充 CVD（含 Linux/SSH 开放度、按量关机关机停计费与 CPS 目录资格）与 Lighthouse/CVM 对比文档，不把普通 CVM 标为机密计算 | `INC-10` (`E02/W09`) | 产出核实后的腾讯云 CVD/Lighthouse/CVM 产品能力与适用性对照表；客户端绝不出现虚构价格或“无影”错标 |
| **CLOUD-02** | 腾讯云账号与推广计划接入条件 | **商业审批等待** | `用户授权等待`（个人实名 vs 企业主体拍板） | `cloud_onboarding.py:563` 已建 `personal_cps`（实名个人）与 `enterprise_partner` 双轨校验 | 待用户拍板运营主体（个人实名仅申国内个人 CPS；企业主体走渠道伙伴，二者互斥）并核验国际站资格 | `INC-11` (`W24`)；依赖 `AFF-03/09` | 审批与主体确立前严格保持 `WAIT_REFERRAL`，严禁个人冒充企业合作或伪造推广码 |
| **CLOUD-03** | 秘秘客户端云电脑开通入口 | **必须施工** | `商业审批等待`(iOS `WAIT_APPLE_REVIEW_CONFIRMATION`) | `/api/features/commercial/cloud-advisor` 与设置中心选购 UI 存在，但存在 **`SEC-09`（`VERIFIED` 枚举 Bug）** 且三套 CPS 存储割裂 | 修 `SEC-09`；统一走 `AffiliateEngine` 读取；显式标明「用户直购云商、非秘秘自营/转售」并同屏提供无返佣直达+BYO 入口；iOS 默认隐藏 (`ios_cloud_promo_enabled=False`)；接通购买后直跳 BYO SSH 导入 | `INC-10` + `INC-11` (`W22/W23/W24`)；依赖 `AFF-01` | macOS 安装版清晰区分推广/无返佣/BYO，开 Pure 后推广位消失；iOS 审核前零第三方云推广入口 |
| **CLOUD-04** | 推广链接及归因参数 | **可复用** | `用户授权等待`(真实专属链接注入) | `cloud_onboarding.py:444-560`（防劫持/开放重定向/域名校验）与 `affiliate_engine.py`（79 追踪参数剥离）已完备 | 消除 3 套重复 CPS 存储，统一收敛至 `AFF-01`/`AFF-04` 唯一网关与账本 | `INC-11` (`W24`)；依赖 `AFF-01/04` | 伪造重定向 URL 被 fail-closed 拦截；开启 Pure 后出站链接 0 追踪参数、0 归因 Cookie、0 后台跳转 |
| **CLOUD-05** | 用户自带服务器及执行环境配置 | **必须施工** | `可复用`(SSH Host-Key 固定与回滚清单) | `cloud_onboarding.py` Host-Key 固定 (`StrictHostKeyChecking=yes`) 扎实，但 **安装器仅写 `.installed` 占位文件**，`start/stop` 仅改 SQLite | 复用 `deploy/mimi_cli/{install,update,uninstall}.py` 与 `vps/systemd/` 实现真实远程 Mimi Remote/WPE/Selkies 部署、健康探针 (`/api/health`)、真启停与原子回滚；扩展 Seam-4 `mimi_environment.py` 支持 `remote_host`/`cloud_vm` | `INC-10` (`W09/W22`, `S02`) | 导入测试 Linux VPS：错 Host-Key 必拒→真部署 Mimi 守护进程并返回 PID/`/api/health`→真启停→回滚仅清 `owned_paths` |
| **CLOUD-06** | 云电脑与现有 Remote、Harness 接线 | **必须施工** | — | `environments_store.py:375` `active_environment_id` **无人消费**；`mimi_orchestration/gateway.py:1487` 仅认本地目录；自建假 `env_runs` 表 | 废除假 `env_runs`；将统一环境目录的 `active_environment_id` 接入 `target_role` + `mimi_orchestration` `GatewayRunner` 远程执行口；任务级环境锁定防静默回退本机 | `INC-10` (`W09/W13/W22`, `S02`)；依赖 `CLOUD-05/08` | 安装版选配对远程 BYO/云主机在聊天发真实任务，验证于远端执行（回读远端 `hostname`/文件），切 UI 环境不漂移在途任务 |
| **CLOUD-07** | 跨设备执行、断线恢复及人工接管 | **必须施工** | `可复用`(`Selkies`/`HandoffCoordinator`/`SessionDB`) | `environments_store.py` 远程桌面帧与断线重连全为 SQLite 模拟；`settings_center/render.js` 仅文本坐标输入框 | 废除 `environments_store` 假帧/回显，统一桥接 `SelkiesStreamManager` + `BrowserHostService` + `HandoffCoordinator` + `SessionDB` + SSE `Last-Event-ID` 断点续传；无头主机诚实报 `GUI_UNSUPPORTED_HEADLESS` | `INC-10` (`W11/W12/W13`, `S04`)；依赖 `CLOUD-05/06` | 远端跑 60s 任务→强杀客户端/断网 20s→重连补全全部真实输出不中断；GUI 远端主机可实时看流、点「人工接管」清指针输入密码（零落日志）再交还 Agent |
| **CLOUD-08** | 用户云电脑凭据安全管理 | **必须施工** | `可复用`(`DeviceAttestationRegistry`) | `environments_store.py:658` **丢弃临时私钥**；`app.py` `RemoteSessionRegistry._tokens` 仅存内存重启丢失且与 `DeviceAttestationRegistry` 脱节 | 修伪配对为真双端 challenge-response（私钥留 Keychain/Vault）；持久化 `RemoteSessionRegistry` 并与 `DeviceAttestationRegistry` 共享撤权围栏；SSH 凭据纳入 Vault 权限边界 | `INC-10` + `INC-06` (`W13/W14/W16`, `S05`) | 真双端配对（重放旧 nonce 必拒）、传明文私钥 400 拒且零落盘、宿主重启配对不丢、撤销设备立即 `401 AUTH_RETIRED` 永不复活 |
| **CLOUD-09** | 云电脑用量及成本展示 | **必须施工** | `用户授权等待`(云商实时账单 API 可选) | 已有官方 T0 vs BYOK 分账 UI；执行环境页 `0` 资源占用/时长/成本展示 | 接入远端探针实时 CPU/内存/磁盘与会话运行时长，并三方分账展示（官方 T0 vs BYOK vs 用户直付云商）；无云商只读账单 Key 时诚实标注“未接入实时账单”绝不编造金额 | `INC-10` (`W22/W24`)；依赖 `CLOUD-05` | 设置页与账单页真实显示远端探针资源占用与挂接时长，明确标示云主机费直付云商不扣 T0 余额 |
| **CLOUD-10** | 云电脑隔离及 Confidential VM 后续演进 | **暂缓调查** | 紧急安全修复(`必须施工` `SEC-06`) | `mac_confidential.py` 四级诚实分类与 `AttestationVerifier` 契约完备；但 **`environments_store.py:545` 轻信 stdout `"cvm_attested=1"`** | 立即修复 `SEC-06`（删文本快捷信任）；真实 AMD SEV-SNP / Intel TDX 云主机硬件证明链因成本与 `WAIT_HOST` 暂缓实机上线 | `INC-10` (`W14/W09`)；依赖 `SEC-06` | 普通 VPS 即使伪造 stdout `"cvm_attested=1"` 仍强制降级 `GENERIC_VPS`/`UNVERIFIED`，绝不点亮硬件机密徽章 |

---

### 4.8 商业推广与 Affiliate Gateway（`AFF-01` – `AFF-09`，共 9 条）

> **商业选型保留声明（`UNDECIDED`）**：所有推广平台的**首发接入范围、个人 vs 企业运营主体与优先级均未拍板**，技术底座默认 fail-closed（`WAIT_COMMERCIAL_AUTH`/`WAIT_REFERRAL`），确保免费开源 BYOK 与无返佣直达 100% 独立可用。

| 编号 | 需求摘要 | 主分类 | 次级门控 | 已有实现 | 缺失 / 缺陷 | 依赖与归属包 | 安装版验收标准 |
|---|---|---|---|---|---|---|---|
| **AFF-01** | 统一 Affiliate Gateway | **必须施工** | `可复用`(引擎核心) | `affiliate_engine.py`（2,164 行）+ `affiliate/feature.py` 已存在，但 **全仓前端与 `mimi_life.py` 0 调用**，且存在 3 套 CPS 存储 | 购物（`mimi_life`）、云电脑（`cloud_onboarding`）、打车全部收口至唯一 `AffiliateEngine`；加入 `mimi_product_runtime.py` 停机关闭清单 | `INC-11` (`W24/W20`)；依赖 `ARCH-06` | 购物/云/出行出站链接与 Mimi Pure 剥离全经单一 `AffiliateEngine`，零第二套推广后台或 CPS 存储 |
| **AFF-02** | 官方推广平台完整候选目录 | **必须施工** | — | 已注册 21 项（18 具名 + 3 预留），但遗漏 `shopify_affiliate/collabs`、`partnerstack`、`aliexpress`、`1688_fenxiaoke`、`didi_cps`、`amap_ride_cps`、`meituan_union`、`eleme_cps`、`fliggy_cps`、`grab_affiliate`、`alibaba_cloud_cps`、`tencent_cloud_intl`/`cvd` | 补全官方候选目录并修正 `uber`/`ubereats`（实为 Impact 托管 CPA）；保留完整候选池而非仅留少数已筛项 | `INC-11` (`W24/E02`)；依赖 `AFF-01` | `GET /api/features/affiliate/programs` 返回完整对齐目录，未批项全部 `WAIT_COMMERCIAL_AUTH` |
| **AFF-03** | 个人开发者与企业申请条件分类 | **必须施工** | `用户授权等待`(主体拍板) | 现有 spec 缺少结构化主体资格/流量门槛/押金/税务分类字段 | 在 `AffiliateProgramSpec` 补齐 `entity_eligibility`（`individual_only` / `enterprise_only` / `both` / `enterprise_for_high_api`）、资质/流量/API 门槛元数据，支撑按主体自动筛查 | `INC-11` (`W24/E02`)；依赖 `AFF-02` | 目录接口与运营看板准确区分个人可申 vs 必须企业资质（如美团/1688 企业独占、腾讯云国内个人 CPS 个人独占） |
| **AFF-04** | 推广链接及归因参数管理 | **必须施工** | `可复用`(防劫持/Pure 剥离) | URL 校验、79 追踪参数剥离与幂等归因 token 扎实，但 **转链仅朴素 `?aff_id=` 拼接**（对淘宝/京东/拼多多/Awin/CJ/Impact/美团/滴滴无效） | 抽离可插拔 `LinkTransformAdapter`（参数拼装型 vs 官方签名 API 转链型），并对官方跳转域（`s.click.taobao.com`/`u.jd.com`/`awin1.com` 等）做白名单安全校验 | `INC-11` (`W24`)；依赖 `AFF-01/02` | 沙箱测试验证 ≥1 参数型 + ≥1 API 签名型转链闭环；未配凭据退回干净无参原链；Pure 模式 0 追踪参数 |
| **AFF-05** | 客户端官方推广跳转 | **必须施工** | — | 前端 `0` 调用 `/api/features/affiliate/*`；`life-apple-cloud.js` 商业卡片按钮无事件处理器；存在 `official_services.py` 禁广面与 GenUI 展示面策略冲突 | 厘清展示面规则（自然对话/研究结果禁插广，仅限用户主动选购/设置白名单表面）；接入前端控制器，点击前绝不自动打开或后台跳转 | `INC-11` (`W17/W23/W24`)；依赖 `AFF-01/08` | 安装版主动选购页点击跳转走官方显式外链，抓包证实零后台静默跳转与零强制劫持 |
| **AFF-06** | 佣金、订单及结算数据接口 | **必须施工** | `可复用`(SQLite 四态账本) + `商业审批等待` | 四态账本（`ESTIMATED/CONFIRMED/SETTLED_PAID/CLAWED_BACK`）与微单位整数计算扎实，但 **`affiliate/feature.py` 未限 Ops 角色（`SEC-09`）** 且缺外部 Webhook/报表轮询适配器 | 修复 `SEC-09`（确认/结算/冲正收口至 `billing_admin` 或验签 Webhook）；合并 3 处 CPS 回执；预留 S2S Postback 与报表拉取适配器接口 | `INC-11` (`W24/W16`)；依赖 `SEC-09` | 普通用户调写账本 403；`billing_admin`/验签回调完成 4 态流转与冲正，估佣绝不混入已结算总额 |
| **AFF-07** | 地区及推广资格路由 | **仅需配置** | `商业审批等待`(iOS 审核确认) | `route_eligible_programs` 与 `ios_cloud_promo_enabled=False`、`OfficialServicesConfigStore` 版本化开关已具备 | 按确定后的主体类型与目标地区配置白名单路由规则及远程开关，保持“用户显式关闭永远优先” | `INC-11` (`W24`)；依赖 `AFF-03/09` | 切 CN/US/KR/SG 与 macOS/iOS 验证仅返回合法已批渠道；服务端开开关绝不覆盖用户关闭/Pure 态 |
| **AFF-08** | 推广关系披露及用户选择权 | **必须施工** | `可复用`(`Mimi Pure`) | `AffiliateDisclosure` 模板与 `Mimi Pure` 存在，但未接线且受 `SEC-09` 枚举 Bug 影响 | 修 `SEC-09`；所有含推广外链必同屏披露「可能获得佣金」并提供同等显著的「纯无返佣直达」选项；确保自然排序 100% 不受佣金率影响 | `INC-11` (`W17/W23/W24`)；依赖 `AFF-01/05` | 安装版同屏见双链与披露文案；一键关商业推荐或启用 Pure 后推广全消失、自然排序不变且跨 OTA 保持 |
| **AFF-09** | 外部平台开户和审批状态管理 | **必须施工** | `商业审批等待` + `用户授权等待`(首发拍板) | `program_auth_configs` 仅布尔 `approved: 0/1`，无状态机与 Ops 管理入口 | 扩展审批状态机（`NOT_APPLIED`/`APPLIED`/`IN_REVIEW`/`WAIT_COMMERCIAL_AUTH`/`APPROVED`/`REJECTED`/`SUSPENDED` + 主体/复审时间），接入 `mimi_cli ops` 与 Vault Secret 引用 | `INC-11` (`W24/W14`)；依赖 `AFF-01/02` | `mimi_cli ops` 可查全量候选审批看板；任一未获批网络在安装版 100% 静默降级无返佣官网直达，零报错 |

#### 客观可行性、接入成本与收益分析矩阵（供用户商业拍板，首发范围 `UNDECIDED`）

| 类别 | 官方平台 / 网络 | 个人 vs 企业申请条件 | 工程接入成本 | 收益与风控特征 | 客观评估（首发待拍板） |
|---|---|---|---|---|---|
| **云算力（国内）** | **腾讯云推广者 CPS**（Lighthouse/CVM；CVD 待核目录） | **仅限实名个人主账号**（企业/代理商禁申；企业走渠道伙伴） | **低**（官方专属链接配置+Ops 对账） | 新客现金首购 **20%–35%**（单笔封顶、无续费、严查同人） | 个人主体高性价比首选；国际站为独立 ~10% 代金券/企业伙伴体系 |
| **云算力（备选）** | **阿里云云大使 / AWS APN** | 阿里云个人可申；**AWS 无个人现金 CPS**（强企业 APN B2B） | 阿里低 / AWS 高 | 阿里首购 20%–35%；AWS 非点击 CPS | AWS 仅做中立 BYO 支持，不适合轻联盟网关 |
| **国际综合联盟** | **Impact.com / Awin / CJ** | 个人与企业均可（税表 W-9/W-8BEN；Awin 需 \$1/€1/£1 可退验证押金；品牌逐个审批） | **中**（免费官方 REST API + S2S Postback） | 覆盖海量欧美零售、SaaS、**Shopify Affiliate**、**Uber/Uber Eats**（CPA）；CPS 1%–15%+ | **国际最高复用度**：一套 Impact+Awin API 覆盖购物/SaaS/出行 |
| **国际 SaaS** | **PartnerStack** | 个人创作者与企业均可 | **中**（Partner API + Webhook） | B2B SaaS **15%–30%** 首年/周期高佣 | 若开 SaaS 推荐频道 ROI 最高 |
| **国际电商直连** | **Amazon / eBay / AliExpress / Rakuten** | 个人/企业均可；**Amazon Creators API 需 30 天 ≥10 笔成交**且严禁缓存/AI 训练；Rakuten 个人冷启拒审高 | 低~高（Amazon 合规红线最严） | Amazon 1%–10%（24h 窗）；eBay 1%–4%；AliExpress 最高 9%+ | 建议先 AliExpress/eBay 或走 Impact，审慎评估 Amazon AI 条款风险 |
| **国内电商** | **淘宝联盟（阿里妈妈）/ 京东联盟 / 多多进宝 / 1688 分销客** | 淘宝/多多个人可申基础；**京东高阶 API、1688 分销客强要求企业资质** | **中~高**（均需官方签名转链 API） | 1%–50%；**接淘宝联盟可顺带低成本覆盖高德打车 + 飞猪** | 国内购物基石；个人主体优先淘宝/多多，企业主体补京东高阶 |
| **国内出行/本地生活** | **美团联盟 / 滴滴联盟 / 高德打车 / 飞猪** | **美团官方仅支持企业主体**；滴滴官方直连倾向企业；高德/飞猪借阿里妈妈个人可入 | **中~高**（H5/DeepLink/小程序转链，桌面归因弱） | 高德 ~3% CPS+拉新；美团 2%–10% | 无企业主体不可直连美团官方；严禁接入灰产二次聚合 |

---

### 4.9 官网、内测与最终发布（`RELEASE-01` – `RELEASE-10`，共 10 条）

| 编号 | 需求摘要 | 主分类 | 次级门控 | 已有实现 | 缺失 / 缺陷 | 依赖与归属包 | 安装版验收标准 |
|---|---|---|---|---|---|---|---|
| **RELEASE-01** | 官网与内测申请入口 | **必须施工** | `仅需配置`(`MIMI_SITE_BASE_URL`) + `用户授权等待`(法务/隐私主体) | `frontend/website/` 8 页 3 语 SPA 已建；但 `/docs` 所列自部署命令 **`python3 -m deploy.mimi_cli.install/doctor` 无 `__main__` 静默失效**、公开导航暴露 `/admin`、页面含大量 `WAIT_*`/`UI26 宿主`/`pleasehold` 工程文案 | 修自部署命令为真实可执行入口；撤下公开 `/admin` 导航；按 RR01–RR04 清理工程文案并补齐隐私/支持/删号路径；跑通 3 语×2 主题×移动端/桌面端真浏览器视觉验收 | `INC-12` (`W24/W23`)；依赖 `RELEASE-02` | 真浏览器渲染 8 页×3 语×深浅色零 `WAIT_*`/工程文案；`/docs` 命令洁净 Shell 可执行；匿名不可达 `/admin` |
| **RELEASE-02** | GitHub OAuth 与邮箱验证 | **必须施工** | `仅需配置`(GitHub OAuth Client ID/Secret) | `begin_github_oauth()` 生成随机 `state` 未持久化；**无 `/oauth/callback`**，`apply()` 轻信客户端提交的 `github_id`/`created_at`/`email_verified`（`SEC-04`） | 实现状态持久化 + `/oauth/callback` + 服务端换 token 调 GitHub `/user` & `/user/emails` 权威核验；拆分公网匿名路由与本地宿主鉴权路由 | `INC-12` (`W24/W15`)；依赖 `SEC-04` | 匿名浏览器走通真 GitHub OAuth，服务端拉取真实注册满 90 天与已验邮箱，伪造请求体被拒绝 |
| **RELEASE-03** | 内测资格及用户管理 | **必须施工** | `商业审批等待`(真实发 TestFlight 邀请) | SQLite WAL 队列/限流/审计与 90 天分流逻辑扎实，但 **`_is_admin()` 默认 fail-open (`SEC-04`)** 且 `asc_cli_inviter=None` | 修复 `_is_admin()` 为 fail-closed；接线 `APPLE-09` 真实 `asc testflight testers invite` 子进程适配器；加独立管理员后台鉴权 | `INC-12` + `INC-09` (`W24/W21`)；依赖 `SEC-04`/`APPLE-09` | 未配管理员密钥或普通用户访 `/review`/`/invite_batch` 必 403；管理员批准后经 `asc` 发真实受控邀请（零公开 TestFlight 链接） |
| **RELEASE-04** | GitHub 安装包与 TestFlight 分发 | **必须施工** | `商业审批等待`(公证 & TestFlight) + `用户授权等待`(公开发布授权) | `release/` 含 ad-hoc `Mimi.app` + 66MB 源码包（非 `.ipa`）；`audit_public_export.py` 与 `mimi-pure` 模板就绪 | 产出最终冻结 SHA 的公证 macOS `.dmg`/`.zip`、TestFlight 有效 `.ipa`、Android 签名 `.apk`（若纳首发）、`SHA256SUMS.txt`、更新 CycloneDX SBOM 与 `audit_public_export.py` 脱敏校验 | `INC-13` (`W24/W21/W23`)；依赖 `APPLE-09/10`、`RELEASE-09` | 制品 SHA256 全匹配冻结双仓 SHA，脱敏审计 `0` 隐私/私钥泄漏；`mimi-pure` 安装/OTA/卸载 `BZ04` 闭环 |
| **RELEASE-05** | macOS、iOS、Android、Web 全端验收 | **必须施工** | `用户授权等待`(真机与是否以 Android 阻 Alpha 拍板) | macOS 39 截图滞后于 `ab68506df`；iOS 未真编；Android 缺 Gradle Wrapper、SDK/真机与 PAY03 接线；Web 仅局部单测 | 补齐 Android Gradle Wrapper + `PaymentHandoffBridge` 接线 + 签名配置；在最终候选 SHA 重跑 macOS（公证安装版+真实模型+RR01 零漏）、iOS TestFlight 真机（`IOS01–10`）、Web 3 语与 Android 真机（`A01–12`，或按拍板诚实标记 `WAIT_HOST`） | `INC-13` (`T04/W23/W21/W10`)；依赖 `APPLE-16`/`RELEASE-01` | 四端（或拍板范围）独立验收包绑定同一冻结 SHA，含真实模型交互、4 主题、冷启/OTA/回滚与无障碍录屏截图 |
| **RELEASE-06** | 外部服务开户、注册和授权清单 | **商业审批等待** | `用户授权等待`(登录/2FA/签约) | 全部外部门控 fail-closed 机制存在，但跨苹果/Visa/Mastercard/GitHub/腾讯云/联盟/277 服务分散在多份文档 | 维护单一动态签核台账（见第 6.1 节），跟踪每项开户/认证/权限实测状态，严禁把“账号已开”等同于“具体产品权限已开通” | `INC-14` (`T0/E03`) | 每次发布评审前输出带时间戳与实测凭证状态的外部准入台账，未过项在客户端 100% 诚实 fail-closed |
| **RELEASE-07** | 官方品牌图标及服务展示核验 | **必须施工** | — | 277 图标清单 211 项待补、支付品牌图标错指 `auth.svg`、`v18_mcp_brand_icon_audit.json` 滞后于旧 SHA `648add0b8` | 联合 `ECO-09`/`PAY-15`/`RELEASE-01` 完成最终安装版图标离线加载、动态 Favicon 缓存、4 主题对比度及服务展示文案（零伪造已接通、零工程词）全量复核 | `INC-08` + `INC-13` (`T04/W23`)；依赖 `ECO-09`/`PAY-15` | `T04` 独立核验回执：离线 0 破图、在线 Favicon 64×64 PNG 缓存与安全拒收、服务状态徽章与后端真值 100% 一致 |
| **RELEASE-08** | 支付外链、手机接力及真实订单验收 | **必须施工** | `用户授权等待`(真实小额测试支付授权) | 目前仅有本地沙盒单元测试，0 真机支付接力、0 真实商户订单回读 | 在安装版 Mac + 真机 iPhone/Android 上跑通真实测试商户：微信/支付宝/Apple Pay/PayPal 接力 → 故意取消/伪造 `paid=true` 验拒 → 真实小额支付 → 商户真实订单回读转 `CONFIRMED_PAID`（若 Visa/MC Sandbox 到位则同步验收沙盒直付） | `INC-05` + `INC-13` (`T03/T04/W16`)；依赖 `HAND-01..08`、`PAY-12` | `T03`+`T04` 双签证据包（含录屏、防截屏验证、回读原始脱敏日志、0 明文卡号/CVV 扫描证明） |
| **RELEASE-09** | 双仓版本、依赖、发布包一致性 | **可复用** | 增量补强(`必须施工`) | `v18-plan-int@6c5109624` ↔ `v18-plan-paired@a20a3c62` 实测 `paired-verify` PASS（5,977 文件 0 漂移） | 推进并统一旧工作树（`assisthub-vnext18` / `mimi-superagent-vnext18`）；修 `sync_paired_v18.py` 硬编码分支名；刷新 `v18_master_ledger.json` 顶层 SHA 与最终 `paired-verify` / `verify_sources.py` / 本地双仓全量 CI 回执 | `INC-13` (`W24/T0`, `S07`) | 最终冻结 SHA 上 `paired-verify` `ok:true`（0 偏差/0 泄漏）、`verify_sources.py` PASS、双仓依赖锁与 `release-manifest.json` 哈希一致 |
| **RELEASE-10** | 安装版证据及正式发布阻塞清单 | **用户授权等待** | `必须施工`(69 门控 & `L04` 收口) + `商业审批等待` | 69 门控当前 `39 PASS / 4 FAIL / 18 UNVERIFIED / 8 OTHER` (`promotion_ok=false`)；`terra_xhigh` 裁决 `BLOCK`；两旧 SHA soak WPE 退化且缺最终 SHA `L04` | ① 修 4 个 FAIL（`RC03`/`BZ07`/`BZ13`/`BZ15`）与 WPE C4/C8 退化及 C8 统计漏报；② 清理 4 个僵尸 `node` 进程；③ 在最终冻结 SHA 独立跑满真实 24h/72h `L04` soak；④ 汇总最终阻塞清单，严格分层 `CODE_INTEGRATED` ≠ `RC_ACCEPTED` ≠ `PRODUCTION_ACCEPTED`，待用户显式签字放行 | `INC-14` (`T0/T01..T04/W04/W24`)；依赖全量前序包 | 最终候选 SHA 69 门控 `0 FAIL`、真实 `L04` ≥ 24h/72h 健康回执、`terra_xhigh` 升级放行、双仓制品+证据+阻塞清单完整呈交用户拍板 |

---

## 5. 增量施工包收敛设计、并行波次与验收治理

为避免把 93 条信息拆成 93 个碎片任务导致架构撕裂，本规划将其收敛为 **14 个高内聚增量施工包（`INC-01`–`INC-14`）**，全部挂载至现有 `W01–W24` / `L01–L12` / `HA01–HA24` 体系，严守单主接缝（`S01–S07`）与文件级写集互斥规则：

### 5.1 14 个增量施工包与现有 VNext18 映射总表

| 增量包 | 名称与核心目标 | 覆盖条目 | 挂载既有线 / W 包 / 接缝 | 负责与核验席位 | 前置依赖 | 可并行组 | 证据落盘路径 (`~/Dev/vnext18-runtime/`) |
|---|---|---|---|---|---|---|---|
| **INC-01** | 开发期官方工具链配置与主机卫生止血（Visa/MC 只读开发 MCP+Skills、清僵尸 `node` 与孤儿 SSH、保护运行中 Core soak） | `PAY-04`, `PAY-08` + 主机止血 | `L08/L12` / `W20/W04` / `S01` | `T0` + `W20`（主机清理需确认） | 无 | **Wave 0** | `receipts/v18_inc01_dev_tools_and_host_hygiene.json` |
| **INC-02** | P0 安全止血与政策违例清零（`SEC-01..09`、`ARCH-01..03`：除 `computer_use` 回退、除地图取消硬编码、修 fail-open/假对账/提前解暂停/Keychain argv/CVM 文本伪认） | 横切 `LIFE/PAY/HAND/VAULT/APPLE/CLOUD/AFF/RELEASE` 全部 P0 缺陷 | `L06/L11` / `W16/W14/W20` / `S05` | `W16` 主责、`T03` 否决复核 | 无 | **Wave 0**（最高优） | `receipts/v18_inc02_security_policy_hardening.json` |
| **INC-03** | Mimi Life 架构收敛与首批官方生活服务接入（去平行 DB/注册表、接 `NativeServiceRegistry`+`PaymentHandoff`+Core 审批、首接真实公开 Shopify Shop MCP、高德/滴滴契约与地区路由） | `LIFE-01..08` | `L07/L06` / `W20/W17` / `S06` | `W20` + `W17`、`T02/T03` 复核 | `INC-02`, `INC-07` | **Wave 1** | `receipts/v18_inc03_mimi_life_convergence.json` |
| **INC-04** | 独立 `Mimi Payment Gateway` 与 Visa/Mastercard 直付协议基建（物理隔离边界、mTLS/MLE/JWE、OAuth1a/MDES/Verifiable Intent、Token 状态机、MCC/限额/争议、默认 fail-closed） | `PAY-01..03, 05..07, 09..15` | `L11/L07` / `W16/W20` / `S05` | `W16` 主责、`E02` 规范、`T03` 否决 | `INC-01`, `INC-02`, `INC-06` | **Wave 1**（协议栈）→ **Wave 3**（实网） | `receipts/v18_inc04_payment_gateway.json` |
| **INC-05** | Payment Handoff 全端闭环与真实商户订单回读（补 PayPal/Shop Pay、官方支付域白名单、iOS/Android/macOS 唤起回跳与 QR、真桌面→手机中继、注册真实 `MerchantOrderReadbackVerifier`、前端控制器） | `HAND-01..08`, `RELEASE-08` | `L09/L11` / `W16/W21/W10/W17` / `S05/S07` | `W16` + `W21` + `W10`、`T03/T04` 复核 | `INC-02` | **Wave 1**（本机/前端）→ **Wave 2**（真机） | `receipts/v18_inc05_payment_handoff_e2e.json` + `acceptance/v18-inc05-handoff/` |
| **INC-06** | Local Vault 接入运行时、OS 硬件存储、Passkey 与防泄密闭环（挂载 `MimiVault` + UI、补 Passkey 路由、Android Keystore/Biometric、WPE 安全填密、卡片只存引用/尾号/有效期、全局截屏/Memory/日志脱敏） | `VAULT-01..06` | `L11/L07` / `W14/W15/W16` / `S05` | `W14` + `W15`、`T03` 渗透复核 | `INC-02` | **Wave 1** | `receipts/v18_inc06_local_vault_security.json` |
| **INC-07** | 277+ 官方服务注册表重构、统一授权与能力中心自助化（原 277 保留+增量追加+外卖 6 项暂缓、结构化归属/条款/国别/资格、统一 OAuth/API Key、能力中心自助连接/禁用/撤权/地区过滤、公开 MCP 实测 `tools/list`） | `ECO-01..08`, `LIFE-09` | `L07/L06` / `W20/W17/W15` / `S06/S05` | `W20` + `E02` + `W17`、`T02/T03` 复核 | `INC-02` | **Wave 1** | `receipts/v18_inc07_eco_277_plus_registry.json` |
| **INC-08** | 官方品牌图标库、三方地图/生活 GenUI 接线与统一 `E0–E3` 审批渲染（支付 PNG 入 `resolve.js`、补重点离线图标、`mappers.js` + `[data-lac-action]` + HMAC 验签、修 Apple Maps 右栏 CSS 挤压） | `ECO-09`, `ECO-10`, `LIFE-07`, `PAY-15`, `RELEASE-07` | `L06/L09` / `W17/W23/W16` / `S06` | `W17` + `W23`、`T03/T04` 视觉+安全复核 | `INC-02`, `INC-07` | **Wave 1** | `receipts/v18_inc08_icons_genui_approval.json` + `acceptance/v18-inc08-ui/` |
| **INC-09** | 苹果生态代码前置准备 + 第二台 50 GB Mac 原生编译/签名/TestFlight/公证/APNs/WeatherKit/MapKit（先做代码收口与 4 套 ASC 变量收敛，待用户登 Apple/Xcode 后打通真机 TestFlight 与 macOS 公证） | `APPLE-01..16` | `L09/L10` / `W21/W23/W24` / `S07` | `W21` + `W23`、`T04` 真机复核 | `INC-02`（代码先）；`APPLE-01/03/05`（签名后） | **Wave 1**（代码）→ **Wave 2**（双机/真机） | `receipts/v18_inc09_apple_testflight_notarization.json` + `acceptance/v18-inc09-apple/` |
| **INC-10** | 云电脑与 BYO Compute 主干收敛（扩 Seam-4、真实远端安装与启停、接 `mimi_orchestration` 调度与 `SessionDB` 断线续传、接 `Selkies`/`Handoff` 远程桌面、修伪配对与持久撤权、用量/成本三方分账、CVM 暂缓） | `CLOUD-01, 03, 05..10` | `L03/L05/L08` / `W09/W11/W13/W22` / `S02/S04` | `W09` + `W13` + `W11`、`T02/T03` 复核 | `INC-02`, `INC-06` | **Wave 1**（收敛）→ **Wave 2**（测试 VPS 实测） | `receipts/v18_inc10_cloud_byo_e2e.json` + `acceptance/v18-inc10-cloud/` |
| **INC-11** | 统一 Affiliate Gateway 收敛与商业合规底座（三套 CPS 合一、`mimi_life` 接入、补完整候选与主体分类、可插拔签名转链适配器、审批状态机与 Ops 权限收紧、全默认 fail-closed） | `AFF-01..09`, `CLOUD-02, 04` | `L08/L10` / `W24/W17` / `S07` | `W24` + `E02`、`T03` 复核 | `INC-02` | **Wave 1**（底座）→ **Wave 3**（拍板后灰度） | `receipts/v18_inc11_affiliate_gateway.json` |
| **INC-12** | 官网产品化、真实 GitHub OAuth 邮箱验证与内测管理闭环（修 `/docs` 失效命令、清 RR01 工程词、撤公开 `/admin`、服务端 OAuth `/user` 核验、接真 `asc` 邀请器） | `RELEASE-01..03` | `L10/L08` / `W24/W15/W23` / `S07` | `W24` + `W15`、`T03/T04` 复核 | `INC-02`, `INC-09`(邀请器) | **Wave 1**（代码）→ **Wave 2**（OAuth 配置） | `receipts/v18_inc12_website_early_access.json` + `acceptance/v18-inc12-web/` |
| **INC-13** | 双仓最终一致、全端（macOS/iOS/Android/Web）安装版验收与分发打包（统一旧工作树、参数化 `sync_paired_v18.py`、补 Android Gradle Wrapper、公证包/TestFlight/Pure 脱敏包+全端真实模型验收） | `RELEASE-04, 05, 07, 08, 09` | `L09/L10` / `W24/W23/W21/W10` / `S07` | `W24` + `T04` 独立验收 | `INC-03..12` 冻结候选 | **Wave 2 / Wave 3** | `receipts/v18_inc13_dual_repo_and_platform_acceptance.json` + `acceptance/v18-inc13-rc/` |
| **INC-14** | 原有 69 门控 4 FAIL 修复、WPE C4/C8 并发根修、最终 SHA 24h/72h `L04` 真实耐久测试与发布放行阻塞清单 | `RELEASE-06, 10` + 原 `L12`/`HA01–24` | `L12/L04/L05` / `W04/W06/W24` / `S01/S03` | `T0` + `W04/W06` + `T01..T04` 终审 | `INC-13` 冻结候选 SHA | **Wave 3（最终收口）** | `receipts/closure-<final_sha>/v18_full_closure_gates_report.json` + `soak-<final_sha>/` |

### 5.2 并行编排原则与波次推进图

```mermaid
flowchart LR
    W0["Wave 0 · 立即止血<br/>INC-01 开发工具/主机卫生<br/>INC-02 P0安全与政策违例清零"]
    W1A["Wave 1 · 并行轨道 A (核心底座)<br/>INC-06 Local Vault & 脱敏<br/>INC-07 277+注册表与能力中心<br/>INC-08 图标/GenUI/审批接线"]
    W1B["Wave 1 · 并行轨道 B (垂直与支付)<br/>INC-03 Mimi Life 收敛<br/>INC-04 Payment Gateway 协议栈<br/>INC-05 Payment Handoff 前端/协议"]
    W1C["Wave 1 · 并行轨道 C (平台与分发)<br/>INC-09 Apple 代码前置/变量收敛<br/>INC-10 云电脑主干收敛<br/>INC-11 Affiliate 单网关收敛<br/>INC-12 官网/OAuth/内测修复"]
    W2["Wave 2 · 凭据与真机联调<br/>第二台50GB Mac装Xcode 26 & 签名<br/>TestFlight/macOS公证/APNs/Passkey<br/>测试VPS远端闭环 & 真实商户接力回读"]
    W3["Wave 3 · 最终冻结、耐久与商业灰度<br/>INC-13 双仓零漂移 & 全端安装版验收<br/>INC-14 69门控清FAIL + WPE根修 + 24h/72h L04<br/>商业审批获批项灰度开放 & 用户发布签核"]

    W0 --> W1A
    W0 --> W1B
    W0 --> W1C
    W1A --> W2
    W1B --> W2
    W1C --> W2
    W2 --> W3
```

- **写集互斥与防冲突铁律**：
  - 凡涉及共享文件（`frontend/server/app.py`、`mimi_product_runtime.py`、`native_service_registry.py`、`frontend/web/shell/main.js`、`mappers.js`、`sources.lock.json`），由 `T0` 按接缝 `S01–S07` 顺序切片合入，严禁并行同改一文件。
  - **独立反证不可省略**：任何实现方不得自批验收；安全/隐私/支付/撤权须经 `T03` 否决权复核；UI/图标/安装版/真机截图须经 `T04` 独立验收（拒绝合成 `Acknowledged:` 回显、拒绝 Web 390px 冒充真机、拒绝 `swiftc -parse` 冒充 `.ipa`、拒绝虚拟日冒充 `L04`）。

---

## 6. 需用户本人操作清单与保留未决的商业选型

### 6.1 需用户本人完成的专属操作清单（登录 / 2FA / 签约 / 付费 / 真实交易授权）

> [!IMPORTANT]
> 以下所有凭据、验证码、`.p8` 私钥与银行卡信息**严禁粘贴进对话或提交进 Git 仓库**，均由用户本人在对应系统 Keychain / 官方控制台 / 真机直接操作。**除 Wave 2/3 外，Wave 0 与 Wave 1 全部工程收敛均可零等待立即并行推进。**

| 阶段 | 领域 | 需用户本人操作事项 | 操作方式与安全红线 | 解除阻塞的条目 |
|---|---|---|---|---|
| **立即可做（运维确认）** | 本机健康 | 确认是否授权清理本机 4 个占用 380% CPU 的僵尸 `node` 进程（`58019/58173/58198/58240`）、孤儿 Lima SSH 与空目录 `soak-e8cb04a46` | 不碰活跃 `soak-2fb0d0def` / `soak-ade1bbd7f` Core 守护进程 | `INC-01`、`INC-14` |
| **Wave 2 前置** | 苹果生态（第二台 50 GB Mac） | ① 在 50 GB 第二台 Mac 安装 `xcodes` 并登录 Apple ID + 2FA 安装精简版 Xcode 26 Apple Silicon（仅 `iphoneos` SDK）；② 在 Xcode Settings → Accounts 登录 Team；③ 一次性授权 Xcode Cloud 连接 GitHub 仓库 | 绝不在当前 8 GB 本机装 Xcode；禁装 watchOS/tvOS/visionOS/多余模拟器 | `APPLE-01/03/07/08` |
| **Wave 2 前置** | 苹果 Portal / ASC | ① 确认正式 Bundle ID（iOS / macOS）与生产 HTTPS 域名（Associated Domains / AASA / Passkey RP ID）；② 创建 ASC Team API Key (`.p8`) 并在本机运行 `asc auth login` 入 Keychain；③ 在 Portal 手动签发 **Developer ID Application** 证书导入打包机 Keychain；④ 开通 MapKit JS / WeatherKit / APNs 凭据 | 私钥仅存 Keychain 与受控 CI Secrets，`chmod 600`，零入库 | `APPLE-04..06, 09..14` |
| **Wave 2** | 官网与内测 | 确定生产域名 `MIMI_SITE_BASE_URL`、法务主体名/支持邮箱/隐私政策链接（RR04），并创建 GitHub OAuth App 注入 Client ID/Secret | 生产配置走环境变量/Vault | `RELEASE-01..03` |
| **Wave 2** | 真机实测 | ① USB 信任连接测试 iPhone 安装调试版与接受 TestFlight 内部组邀请；② 如需 Android 实机验收，提供 Android 12+/14+ 真机与 SDK 主机；③ 授权 1 台测试 Linux VPS 供 BYO 真实部署/推流/断线恢复验收；④ 授权 1 笔极小额真实测试商户支付以验收 `HAND-01..08` 回读闭环 | 仅小额受控测试商户；永恩零资金托管 | `APPLE-08/09/16`、`CLOUD-05..07`、`HAND-01..08`、`RELEASE-05/08` |
| **Wave 2/3（按需）** | 外部 OAuth / API Key | 为个人需实测的官方服务（如 Google 六件套、Notion、飞书、GitHub MCP、高德/腾讯地图、彩云天气等）在能力中心完成本人 OAuth 登录或 API Key 填入 | 统一经 `MimiVault` 存 `vault://` 句柄 | `ECO-05/06/07` |
| **Wave 3（商业准入）** | Visa / Mastercard 直付 | ① 登录已开通的 Visa / Mastercard 开发者后台**核验具体产品权限**（目前本地 `d-2-6-visa-portal-https/` 为空）；② Visa：提交 Agent Provider 申请、确认 TRID / External App ID / BID / VARS / VTS / VPP / mTLS / MLE / CTE 认证、PCI 合规与商业合同；③ Mastercard：确认 Agent Registry (KYA)、Tokenization、Verifiable Intent、Sandbox `.p12`、生产报价与初创准入条件 | 未持正式认证与合同前生产开关强制锁死 | `PAY-02/03/05/06/07/11` |
| **Wave 3（商业准入）** | 生活服务伙伴 & 联盟开户 | 若决定开通：提交 1688 UTP、滴滴 MCP（Beta/Pro）、高德商业地图与打车许可申请；按拍板主体向腾讯云 CPS（实名个人或企业渠道）及选定联盟网络提交 KYC/税表/收款账户开户 | 未获批前全线保持 `WAIT_COMMERCIAL_AUTH` / `WAIT_REFERRAL` | `LIFE-03/04/05`、`CLOUD-02/04`、`AFF-07/08/09`、`RELEASE-06` |
| **Wave 3 终审** | 正式发布放行 | 审阅最终候选 SHA 的 69 门控报告、24h/72h `L04` 耐久回执与全端安装版证据后，显式批准合并 `main`、公开发布仓库/`mimi-pure` 或外部 TestFlight Beta Review 提交 | `CODE_INTEGRATED` ≠ `RC_ACCEPTED` ≠ `PRODUCTION_ACCEPTED` | `RELEASE-04/09/10` |

### 6.2 保留未决的商业与产品选型（`UNDECIDED`，绝不擅自认定）

| 序号 | 未决事项 | 可选方向与关键权衡 | 当前工程默认策略（防阻塞） |
|---|---|---|---|
| **DEC-01** | **运营主体形态与首批商业推广范围（`AFF-09`/`CLOUD-02`）** | **A. 零商业依赖首发**（纯免费 BYOK + 自部署 + 无返佣直达，最快上线）；<br>**B. 个人实名主体起步**（可即申腾讯云国内个人 CPS、淘宝联盟基础/高德/飞猪、多多进宝、Impact/Awin/AliExpress，但无法直连美团/1688/京东高阶 API）；<br>**C. 企业主体起步**（可直连美团/京东高阶/1688/腾讯云企业伙伴，但不能申腾讯云国内个人 CPS） | 全部商业推广通道默认 fail-closed (`WAIT_REFERRAL` / `WAIT_COMMERCIAL_AUTH`)，先完成 `INC-11` 单网关收敛 |
| **DEC-02** | **GenUI 商业卡片展示面边界（`AFF-05`/`CLOUD-03`）** | `official_services.py` 禁止在 `chat`/`genui`/`research`/`task_result` 插广，而 `life-apple-cloud.js` 新增了 `AffiliateDisclosure`/`ServerCompare`。需拍板：**仅允许在设置/云选购中心展示**，还是**允许在用户主动发起购物/云比价工具卡片中展示**（保持自然对话零广告） | 暂保持自然对话绝对零广告，仅在主动选购/设置白名单表面按 Pure 状态控制 |
| **DEC-03** | **Android 端是否阻塞首轮公开 Alpha（`RELEASE-05`）** | 本机无 Android SDK 与真机（`A01–12` 全 `NOT_RUN`）。需确认首轮内测是否以 **macOS（公证）+ iOS（TestFlight）+ Web** 先行，Android 标 `Experimental / WAIT_HOST` 另批验收 | 工程侧补齐 Gradle Wrapper 与 `PaymentHandoffBridge` 接线，实机门控诚实标 `WAIT_HOST` |
| **DEC-04** | **Mastercard Agent Connect / AP4M & Visa/MC 商业签约主体与地区优先级** | 港/韩/美主体与监管沙盒选择影响 Visa CTE / Mastercard KYA 排期；Agent Connect 对港/韩覆盖与 AP4M 监管均未定论 | `PAY-09`/`PAY-10` 保持 `暂缓调查`；直付协议栈先基于 Sandbox 规范建设 |
| **DEC-05** | **iPad 支持（`TARGETED_DEVICE_FAMILY`）与苹果正式域名/法务主体** | `project.pbxproj` 当前为 `1`（仅 iPhone），但 `Info.plist` 与 `TESTFLIGHT.md` `IOS07` 含 iPad；另需定 iOS/macOS 正式 Bundle ID、官网域名及隐私页法务实体 | 先保留清晰配置占位（零硬编码域名或虚构实体），待确认后即注入 `APPLE-04` 与 `RELEASE-01` |

---

> **下一步**：请审阅以上《VNext18 统一增量施工规划》。若你确认上述收敛架构、Wave 0 安全与政策止血优先级（含是否授权先清理 4 个失控占用 380% CPU 的僵尸 `node` 进程）及对 `DEC-01`–`DEC-05` 的倾向，我将即可按波次并行启动施工，并继续保持现存耐久测试不受干扰。
