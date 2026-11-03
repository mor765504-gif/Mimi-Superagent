# 秘秘原生前端集成进展 / Native Mimi frontend integration

2026-11-04 · 本批本地应用验证，整体目标继续 / Scoped local application verification; overall goal remains active.

固定代码候选 / Fixed code candidate: `e21e10d46a19653b56452a78a5cb61a58c952edc`. 后续文档提交不改变实测代码基线 / Later documentation commits do not change this tested baseline.

## 已落到实际代码 / Implemented in the actual application

双语功能与技术介绍已接入真实前端，在 `/api/context` 返回前即可阅读；连接失败后介绍仍可用。首次关闭和语言选择作为本地显示偏好保存，可从工作区重新打开。打开、切换语言和关闭不会重建聊天实例、切换当前席位或丢弃草稿。

The bilingual overview mounts before the context request and remains readable on connection failure. Dismissal and language are local display preferences. Reopening or changing language preserves the current seat, input node, draft and chat runtime.

保留原工作树的四入口导航和三栏结构；法务、网安图片接入既有岗位视图，不新增权限或隐式 profile。新增四张生产用图片合计 272,437 bytes，比输入小 93.70%；包括保留像素的身体图片外置、默认形象和两张角色衍生图。十张产品图片总计 460,417 bytes；原素材及既有六张小图未改。

The existing navigation and three-column layout are preserved. Legal/security art decorates existing roles without assigning permissions or profiles. Four new production derivatives total 272,437 bytes, 93.70% below their inputs; all ten product PNGs total 460,417 bytes. Originals and the six previous derivatives remain unchanged.

移除了“待办数量减少就显示完成”的推断。角色跟随和跳跃只作用于可见的主形象，并响应动态减少动效、页面隐藏、对话框 inert 和滚动裁剪。退出时的清理即使有单个失败也继续执行，并避免重复清理。

A lower pending count no longer implies completion. Main-mascot motion follows reduced-motion, visibility, modal inertness and clipping. Cleanup is idempotent and continues after an individual disposal failure.

## 验证范围 / Verification scope

以下结果有重叠，不能相加作为独立功能数。实际 Core、持久化、原生前端与适配器参与执行；模型、Hermes 上游和外部通知渠道使用明确的合成边界。生产验收未完成。

These results overlap and are not a count of unique features. Tests use actual Core persistence, UI and adapters, with explicit synthetic native/provider/channel boundaries. They do not establish production acceptance.

| 范围 / Scope | 观察结果 / Observed result |
|---|---|
| 来源与根工具 / Provenance and root tools | 来源历史核对通过；17 项根测试通过 / Provenance and 17 root tests passed |
| 基础构建 / Build and base checks | 构建、最终 12 项 Node 检查、10 项 HTTP 检查、3 项实际 Core 财务契约通过 / Build, 12 Node, 10 HTTP and 3 Core finance checks passed |
| 可执行组合宿主 / Executable composed host | 3 项通过：真实迁移/身份、任务/目标/群聊读回及重启；失败启动也清理子进程 / 3 passed, including restart persistence and failed-start cleanup |
| 原生介绍与完整宿主 / Overview with composed host | 37 项通过，含开屏、语言、草稿、角色图、实际任务/目标/群聊、刷新及无授权失败 / 37 passed |
| 原始壳样例 / Explicit shell-prototype scope | 原有 35 项单独通过；不当作 Core 业务验收 / 35 passed separately, not business acceptance |
| UI26 组合 / UI26 composition | 10 项通过；预期 28 个浏览器模块精确匹配；聊天/GenUI/通知组合、唯一原生消息身份通过，零未捕获异常、零 console errors / 10 passed with exact module IDs and native message identity |
| 直接受影响功能 / Affected features | 偏好、群聊、反馈、群聊/登记表组合通过；岗位发言 14 项、通知 13 项通过 / Preferences, groups, feedback, registry integration, 14 target-role and 13 notification checks passed |
| 来源连接 / Connections | U07 的 16 项 Python 与 8 项实际 Chrome 检查通过；旧 pins 保留，当前差异另记 / 16 Python and 8 Chrome checks passed; historical pins retained |
| 标准宿主冒烟 / Standard host smoke | 30 个服务端模块；首页/健康 200，匿名偏好 401，认证偏好 200，异源 Host/Origin 403 / Expected HTTP and identity boundaries passed |

