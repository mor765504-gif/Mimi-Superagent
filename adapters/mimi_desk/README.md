# mimi-desk

Default 私人秘秘的 stdio MCP：`ask_ai_daily`、`ask_frugal`、`ask_link_intake`、
`ask_maint`、`ask_school`。公开参数只有非空 `task` 和可选文字 `context`。
不连接 IM，不发送通知，不启动 profile，不部署，不改变模型配置。

四个专员使用默认 profile 的 loopback listener，单次请求
`POST /p/<profile>/v1/chat/completions`，`stream: false`，不指定模型；
Bearer key 每次从配置的 0600 文件读取，必须是 URL 指定专员 profile 的 scoped
`API_SERVER_KEY`，不会复用 default key。只接受字面 loopback IP，
不跟随重定向、不使用代理、不自动重试。任务附带来源会话信息；metadata 和
用户消息中的来源都只是上下文，**不会变成专员端可信身份或权限**。
不带会续读历史的 `X-Hermes-Session-Id`，也不设置永久 session key。
返回 `{status, data, error}`；超时或执行结果无法确认返回 `unknown`，
尤其 maint 超时后不能据此认定写操作未执行或自动再试。审批码流程仍由 sre-agent 负责。

## 离线配置片段

1. 保留现有 profile 人设、技能、cron 和模型配置，将本包的 api_server 片段按键合并。
   default 的 api_server 在 `127.0.0.1:8642` 监听；四个专员只声明 `api_server.enabled`，
   由多路复用挂载到 `/p/<profile>/v1`，不会各自绑定端口。所有已安装的动态平台也必须关闭。
2. 每个 profile 的 scoped `API_SERVER_KEY` 与 `config.example.json` 中对应
   `key_file` 的纯文本值保持一致；文件 0600、归 MCP 进程 UID 所有、非符号链接。
   片段不设置 `api_server.extra.key`；**未配置 scoped key 时请求必须失败关闭**。
   default key 只授权未加前缀的 default API；共享路由对每个次级 profile 使用该 profile
   自己的 scoped key。
3. 审核 JSON 示例的端口、实际 broker socket 和部署根目录，安装成
   `/etc/assisthub-core/mimi-desk.json`。示例不含密钥。
4. 将 `ingress/` 安装到 default 的插件目录 `~/.hermes/plugins/mimi_desk_ingress/`；
   网关自身的 Python 路径也要包含仓库根目录与 `core/`。合并
   `deploy/hermes/default/mimi-desk.snippet.yaml` 时，**追加**现有 plugin/toolset 列表，
   不覆盖原名单；保留其他 MCP 配置。不能装进 wecom-office。

## 可信来源与 school

Hermes 的常驻 MCP 子进程不会获得每轮 ContextVars。
`mimi_desk_ingress` 从已绑定 ContextVars 取真实 platform/profile/chat_type/user/chat/message/session，
只允许 owner 的 default + wecom + dm。群聊、来源缺失、其他用户和其他 profile 一律拒绝。
每次 hook 都删除模型提交的 `_desk_session`、`_school_turn`，重新注入真实来源；
MCP 服务也拒绝 group 和缺失来源。不能用子进程启动环境固定每轮 chat_type。
hook 与本地 stdio 属同一受信任网关 UID 边界；隐藏字段并非跨 UID 的密码学认证。
直接控制该进程/同 UID 任意代码不在此防线范围，不能把此 MCP 当成公开端点。

`ask_school` 复用 `adapters.secretary_school.broker.BrokerClient` 和现有
`TurnSigner/load_key`，固定调用 `query_learned_material({query: task + context})`。
broker 没有自由文本聊天接口；本工具只查已学习材料，不将文字猜成入学、学习、管理、批准或写操作。
query 总长最多 2000 字符。签名绑定原始 native 消息、工具、完整参数、有效期和 nonce；
MCP 先核对参数/事件绑定，broker 执行原有 MAC、时效、重放验证。没有新签名协议。

default 网关须配置已有 `SCHOOL_OWNER_ID`、`SCHOOL_CHAT_ID`、`SCHOOL_TURN_KEY_FILE`，
且 owner/chat 必须等于真实私聊，并匹配 broker 的既有 verifier；不一致即拒绝。
签名事件中的 `profile: secretary-school` 是已有 broker 协议字段，不切换 Hermes profile。
签名原文来自 `pre_gateway_dispatch` 的短期原始消息登记，不能由模型填写。
school 不进入四个 HTTP profile 列表，也没有端口片段。

现有 broker 还要求 Unix peer UID 等于配置的 school UID，socket 0600。
若 default UID 没有现成、合规的访问能力，本包不会放宽 socket/UID、复制密钥或绕过隔离；
该部署集成必须由总控解决。现有 frugal_ingress 也尚不接受 api_server 的可信入口，
需 B6 协调，不应靠禁用守卫修通。

## 验证

```sh
PYTHONDONTWRITEBYTECODE=1 ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/mimi_desk -t .
```

测试使用本地 AF_UNIX socketpair 提供 fake HTTP 和 fake 签名 broker；
只替换连接建立，真实 HTTP 编解码、BrokerClient 报文、签名、读取、超时均运行。
这是无监听权限环境下的单元验证，不能证明 TCP bind、Unix 路径 connect/peer UID 或生产可用。
可显式将 Hermes 快照置于 PYTHONPATH 后运行 `adapters.mimi_desk.snapshot_check`。

在允许监听的验收环境，应另外执行原生 bind/connect 模式（不会自动降级或跳过）：

```sh
MIMI_DESK_TEST_BIND=1 PYTHONDONTWRITEBYTECODE=1 ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/mimi_desk -t .
```

该模式在本次沙箱中确实执行过，因 TCP bind 返回 EPERM 而失败；详见报告。
