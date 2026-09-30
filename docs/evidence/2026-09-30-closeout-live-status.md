# 2026-09-30 closeout：真实验收进行中

**总体状态：IN PROGRESS / UNACCEPTED；不得标记 DONE，尚未冻结。** 本记录由验收记录执行器整理；只写此文件，不执行 Git、生产写入、Lark 操作或模型调用，不递归委派，不代替修复 worker。主控后续补入真实通过证据并负责最终提交上传。本文件当前不是最终验收通过或上传完成声明。

## 当前摘要（2026-10-01 01:46 +08）

生产 `bcfba413bb4b-closeout`，Core/main/school active、六通道 connected。DGP 与 P3 已完成各自授权真实路径；P4 已完成实际发送、同消息内容回执和原生 PDF 打开。学习技术提交已成功，但实质观点/摘录一致性尚未通过，候选、三场景及发布消费仍待完成。完整冒烟最新仍为48 PASS / 1 FAIL / 0 SKIP，失败为历史模型尝试的费用覆盖缺口，不能补零。下列初始矩阵是历史快照，后续逐时追加结果覆盖当前结论；所有原测试基线保留。

## 初始记录的证据边界与准确基线

- 主控本轮提供：PR #112 已合并 `8e2dd2e`，PR #113 已合并 `126d51c`，PR #114 已合并 `a50af3a`。本执行器未调用 Git 或独立查询合并状态。
- canonical profile 与 stop-v3 patch 的 **tested baseline 为 `4ba878f`**，**integration baseline 为 `e21f2d2`**。生产源码副本在原生解释器下为 **39 PASS / 1 SKIP**；已授权的四页 PDF 单独补跑 PASS，故该明确范围的 40 项均已有通过结果。独立 review 无 blocker。以上由主控提供，本执行器没有重跑测试；不等同于全部产品路径通过。
- **deployed release 为 `e21f2d2b5c77-closeout`**。本执行器只读核对 `/opt/assisthub-lean/current` 实际指向 `/opt/assisthub-lean/releases/e21f2d2b5c77-closeout`。后续修复若改变源码或部署，必须另列对应 tested/deployed 基线，不覆盖此次测试基线。
- 当前 Core **schema 16**；主控提供唯一 writer 已确立。本执行器以 SQLite `mode=ro`、`query_only=ON` 实查 `schema_meta.schema_version=16`，Core service 为 active。本次窄检查没有独立证明唯一 writer 的进程/锁归属：按模块名匹配进程的方法未命中，不能据此声称 Core 无进程或唯一 writer 实查通过。
- handover 顶部中的 `c761680...`、PR #113 尚未部署、早期 PDF 下载失败等属于较早快照；本记录采用本轮主控提供的较新状态。生产状态与合并状态分别记录。

## 初始验收矩阵（历史快照）

