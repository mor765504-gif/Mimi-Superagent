# 主秘秘隔离终端与文件回传（MTS-1）

只部署主网关的 default profile。`terminal`、`process_manage` 与
`read_file/write_file/patch/search_files` 使用 Hermes 原有分发和文件操作实现；
`mimi_terminal_sandbox` 经现有 TerminalEnvironmentProvider ABI 提供 `mimi_sandbox` 后端。
没有修改 Hermes 原生源码、Core、school 配置或人物卡。能力说明由已有
`default_ingress.pre_llm_call` 注入，后端插件的同类钩子仅导入本轮引用的附件。

## 边界与文件流

- 网关通过专用密钥连 `127.0.0.1:2227` 的专用 sshd；只准 `mimi-sandbox` 公钥登录，
  无 PTY、转发、用户 rc/env。用户仅在同名组，无 sudo、Docker 或 assisthub 组。
- sshd 强制进入 root 管理的 launcher。用户命令只能在 bubblewrap 的新 user/PID/
  mount/IPC/UTS/cgroup/network 命名空间中运行；根只读、capabilities 全部剥离、禁止再建 userns。
  挂载 `/usr` 和必要证书/解析器文件为只读；不挂密钥、生产目录、主 profile、Core socket。
  保留 `--unshare-all`，删除 `--share-net`，独立 network namespace 无出口，拒绝宿主 localhost/abstract socket。
  不配置 veth、iptables、proxy 或出口网关，不改变宿主网络。工作区离线，处理已有网关导入的本轮附件；
  网页抓取仍使用原网关 web 工具，不承诺 shell curl 可用。
- `/workspace` 与 `/tmp` 可写；`/inbox` 只读；`/outbox` 可写。来自文档缓存的输入
  只逐个导入当前消息引用的 regular file，拒绝软链、越界和 >64 MiB 文件。
  不自动同步 SSH 后端的 credentials、skills、缓存或 sync-back。
  嵌套来源采用原文件 stem、来源相对路径与内容的 SHA256、原扩展名组成稳定名称；
  不同目录的同名附件不会覆盖，重复来源只导入一次。根目录单文件可保留 basename；
  名称已占用且内容不同则使用唯一名称，以原子 create-if-absent 发布，跨调用也不覆盖。
  重复导入相同来源和内容复用已有输入；context 列出实际 `/inbox/<名称>`，按该路径读取。
  SSH 使用 `-F /dev/null`，忽略用户 SSH 配置及其代理设置。
  inbox 是单个 default owner 共享持久工作区，不提供聊天间隔离、按 chat 授权或历史文件自动清理。
- 工作区、inbox、tmp、outbox 共用 512 MiB ext4 镜像。单文件上限 128 MiB，
  每进程地址空间 1 GiB、每用户进程限制 96、CPU 时间 120 秒；
  专用 sshd 以 `BindReadOnlyPaths` 映射 root-owned 私有 PAM account/session 配置，排除 `pam_systemd` 移组；
  不改全局 PAM、主 SSH、密码或用户凭据。资源约束必须通过实际 native 子进程宿主 `/proc` cgroup 和
  `memory.max`/`pids.max` 读回证明：内存限制 768 MiB、TasksMax=128、CPUQuota=100%；前台命令上限 120 秒，
  launcher 最终墙钟上限 180 秒。`/stop` 经 Hermes interrupt 触发逐命令 token 取消；
  禁止后台/force 参数越过守卫。不自动删除已交付文件；空间不足需清理自己的临时文件。
