# mimi-desk

Default 私人秘秘的 stdio MCP：`ask_ai_daily`、`ask_frugal`、`ask_link_intake`、
`ask_maint`。公开参数只有非空 `task` 和可选文字 `context`。
不连接 IM，不发送通知，不启动 profile，不部署，不改变模型配置。

四个专员使用 default 的 loopback listener，单次请求
`POST /p/<profile>/v1/chat/completions`，`stream: false`，不指定模型。
Bearer key 每次从 0600 文件读取，必须是目标 profile 自己的 scoped
`API_SERVER_KEY`，不会复用 default key。只接受字面 loopback IP，
不跟随重定向、不使用代理、不自动重试。不带 `X-Hermes-Session-Id`，
不设置永久 session key。每次加入随机 system nonce，避免 native session
fingerprint 重用；user 内容保留 `/card button` 开头，来源放 metadata。
返回 `{status, data, error}`；超时或执行结果无法确认返回 `unknown`。
maint 超时不能据此认定写操作未执行或自动再试，审批码仍由 sre-agent 负责。

## 配置与叠加安装

1. 保留现有 profile 人设、技能、cron、MCP 和模型配置，按键合并
   `deploy/hermes/{ai-daily,frugal,link-intake}/api_server.snippet.yaml` 与
   `deploy/hermes/maint-api_server.snippet.yaml`。default 在 `127.0.0.1:8642`
   监听；四个专员启用 api_server，挂载到 `/p/<profile>/v1`，不另绑端口。
   ai-daily、frugal、link-intake 禁用包括飞书在内的其他平台，动态安装的其他平台也须关闭。
   **maint 保留飞书「维修利亚的秘秘」及其他既有平台**，只深合并
   `platforms.api_server` 和 `platform_toolsets.api_server`；不得替换平台整块映射或其 `extra`。
   maint 新安装脚本 `sre/persona/deploy_maint.sh` 只应用上述两个 API 子项，忽略片段中
   其他平台项；root 在任何安装前读取片段，经 stdin 传给 hermes，不要求 hermes 能读取仓库。
   `--persona-only` 保持原有行为，不做配置切换。现有实例由部署会话直接合并片段，
   不必运行包含 persona 激活的完整脚本。
2. 每个专员的 `.env` 中设置独立 `API_SERVER_KEY`，与下面 desk 文件的纯文本值相同。
   desk key 文件必须 0600、归 MCP 进程 UID 所有、普通文件、非符号链接；建议父目录 0700。
   profile `.env` 也用 0600，归 Hermes 运行 UID 所有。片段不写 key，不生成或复制密钥。

   | profile | desk key 文件 |
   |---|---|
   | ai-daily | `/etc/assisthub-core/mimi-desk/ai-daily.key` |
   | frugal | `/etc/assisthub-core/mimi-desk/frugal.key` |
   | link-intake | `/etc/assisthub-core/mimi-desk/link-intake.key` |
   | maint | `/etc/assisthub-core/mimi-desk/maint.key` |

   default 的独立 listener key 在 `/etc/assisthub-core/mimi-desk.env` 中；
   不能用它替代任一专员 key。缺少目标 key 必须失败关闭。
   **default 与 frugal 各自 profile 的 `.env` 都必须配置 `ASSISTHUB_WECOM_OWNER_USERID`**，
   值为同一实际 WeCom owner。多路复用进入 frugal 后使用 frugal 的 secret scope，
   不能借用 default 的作用域；frugal 缺此变量会因 `owner_required` 全拒。
3. 将 JSON 示例按实际路径安装为 `/etc/assisthub-core/mimi-desk.json`。
   school 不在配置中；旧 `ask_school` 调用明确拒绝，指向独立的企业微信机器人 C。
   不需要 SCHOOL_* 环境变量或 broker socket 权限，不放宽 school 的 peer UID 隔离。
   default 片段的旧 SCHOOL_* 注释已过时（不在本次允许写集），以本节为准。
4. 叠加完整 `adapters/mimi_desk/` 与 `deploy/hermes/plugins/frugal_ingress/`。
   把 `ingress/` 安装到 default 的 `~/.hermes/plugins/mimi_desk_ingress/`，
   保持 `deploy/hermes/default/mimi-desk.snippet.yaml` 的启用方式：追加现有列表、保留其他 MCP。
   default 与 frugal 的网关 Python 路径均须包含同一部署根目录及其 `core/`，frugal 保持启用
   `frugal_ingress`。不要装进 wecom-office。无需叠加 Core、做数据库迁移或改 SRE daemon。