| 项目 | 当前结果 | 已有证据与边界 | remaining gate |
|---|---|---|---|
| 集成、部署与 Core schema | DEPLOYED；schema 窄核对 PASS | `current=e21f2d2b5c77-closeout`；schema 16；Core active；唯一 writer 按主控事实记录 | 保持当前唯一 writer；功能验收仍见下列项目，部署不代替验收 |
| canonical profile / stop-v3 patch | 限定测试范围 PASS | tested `4ba878f`；integration `e21f2d2`；39 PASS / 1 SKIP，加授权四页 PDF 补跑 PASS，共 40 项通过；独立 review 无 blocker | 相关真实用户路径仍逐项验收；后续修复须重新绑定基线 |
| 五个主 profile + 独立 school | CONNECTED / 连接门槛 PASS | 主控记录 19:13 重启后六通道 connected；本执行器实查 main 五个平台 connected、served_profiles=5，独立 school 一个平台 connected；两份 gateway_state 为 running。Core/school service 启动时间均为 19:13:31 +08，school NRestarts=0 | 六通道连接仅证明连接状态，不证明 P3/P4 或学习/发布功能 |
| DGP Gmail 只读真实子代理 | 单次真实路径 PASS | 主控提供：最近非验证码邮件查询经真实 child、usage 和 Lark callback 已通过；私邮件内容不入 Git | 不扩展为所有只读工具或所有子代理场景均通过 |
| 官方四页 PDF 入学 | 真实 admission PASS | MarkItDown `0.1.8` 已部署；第三次真实上传已成功入学，**1 artifact / 4 Markdown units**。Poincare 只读确认四页缓存均为 `text/markdown`，总计 9537 chars / 17539 bytes，descriptor 与缓存匹配；详见下节。入学标识隐去 | admission 通过不等同于 study、学习记录或发布通过 |
| study 与学习记录 | **UNACCEPTED** | 一次真实 DeepSeek v4 Flash / StreamLake 调用 HTTP 200，usage ledger 1 条、spool 0；study 仍返回 **unknown / `note_evidence_invalid` / 0 records**。HTTP 成功和 usage 形成不证明学习记录通过 | 修复 worker 处理后，主控复验真实 study、有效 note evidence 与实际记录形成；保留此次失败，再追加通过证据 |
| P3 真实仓库检查 | **部分成功 / UNACCEPTED** | 标记 `P3复验1919` 的真实复验第一次仓库 metadata 成功并保存 execution；后续 README/LICENSE 调用被入口验证拒绝 | 修复 worker 处理入口验证后，主控复验 README/LICENSE 与完整 P3 consumer 路径；metadata 成功不能覆盖后续拒绝 |
| P4 | **UNACCEPTED** | 尚无完整真实通过证据 | 主控完成其真实 consumer 路径验收并追加对应证据 |
| 学习后候选生成、审批及发布消费 | **UNACCEPTED** | 学习/候选发布完整真实路径仍未通过；无最终发布验收证据 | 在有效学习记录基础上完成候选、审批、发布及正式 consumer 验收；不得由单元测试、入学或连接状态推断通过 |
| 系统 overview / 全量只读冒烟 | **非全绿 / UNACCEPTED** | 上次完整 smoke **48 PASS / 1 FAIL / 0 SKIP**；本次实际 ReadOnlyClient `get_system_overview` 返回 `status=unknown`，9 个 engineering 项中 8 green，`ra-monitor=grey / desired_maintenance` | 保留非全绿事实，由主控按既有冒烟契约处理/复核；不得把 maintenance 改写成 disabled 或通过。本执行器不改健康阈值、不启动退役组件 |
| 磁盘与 Google collector 恢复 | 恢复已报告；非整体验收结论 | 主控提供旧完整 runtime 离机备份后回收 **1.737 GB**、磁盘 **83.6%**；本次 `df` 整数显示 **84%**。Google collector 已恢复 | collector 恢复按主控事实记录，本执行器未独立重查；磁盘回收不抹除此前 smoke FAIL，也不证明新完整 smoke 通过 |

## PDF 真实证据补充：缓存、descriptor 与实际模型 usage

来源为主控转交的 **Poincare 只读确认**；本记录执行器未重新读取私有源文、调用模型或独立抓包。以下仅记录可核对的类型、版本、计数、匹配结果及 usage 摘要，不保存 private ID、原始源文、缓存正文、原始响应或缓存 hash 值。

| 证据项 | 实际结果 |
|---|---|
| 四页 PDF 缓存 | 四页均为 `text/markdown`；转换标识 `markitdown-0.1.8-pdf-v1` |
| 四页缓存总量 | **9537 chars / 17539 bytes** |
| 第一单元缓存 | **2228 chars / 4054 bytes** |
| descriptor 对应关系 | revision、locator 与缓存 hash 匹配；仅记匹配结论，不公开私有定位信息或 hash 值 |
| 实际模型调用 | **一次 DeepSeek v4 Flash / StreamLake，HTTP 200** |
| input / output tokens | **4163 / 1556**；output 中含 **1098 reasoning tokens**，不额外重复计入 output |
| cache tokens | **0** |
| cost | **0.0005958225 USD**；状态 `known`，来源 `OpenRouter response`，按提供的证据标签原样记录 |
| usage 持久化 | **usage ledger 1 条 / spool 0** |
| study 最终结果 | **unknown / `note_evidence_invalid` / 0 records**，仍未通过 |

**此证据确认缓存内容类型、规模及 descriptor 对应关系，不是独立抓包的请求正文，不能称已捕获或逐字核对 HTTP payload。** 单次 HTTP 200、usage 和已知费用证明该次实际调用有响应及记账；不能替代有效 note evidence、学习记录形成或候选发布验收。此次补充不改变前述 tested/deployed 基线，不把失败记录改写为成功。

## 本执行器当前只读窄检查

