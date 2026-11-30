> **R2 补录独立 Computer Use 指针流光：** [CU-PTR-01](../../../design-system/desktop/review-r2/TARGET.json) 是该动效的现行机器可读验收入口。Agent 指针替换成流光；人工接管恢复普通指针；不是工坊消息派工光束。沿既有真实光标/输入事件、Guest 权威、客户端合成、owner/generation 与撤权机制实施，禁另建控制器或假坐标。独立逐帧验收，精确光学/几何/时序未冻结，NOT_RUN。

# VNext18 · Mimi Browser & Computer Use Runtime
2026-11-28。静态施工合同，NOT_RUN。以 [MASTER_CONTROL](MASTER_CONTROL.md) 为本轮总入口。本次用户提出的 WPE/Lima/Selkies/Xpra/Vault 选型整合为一条真实执行路径，不独立建设数套 runtime。固定 V17R `e252817c36253128622a8606dd32c2b31810a947`；全部新依赖版本与实际主机验证待 E02/W owner 完成后由 T0 固定。

## 1. 已核实的源码接缝与施工决定
| 现存路径/契约（固定 V17R） | 复用/调整 |
|---|---|
| deploy/mimi_cli/mimi_environment.py | 已有 vnext17-seam4/1、environment_id、host/vm/sandbox、lima provider、arm64/x86_64、shell/files/browser/gui、lease 与生命周期；扩展实际 capability observation，不另建 VM registry。 |
| deploy/mimi_cli/mimi_vm_runtime.py | 已有 limactl info/list/version/provider audit 与 Guest display 探测；扩为真实可持续的 Linux guest provisioning、服务启动、数据盘、健康与恢复；DISPLAY 存在不等于 GUI 可操作。 |
| adapters/browser_runtime/engine.py | BrowserTransportPort.prepare_browser 当前明确返回 cdp_url，VMBrowserTransport 依赖 CDP；实际 page.goto/screenshot/mouse/keyboard/expect_download 也是旧 Playwright 形态。WPE 不实现 CDP 兼容假壳；直接重构必要 transport 与 engine port 为 WPE native guest operations，将旧 CDP 调用者按真实语义迁移。 |
| adapters/browser_runtime/host.py、profiles.py、takeover.py | 已有单 owner loop、profile scope、control_owner、lease/环境校验、UNKNOWN fence、下载校验与接管；保留身份/权限/效果契约，底层 driver 可替换。 |
| deploy/mimi_cli/native_browser_bridge.py | 现有 bridge 是 EgoLite 专用 seam；改变产品对外命名为实际 Mimi Browser 路径，迁移 UI/CLI/事件/授权生产者消费者，保留已验证行为与旧会话迁移范围。 |
| deploy/mimi_cli/native_gui_runtime.py | 已有 Cua Driver macOS native、环境/窗口绑定、desktop lock/秘密脱敏；新增 Linux GUI adapter 接同一 observe/act 等合同。Mac 本地 GUI 保留，不能成为 VM 失败时的静默 fallback。 |
| adapters/plugin_gateway/security/credential_broker.py | 已有 account/principal/profile、grant/generation、opaque credential/connection handles、撤权；Vault 扩充该实际权威/持久 secret store，而非再建账号权限与明文凭据库。 |
| frontend、mac/Mimi.swift、Mimi iOS | 复用现有会话、GenUI、Browser Handoff、权限和文件接缝；图形 view 是一个受约束叶子，不建第二全套客户端/renderer。 |

旧版 EgoLite 只作为已有迁移来源、可核的交互参考及对照实验（源码未获授权访问的部分只参考公开行为；公共 benchmark 仓不是 EgoLite 完整源码）。WPE 正式路径通过覆盖/兼容/恢复验证后切换；保留历史版本回滚，不在新产品中长期并列 CDP/Chromium 和 WPE，不自动回退旧引擎。Apple WKWebView 是客户端 UI 宿主，不算第二 Agent browser engine。MCP/Skill/Plugin 生态继续服务日常业务；完整 GUI 不强依赖逐站插件，Agent 即使缺 DOM/可访问节点也能用实际图像和输入完成授权操作。

