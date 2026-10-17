# 秘秘迁移到企业微信 · 方案（待润批准）

日期：2026-10-17 · 状态：DESIGN（未施工、未部署）

## 0. 润已定的决策（2026-10-17）

| 编号 | 决策 |
|---|---|
| D-W1 | ~~只开一个机器人~~ → **两个机器人、两个 profile**（10-17 第二轮修订）：**私人秘秘**（default，个人 profile）只在润私聊；**秘书小姐**（新建企业 profile `wecom-office`）只在群里 |
| D-W2 | 其余秘秘（ai-daily、frugal、link-intake、maint、school）退到后台，由私人秘秘委派；它们的私人推送以私人秘秘身份发出 |
| D-W3 | 私聊 = 全部能力；群聊 = 群里有别人，只做公开内容和群内事务。私人工具不装进企业 profile（结构隔离），群聊守卫作第二道防线 |
| D-W8 | **读博秘秘单独开第三个机器人**（10-17 第四轮）：`assisthub-school` 自己连机器人 C，只接润私聊、不进群；隔离与签名 broker 不变。私人秘秘的 `ask_school` 只保留只读查资料 |
| D-W6 | AI 日报继续推送到群里：经企业微信「消息推送」群机器人（webhook），不占两个智能机器人的长连接 |
| D-W7 | 推理链条里不显示工具调用：两个机器人都设 `display.platforms.wecom.tool_progress: off`，工具信息只留在后台日志 |
| D-W4 | **一次性切换**：不双发。飞书应用和配置只停用不删，保留 14 天作回滚 |
| D-W5 | 企业微信企业是润自建的个人企业，润是管理员 |

## 1. 接入方式：智能机器人 · 长连接（API 模式）

