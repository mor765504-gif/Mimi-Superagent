# 校准素材（非产品、非系统截图）

用户真实参考仍在 [VNext18 assets](../../docs/plans/2026-11-28-v18-ios-testflight-motion/assets/README.md)，包括4张已入Git的预览、拆帧与原型索引、concept-film-analysis.html。完整旧28秒视频/PDF/高清帧ZIP尚需宿主导入，长先导片23个相对图片及原片仍缺。不得声称这些未入库原件已取得。

[optics-background.svg](optics-background.svg) 是本次自制的非敏感测量底图（浅色纯底、对比网格、明暗密集文本和彩色块），不是Apple截图、不是用户原UI、更不是系统玻璃效果。将同尺寸标准原生regular/clear/工具栏、现有Mimi Web控件分别放在对应测试区上，使用一致的viewport、DPR、系统设置、颜色空间、亮度和滚动/触控路径拍摄。通过实际背景变化、对比、边缘位移和透明度变化校准；不能将这张SVG本身算作光学实现。

采集内容：Kit元数据及测量表、Native 26/27系统与Mimi同场景截图、60/高刷实际逐帧记录、geometry/opacity/edge/motion trace、按压/失焦/重定向、触控 vs pointer、性能/无障碍回退。实际光学参数记录来源、条件、误差/重复数，未测字段null；不能填想象的Apple原生值。使用允许的测试环境，不捕捉用户会话、凭证或私人背景；不上传私有屏幕内容。截图只作视觉证据；结合实际事件链与性能 trace，不将demo用作产品端到端验收。

[sidebar-primary-reference.webp](sidebar-primary-reference.webp) 是用户IMG_0595.jpeg的非敏感一级导航原图裁剪（blob 526894302ade03d6f249afa3a29aadc0afda227b）；[sidebar-hierarchy.svg](sidebar-hierarchy.svg) 是基于其层级的合成示意，非产品截图。原完整截图含私人聊天，不提交。量化观察及路由规范见 [NAVIGATION](../components/NAVIGATION.md)。

[splash/](splash/) 保留用户上传的浅/深HTML和motion.js原件，SHA-256见 [OPENING](../motion/OPENING.md)。独立测试原型而非可直接上线的启动控制器；原生产接入和Reduce Motion静态毛玻璃加载需实施。
