> **2026-12-01 光学动效唯一视觉基准（仅限工坊派工光束与 Computer Use 指针）：** [docs/design-authority/optical-motion-v4/README.md](../../../docs/design-authority/optical-motion-v4/README.md) 及其目录下可执行参考（V4.1 `mimi-beam-v4-refine.html` 右侧、V4.2 `mimi-pointer-v42.html` / `mimi-pointer-v42-renderer.js`）为当前工坊派工光束（V4.1）与 Computer Use 指针（V4.2）的唯一施工与验收权威。本文件及先前文档中关于旧版工坊光束参数（如 72×5px、单层三路径近似、V5/V6/V7 变体及“移动焦点/阈值切换”指针方案）均标记为**历史记录（SUPERSEDED_HISTORICAL）**，不得继续参与施工决策。其余已确认的六阶段细线布局、事件身份与非冲突设计保持不变。

> **2026-11-30 用户最新确认 · R2（现行桌面唯一验收目标）：** [R2目标及机器可读清单](../../../design-system/desktop/review-r2/README.md) 优先于本文件所有旧桌面视觉参数、旧截图、候选、组件实验室和旧工具排列。只按R2当前模式17张原尺寸PNG和交互HTML实施/验收；输入框仅左加号、右发送/停止，扩展入口纳入加号，附件在上方，首发ASR明确延期（无麦克风/语音入口或调用，保留音频文件处理及接口）。移动端除首发语音可用性外原冻结参数不变；原28秒视频仍作为原创流光及原始构图校准证据。原全部非冲突功能、安全、隐私、真实运行、CI及验收分母不变。旧视觉段落仅历史解释，不是平行施工指令；本文件原字节前像已归档。参考包二进制须实际导入并核对SHA，缺失或未运行不得PASS。

> **用户追加硬门禁：** [像素级验收](../../../design-system/desktop/PIXEL_ACCEPTANCE.md) 为 MACD/UF/MO 的视觉验收依据，不能仅凭近似比例、高度吻合、SSIM或人工目测通过。原片840帧全部无损解码；同条件批准的可重放黄金图及帧序列逐像素零差异，历史有损源须实际像素差分并说明不可比项，未验不得PASS。

> **2026-11-30 生效范围：** macOS 桌面布局、组件几何与视觉验收只以[现行桌面基线](../../../design-system/desktop/LAYOUT.md)及其引用的 32 项用户确认参数为准。本文件保留非冲突的跨平台、功能及验收合同；其中旧桌面尺寸、比例、候选截图、导航建议和动效估值均为历史观察，不再是施工参数。完整旧版原文已归档。

# MOTION_REFERENCE · 原派工细线与流光复原

