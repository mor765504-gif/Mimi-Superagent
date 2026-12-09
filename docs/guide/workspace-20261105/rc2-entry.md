# 秘秘工作区 RC2

入口：http://127.0.0.1:18280/login

前端与 Core/宿主配套源码：15dea3d6593b3a9772061454e2b71e0ff1d91647。复用的 Hermes 内核：c07501ec411b5364e5b12b7258c25a6a4c758545。秘秘自行启动和管理内核，不需要另行运行 Hermes 服务。

已观察：原数据升级及正常重启后保留相同会话、任务、文档和审批；偏好设置实际读取/修改、registry/目标选择、真实 DeepSeek read_file 对话、原 verified 任务和审批读回通过。语言切换保留草稿。独立空状态的登记 socket 异常终止恢复通过。

仍未通过：工具调用存在真实消息 API，但界面有空工具泡；财务原文按钮显示服务未配置；390px 顶部文字重叠。旧批准子任务的 exact-summary 仍未通过，不改成成功。Mac 实机、最终全部功能与发布包验收未完成。当前是可体验候选，不是整体完成。

本地 RC2 交付目录提供启动器：`python3 mimi-rc info` 查看入口；`python3 mimi-rc start` 启动；`python3 mimi-rc stop` 停止经核对归属的本候选。登录码仅保存在本机私有 state/authority/local-password，不在此交付中。原 6b3306c7 快照保留；请使用RC2 新启动器。

English: This local RC uses paired frontend/Core source 15dea3d6 and the pinned Hermes kernel above. Mimi owns the harness and kernel lifecycle. Real settings, target selection, dialogue and durable state readback were observed. Empty tool bubbles, a missing finance source-viewer binding and the narrow header remain open failures. This is an intermediate runnable candidate; final feature, physical Mac and exported-package acceptance is still pending.