检查时间：**2026-09-30 19:20:10–19:20:59 +08**。另外较早的同次检查确认 current、service active、19:13:31 启动时间与磁盘整数占用。只读调用采用仓库现有 `ops/smoke/mimi_v14.py` 的实际 **ReadOnlyClient**，仅发送 `tool(get_system_overview, args={})`；未跑完整 smoke、未调用学习执行、候选写入、Lark 或模型。

| overview engineering 项 | color | reason_code |
|---|---|---|
| drain | green | ok |
| api-healthcheck | green | on_schedule |
| host | green | ok |
| ra-monitor | grey | desired_maintenance |
| secretary-api | green | ok |
| shadow-discovery | green | on_schedule |
| shadow-workers | green | processing |
| strategy-discovery | green | on_schedule |
| share-intake | green | ok |

本次没有重现早前磁盘告警项；仅据本次 overview 返回的上述 engineering 摘要记录，不能宣称已得到新的完整 smoke 全通过结果。只保存状态、计数和原因码；密钥、账号、IP、邮件内容、私会话、原始响应、入学标识及原始材料不写入本文件。

## 既有 backup 指针及回滚限制

保留既有 handover/部署记录中的指针，不迁移、不改名、不创建新回滚策略：

- `docs/program/HANDOVER-2026-09-30.md` 顶部已记载 v15→v16 私有副本演练及生产切换前一致备份；具体私有备份指针继续以主控既有记录为准，本文件不猜测补写路径。
- 历史指针原样保留：`/var/lib/assisthub-core/backups/pre-v15-20260930T0737Z`、`/root/v15stage/rollback-*`、`jobs.json.bak-brief2-*`、`assisthub-mail-watch.service.bak-*`；另见 `docs/evidence/2026-09-30-brief2-deploy.md` 的 `/root/v15stage/rollback-before-mailrule`。这些是原阶段备份，不能自动当作当前 schema 16 的无损回退点。
- DGP 既有指针：`/home/hermes/.hermes/config.yaml.bak-deleg-20260930T081053Z`、`/root/v15stage/hermes-tools-bak-20260930T081053Z/`。恢复前须遵循原记录，核对备份之后其他配置变化；本执行器未执行恢复。
- 旧完整源码/runtime 的离机私有归档指针、可读性与关键文件/链接验证继续引用主控既有备份记录；本文件不发布私有归档或补造新位置。

**Core 已为 schema 16，不能直接将 current 指回 v15 就宣称完成安全回滚。恢复旧库会丢失该备份之后的新写入；不得用恢复 v15 库掩盖或静默丢弃 schema 16 新数据。** 代码/runtime 归档存在也不证明当前数据库兼容或恢复无损。本文件不授权任何回滚动作。

## 主控续写边界

本记录形成时，修复 worker 分别处理 study evidence 和 P3 入口验证，本执行器完成本次记录后返回，不等待其他 gates，不轮询上游。主控应在每项真实复验后追加执行结果、证据摘要及准确源码/部署基线，保留上述失败与部分成功记录；所有 required gates 实际通过后再作最终验收判断与提交上传。**当前不可宣布 DONE 或冻结。**

## 后续修复基线 `a6bf7f0`（尚待部署与真实复验）

- P3 `inspect_github` 新事件按 event/tool/参数 hash 分别登记，同参数及旧操作键继续复用；其他工具仍保留单事件单参数约束。schema16 内部槽位兼容现有唯一约束，无数据库迁移。38 项受影响检查通过，其中32项首次通过、6项在修正测试解释器PDF依赖版本后通过；实际Core socket覆盖连续读取、重启后复用、取消和旧记录兼容。
- P4 对已通过版权/访问准入的 IA 文件严格核对存储镜像域、item与目录；不开放通用跳转。34项相关检查通过，独立静态review无blocker。真实受限HTTP下载已通过，已核对公版Alice旧Gutenberg PDF转换版，92页、格式valid；identity仍uncertain、completeness仍unknown。发现/获取/当前聊天发送的完整链路尚未通过。
- 学习输出schema增加来源原样复制、精确连续摘录要求，并持久化固定校验原因码/字段名，不记录被拒正文。26项定向检查通过，最后改动影响的5项再通过；独立静态review无blocker。旧失败payload未保留，不能断言其具体根因；提示约束与诊断增强仍待真实study验证，不冒充已修好。
- 本节是源码测试基线；实际部署版本和验收结果由主控在执行后追加。

## 19:39 后部署与真实复验追加

