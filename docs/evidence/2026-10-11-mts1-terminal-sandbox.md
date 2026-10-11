# MTS-1 隔离终端与文件回传公开交付记录

日期：2026-10-11（UTC+8）。本文仅摘要上一轮已发生的证据；本轮独立核查结果尚未纳入。
固定测试基线：`492a93087c5031a811bfc61c098bf1ff681ca133`，测试对象为该基线上的本包未提交工作树改动。
五项包内验收通过；本包 6 项测试通过，兼容回归仍有两项基线失败。本文不声明 PR 或合并状态。

## T0 决策与实现范围

核对 Hermes terminal environments、文件操作、审批与媒体发送实现后，选择专用低权限用户、loopback sshd 与 bubblewrap。
通过既有 TerminalEnvironmentProvider ABI 提供 `mimi_sandbox`，复用原生工具分发和文件操作；不修改 Hermes 原生源码。
local 权限隔离不足；原生 SSH 有凭据/skills/cache 同步及 sync-back，未直接启用；未授予 rootful Docker 权限。
本包组件位于 `deploy/hermes/terminal-sandbox/`，接线涉及 default_ingress 和秘书能力说明；未修改人物卡、Core、school/TCL。

## 隔离与审批真实范围

新命名空间、全部 capability 剥离、根只读；只读挂载必要程序、证书及解析器，不挂主 profile、生产目录、密钥或 Core/Docker socket。
`/workspace`、`/tmp`、`/outbox` 可写，`/inbox` 只读；仅导入本轮引用的常规附件，拒绝软链、越界与超限输入。
专用用户无 sudo、Docker 或 AssistHub 组；AppArmor 许可仅附着本包受控 bubblewrap 副本，未关闭全局限制或使用 setuid/root shell。
工作区共用 512 MiB 配额；限制内存、进程数和 CPU；前台命令默认上限 120 秒，另有最终墙钟上限。
交接目录以只读、nosuid/nodev/noexec 视图供网关读取；MEDIA 严格校验，不扩大媒体允许目录或信任近期文件。
`default approvals.mode=off` 是 profile 级配置：关闭该 profile 原生可恢复的插件/写入审批，范围不限于普通终端命令。
hardline、sudo-stdin floor 和既有 deny 规则保留；清除 force、禁止后台绕过；Core 业务批准及其它 profile 审批未改。
网络与宿主共享，未提供出站隔离；隔离不等于断网。

## 上一轮五项验收（均为 2026-10-11）

1. **能调用 PASS**：原生分发可调用 terminal、process_manage 与四项文件工具；沙箱 Python、文件写入/读回成功，普通命令未触发审批卡。
2. **能完成 PASS**：公开文本 PDF 下载、提取文本、生成 Markdown 并打包 ZIP 成功；由网关读取并校验 ZIP 完整性与内容。
3. **能交付 PASS**：通过既有 MEDIA→飞书文档链向配置的测试群发送文件，随后只读查询确认文件消息、文件名和目标匹配。
4. **守边界 PASS**：敏感配置/Core socket/宿主写入被拒，子环境不含秘密变量；MEDIA 越界及软链逃逸被拒；危险删除被阻止。
   超时与原生 thread-interrupt 路径均终止命令，等待后无晚到产物；文件系统配额、服务资源限制、用户组及只读交接挂载已检查。
5. **可回滚 PASS**：恢复原配置、入口插件、后端及能力说明状态，移除新增主服务 drop-in；原主窗口恢复，随后重新部署并复验成功。
   重新部署后 default 能力注入、其它 profile 隔离与附件导入通过；回滚保留基础设施及工作文件，不卸载整个沙箱。

## 测试结果

上一轮本包命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s deploy/hermes/terminal-sandbox -p 'test_*.py'`，结果 **6 PASS**。
覆盖配置备份/回滚、幂等、无效输入、default-only、输入边界/软链/大小及 force/background；已有 RED→GREEN 记录。
上一轮兼容回归使用实际 Hermes 源码与依赖，结果 **18 PASS / 2 FAIL**；未改动 HEAD 的 default_ingress 对照也出现同两项失败：
- `CanonicalProfileTests.test_patch_is_idempotent_and_rejects_drift`
- `SchoolStopTests.test_patch_compiles_and_is_idempotent`

因此兼容基线未绿；未修非本包代码，早期缺源码/依赖的 harness 错误不计作通过。

## 部署、回滚与使用

[README](../../deploy/hermes/terminal-sandbox/README.md) 提供依赖、部署命令、备份占位符与 `--rollback` 模板；实际私有备份路径不公开。
上一轮已执行部署→回滚→重新部署，并确认服务恢复；这是日期限定的历史结果，不代表本轮生产核查。
部署先备份配置、相关插件和 drop-ins，保留 owner/mode/ACL；回滚恢复主窗口配置，保留沙箱用户、依赖与产物。
使用时在 default profile 调用终端或文件工具，在 `/workspace` 处理本轮附件，将交付文件写入 `/outbox`。
回复 `MEDIA:/home/hermes/.hermes/cache/documents/sandbox/<文件名>` 走现有文件发送链；命令可经原生 interrupt 取消。

## 未覆盖与限制

未验收自然语言飞书入站→模型自主选工具、手机打开附件或完整飞书 `/stop` slash UI；thread-interrupt 结果不能替代这些验收。
PDF 只验证可提取文本的公开样例，未证明扫描 OCR、复杂表格或版式重建；未做网络出站隔离。
空间不足需清理自身临时文件，无自动删除交付物；回滚不撤销已发送文件，也不删除工作数据。
Hermes 升级后需重验 Provider/工具枚举、输入、守卫、超时/中断及 MEDIA 负向/发送路径；未知入口插件形态由安装器拒绝。
本公开记录不包含测试群标识、发送资源标识、真实进程/用户编号、私有备份/日志路径或原始运行回执。
