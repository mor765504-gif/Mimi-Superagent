# 板块：秘书界面（秘秘 · 转链接 · AI日报 · Lark 卡片）

冻结基线 `freeze/2026-09-23` = `febb55b`。本板块分支 `area/secretary`，本地 worktree `.worktrees/secretary`。
负责路径：`deploy/hermes/`（`patch_google_workspace_skill.py` 除外，归 google 板块）、`adapters/lark_status/`、`adapters/share_intake/`、`adapters/ai_daily/`、`deploy/caddy/`，以及 `deploy/systemd/` 中 lark-status、lark-brief、share-intake、ai-daily 的 unit 与 env 示例。测试在 `adapters/tests/test_{lark_status,share_intake_*,ai_daily}.py`。

「飞书」在本项目指 Lark 国际版（`FEISHU_DOMAIN=lark`）。三个 Lark 应用共用一个 Hermes 多路网关，各自是独立 profile 和窗口。

## 已实现功能

**秘秘（主秘书，default profile）**
- Hermes v0.21.4，Lark 长连接，私聊配对（1 个已批准用户），模型 `deepseek-flash`。
- 主窗口工具集：2026-10-11 MTS-1 在 default 的现有飞书显式名单中新增 `terminal`、`file`；`terminal/process_manage/read_file/write_file/patch/search_files` 均走隔离后端 `mimi_sandbox`，其余工具保留。主窗口可用 python3、pdftotext 转换与 ZIP 打包，并由只读交接目录通过 `MEDIA:` 作为飞书文件回传。未新增 code/browser；school 配置、Core 权限、人物卡不变。部署/回滚及审批范围见 [隔离终端说明](../../deploy/hermes/terminal-sandbox/README.md)，实测与残余项见 [MTS-1 报告](../evidence/2026-10-11-mts1-terminal-sandbox.md)。
- 人设 `deploy/hermes/SOUL.md`，验收记录在 `PERSONA_EVAL.md`。
- 人设 v2（2026-09-25 00:15 +08 已部署）：三个窗口共用秘秘 `SOUL.md`，各窗口只叠一层角色——维修 `sre/persona/ROLE.md`（area/sre）、转链接 `deploy/hermes/link-intake/ROLE.md`（`deploy.sh` 安装）。写法取自 SillyTavern Character Card V2 + Ali:Chat：示范对话为主、规则压成末尾底线；方向来自与润的苏格拉底式访谈（大姐姐气质、只是秘书且不映照现实关系、反爹味、先有语气再有内容、"润先生"只在收尾、维修=同一人换工装的工科女）。服务器旧版备份 `*.bak-v1-20260925-001539`。以后改任何窗口的人设，默认先改共用 SOUL，再动角色层。任务、成本、健康、执行结果以 Core 工具为准，人设文本不能当事实来源。
- 酒馆式角色运行时（2026-09-25，#69 架构、本 PR 迁移；方案 `docs/plans/2026-09-25-persona-runtime.md`）：
  - **唯一人物编辑源** `deploy/hermes/persona/card.json`（CCv3）；三个窗口的差异在 `profiles.json`；编排参数 `runtime.yaml`；迁移对账 `provenance.json`（v2 的每一段都有去向）。
  - `deploy/hermes/SOUL.md` 改为 `build.py` 生成的小型静态前缀（名字、关系、底线），**不要手改**；维修/转链接 = 生成 SOUL + 各自 ROLE（ROLE 只剩工作范围、流程、权限）。
  - 其余人设（气质、说话方式、时间感、窗口切面、带前提的示范）由 Hermes 插件 `mimi_tavern`（`deploy/hermes/plugins/`）每次请求按场景注入；示范的前提尽量变成工具回执条件（如“审批码已发”要本轮 `ops_request_action` 成功）。planner 默认关闭。
  - 构建/检查：`python3 deploy/hermes/persona/build.py build --output .build/persona`（`--write-repo-soul` 同步仓库 SOUL）、`check-migration`、`inspect`。测试：`python3 -m unittest discover -s deploy/hermes/persona/tests -p 'test_*.py'`（Hermes 侧用例在 VPS 的 Hermes venv 里跑）。
  - 部署/回滚：`deploy/hermes/persona/deploy_persona.sh`（一次备份、`--activate`、`--rollback`），只改三个 profile 的 SOUL、`context.engine`、persona bundle/manifest 和插件链接，不动工具、MCP、cron、Core。`sre/persona/deploy_maint.sh --persona-only` 与 `link-intake/deploy.sh` 都转到这个入口。AI日报不在范围内。
  - 制卡、调人设先读 `.claude/skills/persona-coach/SKILL.md`。
  - **已上线（2026-09-25 23:08 +08，发行 `fc4967a`）**：三个窗口 `context.engine: mimi_tavern`，插件链接到 `/opt/assisthub-persona/releases/fc4967a/mimi_tavern`，每个 profile 有 `persona/bundle.json` 与 `persona_manifest.json`（镜像到 `state/vps`），会话侧状态在各自 `persona_state/`（2026-09-26 起连同全部会话镜像到 `state/vps` 的 `chats/`）。网关 `systemctl reload` 一次，四个 Lark 窗口重连。备份 `/root/persona-backups/release-fc4967a-20260925-230827`，回滚：`sh deploy/hermes/persona/deploy_persona.sh --rollback <该目录>` 后 reload 一次。验收记录 `deploy/hermes/persona/evals/REPORT-2026-09-25.md`。
  - 未做：润在 Lark 手机端的实测（旧会话要 `/new` 才用上新 SOUL）；精调；planner（默认关）。
