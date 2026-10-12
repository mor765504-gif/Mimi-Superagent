# 板块：Google（日历投影 · Gmail/Drive）

冻结基线 `freeze/2026-09-23` = `febb55b`。本板块分支 `area/google`，本地 worktree `.worktrees/google`。
负责路径：`adapters/gcal_projection/`、`adapters/google_sources/`、`deploy/hermes/patch_google_workspace_skill.py`，以及 `deploy/systemd/` 中 gcal-projection、google-sources 的 unit 和 `gcal.env.example`。测试在 `adapters/tests/test_{gcal_projection,google_sources,mail_watch}.py`。

## 已实现功能

| 能力 | 说明 |
|---|---|
| 日历投影 `gcal_projection` | 把 Core 日程写到专用日历「秘书（AssistHub）」。按内容建立稳定映射，事件 id 由内容决定（插入重试时认领已有事件，不会重复建），每次写后回读。用 etag 检测漂移：手机上改过或删掉的事件只报告、不覆盖，`--adopt` 可重新接管。只写自己的日历 |
| 授权 | 一次授权覆盖 Calendar、Gmail、Drive（#40），走内部 OAuth 客户端，服务器上有独立授权脚本 |
| 读取器 `google_sources` | 每 15 分钟只读抓取：Gmail 近期来信、等待回复的线程，以及 Drive 上别人改过的文件，写入 Core source events。结果供 `get_inbox` 和早报的 📧/📁 两节使用 |
| 大学邮件 → 日程 `uni_mail/watch/llm` | 准实时读邮件，由 DeepSeek 抽取成 `email_extract`，再由 tick 里的 `sync_email_items` 写入日程（#46）。**常驻服务已撤回**，改为按需读取；已抽取的数据保留 |
| Lark 里操作 Google `google_workspace_mcp` | 薄 MCP：直接调用 Hermes google-workspace 技能自己的函数（授权、输出沿用技能），让没有 terminal 的 Lark 窗口也能用。Gmail 搜索/读/附件/标签/单封改标签/发信/回复，`gmail_bulk_modify` 按查询批量改标签（不带 apply 只数数；每次 ≤5000，拒绝 TRASH/SPAM），`gmail_trash` 按查询移到垃圾桶（每次 ≤500），日历读写，Drive/Docs/Sheets/联系人只读。不开放 drive upload/download/share/delete（会碰服务器文件或扩大分享）。账号跟随 `HERMES_HOME/google_token.json` |
| Hermes 按需全文 | 用 Hermes 自带的 google-workspace 技能（#47、#48），并打了本地补丁：处理嵌套 MIME 正文、列出附件、PDF 附件经 `pdftotext` 读取。可读 Gmail、Calendar、Drive、Docs、Sheets、Contacts |

## 运行状态（来源：`docs/SERVER_STATE.md`，2026-09-23 记录，本次未重新观测）

- `assisthub-gcal-projection.timer` 已启用，每 15 分钟一次。首次 apply 建了 11 个事件，回读无误；第二轮 11 个不变。
- `assisthub-google-sources.timer` 已启用，每 15 分钟一次。首轮 Gmail 13 条、Drive 2 条。
- `assisthub-mail-watch.service` 已停用并禁用。停用前读了 289 封，约 $0.06。
- Hermes google-workspace 已授权并打补丁，未打补丁的原版备份在服务器上。

