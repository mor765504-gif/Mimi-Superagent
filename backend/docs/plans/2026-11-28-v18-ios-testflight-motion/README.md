# V18 · iOS TestFlight & Motion / 移动端交付与交互体验收敛

> **实际启动入口：[START.md](START.md)**。总范围见 [MASTER_CONTROL.md](MASTER_CONTROL.md)，32席逐包准入、写集与共享接缝见 [WORK_PACKAGES.md](WORK_PACKAGES.md)，滚动集成、独立验收与回滚见 [INTEGRATION.md](INTEGRATION.md)。2026-11-28 最终版 VNext18 采用 32 个建议逻辑席位（1 T0=C0 秘秘 + 24 W + 3 E + 4 T），覆盖统一 GPT 主控、自主开发与维护、Browser/Computer Use/VM/Vault、GenUI、个人环境迁移、脑爆与学习、iOS、双主题、动效和上架准备。本页为移动端细化合同，M01–M08 映射到总计划 W 包，不另起一套席位/账本。执行环境见 [EXECUTION_RUNTIME.md](EXECUTION_RUNTIME.md)，综合验收见 [V18_ACCEPTANCE.md](V18_ACCEPTANCE.md)。所有新增实施和验收仍 NOT_RUN。

日期 2026-11-28。状态 PLANNED / NOT_RUN。用户要求准备秘秘 TestFlight 版，并在下一阶段落实截图中的九类动效。优先交付可在本人手机实际使用的内部测试版，不等待全部视觉增强完成。与 T0 自维护工程并行，不取消 V17R 可靠性门禁。

## 0. 固定依据与实际缺口

- 开发仓 AssistHub #478：`e252817c36253128622a8606dd32c2b31810a947`，集成分支 integration/v17r-harness-reliability-20261127。配对发布候选 Mimi-Superagent #26。T0=C0 统一主控规划 AssistHub #479 `245e0d5719d3ce35250d0d032f840af5a3ba449f`，尚未实施，不把该文档分支当作运行态。
- [根 AGENTS](../../../AGENTS.md)、[NEXT](../../program/NEXT.md)、[既有动效计划](../2026-11-25-vnext15-ui/CONTROL.md)、[V17R 验收](../2026-11-27-harness-reliability-closure/ACCEPTANCE.md) 保持权威；C0 启动时复核远端、在途施工、实际 worktree/owner/epoch、已有模型与预算，不覆盖本地独有变更。
- 固定源码观测：`mac/Mimi.swift` 是 AppKit + WKWebView，启动本地 Python 进程，并使用 http://127.0.0.1:18260/ 与 host-owned local-password 登录；不能直接移植此逻辑到 iOS。`frontend/server/app.py` 的 Host/Origin 与监听是 loopback 约束，`deploy/mimi_cli/ui26_host.py` 已有现存 Core/SessionDB 权威接缝。`frontend/index.html` 已有 viewport-fit=cover，`frontend/web/shared/chat/{session,stream}.js` 已有 cursor/快照恢复。现有 390px Mac/WKWebView 检查不是 iOS 设备验收。
- 远端仓搜索未找到 Mimi 专用已签名 iOS target、Xcode/TestFlight 工作流或已上传构建；先核实宿主本地是否有未提交的同类工程，存在则复用，不重复起 App。Apple Team/App ID、Bundle ID、App Store Connect 应用、签名、推送资格、实际远程入口均未核实，不发明。此施工文件不是上传/签名回执。

## 1. iOS 产品架构

首选 iOS SwiftUI/UIKit 原生宿主 + WKWebView 共享 UI26 静态资源及既有 mimi-ui/1 GenUI 渲染器。原生负责 App/Scene 生命周期、登录、Keychain、系统文件/相机/语音录入（仅按实际需要与权限）、分享/下载、系统通知、网络恢复、可访问性及必要 iPhone/iPad 导航。固定产品版本资源打包并来源锁定；不创建第二个聊天、GenUI、Memory、调度或数据库权威。不能只给一个外部网页壳冒充完整 App。远端模型/工具执行在已授权工程或产品宿主，iOS 不执行远程 shell/插件代码；对 GenUI/AppBlock/MCP Apps 继续隔离、约束宿主动作、校验 origin/frame 和用户授权，审查远程代码/mini app 适用的 Apple 规则；核心 app 功能更新随审核构建，不能以动态下载代码绕过签名或审核。

