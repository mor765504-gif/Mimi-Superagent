# P34 default 宿主集成

状态：**LOCAL_PARTIAL / BLOCKED_CORE**。本包提供可离线验证的 default P3/P4 宿主代码，未安装、部署或实测 Hermes native loader、Lark、供应商、Linux socket ACL。Core v14 缺少跨进程服务身份查询和 default P34 专用 turn/ingress 授权接口；部署 factory 的所有工具因此保持拒绝，不能以 ingest 回执或静态 JSON 配置代替 Core 授权。

## 安装与配置合同

保留侧车源码的完整 `adapters/p34_host/` package；该模块有相对 import，不能单独改名复制为顶层模块。将 [host_bootstrap.sample.py](../../deploy/hermes/p34wire/host_bootstrap.sample.py) 安装为 root 管理的 `host-path/assisthub_p34_host.py` shim。入口为 `assisthub_p34_host:default_research` 和 `:default_ebooks`，`scope=default`。主 profile 是 default；frugal 只保留机票。本包仅给两个现有 adapter 的 `__main__` scopes 加 default，保留历史兼容。

独立 launcher：

```sh
python -m adapters.p34_host.launcher --env-file /etc/assisthub-mcp/luna.env \
  --server public-research --bootstrap assisthub_p34_host:default_research \
  --socket /run/assisthub-core/core.sock --scope default \
  --host-path /opt/assisthub-lean/p34-host
```

launcher 不带 `launch` 子命令。它调用 P2 公开 `load_luna_env`，只输出 selected provider 配置、标准 PATH、审查后的 PYTHONPATH 和 Python 控制变量；不继承 gateway/session/Lark/GitHub/proxy 环境。ebook server 对应 `--server ebook-acquire --bootstrap assisthub_p34_host:default_ebooks`。P2 的旧 launch CLI 不支持 default，本包不修改它。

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

default profile 启用新 [default_ingress 插件](../../deploy/hermes/plugins/default_ingress/)；同进程用 `gateway.session_context.get_session_env` 读取本轮 profile/platform/user/chat/message，**没有 os.environ 身份 fallback**。精确工具名由当前 Hermes `tools.mcp_tool_schema.mcp_prefixed_tool_name` 运行时计算，禁止后缀匹配；server 名固定 `public-research`、`ebook-acquire`。缺 Hermes helper 时阻止工具，不猜名字。默认 sender 必须与 Core owner 完全一致，无模型/ambient alias；若生产 gateway user_id 与 Core ou_ owner不同，保持 **BLOCKED_ID_MAPPING**，需后续经审查的 profile/chat 限定 alias 或认证入口统一形态，不能静默替换。当前没有 native Hermes 模块，不能把 fake hook 测试称为原生生产验收。

插件登记 Core `hermes` source 的 turn/operation **证据**，私有持久状态拒绝同 event/tool 的参数冲突，向 MCP 参数注入 `_host_ingress` capability。它绑定真实 event、owner/chat/profile/scope、精确 tool、参数 hash、300 秒过期与 HMAC 签名；不出现在 model schemas。重新发行同事件的同操作只刷新有效期，稳定 operation request_key 不变。模型伪造字段会被插件移除并覆盖。

`StdioBinding` 保持 canonical 类型：handler 是 `ResearchMCPServer` / `EbookMCPServer` 子类，**无参 callback 刻意返回 None**。逐 call 授权发生在 privileged wrapper `.handle`：验证签名、期限、参数、持久化事件/取消状态及 live Core mapping，剥离 `_host_ingress` 后以稳定 request_key 调用 canonical handler。它不依赖 MCP 子进程内 contextvars、启动 env、JSON-RPC id 或 static last-current。所有 saved-result reads 也经过同一 gate。

必须有可信 **实时** `scope_verifier(scope)` 返回实际编译的 Core service identity `{owner, profile, chat}`，且与 host 预期相等。测试直接核对实际 `CoreServiceHost.scopes`；该注入点只供已持有实际 Core host 句柄的受信集成，不是允许配置一个恒等 lambda。生产 `configured_bridge` / default factories 默认无此接口，所有工具拒绝；插件默认也拒绝签发工具 capability。generic ingest 可以接受任意受信服务写入的 envelope，因此绝不当作独立 Core 身份授权证明。

