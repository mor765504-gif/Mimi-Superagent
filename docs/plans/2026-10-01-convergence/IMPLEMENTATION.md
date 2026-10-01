# AssistHub 收敛工程实施计划 C0–C7

> For agentic workers：沿用用户选择的 Opus 5.5 总控与 GPT worker；实现者使用现有逐包执行/TDD工作流，不另派一层总控或重开方案辩论。

**Goal:** 以现有功能等效为前提，消除重复加工、运行路径和过期指引，补可靠恢复与计量。
**Architecture:** 功能流程控制业务；代码/API/LLM执行具体步骤；Core保持规范业务单写者。只在现有模块补窄接口，不建通用缓存或工作流平台。
**Tech Stack:** 仓库现有 Python、unittest、SQLite、Core socket、Hermes/MCP、systemd；新增必需测试依赖在C1锁定，不默认升级Hermes。
**Spec:** [DESIGN.md](DESIGN.md)。状态和授权见 [CONTROL.md](CONTROL.md)。以下接口和测试要求是待实现规格，不是已经运行的结果。

## Global Constraints

不减少功能、准确性、时效、权限、恢复能力或人设体验；不自动换模型/供应商/推理档位。业务与用量unknown不补零。早报按证据自动关闭任务，waiting收到回信只received；不改变既有Google审批范围。学校只学明确喂入材料，发布绑定内容/版本/目标。VPN、活跃PostgreSQL/旧API保持。

共享文件同一时刻一个主要写入者；独立只读调查和观察可并行。不用新会话数量、测试数量或删行数衡量进度。代码发布、生产部署和用户实测分开登记；不改变待决权限。

## Review Focus

1. 新来源接入、重复来源别名、源重建及接受后checkpoint失败不能漏记/重记费用。→ C3。
2. backfill与重分析不能混同；恢复不能重做成功模型步骤，也不能沿用失效授权。→ C4。
3. 配对实验不能写两遍生产或使用不同写前状态；旧版不是金标准。→ C5。
4. 文档/marker/声明清单不冒充实际运行；显式白名单不能暗中删工具。→ C0/C2。
5. 七天无读取、disabled或没有import不足以删除运行/部署/回滚依赖；必需测试不能skip变绿。→ C1/C6。

## 工作包依赖

| 包 | 目标 | 依赖与停止边界 |
|---|---|---|
| C0 | 固定基线、归整权威、保留待决项 | 无；只读现场不足不冒充当前生产 |
| C1 | 可重复测试与最小 CI | C0；必需测试失败阻塞相应代码发布 |
| C2 | 运行/工具/补丁差异检查及敏感路径核对 | C0/C1；不自动放宽权限或移除工具 |
| C3 | 用量来源覆盖、增量去重与测量 | C0/C1；覆盖不明保持 unknown，不先全量导入 |
| C4 | 邮件抽取与核验分步恢复、有限重分析 | C1；真实私人模型调用受已批准策略约束 |
| C5 | 早报对账状态、窄查询、配对比较 | C1/C3；上线收窄依赖质量证据，不依赖旧链退役 |
| C6 | 旧链消费方普查、停用、归档和局部瘦身 | C2/C3及对应明确批准 |
| C7 | 当前已交付范围的集中验收与交接 | 按已完成包，不掩盖尚未完成项 |

C2/C3 的观察与 C4/C5 的本地开发可交错推进。7天基线只约束据此作出的成本/退役结论，不把文档、日期测试和明确重复读数修复全部卡住。

## 每包共同执行步骤

代码包先写下述指定断言的失败复现，确认因预期行为失败，再作最小改动，运行指定测试与受影响跨界检查，最后一个逻辑变更组提交。import失败或环境缺失不算预期红灯。文档包只做diff/链接/范围检查，C7只记录实际验收，不人为制造红灯。

每包回执只记录：基线和提交、变更文件、真实命令与结果、覆盖/未覆盖、部署与窗口状态、回滚。原始私有日志不进Git。开始当前包前若源码已变化，比较该包相关diff并调整局部接口，不重扫整个仓库。

## C0：当前依据与版本对账

主要路径：README.md、AGENTS.md、docs/architecture/{REPOSITORY.md,LEAN_CORE.md}、docs/program/NEXT.md、docs/plans/README.md、docs/SERVER_STATE.md；旧升级/交接文件按清单迁移。

交付：现行入口、有效决定、未验收清单、带日期部署引用、待决表。main、各发布目录、state/vps 只读来源分别记录，不能因主库 HEAD 相同就判断所有组件一致。

