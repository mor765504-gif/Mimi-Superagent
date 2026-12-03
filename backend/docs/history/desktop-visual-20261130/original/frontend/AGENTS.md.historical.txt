# UI26 施工入口

用户已确定 22+3+1 工作线和不保守化施工原则。先按当前分支读取 `docs/worklines/Uxx/IMPLEMENTATION.md`、同目录 `task.json`、`source-lock.json`、`docs/ARCHITECTURE.md`、`docs/CONSTRUCTION.md`、`docs/ACCEPTANCE.md`。不要重新发起全仓盘点或要求用户逐线批准。

## 范围与操作

- 各线实现任务卡全部承诺行为，沿用现有 Mimi HTML/CSS/JavaScript、UI 布局与交互；复用现有 Hermes / AssistHub 入口。
- 分支指导是预置工件；当前 Draft 不代表功能已做。实际功能代码、必要验证与复核完成后再将 PR 标记为 ready。
- 用独立分支 / worktree，只写 `task.json` 指定路径。跨仓后端缺口由同一工作线在 `assisthub` 提供关联 PR。
- 共享路径只有一个 owner；以 `docs/ownership.json` 为准。非 owner 提出具体契约变更，不共同改根入口、共享目录或迁移注册。
- U01 独占 Hermes 会话、发送和 SSE 传输；U13 独占 renderer 与手写 `catalog.js`；U26 从它导出提示；U14 维护 action 契约。
- lab 的 `server/features/` 是适配层，不另建 Core 业务数据库。新 Core 迁移由 I0 按集成时现有版本分配。
- 未落实的接口按任务卡补齐。不要把拟新增接口说成现存端点，也不要用隐藏按钮、只读替代、TODO 或固定返回成功缩减承诺。
- 只串行化真实依赖、共享写入和实际宿主容量。使用契约与 fixture 提前并行，实现完成和真实联调分别判断。
- 现行宿主施工沿用 vNext headless `codex exec`，`features.multi_agent=false`。本仓不新建调度器，不假称已运行 26 个 worker。
- 2026-10-27 模型路由：总控、施工、审查、验收、杂务和接续的模型、推理强度、服务档位均不预设，由 C0 按任务动态指定并记入既有 attempt。启动和接续不得静默覆盖显式选择；权限与 sandbox 独立于模型名。此现行决定优先于固定 source-lock 中的旧型号分工，详见 `docs/CONTROL.md`。
- 正式产品代码只按既有门禁和具体影响验证。文档只核对范围、链接、归属和一致性，不跑产品全套测试。
- 完整 diff 做一次有范围复核；修复只回验相关路径和直接风险。新证据才扩大验证，不以测试数量或审查轮数计功。
- 不削弱断言、不吞掉错误、不把 fixture 写成 live。没有实际观察就保留未验证状态。
- 不 force-push、不改他人分支、不覆盖共享历史。合并由唯一 I0/C0 权威执行。
- GitHub 文件和 PR 发布不授权生产服务重启、生产数据库操作、凭据修改或真实外发。

## 证据与交付

交付只写目标兑现情况、变更路径、实际命令与结果、证据位置、具体未完成事项。C0 状态只在 `control/ui26:work/ui26/STATE.json` 更新；其他报告引用它。执行测试使用 PASS/FAIL 回执，调度 BLOCKED 单独记录。
