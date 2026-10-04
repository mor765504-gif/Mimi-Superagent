# 秘秘能力扩张：交付记录

本计划唯一的进度与交付记录。F0 manifest、各波派工摘要、逐 scope 状态都写在这里，不另建台账。私有运行日志、worker 原始输出和任何课程或个人资料不进 Git。

## 1. F0 基线（2026-10-03）

| 项 | 值 |
|---|---|
| 集成基线 | `origin/main` = `6ed124d8`（PR #152 合并）。核对时之后没有新提交，没有 reset |
| 指导 | 组合指导 PR #152（`5b45187a` / 合并 `6ed124d8`）；Moodle 指导 PR #150（`3d41aa00`） |
| 保留 | #143 Lark UI（离线 CODE_VERIFIED）、#149 回拨重新排队、#150 全部 Moodle 边界 |
| 活动 PR | #144（Lark 卡片 loader 热修，是否已被 #143 覆盖仍待核，不自动合并或关闭）、#99、#91，均与本工程写集不相交 |
| Hermes 固定版本 | 上游 `c07501ec`（`deploy/hermes/delegation/README.md:3`，UI patch 常量同值）；本机工程参考源码 `~/.hermes/hermes-agent` 的 HEAD 与之相同，提供 `register_tool`、`register_context_engine`、`register_memory_provider`（`hermes_cli/plugins.py:456/698/735`）。生产实际版本没有观测，不据此声称 |
| F0 契约 | `adapters/capability_contracts/`，`capability/v1`，提交 `0f1a9532`，16 项 unittest 通过（C0 复跑） |

## 2. 工程角色能力（AUTH-0）

| 角色 | 实际调用 | 状态 |
|---|---|---|
| C0 总控 | Claude Code 中的 Claude Opus 5.5（`claude-opus-5-5`） | 可用 |
| C1-A/B/C | 同一 Opus 配置；仅在需要设计、审查或归因时开会话。F0 与第一波由 C0 兼任 | 按需 |
| Sol High 施工 | `codex exec -m gpt-6.1-sol -c model_reasoning_effort="high" -c features.multi_agent=false`，codex-cli 0.160.0，provider openai | 2026-10-03 探测 OK |
| Luna High 监工、验收 | `codex exec -m gpt-6-luna -c model_reasoning_effort="high" -c features.multi_agent=false -s read-only` | 2026-10-03 探测 OK |
| 确定性 watcher | 本机私有脚本，60 秒采样进程、日志增量和越界路径；不调用模型 | 运行中 |

worker 的 codex 沙箱里 `.git` 只读，由 C0 审 diff 后按路径提交。所有后台调用都关闭 stdin。

没有登录的模型角色一律返回 unavailable，不回退到别的模型或付费渠道（`resolve_role`，契约测试覆盖）。

## 3. 预算

- 工程模型：走现有订阅登录，每包一个 codex 会话，记录实际 `tokens used`，不折算为 API 价格。
- 付费 API（百炼、Exa/Perplexity、WorkBuddy）：**未授权，金额为 0**。所有包只用 fake 或 fixture。
- 生产、外发、记忆迁移：未授权。

## 4. Owner manifest（按 F0 盘点固定）

**I0 独占（C0 指派的集成 worker）**
- Core 的以下文件：`contracts.py`、`store.py`（含 MIGRATIONS 与 `put_blob`）、`server.py`、`core_protocol.py`、`service_host.py`、`tools/registry.py`、`tools/mcp_server.py`、`tools/__init__.py`、`context.py`、`jobs.py`、`usage/`，以及新的 `schema_v17+.sql`。
- 跨线接线点：`adapters/intelligence/usage.py`（UsageSink）、`adapters/p34_host/research.py` 与 `assisthub_p34_host.py`（搜索注入），以及 `deploy/hermes/*/config.sample.yaml`、`deploy/systemd/*.example`、`attendance/moodle/Dockerfile` 与 `deploy.sh` 的复制清单。
- 迁移编号：当前源码 schema 是 16，没有 `migrations_pending` 机制。各包只交 pending SQL 片段，最终编号由 I0 分配。

**包内独占**：各包写集见第 5 节派工摘要和 IMPLEMENTATION §1；`attendance/moodle/lean_spool.mjs` 继续是 `adapters/spool-node/spool.mjs` 的构建副本，由改源的包同步。

