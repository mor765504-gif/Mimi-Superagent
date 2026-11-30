> **2026-11-30 用户最新确认 · R2（现行桌面唯一验收目标）：** [R2目标及机器可读清单](../../../design-system/desktop/review-r2/README.md) 优先于本文件所有旧桌面视觉参数、旧截图、候选、组件实验室和旧工具排列。只按R2当前模式17张原尺寸PNG和交互HTML实施/验收；输入框仅左加号、右发送/停止，扩展入口纳入加号，附件在上方，首发ASR明确延期（无麦克风/语音入口或调用，保留音频文件处理及接口）。移动端除首发语音可用性外原冻结参数不变；原28秒视频仍作为原创流光及原始构图校准证据。原全部非冲突功能、安全、隐私、真实运行、CI及验收分母不变。旧视觉段落仅历史解释，不是平行施工指令；本文件原字节前像已归档。参考包二进制须实际导入并核对SHA，缺失或未运行不得PASS。

> **2026-11-30 生效范围：** macOS 桌面布局、组件几何与视觉验收只以[现行桌面基线](../../../design-system/desktop/LAYOUT.md)及其引用的 32 项用户确认参数为准。本文件保留非冲突的跨平台、功能及验收合同；其中旧桌面尺寸、比例、候选截图、导航建议和动效估值均为历史观察，不再是施工参数。完整旧版原文已归档。

# DESIGN_REFERENCE · 秘秘视觉基线（VNext18 用户确认版）

> **侧栏信息层级：** [NAVIGATION](../../../design-system/components/NAVIGATION.md) 冻结用户最新截图对应的一级导航、置顶、最近对话、全局操作四层，触控/桌面分别密度，实际路由与状态保留。新增 UFG-15–18，原图裁剪和合成结构示意在fixtures。NOT_RUN。

> **Apple 26/27 长期设计合同：** [design-system](../../../design-system/README.md) 是本轮材质、几何、动态状态、组件映射、原生/Web适配与量化测量的详细依据；先读官方Markdown/27 Kit/官方Skills索引，实际获取/导出按许可和宿主能力执行。新增 [UF-G](../../../design-system/acceptance/UF-G.md)，仍保留UF-A–F及原门禁，沿原型和当前唯一renderer实现，NOT_RUN。

2026-11-28。本文是 UI_FIDELITY 的具体视觉合同，直接从这里施工，不再自行发明组件、重画页面或以新版PDF当目标。保持现有功能/组件、MGRS、真实任务和 renderer。恢复比例、材质、层次、动效；**移除丸子视觉设计**。后者是本次用户最新决定，覆盖所有旧指导中要求展示/补齐丸子或像素角色的条目。

## 1. 看原图再施工

| 桌面目标基准：原视频22秒 | 当前问题样本：VNext18 PDF第6页 |
|---|---|
| ![原版比例](assets/original-layout-preview.webp) | ![新版工坊](assets/current-layout-preview.webp) |

以上为从用户实际文件降采样得到的几何预览，不是AI绘图。原视频910×512/30fps、28s。原片和错误候选截图的实测记录见现行桌面基线及历史归档。macOS 输入框与正文列对齐，不使用独立的历史宽度比例。近似测量受viewport/缩放影响，禁止把比例直接硬编码为所有屏幕的固定值。用同视口、相同内容、实际computed rect及原型源码重建响应式规则。

