# P34 default profile 的启动与宿主接入

P3 公网/GitHub 调查、P4 电子书都挂生产 Hermes `default`（秘秘主窗口、Lark）。
`frugal` 只做机票。仓库没有 secretary 生产 profile；旧
`secretary-p3.fragment.yaml`、`frugal-p34.fragment.yaml` 已移除。
新的 [default-p34.fragment.yaml](default-p34.fragment.yaml) 用 JSON-compatible YAML，
指向 `assisthub_p34_host:default_research` / `assisthub_p34_host:default_ebooks`。
只将这两个 `mcp_servers` entry 合入 default，再向原有平台 toolsets 追加精确的
`mcp-public-research`、`mcp-ebook-acquire`；不要用片段覆盖整份 config。
保留现有插件、其他工具和其他 profile，不加 terminal、通用 web 或 Core admin tools。
CLI allowlist 不提供授权；可信调用仍必须来自认证的 Lark/default 本轮事件。

真实宿主源码在 [adapters/p34_host](../../../adapters/p34_host/README.md)，
新增入口插件在 [default_ingress](../plugins/default_ingress/README.md)。
[host_bootstrap.sample.py](host_bootstrap.sample.py) 现在转调真实 factory，
不再以 NotImplementedError 模板代表已实现接入。配置/入口不可用仍须 fail closed。
返回合同保持 `StdioBinding(handler, trusted_ingress)`，handler 使用 canonical P3/P4 class；
handler 为 canonical 类型的受信子类；无参 callback 保守返回 None，
逐 call wrapper 核验插件签发的 `_host_ingress`、剥离该字段后才调用原 handler。
每次调用的认证事件、owner/chat/profile/scope、工具和 payload 必须经宿主核验。
静态 env 消息 ID、模型参数、JSON-RPC ID、随机 UUID 都不是认证凭据。
入口插件必须安装且在 default 的 PluginManager 配置中启用；文件存在不代表启用。

## 独立侧车与凭据

本包只交源码、配置片段和检查脚本，未部署、未改既有 profile、未调用真实服务。
后续部署先审查宿主 README 的配置/变量清单及 Core scope 映射，再单独授权操作。
安装侧车在 `/opt/assisthub-lean/p34-code`，`core/` 在此仅为固定基线客户端库，
不能切换共享 `current`、替换生产 Core release 或 SQLite writer。
侧车保留完整 `adapters/p34_host/` package。将本目录的
`host_bootstrap.sample.py` 作为转调 canonical package 的 shim，安装为片段
`--host-path /opt/assisthub-lean/p34-host` 中的 `assisthub_p34_host.py`；
不要单独复制带相对 import 的实现模块来冒充 top-level module。
解释器、源码、factory 和可信配置由 root 管理，Hermes 不可写。
新 MCP venv 使用既有 pin `pypdf==6.14.2`（Python >=3.9）：

```sh
python3 -m venv /opt/assisthub-lean/p34-venv
/opt/assisthub-lean/p34-venv/bin/python -m pip install -r /opt/assisthub-lean/p34-code/adapters/ebook_acquire/requirements.txt
```

`adapters.p34_host.launcher` 复用 P2 公开 env loader，只读取独立 `/etc/assisthub-mcp/luna.env`，不是整个 gateway env。
保持原 `/etc/assisthub-core/luna.env` 及其目录权限不变，不给 Hermes 原 Core 凭据组。
root 用 `python -m adapters.intelligence.stdio_env export --source SOURCE --output NEW`
从原 env 过滤 selected-provider 的变量；NEW 必须不存在，创建 `0600`。
安装新目录 root:受限运行组 `0750`、新 env root:受限运行组 `0640`，只读授权。
exporter 按 literal assignment 读取，不 source、不展开 shell；源没有 selector 时保留
原 OpenRouter 默认并导出显式 selector；inactive-provider 和其他源变量被过滤。
loader 拒绝 symlink、非普通文件、group-write/world-access、重复/额外/未选择 provider
变量及无效配置；exec 环境只含 selected P2 keys 和固定 PATH/PYTHONPATH/runtime flags。
入口密钥、Lark app 凭据、可信身份配置按宿主专用文件配置，不能塞入 P2 env 或模型输入。
真实值由用户/运维填写，本包不读取生产秘密；测试仅用合成变量和假 transport。

## 能力与验证边界

P3 使用公共 GitHub API（无 token、无 owned allowlist）和有 DNS/IP/redirect/字节/时限
约束的已知 URL GET。通用网页搜索未注入时保持 `unavailable`，可选注入点见宿主 README；
本包不修改 `adapters/web_search`，不启用 provider web 插件。
P2 通过公开接口创建每事件 ExecutionContext，usage 先写私有 spool 再提交 Core，
取消不能抹掉已经发生的 usage。
P4 只选择合法来源与可公开下载文件，不购买、不登录、不绕 DRM。
资源验证/身份不确定与“已完成下载”分开；当前 socket inline adoption 上限仍为 5 MiB。
Lark 只向本轮已认证、配置匹配的 chat 上传/发送/回读，持久化 delivery claim 后发送，
失败或未知投递不能自动重复发送。

[SOCKET_ACCESS.md](SOCKET_ACCESS.md) 和 [check_socket_access.py](check_socket_access.py)
覆盖第 5 项缺口的部署检查，不改 Core。特别注意 Core 的 env 自动 scopes 不含 default：
`--scope default` 不能自行创建 Core 映射。必须安装经审查的对应 scope/owner/profile/chat
配置及可实时核验该配置的可信 verifier。当前 factory 没有可用的 live verifier，
因此 discovery 可以启动，但全部 tools/call 拒绝；不能直接按片段部署后宣称能执行。
需后续 Core/可信 integration 包接入，本包不提供静态肯定 verifier。真实 Linux group/ACL、当前 gateway hook/PluginManager、
服务 scope、供应商可用性、文件手机收件都需要独立 live 验收；离线 fixture 不替代这些。

回滚先从 default 撤回新 toolsets/server entries 与 default_ingress 的启用配置，再重建受影响
MCP 子进程；撤回侧车即可，不切换 Core/current、不重启其他角色、不删数据库。
保留 usage/spool、请求/结果、artifact 与投递 receipt，unknown delivery 不自动重发。
本包的实际红/绿测试、未覆盖项、需要 Core 的后续修改统一写在
`.private/p34host/RETURN.md`（私有交接，不进入 Git）。
