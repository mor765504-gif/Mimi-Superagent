# 秘秘原生动效修复 / Native motion corrections

2026-11-04。固定产品提交 / Fixed product commit: `db033352b954e4f3d947ba95475454cbeeaee765`。文档提交不改变该实测基线 / Later documentation does not alter this tested baseline.

已修复原生界面的减少动效、后台/离屏暂停和清理行为，保留状态更新、图谱导航、焦点与用户输入。 / Native reduced-motion, hidden/offscreen suspension and cleanup are implemented without changing business state, graph navigation, focus or input.

| 范围 / Scope | 行为 / Behavior |
|---|---|
| CSS 元素与伪元素 / Elements and pseudo-elements | 录音波纹、lane、开关等响应减少动效 / Recording ripple, lanes and toggles respect reduced motion |
| 组织图 / Organization | 动态偏好、隐藏、离屏、移除及 inert 会取消 RAF；恢复时只保留一个循环 / Cancel/resume one decorative loop with actual eligibility |
| 提案定位 / Proposal navigation | 减少动效时即时定位，保留目标与焦点 / Instant scrolling under reduced motion with destination/focus retained |
| 工坊 beam / Workshop beam | 结束、取消、超时、目标移除、隐藏、偏好变化及 owner dispose 均清理 / Bounded cleanup for all owned lifecycles |
| 已知装饰循环 / Known decorative loops | 可见时运行；离屏、隐藏或 inert 暂停；业务文字继续更新 / Pause decorations, keep state rendering |
| GenUI App | iframe 内 CSS 提供元素和伪元素的减少动效基线，sandbox/CSP/高度桥不变 / Native CSS baseline inside the unchanged sandbox |

最终 CSS 保持原始导入段及原校验值不变，增量规则位于扩展区；未通过重写历史哈希放宽门禁。 / The original imported CSS and its hash remain intact; new rules live in the extension region.

实际验证 / Observed validation:

- 最终候选40项实际 Chrome 动效检查全部通过，包括真实介绍页两次开关、RAF/动画时间停止与恢复、祖先和目标 inert、焦点/视图/草稿保留。 / All40 relevant Chrome checks passed.
- 38项直接消费者 Node 检查通过；最终项目构建、12项基础 Node、10项 HTTP 与3项真实 Core 财务检查通过。各范围重叠，不相加为功能数。 / Direct-consumer and required paired checks passed; counts overlap.
- 一次源码复核发现 inert 遗漏后已修复并定向复核；原失败和测试准备问题保留。原有业务权限、传输及后端未修改。 / The identified inert gap was fixed and re-reviewed; failures retained.

测试采用实际壳/renderer/feature 和合成状态，未操作麦克风、provider 或生产服务。浏览器媒体模拟证明相关浏览器行为，不冒充物理系统偏好面板验收。任意生成的 JS/canvas/WebGL 动画或刻意覆盖 CSS 的 App 不在通用控制保证内；完整布局、全站双语和生产验收仍继续。 / Synthetic boundaries and browser media emulation do not prove live providers, physical OS controls, arbitrary App scripts or full-product acceptance.

回退通过本批 scoped commit 的正常 revert；无业务数据迁移。 / Revert the scoped code commit; no business migration is involved.
