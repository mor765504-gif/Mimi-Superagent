# P34 default 宿主集成

状态：Core v16 已提供 default 服务身份查询和持久 turn/operation 接线；本轮本地 AF_UNIX 验证见测试命令。尚未部署，生产 default 绑定、密钥、侧车目录、Hermes PluginManager、供应商和手机收件均未验收。

## 安装与配置合同

保留侧车源码的完整 `adapters/p34_host/` package；该模块有相对 import，不能单独改名复制为顶层模块。将 [host_bootstrap.sample.py](../../deploy/hermes/p34wire/host_bootstrap.sample.py) 安装为 root 管理的 `host-path/assisthub_p34_host.py` shim。入口为 `assisthub_p34_host:default_research` 和 `:default_ebooks`，`scope=default`。主 profile 是 default；frugal 只保留机票。本包仅给两个现有 adapter 的 `__main__` scopes 加 default，保留历史兼容。

独立 launcher：

```sh
python -m adapters.p34_host.launcher --env-file /etc/assisthub-mcp/luna.env \
  --server public-research --bootstrap assisthub_p34_host:default_research \
  --socket /run/assisthub-core/core.sock --scope default \
  --host-path /opt/assisthub-lean/p34-host
```

launcher 不带 `launch` 子命令。它调用 P2 公开 `load_luna_env`，只输出 selected provider 配置、标准 PATH、审查后的 PYTHONPATH、Python 控制变量，以及四个明确允许的宿主选路变量：`ASSISTHUB_NOTIFY_BACKEND`、`ASSISTHUB_WECOM_OUTBOX`、`ASSISTHUB_WECOM_OWNER_USERID`、`ASSISTHUB_WECOM_CHAT_ID`；不继承 session/Lark/GitHub/proxy 环境。ebook server 对应 `--server ebook-acquire --bootstrap assisthub_p34_host:default_ebooks`。P2 的旧 launch CLI 不支持 default，本包不修改它。

固定配置路径 `/etc/assisthub-mcp/p34-host.json`（operator 预置，测试仅 patch 此路径）：

```json
{
  "identity": {"owner": "<Core owner>", "chat": "<current Lark chat>", "profile": "default", "scope": "default"},
  "key_file": "/etc/assisthub-mcp/p34-ingress.key",
  "state_dir": "/var/lib/assisthub-p34",
  "document_env": "/etc/assisthub-mcp/p34-lark.env",
  "archive_allowlist": []
}
```

配置、签名 key 和 document env 必须 regular、无 symlink、root 或运行用户所有、0600 或 root:受限组 0640，目录链不能被 group/world 写入。key 至少 32 bytes，由 operator 创建，本包不生成或填凭据。state_dir 及 ingress/usage/downloads/deliveries 子目录为运行用户的 0700，文件 0600；这是同 UID 信任边界，不隔离同 UID 恶意进程。事件状态默认最多 10000 个，满时拒绝新事件；不自动删除审计或未决发送记录。保留需要的历史记录，由部署方审查后维护容量。

Lark 凭据只按变量名从上述独立 env 读取：`P34_LARK_APP_ID`、`P34_LARK_APP_SECRET`，不接受额外变量、不读取 ambient env。当前固定海外 origin `https://open.larksuite.com`。窄权限需上传文件、bot 向当前会话发送文件消息、读取该消息（通常 `im:resource` 或上传子权限、`im:message:send_as_bot`、相应消息读取权限，实际 scope 以应用控制台核对）；无其他 Lark API、购买、登录或 DRM 绕过。

## 真实逐 call 桥接与 Core gap