依据：[智能机器人长连接](https://developer.work.weixin.qq.com/document/path/101463)、[开发前必读](https://developer.work.weixin.qq.com/document/path/101805)；
生产机 `/opt/hermes-agent/plugins/platforms/wecom/adapter.py`（Hermes 自带，已核实存在）。

- 服务器主动连 `wss://openws.work.weixin.qq.com`，凭证是 BotID + Secret。不需要公网回调、备案域名或可信 IP，香港 VPS 可以直接用。
- 不选「自建应用回调」：需要公网 HTTPS 回调和可信 IP，通常还要主体一致的备案域名；Hermes 版本也只收文字、不能流式输出。
- 不选「智能助理 + 连接器」：大脑是腾讯的模型，和 D-W1 冲突。

### 平台硬约束（设计必须遵守）

| 约束 | 来源 | 对设计的影响 |
|---|---|---|
| 群里只有 @ 机器人的消息才推送 | 官方文档 | 群里必须 @ 秘书小姐；group_claim 语义认领在企业微信上不再需要（D-W1 只有一个机器人） |
| 图片、语音、文件、视频只在单聊里收得到 | 官方文档 | 群里只处理文字；资料类任务引导到私聊 |
| 主动推送前提：用户先在该会话发过消息；文档**没写有效期** | 官方文档 | 上线第一步润先私聊发一句；有效期列为验收项 A6 |
| Hermes 适配器在群里只做被动回复：没有缓存的 req_id 就直接拒发（`adapter.py:613`）；官方文档其实允许 `aibot_send_msg` 发到群 | Hermes 源码 | 私人推送走私聊；群里定时内容（AI 日报）走 webhook 群机器人（D-W6） |
| 每会话合计 30 条/分钟、1000 条/小时 | 官方文档 | 出站发件箱统一限流 |
| 同一机器人只能有一条有效长连接，新连接会踢掉旧连接 | 官方文档 | 后台服务**不能**各自连；所有出站必须经过网关里那一条连接（见 §3） |
| 模板卡片按钮事件要在 5 秒内 `aibot_respond_update_msg` | 官方文档 | 审批卡先立即更新成"处理中"，再异步执行 |
| 流式回复 10 分钟内必须 finish；Hermes 默认约 330 秒后改用主动发送 | 官方文档 + Hermes 配置 | 长任务开 `stream_keepalive_enabled` |
| 上传素材：图片/视频 ≤10MB，文件 ≤20MB，3 天有效 | 官方文档 | Moodle 原件包（飞书上限 30MB）要分包到 20MB 以下 |

## 2. 总体结构

```
润（企业微信）
 ├─ 私聊 ── 私人秘秘（default，机器人 A）── 全部工具 + 委派
 ├─ 私聊 ── 读博秘秘（assisthub-school，机器人 C，独立用户与隔离不变）
 ├─ 群聊 ── @秘书小姐（wecom-office，机器人 B）── 只有公开工具，独立人设与记忆，dm_policy: disabled
 └─ 群聊 ◄── AI 日报 webhook 群机器人（只发不收）

私人秘秘
                    ├─ ask_<专员> MCP ──► 后台专员 profile（ai-daily / frugal / link-intake / maint）
                    │                     的 api_server，只监听本机，不连任何 IM
                    └─ school broker ───► assisthub-school（保持隔离，平台关闭，只经签名 broker 调用）

后台服务（早报、比价、转链接、SRE 审批码、Moodle 发布器、lark_status…）
 └─ 发件箱 spool ──► 网关内 wecom_outbox 插件 ──► 长连接 aibot_send_msg / 上传素材 ──► 润私聊
```

### 2.1 专员后台化（D-W2）

现在的 Hermes `delegate_task` 不能指定另一个 profile（见 `deploy/hermes/delegation/README.md`），所以采用：

- 每个专员 profile 关闭飞书平台，只开 `api_server`，绑定到本机 unix socket 或 127.0.0.1。
- 秘书小姐新增一个本机 MCP 服务 `mimi-desk`，提供 `ask_ai_daily`、`ask_frugal`、`ask_link_intake`、`ask_maint`、`ask_school` 等工具：转发一句任务，带上会话 id 和"来自私聊还是群聊"，取回结果。
- 专员的人设、技能、cron 都保留，只是不再直接面对 IM。它们的 cron 推送改走发件箱（§3）。
- maint 的写操作仍需 6 位审批码；审批码由 sre-agent 守护进程经发件箱发到润私聊，模型看不到。
- school 不进主网关、也不开 api_server 端口；它有自己的机器人 C（D-W8），润直接私聊。`ask_school` 只经现有签名 broker 做只读查资料，broker 不扩权。

### 2.2 群聊：企业 profile + 守卫（D-W3）

- 新 profile `wecom-office`，跑在同一个多路网关里，连机器人 B。`toolsets` 只有 web 搜索、公开资料类工具；**不装** terminal、文件、Core、Gmail/Drive、binance、sre、school、Moodle、mimi-desk。
- 人设：从秘秘 SOUL 派生一份对外版（群里有别人，不提润的私事），记忆库与 default 分开。
- `dm_policy: disabled`，这样别人私聊机器人 B 也拿不到任何东西；`group_policy: allowlist`。

以下守卫是第二道防线（装在两个 profile）：

- 私人秘秘 `group_policy: disabled`，只接润私聊；`dm_policy: allowlist`（只有润的 userid）。
- 新插件 `wecom_chat_guard`，挂在 `pre_tool_call`：会话 `chat_type == group` 时，只放行公开工具白名单（web 搜索、公开资料、群内待办等）。Gmail/Drive、Core 私人数据、binance、sre、school、Moodle、记忆写入一律拒绝，并提示"这个去私聊问我"。
- Core 守卫 `core/assisthub_core/tools/feishu.py` 现在只认飞书 `p2p`，要加上企业微信单聊（`chat_type == dm`）+ 润的 userid 白名单，群聊继续拒绝。
- 人设里补一段群聊口吻：群里有别人，不提润的私事。
- 群里的记忆/会话与私聊分开存（Hermes 按 chat_id 分会话，确认 mimi_memory 不把群消息写进润的个人记忆）。

### 2.3 卡片与交互的对应

| 飞书现状 | 企业微信替代 |
|---|---|
| 每轮任务进度卡（`patch_hermes_feishu_task_cards`） | Hermes 原生 `msgtype: stream`：思考气泡 + 工具进度折叠在同一条消息里。**不移植**补丁 |
| 审批卡（`patch_hermes_approval`，binance 下单依赖） | `template_card` · `button_interaction`；`template_card_event` 校验点击人 userid == 润，5 秒内先更新卡片 |
| 结果/选择卡（`patch_hermes_feishu_ui`） | `template_card`（text_notice / button_interaction / vote_interaction），点击后统一转成 `/card button <key>` 回流，沿用现有约定 |
| 转链接卡「确认/调整/忽略」 | 同上，按钮 key 不变 |
| 证据视图、大表 | Markdown（≤4000 字）；超长转 CSV/PDF 文件发私聊 |

## 2.4 企业微信专门适配（润 10-17 第三轮）

原则：**不把飞书的做法一比一搬过来**，每一项都改用企业微信原生机制；所有企业微信相关代码集中在一个适配层，不再散落成多个平台补丁。

### 适配层的边界

| 层 | 位置 | 只做什么 |
|---|---|---|
| 发送库 | `adapters/notify/`（B1） | 后台服务唯一的出站接口：写发件箱，不碰凭证、不知道企业微信协议细节 |
| 网关侧适配 | `deploy/hermes/plugins/wecom_outbox/`（B1）+ `deploy/hermes/wecom_cards.py` / `patch_hermes_wecom_cards.py`（B3） | 唯一持有长连接的地方：主动推送、上传素材、卡片事件、按钮回流 |
| 群推送 | `adapters/notify/webhook.py`（B9） | 只给 AI 日报用的群 webhook |
| 身份 | ingress 插件（B6）、Core 守卫（B2） | 只认企业微信 userid / chatid，不再做 `ou_`/`oc_` 前缀推断 |

后台服务里不再出现任何 IM 平台的名字：它们只调 `Notifier`。

### 逐项改法（不是照搬飞书）

| 飞书现状 | 企业微信原生做法 | 包 |
|---|---|---|
| lark_status：发卡片后 PATCH 原地更新 | 企业微信不能修改已主动推送的卡片（只有点击事件后 5 秒内能更新）。改成**状态有变化才推一条**，同一事项用同一个 `dedupe_key` 合并，不刷屏 | B5 |
| AI 早报：推到各自机器人私聊 | 群 webhook 推 `news` 图文或 `markdown`（D-W6） | B9 |
| 比价提醒 | 普通提醒用私聊 markdown；需要你拍板的用 `button_interaction` 卡片 | B5 |
| 转链接卡「确认/调整/忽略」 | `button_interaction` 卡片；点击经 B3 转成 `/card button <key>`，消费方用 `decode_share_key()` | B3 + B5 |
| 维修利亚审批码 | 私聊 markdown 一条，不进群、不进卡片；`dedupe_key` 置空（每次都要到） | B5 |
| Moodle 原件发布器（飞书单文件 30MB） | 单文件 ≤20MB，超过的 ZIP 分卷，每卷一条 file 消息并附“第 n/N 卷” | B5 |
| p34 发文件 / 下载消息资源 | 发：发件箱 file；收：企业微信的下载链接 5 分钟失效、还要 AES 解密，改为直接使用 Hermes 入站时已解密缓存的本地文件 | B5 |
| 每轮任务进度卡（飞书补丁） | **不移植**。用原生流式回复，工具进度关闭（D-W7） | — |
| 审批卡（binance）、结果/选择卡 | 模板卡片 + `template_card_event`，校验点击人，5 秒内先改成“处理中” | B3 |
| 验收脚本（直接读飞书消息） | 改为读发件箱回执和网关日志；飞书版留作历史脚本 | B5 |

### 企业微信特有、飞书没有，值得用上的

- `enter_chat` 事件 + `aibot_respond_welcome_msg`：你第一次打开私人秘秘的私聊时发一条欢迎语。是否能借此满足"先说话才能主动推送"的前提，列入验收 A6 实测。
- `feedback_event`（回复下的点赞/点踩）：记进人设评估日志（`deploy/hermes/PERSONA_EVAL.md` 的数据来源），不另做界面。

## 3. 出站发件箱（替换 8 条直连飞书的推送路径）

因为只能有一条长连接，所有后台推送都交给网关里的插件发：

- `wecom_outbox` 插件（default profile 内）：监视 spool 目录 `/var/spool/assisthub/wecom-outbox/`（组 `assisthub-notify`，0770），每条消息是一个 JSON 文件：`{id, kind: markdown|card|file|image, to: owner|<chatid>, body, file_ref, dedupe_key}`。发送后移到 `sent/` 或 `failed/` 并写回执。按 `dedupe_key` 去重，按会话限流（≤25 条/分钟）。
- 共享库 `adapters/notify/`：给出 `Notifier` 接口和 `WecomOutboxNotifier`（只写 spool，不碰凭证）。`adapters/lark_status/lark.py` 的 LarkClient 用法换成 `Notifier`。
- 要迁移的发送方（scout 盘点，2026-10-17）：

| 发送方 | 现在 | 迁移后 |
|---|---|---|
| `adapters/lark_status` | 私聊卡片 + PATCH 更新 | Notifier；"原地更新"改为发新消息 |
| `adapters/ai_daily` | 早报卡片 | **群 webhook**（markdown / news / text_notice 卡片，D-W6）；webhook key 放 `/etc/assisthub-core/wecom-webhook.env` |
| `adapters/flight_compare` | 监控通知 | Notifier |
| `adapters/share_intake` | 带按钮卡片 | Notifier + 模板卡片按钮（§2.3） |
| `sre/agent/daemon.py` | 审批码 text、交互消息，硬编码 open.larksuite.com | Notifier（daemon 只写 spool） |
| `adapters/moodle_gateway` | `im/v1/files` 上传 + 发消息，30MB | Notifier file，≤20MB 分包 |
| `adapters/p34_host/documents.py` | 发文件到当前会话 + 下载消息资源 | 发：Notifier；收：改用 Hermes 已解密缓存的媒体路径 |
| `deploy/hermes/u5_evidence_samples.py`、`terminal-sandbox/acceptance.py` | 验收脚本 | 改成读网关日志/发件箱回执，或标为飞书历史脚本 |

## 4. 身份与配置改动

- ingress 插件（default/school/frugal、`patch_hermes_student_identity`）：身份字段从 `ou_`/`oc_` 换成企业微信 `userid` / `chatid`；`frugal_ingress` 放行 `wecom` 平台；`adapters/secretary_school/preflight.py` 的前缀校验同步更新。
- 私人秘秘 `platform_toolsets.wecom` 照搬 default 现在的 `platform_toolsets.feishu`，`feishu_doc/feishu_drive` 等飞书专用工具去掉。
- 两个 profile 都设 `display.platforms.wecom.tool_progress: off`（D-W7）；思考气泡与流式正文保留。现网飞书是 `tool_progress: all`。
- 凭据：`/etc/assisthub-core/wecom.env`（机器人 A）、`wecom-office.env`（机器人 B）、`wecom-webhook.env`（AI 日报群机器人），root 600 + 网关用户可读。**由润自己放上服务器**，总控和 worker 都不经手。
- 代理：`openws.work.weixin.qq.com`、`*.weixin.qq.com`、`*.qpic.cn` 直连（香港 → 腾讯），不走 KR 出口；`infra/scripts/subs.py` 补规则。
- `group_claim` 目前只在 VPS 上、不在仓库里：切换时从 default 等 profile 的 `plugins.enabled` 移除；源码先拉回仓库归档。

## 5. 施工包（Build DAG）

写集互不相交，一包一个 branch + worktree，Sol 6.1 High 施工；总控集成。

| 包 | 内容 | 写路径（独占） | 依赖 |
|---|---|---|---|
| B1 | `adapters/notify/` Notifier + spool 格式 + `wecom_outbox` 插件 | `adapters/notify/**`、`deploy/hermes/plugins/wecom_outbox/**` | — |
| B8 | 企业 profile `wecom-office`：config、对外人设、toolsets 白名单 | `deploy/hermes/wecom-office/**` | — |
| B9 | AI 日报群 webhook 发送端 | `adapters/ai_daily/**`、`adapters/notify/webhook.py`（B1 之后） | B1 |
| B2 | `wecom_chat_guard` 插件 + Core 守卫支持企业微信单聊 | `deploy/hermes/plugins/wecom_chat_guard/**`、`core/assisthub_core/tools/feishu.py`→改名 `im_guard.py`、`core/assisthub_core/contracts.py` | — |
| B3 | 模板卡片：审批卡、结果/选择卡、`/card button` 回流（Hermes 补丁） | `deploy/hermes/patch_hermes_wecom_cards.py`、`deploy/hermes/wecom_cards.py` | — |
| B4 | 专员后台化：`mimi-desk` MCP + 各专员 api_server 配置模板 + school broker 转发 | `adapters/mimi_desk/**`、`deploy/hermes/{ai-daily,frugal,link-intake}/`、`sre/persona/` | — |
| B5 | 其余 7 个发送方改用 Notifier（ai_daily 归 B9） | 表 §3 所列各目录（除 `adapters/ai_daily`） | B1 |
| B6 | ingress 身份迁移 + school preflight | `deploy/hermes/plugins/{default,school,frugal}_ingress/**`、`deploy/hermes/patch_hermes_student_identity.py`、`adapters/secretary_school/preflight.py` | — |
| B7 | 部署脚本 + 配置片段 + 回滚脚本（`deploy/gha/mimi-wecom-cutover.sh`、`mimi-wecom-rollback.sh`） | `deploy/gha/mimi-wecom-*`、`deploy/hermes/wecom/**` | B1–B6、B8、B9 |

每包交付标准：新增单测 + 受影响模块原有测试通过（本机用 hermes venv python3.11 unittest）；回放企业微信入站 JSON（单聊文字、单聊文件、群 @、卡片点击）。

## 6. 切换步骤（一次性，D-W4）

1. 润在管理后台：智能机器人 → 创建「私人秘秘」「秘书小姐」「读博秘秘」三个 → 各自 API 模式 → **长连接**，BotID/Secret 分别放进 `wecom.env` / `wecom-office.env`；把秘书小姐拉进群；群里添加「消息推送」群机器人，webhook 地址放进 `wecom-webhook.env`。
2. 部署前确认没有其他会话在部署（Lark UI 线、Codex 线）。备份全部 profile config 和 systemd 单元。
3. 部署 B1–B7；default 开 `wecom` 平台（机器人 A），wecom-office 开机器人 B，school 开机器人 C（凭据 `/etc/assisthub-school/wecom.env`，属主 assisthub-school）；**同时**在全部 profile 关闭 `feishu` 平台（配置保留，只是 `enabled: false`）；专员切到 api_server。
4. 润先在企业微信私聊私人秘秘发一句（打开主动推送前提）。
5. 跑验收（§7）。任一 P0 不过 → 运行 `mimi-wecom-rollback.sh`：恢复备份 config、重启网关，飞书在几分钟内恢复。
6. 14 天后润确认，再删除飞书应用和 `lark.env`。

## 7. 验收（Acceptance DAG）

Wave 1（离线，可并行）：A1 回放入站事件；A2 群聊守卫拒绝私人工具；A3 发件箱去重/限流/失败重试；A4 卡片点击人校验。
Wave 2（上线后，真实客户端，测试群 + 润私聊）：
- A5 私聊：文字、图片、PDF、语音各一条，秘书小姐能读
- A6 主动推送：早报按时到达；**润静默超过 24 小时后**推送仍能到达（验证官方未写明的有效期）
- A7 群聊：不 @ 不回；@ 秘书小姐后回答公开问题；问"我的邮件"被引导去私聊；别人私聊机器人 B 无响应；私人秘秘在群里不响应
- A7b AI 日报按时出现在群里（webhook）
- A7c 两个机器人回复里都不出现工具调用信息，后台日志里有
- A8 委派：ask_frugal、ask_maint（含审批码到私聊）、ask_school（只读查资料）各一次
- A8b 读博秘秘私聊：文字、PDF、录音各一条；别人私聊它无响应；它不出现在群里
- A9 审批卡：binance 模拟单（实盘仍关）点击确认后执行
- A10 大文件：Moodle 原件包 >20MB 自动分包
- A11 回滚演练：在测试时间窗执行一次 rollback 再切回

## 8. 风险

| 风险 | 处理 |
|---|---|
| 主动推送的有效期未知（可能 24 小时或更短） | A6 实测；若有期限，发件箱暂存，并在润下次说话后补发；必要时再加「自建应用」作推送通道（需要备案域名，届时另议） |
| 一次性切换无双发 | 飞书配置只停用；回滚脚本先在 A11 演练 |
| Hermes 升级覆盖企业微信卡片补丁 | 同飞书补丁的做法：升级后重跑 patch，写进 Hermes 升级清单 |
| 群里有外人，私事外泄 | 守卫在工具层强制执行，不只靠人设；A7 必测 |
| 长连接被踢（误开第二个连接） | 只有网关持有凭证；发件箱模式下其他服务拿不到 Secret |

## 9. 不在本次范围

- 个人微信（`task/weixin-maint-20261013` 那条线）。
- 企业微信文档、日程、表格等办公能力接入。
- 读博秘秘的隔离模型调整。