- 上下文配置（2026-09-26 01:22 +08 已上线，default 与 maint；link-intake、ai-daily 未动）：`agent.reasoning_effort: high`、`compression.threshold_tokens: 160000`、`memory.memory_char_limit: 10000`、`user_char_limit: 6000`；不开 `proactive_prune_tokens`。两份记忆里指润的“她”（61 处）已改为“他”。数据与依据见 `deploy/hermes/persona/evals/REPORT-2026-09-26-context.md`。备份 `/root/persona-backups/context-20260926-012029`（含两份 config 与 memories），回滚＝拷回后 reload 一次。记忆是会话快照，各窗口 `/new` 后才用上新上限和新代词。
- 网页搜索（#53）：Hermes 原生 `web_search` + `web_extract`，后端用 Parallel 免密钥档，搜索规则五行写在 `agent.system_prompt` 里，SOUL 未改。手机实测记录见 #54。
- 收到分享链接时仍会处理，并提示用户改去「转链接」（#55）。

**Lark 卡片（`adapters/lark_status`）**
- 状态卡每 5 分钟生成，功能视图和工程视图用同一份快照。卡片原地更新，只在降级或恢复时推送，同一事件去重。状态存在 `/var/lib/assisthub-lark/state.json`。
- 早报每天 08:00（Asia/Shanghai）推送，数据来自 Core `get_brief`（#13、#14、#41）。

**转链接（`link-intake` profile + `adapters/share_intake`，#49 #52 #55）**
- 流程：ChatGPT 分享链接 → Markdown 快照 + 签名下载链接 → 一次 DeepSeek 分析 → 生成提案 → 用户确认 → 写入 Core（现有命令 + v7 上下文登记）。
- 守护进程 `assisthub-share-intake`：socket + `127.0.0.1:8791` 下载服务 + Caddy 路径 `/share-intake/download/*`。chatgpt.com 拒绝香港出口，所以抓取走台湾 HTTP 代理。
- 独立 Lark 应用和窗口。工具集 `mcp-share-intake mcp-assisthub-core(仅 get_context) clarify`，技能 `assisthub/share-intake` 与 `assisthub/card`。

**AI日报（`ai-daily` profile + `adapters/ai_daily`，#43）**
- 橘鸦AI早报 RSS 每天发一张卡到独立 Bot，在 09:50–13:50 之间每逢 :20、:50 检查一次。
- 独立 Hermes profile，只有 `mcp-ai-daily clarify`，不接 Core。代码从 `/opt/assisthub-ai-daily/releases/<commit>` 运行。

**Google OAuth 公开页（2026-09-25，已部署）**
- `deploy/caddy/mimi-oauth.caddy` + `deploy/caddy/mimi-oauth/`：`https://23-27-96-243.sslip.io/mimi/` 首页和 `/mimi/privacy.html` 隐私政策，供私人 Gmail 的 OAuth 应用（GCP `mimi-gmail-509702`）发布为正式版。服务器 `/srv/mimi-oauth/`，Caddyfile 备份 `Caddyfile.before-mimi-oauth-20260925`。邮件接入本身记录在 google 板块。

## 运行状态（来源：`docs/SERVER_STATE.md`，2026-09-23 记录，本次未重新观测）

以下均为 active/running：`hermes-gateway-7944f2ae`、`assisthub-lark-status.timer`、`assisthub-lark-brief.timer`（2026-09-30 起停用，只留 07:45 秘秘早报）、`assisthub-share-intake`、`assisthub-ai-daily.timer`，以及 `link-intake`、`ai-daily` 两个 profile。

已知坑：网关运行中新增的 profile 能连上 Lark，但要等网关重启后才会加载它的 MCP。

## 工作记录

#6 Lean 方案 · #9/#10 D19 决定：状态卡在 Lark，不做 Web 看板 · lean/hermes-persona（并入 #10）· #12 状态卡 · #13 早报 · #14 · #15 · #43 AI日报 · #49 Share Intake V1 · #51 · #52 「转链接」窗口 · #53 原生网页搜索 · #54 手机实测 · #55 转链接上线 + 人设提示。

## 未完成 / 下一轮入口

- 转链接还没在线上走通两步：通过 Hermes `card` 技能真实点击按钮，以及确认后写入 Core。
- 台湾代理 5 次探测超时 1 次，首次线上创建也超时。
- 手机端是否收到，要和服务端发送成功分开核对。
- 用户提出“飞书出口偏少”，多入口/多人格怎么划分，留到下一轮架构改造决定。

## 验证

`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest adapters.tests.test_lark_status`（share_intake、ai_daily 同理）。本次整理只改文档，未跑测试。
