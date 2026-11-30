# Mimi Design System · 现行视觉入口

本目录只管理设计；现行工程状态、账本、唯一T0及施工席位仍由 [NEXT](../docs/program/NEXT.md) 和原VNext18合同管理。全部已有功能、验收、隐私网关及权限不变。

| 范围 | 有效输入 |
|---|---|
| macOS桌面 | [32项冻结选择](desktop/USER_CONFIRMED_MACOS_20261130.json) → [桌面定稿](desktop/DESKTOP.md) → [布局执行基线](desktop/LAYOUT.md) / [机器可读参数](desktop/LAYOUT_BASELINE.json) |
| 手机端 | [原12组确认参数](components/USER_CONFIRMED_20261130.json)（原字节不变） |
| 平板/Duo/其他 | [平台适配](responsive/LAYOUT.md)；非macOS参数不因本轮改变 |
| 共享组件与颜色 | [外观](appearance/APPEARANCE.md)、[组件](components/COMPONENTS.md)、[导航语义](components/NAVIGATION.md)、[材质](materials/OPTICS.md)、[几何](geometry/GEOMETRY.md)，只在对应平台和角色范围内适用 |
| 原创流光与开屏 | [MOTION_REFERENCE](../docs/plans/2026-11-28-v18-ios-testflight-motion/MOTION_REFERENCE.md)、[动效](motion/MOTION.md)、[开屏](motion/OPENING.md) |
| 真实验收 | [桌面像素级硬门禁](desktop/PIXEL_ACCEPTANCE.md)、[MACOS_DESKTOP_CLOSURE](../docs/plans/2026-11-28-v18-ios-testflight-motion/MACOS_DESKTOP_CLOSURE.md)、[UI_FIDELITY](../docs/plans/2026-11-28-v18-ios-testflight-motion/UI_FIDELITY.md)、[UF-G](acceptance/UF-G.md)、[cases.json](acceptance/cases.json) |

确认项覆盖冲突旧候选。所有未冻结值必须区分原片测量、历史源码、候选和实际原生实测。原始素材及方法：[官方来源](references/APPLE.md)、[真实参考](../docs/plans/2026-11-28-v18-ios-testflight-motion/assets/README.md)、[实验室](fixtures/README.md)。

**禁止把历史当施工任务。** [历史前像及替代索引](../docs/history/desktop-visual-20261130/README.md)仅供溯源。旧UI26工作线、旧固定侧栏/输入宽度、旧组件推荐、问题截图不再与当前桌面参数竞争。历史功能或回归通过现行合同指定的具体源/门禁引用，不重新执行旧总控账本。

保持既有共享renderer、mac/、ios/及frontend/web/styles owner。无第二业务renderer、无新全局覆盖样式表。Web回退、原生API与原生验收分别记录；demo或commit不证明可用。