**2026-09-25 私人 Gmail 接入 Lark 秘秘（已部署）**
- 账号：Hermes 技能令牌 `~/.hermes/google_token.json` 换成私人 Gmail mor765504@gmail.com。OAuth 客户端在该账号自己的 GCP 项目 `mimi-gmail-509702`（外部、正式版、未送审，桌面应用客户端），授权 8 项：gmail.readonly/send/modify、calendar、drive、contacts.readonly、spreadsheets、documents。`setup.py --check-live` 通过。
- Monash 令牌原件保留为 `google_token.json.monash-inactive` 和 `.bak-monash-20260925`，现由第二个 MCP 使用（见下），旧客户端 `google_client_secret.json.bak-monash-20260925`。后台 `google_sources`/`gcal_projection` 用 `/etc/assisthub-core` 下的另一份凭据，不受影响。
- MCP：`/opt/assisthub-google-mcp/releases/<commit>` + `current`，Hermes `mcp_servers.google-workspace`（venv python，`GWS_SKILL_DIR`、`HERMES_HOME`），`platform_toolsets.feishu` 加 `mcp-google-workspace`。配置备份 `config.yaml.bak-google-mcp-20260925`。网关 10:30 重启，四个 profile 均重新连接，注册 16 个工具。
- 正式版需要首页和隐私政策：Caddy 新增 `handle_path /mimi/*` → `/srv/mimi-oauth`（`https://23-27-96-243.sslip.io/mimi/`、`/mimi/privacy.html`），授权域名 `sslip.io`。备份 `Caddyfile.before-mimi-oauth-20260925`。仓库里的 `deploy/caddy/` 属 secretary 板块，尚未同步这条路由。
- 授权坑：技能的回调固定为 `http://localhost:1`，Chrome 把 1 号端口列为不安全端口，跳转页打不开，手动复制网址又容易出错。可行的做法是用技能自己的 `get_auth_url()` 并临时把 `REDIRECT_URI` 设为 `http://localhost:8765`（pending 文件会记下这个地址，`--auth-code` 按它换取），本机在 8765 上接住回调，把整段网址通过 ssh stdin 交给 `setup.py --auth-code`。
- **两个邮箱并存（同日追加）**：一个进程对应一个账号，由 `HERMES_HOME` 决定。第二个 MCP `google-workspace-monash` 指向 `/home/hermes/.hermes-monash-gws/`（Monash 令牌 + Monash 内部客户端，0600），`GWS_ACCOUNT` 把邮箱名写进每个工具说明；Lark 工具集含 `mcp-google-workspace` 和 `mcp-google-workspace-monash`。配置备份 `config.yaml.bak-monash-mcp-20260925`。
- **Lark 实测（2026-09-25 10:37–10:41）**：秘秘分别调用两个账号，回答私人 Gmail 14 封未读、Monash 1 封，并列出最近未读；按要求只把一封标成已读；批量标已读只预览（12 封），没有执行。服务器独立核对：私人 13 封、Monash 1 封，与她的回答一致。

## 工作记录

#37 日历投影 · #39 · #40 一次授权三项 · #41 早报标注已同步 · #42 · #44 Gmail/Drive 读取器 · #45 · #46 邮件监视 + 大学邮件排程 · #47 Hermes 按需读 Google · #48 改用 Hermes 自带技能 · #50 冻结点。

## 未完成 / 下一轮入口

- 把没回复的已发线程转成等待项，需要先征得用户同意。
- 给 followup_draft 做 Gmail 草稿路径，仍然不做发送。
- 邮件监视代码（`watch.py`、`uni_mail.py`）已不在运行，下一轮决定保留还是删除。
- Apple 日历只用于显示，不作为事实来源。

## 验证

`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest adapters.tests.test_gcal_projection adapters.tests.test_google_sources`，测试跑在假 Google 上，不连真实服务。本次整理只改文档，未跑测试。
- **写操作要润点卡（2026-09-28，PR #97）**：两个 Google MCP 在 VPS `config.yaml` 里都是 `trust: untrusted`；只读工具带 `readOnlyHint=true` 直接跑，gmail_send/reply/modify/bulk_modify、calendar_create/delete 先弹飞书审批卡，点 Once 才执行（别点 Always）。飞书后台「Jeon的秘书小姐」已用长连接订阅 `card.action.trigger` 并发布，长连接模式不需要 Card Request URL。配置备份 `config.yaml.bak-trust-*`。
- **审批范围收窄、卡片改中文（PR #99，2026-10-12 修订，未部署）**：#97 上线后读邮件也弹卡。根因是 Hermes 在 mcp 2.x 下读 `annotations.readOnlyHint` 拿到 None（属性已改名 `read_only_hint`），所有工具都被当成写操作。该判断已由 [Hermes PR #133532](https://github.com/NousResearch/hermes-agent/pull/133532) 于 2026-10-05 修复；`deploy/hermes/patch_hermes_approval.py` 只把卡片改成中文、写明账号/收件人/主题/正文或查询，点完的卡保留这段摘要，兼容旧文案和上游 i18n 锚点。润定的范围：读、标已读/归档/加星/改标签不问；发信、回复、移到垃圾桶（`gmail_trash`）、日历新建/删除要点卡。Hermes 升级会覆盖中文补丁，需重跑；部署时若仍有旧 schema 缓存，应清 `~/.hermes/cache/mcp_schema_cache.json`（旧条目记着 readOnlyHint=False）再重启网关。本 PR 的合并不授权这些部署操作。
