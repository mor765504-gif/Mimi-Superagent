# 收敛工程总控入口

日期：2026-10-01。设计版本：v1.1。范围：API成本、闭环与现行指引、按证据瘦身。

用户已确认设计并要求继续发布施工前指导。此目录是当前文档交付，不是产品部署回执；C0–C7尚未由本次发布执行。不要把前轮“已冻结”的产品范围当作所有原始需求已完成。

## 1. 读什么

先遵守根 [AGENTS.md](../../../AGENTS.md) 以及 [REPOSITORY](../../architecture/REPOSITORY.md)、[LEAN_CORE](../../architecture/LEAN_CORE.md)。本轮从 [DESIGN.md](DESIGN.md) 读取决定，再按 [IMPLEMENTATION.md](IMPLEMENTATION.md) 当前包读取相关源码。当前队列仍是 [NEXT](../../program/NEXT.md)，本文件不创建第二套全仓队列。

只给worker当前包、对应设计段和必要源码。不重喂全部讨论，不重扫全仓，不再组织第三轮方案辩论。现行文档有冲突时由C0按代码和带日期事实对账；不能按“哪篇更长”选权威。

## 2. 基线与证据

评审和设计基线：`f9a86120cd118b218035ae6aa2569c5e714d520b`。本轮文档发布前重新读取main仍为该提交。生产代码、各侧车、Hermes补丁及state/vps观测另有版本，不以main替代。

**施工基线对账（C0，2026-10-01）**：设计基线 `f9a86120`；本目录首次发布于 `e4d03749`；施工开始时 main 为 `2e5fda1`。`e4d03749..2e5fda1` 共 5 个提交（PR #132/#133），只改 `adapters/intelligence/` 及其文档/证据：Luna subscription Codex adapter、独立 OAuth、public-research consumer 启用、每次 execution 内的 DS fallback、`openai-codex`/`subscription`/cost unknown 计量语义。这些是**现行代码与生产事实**，收敛工程保留，不当作漂移回滚；其余 C0–C7 文本不受该区间影响。现行事实已写入 [NEXT](../../program/NEXT.md)、[SERVER_STATE](../../SERVER_STATE.md#2026-10-01-refresh-c0-reconciliation) 与 [intelligence README](../../../adapters/intelligence/README.md)。

模型与部署事实不从旧聊天推断。10月1日/9月30日早报的10/3轮等统计来自用户转交评审，并非本次复测；两天样本不作因果结论。未观测项保留unknown，7天从有效覆盖建立时开始，不从文档日期倒算。

## 3. 授权与状态

| 动作 | 状态/处理 |
|---|---|
| 确认v1.1设计、发布本轮GitHub指导、生成启动指令 | 已获批准 |
| 启动本地产品实现 | 由用户启动工程总控后按本文件进行；本次文档发布没有代为启动 |
| 原生生产探测、部署、重启、私有模型调用、真实外发 | 沿用对应的实际已有授权；无对应授权只停相关步骤，不反复申请已有效授权 |
| 敏感provider白名单与现行未知路径处置 | 待决定；先只读核对，不扩大私人内容，不擅自切换/停原链 |
| 挂起三个订阅写工具 | 待决定；C2先等效固定现有暴露面，不能暗中删工具 |
| 旧影子链停用与删除 | 分阶段待批准；可先做消费者核对 |
| 第二邮箱自动对账 | 先查既有授权能否复用，确有缺口再报告 |

计划被NEXT链接仅表示选用依据，不授予外部动作权限。已批准的规则：读/标已读/归档/加星/改标签不弹卡；发信/回复/删除、日历新建/删除要弹卡；未列动作维持原规则。早报依据邮件自动关闭任务，waiting回信只received。人物唯一编辑源card.json不动。学校只学明确喂书；具体技能发布仍绑定已批准内容、版本和目标。

## 4. 工作顺序