移动端不是把 Mac 本地服务直接暴露到公网。保留原 local host 的 Host/Origin、防 CSRF、本地密码与 Core socket 隔离；先由 C0 查已有受权远程 ingress/访问协议，如存在复用，否则最小新增可审计的 HTTPS remote access port，通过命名能力接缝到同一 Core/原生 SessionDB/现有授权。真实 server 端识别 principal/profile/session/grant，移动端提供会话令牌而不是自报 owner。使用正确 TLS/ATS、不跳过证书检查、不启用全局 arbitrary loads，不把主机密码/Provider key/SSH/Apple 密钥下发手机。使用 host 配置允许的 endpoint，不在 PR 填真实凭据；验证注销、设备撤权、不同账户隔离、token 失效和重新认证。明确安全来源的 WebView 桥、最小数据通路，禁止任意导航继承认证、远程页面注入宿主能力。网络/远程入口未就绪时真实显示 WAIT_HOST/AUTH_REQUIRED，不能用 demo 替代。

## 2. 内部 Alpha 的交付范围

- P0：实际 iOS 登录、对话（创建/续聊/流式/取消）、历史、附件读取和导出、GenUI 控件提交及恢复、移动导航和设置、T0 维护请求/状态/停止（#479 的宿主接线实际通过后才标记可用）。
- P0：同一真实 session/run 下网络切换、应用后台/退出后从权威 snapshot 与 SSE cursor 恢复；重试使用稳定 request ID，不重复发送、不把已接收当完成。任务留在常在线服务端，手机不是 7×24 执行宿主。通知/进度以真实任务状态为准。
- P1：原生语音输入、文件选取/分享、系统通知/深链、iPad 尺寸和横竖屏、可访问性、工坊及能力中心完整体验；具体首版可用范围必须在 TestFlight What to Test 如实列出，未验能力明确不可用。APNs 需已批准 entitlements、设备 token 绑定到正确主体、注销清除、推送内容最小化；无 APNs 不虚构送达。iOS background runtime 受系统限制，不将 BGTask 当常驻 Agent 承诺。
- P2：完整动效表见 [MOTION](MOTION.md)。首发先稳定、可用、无卡顿，之后滚动内部 TestFlight build；不因装饰动效拖住签名/分发。正常流程和失败状态必须可读，不出现伪进度。

## 3. 施工席位与写集（建议按现有实际容量滚动分配）

C0 复用唯一原工程账本、派工与 Git/发布权威；以下 M01–M08 是细化职责，不另派席位；以总计划 32 逻辑席位及实际容量为准。固定 GPT T0=C0 不做动态切换；施工/验收席模型、tier、权限、预算按真实 host 决定。E/T 只读产品源码；无双 runtime、调度器、control ledger、renderer。I0 仅由 C0 指定共享文件单写人。

| 包 | 责任与预期落点（新路径仅建议） |
|---|---|
| M01 | 源码/宿主清点；优先复用现存 iOS 工程，否则建立 ios/ 原生 Xcode target + shared scheme，固定前端资源映射、原生生命周期、图标与系统权限声明。 |
| M02 | 现有远程接入核验及必要 HTTPS adapter；会话认证、Keychain 绑定、Core 权威、撤权和负例；保留 loopback app 原防护。 |
| M03 | 跨端聊天、SSE、冷恢复、草稿及 scroll anchor、GenUI state；复用 frontend/web/shared/chat、gu_renderer，避免另写状态机。 |
| M04 | 文件/音频/系统分享及通知桥，scope/permissions、前后台切换、T0 任务从手机发起与读回（依赖 #479 实装）。 |
| M05 | 动效基元及 token，复用 frontend/web/shared/ui/motion.js、既有 activity.css 和 GenUI frame scheduler；按 MOTION 设计。 |
| M06 | 吸顶、横向滚动、菜单、首屏与报告滚动动效；窄屏安全区、键盘、触控/鼠标/VoiceOver；全局 CSS/入口由 I0 单写。 |
| M07 | iOS 真机工程、签名与 TestFlight release lane；固定源/包版本、构建记录、发布仓配对、正式上传/processing/group 状态读回；授权 Apple 操作由 Root。 |
| M08 | 上架前产品化清理：全前端/原生端移除工程调试文案、统一用户状态/错误、测试版提示、关于与隐私/条款/支持、发行元数据。见 [Release Readiness](RELEASE_READINESS.md)。与 M01/M02/M05 首轮并行；用户面清理不得拖到最终发行。 |
| E01 | 核实际 Apple 账户/team/app、已有源、正式平台规则、端点和主机；仅记录可用状态与非敏感标识。 |
| E02 | iPhone/iPad/Mac 实际交互和动效性能基线；研究现有原语/可复用实现，来源固定，不新增无必要 UI 框架。 |
| T01 | 独立移动端身份、网络/冷启动/真实业务验收。 |
| T02 | 独立动效与实际设备性能、可访问性、原 Mac/Web/GenUI 回归。 |
| T03 | 独立签名、洁净配对、实际 TestFlight 安装运行与发行核验。 |

