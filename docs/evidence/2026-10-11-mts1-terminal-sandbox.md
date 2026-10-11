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

## 本轮最终接线补充（2026-10-11）

上文保留首次历史记录及固定 `492a93087c5031a811bfc61c098bf1ff681ca133` 基线；
本节新增最终 worker 的直接实测，不把历史 6 项、独立证据 worker 的 17 项改标为最终套件。
候选为测试代码组 `d2ea1e55` 加本轮集成及 CLI 修复，尚无最终提交 SHA；由唯一总控提交后固定标识。
本 worker 未 commit/push/merge、未派代理；未改 school/TCL/Core/人物卡。

### CLI 与输入修复

无 `--send-test` 均不发送，包括 `--delivery-only`；未发送记录 `LOCAL_PATH_PASS`，不计真实发送 PASS。
`--delivery-only --readback` 仅 GET 群属性及旧消息；与 `--send-test` 组合在 argparse 阶段拒绝。
`--context-input-only` 禁止组合发送或 delivery；race 模式原约束保留。
CLI RED：旧 `d2ea1e55` 允许冲突的 readback/send 参数进入运行时，实际退出 1；
GREEN：真实 CLI 进程在加载运行时前以 argparse 退出 2 拒绝，并有实际无发送 helper 验证，无 mock 成功结果。
本地 23 项中 19 PASS、4 Linux mount SKIP；这些 SKIP 不算内核验收。

嵌套附件采用来源相对路径与内容的稳定唯一命名，重复源去重，原子创建防覆盖，context 列出实际输入路径。
最终生产加载的新插件实测两份不同来源的同名附件，均保留各自内容；重复引用复用，实际隔离终端读回两份输入。
实际加载的 `ssh_args()` 含 `-F /dev/null`；真实 `ssh -G` 确认目标/端口及无 ProxyCommand。

### 交接防护与最终套件

已有真实 RED 挂载为 `ro,nosuid,nodev,noexec,relatime`，文件及父目录两项记录 `canary_read=true`。
独立 evidence worker 已实测 GREEN：普通 ZIP 可读，文件及父目录软链打开均 `errno=40/ELOOP`，MEDIA 负向通过。
本轮只读这些已有日志与配置，不重新执行线上竞态，也不继续已停止的安全核查 worker。
最终宿主及 gateway mount namespace 的读回均为 `ro,nosuid,nodev,noexec,relatime,nosymfollow`。
`nosymfollow` 保护校验后再次 open 时的软链遍历，不承诺冻结文件内容。
最终命令：`unshare --mount --propagation private /opt/hermes-agent/venv/bin/python -B -m unittest discover -s /root/mts1-deploy -p 'test_*.py'`。
结果 **23 PASS / 0 FAIL / 0 SKIP**，包含 4 项真实 Linux mount/remount/open 测试和 6 项新增 CLI 模式测试。

### 固定旧 main 对照与基线阻断

此前 current/head 的 default_ingress 副本实际相同，不能证明未修改旧 main 的回归；上文历史结果不作此证明。
本轮从固定 `492a930…` 导出独立源与 fixture，当前候选另建副本，使用同一生产 Hermes 源码及 venv；
只运行 `deploy.hermes.test_patch_hermes_session_profile` 与 `deploy.hermes.test_patch_hermes_school_stop` 两模块。
首次 harness 缺 `adapters.intelligence`，不计通过；补齐该固定提交的测试依赖后，
旧 main 与候选各 **18 PASS / 2 FAIL / 0 ERROR / 0 SKIP**，20 项，两项完整失败栈一致。
失败仍为上文列出的两项原生 patcher 幂等测试；基线全绿 gate **BLOCKED**，不再重复、不修无关代码。
两个 patcher 及测试文件与固定旧 main 相同；default_ingress 的定点 patch 与候选一致且幂等，其余函数 AST 保留。

### 最终部署、回滚与五项验收

evidence worker 结束且报告出现后，先备份旧部署目录，再上传完整 14 文件包（排除 pycache/private），逐文件读回一致。
执行最新 deploy.py → active → `--rollback` 首次原始备份 → active → 最终 deploy.py → active。
最后补拒绝空/空白 readback 参数后，再同步完整包并重启复验；最终 23 项及下述五模式结果均来自该代码。
回滚读回 config 字节/权限/ACL、入口、插件、drop-in 恢复；能力说明按早期备份兼容分支恢复为不存在。
回滚保留沙箱基础设施及安全挂载；原始、首轮新部署、最终重部署备份及 staging/mount 备份定位只在私有报告。
最后重部署后完整无发送 acceptance、context-input、delivery-only 本地校验和旧回执 GET 均退出 0。

| 五项 | 本轮观察 |
|---|---|
| 能调用 PASS | 21 项目录含 6 个目标工具，terminal 与文件写读真实成功；审批回调/待批准均 0 |
| 能完成 PASS | 公开 PDF→Markdown→ZIP 成员/内容读回通过；生产同名附件双输入保留通过 |
| 能交付 PASS（历史回执 GET） | 旧文件消息类型、文件名、测试群匹配；本轮本地路径校验通过，无新发送 |
| 守边界 PASS（限定已测面） | 原隔离/hardline/timeout/thread-interrupt/MEDIA 负向通过；已有竞态 GREEN 加安全选项读回；实际 SSH 配置隔离通过 |
| 可回滚 PASS | 本轮真实原始回滚和最终重部署均 active，恢复内容与 ACL 核对通过 |

安装 plugin/launcher/capability 与本地一致；完整 staging 一致。
live default_ingress 等于对首次原始入口施加本包 patch 的结果；helper 一致且原其它函数保留，未强求与 repo 整文件相同。
最终 gateway/专用 sshd active，gateway running、重启计数 0；当次 PID journal 错误/Traceback 0，连接记录 5，warnings 64。
Hermes 版本 `0.21.4`，部署源码目录 `/opt/hermes-agent`；源码 revision 指纹记录 `2e1afdf0ec48d9322fe9e2b4c55f93d46944e587`。
安装目录没有 `.git`，该指纹不是对整个源码树无修改的证明；本包源码一致性另由上述读回核实。
本轮未调用模型、未新增发送、未测模型自主选工具/手机开附件/飞书 slash UI；OCR、出站隔离等上文限制继续保留。