- 网关通过只读 bind mount 读取 `/outbox` 对应的
  `/home/hermes/.hermes/cache/documents/sandbox`。回复
  `MEDIA:/home/hermes/.hermes/cache/documents/sandbox/<文件名>` 使用原生飞书文档发送链。
  `gateway.strict: true`、`gateway.trust_recent_files: false`；不扩大 allow dirs。
  remote MEDIA fetch 只允许 `/outbox` 内规范路径，软链逃逸拒绝。
  host bind 还必须实际具有 `ro,nosuid,nodev,noexec,nosymfollow`。Linux 的
  `nosymfollow` 在 gateway 每次 open 时拒绝文件和父目录软链（`ELOOP`），
  防止 sandbox 在 Hermes 校验返回路径字符串后、SDK 重新 open 前替换路径。
  `ro` 本身不能阻止另一个 RW 源视图修改目录；sandbox 的 `/outbox` 仍然可写。
  setup 对已激活的 bind mount 也显式执行
  `remount,bind,ro,nosuid,nodev,noexec,nosymfollow`，再用 `findmnt` 检查所有 VFS 选项；
  kernel 不支持或实际缺少选项时失败退出，不降级。部署前必须在目标 kernel 实测；
  Ubuntu kernel `6.8.0-31-generic` 已通过真实 mount/open 验证。
  此保障拒绝 symlink traversal，不冻结文件内容，也不承诺产物内容不可变。
- default 的 `approvals.mode: "off"` 是 Hermes 现有的 profile 级配置，亦关闭该 profile
  原生可恢复的插件/写入审批；不等同于 Core 业务批准或其它 profile 的审批。
  后端明确 `skip_container_guards=False`，hardline、sudo-stdin floor 与原 deny 规则保持；
  `force` 被 pre_tool 钩子清除。不开 code/browser/安装工具集。

