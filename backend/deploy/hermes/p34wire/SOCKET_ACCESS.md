# P34 worker socket 的部署检查（本包未执行部署）

P3/P4 都属于 Hermes `default`，frugal 仍只做机票。片段里的
`--scope default` 是选择宿主配置的名称，不授予 owner/chat 权限。
Core 必须已有经审查的对应身份映射；当前 Core 的 `environment_scopes()`
只自动装配 frugal/secretary/secretary-school，不能因为启动参数写了 default
就宣称 Core 已配置 default。本包不改 Core、不重启服务。

在生产变更另行授权后，由运维检查实际 Core unit 的 User/Group、
RuntimeDirectory/RuntimeDirectoryMode、UMask，以及 socket 建立后的 owner/group/mode。
建议专用受限 IPC 组：目录 root 或 Core 服务身份持有、组可遍历但不可写，
例如 `0750`；socket `0660`，仅 Core 与受审查的 MCP 运行身份属于该组。
不要让 Hermes 加入能读 Core 凭据的组，不要 chmod 整个 `/etc/assisthub-core`，
不要 world-access socket 或给 Hermes 改代码、配置、socket 父目录的权力。
这些是部署建议；不应对现有服务盲目执行 chown/chmod/usermod。

以**实际 MCP 身份**运行只读检查（root 运行不证明 worker 可访问）：

```sh
python3 /opt/assisthub-lean/p34-code/deploy/hermes/p34wire/check_socket_access.py --socket /run/assisthub-core/core.sock
# 可选：仅建立并关闭 AF_UNIX 连接，发送零 RPC，不读取业务数据。
python3 /opt/assisthub-lean/p34-code/deploy/hermes/p34wire/check_socket_access.py --socket /run/assisthub-core/core.sock --connect
```

脚本记录有效 uid、补充组、各层目录/endpoint mode、失败原因，拒绝 symlink、
非 socket、不可遍历目录、非 sticky 的 group/world 可写父目录、world 可访问
socket，以及当前身份无法写入 socket。不会创建 socket、调整权限、读 env 或发送 RPC。
`--connect` 的成功只能证明当时 IPC 可连接，不证明 Core 的 scope/owner/chat 配置。
`acl_audited=false` 与 `core_scope_verified=false` 始终保留。

Linux 上另外由运维检查 `namei -l /run/assisthub-core/core.sock`、
`getfacl -p /run/assisthub-core /run/assisthub-core/core.sock`、`id hermes`，
以及专用组的完整成员名单。检查父目录 inherited/default ACL、ACL mask 与
endpoint 重建后是否保留授权；不把单次 mode 检查当作 ACL 审计。
没有 `getfacl` 时记作未审计，不假定没有 ACL。

需要后续单独验证：真实 default 当前 turn → 宿主入口 → Core scoped request；
不匹配 chat/owner/profile 被拒；Core usage 落账及 spool 恢复；取消后不能发送。
当前 worker 协议也无法回读并核验服务实际 owner/profile/chat，宿主缺少 live scope
verifier 时全部工具调用拒绝；需要后续 Core/可信 integration 提供核验路径。
通用 ingest 收据只能作为落库证据，不能当作授权。
这些验证不由 socket 检查脚本替代。回滚仅撤销新 consumer 的配置及最窄 IPC 授权，
保留 Core 数据、usage、artifact 与 delivery receipts，不改旧 consumer 的权限。
