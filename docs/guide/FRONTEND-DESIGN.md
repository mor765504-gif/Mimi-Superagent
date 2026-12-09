# 秘秘素材与前端优化 / Mimi assets and frontend refinement

2026-11-04 · 设计预览，不是生产改版 / Design preview, not a production release.

## 保留现有骨架 / Preserve the existing structure

保留当前三栏：左侧席位与导航、中间对话/资料、右侧运行/证据。现有浅灰底、白色 sheet、深色文字及蓝色强调足够承载秘秘的粉白角色，不把整个工作区改成粉色。原工作树已有 UI 修改，本次不覆盖它们。

Keep navigation on the left, conversation/materials in the middle and execution/evidence on the right. The existing gray, white, charcoal and blue palette supports the pink-white mascot. This proposal does not overwrite the original worktree's active UI edits.

## 素材清点 / Asset inventory

36 张 PNG，57,365,969 bytes（54.7 MiB）：三视图 4、表情 12、角色 10、其他 4、新角色 2、封面 3、壁纸 1。所有素材都查看了缩略总览；未对每张进行逐像素或版权审查。

36 PNGs, 54.7 MiB: 4 model views, 12 expressions, 10 role variants, 4 other poses, 2 new roles, 3 covers and 1 wallpaper. All were visually inspected in a contact sheet; this is not a pixel-level or rights audit.

| 素材 / Asset | 用法 / Use | 约束 / Constraint |
|---|---|---|
| 默认 / Default | 首次介绍与空白对话 / Intro and empty chat | 大形象只在空态；有内容后缩小 / Large only in empty state |
| 思考 / Thinking | 确有执行事件时的辅助状态 / Actual activity | 不当进度或在线证明 / Never proof of progress or availability |
| 维修、文献、工坊、财务 / Roles | 角色详情、任务入口 / Role detail and task entry | 保留文字名称与真实能力状态 / Keep labels and actual availability |
| 法务、网安 / Legal and security | 补齐对应角色识别 / Role recognition | 图标出现不等于席位接通 / Icon presence is not integration |
| 开心、眨眼 / Happy and wink | 简短确认、真实交付后反馈 / Acknowledgment and accepted delivery | 不用于审批已通过但尚未执行 / Not a completion claim before execution |
| 疑惑 / Confused | 需要补充信息 / Missing input | 明确说明缺什么 / State exactly what is missing |
| 困倦、休息 / Rest | 空闲个性化 / Optional idle personality | 不等同离线或失败 / Not offline/failure semantics |
| 生气、委屈 / Angry and sad | 可选个性表情 / Optional personality | 不作为错误、拒绝或用户责任提示 / Avoid blame/error UI |
| 三张“开源了”海报 / Launch posters | 未来宣传素材候选 / Future marketing candidate | 当前状态不符；不用作此轮封面 / Claim incompatible with current private status |
| 8K 壁纸 / Wallpaper | 可选背景或下载 / Optional wallpaper | 原文件约 16.1 MiB，不进默认首屏 / Exclude from default initial load |

## 五项具体优化 / Five concrete changes

1. **封面与工作区分开。** 首次可读的图文总览，解释六组能力与当前范围；一个“查看工作区”入口，设置中可重开。已使用过的用户直接进入上次会话。 / **Separate overview from workspace.** Explain capabilities and availability on first use, then restore the last session for returning users.
2. **保留导航识别层级。** 当前小导航的简洁标记可保留，角色图主要放详情/空态；预览展示角色列表方案，用于比较 48px 识别度，不表示必须替换所有小图标。 / **Keep a clear navigation hierarchy.** Preserve compact marks; use larger role art in details and empty states. Compare role portraits at realistic sizes.
3. **右栏围绕当前任务。** 现有候选中待办数量减少会触发完成反馈；应改为按稳定动作 ID 的权威成功回执触发，筛选、撤权、刷新导致数量下降不算完成。 / The current candidate can infer completion from a falling pending count; bind completion feedback to an authoritative receipt for a stable action ID instead.  显示状态、最近事件、待用户动作、产物与来源；不要展示模型猜出的百分比或把已批准画成已完成。 / **Make the right rail task-specific.** Show state, activity, needed input, artifacts and sources; avoid invented percentages.
4. **表情服从真实事件。** 默认静止；任务变动时一次轻反馈；失败说明与恢复按钮优先。角色状态与连接、任务状态分别建模。 / **Drive expression from real events.** Keep idle motion quiet, prioritize recovery, and separate mascot, connection and task states.
5. **双语与排版一起做。** 文案使用稳定 ID；切语言保持选择、会话、草稿；长英文、中文输入法、窄屏、缩放和深色都验收。 / **Localize with layout.** Stable content IDs, preserved context/drafts, English wrapping, Chinese IME, narrow screens, zoom and dark mode.

## 性能与接入 / Performance and integration

当前 UI 已有 6 张约 28–34 KB 的小角色衍生图，应优先复用，保留其优化方式。预览为了忠实展示用户提供的原素材，选入 9 张未改动 PNG，并延迟加载非首屏图片；这不是上线资源预算达标的声明。正式接入再统一导出 96/192/384 等所需尺寸，比较 WebP/PNG 的透明边缘与细节，清理非必需元数据，给出原图→衍生图 hash 清单。

The current UI already has six optimized role images around 28–34 KB. Reuse them and their established pipeline. This preview includes nine unchanged originals for faithful review, with deferred offscreen loading; it does not establish a production asset budget. Produce only required responsive sizes, inspect alpha edges, remove unnecessary metadata and keep source-to-derivative hashes during integration.

共享入口 `index.html`、`prototype.js`、`base.css`、action-map/ownership 由 I0 唯一 owner 合并；U01 不被绕过，前端不新增业务状态库。介绍内容不能依赖业务 API 登录成功才能阅读。新增角色不偷偷赋予 profile 或权限。后端未连时显示未连接并保留草稿。

I0 owns shared entry, styling and action-map integration. Preserve U01 transport ownership and Core authority. Intro content should remain readable before business API login. A new portrait must not silently assign a profile or permissions. Preserve drafts when the backend is unavailable.

预览交互仅在本地运行：中英切换、浅深色、总览/工作区、角色选择和草稿示例。点击“保存预览草稿”只将合成示例保留在当前页面内存；不连接 Hermes，不生成假回复。网页刷新后草稿清空，正式产品需按既有合同实现持久化。

Preview interactions are local: language, theme, overview/workspace, role selection and in-memory draft demonstration. Saving a preview draft does not call Hermes or invent a reply. Reload clears it; production persistence belongs to the existing contract.
