# Mimi Design System · VNext18 与长期视觉合同

> **2026-11-30 macOS 桌面定稿（IMPLEMENTATION_NOT_RUN）：** [桌面独立规范](desktop/DESKTOP.md) 与 [32项冻结选择](desktop/USER_CONFIRMED_MACOS_20261130.json) 生效于桌面专属冲突项，恢复原版约16/64/20、中央唯一悬浮雾面主板及左右下沉；复用移动端已有设计，原移动端确认文件不变。未冻结的光学、动画和原生几何只能作可逆候选及实测对照。按 [桌面实际施工合同](../docs/plans/2026-11-28-v18-ios-testflight-motion/MACOS_DESKTOP_CLOSURE.md) 原生实现及验收，不以网页预览代替Mac安装版。

2026-11-28，设计合同已制定，产品实现及设备测试 NOT_RUN。依据用户明确的设计选择与实际查阅的 Apple 26/27 一手资料。此目录是组件/材质/布局领域的稳定规范入口，不是新的业务架构、动态账本或工程主控。当前施工与验收仍由 [NEXT](../docs/program/NEXT.md)、原 VNext18 START、32逻辑席位和 T0 管理。

## 优先关系

2026-11-30 最新用户确认：参阅 [12组组件参数](components/USER_CONFIRMED_20261130.json) 与 [移动端解剖示意](fixtures/confirmed-mobile-anatomy.svg)，已确认视觉参数优先于旧候选，布局分布及原功能不变。派工流光以Mimi原创视觉与用户最新认可的放大结构为准，Lancer仅参考分工可视化/工程机制。实施与设备验收仍NOT_RUN，沿原 [最终施工合同](../docs/plans/2026-11-28-v18-ios-testflight-motion/FINAL_RELEASE_CLOSURE.md) 和现有门禁。

1. 秘秘视觉身份：宽桌面恢复原版中央悬浮整板、三栏和阅读列；iPad/Duo内屏使用独立触控比例，普通手机/外屏紧凑布局。保留原生组件、真实任务、蓝/紫与深浅外观、原派工细线与回执语义；丸子不进入可见产品。
2. Apple 27 最新平台规则与控件表现优先用于光学、原生交互、无障碍和适配；26的公开原理与兼容能力仍适用。2027 release 是 Apple 演讲中的版本语境。不能机械覆盖自定义桌面三栏结构，也不能把仿制CSS称为系统原生实现。
3. [DESIGN_REFERENCE](../docs/plans/2026-11-28-v18-ios-testflight-motion/DESIGN_REFERENCE.md) 与 [MOTION_REFERENCE](../docs/plans/2026-11-28-v18-ios-testflight-motion/MOTION_REFERENCE.md) 是用户原型/原图/拆帧基准；[UI_FIDELITY](../docs/plans/2026-11-28-v18-ios-testflight-motion/UI_FIDELITY.md) 给出已有实现、根因、UF-A–F。新增 UF-G 见本目录 acceptance。不要复制旧fixture、旧授权、旧状态机。主题切换/形态切换不改业务事实。

| 阅读顺序 | 合同 |
|---|---|
| 01 | [references/APPLE.md](references/APPLE.md)：一手来源、Markdown、官方Agent Skills、Kit与许可 |
| 02 | [materials/OPTICS.md](materials/OPTICS.md)：动态材质、分层及 native/Web adapter |
| 03 | [geometry/GEOMETRY.md](geometry/GEOMETRY.md)：形状、尺寸、命中区域、光学对齐 |
| 04 | [motion/MOTION.md](motion/MOTION.md)：连续运动与真实派工的连接 |
| 05 | [appearance/APPEARANCE.md](appearance/APPEARANCE.md)：明暗、强调色、焦点与辅助设置 |
| 06 | [responsive/LAYOUT.md](responsive/LAYOUT.md)：桌面/触控/外屏、折叠与窗口 |
| 07 | [components/COMPONENTS.md](components/COMPONENTS.md)：组件逐项材质、状态和入口 |
| 08 | [fixtures/README.md](fixtures/README.md)：原图和本地测量背景 |
| 09 | [acceptance/UF-G.md](acceptance/UF-G.md)：设备、光学、运动和对照验收；[cases.json](acceptance/cases.json) 可读测试目录 |

> [侧栏与信息层级](components/NAVIGATION.md)：用户新增的四层导航、置顶、最近对话和全局玻璃操作区；UF-G 15–18 验收。

现有 frontend/web/styles/{base.css,vnext15.css,mimi-rebuild.css}、共享 GenUI renderer、icon resolver、workshop/lanes.css、tasks.js、beam.js、mac/、ios/ 为实际写入入口，以当前checkout再核。先清点真实CSS cascade、现有token/owner和原生壳能力，再做兼容映射/最小修改。不额外建一套全局覆盖、第二业务renderer或重复运行时token权威。规范文档及测量样例不进入产品必需payload。公共产品仓的复制须经过原有隐私/版权审查。

量化约定：官方明确数值标 APPLE_GUIDANCE；原片/原代码观察标 MIMI_REFERENCE；项目自设验收阈值标 PROPOSED_GATE；未测量参数为空并标 NOT_RUN，禁止凭经验补成官方数据。开工前锁定目标设备、OS/SDK、原型及实际截图、Figma/Sketch版本、实验条件和阈值。先完成校准与真实端到端，不以demo截图替代产品。

[开屏动画与毛玻璃加载](motion/OPENING.md)：用户原三份开屏文件及最新减少动态效果决定，UFG-19–22。