**交接点**
- watcher/capture：GC 改完后交给 G5。
- `adapters/multimodal/providers/`：只能由 M2 创建，M3/M4 消费。
- `school_ingress` 委派段：归 R1；同文件其他段落不改。
- `research_export/mcp_server.py` 的新工具暴露：由 I0 做。

## 5. 派工摘要

| 波 | 包 | 分支 | 基线 | 状态 |
|---|---|---|---|---|
| F0 | 盘点（只读） | — | 6ed124d8 | 完成，报告留私有目录，结论见第 4、6 节 |
| F0 | capability_contracts | `mx/f0-capability-contracts` | 6ed124d8 | 已集成 `0f1a9532` |
| W1 | G0 Moodle v1 契约 | `mx/w1-g0` | 0f1a9532 | 已集成 `626d89d4`；Node 120 / Python 120 OK |
| W1 | GD 部署测试隔离 | `mx/w1-gd` | 0f1a9532 | 已集成 `e716f71a`；18 OK（fake ssh） |
| W1 | S1 搜索 provider/service | `mx/w1-s1` | 0f1a9532 | 已集成 `80823608`；28 OK |
| W1 | M1 intake/文档 | `mx/w1-m1` | 0f1a9532 | 已集成 `dd5b4b8f`；32 OK（PDF 解析器未注入时如实返回 unavailable） |
| W1 | R3 时间/时区 | `mx/w1-r3` | 0f1a9532 | 已集成；33 OK；日历字段形状待 RW-R3-shape 修复（D003） |
| W1 | D1 任务绑定 ZIP | `mx/w1-d1` | 0f1a9532 | 已集成；27 OK（含旧工具 4 项）；原件流式复制留修复波 |
| I0 | parse5 8.0.1 锁定 | 控制分支 | — | `15f8dcea`（MIT；依赖 entities BSD-2-Clause） |
| W2 | G1 G2 G3 GC S2 M2 | `mx/w2-*` | 8253ccef | 已集成（G1 189、G2 35、G3 44、GC 48 node 测试；S2 80、M2 81 unittest） |
| W2 | I0-A（原件 adopt、context v17、Moodle envelope 修复） | `mx/w2-i0a` | 8253ccef | 已集成；Core 641 项，仅 9 个已知 pypdf 环境错误 |
| W3 | S3 D2 W0 M3 R1 R2 G4 | `mx/w3-*` | a3b04b66+ | 已集成（S3 31、D2 feishu 106、W0 41、M3 118、R1 24、R2 27、G4 adapter 162） |
| W4 | M4 G5 G1b I0-B I0-C | `mx/w4-*` | — | 已集成（M4 144；G5 后 attendance node 483；I0-B 后 Core 680 项仅 9 环境错误） |
| W5 | I0-D 能力 MCP 暴露面（默认关闭）+ I0-D2 preflight | `mx/w5-i0-d` | — | 已集成 |
| 修复 | RW-R3-shape、RW-ATT（#149 复活缺陷）、RW-G1、RW-G2/G2b/G2c、RW-M2、RW-D1、RW-G3 | `mx/rw-*` | — | 已集成；均由 live 实测或临时 PG 实测触发 |
| 修复 | RW-G3b/c/d、RW-G1c/d/e（live 取回路径）、RW-INT（RC1 组合检查）、RW-S3（V2 断言缺口） | `mx/rw-*` | — | 已集成 |

W1 集成头 `8253ccef` 合并检查：Python 274 项与 Node 120 项全部 OK，0 skip（C0 本机执行，2026-10-03）。

**基线 DB 证据**：在私有临时 PostgreSQL（pgserver 内嵌，仅本机 socket）上执行 `attendance/extractor` 全部测试：63 项全部 OK，0 skip，包括 #149 `test_past_week_skip_is_requeued_when_the_calendar_moves_back`（基线 `6ed124d8` 的 extractor 代码）。旧的“62/63、DB skipped”缺口已有当前证据替代；GC 改动后在同一环境复跑。

## 5.1 Live 实测发现（AUTH-1 只读，用户本人 Monash 会话，2026-10-03）

只记录结构与计数，没有课程内容进入 Git。