D0 清点并冻结源、远程 seam、设备和签名环境；M01/M02/M05/M07/M08 可按独立范围并行，M03/M04 与 M01/M02 接线。D1 从真实手机普通会话完成一条业务路径，失败只修复实际根因。D2 固定候选并通过独立验收，若有确实外部阻塞则保留 NOT_RUN/UNVERIFIED。D3 按 [TESTFLIGHT](TESTFLIGHT.md) 完成真实构建/上传/安装闭环；D4 后续动效及修复形成新 build，保留原版本可用性与回退。原 V17R H01–H08、P11/P17/P19、双仓 required CI 继续，未经原权威验收不得把 iOS 内测成功等同于完整 RC 或生产。

## 双主题 · 用户已确认（2026-11-28）

同一产品内置两套配色，默认云雾蓝（Mist Blue，`#5C7CF6`），可切换静谧紫（Quiet Violet，`#72246C`）。云雾蓝继承原《工坊交互说明》第17节（PDF第18页）设计：steel `#5C7CF6` 为唯一强调色；浅色 page `#F1F2F4`、sheet `#FFFFFF`、mist `#F4F5F7`、白金主按钮 `#D8DDE5`、ink `#1C1F25`、ink-2 `#5A606B`、ink-3 `#979DA7` 保留为原始基准。静谧紫严格采用 [CUHK 60th Anniversary Visual Identity Manual §2.1](https://60.cuhk.edu.hk/wp-content/uploads/60-logo-guidelines-20221117.pdf) 中指定的网页 HEX 色号 `#72246C`（Pantone 255 C；手册另列 RGB 117/15/109，不用该 RGB 重新替换已选 HEX）。只借用色值，不采用校徽、学校品牌标志或暗示官方关联。

配色主题与深浅外观独立：云雾蓝浅色/深色、静谧紫浅色/深色。设置中明确提供两个配色选择，继续使用现有深浅/系统外观机制；不随工作、学习、研究或其他模式切换，不把紫色称为学术版或特别版，不拆分 App/版本。旧用户无配色设置默认云雾蓝，保留既有深浅偏好。复用既有主题/偏好存储及 CSS token；Web/Mac/iOS 按原偏好作用域恢复，不擅自新增账户同步或第二套主题状态权威。主按钮、背景层级、角色、排版和原布局保留；选中态、链接、focus、GenUI、工坊连线与动效高亮使用语义 token；功能状态色（成功、失败、危险、等待等）保持其语义。品牌基准色严格不变；派生文本、焦点、图表/动效和深色前景可为无障碍对比度调整，不得把基准紫改成偏蓝紫。普通文本目标对比度至少 4.5:1，大文本及关键非文本控件至少 3:1（适用范围按 WCAG）；实测后确定派生色，不把预览颜色当最终值。深色沿用原 OLED 黑/深色层级，不整体染成紫或简单反色。

M05/M06 与 I0 按现有主题 CSS/设置入口冻结写集，T02 在实际 Web/Mac/iOS 四种组合上核对即时切换、重启偏好恢复、运行中会话/滚动/草稿/控件不丢、状态不失真、动效减少设置及对比度；TestFlight 同一构建内置两套主题。当前仅冻结用户设计决定，未实现或验收。

## 上架准备（用户确认）

[RELEASE_READINESS.md](RELEASE_READINESS.md) 为 V18 必做门禁 RR01–RR06。Web/Mac/iOS 正常用户界面全面产品化，删除内部工程状态、架构/验收及调试字样，保留真实产品状态、权限与用户要求查看的成果；测试版统一提示“此为测试版，部分功能仅供预览。”，设置集中提供简明 AI 免责声明、关于、隐私政策、使用条款和反馈支持。首批 TestFlight 即做此项，正式上架另核实际合规。工程诊断保留在后台由秘秘自主维护，不通过默认产品 UI 暴露。T0=C0=秘秘的最新主控决定以 #479 为准。

## 4. 交付与回滚

README/MOTION/TESTFLIGHT 是静态施工合同，动态状态仅由既有 NEXT/ledger 写入。实际产品代码/测试/授权宿主回执要进入工程仓；iOS build、private signing、API key、用户资料、原始记录不得进入 Git。C0 按实际 release mapping 同步 Mimi-Superagent（新 ios/ 与静态资源须明确 inclusion；既有 Mac/Linux 发布不能回归）。回滚使用普通可审查 revert、停止新 dispatch、保留运行结果、原授权和外部效果对账；App Store Connect 中只使用已授权 build/group 操作。无签名/在线 host 不能声称安装可用。