PR #115 已合并（`521cedea690a4af2df22cdae8a129c161f76f0ca`）；部署基线 **`e212480e5af60e446cd132a1e20257261c77847b`**，current 为 `e212480e5af6-closeout`。19:39 主五通道及独立school全部 running/connected。未改变既有功能测试基线 `a6bf7f0`。

- **P3 连续文件读取真实路径通过**：标记 `P3连续读取复验1941` 的一条 Lark 消息触发 README.md、LICENSE 两次读取。两次Core request均complete且结果已保存；同事件2个独立operation，实际参数hash、event/tool/hash操作键、宿主登记一致。内容分别为非空文本18,293/1,141字符；均为 `partial / only_requested_file_read / excerpt_matched`，usage_refs为空。该partial明确限定只读取指定文件，不代表入口失败或已遍历全仓库。客户端回传已观察，后端由独立只读执行者核对。
- **学校1940复验未通过**：同一已入学记录，resume=true、batch_limit=2；0 committed units，`unknown / p2_status:uncertain / source verification not performed by P2`。保留原失败与这次新失败，不能由前述schema提示增强推断学习修好。对应worker继续定位执行状态与来源验证边界。
- **冒烟代码基线 `86dd968`**：依据既有 ops.check_ra 的退役契约，只承认 `ra-monitor + grey + desired_maintenance`，不接受其他维护/未知故障。28项定向检查通过；不改原overview unknown、parent yellow、WhatsApp disabled gap。总控将该脚本经stdin以实际Core UID执行全量只读检查：**48 PASS / 1 FAIL / 0 SKIP**；overview通过，新的失败为`get_ai_cost: tool_error_or_coverage_gaps`，独立执行者正在查明费用覆盖缺口。尚不可声称冒烟全部通过。

## 精确书目发现源码补充

测试基线 `baa95de`：可选 query.archive_item 仅作为来源定位符；严格校验格式，真实获取 IA metadata 并核对identifier，仍走原版权/访问/文件规范化。原题名查询兼容。52项相关检查通过；真实只读来源核验返回已审核PDF候选，未以测试数据注入Core。实际Lark find/acquire/deliver链路待部署后验证。已审核条目限 `alicesadventures00011gut`；公版来源与旧Gutenberg转换版证据在私有验收材料中保留，不将原文/文件上传Git。

## 20:25 +08 更新：P4 传输修复上线，学习失败已定位到精确摘录

- P4 精确来源真实路径已经完成两候选发现和 92 页 PDF 下载验证；格式有效不等于身份、完整性或客户端送达已确认。19:57 投递记录仍为 `unknown`，没有 message_id；不能自动重发。
- 实际 Lark 身份认证响应带有两个 `Server-Timing`，原适配器拒绝所有重复头，导致文件上传前失败。修复保留对 framing、encoding、type、redirect、connection 等安全相关重复头的拒绝，只接受无关遥测头重复。测试基线 `15cf179`，10 项针对性测试通过；同一实现的真实只读认证返回 code 0。PR #119 合并后生产 release 为 `0feca3ab455dd885e446066775a4e889e368d053`，仅重启 main gateway；Core/main/school 均 active/running，NRestarts 均为 0。实际文件投递仍待负向历史回读和恢复验收。
- 学习在 19:40、19:53、20:02 的三次真实执行分别经历 30/30/60 秒预算后返回执行结果未知，未形成有效记录；不把它们改写为未执行或零费用。
- 20:22 的单次诊断使用既有授权材料第一单元、生产 provider 配置和相同 schema，以 90 秒总上限执行。1.962 秒收到 HTTP 200，29.744 秒取得完整响应。实际校验拒绝为 `note_validation:excerpt_not_in_unit`、字段 `supporting_excerpt`。随后私有响应比对确认该字段实际是 JSON null，而非改写的引文；当前 wire schema 允许 null，与提交校验要求非空原文摘录不一致。这是本次响应的直接证据，不能倒推第一次失败也一定相同。
- 本次诊断 4163 input / 2270 output tokens（其中 1731 reasoning，已包含在 output），费用 $0.00070546518，usage 已写入 Core，spool 为 0。诊断未写学习记录，故不构成 study 验收通过。响应正文与源材料只保存在私有证据中。
- 曾委派的诊断因执行通道 `ENOTFOUND chatgpt.com` 在发出模型调用之前失败；协调者完成了上述单次诊断。这是施工通道故障，不是 Hermes 服务崩溃。