核验：活跃文档不再把已部署内容说成未施工；待验收项仍可追溯；归档文件不含可误作默认命令的有效状态；实际读取入口不再链接旧计划作为当前执行依据；相对链接可达。

回滚：文档提交可回退；不删历史业务证据或原始需求。不改运行时配置以“配合文档”。

## C1：时间稳定的测试与最小 CI

主要路径：core/tests/test_waiting.py、相关 Core 时钟注入点（只在确需时）、.github/workflows/ 内新增聚焦测试工作流、现有测试依赖说明。

先复现 socket 日期失效，采用同一固定测试时钟，或让测试截止相对受控 now 生成；不将日期改成另一个未来字面值。

建议新增检查：test_socket_waiting_uses_controlled_clock；同一测试在截止前后和时区边界有稳定、明确断言。

验证命令形态：PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python -m unittest core.tests.test_waiting -v。使用已确认解释器与依赖；本次未执行。

C0 移交两项在 `e4d03749` 原基线已复现的失败，C1 先分类再处理，不计为本轮 regression：`adapters.public_research.tests.test_wire_contract…test_profile_fragments_use_the_narrow_tool_allowlists`（closeout 修复 8600c41 为 feishu 增加 `assisthub-skills-read` 两个只读 reader，已部署）与 `adapters.secretary_school.tests.test_runtime…test_pdf_conversion_cached_idempotent_text_only_selected_unit`（service 已向输入加入 `excerpt_choices`）。属于本轮必需组的，以最小断言更正并保持原有收窄意图；否则记录 baseline exception。不为全绿修改业务行为。

CI 区分必需纯代码/本机 fixture 组与可选 live/私有环境组。必需依赖安装失败、意外 skip、收集为0应失败。无需在每个小提交重跑无关模块；外部发送/权限/持久化的受影响测试不能省。

## C2：工具暴露、运行漂移和敏感请求核对

主要路径：sre/state/collect.py、sre/tests/test_collect.py、core/assisthub_core/tools/mcp_server.py、core/hermes_config.sample.yaml、deploy/hermes/persona/profiles.json、实际补丁/cron/sidecar 配置入口。

ROLE_LAYERS 读取 profiles.json 时先核对字段语义与当前消费者，输出应兼容；不以配置值代替独立运行观测。

差异分类：代码不同、运行文件未纳管、观测缺失、已有解释的例外。not in main 必须可见，但不是自动故障或自动上传许可。配置含敏感值时在宿主原位比较，报告只包含必要结构和变化项。

工具清单同时记录声明清单与实际 tools/list，以及已完成的行为验收。名单等效固定与挂起订阅工具分成两项，不默认收窄用户能力。

补丁不仅看 marker：核对受影响代码/锚点或差异，以及最小原生行为测试。仅 marker 存在不能证明补丁有效。Hermes更新行为根据安装版核对，不在这轮升级框架。

PR #99 按当前 main、实际部署代码、原权限意图检查；“生产已修”可以是关闭理由，但先确认修复已在规范源码可复现，避免只剩宿主手改。

区分两类路径：A. public-research：公开材料，Luna subscription + DS fallback，不自动归入 sensitive_text；B. 私人内容：mail watcher（`DEEPSEEK_BASE_URL` 实际值、API 路径与数据政策）及 default delegation 子代理（`provider: deepseek` + Gmail 只读工具），分别核实。A 的独立 OAuth 验收不代表 B 已解决。

敏感路径输出一张小表：功能、实际API端点身份、模型/供应商、已知数据政策、核验日期、是否符合用户决策。原始密钥不进入模型或 Git。当前未知项保留，不向互联网发送私人正文做探针。

测试：缺观测不判green；未纳管文件可见；expected和actual工具差异；参数/工具漂移不自动放宽；原生读取不弹不必要卡、需批准动作不能绕确认。真实外发测试仅在对应授权范围内进行。

## C3：用量桥正确性与测量

主要路径：adapters/usage_bridge/{cli.py,mapping.py}、adapters/tests/test_usage_bridge.py、deploy/systemd/assisthub-usage-hermes.service；其他直接上报方仅做必要对接。

来源目录来自实际运行配置，不无条件扫描用户所有home。每个真实用量来源有稳定 source_id/epoch；软链或镜像指向同一数据源时只读一次。scope/profile/job标签是归因维度，不是可以重复计费的第二份事实。

明确每条记录是一次真实 API attempt 还是一段累计差量。窗口/子代理/直接API账本有重叠时先选择一个主计费来源，其余作核对关系；不要只靠不同 producer 前缀把重复项都留在总额里。