浏览器模块 28、服务端模块 30、原有逻辑用户功能 36 是不同口径。验收使用拥有者索引中的精确 ID 集合，不再沿用过时的 25/26 数量断言。

The 28 browser modules, 30 server modules and 36 original logical features are distinct. Acceptance compares exact IDs from the owning index, not obsolete hard-coded counts.

原失败已保留：worker 沙箱的端口/Chrome/boot identity 限制；缺配套路径和旧 I0/Uxx 目录；重复迁移；错误语言切换前提；缺测试登记表；旧上游 stream key 被误当成持久消息 ID；旧通知 reload 超时。通知超时未稳定复现，根因不宣称已证明；新测试明确等待新文档并重验。

Earlier failures remain preserved. They include sandbox limitations, stale test layout/migration assumptions, locale preconditions, missing fixture registry and native identity mismatch. The historical notification reload timeout did not consistently reproduce; its cause remains unproven. Current tests explicitly wait for a new document.

## 清点与仍待完成 / Inventory and remaining work

- [功能源级清单 / Feature inventory](FRONTEND-INVENTORY.md)：36 项、U26 与后续扩展的入口、owner、真实契约和状态边界。
- [动效与布局源级清单 / Motion and layout inventory](FRONTEND-MOTION-INVENTORY.md)：26 个命名动画、65 条过渡声明、JS 动效与布局断点。源级清点不等于全部运行验收。
- [完整集成路线 / Full integration plan](INTEGRATION-PLAN.md)：目标保持完整，本批只闭合原生前端介绍/角色/部分交互与相应验证。

下一批仍需处理：生产只读 S0 与网页真实搜索/可信收单、dualhost 异常恢复、其余功能旅程和全站双语、遗留伪元素/组织流动效、Codex/AGY/DSH 同候选测试、物理 Mac 壳、最终脱敏导出物的安装升级回滚和发布维护。零访问能力仍是设计目标；当前私有施工继续。

Remaining work includes production S0 readback, live web search/trusted intake, abrupt recovery, other journeys/full localization, remaining motion gaps, same-candidate Codex/AGY/DSH tests, the physical Mac shell and acceptance of the final sanitized installer/export. Zero-access inference remains a separate design goal.

## 复现与回退 / Reproduction and rollback

在配套仓库选择安装了 `requirements-convergence.txt` 的 Python 3.11+，先运行 `tools/superagent.py prepare`。从 `frontend` 设置 `UI26_PYTHON`、`UI26_BACKEND=../backend`、`PYTHONPATH=.:../backend:../backend/core`，使用当前 Node 与本机 Chrome。

Select Python 3.11+ with the paired requirements and prepare the backend link. From `frontend`, set the runtime/backend/import paths explicitly and use local Node and Chrome.

```sh
node tests/integration/i0/browser-check.mjs
node tests/integration/i0/browser-check.mjs --shell-prototype
node tests/integration/ui26/browser-check.mjs
node tests/integration/i0/group-browser-check.mjs after
node tests/features/target_role/browser-check.mjs
node tests/features/notifications/browser.mjs
```

当前代码不改生产数据或服务。回退此批前端提交即可恢复原界面；显示偏好可保留，不影响 Core 业务。原工作树未被覆盖，旧测试基线和失败回执保持独立。

This code does not modify production state. Reverting the scoped frontend commit restores the previous UI; local display preferences do not affect Core. The original worktree and historical evidence are preserved.

U07 测试保留了 SQLite ResourceWarning；本批未声称资源告警全部消除。 / U07 retained SQLite ResourceWarning output; warning-free resource behavior is not claimed.
