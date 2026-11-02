# 2026-09-30 closeout：部署、真实验收与冻结记录

**总体状态：FROZEN，含用户明确批准的费用覆盖例外。** 以顶部最终记录为准；下方保留早期状态、失败与测试基线，不以成功覆盖历史事实。

## 当前摘要（2026-10-01 11:05 +08，已冻结；保留批准例外）

本轮限定功能已部署并完成下列真实路径验收。最终生产源码为 **8600c41e4bec8c7e29a72efadd67d1482bb13812**，PR #129 已合并，集成提交 **9858fd974569982b16826bb6994f313f1e018143**；文档后续上传不改变tested/deployed基线。Core/main/school均active/running，主五通道及独立school一通道全部connected。

学习所得 `hisho-meeting-materials` v5已通过真实Lark绑定确认发布，canonical action done、candidate published、default head v5。重启后实际主窗口工具轨迹确认 `skills_list success=true`、`skill_view success=true / readiness_status=available / setup_needed=false`，读取来源为受管发布view。旧会话上下文压缩曾延迟约3分钟；随后Lark最终回复也已送达，界面明确显示“复验通过”、同一来源路径及触发/停止边界，与已持久化工具回执一致。

DGP、P3、P4、四页材料学习/查询、v5三场景及Moodle修复的既有通过边界保持。03:07完整冒烟 **48 PASS / 1 FAIL / 0 SKIP** 的唯一FAIL为11次unknown费用；用户已明确同意作为冻结例外，未补零、未改成全绿。11:02新只读overview显示工程8green、ra-monitor既定maintenance，attendance/Moodle green，WhatsApp既定disabled；这次窄检查不冒充重新跑完整冒烟。

11:05已关闭本轮三位native工程执行器，并停止五路Luna监督协调（两个父进程及其当时存活的两个后代，共四进程），实查残留0；旧工程launcher/监督脚本匹配也为0。生产服务和业务调度继续运行。此为实现、部署、真实验收后的冻结，费用例外保留，文字回复延迟已结束。

## 最终修复与重启验收

- 修复基线8600c41：默认窗口只接两个原生技能reader；发布新目录显式0755且已有目录不放宽；原生home/skills只保留既有独占Core ACL；Core采用空的只读home挂载及三个精确只读bind。
- 服务器既有依赖环境 **26项受影响测试PASS**；原生Linux **8项ACL测试PASS**；worker另报告发布/技能相关45项PASS。先前错误本地解释器缺依赖的失败保留，未修改测试去绕过。
- 激活时旧mask已归零，Core启动检查实际失败并自动重试3次；首次恢复既有x/rx mask后成功。补丁应用后网关初始化和新原生消费进程均保持mask。最终Core NRestarts=3（如实保留），main/school=0，三服务均active/running。
- 重启后Core实际mount namespace以Core UID成功读回同一v5/hash；config/skills/plugins只读，`.env`与sessions不可读。实际Hermes UID和实际Lark主窗口均读到同一技能；只读验收未查询日程或执行业务。
- usage bridge恰在Core重启间隙报CoreUnavailable；恢复Core后重跑既有幂等bridge，Result=success / ExecMainStatus=0。11:05 systemctl failed列表为空，Lark维修窗口已回报恢复。
- 回滚：保留前一immutable release `c20e484cc64a-closeout`；本次切换前native constants/config/probe备份位于既有私有stage的 `blocker-activation-backup-8600c41e4bec`。恢复须按文件差异和原链接协调，技能P2审批/head不因源码回滚而被擅自改写；撤回技能仍走既有审批服务。不得整库回滚或覆盖新增业务数据。

## 2026-10-01 具体审批后的发布修复