增量保存顺序建议：先固定并持久保存该区间的待送记录，再提交Core；收到幂等接受后推进本地水位，再清理待送项。源后来增长时先处理未完成区间，再计算下一段，不合并回已送达的旧区间。

既有 default 计数与已入账数据通过兼容迁移保留，不因为新命名空间改变就重灌历史。新来源首次接入、源重建、计数回退、同次数token后续增长分别有测试。

来源清单至少包括：intelligence UsageSink 直报（openai-codex subscription attempt 与 OpenRouter DS fallback attempt）、Hermes session 聚合、legacy PostgreSQL `ai_model_usage`、mail-reader 直接记录、school / flight 等其他 intelligence consumer、delegation 子代理。一个真实 provider attempt 只能有一个主计费来源。

必测：两个库相同session key；同库多别名；Core已记default但首次接school；Core接受后本地checkpoint失败且新调用发生；计数回退后重新增长；重复spool重送；直接调用已上报又进入聚合表；一条delta含多次调用；无准确功能归因返回unknown。

验证命令形态：PYTHONPATH=core:. python -m unittest adapters.tests.test_usage_bridge -v；现有与新增case同组执行。本次未运行。

测量使用明确窗口/来源/覆盖率。完整基线从补全并核对的时点开始，历史可对账数据可回补但标范围。没有逐调用trace的累计表不能推导精确工具顺序或固定prompt token。必要时仅对代表性请求增加不含正文的计量，不永久记录全部私人prompt。

输出：各功能真实/聚合调用量、input/cached/output、unknown费用、读信次数、早报轮数、旧链成本及消费证据。分析只运行必要的确定性统计，不让总控全天轮询。

## C4：邮件分步恢复与明确重分析

主要路径：adapters/google_sources/watch.py、uni_mail.py、llm.py、adapters/tests/test_mail_watch.py、adapters/google_sources/tests/test_mail_safety.py；新增聚焦处理检查点模块 mail_processing.py（拟新增，不是现有接口）。

状态保留最少节点：待提取、已提取、待核验/已核验、待Core写入、已取得持久回执。每步记录source/version、实际模型调用和结果；存储沿用私有state/spool，避免新建泛用任务平台。

模型响应及usage先可靠暂存；Core用量或业务写入失败不触发重做模型。核验失败只重做核验，提取成功结果不能被“失败重试”丢掉。Core回执后才将对应处理版本标完成。

复用键包含账号scope、message/source revision、任务阶段、规则/schema版本，以及真正影响该步的输入依赖。实际模型/endpoint记录为来源信息；语义配置变化是否重分析由明确规则控制，不能因别名变化盲目重读全部。

现有提取会传入my_classes和context。因此不能用message+rule+model忽略它们造成不同输入复用，也不能把整个动态上下文hash当全量邮件重读开关。重试固定原任务输入；应用到当前业务前核对相关有效条件，确有变化只重新评估受影响结果。

拟新增有限重分析接口：候选预览、指定日期/ID范围、原因/目标规则版本、最大消息数、显式apply。具体CLI名字在实现时固定为一套；既有 --backfill-since 保持跳过已读的补漏语义。禁止清空read_ids/read_threads来制造重跑。

测试：核验失败不重复提取；Core宕机只重送；账号相同msg ID不串用；规则定向重分析；未选择范围不重跑；上下文改变不触发全量重读但失效条件不被忽略；并发/重启不重复副作用；取消/来源撤回后拒绝写入。原件、提取结果和敏感excerpt的存储范围/期限写明。

## C5：早报对账与配对影子评估

主要路径：core/assisthub_core/reconcile.py、tasks.py、waiting.py、tools/brief.py、deploy/hermes/cron/morning-brief.md、adapters/secretary_tick/cli.py，以及core/tests/test_reconcile.py、test_reconcile_command.py、adapters/tests/test_mail_watch.py。

复用 reconcile(now, tasks, waiting, sent_threads, inbox) 的纯函数及 reconcile_mail(..., dry_run=True)，不重建一套关闭写服务。

扩展每项对账判断：assessment、reason、evidence_refs、task_version；覆盖记录按账号与来源分别含观测时间/水位、是否完整、错误与上次成功。不得用一个最大时间戳推断两个邮箱都已同步，也不能因为源失败推进水位。

业务status不改成新assessment枚举。matched只有通过现有授权规则及写回回执后，才在早报列“已替你收掉”。waiting仅received；无法判定不静默关单。

早报一次取得已有brief与必要对账投影；先复用已有字段。确需扩字段时兼容旧消费者，不制造一组平行的get_everything工具。只对suspected/unresolved及新增相关邮件查候选；checked_no_evidence在版本/覆盖/时间条件有效时不重复搜索。

