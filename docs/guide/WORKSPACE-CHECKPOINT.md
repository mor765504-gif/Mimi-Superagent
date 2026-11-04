# Workspace UI checkpoint / 工作区界面检查点

2026-11-05. Tested product source: `0201b54c09a9f6da1539894aa05b66f72d1a2303`. Baseline screenshot: `a4ca6d4b22061a855dc4303f5ad31dcfb7a96ca4`. C0 verified all 2,019 files in the captured source manifest still matched before this source commit. This documentation commit does not change that tested source.

实际工作区增加了可操作的空态、会话状态与回读入口、侧栏链接收取、审批状态呈现及中英文任务/目标操作。临时身份读回失败会暂停新写入并保留已挂载工作，重试只恢复原身份。切换语言保留正在编辑的表单与草稿。

The actual workspace now has actionable empty-state controls, session status/recovery, sidebar link intake, approval-state presentation and bilingual task/goal operations. Temporary authority-read failure pauses new writes while retaining mounted work; retry restores only the original identity. Locale changes preserve active form nodes and drafts.

![Before](workspace-20261105/before-workspace.png)
![After](workspace-20261105/after-workspace.png)

Evidence comes from the actual authenticated App/Core and paired frontend in isolated Chrome. Hermes/provider transport and the approval browser record are explicitly synthetic. Eleven browser checks and unauthenticated recovery passed; [recorded assertions](workspace-20261105/browser-result.json). Related Node checks passed at the source states recorded by the worker; after final source edits approval/authority checks and I0 integration checks passed. Luna reviewed the concrete UI diff without actionable findings; it did not rerun tests.

实际检查覆盖草稿的语言切换/会话切换/刷新、受控回复和审批显示、身份读回失败与恢复、首页—财务—首页视图释放、任务/目标输入焦点与选择保留、窄屏深色和减少动效。检查不能证明真实模型、已接单后台工作连续性、最终 Mac 包或整套产品验收。

This is an intermediate UI checkpoint. The main Mimi-owned harness, real model/search/delegation, full bilingual inventory, Codex/AGY/DSH engineering execution and final Mac/export acceptance remain separate pending work. No production deployment, PR merge or public release is claimed.

Additional actual UI captures: [result](workspace-20261105/after-result.png), [approval](workspace-20261105/after-approval.png), [narrow dark](workspace-20261105/after-narrow-dark.png), [unconfigured recovery](workspace-20261105/unauth-recovery.png).