当前剩余：可靠生成并提交真实学习记录、候选及三场景、具体发布审批与原生消费；P4 安全恢复与客户端文件打开；最终真实证据和冻结。历史费用未知继续保留，完整 smoke 的 48 PASS / 1 FAIL 结论未被覆盖。

## 2026-10-01 延续：输出空摘录修复及真实原文选择

中断后工作区只有前述证据文档修改，学习执行器因施工通道 DNS 失败而没有留下实现改动。协调者接手。

- 测试基线 `b9d54ce`：将摘录字段从 `string|null` 改为 `string`，16 项相关测试通过；PR #120 合并为 `fc9846a` 并部署。真实 Lark 请求 `学习摘录修复复验1001-0111` 得到 `note_validation:excerpt_not_in_unit`，committed_units 仍为 0。该修复必要但未完成学习验收，保留失败。
- 测试基线 `c786cc2`：每个单元从真实原文提供最多 6 个、每个不超过 240 字符的逐字摘录选项，作为本次模型 schema 的 enum；全文仍作为分析输入。宿主不代填或修复引文；Core 的独立精确子串校验保持原样。17 项相关测试通过，覆盖枚举只含原文、边界大小、拒绝 null/空/编造结果、原 schema 不被跨请求修改。PR #121 合并为 `796bb12`；真实学习仍待新部署后的结果。

## 2026-10-01 01:27 +08：真实学习记录形成，P4 客户端打开

- `学习原文选择复验1001-0115` 没有实际发起新的模型请求：原单元累计五次失败已经触发既有 `max_attempts=5`。聊天返回的 last_errors 是旧记录，不能误判为新 schema 仍失败。未修改额度、失败上限或旧记录。
- 使用同一份、同一目的地的已授权官方四页 PDF 建立新验收 enrollment，保留旧失败链。新任务的 u000000、u000001 分别在 01:25:55、01:26:25 +08 实际提交；Core `school_attempts.status=ok`、errors 为空，`school_records` 实查 **2 条**。真实 Lark 返回也已确认；剩余两页与检索正在执行。仅该材料范围，不称完成整个教材。
- P4 旧 19:57 attempt 用 20:25 已成功完整分页的真实历史负向证据，经现有 signed Core `record_delivery` 恢复为 failed；未直写 DB，没有将新的发送归给旧 attempt。延长历史窗口的 sidecar 导入失败、没有发出 API 查询，未采用为证据。
- 新 Lark `P4安全恢复验收1001-0116` 实际发送了文件；协调者在 Lark 原生 PDF 预览打开 `ebook.pdf`，可读标题 Alice in Wonderland / Lewis Carroll，页面计数 92，正文可读，确认了客户端文件消费。并非用户本人打开的证明，不改变 Core `device_opened=unknown`。
- 新投递已有 message_id，但自动回执仍 unknown：真实 GET 的消息、聊天、file 类型均匹配，Lark 将文件 key 的 UUID 重映射。只读下载该消息资源返回 246,901 字节，SHA256 与私有上传记录一致。自动内容核验修复尚在进行，不能提前声称回执已正确收尾。

## 2026-10-01 01:35 +08：学习内容复核纠正

上述两条记录仅证明技术提交路径可用，**不构成学习内容验收通过**。实际摘录是转换器生成的 PDF 页码标签；第一条作者观点为空，第二条只描述页面表格，均未形成实质秘书应用。保留原记录，不作为发布依据。随后第三单元实际执行返回 `provider_execution_unknown`，没有新增提交；第四单元未开始。

PR #122（合并 `60704b7`，测试基线 `4c10362`，17 项相关检查通过）排除转换器页码标签，并明确要求学习实质观点及区分应用建议。继续复核真实材料时发现，Markdown 表头的空白和分隔符也会满足单纯字符长度筛选，因此补充按字母/数字/汉字有效字符筛选摘录选项；同一 17 项检查通过。此处为源码验证，尚未部署，当前生产仍为 `796bb12`。后续必须重新取得有实质依据的学习记录，才能继续候选和发布验收。

## 2026-10-01 01:40 +08：合并部署及 P4 最终回执

PR #123 合并/部署基线 `bcfba413bb4b15267ac30d8f2c098c10973d4b68`，GitHub main 与施工分支均核对为该提交。测试源码基线 `3a05243`：协调者复跑15项文件回读/review检查，学习/schema17项检查已通过。生产激活保留原备份，Core/main/school全部active，网关主五通道及独立school均running/connected。

