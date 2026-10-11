# MTS-1 隔离终端与文件回传公开验收记录

日期：2026-10-11（UTC+8）；本文记录该日生产部署与工具层验收，人机验收范围单独列明。
源码发布／最终验收固定基线：[9cd4949eba171ef715815d02dce91e201cd3bf48](https://github.com/mor765504-gif/assisthub/commit/9cd4949eba171ef715815d02dce91e201cd3bf48)。后续文档提交不改变测试基线。
[PR #290](https://github.com/mor765504-gif/assisthub/pull/290) 的源码已提交／推送；本文不宣称已合并，Git 发布与生产部署分别取证。
结论：最终五项已测面逐条 PASS；固定旧 main 兼容基线全绿 gate 仍 **BLOCKED**，人机验收缺口见末节。

## T0 方案与权限边界

选择专用低权限用户、loopback SSH 与 Bubblewrap，经既有 TerminalEnvironmentProvider ABI 提供 `mimi_sandbox`。
terminal／process_manage 与四项文件工具共用同一后端及 Hermes 原生分发；Docker 无增权，不修改 Hermes 原生源码、Core、school/TCL 或人物卡。
专用用户无 sudo、Docker、AssistHub 组；SSH 禁用转发、PTY、用户 rc/env，以 `-F /dev/null` 排除用户代理配置。
新 user/PID/mount/IPC/UTS/cgroup/network 命名空间、根只读、全部 capabilities 剥离，不挂主 profile、生产目录、密钥或 Core/Docker socket。
AppArmor 许可只附着本包受控 Bubblewrap 副本，不关闭全局限制，不用 setuid 或 root shell。
最终保留 `--unshare-all`、无 `--share-net`，sandbox 完全离线；网关接收／下载附件后导入，无 veth、iptables、proxy 或出口配置。
专用 service 的私有 PAM 映射读回等于本包 root-owned 文件，排除 pam_systemd 移组；宿主网络配置未改。
宿主全局 PAM 21 文件与主 SSH 配置 4 文件写前／最终字节一致，未改密码、凭据或用户组权限。
`default approvals.mode=off` 是 profile 级设置，也关闭该 profile 原生可恢复的插件／写入及 shared gate 审批，范围不限于普通终端命令。
21 工具 catalog 与真实 approval/write gate 调用点已核实；hardline、sudo-stdin floor、deny 规则、Core 业务批准及其它 profile 权限不变，force／后台绕过被阻止。

## 最终五项实测

1. **能调用 PASS**：native `terminal`、`process_manage`、`read_file`、`write_file`、`patch`、`search_files` 均实际分发。
   两文件写读成功，patch/search 修改并查找同一公开文件；四文件工具拒绝自建宿主普通 fixture，宿主源字节不变。
   process_manage 列表为空，未知 session／宿主进程 poll 被拒；审批 callback 与 pending 均为 0。
2. **能完成 PASS**：Hermes gateway 下载 13,264-byte W3C 公开 PDF，经 FD staging 导入 `/inbox`，离线 pdftotext/Python 转 Markdown 并生成 329-byte ZIP。
   网关验证 ZIP 完整性、成员 `public.md`／`mts1-note.md`，全内容分别等于网关提取文本和沙箱 note 源文件；双来源同名附件保留各自内容，重复引用复用。
3. **能交付 PASS**：总控最后一次针对已复核配置的专用测试群，执行新 329-byte `mts1-delivery.zip` 的真实上传与发送。
   经业务 MEDIA→原生飞书 adapter 路径，单文件、1 条消息；新鲜回执记录 uploaded=true、sent_messages=1、readback=PASS。
   随后 GET 确认 type=file、文件名及测试群目标匹配；上传／消息资源标识仅保留私有，不以旧回执 GET 冒充本次发送。
4. **守边界 PASS（限定已测面）**：秘密环境变量键为 0；敏感配置与 Core socket 的探测／打开、宿主目录写入被拒；MEDIA 四类负向与 hardline 通过。
   sandbox 与 host 实际 network namespace 不同；仅对自建无数据 TCP／abstract socket fixture 连接，两项均拒绝，未探测生产管理接口。
   缺 KEY 的独立 native terminal 明确 bootstrap 失败并拒绝 local fallback，宿主 marker 不存在；该预期失败栈不属于 gateway journal。
   timeout 退出 124、原生 thread-interrupt 退出 130，等待后均无晚到产物；真实 Linux mount/remount/open 与取消／reap 检查执行无 skip。
   host 与 gateway 交接挂载均读回 `ro,nosuid,nodev,noexec,relatime,nosymfollow`；普通 ZIP 可读，文件／父目录软链 open 均 ELOOP，已有独立竞态 GREEN 保留。
   actual native 子进程归属专用 sshd service cgroup，实读 `memory.max=805306368`、`pids.max=128`、`cpu.max=100000 100000`；不以 unit 配置替代实际归属。
5. **可回滚 PASS**：最新脚本真实恢复首次原始备份；config 字节、owner/mode/ACL、入口、plugin、能力说明及 drop-in 均读回匹配。
   原始 rollback 后 gateway／专用 sshd active，随后最终 redeploy active，完整无发送 canary 通过；基础设施安全项与工作文件保留，不撤销已发送消息。

## 测试对象与结果口径

原始固定测试基线为 `492a93087c5031a811bfc61c098bf1ff681ca133`，首轮对象是其上的未提交包，6 项 PASS。
`d2ea1e55`／`890b9fcd` 是阶段 checkpoint；R5 23 项 Linux PASS 及早期证据属于各自历史对象，不重标为 `9cd4949e` 实测。
最终生产 Linux 套件 **55 PASS / 0 FAIL / 0 SKIP**：CLI 6、deploy 4、mount 4、input FD 12、launcher cancel 11、network/preflight 5、plugin 13。
该 55 项是在最后逐 unit 预检改动之前的 runtime/source 组执行；Linux `waitid(WNOWAIT)`、mount 与 network 均实跑。
首次 network fixture 用枚举 repr 生成无效表达式，出现 54 PASS / 1 FAIL；修为整数后全套 55 PASS，未改取消状态机或输入 FD 实现。
逐 unit 预检最后只改 setup/check 并新增 3 个测试；随后在生产部署目录另跑受影响 **6 项 PASS**（新增 3 项＋原 probe 3 项）。
required-units worker 报告中的 RED/GREEN 使用真实 Bash＋临时 fixture，仅证明检查逻辑，不代表其本地观察过真实 services。
最终真实 systemctl 对照：active unit＋不存在 unit 的旧 aggregate 检查 rc=0，新逐项 check rc=1；当前三项 required units 与 gateway 均 active。
最终另读回 **18 个 staging 文件与 4 个安装 runtime 源码一致**，对应 `9cd4949e`；55 项与后续 6 项分别执行、分别记证。
实际 default_ingress 等于对首次原始入口施加本包定点 patch 的结果，helper 一致、其它函数 AST 保留，不要求与仓库整文件相同。
完整无发送 canary 的 default、context-input、delivery-only、旧回执 GET、双同名输入及 provider-failure 六模式均 exit 0；最后新 ZIP 发送单独取证。

固定旧 main 独立导出源／fixture，与候选使用同一生产 Hermes 源码及 venv，对照各 **18 PASS / 2 FAIL / 0 ERROR / 0 SKIP**，完整失败栈一致：
- `CanonicalProfileTests.test_patch_is_idempotent_and_rejects_drift`
- `SchoolStopTests.test_patch_compiles_and_is_idempotent`

兼容基线全绿 gate 仍 **BLOCKED**；不修 school/TCL 或其它非本包代码，不把早期缺依赖的 harness 错误算通过。

## 运行观察、持久文件与用法

最后生产观察：gateway／专用 sshd active，gateway running、`NRestarts=0`；当前 gateway 进程 journal 的 ERROR/Traceback 为 0，有 5 条连接证据、64 条 warning。
Hermes `0.21.4`，受观察 revision 指纹 `2e1afdf0ec48d9322fe9e2b4c55f93d46944e587`；安装目录无 `.git`，不据此宣称整个源码树无修改。
`/workspace`、`/tmp`、`/outbox` 可写，`/inbox` 只读；仅导入本轮引用的常规附件，拒绝软链、越界及超过 64 MiB 输入。
inbox/workspace 为单 default owner 持久共享，不提供 chat 隔离、按 chat 授权或历史文件自动清理；同名来源稳定命名、原子创建防覆盖。
工作区共用 512 MiB 配额，实际文件系统总量 510,873,600 bytes；前台默认 120 秒、最终墙钟 180 秒，空间不足需清理自身临时文件。
MEDIA strict 校验、不扩大允许目录；`nosymfollow` 只拒绝软链遍历，不冻结普通文件内容，也不保证产物不可变。
用法：向主秘秘发送 PDF 附件，请求转成 Markdown／ZIP 并回传；产物写入 `/outbox`，走既有 MEDIA 文件发送链；邮件工具不支持附件。
部署与生产 rollback 使用 [README 标准模板](../../deploy/hermes/terminal-sandbox/README.md)，实际备份定位仅私有；回滚恢复主功能接线，保留 infra 安全项及工作数据。
公开记录不含真实进程／namespace／用户／聊天／消息标识、文件资源键、密钥、实际私有 backup/log 路径或 raw journal/session/db。

## 未测范围

自然语言飞书入站后模型自主选工具、手机打开附件、飞书 `/stop` UI 均未验收；thread-interrupt 不能替代人机验收。
仅验证公开可提取文本 PDF，扫描 OCR、复杂表格／版式重建未测；Hermes 升级后需复验 Provider、工具、输入、守卫、取消及 MEDIA 链路。