- 会话：Okta 在无界面重开持久 profile 时不会静默续上会话；登录时导出的 MoodleSession 经普通 HTTP 有效；只带 MoodleSession 就足够。G1 bootstrap 改为在交互登录的 context 中执行（RW-G1）。
- 身份：`<body>` 与 `M.cfg` 都没有 userid；页面上唯一的 `data-userid` 与 profile 链接取值一致（RW-G1）。`core_webservice_get_site_info`、`mod_assign_get_assignments` 都返回 servicenotavailable。
- 目录：`my/courses.php` 不含课程链接（由 JS 加载）；`core_course_get_enrolled_courses_by_timeline_classification` 与 `core_courseformat_get_state` 可用，共 9 门课、1276 个对象。`get_state` 中有对学生可见、但所属 section 不在列表里的 cm；`modname` 是本地化显示名，`module` 才是组件短名（RW-G2/G2b/G2c）。
- MGM3782 A2 解析为两个组件：assign「Assessment 2 (A2) (Weightage 30%)」与 lti「A2 Peer evaluation」（后者为外部转交）。
- 作业页：rubric 用 `gradingform_rubric_ranges`（5 个 criterion），位于 `submissionstatustable` 内；页面没有可靠的实例 ID（D009：接受 course_module 身份并显式标注 unresolved）。

## 5.2 百炼 canary（AUTH-2 范围：用户已有 key，cn-beijing，默认 workspace，只用合成素材，免费额度）

- 直接调用：`qwen3-asr-flash` 同步转写逐字正确（音频 140 token，计 5 s）；`qwen3-vl-flash` 看图回答正确（图像 80 token）。
- 经 M2 `BailianClient`（集成头 dc9d994f）：ASR 正确；预算预留 1 次、读凭据 1 次，输出中不含 key；allowlist 之外的模型在读凭据和发送之前就被拒绝。
- 未做：私人材料外送、filetrans 异步、VL 经 M3 的完整路径、Omni、账单核对。

## 6. F0 发现的、影响后续设计的差异

1. Core 工具 envelope 只有 `ok/empty/unknown/unavailable` 四种状态，契约投影 partial→unknown，不夸大。
2. 私有 blob 只能经 `resources/adopt_artifact` 进入：仅收 PDF/EPUB，inline 上限 5 MiB，达不到 Moodle 原件 100 MiB/文件的要求。**I0 需要新增受控原件 adopt 操作**，带 MIME 白名单、流式写入和大小上限，作为 G4/D1 真实接线的前置。
3. context 是全局 subject 摘要，没有 owner/scope 字段。R2 的 owner/scope 隔离需要 I0 做 schema v17 扩展，不能直接复用现状。
4. 现有插件里没有 memory provider 注册实例。R2 必须对照 `c07501ec` 源码的 `register_memory_provider` 实际接口，再在新 HOME 做隔离测试。
5. school 的“强制委派”是关键词正则注入一段自然语言指令（`school_ingress/__init__.py:212-236`），不是代码直接委派。R1 只替换这一段。
6. 搜索有三个互不相通的接缝：`WebAdapter`、`p34_host.combined_tools(search_public)`、Hermes `openrouter_web` provider；默认 factory 没有注入 web_search。S1 先做 provider 层，桥接由 I0 接。
7. 周次有两套来源：collector 按日期除以七推周次（`attendance_helpers.mjs:41`），extractor 查 `teaching_weeks` 表。GC 负责统一。
8. Lark 按钮过期现在返回 `rejected`，没有独立的 expired 状态；新 UI 只绑定 default profile。D2 处理。
9. 现有缺陷：`get_moodle_assignments` 在显式请求的 ID 全部找不到时返回 empty 同时带 gaps，违反 envelope 校验，server 最终转成 unavailable（`moodle_assignments.py:56-59`）。归 G4/I0 修复波。
10. Docker COPY 和 `deploy.sh` 的逐文件复制清单都还不包含 gateway/calendar 新文件，由 I0 在 G6 前补上。

## 7. 授权门现状

| 门 | 状态 | 阻塞的节点 |
|---|---|---|
| AUTH-0 工程模型 | 已核实 | — |
| AUTH-1 Moodle Okta/MFA | 用户 10-03 提前在本机专用 Chrome profile 完成登录（profile 私有、不进 Git）；首次会话未跨浏览器重启保留，已请用户勾选 Okta 保持登录后重登 | G1 live、V7（A6/A8） |
| AUTH-2 百炼 | 用户指向已有 key（本机钥匙串 `dashscope-api-key`，华北 2 北京，新人免费额度）；计划仅在 M2 fake 通过后用合成/公开素材做最小 canary，预算只限免费额度；私人材料外送未授权 | M2/M3/M4 live、V8 |
| AUTH-3 新搜索 key | 未请求，按需 | S1 直连 live |
| AUTH-4 WorkBuddy | 应用资料待准备 | W0 live、VW |
| AUTH-5 记忆迁移、Lark 测试外发 | 未请求 | R2 迁移、V10 |
| AUTH-6 部署 | 未请求，本轮不部署 | DEPLOYED |