以实际Hermes UID经现有 `Delivery.reconcile` / SignedP34Client核对**既有消息**资源：返回 `sent`，message_id与原记录一致，未执行重新上传/发送。协调者先前在Lark打开92页PDF的证据仍有效；Core `device_opened=unknown`保持。P4该授权样例的下载、发送、回读、客户端打开已完成。身份和完整性的不确定标记不提升。

新学习验收通过已授权的同一四页PDF在真实智能体重新入学，使用新代码执行两个单元；当前等待实际内容结果。发布、场景及正式消费仍未通过，不能冻结。

## 2026-10-01 01:46 +08：学习内容仍未通过，执行指令缺口

新任务首轮60秒返回执行未知；一次有界恢复于01:42实际提交两个单元。精确摘录已为正文，但第一条作者观点/应用为空串，第二条观点为 `not_applicable`、应用为空；因此仍不能以两条提交记录声称学习实质内容通过。代码检查发现执行器只有通用结构化JSON要求，缺乏明确的阅读分析任务指令。

单次受控诊断补充学习任务指令后，HTTP200头1.555秒、完整响应23.843秒，4881 input / 2320 output tokens（含1781 reasoning），费用$0.00074777934，usage已落Core、spool0。精确摘录校验通过，但人工内容复核发现观点描述会议纪要、所选摘录却是协会/捐赠事务，故**语义诊断仍未通过**。诊断没有写学习记录。后续修复要求先选择原文摘录，再仅依据选中摘录提炼观点；全文只提供语境。保留这些实际失败，不以重复重启或结构校验代替内容验收。

最小指令修复测试基线 `1ff1ed6`：仅 BOOK_NOTE 系统消息注入明确学习任务、先选原文摘录再提炼观点、应用建议单列；其他 TaskKind 的系统消息与工具/模型/预算保持既有行为。执行器28项runner检查、协调者22项port/service直接受影响检查均通过。源码已准备进入部署，真实未读单元验收仍待执行；上述诊断不能替代该验收。

## 2026-10-01 02:08 +08：两项实际阻塞与并行修复

PR #124 已合并部署 `108537406d77296b81f9e35820087c5725f8445e`，六通道running/connected。未读第三单元两次实际执行均在60秒记为 `provider_execution_unknown`，第四单元仍未开始，未新增实质学习记录。

- 本地受控复现：真实runner/client链约0.063秒记录超时结果，但包裹的 `asyncio.run` 等阻塞线程结束才在约0.809秒返回；纯异步对照约0.062秒。broker在run返回后才写响应。这证实超时后的线程收尾能额外拖延工具响应；不能据此量化生产每次延误。
- 同正式指令、相同第三单元和schema的120秒单次诊断，11.172秒收到HTTP200，120.001秒仍未收完响应体。unknown usage已落Core、spool0；不把200或未收到金额当成功/零费用。
- 同模型、同low设置，显式DeepInfra及require_parameters的单次诊断：头0.668秒、全包43.075秒，4922 input / 1976 output tokens（含1757 reasoning），费用$0.00079866，已落Core、spool0。精确引用校验通过，但观点仍谈会议计划而引用是社团/捐赠事务，**未通过语义验收**，未写学习记录。供应商选择按[OpenRouter官方路由配置](https://openrouter.ai/docs/guides/routing/provider-selection)核对；不启用模型回退。
- 两位执行者分文件修复：可取消的有界异步HTTP与可选供应商配置；将输出schema的同一摘录选项显式传入模型输入。后者基于当前请求确实没有候选列表的代码证据；尚不能断言仅此修改已解决语义错配。修复部署和真实学习仍待验证。

两项修复源码基线 `9390b4e`（transport提交 `5be3581`）：协调者在现有Python3.11/httpx0.28.1环境统一执行transport、Azure、ports、runner、school service共 **70项检查通过**。慢流复现设置0.06秒，OpenRouter外层0.064秒、Azure0.063秒结束，流关闭、usage各一次；4MiB原始读取/压缩拒绝/无重定向/无自动重试保留。显式摘录输入与输出enum一致，逐字内容保留，改写被拒绝。可选provider配置默认不变，Azure不透传。生产已确认现有httpx0.28.1，无新增安装。尚待部署后的真实学习，不将fixture结果提升为已学会或可发布。