default profile 启用新 [default_ingress 插件](../../deploy/hermes/plugins/default_ingress/)；同进程用已绑定的 `gateway.session_context` ContextVars 读取本轮 profile/platform/user/chat/message，**没有 os.environ 身份 fallback**。精确工具名由当前 Hermes `tools.mcp_tool_schema.mcp_prefixed_tool_name` 运行时计算，禁止后缀匹配；server 名固定 `public-research`、`ebook-acquire`。缺 Hermes helper 时阻止工具，不猜名字。宿主以受信渠道绑定 `{platform,sender_id,chat_id}` 校验入口；`feishu` 规范化为 `lark`，每个绑定均映射到同一 Core default 身份。要求 `profile=default` 且 `chat_type` 为 `dm`、`p2p` 或 `private`，缺类型、群聊、绑定不匹配均拒绝。模型和 session 环境变量不能声明绑定。本地真实 Hermes ContextVars/helper 已验证；实际生产 PluginManager 和 Lark 入口仍由总控验收。

插件登记 Core `hermes` source 的 turn/operation **证据**，私有持久状态拒绝同 event/tool 的参数冲突，向 MCP 参数注入 `_host_ingress` capability。它绑定真实 event、owner/chat/profile/scope、精确 tool、参数 hash、300 秒过期与 HMAC 签名；不出现在 model schemas。重新发行同事件的同操作只刷新有效期，稳定 operation request_key 不变。模型伪造字段会被插件移除并覆盖。

`StdioBinding` 保持 canonical 类型：handler 是 `ResearchMCPServer` / `EbookMCPServer` 子类，**无参 callback 刻意返回 None**。逐 call 授权发生在 privileged wrapper `.handle`：验证签名、期限、参数、持久化事件/取消状态及 live Core mapping，剥离 `_host_ingress` 后以稳定 request_key 调用 canonical handler。它不依赖 MCP 子进程内 contextvars、启动 env、JSON-RPC id 或 static last-current。所有 saved-result reads 也经过同一 gate。

`configured_bridge` / 两个 default factories 使用 `SignedP34Client` 实时请求 Core `p34/identity`，返回 Core 实际绑定的 scope/owner/profile/chat，与私有 host 配置逐项核对。请求采用现有入口 key 的独立 HMAC domain，绑定完整 operation/args/签发时间（300 秒窗口）；缺 key/身份/服务时拒绝。此 key 不在 MCP schema、模型输入或 P2 env 中，同 UID 可读 key 的代码仍在同一受信边界。

Core env 需新增 `DEFAULT_OWNER_ID`、`DEFAULT_CHAT_ID`、`DEFAULT_P34_KEY_FILE`，见 [env 示例](../../deploy/systemd/p34core.env.example)。只使用实际 default 入站身份，不能复用 FRUGAL 或 SCHOOL。Core key 与 host `key_file` 字节相同（32–4096 原始字节），由操作员生成并分别安装；Core 目录保持 school 不可读，host 文件仅授权 default 运行 UID 读取。渠道 ID 只由宿主受信配置提供，不把企业微信 userid/chat 传入 Core 身份字段；Core 的默认 owner/chat 保持原值。

v16 新增 `p34_turns` / `p34_operations`，保存身份、message/input hash、工具/参数 hash、稳定 request key 及取消状态，不保存原对话。register/authorize 重复幂等，同事件或工具不同 payload 拒绝，取消跨进程/重启保留。Core 拒绝普通 research/resources `scope=default`，default 业务调用经相同服务认证及已登记工具 grant，saved reader grant 不可写。generic ingest 仅保留证据，不能授权。

## P2 / P3 / P4 实际行为

P2 公开依据是 `adapters/intelligence/{__init__,ports,contracts,usage}.py` 和 programme `EXECUTION.md`/`WORKPACKAGES.md` P2（已归档至 `docs/history/2026-09-29-mimi-upgrade/`）；当时基线没有 intelligence/README.md，现行说明见 `adapters/intelligence/README.md`。本包使用 `ExecutionContext`、`make_port`、`UsageSink(CoreClient.record_usage, private usage)`，每个 event/execution 创建 context，只授予公开读取。模型配置仅来自显式 env。usage 先 fsync 私有 spool 再 Core submit，失败记录保留，按 attempt_id replay；不会重复调用模型来补账。

