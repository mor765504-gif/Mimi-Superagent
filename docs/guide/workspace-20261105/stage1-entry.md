# 秘秘真实工作区候选 / Running workspace candidate

本机入口 / Local URL: http://127.0.0.1:18280/login

源码 / Paired source: 6b3306c7b1242b273c6777e92af34849a0e11afe
Hermes kernel: c07501ec411b5364e5b12b7258c25a6a4c758545
Mode: Mimi-owned harness + actual Core/native kernel + DeepSeek deepseek-flash.
This is a running checkpoint, not overall product acceptance.

登录码在本机文件 / Local login-code file:
~/Library/Application Support/Mimi RC/state/authority/local-password

在终端运行同目录的 mimi-rc info、start 或 stop 可查看、启动或停止此候选。默认不显示密钥；用户自行调用 --show-login-code 可在本机终端读取登录码。
Run ./mimi-rc info, start, or stop from this directory. --show-login-code is an optional local operator action.

已观察 / Observed:
- 实际对话、搜索与网页抓取；原会话读回。Actual chat, search/extraction and same-session readback.
- 真实子任务读取文件，结果 valid=true/verified=true；刷新不重复提交。A real managed file-read task verified and recovered without resubmission.
- 实际审批、批准执行、刷新后拒绝；独立审批子任务结果因格式检查仍为未验证，未伪报完成。Real approval/denial; the separate approval-child output remains unverified.
- 会话切换、迟到回复、草稿、语言与刷新保持。Session/draft/language/late-reply preservation.
- 两份合成 PDF 经实际财务 UI/Core 导入、确认、引用答复及原文读取。Actual finance processing on two synthetic PDFs.

已知问题 / Open issues:
- 本候选 preferences GET 返回500；修复已在后续组合版本完成，尚未替换此冻结运行版本。
- 组织注册表及部分后续功能未接通；没有将这些入口标为验收通过。
- 第一份财务尝试409原因未捕获；依赖安装后的重试通过，不能推断精确因果。
- 物理 Mac 文件、通知及窗口恢复仍待设备解锁；完整功能与最终导出包验收继续。
- This frozen source still has the preferences500 and unconfigured Stage2 functions. The later fixes are not retroactively claimed here.
- Mac physical checks and the final exported package are not accepted.

实际使用的数据位于私有 Mimi RC 目录，未包含在本交付或 Git 中。
Private runtime state and credentials are not included in these deliverables.