## 8. 最终交付（RC3 = `a420699d`，2026-10-03）

### 8.1 逐 scope 状态

| Scope | 状态 | 依据 |
|---|---|---|
| F0 契约 / Moodle G0–G5 / GC / GD / G1b | CODE_VERIFIED | V0、V1 PASS；考勤与 Moodle node 测试 595 项、extractor 76 项（临时 PG，0 skip）、Core 680 项（仅 9 个 pypdf 环境错误） |
| Moodle 真实只读（MGM3782 A2 的 assign 组件） | **LIVE_READ_VERIFIED** | V7：RC1 上做 3 轮 HTTP 取回与浏览器对照，6 项比对全部一致；RC1 到 RC3 gateway 代码零差异，证据可复用 |
| Moodle「完整作业包」门 | **通过（按用户 2026-10-04 决定）** | 用户确认外部 LTI「A2 Peer evaluation」不算 A2 原始要求，只给入口链接；assign 组件（PDF + 5×5 rubric）已 LIVE_READ_VERIFIED |
| 搜索 S1/S2、官方来源 S3 | CODE_VERIFIED；**V2 FAIL（BLOCKED）** | 134 项全过；九地区名单在指导中没有给出，目录无法填写，需用户提供 |
| 多模态 M1–M4 | CODE_VERIFIED；M2 同步 ASR 为 PROVIDER_VERIFIED（范围限定） | V3 PASS；百炼 canary 范围：cn-beijing、默认 workspace、合成素材、免费额度 |
| R1 委派 / R2 记忆 / R3 时间 | CODE_VERIFIED | V4 PASS；R2 未启用，未迁移任何记忆 |
| D1 导出 / D2 卡片 | CODE_VERIFIED；A2 包本地 **DELIVERY_VERIFIED** | V6 PASS；V9 本地任务 ZIP 共 9 个文件，sha 全部一致，原件 PDF 字节不变 |
| W0 WorkBuddy | CODE_VERIFIED（仅 fake） | 应用审核与 OAuth（AUTH-4）未进行 |
| Core I0-A/B/C/D | CODE_VERIFIED | V5 PASS；schema v18 只能前滚 |
| Lark 真实交付 / DEVICE / DEPLOYED | 未进行 | AUTH-5、AUTH-6 未授权；publisher 目前只支持 PDF/EPUB ≤5 MiB，不支持 ZIP |

### 8.2 首个真实验收句：「把 MGM3782 A2 的全部原始要求、附件和 rubric 给我」逐件覆盖

| 项 | 状态 | 说明 |
|---|---|---|
| 课程/学期身份 | fetched | 9 门在读（timeline inprogress）课程中唯一匹配 3782 的一门；具体学期字段本轮未单独核对 |
| A2 组件识别 | fetched | assign「Assessment 2 (A2) (Weightage 30%)」+ lti「A2 Peer evaluation」，没有被猜成单一对象 |
| 作业正文 | fetched | 网页快照（web_snapshot）加文本提取 |
| 开放、截止日期 | fetched | 保留原文 |
| 教师附件 | fetched | 《2026 Assessment 2 MGM3782 FIXED v6.pdf》410,506 B，sha256 `4871319345e2f203fb5100f805e321a3e6890d4029f244162758985325ccdcf0`，与绕过 gateway 的独立下载字节一致 |
| rubric | fetched | gradingform_rubric_ranges，5 个维度 × 5 档，各维度最高分合计 100；25 档说明全部取到 |
| 课程目录核对 | fetched | |
| 明确关联的公告/修改通知 | explicitly_absent | 已检查，没有找到明确关联 A2 的通知 |
| 装饰图标 | 不计入 | theme/image.php 文件类型图标 |
| A2 Peer evaluation（lti） | external_handoff | 外部工具，内容不在 Moodle 上 |
| 实例 ID | 信息性标注 | Monash 没有可靠来源；使用 course_module 身份（D009） |

原件与派生物只保存在本机私有目录，没有进入 Git。

### 8.3 费用与验证范围