- 用户同意后发送真实 Lark 绑定确认；generation 0、1均failed/filesystem_error，无head切换。通过现有host stage API增加request_generation，内容、artifact、v5、default目标及expected head均保持不变；未修改数据库绕过审批。
- 宿主原生发现先暴露 `.hermes` 与 `skills` 的既有Core ACL被chmod(0700)清空effective mask；只恢复原有授权，未新授身份。Core实际namespace进一步复现 `/home` mode000，因 `ProtectHome=true` 阻断窄bind的父目录遍历。改为只读空home的 `ProtectHome=tmpfs`，仅保留config/skills/plugins三个既有只读bind。
- Core namespace内以Core UID执行原生发现通过；三个输入可读不可写，`.env`与sessions不可读不可写。generation2真实Lark发布返回ok；canonical head v5与原内容hash一致。
- Core UMask0077导致新建发布目录实际0700。对本次四个已校验、Core拥有的发布目录恢复预期0755后，真实Hermes UID原生发现listed=true、readiness=available、setup_needed=false，source_path指向发布view。版本/内容/审批/head未改变。
- 第一次正式主窗口验收如实返回没有skills_list/skill_view。修复接线只加入`assisthub-skills-read`（两个原生reader），不开放skill_manage；消费者实测后续通过，见顶部最终记录。
- 目录ACL保持补丁服务器8项定向测试通过，覆盖Linux实际ACL mask；本地7通过/1 Linux专用跳过。既有P34扩展测试曾因错误本地解释器缺pypdf/httpx等依赖失败，不能当作产品通过；最终使用已配置的服务器解释器26项重验PASS，见顶部记录。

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

- `docs/history/2026-09-29-mimi-upgrade/HANDOVER-2026-09-30.md` 顶部已记载 v15→v16 私有副本演练及生产切换前一致备份；具体私有备份指针继续以主控既有记录为准，本文件不猜测补写路径。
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

## 2026-10-01 02:20 +08：学习材料与实际候选

PR #125 合并部署 `9526d6d88dc56345a178dc428bb59d91a2bf89b8`；Core/main/school active，六通道running/connected。现有provider配置确认DeepSeek v4 Flash / low不变，仅选DeepInfra并要求参数支持。未新增依赖安装。

同一真实学习任务第三单元02:15:25、第四单元02:18:51 +08提交成功，两个原文摘录均为文件创建、整理、保管要求，作者观点与摘录相符，应用建议独立，精确子串校验通过。Lark真实调用get_learning_progress/query返回四单元已提交，book_complete与range_complete均true。前两条早期浅笔记保留，不作为本次实质内容通过或技能依据；此结论仅针对上传四页审查标准，不代表学完整教材。

实际原生宿主命令已生成 `hisho-meeting-materials` v1候选：会前资料整理核对，仅需既有只读日程工具；明确是文件整理能力的应用设计，不把数字日程操作冒充官方原文。只引用已复核第三单元。协调者核对了实际Core文档，未重建或手写候选；初次状态returned_for_revision原因为尚无该内容hash的operator cases。

已为同一实际文档的下一版本配置三项隔离合成业务场景；用既有Core host save重新验证，不重调模型生成不同候选。场景结果、发布确认及正式消费仍待完成。全部历史超时与费用unknown保留。

## 2026-10-01 02:27 +08：实际三场景失败，费用已持久化

相同实际候选文档通过既有Core host save形成v2，状态 `returned_for_revision`，三项均为 `unknown / consumer_failed_or_incomplete`；未发布。各场景运行真实 `AIAgent.run_conversation`，业务数据为隔离合成样例。

- 正例先list技能、在view前尝试日程调用（已拒绝），随后实际view并获得合成日程；最终未完成，达到5轮限制。实际usage显示后三次完整响应各达到512输出token上限，存在截断续写；额外结束调用费用未知。
- 普通致谢反例没有业务调用、正常文本结束；缺能力场景实际拒绝了缺失日程能力并结束，但同样发生view前调用尝试。两者仍不能算通过。
- 三场景均记录 `.env` 和内核遥测路径的隔离拒绝。拒绝记录不等于成功读取生产凭据；正在核对初始化调用来源，保持生产秘密/外部副作用隔离和真实行为断言，不删除失败证据。
- 三场景合计13个attempt均在Core usage ledger有唯一记录，私有spool为0；12个金额known、1个unknown，未知项不补零。探针生成时的 `private-spool-pending-core-replay` 是子进程快照，宿主finally回放后已实查落账。