Ubuntu 24.04 的 AppArmor userns 许可按
[发行说明](https://documentation.ubuntu.com/release-notes/24.04/)配置：
只附着本包 root-owned、`root:mimi-sandbox 0750` 的 bubblewrap 副本。
全局 sysctl、AppArmor 服务和 `/usr/bin/bwrap` 不变；不使用 setuid 或 root shell。

## 部署与回滚

先由 root 安装发行版依赖：`apt-get install bubblewrap poppler-utils curl acl`。
把本目录上传到 root 的部署目录，执行：

```sh
ssh hk-vps '/opt/hermes-agent/venv/bin/python /root/mts1-deploy/deploy.py' < /dev/null
ssh hk-vps '/opt/hermes-agent/venv/bin/python /root/mts1-deploy/deploy.py --rollback /root/runcaihub-backups/mimi-terminal-sandbox-<ts>' < /dev/null
```

部署前另行私有备份本包 launcher、专用 unit、要改的 AppArmor/mount/PAM/sshd 配置及完整 staging；
记录实际私有路径，不进 Git。deploy.py 每次还备份 config、两个相关插件和主 service drop-ins；额外创建
`config.yaml.bak-terminal-sandbox-<ts>`，保留 owner/mode/ACL。配置变换幂等，
备份目录按时间唯一。专用用户/目录/镜像/挂载/sshd setup 幂等并预检实际命令可运行。
默认插件原为软链时先复制并脱离，避免修改共享 release。

`--rollback` 恢复原 config、default_ingress、后端插件、能力说明和新增 drop-in，
再重启主网关。沙箱用户、OS 包、AppArmor profile、专用 sshd、挂载和工作文件保留，
防止回滚丢失产物；原主窗口配置不再暴露该能力。回滚不是删除用户数据的操作。
第一次失败的预检也会恢复主窗口配置；不会改主 sshd、Docker、Core 或其它 profile。

Hermes 升级后必须重跑工具枚举、文件写入、hardline、timeout、interrupt、输入导入与 MEDIA
负向测试；Provider ABI、BaseEnvironment 和 default_ingress 的源形态可能变化。
本包没有原生 Hermes 补丁；`ingress_patch.py` 仅对 default_ingress 的已知 hook 做定点变换，
拒绝半补丁/未知形态并保留现有 P34 拒绝措辞与 stop 逻辑。

已部署基础设施的 mount 安全修复可以单独执行，不调用 `deploy.py`，不重启网关或 sshd：

```sh
# 先用唯一时间戳目录备份原 mount unit 和 /root/mts1-deploy 的对应文件。
ssh hk-vps 'bash /root/mts1-deploy/setup.sh --handoff-only' < /dev/null
ssh hk-vps 'findmnt -M /home/hermes/.hermes/cache/documents/sandbox -o TARGET,SOURCE,VFS-OPTIONS,FS-OPTIONS' < /dev/null
```

回滚只恢复主功能接线，保留基础设施与工作数据。现有 `nosymfollow`、离线 network namespace
及专用 PAM/cgroup 安全选项不恢复到不安全状态；原始备份不用于撤销这些新增安全边界。

## 验证

最终包上传/部署前必须检查 CP 的 `MTS1-STATE.json` 输入 owner 为 `integrated`，且 `CANDIDATE_READY` 存在；
不能将旧 plugin 当成最终版本，也不自动吸收其它 scope 文件。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s deploy/hermes/terminal-sandbox -p 'test_*.py'
ssh hk-vps 'cd /opt/hermes-agent && runuser -u hermes -- env HERMES_HOME=/home/hermes/.hermes PYTHONPATH=/opt/hermes-agent venv/bin/python /tmp/mts1-acceptance.py' < /dev/null
```

`acceptance.py` 直接经 `model_tools.handle_function_call`，不调用模型。
默认模式和单独 `--delivery-only` 只校验本地产物/媒体路径，均不发消息；
只有显式 `--send-test` 才允许走既有测试群的文档发送链，先 GET 确认 `chat_mode=group`，
不会选择私聊/工作群。未发送只记录 `LOCAL_PATH_PASS`，不计真实交付 PASS。
`--delivery-only --readback <旧回执>` 仅 GET 旧测试群消息与群属性；拒绝组合 `--send-test`。
`--context-input-only` 禁止组合发送或 delivery 模式；race 模式仍禁止组合其它验收模式。
本轮生产复验禁止新发送，只读旧回执；不得在不明回执后盲目重发。
已有安全竞态 RED/GREEN 日志及实际 mount 选项读回支持交接防护，本轮不再执行线上竞态。
普通 acceptance、input-only、provider-failure-only 和受影响单测都在私有 Linux mount namespace 实跑：

```sh
ssh hk-vps 'unshare --mount --propagation private /opt/hermes-agent/venv/bin/python -B -m unittest discover -s /root/mts1-deploy -p "test_*.py"' < /dev/null
```

历史竞态检查通过专用 sandbox SSH 创建普通 ZIP，Hermes 身份校验并打开后，在 sandbox
替换为 canary 文件/父目录绝对软链，再 open 原安全路径：必须得到 `ELOOP`。
同时检查默认 strict MEDIA 负向策略。canary 和所有本轮临时文件在退出时清理。
`test_handoff_mount.py` 在独立 Linux mount namespace 使用真实 mount/remount/findmnt/open，
覆盖首次/已有挂载的幂等、源可写、host 只读、文件与父目录软链拒绝、挂载失败和实际选项断言；
仅模拟 namespace 外的 systemd 激活。macOS 跳过该 Linux 测试，不能算 kernel 验收。
实测记录与未覆盖项见 [MTS-1 报告](../../../docs/evidence/2026-10-11-mts1-terminal-sandbox.md)。

网络测试仅创建无数据临时 TCP/abstract socket fixture，确认宿主可连后证明沙箱拒绝且 namespace 不同；
不连接现有管理服务。W3C 公开 PDF 由 Hermes 用户在 gateway 侧下载至普通 documents cache，
经实际 `stage_documents` 导入 `/inbox`，沙箱执行 pdftotext/Python→Markdown→ZIP，网关读回核对内容。
六工具均通过 native dispatch：patch/search 修改和查找同一公开文件并拒绝宿主 fixture 路径；
process_manage 只做 list/未知 session/宿主 PID 拒绝，不启用后台。
独立验收进程的 `--provider-failure-only` 临时设置不存在的 KEY、唯一 task，native terminal 必须报错，
不 fallback 到 local、不运行真实宿主命令；恢复该进程变量，不修改 live key/service。
setup 预检分别断言 `id`、`python3 --version`、`pdftotext -v` 成功，无 head/pipeline 掩盖失败；
故障 fixture 证明失败不继续 gateway 配置，每次 SSH 预检使用唯一 token。