- 付费 API：百炼实际发出 3 次请求（直接调用 ASR 1 次、VL 1 次；经 M2 客户端 ASR 1 次；反例在发送前被拒绝），走新人免费额度；控制台账单未核对，记为未核实。其余 provider 零调用。
- 工程模型：Sol 6.1 High 47 次 codex 会话，约 532 万 token；Luna High 验收 7+2 次会话；全部走订阅登录，不折算 API 价格。

### 8.4 未通过或未开启的门（需要用户决定）

1. ~~「A2 Peer evaluation」（LTI）是否算 A2 原始要求的一部分~~ 已决定（2026-10-04）：不算。原问题：如果算，完整包门保持未通过，需要另做 LTI 来源的接入；如果不算，assign 组件已满足完整性要求。
2. 九地区的具体名单（S3、V2）。
3. AUTH-2 扩展：私人材料外送、预算、filetrans 异步、VL 经 M3 的路径、Omni。
4. AUTH-3 新的搜索 key；AUTH-4 WorkBuddy 应用审核（申请草稿已在私有目录备好）。
5. AUTH-5：记忆迁移、Lark 测试群外发（还需先扩展 publisher 支持 ZIP）；AUTH-6 部署。

### 8.5 回滚

所有新能力在配置样例中默认关闭；school 的变化只有启用 mimi_capabilities 和 `fallback_providers: []`，回滚时还原该样例即可。考勤采集可以用 `MOODLE_TRANSPORT=browser`、`ATTENDANCE_CALENDAR_SOURCE=legacy` 回到旧路径。Core 的 schema v17/v18 只能前滚：回滚代码时必须保留 v18 兼容，不能降级 schema_meta。生产环境没有部署，所以没有生产回滚动作。

## 9. 部署记录（AUTH-6，用户 2026-10-03 批准第 0–3 步）

| 步 | 结果 | 生产读回（2026-10-03 23:2x +08） |
|---|---|---|
| 0 合入 main | 完成 | #154、#159（九地区）、#160/#163/#164（部署脚本）、#162（Core 启动容错） |
| 1 Lean Core | **DEPLOYED**（第 4 次尝试） | `/opt/assisthub-lean/current` → `releases/900fd55e345e-mimi-expansion`，schema 18；`get_moodle_assignments`、`get_attendance` 均 ok；新 Moodle 工具不经 Core MCP 暴露 |
| 2 school | **DEPLOYED**（第 2 次尝试） | school 插件目录含 `mimi_capabilities`，`plugins.enabled` 已包含它，`delegation.fallback_providers: []`；preflight 回归门槛无新增失败 |
| 3 考勤 / Moodle 容器 | **DEPLOYED** | `/opt/assisthub/attendance/current` → `releases/86f167cd78b2-mimi-expansion`；容器 healthy；`MOODLE_TRANSPORT` 未设置（仍走浏览器）；周次读 teaching_weeks；attendance-watcher、moodle-full-sync、两个 spool 均 green |

### 事故与修复（第 1 步）
- 第 1–3 次尝试都在切换后失败并回滚。直接原因：部署脚本里的 `umask 077` 让新 release 只有 root 可读（RW-DEP 已修，并加了停服前以服务用户身份做的可读、可导入预检）。
- 回滚期间 Core 两次无法启动（约 22:17–22:22、22:23–22:25 +08）：`/home/hermes/.hermes/config.yaml` 上授予 assisthub-core 读权限的 ACL 会在 Hermes 定期重写配置时丢失；旧版 Core 启动时的 school 技能可见性核对因此失败并以 78 退出。处理：手工补回 ACL 恢复服务；#162 让单个技能核对失败不再中止 Core 启动（环境问题记 degraded，撤权仍是强制的）。
- 期间另一条 Lark UI 修复线（Codex，#161）也在操作生产，重启过 Hermes 网关。
- 数据：回滚恢复的是停写后的最终快照，期间事件经 spool 重放，没有观察到丢失。

### 部署后仍未关闭的项
- `school-visibility:default:hisho-meeting-materials` 为 yellow（degraded）：Hermes 会持续重写 config.yaml 并冲掉 ACL，Core 无法核实该技能的可见性。需要一个不依赖 ACL 的根治方案（例如 Hermes 保存配置时保留 ACL，或给 Core 提供一份专用的只读技能目录声明）。
- 部署前就已存在的失败 unit `run-u211419.service`，与本次无关。
- 未部署：Lark 证据卡片（需要 U5 设备验收）；Moodle 原件包工具接入日常秘秘（需要在 VPS 上建立 Moodle 会话）；百炼 key（需要用户放入 `/etc/assisthub-providers/bailian.env`）。