| 包 | 下一项交付 | 起始状态 |
|---|---|---|
| C0 | 权威入口与有效决定、欠账对账 | LOCAL_VERIFIED（文档；无生产变更） |
| C1 | 时间稳定测试与最小CI | LOCAL_VERIFIED；GitHub CI run #2 通过 |
| C2 | 工具/补丁/部署漂移、敏感请求路径 | LOCAL_VERIFIED；NOT_DEPLOYED |
| C3 | 用量覆盖与恢复正确性、测量基线 | 正确性 LOCAL_VERIFIED；NOT_DEPLOYED；测量基线未开始（需部署后观测） |
| C4 | 邮件分步恢复和有限重分析 | LOCAL_VERIFIED；NOT_DEPLOYED |
| C5 | 早报对账投影与配对只读比较 | LOCAL_VERIFIED（未接线）；NOT_DEPLOYED |
| C6 | 消费方普查、获准后的分阶段退役 | 普查完成；停用/删除 pending_decision |
| C7 | 已交付范围的集中验收 | 完成：[交付记录](../../evidence/2026-10-01-convergence-delivery.md)（分支未合并、未部署） |

实现状态用NOT_STARTED/IN_PROGRESS/LOCAL_VERIFIED/BLOCKED；生产状态另记NOT_DEPLOYED/LIVE_PENDING/LIVE_VERIFIED。决策待定是pending_decision，不是假装失败或完成。C2/C3观察与C4/C5本地工作可交错；7天不能变成全局暂停。

## 5. 工程编排

沿用用户选择：Opus 5.5总控、GPT worker实现。模型名称是用户工程选择，不杜撰API ID/账号权限；使用现有CLI或窗口，不为讨论建立新调度平台。工程额度、运行API和实验费用分开。

同一共享代码区一个主要写入者；只读调查可并行。总控派工卡写目标、基线、允许路径、输入输出、必测断言、授权范围和停止条件。worker自己完成局部实现/TDD，返回提交、命令结果、未覆盖及回滚。总控审必要diff，不并行写第二套实现，不机械重复全量测试。

无变化等待由进程/定时器完成，不用高成本模型频繁询问进度。相同失败两轮没有新证据时停止该项重复探测，说明已知事实和阻塞；独立任务继续。阶段结果持久保存，允许新会话从短回执恢复，不启动长时间的模型监督链。

## 6. 启动 prompt

```text
你负责 AssistHub 2026-10-01 收敛工程总控。用户已确认 v1.1 设计及前置文档。先读根 AGENTS、docs/plans/2026-10-01-convergence/CONTROL.md、DESIGN.md 和 IMPLEMENTATION.md 的 C0，不重新设计架构或重读全部历史聊天。

沿用 Opus 5.5 总控与用户指定 GPT worker；使用现有工程登录和环境，不把工程任务转成秘秘运行API，不擅自代选型号。一个共享代码区一个主要写入者；只读调查可并行。每次下发一个可验收工作包和必要上下文，你不同时写另一套实现。

从C0开始，确认实际工作树/基线和相关运行证据，再推进可执行工作。C1建立必需测试底线；C2/C3的观察与独立本地C4/C5可交错，七天未到不是全局停工理由。

保持现有功能、来源准确性、时效、人设、权限、取消恢复和回执。旧计划先迁出有效决定/欠账再归档。不重写Core，不建通用缓存，不按行数删，不自动改模型/provider，不动VPN或活跃旧API/PostgreSQL。

用量按真实来源/区间去重并处理接受后checkpoint失败；backfill不当重分析；邮件成功阶段复用，有限重分析先预览。早报候选与生产链用相同写前输入，只读比较，不双写，不把旧版当真值。退役核对运行、部署、回滚消费者，七天无访问不等于无人使用。

逐项读取CONTROL授权表：已有有效授权不再询问，待决事项不能自批；没有权限只停对应动作。不要把本次文档发布当部署授权。

worker完成或阻塞后回报提交、实际测试、部署/窗口状态、缺口与回滚。等待不靠模型轮询，重复失败无新证据就收手。最后C7只验当前完成范围，unknown不补零，未验收不宣布完成。
```

## 7. 最小交付回执

### C0 回执（2026-10-01）

