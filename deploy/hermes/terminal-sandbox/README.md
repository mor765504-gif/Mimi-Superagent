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
  mount/IPC/UTS/cgroup 命名空间中运行；根只读、capabilities 全部剥离、禁止再建 userns。
  挂载 `/usr` 和必要证书/解析器文件为只读；不挂密钥、生产目录、主 profile、Core socket。
  网络与宿主共享，允许 curl 下载；本包不承诺网络出站隔离。
- `/workspace` 与 `/tmp` 可写；`/inbox` 只读；`/outbox` 可写。来自文档缓存的输入
  只逐个导入当前消息引用的 regular file，拒绝软链、越界和 >64 MiB 文件。
  不自动同步 SSH 后端的 credentials、skills、缓存或 sync-back。
- 工作区、inbox、tmp、outbox 共用 512 MiB ext4 镜像。单文件上限 128 MiB，
  每进程地址空间 1 GiB、每用户进程限制 96、CPU 时间 120 秒；
  整个沙箱 SSH service 内存限制 768 MiB、TasksMax=128、CPUQuota=100%；前台命令上限 120 秒，
  launcher 最终墙钟上限 180 秒。`/stop` 经 Hermes interrupt 触发逐命令 token 取消；
  禁止后台/force 参数越过守卫。不自动删除已交付文件；空间不足需清理自己的临时文件。
- 网关通过只读 bind mount 读取 `/outbox` 对应的
  `/home/hermes/.hermes/cache/documents/sandbox`。回复
  `MEDIA:/home/hermes/.hermes/cache/documents/sandbox/<文件名>` 使用原生飞书文档发送链。
  `gateway.strict: true`、`gateway.trust_recent_files: false`；不扩大 allow dirs。
  remote MEDIA fetch 只允许 `/outbox` 内规范路径，软链逃逸拒绝。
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

每次部署先备份 config、两个相关插件和主 service drop-ins；额外创建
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

## 验证

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s deploy/hermes/terminal-sandbox -p 'test_*.py'
ssh hk-vps 'cd /opt/hermes-agent && runuser -u hermes -- env HERMES_HOME=/home/hermes/.hermes PYTHONPATH=/opt/hermes-agent venv/bin/python /tmp/mts1-acceptance.py' < /dev/null
```

`acceptance.py` 直接经 `model_tools.handle_function_call`，不调用模型或向工作聊天发送。
`--delivery-only` 单独使用配置的测试群（先查询 `chat_mode=group`），走
`extract_media → filter_media_delivery_paths → _deliver_media_attachments → send_document`；
无测试群时只报本地路径结果。不得在不明回执后盲目重发。
实测记录与未覆盖项见 [MTS-1 报告](../../../docs/evidence/2026-10-11-mts1-terminal-sandbox.md)。
