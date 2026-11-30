> **2026-11-30 用户最新确认 · R2（现行桌面唯一验收目标）：** [R2目标及机器可读清单](../../../design-system/desktop/review-r2/README.md) 优先于本文件所有旧桌面视觉参数、旧截图、候选、组件实验室和旧工具排列。只按R2当前模式17张原尺寸PNG和交互HTML实施/验收；输入框仅左加号、右发送/停止，扩展入口纳入加号，附件在上方，首发ASR明确延期（无麦克风/语音入口或调用，保留音频文件处理及接口）。移动端除首发语音可用性外原冻结参数不变；原28秒视频仍作为原创流光及原始构图校准证据。原全部非冲突功能、安全、隐私、真实运行、CI及验收分母不变。旧视觉段落仅历史解释，不是平行施工指令；本文件原字节前像已归档。参考包二进制须实际导入并核对SHA，缺失或未运行不得PASS。

> **2026-11-30 生效范围：** macOS 桌面布局、组件几何与视觉验收只以[现行桌面基线](../../../design-system/desktop/LAYOUT.md)及其引用的 32 项用户确认参数为准。本文件保留非冲突的跨平台、功能及验收合同；其中旧桌面尺寸、比例、候选截图、导航建议和动效估值均为历史观察，不再是施工参数。完整旧版原文已归档。

# VNext18 · UI 比例收敛与原有派工细线动画恢复

> **Apple 26/27 长期设计合同：** [design-system](../../../design-system/README.md) 是本轮材质、几何、动态状态、组件映射、原生/Web适配与量化测量的详细依据；先读官方Markdown/27 Kit/官方Skills索引，实际获取/导出按许可和宿主能力执行。新增 [UF-G](../../../design-system/acceptance/UF-G.md)，仍保留UF-A–F及原门禁，沿原型和当前唯一renderer实现，NOT_RUN。

> **最新布局决定：** [DESIGN_REFERENCE §1.1–1.3](DESIGN_REFERENCE.md) 明确桌面沿用上一条28秒原比例，iPad/iPhone Duo 内屏参考本次B站先导片适配比例，窄屏/外屏单栏。采用同组件/renderer和实际窗口空间、原生size class/安全区/折叠保留区适配，不全端强制统一比例；保留原玻璃、四主题、去丸子和派工逻辑。新增 UF-F 独立跨端验收，触控精确参考画面尚缺原视频/23张图片，不伪造测量。


> **用户最新视觉基准：** 施工必须先读 [DESIGN_REFERENCE](DESIGN_REFERENCE.md) 与 [MOTION_REFERENCE](MOTION_REFERENCE.md)，查看仓内实际原图/关键帧预览；恢复中央悬浮整板和 iOS26 原生浮动玻璃/选中透镜，独立深色语义token，移除丸子可见UI及其素材依赖。旧指导中保留丸子/像素角色或补画表情的要求以此为准；不改Persona和业务能力。完整素材按 [assets/README](assets/README.md) 所列边界取得，实际视觉和真机验收仍NOT_RUN。
2026-11-28。用户指出真实产品的组件排列比例和此前设计的派工动画一直未达到预期。新增施工目标 PLANNED / NOT_RUN，继续同一 VNext18 与 PR #482，不另起 UI 框架、renderer、任务状态机、控制器或运行账本。与 [NEXT_STAGE](NEXT_STAGE.md) IC/COL、[MOTION](MOTION.md) 原 MO01–09、[RELIABILITY](RELIABILITY.md) 共用原写集和门禁。优先恢复用户已经写好的交互，而非设计一套替代动画。

## 1. 用户原件与代码事实

用户提供《抖音视频拆帧分析 · 派工的细线视图》（analysis 2.html；SHA-256 0784da20a7127812ec96248e1ff4abbfc6cdc6212456832549c1d1aa123095b7）。原件引用抖音视频 7702931065261935913，28秒，标注 1024×576/30fps。报告是用户提供的拆帧文字证据；引用的 01_intro.jpg、02_dispatch.png 至 09_endcard.jpg 和 contact_sheet.png 未随 HTML 提供，本轮已取得用户重新上传的28秒原片及拆帧；桌面空间比例已据画面估测，具体视觉复刻仍须真实运行验收。报告注明原型改编自 u126 真实施工，细线思想参考 Lancer GitTree（https://github.com/raylee-ai/lancer）；复用已有用户实现优先，不引入新外部 runtime。需在实际施工宿主找回原视频/录屏、原型分支及历史用户设计，保留原件，按可用资料进行视觉对照。