`DurableCancel` 在每次 P2 边界读持久取消状态和 Core request 状态；事件取消由已认证 native `/stop` 的 `pre_command` consumer 调用 `IngressBridge.cancel` 写入，目标仅取同一 native session 已登记 running turn 的 event 快照（不扫描历史，不新增 MCP cancel 工具）。已提交的模型响应仍落 usage，后续模型/公开工具不调用，Core 保存取消状态并拒绝结果。P34 业务调用通过请求局部 commit fence，在研究/资源事务取得 writer lock 后及提交前复核持久 turn 状态；cancel 已返回后，先前通过入口检查的业务写入也不能提交。服务外部 IO 不持有 writer lock；usage 与既有发送结果恢复保留原许可。P4 downloader 每次 chunk 前后通过 optional host cancelled callback 检查事件状态，取消时 Core request 也转 cancelled并清理临时文件；Core 调用、文件上传、发送，以及 token 获取后的写动作重新检查取消；GET readback可保留给后续受信恢复。取消为边界间合作式，不能撤回已进入供应商网络的请求。

P3 使用 GET-only pinned peer HTTP：killable DNS subprocess、所有 DNS 答案及实际 peer 公网校验，TLS SNI/证书和 Host 保留原 hostname，禁 ambient proxy/auth/cookies、重定向、压缩响应，absolute deadline watchdog，重复/冲突/不完整 framing 拒绝。GitHub 固定公共 API origin，无 token、无 owned allowlist。PublicTextPort 单个已知 URL 200000 bytes/15s，并在 P2 tool 前执行 allowed_domains 策略。默认通用网页搜索 **unavailable**；可在受信 `build_research(web_search=port)` 注入 async `search_public(query, *, allowed_domains)`，返回 `{status, sources, coverage_gaps}`（source 使用既有 P3 evidence shape）。host 组合公开 registry 的 `search_web`，计入 P2 local/web allowance并收集经 domain 检查的来源；没有 P3-WEB import/修改，没有默认搜索供应商。

P4 使用 Open Library metadata + bounded IA metadata/file selection。IA 仅接受 explicit CC public-domain/CC0/CC BY/CC BY-SA 标准 https licence URL，或 operator 逐 item 审查 allowlist；`direct_download` 标志本身不足证明许可，无权利证据改 metadata_only，无下载 URL。借阅、preview、private/login 维持原限制，不能由 allowlist强行变 direct。每页 5 item、每 item 最多20文件；超限报 source unavailable而不称覆盖完整。

下载复用资源 downloader 的 DNS/pin/size/deadline/私有临时路径与文件验证，Core inline adoption 仍限 5 MiB。HTTP transport不跟重定向；P4 downloader负责每跳重新校验公网目标。文件发送前持久 unknown claim，Core 和 host 都拒绝重复发送；只有严格匹配 message_id/chat_id/file_key 的 GET 回读返回 sent，并附 Core 必需 delivery/chat/message/evidence_ref。超时、错回读、持久化失败保持 unknown，不自动重新发送。receipt 不表示用户设备已打开文件。