- 基线：main `2e5fda1`（对 `e4d03749` 的差异见 §2）。生产只引用 state/vps `aa066b1`（18:45 +08）与带日期记录，未连服务器。
- 改动：NEXT（现行状态、§2a 早报、§2b 用量直报、§8、新增 §9 迁出的有效决定/未验收项）、SERVER_STATE（2026-10-01 对账段及过时行更正）、plans/history 索引、intelligence README 生产状态；旧 2026-09-29 计划及 2026-09-30 交接移入 `docs/history/2026-09-29-mimi-upgrade/` 并加失效横幅；修正引用它们的相对链接。
- 检查：仅 diff/链接/范围检查（文档包不跑产品测试）。
- 实现 LOCAL_VERIFIED；生产不适用（文档）。回滚：revert 该提交。
- 交给后续包的新事实（只记录，不改行为）：
  - C2·B：`assisthub-mail-watch` 实际 enabled/running（SERVER_STATE 旧表写 disabled），读取 `attendance-deepseek.env` 的 `DEEPSEEK_BASE_URL`，值未知；default profile 的 delegation 子代理 `provider: deepseek`、带 `mcp-google-workspace-ro`，与五个主 profile 的 OpenRouter 路由不同。两者都是私人邮件路径，provider 政策待核。
  - C2·A：mirror 不覆盖 `/etc/assisthub-mcp/` 与 `p34-code` 指针，public-research 的 Luna 配置只有带日期部署记录，无持续观测。
  - C3：Core `host` 组件 degraded/disk_high（85–86%），属于运行事实，不在本轮功能范围；delegation 子代理用量在何处计量未知。
  - C6：shadow worker/discovery、strategy discovery 仍 active，旧 08:00 早报 timer disabled、unit 保留。

### C2 事实采集（只读，2026-10-01；源：state/vps `aa066b1` 与仓库代码）

工具暴露：Core MCP 由静态 `EXPOSED_TOOLS` 决定（38 个，含订阅 4 个：`get_subscriptions` 读，`record_subscription`、`record_subscription_observation`、`manage_subscription_reminder` 写）。default 与 maint 的 feishu/cron 均无 `tools.include` 过滤，故按配置+代码推断三个订阅写工具**当前已暴露**（未观测实际 tools/list）。挂起与否仍是 pending_decision，C2 只做等效固定。link-intake 仅 `get_context`；ai-daily、frugal 无 Core。

敏感/provider 路径（端点值未知者保留 unknown，不做外网探针）：

| 路径 | 数据类别 | 实际端点来源 | 已知数据政策 | 状态 |
|---|---|---|---|---|
| A. public-research（Luna） | 公开材料 | `chatgpt.com/backend-api/codex/responses`（订阅、独立 OAuth）；fallback OpenRouter `/chat/completions` | fallback 请求体只有 `allow_fallbacks:false`/order，**无 `data_collection`/zdr**；公开材料，不归 sensitive_text | 现行；env 文件不在 mirror |
| B1. mail watcher | 学校邮件全文 | `DEEPSEEK_BASE_URL`（值未知，缺省 `api.deepseek.com`），`attendance-deepseek.env` | unknown | running；待决 |
| B2. default delegation 子代理 | Gmail 只读（个人+Monash） | Hermes 内置 `deepseek` provider，profile `.env` 无 BASE_URL → 端点为 Hermes 内置缺省，unknown | unknown | 现行；待决 |
| B3. default 主模型 | 通过 Core `get_inbox`/`get_email_thread` 与 Google MCP 读到私人邮件正文 | OpenRouter，固定上游 gmicloud→deepinfra→streamlake | `data_collection: deny`（≠ ZDR） | 现行 |
| B4. share_intake / link-intake | 用户转交的私人对话 | `DEEPSEEK_BASE_URL`（同 B1 env）；link-intake 主模型 OpenRouter | unknown / deny | 现行 |
| B5. secretary_school | 用户喂入材料 | `/etc/assisthub-school/runtime.json` → provider env（据记录 `luna-closeout.env`，OpenRouter 变量名） | 未见 data_collection 设置；unknown | 不在 mirror |
| B6. legacy shadow worker / attendance API / 签到视觉 | 签到等私人素材，其他 unknown | `intelligence-model.env`（OPENAI_BASE_URL）、`attendance-deepseek.env` | unknown | shadow worker running |

以上不改变任何 provider；敏感 provider 白名单与未知端点处置仍为 pending_decision，未知期间不扩大私人内容处理范围。

观测缺口（交 C2 代码）：sre collector 不检查 Hermes 补丁 marker；drift 不覆盖 Hermes config、`/etc/assisthub-mcp/`、`p34-code`、school runtime；frugal 人设比对指向不存在的 SOUL.md；`deploy_maint.sh` 每次运行重复追加 maint cron 的 `mcp-sre-agent`（mirror 中重复 3 次）。