原件描述：左栏会话列表/工坊未读/在岗规模；中栏真实群聊（人、总控、worker、只读验收者、跨助手引用、@派活）；右栏工坊详情、从总控主干分出的六段任务线、状态/负责人/时间、成员与例行任务。0–7s 一句话派活，7–10s 总控拆包、主干长出三条线，10–12s 蓝色流光，12–14s 完成后变琥珀等待收取，14–16s 红色阻塞及重派，16–19s 悬挂结果和跨助手交接，19–23s 收取、只读验收、进度继续，23–27s 合 main 与交付终点，部署另算。报告的示范把 ACCEPTED 写成已交付；当前 MGRS 和真实后端明确区分验收与交付，因此保留动画意图，不复制错误事实映射。

固定 AssistHub #481 实际读取基线 ead9fcb3c4dc3f9f6b0ec5ee532b78c0fc9be064：

| 现有接缝 | 源码观察及影响（不是本次真机复现） |
|---|---|
| frontend/web/shared/workshop/lanes.css（2651857c） | 现存 lflow/lpulse/lborn/ldraw/lgrow/lpop、分叉、琥珀/红虚线、beam、reduced-motion。动画并非待新建。 |
| frontend/web/shared/workshop/tasks.js（d98271e2） | 六节点及 laneOf 已有；laneSeen 模块全局 Map 只以 task.id 识别，不区分窗口/组/attempt，可能串动画记忆；LANE_ORDER 按状态排序，进度改变可能让行位置跳动；NATIVE_SATISFIED 分支为 wait，quiet 通常停在 node 2，未使用实际验收/交付回执继续到最终节点；传统 ACCEPTED 正确只到 node 4。 |
| frontend/web/features/workshop_redo/feature.js（a27fbbe4） | POLL_MS=4000；按 view===c0 / panelSub / visibility 条件轮询，revision 不变不重画，但变更通过 slot.innerHTML 整块替换。短间隔多阶段可能只显示末态；刷新可能切断动画节点，state.error 使轮询停止，需显式恢复。chat:accepted handler 忽略事件 payload，用全局最后一个 #thread .mine 和第一处 .lanes .lhead i，未按消息/组/窗口/任务匹配。 |
| frontend/web/shared/workshop/beam.js（f0131de8） | 已实现短流光 offset-path、基于真实节点几何，节点断开、后台、reduced-motion、performance 模式时退出，有限时 cleanup；现有 DOM 整块替换可能令其提前清除。需区分真实生命周期清理与错误重渲染。 |
| frontend/web/features/target_role/feature.js（317def23） | ChatSender emit 先 ctx.emit(name,event)，然后完成相关处理和 project(ctx,session)；可能在 accepted 对应消息 DOM 尚未投影时选择旧节点。事件已有 session/run 线索，按真实 payload 和投影回执匹配，不新造消息总线。 |
| deploy/mimi_cli/mimi_workshop.py（fcf7f710） | NativeWorkshop snapshot 明确使用 NATIVE_+disposition / attempt.phase / quiet，含 source、revision、events、result_refs、parent/child；events 端口及真实 authority 可用。NativeAcceptance / NativeDelivery 另有当前候选和实际交付的回读；前端 workshop_accept 已发 workshop:acceptance。使用真实 producer/consumer 补兼容投影，不能凭 NATIVE_SATISFIED 或 ACK 自动推导绿勾交付。 |
| frontend/tests/integration/i0/motion-browser.mjs（5056db68，102–129行） | 已有 fixture CSS 动效、降低动效、beam清理及模拟 accepted 回调。证明这些测试断言的范围，不证明真实模型派工→群聊→多窗口→结果→独立验收→交付的完整录屏。 |
| frontend/web/styles/base.css（1f3dc2b8） | 基础桌面列宽固定 --roster:296px / --today:348px / --gap:14px，主 thread max-width:760px，左右各32px padding；≤1180px 将右栏改浮层、左276px；≤760px 单栏。仅按基础规则计算，1181px 三栏中心可用约495px、1280px约594px（未扣线程内边距）；跨1180临界点明显改变布局。后续 CSS/视图模式可能改写，需真实 computed style/DOM 矩形测量；不能把这些推算当已验证 UI 故障。 |

这些是明确的结构性候选根因，须用当前产品真路径、实际截图/录屏复现后做最小修复。没有证据说明历史开发者为何没跟进，不能凭源码宣称从未做过。