## 本地验证与回退

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest discover -s adapters/p34_host/tests -v
```

测试保留 TCP/DNS tripwires 和假模型/Lark/metadata/download；`test_actual_socket.ActualHostSocketTests` 使用真实 CoreServer AF_UNIX，另验 configured factory 与真实 Hermes ContextVars/helper。真实 socket 不等于生产 Linux UID/ACL 或用户设备验收。原始 fixture 仍单独保留。

回退先移除 default 新 MCP toolsets/插件，再停止其侧车进程。保留 usage spool、Core resource/research结果、artifact、delivery receipts和取消状态。不要删除未决发送记录、改变网络或扩大凭据组。v16 是新增迁移；旧 v15 writer 不能直接打开 v16 DB。回退先禁用 P34 入口，保留支持 v16 的 Core；只有尚无新写入且获批准时才可恢复迁移前一致备份。

## G2 r1 渠道绑定、投递与目录叠加

`identity` 始终是 Core 唯一的规范 default 映射。省略 `bindings` 时自动保留现有
`identity.owner/chat` 的 Lark 绑定（旧配置的 `identity.platform=feishu` 也规范化为 lark）。
显式 `bindings` 是完整的渠道绑定列表；每项必须恰好含 `platform`、`sender_id`、
`chat_id`。显式 wecom 项的 sender 必须等于宿主环境的 `ASSISTHUB_WECOM_OWNER_USERID`。
只填 Lark 配置且不设置该变量时拒绝 wecom。

宿主环境设置非空 `ASSISTHUB_WECOM_OWNER_USERID` 时，自动加入企业微信绑定。
其 chat 依次取 host JSON 的 `wecom_chat_id`、`ASSISTHUB_WECOM_CHAT_ID`；两处都未设置
或为空白时启动失败，错误为 `wecom_chat_id_required`，绝不回退为 owner userid。
已有显式 wecom binding 时不再自动追加，避免意外允许额外 chat。
显式 binding 的非空 `chat_id` 也属于明确配置；构造 `IngressBridge` 时同样强制
所有 wecom sender 等于宿主环境的 owner，不能通过直接调用构造器绕过。
停止飞书入口时设置 `"bindings": []` 并保留企业微信环境配置；**不要删除或改写
Core 的 `identity`**。配置变更后重新加载插件/侧车；已驻留 bridge 只使用创建时的绑定。

Hermes 只读快照 `hermes-agent-hk-20261017` 的 WebSocket adapter 将
`str(body.get("chatid") or sender_id).strip()` 交给 `build_source`，私聊类型 `dm`。
直接调用快照的实际 `BasePlatformAdapter.build_source` 已确认：无 chatid 时
`chat_id=userid`；有 chatid 时保留原值。callback adapter 使用复合 user/app key，
若生产启用该入口，须根据实际 source 配置 `wecom_chat_id`，不能假定等于 userid。
部署时由总控从线上已认证 owner 私聊的入站日志提供实际 `source.chat_id` / `body.chatid`
及对应 sender，核对 adapter 的上述规则后填入 JSON 或宿主环境（也可填显式 binding）。
本施工包不读取线上日志、不猜测 ID；即使日志证实 chatid 恰好等于 userid，也必须显式填写。

default_ingress 的 owner 来自 `agent.secret_scope.get_secret('ASSISTHUB_WECOM_OWNER_USERID')`，
宿主/侧车构造器和 outbox consumer 从各自 `os.environ` 读取同名项。这三处必须配置为
同一个企业微信 userid（不要填入 DM chatid），gateway 与 MCP launcher 均须取得该环境项。
secret scope 与宿主环境不一致时，session sender 无法同时通过插件与 bridge 的绑定检查，
入口 fail closed：不登记 turn、不签发 capability、不执行 P3/P4；仅可能进行只读 Core 身份核对。

Lark message id 保留历史 namespace，并拒绝 `p34-platform:` 保留前缀；企业微信使用
`p34-platform:wecom:<message-id digest>`。Core 只看到规范身份和命名空间后的 message id。
签名 capsule 同时绑定规范身份及受信渠道绑定，验证后从该 turn 选路。

research 的结果由宿主 `ResearchMCPServer` 返回 MCP，Hermes 通过原会话回复；Core
不发送消息。`deliver_ebook` 在宿主调用 documents 上传/发送，Core 仅保存结果、规范
chat 的 delivery claim 和回执。因此宿主按验证后的 `turn.platform` 选路：

- `lark`：原 `LarkDocuments` 上传、发送、GET 回读路径；进程 backend 即使为 wecom 也不改变它。
- `wecom`：`WecomOutboxNotifier`，`to=owner`，不读取 Lark 凭据；进程 backend 即使为 lark 也不改变它。

企业微信 journal 额外持久化 recipient/实际回执 userid；只有回执的 outbox id、to、
source、dedupe key、实际 userid 全匹配，才把 evidence.chat_id 转成 Core 规范 chat。
格式依据为 [consumer.py](../../deploy/hermes/plugins/wecom_outbox/consumer.py)：140–146 行
构造回执，407–408 行把 `to=owner` 解析为 consumer 环境的 owner userid，432 行将其作为
`chat_id`，185–186 行写入 `.receipt.json`；`to` 仍为字面值 `owner`，不是解析后的 userid。
入站 DM chatid 与此回执 userid 是不同字段；回读不应把 DM chatid 当作出站 receipt.chat_id。
入队或模糊结果保持 unknown，不自动重发；跨 turn/跨平台仍受 Core 既有同 artifact、
同规范 chat 的去重约束。此版本不新增“在另一个平台重发同一本书”的授权。

私有 state 与 key 权限沿用上文；spool 及 `media/` 需 gateway 和侧车共享组、目录 0770、
文件 0660，所有祖先目录可遍历。发送私有 journal 保持 0700/0600，wecom 子目录避免
复用 Lark file key。终态前不得清理 media、未决 journal 或回执。gateway outbox consumer
的 owner userid 必须与宿主一致；所需机器人上传文件和向 owner 发送权限由部署核对。

生产为旧目录叠加包、Core schema 18：本修复不覆盖 `core/`、不执行迁移。叠加完整
`adapters/p34_host/` 和 `deploy/hermes/plugins/default_ingress/` 到各自实际加载位置。
已有 shim 保留；不要把有相对 import 的 package 改成单文件。部署还须逐目录确认
以下运行依赖存在且版本兼容，缺失才补齐受审查的目录（不能只复制 host_web.py）：

```text
adapters/search_evidence/      # host_web、providers、service、evidence、extract 等
adapters/capability_contracts/ # search/grounding/moodle 的共享契约
adapters/grounding/            # search_evidence.mcp_server 导入
adapters/moodle_gateway/       # grounding 包初始化导入 calendar contract
adapters/web_search/           # DDG provider transport
adapters/notify/               # factory、outbox、receipts、lark
adapters/lark_status/          # Lark notifier 的既有 client/exception
adapters/public_research/
adapters/intelligence/
adapters/ebook_acquire/
adapters/resources/
```

这些是闭包清单，不授权替换旧包里的本地叠加或未审查文件。Core Python 客户端继续
使用部署中现有的 schema-18 兼容模块；不要把当前仓库 schema-19 Core 随宿主一起复制。
Python 需安装 `adapters/ebook_acquire/requirements.txt` 中固定的 `pypdf==6.14.2`。
用最终叠加目录和实际 MCP 解释器做无网络 import/启动 smoke，再做已授权的 canary。
仅缺 `adapters.search_evidence.host_web` 模块本身或其父包时，对已验证 research 请求返回
`error.data.code=search_evidence_unavailable`，不会误报身份/Core mapping 失败；已保存
结果查询、GitHub 查询和注入独立搜索 port 不依赖 native host_web import。
模块存在但其依赖缺失、导出损坏等其它 ImportError 在 `native_search_port` 中原样抛出，
不伪装为可选模块未安装。

本地 G2 边界验收命令：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python \
  -m unittest adapters.p34_host.tests.test_g2_identity_boundary -v
```