## 2. 开源选择与当前证据
| 项目 | 角色 | 决定/证据限制 |
|---|---|---|
| WPE WebKit 2.54 series + WPEPlatform | 新 Agent browser 唯一正式引擎候选 | 2026-09-16 官方发布稳定默认 WPEPlatform、Skia compositor，旧 libwpe/Cog 为 legacy。首轮固定经安全/兼容核实的 2.54.x，不无条件使用 2.54.0 或浮动 HEAD。共用 WebKitWebView、WPEDisplay、WPEToplevel、WPEView/WPEBuffer；Wayland/DRM/headless 实际按能力。 |
| AT-SPI / D-Bus、WPE native/WebExtension/DOM | 共享语义感知 | WPE 2.36 官方说明 AT-SPI D-Bus；2.49.1 增加基于 ATK 的 WPEPlatform 默认 accessibility 实现。需实测当前 build 启用、正确可访问树/事件/边界；不能保证 canvas/跨域 frame/每个网页都完整可见，不把 AT-SPI 当整个 DOM。 |
| Lima / Apple VZ / QEMU | 统一本地 guest 生命周期 | 官方 Lima：新 macOS 兼容环境默认 VZ；Linux 默认 QEMU；native arm64 优先。现有 VM driver 不能直接改 vmType。使用已支持工具，不自主造 hypervisor。 |
| Selkies | 首选单一真实 GUI 呈现候选 | 现官方 design 介绍 Linux、X11 默认、native Wayland 选项；WebSockets/WebCodecs 默认、WebRTC 可选。现版本已转向 pixelflux/pcmflux 而非必须 GStreamer；新旧 Rust/Python 资料有版本差异，固定 tag、实际依赖和编解码能力后施工。MPL-2.0 及第三方许可必须核对。 |
| Xpra、noVNC、FreeRDP | 客户端呈现/输入机制参考 | Xpra HTML5 已有窗口映射、scroll 编码、WebCodecs/OffscreenCanvas；不是网页 DOM 本地重跑。noVNC 光标/触控参考，FreeRDP 参考窗口协议；逐文件许可核准再复用，默认只参考行为。与 Selkies 不长期并列两套生产串流。 |
| Cage/Wayland compositor、WayVNC、GStreamer | 按需 | 只在最小真实 guest/调试或实际媒体管道需要时选择；避免叠加 compositor/桌面/编解码框架，WayVNC 不纳入默认发布。 |
| Browser Harness、agent-browser、Mozilla Readability、Agent S | Agent 特化参考/可许可代码 | Browser Harness 与 agent-browser 当前默认控制路径依赖 CDP，复用紧凑 observation、stable ref、按需帮助、批量与结果校验机制，而不是移植其 CDP daemon 到 WPE。正文提取是 observation 的一个视图；视觉输入并存。Agent S 参考通用视觉定位，不引入第二 Agent。 |
| keyring-rs / 现有语言合适的系统 keyring；libsodium；py_webauthn / webauthn-rs | 系统密钥与成熟密码学/认证 | 先按现有 host 语言及真实系统密钥库能力决定一种实现；Python host 优先审 py_webauthn 等成熟库，已有适配可优先复用。libsodium 只在确需加密存储/同步的明确协议中采用成熟 API，不自制算法；不要为了一个库引入新服务或整套语言运行时。 |
| Bitwarden、MGRS | 业务治理 | Bitwarden 架构参考，不整体 fork/并列 Vault。MGRS 规范及现有 HostAuthority/grant/RevocationFence 为秘秘业务授权边界；#9 草案适用条款需实际核实，不把规范当运行时。 |

主要原始资料（本日查阅）：
- WPE 2.54 release & migration: https://wpewebkit.org/release/wpewebkit-2.54.0.html ; https://wpewebkit.org/blog/2026-09-16-wpewebkit-2.54.html ; https://wpewebkit.org/blog/2026-10-06-wpe-platform.html ; https://wpewebkit.org/about/architecture.html ; https://wpewebkit.org/developers/
- WPE accessibility: https://wpewebkit.org/release/wpewebkit-2.36.0.html ; https://wpewebkit.org/release/wpewebkit-2.49.1.html
- Lima drivers: https://lima-vm.io/docs/config/vmtype/ ; https://lima-vm.io/docs/config/vmtype/vz/ ; https://lima-vm.io/docs/config/gpu/
- Selkies: https://github.com/selkies-project/selkies/blob/main/docs/design.md ; https://github.com/selkies-project/selkies/blob/main/docs/components/index.md ; https://github.com/selkies-project/selkies/blob/main/LICENSE ; https://github.com/selkies-project/pixelflux ; https://github.com/selkies-project/selkies/releases
- Xpra: https://github.com/Xpra-org/xpra/blob/master/docs/Usage/Clients.md ; https://github.com/Xpra-org/xpra-html5
- Browser Harness benchmark: https://github.com/browser-use/browser-harness ; agent-browser: https://github.com/vercel-labs/agent-browser ; ego benchmark: https://github.com/citrolabs/ego-browser-benchmark-framework
- WebAuthn library guidance: https://developers.google.com/identity/passkeys/developer-guides/server-introduction ; https://developers.google.com/identity/passkeys/developer-guides/server-registration