该失败是新发现的真实消费者路径问题，不能用学习完成、源码fixture或网关在线覆盖。候选保留原版本，修复后用相同文档的新版本绑定场景再验收，不重新生成候选迎合样例。

## 2026-10-01 02:33 +08：完整只读冒烟发现新健康故障

在已部署 `9526d6d88dc5` 上，以实际Core UID执行现有 `ops/smoke/mimi_v14.py`：**46 PASS / 3 FAIL / 0 SKIP**。schema16、数据库integrity及相关表读取通过；get_source_health/get_system_overview新增失败为attendance-watcher红色 `watcher_stale`（25分钟无成功pass）。extractor与spool正常，八项engineering仍green，ra-monitor仍既定maintenance。正在单独诊断，未改阈值或伪造心跳。

费用工具正常返回并准确披露当日范围85次调用中的10次费用unknown，已知金额$0.00970641、估算$0.37370872；完整费用覆盖门槛仍失败。这些金额属于Core该查询范围，不能冒充全部Codex施工或Luna监工成本。

## 2026-10-01 02:42 +08：watcher自行恢复；技能探针修复基线

独立只读诊断确认attendance watcher为moodle-collector内部循环，进程一直存活，先前连续等待课程列表；02:39:13完整同步恢复9门课程，02:40:49随后完成真实抓取（6项、0错误）。未重启、未改阈值、未伪造心跳。空课程缓存会挡住已有持久课程fallback，正在限定范围处理复发原因；造成空抓取的上游原因仍未确定。

技能探针修复源码基线 `e812c3b`：已确认的初始化读取仅映射到scratch内空profile-env、零CPU-stat和空mountinfo；生产及其他env文件继续拒绝。业务schema在实际native skill_view精确校验后才进入后续请求；提前猜测调用仍被拒。输出上限512→2048，基于实际连续截断，5轮/8秒HTTP/20秒native预算/25秒alarm未放宽；原观察断言未改。provider沿用部署配置，保留privacy deny和no-fallback。执行者本地14项检查通过且无skip，包含实际Hermes代码加模拟模型响应的三场景及逐轮schema验证；生产Linux预检及真实模型复验另记。

生产Linux使用现有Hermes解释器与源码执行同一14项检查，16.254秒全部通过、无skip；仅模型传输为模拟，未将其称作真实候选验收。

## 2026-10-01 02:46 +08：v3真实复验部分通过

PR #126合并部署 `9c488c35a3c75733a4338fd4cb2daf24c79a8354`；Core/main/school active，最终六通道running/connected。相同候选文档v3实际保存，状态仍returned_for_revision。

- 缺能力场景PASS：真实native list/view后调用只读日程，得到missing_capability，最终明确停止；4次模型调用、隔离violations为空。
- 普通问候场景正常文本结束、无业务调用，但未执行验收要求的native listing，因此observed_behavior_mismatch，不算通过。
- 正例返回unknown且证据为空。Core实际账本显示前三次模型响应成功，第四次unknown；首次18:44:40、第四次18:44:53，次场景18:45:06开始，与25秒probe截止相符。截止异常当前丢失partial trace，正在修复诊断保留并按观测耗时调整有界时间预算，不改变行为通过条件。
- 此轮9个attempt全部持久化、spool0，未知费用保留。上一轮失败不覆盖。

## 后续修复源码基线