2026-10-19 受信私聊修复：`configured_bridge()` 同时运行在 default 网关 hook 和 MCP
侧车里，侧车的 `ASSISTHUB_WECOM_CHAT_ID` 不会传回网关。若两处 chat 配置均未提供，
现按真实 WeCom adapter 的无 chatid 私聊规则，以 operator 配置的 owner userid 生成
唯一 owner DM 绑定；显式 binding、`wecom_chat_id`、环境 chat 配置仍优先，空白或错误
显式 chat 不会被匹配其它会话。会话身份仍只取 task-local ContextVars，群聊和非 owner
继续拒绝。default 两个 hook 与 mimi-desk hook 的拒绝日志仅含异常类型和固定 reason 码，
不打印原始异常、正文、参数或密钥。下述 G2 r2 的“显式 chat 必需”是修复前规则的历史记录。

真实快照离线回归（真实 `_dispatch_payload`、`build_source`、canonical identity、
`build_session_context`、`_set_session_env`、ContextVars、Core v18 登记/签名/持久化；
Core socket transport 替换为同进程调用，无 provider 或生产消息）：

```sh
PYTHONDONTWRITEBYTECODE=1 \
HERMES_SOURCE_ROOT="$HOME/Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017" \
PYTHONPATH=core:. \
  ~/.hermes/hermes-agent/venv/bin/python -m unittest \
  adapters.p34_host.tests.test_gateway_session_snapshot -v
```

