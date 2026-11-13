# 运维板块（area/sre）

负责 VPS 的"看得见、查得到、修得了"。代码在 `sre/`，分支 `area/sre`，worktree `.worktrees/sre`。

## 已上线：VPS 状态镜像（2026-09-24）

- VPS 上 `sre-state.timer` 每分钟运行 `/usr/local/lib/sre/state/publish.py`，把状态写进本仓库分支 **`state/vps`**（只有 VPS 写，推送用 VPS 专用 deploy key，本地 pre-push 钩子只放行这个分支）。
- 2026-09-26 起按润的决定，`state/vps` 的 `chats/<profile>/` 同步每个 Hermes 窗口（default、maint、link-intake、ai-daily）的全部会话（`state.db` 每会话导出一个 Markdown，含工具调用与结果）、`memories/` 与 `persona_state/`。服务器持有的密钥值在这里替换成 `<secret>`，而不是整批拒绝；配置文件仍走原来的“命中即拒绝”。仓库是私有的；这是润明确要求的例外，其他私人内容仍不进 Git。
- 配置类（`state/`：主机、防火墙、端口、systemd 单元、部署版本、Hermes/sing-box/Caddy 配置）一有变化 1 分钟内提交；运行指标（`live/`：服务状态、Core 健康、VPN 连接与握手失败、节点自测、证书）每 5 分钟或健康状况变化时提交。
- `drift.md`：服务器上来自仓库的文件与 `main` 逐个比对（runcaihub 模块、systemd 单元、Caddyfile、各 SOUL.md、sre 自身）。
- 密钥：值一律不出服务器。按键名打码（带盐 HMAC 前缀，值变了 diff 看得出来）；推送前用服务器上全部密钥值和常见密钥格式做全文比对，命中即拒推（`/var/lib/sre-state/guard-refused.txt` 只记文件名）。
- 节点自测是 VPS 回环（sing-box 作客户端，按 u1 的火箭订阅 `.txt` 建连），验证服务端配置和订阅链接；看不到大陆到香港这段路。

安装/更新：把 `sre/` 拷到 VPS 后 `sh sre/install.sh`。回滚：`systemctl disable --now sre-state.timer`，删 `/usr/local/lib/sre`、`/etc/systemd/system/sre-state.*`；分支和 deploy key 在 GitHub 上删除。

## 已上线：维修利亚的秘秘（2026-09-24 22:02）

- Lark 里的 **Agent**（紫色 Agent 标签，和秘书小姐同一形态）：Hermes profile `maint`，应用 `cli_aa3f913129219e15`，用 Hermes 的扫码创建流程（PersonalAgent）生成，凭据由 Lark 直接写入 VPS 上 profile 的 `.env`（0600），没有经过人或代理。长连接，DM 配对 1 人。模型沿用秘秘的 DeepSeek。
- 人格：秘秘的 `deploy/hermes/SOUL.md` 原文 + `sre/persona/ROLE.md`（v2：同一个秘秘换工装的工科女语气、职责、排查方式、手册、权限、工程底线、示范对话；SOP 细节在手册里）。借鉴：CrewAI role/goal/backstory、Character Card V2 的 scenario / character_book / post_history_instructions、HolmesGPT 的只读工具集与 runbook、MetaGPT 的 SOP、Letta 的记忆块。手册是 4 个 Hermes skill（`sre/persona/skills/sre/`）。评测集 `sre/persona/EVAL.md`。 v2 于 2026-09-25 00:15 +08 部署到 maint profile（旧版 `SOUL.md.bak-v1-20260925-001539`）。 同日起 `state/vps` 也镜像每个 Hermes profile 的 `SOUL.md` 原文（`state/apps/hermes/<profile>/SOUL.md`）；`drift.md` 按"共用 SOUL + 角色层"拼接后再和 main 比（maint、link-intake）。
- 工具：只有 `sre-agent` MCP（`ops_*`）+ Core（读）+ GitHub（只读）+ web/memory/clarify/session_search，没有终端、文件、代码工具。`sre-agent.service`（root）只执行白名单操作；写操作的 6 位审批码由守护进程直接发到润与它的私聊，它自己拿不到；一次有效、10 分钟、错 3 次作废；执行记录在 `/var/lib/sre-agent/actions.jsonl`。每条返回都按服务器上的密钥值过滤。健康或 drift 变化时它会主动发飞书消息。
- 部署：`sh sre/install.sh`（代码与单元）+ `sh sre/persona/deploy_maint.sh <deploy/hermes/SOUL.md>`（人格、技能、工具配置），之后重启 `hermes-gateway-7944f2ae.service` 让 MCP 生效。

### 真机验收（2026-09-24 22:05–22:11，Mac 上的 Lark 桌面端）
- "帮我看一下现在服务器和 VPN 的状态" → 调用 `ops_overview` 与节点自测，给出带时间的状态，并说明只能证明服务器侧。
- "把 VPS 状态立刻同步一次到 GitHub" → `ops_request_action`；审批码只出现在私聊的系统消息里；回 6 位码后 `ops_confirm_action` 执行成功（exit 0），它随后复查并说明"配置无变化所以没有新提交"。回执已记录。
- 服务器上 `hermes -p maint chat`（同一组工具）问"火箭连不上"：调用状态、自测、日志、订阅校验后判断服务器正常、疑点在设备。

### 已知限制
- 节点自测是 VPS 回环，看不到大陆到香港的路径；大陆路径由设备使用或 Mac 侧测试证明。
- L2（部署代码、改规则）和 L3（密钥、网络、删数据）它不执行，只给方案。
- 私聊 chat_id 从会话记录里发现后缓存在 `/var/lib/sre-agent/chat_id`；按 user_id 发消息需要额外的通讯录权限，没有申请。

## 只有国内网络时

2026-09-24 东莞移动直连（不开 VPN）实测：Lark 国际版 ✅、VPS SSH 22/2222 ✅、api.github.com ✅、github.com 网页慢但可用、Evoxt 控制台 ✅、Anthropic ✗。所以 VPN 断了时：飞书找维修秘秘（诊断、批准后重启/重发订阅）→ 需要改配置时 SSH 直连 VPS → 兜底 Evoxt VNC。细节见技能 `sre/china-only-ops`。