固定可运行原设计：[research-agent-v2 #25 原版](https://github.com/mor765504-gif/research-agent-v2/blob/1cae0af2a766887d2f0e1296172856d76e8c6038/docs/ui/workshop-panel.html)、[#26 GenUI延伸](https://github.com/mor765504-gif/research-agent-v2/blob/c80d46b6aa613a0fcb984a67ffff12639ea8295d/docs/ui/workshop-panel.html)。原型的角色素材、fixture、旧权限不恢复。全部新功能服从原布局的视觉关系；不导入整套旧前端覆盖当前代码。

**中心整板**：近不透明、柔和雾面的大块悬浮玻璃板，四周有空气间隙，大圆角、克制高光和轻投影。阅读列和输入框居中收束；左右栏轻薄，不抢主体。原视觉比例在不同分辨率和缩放下通过原型、实际矩形与对照图确认。移动端保留原生safe area、系统字号和自然单栏；不把桌面三栏硬塞进去。


### 1.1 用户最新决定：按平台选用不同的原版布局比例

2026-11-28 补充。用户明确指出本次新提供的比例适合 iPad 和 iPhone Duo，上一个版本适合电脑端。因此**双布局基准优先于此前未分设备的“恢复原版比例”表述**。本次将新提供的 B 站先导片拆帧报告理解为触控布局参考，将上一条28秒细线派工视频理解为桌面布局参考；新版 VNext18 验收PDF仍是现状/功能对照，不自动成为触控尺寸目标。保留现有功能、组件库、MGRS、玻璃材质、深浅主题、真实派工状态及动画，丸子移除决定不变。

- **Desktop**：Mac/Windows/Linux 及桌面 Web 宽窗口，使用已固定的28秒原视频、22秒原版画面和 #25/#26 原HTML为首要几何参考。宽桌面恢复原有约16%/64%/20%三栏关系及居中阅读列、与阅读列对齐的输入框（macOS 按 F06/F08），保留中央悬浮玻璃整板、大留白与细线任务面板；绝不直接套平板的更大触控组件、过宽侧栏和撑满式输入框。该比例是旧画面近似锚点，不是任意窗口固定百分比。
- **Tablet / Duo inner**：采用新提供的 [B站先导片拆帧分析](assets/concept-film-analysis.html) 与原视频 [BV1vix26sEzR](https://www.bilibili.com/video/BV1vix26sEzR/) 的多设备设计（报告1:44描述 Mac 三栏、iPad 横屏详情滑出、手机抽屉与全屏；1:48对应09_cross_device.jpg）。iPad 横屏主工作区采用会话+聊天的双栏基准，详情可滑出；空间允许且阅读列仍可读时可显示第三栏。iPad 竖屏/窄分屏依据实际空间采用双栏或单栏；输入区和控件按触控安全区、可达性及原参考比例调整。Duo 内屏展开沿同一触控比例基准，双栏/详情滑出按实际可用空间切换，半折叠时重要内容、点击区域、输入与浮动控制避开折叠保留区；适用系统侧边导航/工具栏按原生布局处理，不强行横向底栏。触控比例并非从桌面CSS缩小得到。
- **Compact phone / Duo outer**：常规手机与 Duo 外屏保持单栏聊天，左侧会话抽屉、详情滑出或全屏、系统适配的浮动玻璃导航/工具控件；不强制三栏，也不因缩窄删除工坊、审批或真实进度。保持系统safe area、字号、键盘和可达性。
- 采用实际可用容器尺寸、原生 horizontal/vertical size class、输入方式、显示保留区及用户主动侧栏状态确定布局；不靠 UA/营销机型/仅横竖屏判断。桌面缩窄、iPad 窗口调整、Duo 展开/折叠在既有共享UI壳内自适应（同一会话、GenUI renderer、任务/消息身份、数据源与事件投影），不新增独立产品、第二renderer或状态库。切换不重置会话、草稿、滚动锚点、GenUI交互、派工/验收状态、授权或任务；不可见任务动画不重播历史，返回后显示当前真实阶段。

### 1.2 实施前锁定参考证据

本次已将用户提供的 analysis 3.html 原字节提交至 assets/concept-film-analysis.html（Git blob 517f183adeac057c76fde8e804eccff723fabe50；SHA256 d9bf39ed947af0bec12a725c6930c1680211229ab58b7b0785f2ac04c0954e08）。该报告标注视频4:48.55、1280×720/30fps，并列出20个关键帧与3张联系表；本次实际只有HTML，23个相对图片文件和长视频原片均未随上传取得。不可把文字描述当已看过1:48原画，不猜测触控侧栏/输入框的精确像素或百分比。施工者优先从已获准素材中取回该视频及09_cross_device.jpg（1:44–1:48附近），并核对其他可见GenUI构图。原件找回前可按上述定性布局和官方适配原则施工；触控精确比例匹配标NOT_RUN/UNVERIFIED。概念片的隐私、成本和模型主张不是已验收实现，不替代现行MGRS与VNext18工程证据。

官方参考：[Layout](https://developer.apple.com/design/human-interface-guidelines/layout)、[Split views](https://developer.apple.com/design/human-interface-guidelines/split-views)、[Designing for iPhone Duo](https://developer.apple.com/design/human-interface-guidelines/designing-for-iphone-duo)、[NavigationSplitView](https://developer.apple.com/documentation/swiftui/navigationsplitview)。这些是容器、保留区域和系统控件的适配依据，不覆盖用户已确认的历史视觉风格。原生壳已可用的系统容器优先复用，WKWebView通过现有桥传必要的尺寸/安全区/保留区，HTML/CSS以容器约束适配。待实际SDK验证，不假造设备或API支持。

### 1.3 UF-F 跨端布局专项验收

分别固定两套视觉目标与实测截图/几何断言：宽桌面同原28秒视频/原型对比；iPad及Duo内屏同本次长视频适配片段对比（原片未取得时只验适配与定性约束，不宣称精确比例匹配）；手机/Duo外屏单栏及详情回退。覆盖Mac窗口宽缩、iPad 竖横/分屏/窗口resize、Duo内外屏/半折叠及实际reserved regions、键盘、安全区、长内容与触控操作。窗口变形、切换设备期间真实任务/消息/草稿/控件、焦点和滚动状态连续；四种主题与玻璃层级不变；工坊细线/跨窗交接/重派保持原事件语义。Chrome CDP仅为模拟视口证据，真实硬件和原生容器分别验收。保留UF-A–E及原可靠性门禁，不以单一桌面截图通过所有设备。

## 2. iOS 26 原生玻璃控制层

![用户给定的GitHub iOS底部浮动玻璃标签栏](assets/glass-tabbar-preview.webp)

此图由用户本次IMG_0594.png底部裁剪，移除个人头像和系统状态区域。参考的是系统 **Liquid Glass floating tab bar** 与活动标签的移动透镜效果；不能仅凭截图确定该App内部具体用了哪个API/材质变体。导航保留秘秘自身入口、图标和文字，不复制GitHub业务内容、品牌或导航项目。

官方依据（iOS26起）：[Materials](https://developer.apple.com/design/human-interface-guidelines/materials)、[Color](https://developer.apple.com/design/human-interface-guidelines/color)、[Adopting Liquid Glass](https://developer.apple.com/documentation/TechnologyOverviews/adopting-liquid-glass)、[TabView](https://developer.apple.com/documentation/swiftui/tabview)、[WWDC25 Build a UIKit app with the new design](https://developer.apple.com/videos/play/wwdc2025/284/)、[Applying Liquid Glass to custom views](https://developer.apple.com/documentation/swiftui/applying-liquid-glass-to-custom-views)、[Apple Design Resources](https://developer.apple.com/design/resources/)（锁定iOS26历史Kit）。原生优先使用TabView/UITabBarController、UIToolbar/NavigationStack；自定义必要控件才用glassEffect(.regular, in: .capsule)、.interactive()、GlassEffectContainer及稳定ID；UIKit UIGlassEffect/UIGlassContainerEffect。Mac用实际可用AppKit/SwiftUI官方控件。SDK和可用性按实际host检测；不另建业务renderer。

实施几何/光学要求：
- 底部为单一连续、圆角半径接近高度一半的浮动胶囊；左右边距参考系统实际tab bar和safe area（优先原生系统布局）；图标/文字垂直对齐；一个选中透镜在同一容器内移动，保持选中目标ID，过渡使用系统交互或一条可取消的spring，不给每个tab单独加一块外层毛玻璃。顶部搜索/+和独立悬浮按钮参考同一材质；不照搬截图的四个GitHub入口。
- 透镜有真实背景采样、边缘压暗/提亮和局部折射感；玻璃后面的内容滚动可见但不妨碍前景文字。正常、按压、选择、拖动、取消、快速切换、滚动边缘及减少透明度/动态效果均验证。浏览器/WebView不能调用原生玻璃的地方，以有界SVG/CSS/合成实现视觉近似，不能宣称原生折射。禁止用单纯白边+强模糊或多个静态透明圆块冒充。
- 中央悬浮大板是秘秘自定义**标准雾面内容材质**，不是Apple要求在内容层全面使用Liquid Glass。对话、列表、GenUI正文和任务细线保持可读实色或标准材质。Liquid Glass用于浮动控制及导航；大型玻璃板边缘有空间感，但不在内部卡片逐层加滤镜。深浅色都避免glass-on-glass。
- 全量素材和原视频中的旧布局是设计目标；新版PDF用于现状和功能回归。图片为压缩预览，不供读取小字号。原图源文件SHA见assets/README.md；完整素材包还需在工程宿主导入，不假装已经在GitHub。

## 3. 深色模式：独立语义token，不是浅色反相

截图中对背景、卡片、控件和玻璃的实像素抽样分别约#010308、#0D1016、#22272F和#31353D；这是参考图某处的观测颜色，不是Apple固定API颜色，也不是秘秘强制像素色。保留OLED纯黑页面#000000与跟随系统 / 浅色 / 深色；蓝紫两主题保持正交。以下是施工基线。2026-11-29 用户确认的[静谧紫色板](../../../design-system/appearance/APPEARANCE.md)优先；其余仍为初始建议值，以真实合成后对比/同场景视觉复核调整：

| 语义 | 浅色 | 深色 OLED |
|---|---|---|
| page | #EDF1F3 | #000000 |
| 悬浮主板 | #FCFDFE（近不透明） | #0D1016 / #111318（近不透明炭黑） |
| 内容/气泡 | #F0F3F5 | #171A21 |
| 次级填充 | #E8EDF1 | #22272F |
| 主文字 | #20242C | #FFFFFF（正常阅读文字） |
| 次文字 | #606B78 | #B0B8C4 |
| 边界/分割 | 黑约8% | 白约10%，只用于层次分离 |
| 控件玻璃底 | 自适应浅雾面 | 自适应烟灰（参考#31353D，不做固定不透明填充） |
| accent / 主操作 | 云雾蓝#5C7CF6 / 静谧紫#72246C | 蓝#8FA6FF / 静谧紫#72246C，主操作白字；其余交互色按角色实测 |
| 任务状态 | 运行蓝、待收琥珀、阻塞红、验收/交付绿，按回执区分 | 同语义独立提高可读亮度，不由品牌主题或全局--busy覆盖 |

静谧紫深色补充冻结角色：用户气泡 #451B4B，正常正文/用户消息/主按钮字色 #FFFFFF，GenUI 普通内容面 #1C1C1C，输入框基础表面 #292929，页面 #000000。静谧紫两种外观的主操作默认 #72246C 配白字。以 appearance/APPEARANCE.md 的完整角色范围、例外及测试为准；不再提亮主按钮，不再给正常文字染色，不因换色重新布局。其他角色不在本次重选范围。

深色禁止纯黑上直接套浅色白光、纯灰覆盖所有等待、黑底同色卡片、粗白边框和大面积紫/蓝染色。玻璃高光跟背景与交互而变；滚动内容下的选中透镜有可辨折射/亮度层次。最终根据真实WKWebView/原生系统支持、对比度、Reduce Transparency/Increase Contrast/Reduce Motion及性能模式验收；回退保留几何/入口/状态。布局不因换主题重建。

## 4. 移除丸子 UI，不删业务能力

- 用户因素材未完成决定取消丸子设计：欢迎页、聊天头像、工作状态、派工/思考动画、导航、启动/空状态、品牌角标、移动/桌面UI中的丸子和相关表情/自动播放全部退出当前产品可见设计。用 Mimi 文字品牌及现有图标库中匹配的中性功能/状态图标、真实状态文字与既有Agent/provider品牌；不发明新吉祥物或强制新美术资产。不修改人物Persona、用户头像、角色身份、已存在的第三方品牌图标或核心Harness。
- 清点真实HTML/SVG/CSS/JS/Swift/资产manifest、动态图层与welcome/overview/sidebar/agent seat等消费入口、加载请求及测试。删去/停用当前可见渲染与不必要动画，保持原组件几何和真实状态。历史设计素材只保留归档，不因本次设计决定抹除用户旧文件/历史，不进入产品必需发行payload；按现有发布映射审查，不以删图导致404、占位空洞或错位。
- 旧工作包中的“保留像素角色/表情”“复用丸子资产”等与本决定冲突时，以本节为准。原九类动效可保留对应功能，开场动画用克制文字/材质过渡，不等补画。

## 5. 开工与验收

先打开两张原始比例预览、固定#25/#26 HTML、玻璃截图与 [MOTION_REFERENCE](MOTION_REFERENCE.md)，同内容/主题/viewport截图对照；再查实际base.css/vnext15.css/mimi-rebuild.css及后加载覆盖。只修改现有共享token/组件样式和真实事件投影，禁止再堆一套框架或全局覆盖。保留字体、图标和原交互。关键比例、玻璃层、状态色、无丸子与原派工动画须逐项独立视觉审阅及真实设备验证，不以零console.error或零overflow替代。证据未取得即NOT_RUN。
