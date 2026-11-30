# V18 Motion · 九类动效与系统交互

> **2026-12-01 工坊派工光束与 Computer Use 指针唯一权威（历史覆盖声明）：** 工坊派工光束已统一替换为 **V4.1**，Computer Use 指针已统一替换为 **V4.2**，唯一可执行视觉基准见 [docs/design-authority/optical-motion-v4/README.md](../../../docs/design-authority/optical-motion-v4/README.md)。旧版冲突光束/指针参数与 V5/V6/V7 候选仅保留为历史记录，不得参与施工决策；MO01–MO09 及其他已确认设计与功能不变。


> **用户最新视觉基准：** 施工必须先读 [DESIGN_REFERENCE](DESIGN_REFERENCE.md) 与 [MOTION_REFERENCE](MOTION_REFERENCE.md)，查看仓内实际原图/关键帧预览；恢复中央悬浮整板和 iOS26 原生浮动玻璃/选中透镜，独立深色语义token，移除丸子可见UI及其素材依赖。旧指导中保留丸子/像素角色或补画表情的要求以此为准；不改Persona和业务能力。完整素材按 [assets/README](assets/README.md) 所列边界取得，实际视觉和真机验收仍NOT_RUN。
状态 PLANNED / NOT_RUN。需求来自用户 2026-11-28 截图可见部分：视差滚动、吸顶导航、滚动渐显、悬停菜单、开场动画、跑马灯、横向滚动、遮罩展开、滚动叙事。不是九种效果铺满所有页面；明确每项实际场景并测试。保持主聊天轻快、连续、可读；增强在欢迎页、导航、工坊、GenUI 和内容型报告。遵循 [README 双主题](README.md#双主题--用户已确认2026-11-28)：云雾蓝为默认（#5C7CF6），静谧紫为可选（#72246C）；与深浅外观独立，不按工作/研究模式切换。保留 OLED 黑色/浅色层级，移除丸子/像素吉祥物视觉，使用文字品牌与功能图标。移动端无 hover，使用系统/明确触控入口。

> 用户原细线派工动画与全产品组件比例另见 [UI_FIDELITY.md](UI_FIDELITY.md)。原 MO01–09 不替代主干分叉、消息流光、真实六阶段进度、跨窗口和验收/交付回执的恢复施工。

## 1. 当前源码底座

固定 AssistHub e252817c：frontend/web/shared/ui/motion.js 已有 scrollMotion、watchMotion、mountLoopMotion，IntersectionObserver / MutationObserver / visibilitychange / prefers-reduced-motion / inert 与 dispose；frontend/web/shared/activity/activity.css 已有活动 token、fade/slide/shimmer/spinner；frontend/web/shared/workshop/{beam.js,lanes.css} 已有真实任务事件与清理；frontend/web/features/gu_renderer/feature.js 已有 requestAnimationFrame patch、beforeChange/changed scroll seam、ResizeObserver、自然高度及 motion flag；frontend/web/shared/genui/renderer.js 保留 keyed DOM 与控件状态。frontend/web/shared/chat/session.js 保存 scroll_state，stream.js 有重放与快照恢复。优先修/扩现有原语，不以新 motion 框架或第二 renderer 覆盖。读取前端实际文件锁定精确写集；CSS/入口/import-manifest/payload 由 I0 单写。

## 2. 实际场景与验收

| ID | 需求 | 建议场景/实现 | 禁止及验收 |
|---|---|---|---|
| MO01 | 视差滚动 | 仅首屏品牌背景、欢迎页、可选报告封面；有限位移，单一有界 rAF 或经真 WebKit 验证的 CSS scroll-driven animation，失败静态回退 | 主聊天不用视差，文字/控件保持原位；不拦截滚动，减少动效时无位移 |
| MO02 | 吸顶导航 | 聊天标题栏、搜索/工坊筛选、报告章节导航，position:sticky 与正确 scroll root；safe-area、visualViewport/键盘、scroll-padding | 不遮挡正文、焦点、停止按钮及 GenUI；切会话和返回保持阅读锚点 |
| MO03 | 滚动渐显 | 非关键报告段落/能力卡片、GenUI 新增可见节点；IntersectionObserver 一次性 opacity/短位移 | 正文到达立即可读，不能用 opacity 隐藏历史或失败信息；冷恢复不批量重播；VoiceOver 可访问 |
| MO04 | 悬停菜单 | 桌面使用 @media (hover:hover) and (pointer:fine) 的轻量菜单、聚焦等价；iOS 使用显式更多按钮、长按/原生菜单作为辅助 | 不用 hover 作为唯一入口；Esc/外部点击/触摸关闭、焦点返回；不阻塞正在流式生成 |
| MO05 | 开场动画 | 用户原版2s Mimi SVG/解析运动开场；减少动态效果直接使用静态毛玻璃加载层；详见 [OPENING](../../../design-system/motion/OPENING.md) | 仅正常冷启动适用；后台恢复/切会话不重播；加载失败可见；就绪即进入，不人为延迟启动、首 token、通知或 T0 提交 |
| MO06 | 跑马灯 | 工坊极长任务标题、明确省略的状态文字，在用户聚焦/选择或有限持续时间内可选启用；默认静态截断并可展开全文 | 不滚正文、报错或授权要求；暂停/离屏/后台/减少动效即停止，不制造活跃状态 |
| MO07 | 横向滚动 | 来源 chips、图像和成果卡、能力目录选项，原生 overflow-x:auto + 可选 scroll-snap；手势轴自然，键盘箭头和焦点可达 | 不产生页面横向溢出，不劫持垂直聊天、系统返回手势或文本选择；iPad/390/320px 验收 |
| MO08 | 遮罩展开 | 菜单/折叠详情/GenUI 新卡片、侧栏和搜索结果；CSS clip-path/mask 或有限 opacity/transform，使用已有 renderer 的自然尺寸与稳定 key | 不重建正在编辑的 input/iframe，不重新提交控件；超时/animationcancel 正确清理；不遮住错误信息 |
| MO09 | 滚动叙事 | 研究报告/成果长文的章节导航与可选 section progress，按实际阅读位置投影；原生连续滚动，深链接可达 | 不把主对话改成营销网页；无滚动劫持或伪造进度；引用/搜索/键盘/复制/分享始终可用 |

## 3. Motion tokens 与生命周期

统一复用主题变量与现有 activity token；两套配色共享同一动效实现，工坊连线、GenUI 强调、选中/焦点等读取语义 token，不硬编码紫色，不覆盖业务状态色。初始建议：微交互 100–160ms，渐显 140–200ms，展开 180–260ms，场景入场 220–350ms（首次可更长但不阻塞），transform+opacity 优先。Shimmer/Spinner 继续原实际运行态语义；不新增假 loading。由现有 rAF 批处理，避免每次 scroll 读取/写入交错、全树遍历、每 token 创建 observer 或 JS timer；不长期给所有节点 will-change。尽量减少 blur/filter/大型阴影、循环动画、同时活动图层。CSS 特性先 capability detection 与真 WKWebView 检查，静态可用是必需回退。

降低动效同时使用 web prefers-reduced-motion 和 iOS 原生设置的窄桥（若必要），不强制系统设置失效；页面隐藏、离屏、inert、Scene inactive/后台停止非必要循环/rAF，卸载清 observer/listener/timer。原业务事件/状态继续投影，回到前台读回真实状态。动画不决定业务逻辑，不等待动画完成才持久化。用户手动向上阅读时不自动滚到底；发送和切会话按既有 follow/scroll anchor 合同；动态高度、图片、字体/横竖屏和键盘不得让历史跳位。保持主题、可选 text size/Dynamic Type、VoiceOver/focus/contrast 与触控区域。

## 4. 独立设备验收

- 实际固定源构建的 iPhone/iPad 真 WKWebView：正常/减少动效、云雾蓝/静谧紫分别搭配深浅色四组合、切换与重启偏好恢复、运行中不丢状态、旋转、键盘、触控、选择文本、VoiceOver，录屏逐项证明 MO01–09 场景与回退；真实 Mac WKWebView 和桌面浏览器原功能回归。模拟器只作早期验证，不作为真实设备性能结论。
- 固定长聊天 200+ 历史条目、流式 GenUI、多来源、并行工坊实际/受控事件负载；测试流式期间滚动、正在编辑控件、侧栏切换、后台/前台与断线、重复动作。性能建议目标是在 60Hz 设备稳定接近 60fps、帧工作预算约 16.7ms；高刷按设备实际刷新率实测，非承诺 120fps。用 Instruments/Core Animation 和 WebKit profiling 报告 frame pacing、p95、长任务、峰值内存、后台 timer/observer、耗电相对基线；阈值在开测前由 C0 按实测设备冻结。动画没有造成首 token 或工具结果延迟，不改变 SSE 序号、源内容和控件状态；不得为达帧率丢业务事件。
- 覆盖 320/390 CSS px、iPhone 真实 safe areas、iPad 分屏与横竖、1280 桌面；滚动稳定、无剪裁、所有控制可触达、无残余 spinner 或 offscreen 循环；已有 VNext15-UI UIV01-06、GenUI 与 Mac/Linux CI 保留。
- 每项记录实际 SHA/build、机型/iOS/WebKit、命令/trace、期望/观察、PASS/FAIL/NOT_RUN/UNVERIFIED。未实施的动画不能宣称已完成；适用性变更需 C0 记录原因，不删原用户九项需求。

外部原则参考 Apple HIG Motion: https://developer.apple.com/design/human-interface-guidelines/motion 。当前仓内已存在基础动效，不能将历史 macOS 测试升级为 V18 iOS 真机通过。