> **2026-11-30 用户最新决定（视觉方向确认，数值待实测）：** Lancer 仅参考分工可视化与可许可的实现机制，不恢复或复制其流光。Mimi 自制先导片与用户认可的放大光束结构为视觉依据：前后收尖、中央略丰而明亮、彩色光体包短纯白芯、轻局部光晕，完整光束贴合弧线移动；不追求过分纤细，不丢失中心亮峰。采用SVG/CSS/Canvas等代码渲染，禁生图。原72×5px/900ms等是旧源码测量参考，非本次新冻结值；精确形状/颜色/曲率/时长须实态对照，不擅自改变原任务状态或开屏。共享 [用户组件合同](../../../design-system/components/USER_CONFIRMED_20261130.json) 与 [最终施工](FINAL_RELEASE_CLOSURE.md)。Lancer参考：[light-layer.ts v1.0.1](https://github.com/raylee-ai/lancer/blob/v1.0.1/packages/light-ui/src/light-layer.ts) 的端点/生命周期、[GitTree projection](https://github.com/raylee-ai/lancer/blob/78307bfdaf80d776ebf17d32509fd63c18c730ba/apps/web/src/components/lancer-gittree/projection.ts) 的事件身份；不得导入第二Harness或动画权威，复用代码保留MIT声明。精确端点缺失时不猜、不补播，不因动画推进任务事实。用户重新上传的完整28秒原片已取得并完成2fps拆帧；证据包需同步至工程宿主。尚未完成动画逐帧匹配和真实运行，NOT_RUN。

> **2026-11-30 用户纠正（优先）：** [FINAL_RELEASE_FIDELITY §3](FINAL_RELEASE_FIDELITY.md) 明确 Lancer 仅参考分工可视化/工程实现；秘秘原创流光为视觉基准。弧形双尖、中部较宽明亮、局部白芯，保留结构图观感而不做过度纤细。旧数值为校准参照，精确新值未冻结；以代码实测和原片对照，不用生图，不改业务状态。

> **Apple 26/27 长期设计合同：** [design-system](../../../design-system/README.md) 是本轮材质、几何、动态状态、组件映射、原生/Web适配与量化测量的详细依据；先读官方Markdown/27 Kit/官方Skills索引，实际获取/导出按许可和宿主能力执行。新增 [UF-G](../../../design-system/acceptance/UF-G.md)，仍保留UF-A–F及原门禁，沿原型和当前唯一renderer实现，NOT_RUN。

> **最新布局决定：** [DESIGN_REFERENCE §1.1–1.3](DESIGN_REFERENCE.md) 明确桌面沿用上一条28秒原比例，iPad/iPhone Duo 内屏参考本次B站先导片适配比例，窄屏/外屏单栏。采用同组件/renderer和实际窗口空间、原生size class/安全区/折叠保留区适配，不全端强制统一比例；保留原玻璃、四主题、去丸子和派工逻辑。新增 UF-F 独立跨端验收，触控精确参考画面尚缺原视频/23张图片，不伪造测量。

用户原设计，2026-11-28重新锁定。参考用户原28秒视频和拆帧分析，保留旧设计，不以Grok Bot的外观替代。Grok Bot只参考组间协作语义。真实状态仍遵守MGRS、[UI_FIDELITY](UI_FIDELITY.md)和原权威回执。

![原视频10、14、16、21、25秒右侧细线面板实拍缩略图](assets/dispatch-frames-preview.webp)

![22秒完整原版构图预览](assets/original-layout-preview.webp)

缩略帧是实际视频像素裁剪，非重画。清晰原件、逐秒帧和源文件见assets/README.md的完整包说明。原报告的时间线是演示观察，不是强制业务等待时间；真实状态与演示冲突时以MGRS/后端回执为事实权威。

| 原视频时间 | 实际参考及对应真实事件 | 动效要求 |
|---|---|---|
| 0–2s | 片头/渐显三栏 | 仅参考视觉，不加到每次使用流程 |
| 3–7s | 人在工坊@总控发出要求，既有阻塞/待收/交付并存 | 消息真实进入对应会话；不把发送等同派工 |
| 7–10s | 总控实际拆包并派三包，消息飞光 | 对应message_id实际投影后一次弧形beam，真实任务从总控主干长出支线 |
| 10–12s | Sol等worker实际运行 | 蓝色沿线流光、节点微脉冲 |
| 12–14s | worker完成但总控尚未收 | 琥珀待收，不显示交付 |
| 14–16s | 红色阻塞/定位后重派 | 红色虚线、根因、旧attempt和quiet；新attempt有真实启动才长新段 |
| 16–19s | 结果收取及跨助手引用 | 已收节点推进，实际交接有源消息/目标身份与材料引用；回流仅在真实交接可证实后 |
| 19–23s | 只读独立验收、相应节点转绿 | 绑定当前结果/版本验收proof，验收绿与终点交付绿区分 |
| 23–27s | 合main、有交付回执，部署另算 | 交付终点落定，展示实际目标和回执；merge不冒充deploy |
| 27–28s | 片尾 | 不纳入产品动作 |

### 动画实现的源接缝与明确的参数

固定读回旧候选的 frontend/web/shared/workshop/lanes.css、tasks.js、beam.js、features/workshop_redo/feature.js，复用现有组件。以下是历史源码观测，不是当前已确认的光束参数；按原片校准后提交视觉确认：主干/支线1.5px，node8px，末端绿勾12px，行内track20px，fork26×20px；lborn 0.5s、ldraw 0.45s、lgrow 0.6s、lpop 0.55s、lflow循环1.7s、lpulse 1.8s、beam 0.9s（72×5px尾光，offset-path弧线）。按真实DPR/缩放验证，不把演示28秒当运行时计划。若原视频细节与这些源码不同，以原件及同场景录屏比对修正，记录差异。动画不改变任何业务状态。

### 六节点事实合同

派出(admitted/reserved) → 运行(actual execution_started/active) → worker完成(terminal/result ready，失败另标) → 已收结果(父真实收取) → 已验收(当前版本独立验收proof) → 已交付(目标系统receipt)。NATIVE_SATISFIED不自动跨后三阶段；quiet不等于成功。读NativeWorkshop及实际NativeAcceptance/NativeDelivery，保留UNKNOWN对账，不伪造绿勾。

使用当前可信scope/group/session/message/task/attempt/event/seq/revision。现有4s polling仅降级；优先消费现有事件游标+初始/重连快照，稳定key更新而不是重建所有DOM。beam在当前真实消息DOM提交后定位对应工坊/总控；不取全局最后一条消息或任意节点。快速事件按真实顺序合并可视化，完成状态立即可见，不人工拖延。跨窗消息需真正进入接收者模型请求，UI只投影真实消费证据。暂停/后台/减少动效/性能模式停装饰但不丢事实。首次冷加载不重播历史，重派保留旧尝试和证据，不跨窗口串动画。

### 验收

UF-B/C/E和REL：用真实工坊一句话派三包，录屏比对原视频的构图、流光、分叉、待收、阻塞/重派、交接、验收及交付；同步保存每段真实event_id/task_id/attempt_id/receipt。实际录制含快速推进、重复乱序、跨组切窗、无权/撤回、失败及重启。验证颜色/玻璃在四主题与reduce设置下保持语义，未完成不假绿；用户不人工搬运结果。不以手工触发beam或静态fixture冒充真实全链。