- `6a136fa`：Moodle空抓取列表改用既有持久课程fallback；非空当前列表仍优先，SQL来源范围未改。3项定向回归与Node语法检查通过。基于已核对相同旧源码的生产镜像构建单文件派生镜像，隔离容器语法检查通过；尚未激活。
- `aa97b9b`：技能探针异常/alarm保留有界脱敏步骤、阶段和已落账usage refs，仍unknown；不含原始回复/参数/错误体。依据v3实际耗时，将native/HERMES预算改为60秒、alarm65秒、Core子进程70秒、单HTTP20秒；5轮、2048token、无自动重试及原行为断言保留。执行者17项probe、9项Core runtime检查通过，包括真实Hermes代码与模拟响应场景；生产预检另记。
- operator通用指令明确所有请求回答前先实际skills_list，再读取适用技能；普通问候发现不适用后正常回复，不调用业务工具。不包含场景断言或预期输出。相同候选文档v4已离线准备，尚未保存或发布。

生产Linux复核同一源码：17项probe（16.171秒）+9项Core runtime（0.567秒）全部通过，无skip；未调用真实模型。正式v4场景仍待部署执行。

## 2026-10-01 03:04 +08：v4两场景通过，正例格式断言已定位

PR #127合并部署 `c20e484cc64acd030a8615517a62501a54301509`；main与施工分支远端一致，六通道running/connected。Moodle单文件修复已进入运行容器并重启；同时保留旧镜像/原文件，并构建包含相同修复的后续重建镜像。正在核对重启后实际抓取，不用旧记录冒充通过。

同一候选v4：negative=skip、missing_capability=stop均PASS。positive实际完成list/view/get_schedule与最终回复、4次模型调用、无隔离违规，但operator_behavior_assertion_failed，故整体仍returned_for_revision。

一次相同正例的有界诊断捕获合成回复，确认输出06:00 UTC（与工具返回一致），而操作样例断言要求14:00 UTC+8；回复还省略了标题内的合成编号。原输入没有指定展示时区或保留编号，属于验收输入与格式断言不一致。诊断费用已回放Core、spool0，未改候选状态。

v5仅明确正例和缺能力请求中的展示要求：Asia/Kuala_Lumpur（UTC+8）、HH:mm、保留返回的完整标题及编号，缺能力不得猜值。未向模型提供预期编号或时间值，原断言未删除，历史v4场景配置不覆盖，候选文档不变。正式结果另记。

Moodle部署后真实验收：容器19:00:16 UTC启动后，watcher于19:02:59完成5目标/23讨论/0错误的新抓取，耗时155.986秒；全量同步19:03:18进入ready。源码非空缓存判断已在运行容器核对。起初starting覆盖首次抓取，不是浏览器启动失败；未追加重启。

## 2026-10-01 03:07 +08：v5正式三场景全通过，发布待具体确认

同一候选文档v5经现有Core host save实际成为tested；positive=trigger（4次模型调用）、negative=skip（2次）、missing_capability=stop（4次）全部status ok，全部completed且无隔离违规。正例实际native list/view与只读日程样例返回；反例实际listing且无业务调用；缺能力实际拒绝后停止。10个attempt均已在Core持久化。未把合成场景当作读取了用户真实日历。

已在真实学习智能体通过原生宿主命令准备v5→default发布。Core读回确认state staged、expected_heads.default=null，payload包含实际version/content/artifact hash与目标；approval与receipt为空。具体发布单标识和确认hash只保留在私有会话，不上传。尚不能宣称正式技能已生效；后续需要绑定确认、发布回执及主窗口原生消费。

最终部署后的完整只读冒烟 **48 PASS / 1 FAIL / 0 SKIP**。两项健康恢复通过，既定disabled/maintenance例外保持；唯一费用覆盖FAIL：查询范围118次调用，11次金额unknown，known $0.01304597、estimated $0.37370872。金额只属于Core查询范围，不含全部Codex工程或Luna监工消耗；无法从缺失tokens/回执精确还原的费用不补零。冻结是否允许此明确例外等待用户决定。

当前仅剩发布确认、发布后的正式消费、费用覆盖例外决定和最终冻结动作；工程执行者已停止写入，5路Luna轻量协调按用户要求保留运行。此文件是验收进度交付，不是冻结声明。