用户原研究提出复用项目，未证明这些依赖已经在 Mimi 上运行。E02 需要固定实际 Git tag/commit、release/hash、build config、OS/arch、license/NOTICE/SBOM、依赖漏洞及更新策略、可回滚构建；对 WPE/JavaScriptCore/Skia、Selkies/依赖 codec、Xpra、参考移植项目逐文件核查 GPL/LGPL/MPL/MIT 等许可和分发义务，不能以独立进程或源码可读为自动免责。必要许可/分发未确认的代码不得进入正式包。禁止把其他产品私有/泄露代码当可直接移植的开源依赖。

## 3. 统一八类 Agent 接口（建议契约，T0 冻结后才改公共 schema）
观察与动作使用同一环境/task space；底层允许 AT-SPI、WPE native、受约束 DOM、GUI 视觉、系统工具按实际能力组合。不把几十上百个低层命令全塞 prompt。MGRS/HostAuthority 保留真实执行边界。
- observe：返回 task/environment/session/window/view/scene generation、时间/坐标系、任务相关语义、增量、必要图像/材料引用；提供完整新 snapshot 和局部差量。差量不适用时重新获取；清楚区分“不存在”“不可见”“未取到”“已过时”。密码字段/令牌/验证码等不进入模型、普通截图/录屏/日志。模型不可任意访问浏览器配置、系统密钥库、私有 auth 存储。
- act：有限类型的导航、键鼠/触摸、语义目标/真实坐标、上传/下载等真实动作；绑定可信环境/窗口/当前引用与 generation、grant、稳定 request ID，实际 owner 发送。ref 过期、元素被覆盖/禁用、环境变化、焦点改变时重新观察；不盲点错窗口。
- batch：同一受权 scope、有限步数/时间、可取消的确定性动作与条件等待；逐项重核 grant/generation、前置/后置条件与效果，失败或环境偏移时停止剩余动作，保留已完成项、未执行项和未知效果。不是无限脚本循环、任意 JS 或不受约束的 shell。
- verify：独立读取实际页面/文件/系统或明确业务效果，关联原 request/attempt；只证明确实观察到的结果。提交后响应丢失/网络断开先标 UNKNOWN 并读回，禁止重复付款/发送/写入；“点击成功”不是业务完成。
- workspace：创建/选择/停止/恢复 Task Space，绑定 principal/profile/account、environment_id/session_id/task_id、scene/window、lease/generation；Browser profile 与业务材料/下载目录隔离；复用现有 manager 与持久目录，不让每 worker 启动整台 VM。
- credential：由真实用户已授予账号/站点/操作/任务/时间/预算范围的 Vault handle，在受控目标输入/连接时使用；模型只持 opaque ref 与操作结果，实际动作由受权 host/guest adapter 执行。
- handoff：用户接管与返回 Agent，单一 input owner、generation fencing，屏蔽旧 input、队列及临时 ticket；必要登录、Passkey、验证码由真实用户在对应真实站点完成。保持环境、任务及已执行结果，网络中断不自动移交控制。
- resume：原 attempt/session/receipt/host identity 的冷恢复、未决状态与资源 reconcile；只对可证明的安全项继续，已完成/未知效果不得重放；UI 关闭不影响宿主已接受任务，真实关机则等待。

统一身份来自可信 host，不从模型提供的 JSON 自报授权/owner；动作流、画面流、状态流都绑定同一 environment/session/window/grant generation。版本化具体 fields/错误码/producer+consumer 测试在 D0 冻结；上面八类是业务能力而非新造八个独立服务。