当前 `CoreServiceHost.environment_scopes` 只有 frugal/secretary/school，没有 default 自动环境装配。仅在旧 host 构造路径显式加入 `service_scopes['default']={owner, profile:'default', chat}` 并不足以解除 gate：还需可供 gateway 与 stdio worker 调用的 trusted live mapping/turn 接口。P3/P4 create/read 返回不含 owner/profile/chat，不能现有 readback 核验。**此接口需后续 Core/宿主包实现，属于本包禁止修改的范围。** 不映射成 secretary/frugal，不静态开启 verifier，不将这个 blocker称为缺部署变量。

## P2 / P3 / P4 实际行为

P2 公开依据是 `adapters/intelligence/{__init__,ports,contracts,usage}.py` 和 programme `EXECUTION.md`/`WORKPACKAGES.md` P2；基线没有 intelligence/README.md。本包使用 `ExecutionContext`、`make_port`、`UsageSink(CoreClient.record_usage, private usage)`，每个 event/execution 创建 context，只授予公开读取。模型配置仅来自显式 env。usage 先 fsync 私有 spool 再 Core submit，失败记录保留，按 attempt_id replay；不会重复调用模型来补账。

`DurableCancel` 在每次 P2 边界读持久取消状态和 Core request 状态；事件取消由受信宿主 `IngressBridge.cancel(authenticated_identity)` 写入（未新增用户-facing cancel 工具）。已提交的模型响应仍落 usage，后续模型/公开工具不调用，Core 保存取消状态并拒绝结果。P4 downloader 每次 chunk 前后通过 optional host cancelled callback 检查事件状态，取消时 Core request 也转 cancelled并清理临时文件；Core 调用、文件上传、发送，以及 token 获取后的写动作重新检查取消；GET readback可保留给后续受信恢复。取消为边界间合作式，不能撤回已进入供应商网络的请求。

P3 使用 GET-only pinned peer HTTP：killable DNS subprocess、所有 DNS 答案及实际 peer 公网校验，TLS SNI/证书和 Host 保留原 hostname，禁 ambient proxy/auth/cookies、重定向、压缩响应，absolute deadline watchdog，重复/冲突/不完整 framing 拒绝。GitHub 固定公共 API origin，无 token、无 owned allowlist。PublicTextPort 单个已知 URL 200000 bytes/15s，并在 P2 tool 前执行 allowed_domains 策略。默认通用网页搜索 **unavailable**；可在受信 `build_research(web_search=port)` 注入 async `search_public(query, *, allowed_domains)`，返回 `{status, sources, coverage_gaps}`（source 使用既有 P3 evidence shape）。host 组合公开 registry 的 `search_web`，计入 P2 local/web allowance并收集经 domain 检查的来源；没有 P3-WEB import/修改，没有默认搜索供应商。

P4 使用 Open Library metadata + bounded IA metadata/file selection。IA 仅接受 explicit CC public-domain/CC0/CC BY/CC BY-SA 标准 https licence URL，或 operator 逐 item 审查 allowlist；`direct_download` 标志本身不足证明许可，无权利证据改 metadata_only，无下载 URL。借阅、preview、private/login 维持原限制，不能由 allowlist强行变 direct。每页 5 item、每 item 最多20文件；超限报 source unavailable而不称覆盖完整。

下载复用资源 downloader 的 DNS/pin/size/deadline/私有临时路径与文件验证，Core inline adoption 仍限 5 MiB。HTTP transport不跟重定向；P4 downloader负责每跳重新校验公网目标。文件发送前持久 unknown claim，Core 和 host 都拒绝重复发送；只有严格匹配 message_id/chat_id/file_key 的 GET 回读返回 sent，并附 Core 必需 delivery/chat/message/evidence_ref。超时、错回读、持久化失败保持 unknown，不自动重新发送。receipt 不表示用户设备已打开文件。

## 本地验证与回退

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest discover -s adapters/p34_host/tests -v
```

测试用断 TCP/DNS tripwires、fake模型/Lark/metadata/download，跨 Core 验证使用真实 `_RequestHandler` framing + `CoreServiceHost` + SQLite Store；这不是 AF_UNIX ACL 验收。跨进程 capsule和安装 shim subprocess测试也无真实联网。总控另有原生 http.client framing/pinned TLS fake socket复核。

回退先移除 default 新 MCP toolsets/插件，再停止其侧车进程。保留 usage spool、Core resource/research结果、artifact、delivery receipts和取消状态。不要删除未决发送记录、切换 Core release、改变网络或扩大凭据组。