模板漂移：`core/hermes_config.sample.yaml` 的 feishu 工具集停在 2026-09-23（7 项，生产 16 项）；`deploy/hermes/delegation/config.snippet.yaml` 的 feishu `-ro` 项缺 `mcp-` 前缀、`agent.disabled_toolsets` 在生产不存在；frugal 样例缺 Lark env 与 cli/cron 工具集；`profiles.json` 无 ai-daily。均为记录，未改配置。

### C3 事实采集（只读，2026-10-01）

- Core `record_usage` 按 `attempt_id` 插入一次。来源：intelligence UsageSink（uuid4 每 attempt，WAL spool）；mail watcher 与 share_intake 直写（`deepseek:<response id>`，无 spool）；usage_bridge pg（`pg-ai-model-usage:<row>`，近 3 天窗口）与 hermes（`hermes:<session>:<task>:<model>:<sha8>:calls<N>`）。
- 生产 `assisthub-usage-hermes` 只读 default `/home/hermes/.hermes/state.db`；其他 profile 与 school 各有 state.db，**未计量**；delegation 子代理用量是否进入 session 聚合 unknown。
- 已识别缺陷（C3 代码修复）：接受后 checkpoint 前崩溃再增长→重复计；计数回退后 id 复用→少计；调用数不变的 token 增长被丢弃；hermes key 无来源身份；首次接入按“Core 有任何 hermes 用量”一律建基线；响应无 id 时 `deepseek:None` 互相去重→少计；checkpoint 无 fsync。

### C6 消费方普查（只读，2026-10-01；源：state/vps `aa066b1` 与仓库）

只分类，不停用、不删除；停用与删除仍为 pending_decision。

| 目标 | 运行事实 | 消费方 / 副作用 | 分类 | 未观测 |
|---|---|---|---|---|
| `assisthub-shadow-worker@1/2` | running；drop-in `zz-deepseek.conf` 把 release 钉到 `0a95405a`（DeepSeek `deepseek-flash`），基础 unit 为 `59b4a96b` | 写 PG `ai_shadow_results/queue`、`ai_budget_reservations`、`ai_model_usage`（经 usage-pg 进 Core `legacy:*`）；结果被 `assisthub-api` 的 `/v1/secretary/brief` 读取；Core 健康行 `shadow-workers` | RUNTIME BOUNDARY | 生效代码 `0a95405a` 不在仓库；`/v1/secretary/brief` 实际调用方；预算 env 值 |
| `assisthub-shadow-discovery.timer` | 每分钟，`b32b23d5`，`INTELLIGENCE_SHADOW_ENABLED=false`，无模型调用 | 只给 worker 入队；健康行 `shadow-discovery` | COMPAT | 队列量 |
| `assisthub-strategy-discovery.timer` | 每日 08:00，`59b4a96b` | 读 worker 结果、写 `astra:daily` 队列；健康行 | COMPAT | — |
| intelligence-production release 树 | `c768b34d`/`4f2c3112` 是现行 `assisthub-api` 入口 | 不能随影子链一起退役 | RUNTIME BOUNDARY | 主机上 release 目录是否齐全 |
| intelligence-v2 `72ee25fc` | 无 unit/cron/代码引用 | — | DEAD（运行层面，未经进程级观测证实） | 进程级使用 |
| 旧 08:00 早报 `assisthub-lark-brief` | timer disabled，unit 保留 | `deploy/hermes/cron/README.md` 明写为 07:45 Hermes cron 的回滚路径；与现行状态卡共用模块与 state 文件 | COMPAT（回滚） | 9/30 后是否手动发送 |
| `vps/` 快照（4.2 MB） | 无运行/恢复依赖 | 唯一保存 `b32b23d5`/`59b4a96b`/`c768b34d` 源码的仓库副本；`0a95405a`/`4f2c3112` 缺失 | COMPAT（来源证据） | — |

退役前置：停用影子链须同时处理三条 Core 健康行（否则转红）并确认 `/v1/secretary/brief` 无调用方；intelligence-production 树因 API 仍在用而不在范围内；`vps/` 若移出 main 须先有可达 archive tag。

每包只追加：`包ID / commit / 真实检查与结果 / 实现状态 / 生产状态 / 未覆盖或待决 / 回滚`。原始邮件、密钥、会话、私有配置及完整实验输入不进Git。不另生成重复证据JSON、全仓hash清单或第二套总控文档。

文档发布单独核验三文件、索引、相对链接、包名与权限一致性，并读取实际PR/merge状态。产品测试在实施时另跑；文档检查通过不能标C1或C7完成。