成功写入后只刷新受影响项及确实受其影响的摘要；无写入不重复取完整快照。保留无覆盖的邮箱/事项级回退，不因一个语义个案要求全系统每天全查。

配对协议：取得写前Core状态、固定now、每邮箱来源截止点和必要原文证据；生产链正常执行，候选链完全只读。随后在相同输入回放比较。没有保存历史输入的日子不能伪装精确回放；来源不齐标non-comparable。模型试验调用计入工程/实验成本，不混入节省后的生产费用。

评估：按原邮件、任务要求和用户规则标注两方案并集，加遗漏抽样。已确认应关闭/应received分别计算，未知另列；分母为0表示样本不足。旧版正确发现的关键事项候选必须保留，新增遗漏逐项解决；不是与旧版动作数量接近即可。

切换门槛：必需边界fixture通过、可比较样本中0个观察到的误关、0个未解释的关键漏项、保留有效旧路径发现、成本/轮数/延迟按同类任务有真实改善。0观察误关不是数学上的永久零风险；7天样本不足就补有原始输入的历史/合成边界材料，不以日历满7天自动放行。

正式切换先限定样本/范围，保留旧策略可回退；已经关闭的业务事实不得用数据库回滚全部抹掉。源水位缺失时退回限定查询或明确无法对账，不能假装无新邮件。

## C6：旧链退役和有依据的瘦身

范围仅限被点名的shadow/discovery/strategy、旧08:00早报、相关vps快照，以及后续有证据的研究/执行兼容层。

普查包括源码消费者、动态注册、环境变量路径、systemd/drop-in、cron、部署/恢复脚本、输出读取与其他副作用。未看到读取日志只能说明未观测到，不能证明没有读取。

7天是首个采样窗。含月度/学期/手动触发的消费者必须检查配置或受控回放，不能以一周闲置判DEAD。角色分类可保留CANONICAL/COMPAT/RUNTIME BOUNDARY/TEST ONLY/DEAD，但删除须同时排除运行与回滚消费者。

退役顺序：取得明确停用许可后停止新发现/入队，再排空或受控暂停worker，保存未完成job与费用/输出关系，观察是否有功能损失；取得删除许可后删除确无用途的运行入口。

vps快照若要从main树真正移走，先有可达archive tag/历史提交与简短索引，核对运行和恢复不依赖；不改写共享Git历史。不只是搬进main的history目录后就宣称仓库体积减少。

adapter或兼容别名仅在消费者迁完并验证关键边界后合并/删去。共享fixture可合并，权限、取消、发送未知、Linux原生隔离测试保留。不以规定删行比例验收。

## C7：验收与交付事实

按当前完成包核对：现行指引、真实工具清单、账本计量、邮件恢复、早报影子评估、退役及剩余项。产品测试、本地环境测试、生产发布和用户端验收分别记录。

最终只维护一份简短回执：变更提交、实际测试/覆盖、当前部署引用、真实业务样本、未覆盖、费用口径与回滚。工作包期间的原始日志留私有目录，不全部上传Git。

验收不要求所有未来目标此刻完成；未批准动作明确标pending_decision，未部署标live_pending，未知账单保持unknown。

## 精确接口与检查步骤补充

以下为实现细节，不扩大批准范围。若当前代码已有等价seam，沿用它而不再造一层；在包回执中记录最终名字与调用方。

### C0 文档
- [ ] 更新当前权威文档和索引，先将旧计划中的有效决定/未验收项逐项迁出，再归档；历史保留链接，不重写来源记录。
- [ ] 核对默认AGENTS、运行Skill、cron入口，不再将旧计划当施工命令。检查相对链接和diff，记录哪些运行引用尚未部署更新。
- [ ] 提交文档变更；这不是生产配置更新。

### C1 测试
- [ ] 在 `CoreSocketWaitingTest` 复现截止日期与实际时钟失配；固定时钟或相对受控now，增加日期前后/时区边界断言，不改成另一个未来常量。
- [ ] 在 `.github/workflows/convergence-tests.yml` 建最小必需组，记录准确测试集合及解释器/依赖；必需组零收集、意外skip、安装失败都失败。可选live组另外标明。
- [ ] 运行正文C1命令及干净环境CI；不把未执行部分填绿。