## 可信来源

常驻 MCP 子进程不继承每轮 ContextVars。default 的 host hook 从真实 ContextVars
取来源，只允许 `ASSISTHUB_WECOM_OWNER_USERID` 的 default + wecom + dm，
清除模型提交的 `_desk_session`/`_school_turn`，再注入真实来源。
MCP 自身拒绝 group、缺失来源与 school。

Hermes 0.21.4 的 gateway `_set_session_env` 绑定 session key，但将 session ID
留空；fresh agent 初始化可能补 ID，复用 agent 的 turn 不保证补写。hook 优先使用
本任务非空的 ID；仅当 ID 已绑定为空时，使用同任务 ContextVar session key 的
SHA-256，带 `gateway-key:` 前缀，作为来源路由标识（不是 SessionDB durable ID）。
ID 未绑定、key 缺失、错误 profile/platform、群聊和非 owner 仍拒绝；不读取 ambient env。

`api_ingress.install` 通过 Hermes 0.21.4 的 `register_platform_handler`，在
**default 的多路复用 HTTP listener** 安装 middleware，不修改 Hermes 源码或 adapter。
原生 profile prefix middleware 先选中 frugal 并进入其 secret scope；桥接再次调用
原生 `_check_auth`（错 key、default key、无 key、目标未配 key 均拒绝），只接受
transport 的实际 loopback peer，忽略 X-Forwarded-For/X-Real-IP 的身份声明。
核对 metadata 的 owner/default/wecom/dm，拒绝 stream 和 continuation/session-key。
行为变化：frugal 的非 desk `/v1/*` 调用一律 403；chat/completions 也仅接受符合上述
desk 契约的调用，其他 `/api/*` 执行路径同样 403，防止借用正在处理的 session；
平台 callback 和共享入站路径保留原生平台校验。

HTTP handler 存续期间，桥接以**原生 session fingerprint** 登记本次 owner/chat，
Core turn 的 `message_id` 为 `<原入站 message_id>:<本次原生 session fingerprint>`。
客户端每次委派的新 system nonce 使同一用户 turn 内不同 task/context 各自受理。
同内容再次调用也使用新 nonce，视为**新委派，不提供跨调用重试幂等**；客户端不自动重试。
若超时或状态 unknown，先查结果，不自动补发；Core 的业务动作审批和幂等规则仍保留。
API executor 丢失请求 ContextVars，但其原生绑定的 API profile/session 可查此登记；
`frugal_ingress.identity` 只有在真实 ContextVars 与登记均匹配时才接受。
结束、异常或取消后删除登记；并发同 fingerprint 拒绝。没有 ambient env/text fallback。
`/card button` 原文交给既有 Core 校验，继续检查身份、动作版本、有效期和工具参数。
frugal 的 Core owner/chat 绑定仍须由部署配置与实际 WeCom 私聊一致；本包不改 Core 授权。
飞书、企业微信直接来源的原有检查保持。

同一网关 UID 的 hook、本地 stdio、插件共享受信任边界；profile key 的持有者可以
代表所配置的 owner。此 MCP/bridge 不是对同 UID 任意代码的隔离机制。

## 验证

```sh
PYTHONDONTWRITEBYTECODE=1 ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/mimi_desk -t .
PYTHONPATH="$HOME/Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017:core:." PYTHONDONTWRITEBYTECODE=1 ~/.hermes/hermes-agent/venv/bin/python -m unittest adapters.mimi_desk.snapshot_check
```

HTTP wire 测试使用 socketpair；快照测试运行原生 API 鉴权、chat handler、session 绑定，
原生 `_run_agent`/executor 实际运行，LLM agent、profile home scope 与用量收尾用测试替身，
Core travel 使用真实服务和 SQLite（另含仅 v1..v18 的 fixture）。
这些检查不证明生产配置、TCP bind/connect、旧叠加包运行态或实际 WeCom 交互。
允许监听的独立验收环境可运行 `MIMI_DESK_TEST_BIND=1` 的同一 discover 命令，
不会自动降级或跳过监听失败。