### 回滚
- Core：把 `current` 切回 `releases/159d4592afb1-mail-openrouter-si-nothing-fare-order`，并恢复 `/root/runcaihub-backups/mimi-expansion-core-*` 中的 schema-16 快照（会丢失快照之后的写入；schema 只能前滚）。
- school：恢复 `/root/runcaihub-backups/mimi-expansion-school-*` 中的 config.yaml 和 plugins，然后重启。
- 考勤：恢复旧 release、moodle 目录和 `moodle-rollback:*` 镜像标签；或者只设 `ATTENDANCE_CALENDAR_SOURCE=legacy`。

## 10. ACL 监听器部署（用户 2026-10-04 批准）

- 起因见 §9：Hermes 重写 `config.yaml` 时会丢掉 `user:assisthub-core:r` ACL。
- #166 的监听单元原本从 `/opt/assisthub-lean/current` 执行脚本；线上 Core 版本里没有这个脚本，而且 Core 回滚会切换 `current`。因此脚本改装到 `/usr/local/libexec/assisthub/`，与 Core 版本无关。
- 部署脚本 `deploy/gha/hermes-config-acl.sh`：只安装 `hermes-config-acl.{path,service}` 和脚本，执行 `enable --now` 并手动触发一次。不重启 Hermes、Core 或其他服务，不改 config.yaml 的内容、属主或权限。任一步失败都会自动撤回。
- 回滚：`systemctl disable --now hermes-config-acl.path`，然后删除这三个文件并 `daemon-reload`。
- 部署结果（2026-10-04）：
  - 第 1 次（#175，01:49 +08）：部署检查全部 yes，但 `.path` 同时设了 `PathExists=`，这是只要文件存在就触发的条件。服务在 1 秒内空跑 5 次后触发 `start-limit-hit`，路径单元随之进入 failed。这期间 ACL 一直在，Core 可读，school-visibility healthy。根因是 C0 的工单写错了（D017）。
  - 第 2 次（#177，02:03 +08）：只保留 `PathChanged=`；部署前先 `reset-failed`，并等待 12 秒后再复查。6 项检查全部 yes。journal 显示启用后只触发一次，没有循环。状态镜像（02:04）里除原有的 `run-u211419` 外没有 failed unit，school-visibility healthy。
  - 状态：DEPLOYED。「Hermes 真实重写 config.yaml 后 ACL 被自动补回」还没有在线上观察到，要等下一次自然重写，再看状态镜像里 school-visibility 是否仍为 healthy。

## 11. Wiring deployment (user-approved 2026-10-04, D018–D021)

User authorization: Bailian (cn-beijing) may process course materials, images and screenshots the user sends, and recordings; budget is free quota only (AUTH-2). The user put the key in `/etc/assisthub-providers/bailian.env` themselves.