### C2 工具和漂移
- [ ] 沿现有Core MCP过滤入口增加显式允许集合，导出集合与当前实际集合做等价断言；新Core工具默认不进入窗口。
- [ ] 在 `sre/tests/test_collect.py` 加未纳管文件、缺观测、工具声明/实际差异、补丁marker在但行为失效的fixture；不打印秘密或秘密hash。
- [ ] 运行 `PYTHONPATH=core:. python -m unittest sre.tests.test_collect core.tests.test_mcp_server -v`，再按权限做最小原生读/审批行为核对；订阅挂起不随此项执行。

### C3 用量
- [ ] 将来源描述固定为 `{source_id, epoch, db_identity, profiles, accounting_owner}`；别名归并、旧default映射与重置规则在导入前确定，不用文件路径变化生成新账单。
- [ ] 在既有state旁保存单来源pending区间：`{attempt_id, source_id, epoch, from_counters, to_counters, record}`。持久pending→Core幂等接受→保存水位→清pending；恢复先重送原pending，后计算新段。
- [ ] 在 `adapters/tests/test_usage_bridge.py` 覆盖正文C3全部故障窗口，尤其一次delta含多次调用与计数不变但token迟到；后者不能静默忽略或虚增call_count。
- [ ] dry-run输出覆盖/重叠关系，确认主计费来源后再启用导入。新增来源历史处理策略逐源记录，不将全局“有Hermes用量”当历史全覆盖。

### C4 邮件
- [ ] 新增 `adapters/google_sources/mail_processing.py`，仅提供本域 `load_stage(key: str) -> dict | None`、`save_stage(key: str, stage: str, payload: dict) -> None` 的私有原子检查点操作；key绑定正文C4列出的依赖，payload保存已固定输入和实际usage，不把该文件当第二个业务库。
- [ ] 新增 `adapters/google_sources/reanalyze.py` 作为显式CLI：必须有 `--since YYYY-MM-DD` 或可重复的 `--message-id`，同时提供 `--rule-version`、`--reason`、正整数 `--limit`。默认只预览候选及范围，不调用LLM；`--apply`才处理选定集合，仍遵守现有账号/内容授权。不改旧backfill语义。
- [ ] 在 `adapters/tests/test_mail_watch.py` 与 `adapters/google_sources/tests/test_mail_safety.py` 覆盖阶段恢复、Core离线、跨账号、固定输入、有限重分析、取消/撤回。运行 `PYTHONPATH=core:. python -m unittest adapters.tests.test_mail_watch adapters.google_sources.tests.test_mail_safety -v`。
- [ ] pending结果仅保存在现有受保护私有目录，进入正文的权限不扩大；持久回执后只清可重建加工临时件，必要证据按既有资料策略保留。失败件显式列队，不无限积存或静默删除。

### C5 早报
- [ ] 保持现有 `reconcile(...)` 与 `reconcile_mail(..., dry_run=True)` 可用，新增聚焦纯函数 `assess_mail(now, tasks, waiting, sent_threads, inbox, coverage) -> list[dict]`，每项返回正文C5定义的assessment、reason、evidence_refs及version；不要把assessment写进业务status。
- [ ] 在既有brief中增加可选对账投影字段，旧消费者仍可用；刷新影响项，不新增平行get_everything工具。coverage按账号分开，失败水位不前移。
- [ ] 使用私有写前snapshot进行配对回放，候选使用拒绝写接口的client；任何write/send尝试测试必须失败。快照不齐标non-comparable，不补造历史。
- [ ] 运行 `PYTHONPATH=core:. python -m unittest core.tests.test_reconcile core.tests.test_reconcile_command -v` 及新增的配对fixture。边界包含两邮箱一方失败、无地址、语义交付、非交付回复、新消息、跨任务版本、waiting不done、无完成证据不重复搜索。
- [ ] 观察到零误关不等于永久零风险。只有正文C5各门槛都有证据才分范围切换；没有证据保留旧范围，不靠阈值放宽消除FAIL。

### C6 退役
- [ ] 每个目标给出运行/动态注册/写入副作用/部署/回滚消费者清单、观察覆盖与未观测范围；不生成全仓永久清单。
- [ ] 按批准先停新入队，再排空或受控暂停worker；保留未完成任务和回执。停用与删除分开，不把文档发布当许可。
- [ ] 删除前确认archive引用可达及恢复可用；从main树删除不宣称Git历史体积已缩小。只合并已证明等效的adapter/fixture，权限和取消边界保留。

### C7 收口
- [ ] 仅按实际完成包做跨界检查；在CONTROL状态表登记提交、实际检查、部署引用和未验收项。
- [ ] 维护一份短交付记录；目录完整不等于产品完成，某条路径green不关闭原始覆盖承诺。回滚保持新增业务数据与外部回执。