## 4. 本地 VM、低延迟呈现、两个模式
Linux guest 尽量最小镜像，固定架构、依赖源与安全更新；Browser-only 先试 WPEPlatform headless（需真实证明可导出帧/语义/注入受权输入、可接管），不默认安装整桌面。需要可交互的窗口/完整 GUI 时以最小 Wayland 环境启动 WPE 和必要应用；使用现有授权隔离与精确 guest agent readiness 检查。任务可跨客户端继续，Guest/浏览器服务退出、宿主重启恢复前需核实际 profile/lease/未决效果；不承诺关机仍运行或自动迁移活 VM。只挂载经授权的工作目录，默认无宿主 HOME/Keychain/全盘共享，不开放 guest 控制服务/CDP/裸 VNC 到公网；用既有受权私有传输/最小 authenticated ingress，并有设备撤权。

图形层由 Guest 权威渲染网页/应用；客户端负责解码、合成窗口、缩放、裁剪、光标、手势和可证实的局部画面更新。普通模式降低画质/帧率或暂停离屏媒体，减少设备负载；性能模式优先本地解码/合成/GPU、低缓冲、分辨率与帧率按实际设备调整，不能把预测动作或画面当已完成。不要默认在客户端复制整个网页执行 JS/DOM 或迁移登录态，这会分叉会话和业务真值。两模式热切换保留同一 Guest、Browser profile、任务、input owner 与授权；有编解码切换需 keyframe/snapshot 同步。

重点技术风险：Lima 官方 GPU acceleration 文档目前只列 krunkit，VZ 基础方案不能据此宣称 Guest 可用 Mac GPU/硬件 encoder 或 DMA-BUF 跨 VM 零拷贝。D0 先做实际 VZ ARM64 软件/可用加速路径测量；若性能目标不满足，只在隔离实验里评估已有 Lima GPU backend（如 krunkit）及兼容性/成本，不自动换生产 VM driver。客户端 Apple VideoToolbox/WebCodecs 支持与 Guest codec 能力分别探测；Xpra 式 dirty region/scroll/独立窗口能力需在实际串流中证明，不假定 Selkies 全部已有。最终只选择一种生产图形服务/明确版本，Xpra 参考特征可作为后续小模块实现，禁止同时部署两套默认画面服务。

## 5. Vault、登录态与 MGRS
系统密钥库/受控 secret storage 存实际密钥与长期凭证；原 CredentialBroker/HostAuthority 做授权、引用、短期 handle/撤销。密码学与 WebAuthn 验证用成熟库。秘秘自己的 Passkey/device pairing 用正确 RP ID、origin、challenge/验证、设备绑定和账户恢复；第三方网站 Passkey 仍遵循该 RP 与真实认证器要求，不能把 Mimi Passkey 当所有网站通用登录钥匙。第三方需要用户验证时接管，实测 WPE/Guest/手机平台支持。不复制硬件绑定密钥、不绕过系统生物识别。

Cookie 导入是用户明示许可下，将合法取得、可迁移的本人会话状态按目标域/账户导入受权 profile（仅支持官方/合法导出和受控导入路径；不抓取他人会话或绕过 OS/网站安全机制）。通过 WPE 实际支持的 CookieManager 等 API 核对 Secure/HttpOnly/domain/path/SameSite/expiry、storage 与会话实际可用性，不保证 cookie-only 能恢复一切登录。浏览器自身保留合法 profile/session，Vault 不让模型接触 Cookie 字节；账号密码输入由受权安全输入/系统自动填充通道完成，敏感屏幕/记录受控，认证/授权状态按真实站点 readback。当前 grant 已明确覆盖的站点、账户、动作、任务、时限/预算内，不为普通每一步反复弹确认；变更 grant、外部站点要求验证、超出实际约束或 unknown 效果时按 MGRS 原协议处理。用户撤销后阻止新的效果；已提交动作对账，不能声称撤销自动逆转第三方业务效果。

默认产品界面不展示内部工程字段、raw credentials/日志、路径；原始诊断受授权保留在后台，反馈可用脱敏支持编号。iOS/Mac/Web 同一身份和真实任务状态；远程连接、安全传输、数据处理/同意、隐私与第三方许可纳入原 [TESTFLIGHT](TESTFLIGHT.md) 与 [RELEASE_READINESS](RELEASE_READINESS.md)。所有方案仍待施工和验收。