| Step | Result | Production readback |
|---|---|---|
| Code | Merged | #186 (multimodal host/budget), #187 (config key registration hotfix), #188 (Moodle gateway runtime/session export), #189 (Core visibility, school ingress, session export without false alerts), #190 (verify gate), #191 (retarget to the isolated school) |
| 1 Moodle session export | **DEPLOYED** | `mimi-moodle-session.timer` active; `/var/lib/assisthub-core/moodle-auth/session.json` assisthub-core 0600, refreshed after each sync; collector healthy; the Monash login survived the container recreation |
| — Host Node | Installed (D020) | `/usr/local/bin/node` v22.18.0, copied from the collector container; rollback is deleting that file |
| 2 Core | **DEPLOYED** (2nd attempt) | `releases/3529b0a85411-wire-moodle`, schema 18; live `search_moodle` returned status=unknown (catalog-level partial coverage) count=119; the 1st attempt rolled back because the gate required status=ok (#190 fixed the gate) |
| 3 Bailian wiring (isolated 读博秘秘) | **DEPLOYED**, outbound **off** | `assisthub-school.service` restarted only (about 19 s); bailian.env/multimodal-host.json root:assisthub-school 0640; the main 秘秘's hermes user cannot read the key; `free_quota_guard_unverified` |
| 4 school ingress / toolsets | **DEPLOYED** | school_ingress registers media; when registration is unavailable it falls back to the existing path and never drops a message |

Live acceptance:
- **Main 秘秘** (`hermes-gateway-7944f2ae`, user hermes): its Core MCP has no include filter, so it already sees the 5 Moodle tools. Calling `search_moodle("MGM3782 Assessment 2")` as hermes returned 4 results, one of which is the A2 course_module. LIVE_READ_VERIFIED (search). Bundle and export were not run in this round.
- **读博秘秘** (isolated `assisthub-school.service`): Moodle not wired. It cannot reach core.sock by design; that needs broker forwarding, as a separate ticket.
- Bailian: config/tools/host binding verified; no real request made. Outbound stays off until the free-quota guard is confirmed (the user cannot currently log in to the Alibaba Cloud console to turn on "stop when free quota is used up").

Still open:
- Bailian outbound switch (the user must accept a worst case of about ¥3/month, or confirm the console setting). Long audio over 60 s needs filetrans. Scanned PDF OCR not wired.
- Multimodal usage is not yet linked to the Core ledger.
- Original-file ZIP cannot be delivered through Lark (the publisher does not support ZIP).
- 读博秘秘 Moodle broker forwarding.
- Lark evidence cards and U5.

Rollback:
- Core: switch `current` back to `releases/900fd55e345e-mimi-expansion`, restore runtime.json and remove the `moodle-gateway` drop-in (backups in `/root/runcaihub-backups/mimi-wire-moodle-core-*`).
- Session: `systemctl disable --now mimi-moodle-session.timer` and restore the previous attendance release.
- school: restore config.yaml/plugins/bailian.env from `/root/runcaihub-backups/mimi-wire-{multimodal,school-mcp}-*`, then restart `assisthub-school.service`.
- 2026-10-04 update (D022): the user accepted "worst case about ¥3/month" (local cap of 200 requests and 3 hours of audio per month). `free_quota_only_confirmed=true` is written to the root-managed `multimodal-host.json`, and **Bailian outbound for 读博秘秘 is now on**. After the restart, readback shows outbound_active=yes and host_context=ok; no real request has been made yet. Rollback: set that field back to false, or restore `/root/runcaihub-backups/attest-multimodal-*`, then restart `assisthub-school.service`.

## 12. Round 3: school Moodle, long audio, Lark cards (user-approved 2026-10-04, D023–D025)

| Item | Status | Evidence |
|---|---|---|
| School Moodle (4 P0 tools via the signed broker) | **DEPLOYED / LIVE_READ_VERIFIED** | #194; Core `releases/6c1cbed41f18-school-moodle`; deploy verify through the real broker path `search_moodle` status=unknown count=119; export (P1) not open to school; school still cannot reach core.sock |
| Long audio (DashScope temporary upload + qwen3-asr-flash-filetrans) | **DEPLOYED / PROVIDER_VERIFIED** | #196; C0 live canary (synthetic macOS TTS, 218 s): upload → submit → SUCCEEDED → product fetch_result (http→https only for the exact Beijing result host) → accurate transcript, usage.seconds=218; school multimodal runs `/opt/assisthub-school/releases/f3032155c979-wire-filetrans`, allowlist includes filetrans. 4 canary submissions in total (about 14.5 minutes of audio quota) |
| Moodle original-file publisher | **DEPLOYED**, live send not yet triggered | #198; Core `releases/d863b431b60a-wire-moodle-publisher`; drop-in `70-moodle-publisher.conf` (EnvironmentFile=lark.env, credentials not copied); recipient = main 秘秘's private chat (checked against the lark.env status chat); verify `publisher=configured`, no send |
| Lark evidence cards | **DEPLOYED / desktop DEVICE_VERIFIED** | #195/#197/#199; both gateways restarted in turn; U5 sender #200/#201 sent 5 synthetic samples to 「秘秘 UI 验收」, all with readback: evidence_ok ff5952, evidence_unknown e83fe4, evidence_partial 8bdaef, evidence_large f9af4e, original_file d7bed9; **user desktop acceptance passed** (2026-10-04). Mobile still deferred at the user's request |

Fixes during the round (all caught at preflight or verify; production unaffected): `test_wire_i0` regression from the broker preflight (blocked by the strict merge gate); filetrans result URL is http (canary found it, #196 fixed it); the publisher recipient pointed at the school chat (fixed to the main chat); lark-cards archive check was too strict (#197); Hermes installation root resolved wrongly (#199); U5 group check used chat_type (#201).

Still open: the large-table "full document" link is not wired (the card says it is pending); originals >5 MiB are not covered; scanned PDF OCR; no background auto-polling for long audio (results are fetched with resume); `deployment.patch_runtime` would reset delivery_binding to the school chat on the next `mimi-wire-moodle-core` run (rerun the publisher script after that); mobile U5.

Rollback: Core switch `current` back to the previous release, delete `70-moodle-publisher.conf` + restore runtime.json (backups in `/root/runcaihub-backups/mimi-wire-*`); Hermes cards restore the shared patched files from `/root/runcaihub-backups/mimi-wire-lark-cards-*` and restart both gateways; filetrans restore the bailian.env backup and restart assisthub-school.

## 13. Round 4: wrap up the remaining 5 items (user-approved 2026-10-04 "帮我全部完成", D026)

| Item | Status | Evidence |
|---|---|---|
| Large-table full document | **DEPLOYED / desktop DEVICE_VERIFIED** (user confirmed 2026-10-04, D027) | #203; the full table goes as a BOM CSV file to the same chat, and the card footer shows file name, row count, and delivery status; new U5 sample `evidence_large` 9b3cfe delivered with readback (CSV plus card) |
| Originals over 5 MiB | **DEPLOYED** (no live send yet) | #204; Core `releases/<b6c408ba2992>-wire-moodle-publisher`; packages above 29,000,000 bytes are split into numbered ZIPs by file; a single file over the limit → external_handoff plus a Moodle link; each part has its own receipt; export acceptance stays `accepted` |
| Deploys no longer reset the recipient | **DEPLOYED** | #204; `patch_runtime` keeps the existing delivery_binding, and `mimi-wire-moodle-core` checks before and after deploy that it is unchanged |
| Scanned PDF OCR | **DEPLOYED / PROVIDER_VERIFIED** | #205/#207; pypdfium2 rasterization + qwen3-vl-flash (3 pages per request, up to 30 pages per call); live run on a synthetic 2-page image PDF: status ok, page-2 text recognized |
| Long audio returns a result directly | **DEPLOYED / PROVIDER_VERIFIED** | #205; waits up to 600 s inside the call, school multimodal MCP timeout 660 s; live run on synthetic m4a (218 s): ffmpeg conversion → filetrans → status ok, full text returned |
| m4a/video audio | **DEPLOYED** | ffmpeg 6.1.1 (official Ubuntu repo, D026) installed; selftest as the school user passed |

Production defects found by the live checks this round (both fixed and redeployed):
- #206: the school_ingress blob_ref `school-media:<hex>` contained `:` and was rejected by intake as `unsafe_blob_ref`. **From D022 (Bailian outbound enabled) until #206 was deployed, images and audio users sent to 读博秘秘 would fail on the tool path.** Changed to `blob:school-media/<hex>`, with a regression test.
- #207: in production pypdfium2 5.13, PdfPage/PdfTextPage are not context managers, so every page rasterization failed; they are now closed explicitly, and the test fakes were updated to match 5.x.

Bailian usage this round: OCR 1 request; audio 1 × 218 s.

## 14. First acceptance sentence end to end: A2 originals delivered to the user (user-approved 2026-10-04, D028–D029)

"把MGM3782 A2的全部原始要求、附件和rubric给我。" Fetched through the main 秘秘's Core MCP path and sent to the user's private chat with the main 秘秘: **DELIVERY_VERIFIED**.

- `get_moodle_assignment_bundle(course_module cmid 5734372, freshness=current)` → status ok, complete, no gaps; contains the rubric; the PDF sha256 matches the independent download from V7.
- `export_moodle_materials` → delivered 1/1, readback confirmed; ZIP 334,487 B (sha256 `4e4826e0b6f9…`).
- ZIP contents: `originals/1-2026 Assessment 2 MGM3782 FIXED v6.pdf` 410,506 B, sha256 `4871319345e2f203…` (byte-identical to the Moodle original); `derived/bundle.json` (assignment requirements plus the 5×5 rubric); `manifest.json`.
- The external LTI "A2 Peer evaluation" is not part of the original requirements, per the user's decision (D015).

Three production defects this live path exposed (all fixed and deployed):
- #210: the assignment bundle did not accept Monash cmid (course_module) refs, and "cannot resolve" was mislabeled as needs_authorization.
- #211: the Core MCP client timed out after 10 s, so live bundle/export always returned core_unreachable; Moodle tools now get 240 s.
- #212: originals whose filenames contain spaces failed staging adoption; storage names are now sanitized while the original names are kept.