飞书使用相同 binder，同样将 ID 置空，但 P34 不读取 ID；mimi-desk 按产品契约仅允许
WeCom。req_id 存在不会修复上述 bridge 配置或空 ID 问题；测试覆盖有 msgid 的帧和
仅 req_id 的帧。该离线复现不证明生产 default 网关当时缺 chat 配置或实际使用了空 ID，
生产精确归因仍须新拒绝日志确认。叠加部署需同时更新
`deploy/hermes/plugins/default_ingress/__init__.py`、`adapters/p34_host/assisthub_p34_host.py`、
`adapters/mimi_desk/ingress/__init__.py`，后者也须同步到已安装的 `mimi_desk_ingress/` 插件副本。
无需修改 Hermes、Core 或 schema。回退恢复这三个源文件及已安装插件副本，保留全部 state。

G2 r2 共 20 项通过，覆盖显式 chat 必需、构造器 owner 不变量、精确 import 错误分类、
secret scope/环境 owner 不一致时拒绝，以及 schema 18 数据库上的真实 signed ebook 查询、
EPUB 验证/收存、outbox 入队、真实 consumer 生成回执、Core reconcile 和不重发。
consumer 只替换网络 adapter 为离线 fixture，DM chatid 特意与 userid 不同。该项仅 mock 缺失的
PDF 启动依赖 gate，未 mock EPUB 验证、Core 业务/存储或文件发送实现；不能据此宣称
PDF 依赖已安装或生产旧 Core 二进制已验收。另一个 handler fixture 测试仅验证选路。
原 105 项逐项对比见 [g2_r1_baseline.tsv](tests/g2_r1_baseline.tsv)：
其中 r1 前后均 67 PASS、1 FAIL、36 ERROR、1 SKIP。r2 与现场 r1 的逐项比较见
[g2_r2_baseline.tsv](tests/g2_r2_baseline.tsv)，没有新增失败。环境阻塞仍包括 AF_UNIX、
本地 TCP bind 和 pypdf 缺失。现场 r1 全量 120 项为 82 PASS / 1 FAIL / 36 ERROR / 1 SKIP；
r2 全量 125 项为 87 PASS / 1 FAIL / 36 ERROR / 1 SKIP，原 120 项结果全部相同，新增 5 项通过。
其中 24 项 AF_UNIX bind、9 项 TCP bind、4 项 pypdf（含 1 FAIL）受阻；1 SKIP 为未提供
`HERMES_SOURCE_ROOT`。一次全量运行还观察到本机 Hermes 配置/备份 YAML 解析警告，
对应插件测试仍通过；未修改本机配置。回退时恢复上述两个修改目录及先前配置，保留全部私有
state、spool 和回执；不回退 Core/schema，不清理已入队消息。生产 PluginManager、
Linux UID/ACL、实际 provider、真实外发/手机收件和旧部署 import 闭包仍待部署验收。