### 1.1 固定早期视觉基准及当前覆盖层对账（用户再次确认恢复比例）

- 原始完整三栏、手机/平板布局和角色表情比例：[research-agent-v2 #25](https://github.com/mor765504-gif/research-agent-v2/pull/25)，固定 [workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/1cae0af2a766887d2f0e1296172856d76e8c6038/docs/ui/workshop-panel.html)，blob 147031d2e4cda4686b22db59223815204061ee3d。该 PR 报告 1440/768/375/390px、深浅主题检查；本次只读历史记录，不冒充重跑。
- 原生 GenUI 延伸：[PR #26](https://github.com/mor765504-gif/research-agent-v2/pull/26)，固定 [workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/c80d46b6aa613a0fcb984a67ffff12639ea8295d/docs/ui/workshop-panel.html)，blob 361b14df2e3429ae2e1a3e51d641f6f7a6f0628c；与开发仓保存的 research/research-os/docs/ui/workshop-panel.html blob 一致。PR #27 提供 GenUI 设计规范延伸。原型使用示例数据，仅作为视觉/交互基准，不恢复示例数据、旧权限或旧 runtime。
- 更新观察：当前 #481 head 已由 ead9fcb3 前进至 edb53ab7354ac6ad97459513e19628bee043f0c0。实际 [index.html](https://github.com/mor765504-gif/assisthub/blob/edb53ab7354ac6ad97459513e19628bee043f0c0/frontend/index.html) 在 base.css、vnext15.css 及组件样式之后加载 [mimi-rebuild.css](https://github.com/mor765504-gif/assisthub/blob/edb53ab7354ac6ad97459513e19628bee043f0c0/frontend/web/styles/mimi-rebuild.css)（blob aa45f13f012139b7d41dc782b5cc74d60aef3e52），再加载 migration/genui-v17m；必须检查整个实际 cascade，不仅 base.css。
- 源码差异（非运行截图或所有 viewport 最终 computed style）：

| 原有设计项 | 固定 #26 原型 | 当前重建层可见覆盖 |
|---|---|---|
| 桌面左右栏 | 296px / 348px | >=1181px 默认 clamp(272px,20vw,304px) / clamp(340px,27vw,410px)，org-mode 另有覆盖 |
| 栏间距 / 外边距 | 14px / gap对齐 | gap16px，外 padding 14px 14px 24px 0 |
| 主聊天 sheet | 36px圆角、实色背景及原阴影 | 24px圆角、glass-strong、blur(28px)、border |
| 正文 thread | max-width:760px，桌面 padding 6px 32px 24px | .scroll,.thread max-width:100%（另查其他具体选择器/后加载规则） |
| 助手气泡 | 26px、12px 20px padding | 18px、13px 18px padding、blur及边框 |
| 用户气泡 | 24px、11px 20px padding | 18px、右下6px、11px 18px padding |
| 输入框（原版后续覆盖后） | min-height:48px、5px padding、gap2px、24px圆角；手机46px | 52px、6px 6px 6px 8px、9999px圆角及玻璃效果 |
| GenUI 卡片 | 20px、14px 16px 16px padding、gap12px | 13px、15px 16px、玻璃背景及边框 |
| GenUI Stat | 14px圆角、10px 14px padding | 10px圆角及边框 |

这些差异是可复核的视觉漂移证据，但不证明每一处变化都必然让体验变差，也不证明各个 viewport 的最终实际样式。以同 viewport、字体、DPR、语言、主题、内容及导航状态在原型和真实当前产品上捕获 computed rect/style 和并排截图；重点恢复原版整体比例而非仅恢复某一条 CSS。原版精确 geometry/token 从固定 HTML 及原设计规范提取，沉淀到现有共享样式和组件（不创建第三套叠加覆盖层）。对新模块没有原型对应组件时，用原有比例、字体、层级、留白和形态扩展，不套用无关通用 UI kit 的默认尺寸。T0 记录冲突声明的来源/获胜选择器、保留/还原/必要适配决策与前后证据。若不能取得原视频对应的更晚派工视觉原件，则明确仅对可读早期基准和现有细线源做恢复，不能声称精确匹配该视频。


### 1.2 用户补充实物基准（新 PDF + 早期视频 + 联系表）

本次实际获得并查看用户提供的《秘秘VNext18_UI全量验收截图.pdf》（12页，SHA-256 3faa754dedea9bb43a957e74defebf80fd7e099888bfd86e1b63031d5817f273）、v0200fg10000dbj4t8vog65oifff32hg.mp4（ffprobe 910×512、30fps、28.000s，SHA-256 ebee3a5d78b2fbded14733814c7ea1694342ea0dbb587052c89f54900ace1b35）与 contact_sheet.png（SHA-256 ffde394e3bd19ffe8a54a70077f84a59ae5da03fae1db1820624f6c8269c7d6a）。上一节拆帧 HTML 的1024×576描述是其原始记录，实际提供的MP4为910×512。以实际视频和原固定HTML共同为用户早期视觉依据；上文“未读取原视频”仅描述先前阶段，现已补齐该证据。本次未把原媒体或含用户信息的截图提交GitHub；实际施工宿主需要由用户提供原件或从既有获准素材位置取得，以上哈希可核对，不能假定本次临时环境文件已同步到Mac。

对比原视频22秒与新版PDF第6页工坊嵌入截图（以1440×900显示尺度观察），按画面边界人工近似量取：

| 几何关系 | 早期视频 | 新版截图 |
|---|---:|---:|
| 左栏 / 中心主内容 / 右栏，占全宽（含边界近似） | 16% / 64% / 20% | 21% / 50% / 29% |
| 输入框占中心主内容区宽度 | 约62% | 约94% |

旧图910×512中主要sheet x≈147–732、composer x≈259–620；新图1440×900中sheet x≈304–1022、composer x≈326–999。不同纵横比、内容、字体和缩放状态，不能据此锁定所有viewport的像素值或把所有变化归因某一CSS。用于明确用户希望恢复的视觉关系：对话是主区域，居中的可读文本列和输入框有充足呼吸空间，两侧是相对轻量的上下文与任务状态面板。保留新增业务组件、交互和能力；只修几何、材质、层级、动效和必要的状态接线。原型样式不等于把旧fixture和假任务带回实际产品。

新PDF第2页自述33张截图与console/page/network零错误，第4页展示sheet模糊28px及性能模式，第6页工坊截图实际标记本地演示模式，右栏显示没有进行中的任务；第10页验证的是阅读进度/减少动效，不是派工细线；第12页说明Chrome CDP模拟视口而非Apple真机WKWebView 60fps验收。这些已有功能/样式检查应保留，但不能替代UF布局、原有动画及材质对照。

## 2A. UF04 · 恢复雾面 Liquid Glass 与内容层的设计语言

用户确认：保留原有组件与产品设计，不重新选型，不全面换UI；需要恢复早期的空间比例、雾面玻璃材质、精致的控制层与原有动效。Apple iOS 26设计语言是材质与交互规则参考，不用系统通用组件模板覆盖秘秘已有风格。

### 官方依据与可直接复用的参考

- Apple HIG Materials：https://developer.apple.com/design/human-interface-guidelines/materials 。Liquid Glass用于浮在内容之上的导航/控制层，正文、消息、文件、图表与一般卡片仍用标准材质；Regular为默认的自适应、兼顾可读性的变体，Clear主要适合媒体等视觉丰富背景。用户“雾面”是秘秘的视觉要求，不是声称Apple发布了同名第三种API变体。
- WWDC25 Meet Liquid Glass：https://developer.apple.com/videos/play/wwdc2025/219/ 。核对材质层级、避免glass on glass、Regular/Clear使用条件、光学反馈、滚动边缘、形变和交互。Apple Design Resources：https://developer.apple.com/design/resources/ （当前主页可能默认更新至iOS27；本轮锁定iOS26历史Kit，不误用新版参数）。
- Apple官方 Landmarks（Mac/iPad/iPhone）示例：https://developer.apple.com/documentation/swiftui/landmarks-building-an-app-with-liquid-glass ；Adopting Liquid Glass：https://developer.apple.com/documentation/TechnologyOverviews/adopting-liquid-glass ；Applying Liquid Glass to custom views：https://developer.apple.com/documentation/swiftui/applying-liquid-glass-to-custom-views ；UIKit UIGlassEffect：https://developer.apple.com/documentation/uikit/uiglasseffect ；AppKit NSGlassEffectView：https://developer.apple.com/documentation/appkit/nsglasseffectview 。
- 第三方 https://github.com/seunghan91/ios26-design-system （README与MIT标识已阅读）：作者声明由Apple官方iOS/iPadOS26 Figma Kit提取，含CSS/JS token、36组件规格、48页面模板；Figma Community file 1527721578857867021。实际目录入口packages/tokens/src/{colors,typography,materials,spacing,animations}.json及metadata，先核实固定commit、原件与许可再选取适用参数和实现。README所列frost/refraction/depth等为第三方提取的Figma设计数值，未经原Kit核验不称Apple原生CSS/着色器规范，不把Figma的px值直接等同Web blur或原生point。其Web实现不是Apple官方库；不要引入整套Svelte/React/Rails框架或以48个模板替代秘秘已有组件。
- https://github.com/al1h3n/apple-skills 的apple-ui/ios/liquid-glass（已读公开README，内部逐项来源与许可待核）以及 https://github.com/openai/plugins/blob/main/plugins/build-ios-apps/skills/swiftui-liquid-glass/SKILL.md 可用于核查布局、材质、形变与API使用；均为工程参考，不是新的产品Skill或Apple官方规范。实施前固定commit、读实际相关文件与许可，若不具备可复用许可则独立实现并引用公开规范；不再分发Apple专有字体/图标/Kit资产。

### 真实代码需要修正的材质问题

固定#481 edb53ab7354ac6ad97459513e19628bee043f0c0 的frontend/web/styles/mimi-rebuild.css（aa45f13f012139b7d41dc782b5cc74d60aef3e52）：.sheet约308–319行使用blur(28px) saturate(185%)的玻璃背景；.bub/.mine约1414–1453行又叠加blur(14px)及边框/高光；.comp约1575–1597行使用blur(26px) saturate(200%)与多重描边和阴影。该源码存在把内容层和控制层都当玻璃的风险，需查最终cascade/composited layers并实测，不以注释名称或滤镜存在证明Liquid Glass正确实现。第56/154行的--busy已被覆盖为冷灰色/浅灰色，而lanes.css的wait/gap依赖--busy；会丢失原派工琥珀等待状态。按业务语义做窄范围独立状态token，不随品牌主题变色，也不改其他普通待处理样式。不得把旧原型的实际验收/交付界限抹去。

### 统一实施方式（同一组件与renderer）

1. 恢复视觉分层：雾面冷灰背景/普通材质承托，主聊天 sheet 保留用户明确要求的原版「中央悬浮整块玻璃」形态：在雾面冷灰底与相对轻薄的左右侧栏之间，中心作为一整块高可读、近不透明的悬浮雾面玻璃板，恢复原版宽度、四周空气间隙、圆角、柔和边缘高光和轻微投影；玻璃质感集中在整板表面和轮廓，不让正文随背景产生明显透视干扰。消息气泡、成果卡、任务细线及GenUI数据面使用清楚的实色或标准材质；导航、浮动输入框、菜单、账户与主要操作控件采用克制的Regular-style雾面玻璃。玻璃父层内使用普通fill/vibrancy，不继续叠每个子控件的glass滤镜；模糊、色彩适应、边缘光、投影、滚动边缘服务于可读性和深度，不使用整屏发亮、高饱和、强阴影和装饰边框制造所谓高级感。已由用户确认的色板按 [APPEARANCE](../../../design-system/appearance/APPEARANCE.md) 冻结，不因原型/Kit比对或助手喜好改色；其余光学及未确认配色参数仍由旧原型和固定Apple Kit/官方示例并排比对后确定。此次仅精修既有布局。
2. 同一共享设计token管理布局、spacing、radius、字体、阴影、材质角色、明暗/vibrancy、动画、状态色；先读base.css/vnext15.css/mimi-rebuild.css/migration/genui-v17m等实际cascade，按已有owner合并或移除冲突声明，不新增第三套全局覆盖样式。保留旧组件和新功能、原双主题与OLED、无障碍；旧原型占比及内容宽度优先，不能为模仿iOS而放大桌面底栏、输入或全部卡片。
3. Web/WKWebView优先按已有HTML/CSS/JS renderer做可重复的雾面玻璃近似；使用已有CSS/SVG/rAF与受控合成效果，必要时参考已审查的第三方代码。光学层按需实现，测量实际折射/光感效果，不能把CSS backdrop-filter当成等价系统原生Liquid Glass。Mac/iOS现有原生外壳若确有原生工具栏/弹窗控件，优先使用SDK26+系统标准控件，SwiftUI glassEffect(.regular)、GlassEffectContainer/ID/transition或UIKit/AppKit官方API仅用于相应真实原生接缝；availability和旧OS回退，避免原生玻璃再次覆盖Web玻璃。保持一个产品renderer，不迁移整个Web应用到SwiftUI、不新增无必要依赖。
4. 动效恢复：用户发送流光、主干分叉和真实六阶段按UF02；菜单/工具条/输入状态等使用同形状体系、匹配源和目标、轻量spring/形变/scroll edge过渡，而非新增大量无关循环。控制层的触控反馈与真实任务阶段动画分开，不能遮挡正文/延迟任务；保持交互区域、滚动、草稿、输入与既有权限。颜色主题、系统明暗、减少透明度、高对比度、减少动效和性能模式分别控制相应材质/运动，无滤镜或减少动效时仍保留正确比例、可读性和真实任务状态。没有玻璃支持时使用高对比、稳定的普通材质回退，不能出现灰蒙蒙不可读的半透明表面。

### UF-E 视觉材质与比例的强制验收

- 固定用户原版HTML、视频关键帧、当前PDF与新候选，统一内容、viewport/DPR、字体、缩放和侧栏状态，记录主区域、左右栏、阅读列/输入框/卡片比例及实际CSS获胜规则；逐项并排截图，不拿新默认示例和旧稀疏对话的差异当纯材质测量。动态内容不需逐像素一样，但核心比例、留白、雾面材质、细线状态和原组件形态必须经独立视觉审阅。保留当前功能，不以零溢出/零报错替代视觉审阅。
- 必须专项对照原视频中央悬浮整板：同视口比较中央 sheet 与页面/侧栏的宽度占比、四周空隙、圆角、轮廓光、投影深度与稳定位置，滚动时正文独立滚动而玻璃板作为整体保持空间层级。桌面恢复整板悬浮视觉，不把「内容层清晰」理解为去掉整板材质或铺平为全屏后台；窄屏可按原型及 safe area 收敛悬浮边距。保持双主题、减少透明度与性能模式的高可读普通材质回退，禁用装饰性动效不等于移除整板几何关系。
- 建立实际组件材质角色清单、背景层/导航层/内容层/弹层的computed style与真实可见效果，测试普通、双主题四组合、明暗背景、长文滚到浮动栏下、滚动边缘、键盘弹起、折叠/窗口缩放、菜单形变、减少透明度/动态效果、高对比度、性能模式；排查nested blur、重复描边、状态色被全局覆盖、无法点击及文本可读性。截图对照和录屏需真实当前产品，不只是隔离demo。对照Apple Landmarks实态与用户原有设计，记录必要差异。
- 真实派工录屏必须包含琥珀待收、红阻塞、蓝流光和带凭证的最终绿勾；不可因为主题/全局token/性能策略导致状态含义丢失。真机Mac WKWebView及iOS/iPadOS实际构建验证；Chrome/CDP/模拟视口、代码存在、原生API支持和真机结果分别记录。记录实际帧耗、合成层/CPU/RAM、交互延迟与减少动效/透明度回退；不靠加重模糊追求效果。尚无真机或实际素材时标NOT_RUN，不宣称材质恢复验收通过。


## 2. UF01 · 全产品组件比例、排列与密度

把产品比例当独立设计/验收目标，不再用“无溢出”“已有卡片”替代视觉与使用质量。首先盘点用户原型、当前实际 Mac/Web/iOS、默认云雾蓝/静谧紫与深浅组合。对欢迎页、主聊天、工坊三栏、任务详情、能力中心、组织视图、GenUI 普通及购物/支付/地图/预约、设置分别截屏并记录 viewport、devicePixelRatio、字体、zoom、safe-area、实际 bounding rect/computed style 和组件层级。定位固定列宽、重复 padding、过宽空卡、图标/按钮/字体比例、内容权重、错误断点、父子最小宽度、溢出及重复边框/嵌套。移除丸子视觉与相关未完成表情素材的产品依赖，保留主题、图标选型、既有用户交互和授权事实。

- 桌面比例首先恢复用户已完成的原型，不以新设计或助手提出的通用数值替代。正式恢复基准为 research-agent-v2 [PR #25](https://github.com/mor765504-gif/research-agent-v2/pull/25) 的固定原型（1cae0af2a766887d2f0e1296172856d76e8c6038）和 [PR #26](https://github.com/mor765504-gif/research-agent-v2/pull/26) 的 GenUI 延伸（c80d46b6aa613a0fcb984a67ffff12639ea8295d）。用户要求沿早期已完成的高质量视觉设计恢复，撤销此前助手自行提出的220–264/280–340px侧栏候选。以原版布局层级、比例、组件密度、原组件/头像位置比例（不恢复丸子造型）、留白、线条、圆角、字号字重、控件对齐、交互及原始 GenUI 卡片为视觉权威；实际新功能在同一设计系统下呈现。仅对原设计在新设备/实际内容/无障碍上经测量证实的必要适配做最小改动，记录变更理由。保留折叠、移动端和新双主题功能，不因恢复视觉退回原型的假数据或旧业务状态机。
- 统一现有 design tokens：正文/标题/注释的层级与行距，图标/头像/间距/圆角、输入框和按钮/可点区域；避免所有卡片巨大同宽同高、每层重复留白、嵌套卡片套卡片。标量/文字/状态用紧凑 row，复杂图/地图/表格按内容宽高，图片保留比例，表格列宽和图例依据数据，网格根据容器可用宽度和每卡最小可读尺寸重排。不强行压缩正文或把不可达操作藏起来。以现有 GenUI catalog/renderer/宿主投影及 CSS token 为权威，模型布局参数须通过既有限制、最大/最小宽度及溢出治理，不能另建 UI 引擎。
- 手机单栏阅读、工坊详情以可返回的面板/原生导航呈现，iPad 分屏适配，正确键盘、safe area、旋转和 Dynamic Type/辅助功能；不能为了恢复桌面动效强开横向滚动。屏幕变窄时保留实际状态、控制入口和内容层级；主题与状态颜色分离。
- 具体排列由 T0 与已有 W17/W23/W21 和独立验收者冻结：以固定早期原型为视觉基准、同场景真实测量和对照图为验收依据，统一 token/组件规则而非逐页硬编码 patch。首轮比较图必须展示相同任务、内容、主题、viewport的旧/新界面，并给可读尺寸/空白/触达问题证据；不是仅生成静态 mockup。

## 3. UF02 · 恢复用户原有细线视图与派工流光

直接复用 lanes.css、tasks.js、beam.js 和既有 U18/U19/U20、COL。不是另画一个工程仪表盘，不把派工改成 loading spinner。原设计的主干/分叉、沿线流光、细线增长、节点脉冲、红/琥珀虚线与终点绿勾必须接上真实群聊、真实工坊任务、真实 Worker 与独立验收/交付。

1. 统一投影身份：可信 principal/profile、workshop/group、source_session/message、target_session、task_id、attempt_id/generation、event_id/seq/revision。直接聊天 accepted 只证明宿主收下请求；消息流光绑定其已投影的真实消息节点与该工坊的真实总控节点，不在普通聊天/错误窗口发光，不把收下消息冒充派工。总控真实创建/派出包之后才由主干长出对应支线；后端实际发往 worker 的 handoff 可沿真实收发节点呈现，交接内容可点击原消息/材料。收到事件先核当前授权/目标，再等实际 keyed DOM commit（非固定延时猜测），目标在屏内时触发一次。
2. 复用已有 snapshot / events / SSE 或现有可信事件投影接口：事件 cursor 和持久 revision 为依据，快照用于初始、断线补齐和校准；4s 轮询可作降级，不再作为唯一动画时钟。连续状态变化使用已发生的按序事实合并可视化/小批 rAF，不凭时间编造过渡或拖慢结果。不丢真实事件/旧attempt；历史冷加载只呈现当前状态/可回看轨迹，不把旧任务批量重播为新派工。失联/过期明确状态，受控重连且无重复流光。
3. 按稳定 group/task/attempt key 增量更新现有 lanes DOM，不无条件 innerHTML 替换正在动画/编辑的元素；动画阶段一次性消费实际事件，保留 unaffected 节点、位置、焦点、滚动、草稿和相邻 GenUI 状态。固定逻辑任务的主干分支顺序与依赖；同状态排序可选但不得随每次状态变化突跳，用户选排序时平滑重排。重派保留旧 attempt、原红线及根因、quiet/授权与新 attempt receipt，新支线/段只在真实新 attempt 后长出，不重写历史成功或把旧回执串入新尝试。
4. 六节点严格映射：派出（实际 attempt admitted/reserved）→运行（真实 execution_started/active）→ worker 完成（实际 terminal/result ready，失败另标、不能将 quiet 视为成功）→已收结果（父/总控真实收取与证据）→已验收（独立 NativeAcceptance 当前版本 proof）→已交付（NativeDelivery/实际目标系统回执）。琥珀虚线仅用于真实待收或对应等待，红线明确阻塞/失败，蓝流光仅真实活动或已证实的输入交接，未知/暂停/等待用户区分文字与视觉。原生 NATIVE_SATISFIED 只能证明其合同所指的 native result 已验证，不自动视为所有节点已到达；读取真实 acceptance/delivery 端口、result_capsule 和 revision/receipt，按实际 stage 补投影。只有最终业务交付证据成立才在交付终点绿色落定；GitHub merge 与生产部署分开显示。
5. 多组/多窗：工坊组内及跨组派工流光仅在相应视图，按 COL 的真实 source/target 窗口和任务相关性呈现；看不到目标节点时用真实未读/进度和来源引用，不飞向错误窗口。进入历史面板可追踪任务和交付路径，避免重复通知。无视图/后台/离屏/inert、系统减少动效、性能模式时保持事实投影、停止非必要循环；回到前台不重播历史，不因动效关停停止真实业务。保留所有现有动画清理/停止测试。

## 4. UF03 · 独立视觉和真实派工验收

现有 UI16/17/18、VNext15 UIV、MO01–09 与 H01–H08 保留。新增测试应接真实前端、原 host/Core/NativeWorkshop、原群组消息及真实模型/执行器，不以新 demo、mock 元素的动画名称或手工触发 chat:accepted 代替产品接线验收。

- UF-A 布局：真实产品 320/390/430、768/1024、1180/1181、1280/1440/1728 CSS px（必要时补窗口实际宽度、高 DPI、iPad 分屏）；同内容旧/新截图、computed rect、滚动范围、文本/图标/按钮可读及可达、桌面三栏/抽屉/单栏切换。四种主题组合、中文/英文长名、长标题和 200+ 历史、多个 GenUI、表格/图/卡、真实工坊多任务、键盘/safe-area/Dynamic Type；实际 Mac WKWebView/浏览器和 iOS/iPad 真机按可用范围验证。无横向页面溢出、错位/遮挡、不可达控制和异常空白；需独立视觉审阅，未取得用户原截图不得声称精确比例匹配。
- UF-B 派工真实正向录屏：用户在工坊一句话/@ 总控派三包，三条真实支线从主干长出，实际 worker 运行才流光，完成后等待收取，收取→只读验收→真实交付（有实际 receipt）；在聊天与右栏可同时看到对应事件。不要求固定28秒完成，不为了录屏模拟实际任务。以每个 event_id/task/attempt/stage 逐帧与实际回执比对。验证第一次新建多个包都出现对应分叉，而非 laneSeen 首项漏动画。至少跨两个组、多个会话，引用可追原件，实际接收模型使用结果；合 main/外部交付和部署明确分开。
- UF-C 故障/恢复：快进（小于4秒连续真实阶段）、重复/乱序、窗口快速切换、错误目标、后台/重连、已接受消息 DOM 尚未 ready、列表刷新、worker 卡住/失败/quiet 迟到、重派、用户撤权、验收旧版或失败、交付 UNKNOWN；真实对应状态、一次动画、旧线/回执不丢、不误绿、不重复派工。普通聊天不误飞光，DOM 刷新不误杀当前动画，初始历史不制造新任务；现有 reduced-motion/visibility/cleanup 和性能测试回归。动画不得延迟首token或业务回执。实际记录帧/动画起止/事件到显示延迟（P50/P95）、布局移动/长任务、CPU/RAM 和可见节点数；60Hz 的帧预算约16.7ms 是原 Motion 的建议，按设备冻结阈值。对15个以上任务、1/4/8/16 Task Spaces 及大量历史任务验证，按可见区域控制动画资源，不能丢状态换性能。
- UF-D 真实证据（含 UF-E 材质及比例）：固定 source SHA/build、host/guest/客户端、真实用户/Agent 事件与授权、实际录像/前后截图、评分判据、原失败/修复结果、CI 和跨端覆盖。历史测试继承仅限原断言；本文件不修改历史记录、不冒充实施或真机验收。

## 5. 责任分包与集成

沿既有32逻辑席位滚动：W23 主比例/动效与 CSS token，W17 现有 GenUI/DOM 投影，W21/22 Mac/iOS/跨端与视图恢复，COL 对应 W02/04/16/18/20 实际会话与工坊事件生产/验收/交付接缝；T0 冻结精确共享路径，S06/S07 共同 owner，保持 NativeWorkshop/原生会话/原 receipt 权威。E02/03 找回原用户原型与设计，记录来源；T04 独立视觉与真实设备、T01/T03 真实任务和状态/授权、T02 性能，按 REL 加永久回归。并行实现小叶子，不等完整原视频才能修复已证实错误。用户补充视频/PDF/联系表已在聊天侧实际查看；原始媒体尚未同步工程宿主，当前真机/授权缺口仍如实记录。最终与原 VNext18 同一候选、CI、配对发布仓收敛。
