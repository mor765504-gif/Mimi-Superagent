# AssistHub 主仓收敛：耦合设计与并行反证方案

版本：D0.1，供用户审阅与 Flash 反证的设计候选。
日期：2026-10-06。
主仓：`mor765504-gif/assisthub`，读取基线 `6b6ae24c939ddd9ce9df8c968c0fded6951ce188`。
Research OS 接口参考：`mor765504-gif/research-agent-v2@918ad81f25c4e5548daf02700d7e44b7a2559c5f`。
基线源码：Core schema 18、Core contract 1.0、socket protocol v1、capability/v1。[E01,E11,E19]

**交付范围**：目标依赖方向、数据权威、跨模块协议、共享写集、迁移顺序、73 个已讨论触点的映射、26 个耦合边、24 条不变量、8 个 Flash 验证包与48个场景。不是产品代码，不是生产部署，不是“测试已通过”的证明。本轮只做关键源码与文档静态核对；没有克隆并遍历全部 import 图，没有运行产品测试，没有读生产聊天或连接 VPS。未复核的模块只列目标边界，不据此评定成熟度。

## 1. 设计目标与已经确定的范围

先在现有主仓修正、接线、集成和验收，再从稳定版本提取公开发行；不立即拆出第二个开发仓库。保留 Hermes 对话入口、现有 Core、已用工具和既有资料。Search 的产品目标是自有检索 API 层，不是自建全网索引；官方发行不再把付费 Search API 作为默认依赖或隐性回退。来源 API 与模型推理依赖需单独记账，不能把“无需购买 Search API”宣传为全部运行免费。

转链接需求仍是用户列明的12个来源：B站、抖音、YouTube、X、Reddit、小红书、Instagram、TikTok、微信公众号、ChatGPT、Claude、Gemini。本文将其逐项纳入设计和验收，不把前面聊天中的方案当作已经实现的平台支持。

留学生相关能力保留择校、课程/课表、作业/考勤、续签。基础公共状态复用；学校专有规则仍允许存在于 adapter/pack 内，不强行抹平学校差异。Travel、Research OS、Jeon、运维和其他旁支也纳入依赖边界，是否扩展功能仍由用户决定。本设计不借架构收敛自动删除用户需求。

**成功的标准**：改某个平台解析器不迫使改 Planner；改记忆读取不影响 Search 结果；改邮件理解不会绕过 Core 状态规则；更新一个 pack 不覆盖另一个 pack 的凭据、收件人或部署状态。必要的共享协议必须显式共同验证，而不是追求所有模块完全独立。

## 2. 必须先纠正的旧判断

先前“70%至80%完成”“只差开关”“全是接线”没有统一测量口径，不再作为设计或排期依据。一个函数已经存在，不证明实际 consumer 已使用它，也不证明各模块对这个函数的含义一致。

本轮观察到以下具体事实：

| 编号 | 源码事实 | 它实际支持的判断 |
|---|---|---|
| B01 | `Contract.from_dict`要求字段集合完全一致；`MaterialRef.kind`只允许original/web_snapshot。[E03] | 给MaterialRef随手增加video_url、summary或owner会破坏旧consumer。需要外围容器，而非全局改字段。 |
| B02 | MemoryProvider读取时预期包含tombstone；Core `get_context`即使include_historical仍过滤withdrawn。[E05,E06] | 真实port与fake的读取语义需要协调，不能仅把factory接上。 |
| B03 | Memory scope revision取`max(row.version)`。[E06] | A版本9不变、B从1改2时scope token不变；逐subject CAS能缓解部分问题，但这个token不能用于全scope失效判断。 |
| B04 | Memory `_finish`更新已观察行，不更新初始化的`_prompt`；reset才重载。[E06] | 同session修正/忘记后的下一请求需要验证，不应把数据库撤回等同于上下文立即遗忘。 |
| B05 | Memory forget不传expected_version；Core withdraw也未校验调用者预期版本。[E05,E06] | 读后撤回之间的竞争需要跨边界测试；未在本轮复现实际覆盖。 |
| B06 | Planner会删除重建远期planned，但Calendar用`day:<task_id>:<date>`稳定键。[E07,E14] | DB重建、业务日期移动、外部日历写入是三种不同churn。不能由第一种推断后两种必然发生。 |
| B07 | SearchService得到首批可用候选即停止后续provider。[E12] | 当前是顺序候选回退，不是跨源覆盖融合。是否有缺陷取决于请求承诺的覆盖。 |
| B08 | Share Intake返回的`cards_delivered`检查channel是否配置，而非实际send/readback结果。[E13] | 配置可用与送达证据混淆，泛化入口时必须修正或显式兼容。 |
| B09 | Calendar先GET比较etag，HTTP update/delete没有If-Match。[E14,E15] | 两次网络请求之间仍存在用户编辑窗口；实际丢写待验证，目标应使用条件修改。[X01] |
| B10 | Core restore检查DB完整性和行数，未逐一验证manifest引用blob的SHA。[E16] | 完整恢复需要比“SQLite可打开”更多的验收，不能把底层函数当成完整产品备份。 |
| B11 | Mail日程抽取与reconcile分开；后者按地址、关键词和时间作主要匹配。[E08,E09] | “已发一封相关邮件”不充分证明任务交付，需将匹配候选与完成判定分开。 |

这些是静态观察与可解释风险，不是48项实验的执行结果。Flash必须允许反证，例如证明某条上游调用已经保护了一个看似危险的函数；但必须给出真实调用链，不能只说“应该有保护”。

## 3. 选择的总体结构

考虑三种路径：全面微服务化会增加部署、权限、通信和版本同步成本；把所有模块统一塞进一个万能Core API会把耦合集中到一个难以修改的接口；本设计采用**模块化主仓、纯契约、显式宿主组装和少量稳定端口**。不引入新的通用agent平台、消息总线或分布式工作流框架。

物理目录首轮不大搬家。`adapters/capability_contracts`虽然目录名带adapters，逻辑上已经是纯数据契约。暂留原位置，只保证其不import具体provider、Core Store或Hermes运行态。依赖方向以“读取哪类能力与状态”为准，不以目录名字机械判断。[E02,E03]

```text
可信用户入口 / 连接器
  ├─ 来源读取 → Observation → 语义解释候选 ─┐
  ├─ 链接解析 → 下载/原件 → Material ──────┼→ Core宿主校验 → 业务提交/回执
  └─ 直接用户命令 ────────────────────────┘                 │
                                                   相关状态变化
                                                         │
                        ┌────────────────────────────────┼──────────────────┐
                        ↓                                ↓                  ↓
                 Planner输入快照                  Brief只读快照        记忆快照失效
                        ↓                                ↓                  ↓
                 候选差量计划                       Lark表达        Hermes MemoryProvider
                        ↓                                                   │
                   Core应用patch                         Persona ContextEngine
                        ↓                                  由Hermes组装，不互相当数据库
                 Calendar投影

Search / Read / Citation expansion → Evidence
       ↑                              │
 Research工作流 / 择校 / School        └→ 只作为有范围的来源材料，不直接授权业务写入
```

这是数据流，不是要求所有模块挨个同步调用的流水线。反馈回路可以存在：阅读产生新检索线索，用户更正产生新计划。需要限制的是源码依赖、状态写入权和外部效果，不是禁止业务反馈。

允许明确的composition root同时认识两侧实现，例如现有CoreServiceHost、MCP启动器、gateway插件注册与发行配置生成器。纯领域逻辑不import外部provider。不能为了画一个无环图，把现有正确组装代码全部挪进一个新的全能“Manager”。

## 4. 数据与运行状态的唯一权威

| 数据类别 | 规范持有者 | 可以保存的副本 | 不允许的第二权威 |
|---|---|---|---|
| 个人任务、等待、Case、日程事实 | AssistHub Core | UI/Calendar可重建投影 | Mail自建task表，Visa自建第二套waiting |
| 学校平台原始事实 | 原平台；Core保存带版本观测 | 必要原件与读取范围 | 把模型推断称学校正式记录 |
| 个性化长期记忆 | Core context | 可失效的session snapshot | persona sidecar覆盖当前业务事实 |
| 人物设定与示范 | 私人persona overlay/版本化模板 | 编译后的bundle | 自动把示例变成真实经历 |
| 原件字节与证据关系 | Core/blob或明确登记的外部材料库 | 有生命周期的缓存 | 同一引用同时指向不同bytes |
| Research项目状态 | Research OS Project | Mimi只存委派请求/状态/引用 | Mimi复制其candidate/reading/intent数据库 |
| 学术文献规范附件 | 既有Zotero/Research约定 | 受控读取缓存 | Mimi GC删除Zotero规范附件 |
| 邮箱同步水位、外部etag映射、交付日志 | 对应adapter的持久运行状态 | 备份manifest包含必要部分 | 误认为这些运行状态无关紧要，卸载/恢复时丢弃 |
| provider调用账本 | 现有Core usage，attempt唯一 | 持久pending spool | consumer吞掉记账失败并说零成本 |
| 配置与凭据 | 字段级配置owner/凭据管理者 | 编译投影与诊断摘要 | installer整文件覆盖Hermes运行写回 |

因此，“单writer”指同一Core规范数据库，不是要求整个Research OS、Hermes session、日历etag、下载缓存都塞进一个SQLite文件。[E02,E10,E20]

## 5. C01：身份、权限和既有封套

保留Core socket v1和capability/v1现有形状；新增端口用显式版本容器，不把多个结果封套混成一个。Core的`ok=true`可能只表示IPC成功；业务`applied=false`仍是不变；CapabilityResult的partial通过现有映射到Core unknown，但原业务状态、gaps与job_ref不能丢。[E03,E04,E11]

内部Binding包含已认证owner、profile、account scope、operation及权限引用，来自已有gateway/host配置，绝不通过模型JSON反序列化生成。它不是新的外部API，也不提供任意SQL、任意shell或任意目标地址权限。当前仍按“一人一实例”设计，不能凭几个owner字段宣称多租户隔离已经完成。

每个新端口必须回答：谁能调用、哪些对象可读、哪些effects可写、哪个版本生效、未授权时是否已经产生I/O。纯输入过滤和JSON schema不是身份认证。

旧接口不立即删除；用薄适配器转到同一业务实现。一个request_key不同payload必须拒绝，不能返回另一个旧请求的“成功”。不确定的写入结果需要查同一operation回执，不重新生成operation冒充首次执行。

## 6. C02/C03：来源观测、解释候选与Case提交

### 6.1 来源与解释分离

保留`source_events`与spool，新增的是内部Observation视图和解释候选，不是另一套持久“世界模型”平台。

Observation至少能恢复来源系统、账号、native object/message/thread ID、来源revision、完整/部分读取范围、发生/观察/生效时间和证据引用。Gmail标签变化可以产生同步事件，但在正文语义摘要未变化时不应重新付费解释。帐号水位只在需要的页已持久接收后推进。history过期404不能被解释为“没有新邮件”，应进入明确的同步恢复范围。[E19,X02]

邮件先拿能够匹配事项的最小上下文；有省略、否定、转折、旧引文、附件引用或关联不清时，再读取相关线程部分。不能以任意固定截断后的正文作为“全文已读”证据。读取、解释和提交有独立状态，重启只恢复尚未完成的步骤。

### 6.2 新增内部InterpretationProposal

以下是设计字段，不是声称仓库已有API：

```text
InterpretationProposal
  protocol: interpretation/v1
  observation_refs[]          # 已观察来源及revision
  interpretation_revision     # 解释器/规则版本
  subject_candidates[]        # host给出的现有case/task/waiting候选
  event_kind                  # request / delivery / acknowledgement / decision / ...
  evidence_refs[]
  coverage                    # 看过什么、缺什么
  proposed_effects[]          # 有限、类型化的变化建议
  expected_object_versions[]
  unresolved[]
```

模型负责提议“这句话意味着什么”，Core应用器核对对象、关系、证据范围、版本和已授权policy。confidence不能单独触发完成。不是让确定性代码再次用关键词假装理解邮件，也不是让模型把任意JSON变成数据库操作。

同一联系人处理两件事不能共用等待状态；同标题任务不能自动合并。匹配时首先利用消息线程、材料身份、课程实例和已有来源关系，标题与地址只缩小候选范围。资料交付、收件确认、业务审核和最终决定各有不同状态。

### 6.3 Case必须足够薄

Case只保存事项身份、类型、简短标题、开放/关闭生命周期、独立结果以及版本；Task/Waiting/Event继续保存原字段。Case通过类型化关系引用它们，不复制“还有哪些任务”“最新deadline”等可推导事实。

首轮推荐只为确实缺少持久语义的三类结构增加存储：Case记录、来源/证据与业务对象的类型化关系、解释提交回执。现有task_events/context_events/jobs能表达的内容不另建重复账本。物理表名和迁移编号在正式施工计划按当时主线分配，不允许每个worker自行占用schema版本。

截止仍保存在现有task.due/event时间等规范字段；本轮不因概念名叫Deadline就新造一个全局截止引擎。一个Case有多个步骤与截止时，通过关联多条任务表达。

### 6.4 提交与冲突

一次解释的相关effects和回执在同一Core短事务里应用；计算、LLM、邮件读取均在事务外。提交前重验expected versions与来源适用性，不能用“模型已经算了很久”覆盖用户刚改的状态。SQLite事务保证可见性，但不能替应用程序决定旧推理仍然有效。[X03]

幂等分两层：处理同一来源修订的execution身份，和同一个业务任务/步骤的稳定身份。重分析不等于重新创建任务；新的解释若与旧提交不同，形成有证据的更正候选。它不能通过换一个模型版本或prompt hash把同一任务再建一次。

回信“材料已收，正在审核”可以按既定policy完成“发送材料”步骤并进入等待，但不能把Case置为approved；“还缺一份保险”形成needs_more；只在明确最终结果及用户政策允许时收尾。来源冲突按字段和对象核验，不设“任何邮件都压过LMS”或“LMS永远压过老师”的全局规则。

## 7. C04/C09：稳定规划、Calendar与Brief

Planner只认识任务、固定/半固定承诺、截止、估时、工作窗口、现有计划及policy。不认识Gmail、Moodle、Visa provider。上游通过Core规范状态影响Planner，不直接调用它的内部函数。

```text
PlannerSnapshot
  relevant_object_versions
  tasks / commitments / existing_plans
  policy_revision / configured_timezone
  evaluated_at / valid_until / next_time_trigger

PlanPatch
  basis
  inserts[] / updates[] / retirements[]
  conflicts[] / unplaced[]
  change_reasons[]
```

snapshot和patch为内部端口。计算在事务外；应用时Core校验basis。只有日程相关对象的变化使basis失效，不能用“全库最新版本”让usage入账、下载进度也不断触发重排。

NOOP条件必须同时包括“语义输入未变”和“仍在有效时间区间”。本地午夜、工作窗口结束、earliest_start、截止、撤销和用户改policy均可能触发检查；不能缓存一个fingerprint后永远不算。时间触发点不直接等同于必须挪动工作。

采用可解释的优先次序，而非未经验证的大量权重：先满足硬约束；再避免新增截止风险；然后最小化被影响任务数量、跨日移动和偏离用户选择；最后才做负载改善。旧计划可行且风险未增加时优先保留。暂时放不下就报缺口，不通过抹掉任务或假装全天都可用制造可行解。

区分用户明确锁定和系统对近端计划的稳定保护。旧数据无法判断来源的锁定保守地保留，不自动解锁。人工计划冲突产生清楚建议；固定事实不被优化器改写。当天存在30分钟可用区间，不表示一个上午截止任务可以消耗下午所有容量。

保留Calendar的稳定key，尤其`day:<task_id>:<date>`。数据库plan_run新增不是Calendar重写条件；以最终投影payload比较。[E14] Google update/delete增加etag条件修改；412保留漂移并停止本次写入，不能拿最新etag自动覆盖用户改动。[E15,X01]

Brief读一个有明确as_of、来源水位和pending解释状态的快照。正常早报不再独立执行另一套业务判断。上游尚未接通或故障时显示“待对账/来源未更新”，不是藏掉任务。用户主动要求复查时可以调用同一个reconciliation入口，不能在提示词里复制第二套规则。

通知去重按事项、原因与语义revision，而不是按轮询次数或plan_run ID；“已配置渠道”“API接受”“已回读”“用户设备打开”分开。生成文件成功不应因卡片发送失败而被改称解析失败；同时不能声称文件已送达。

## 8. C05：Memory与Context的真实接合

`mimi_memory`和`mimi_tavern`是Hermes的不同扩展点，不设计成彼此同步调用的两个记忆服务。MemoryProvider给出有范围的记忆，ContextEngine负责本次请求的persona编排，Hermes承担组装和会话生命周期。[E06,E18]

首轮保持现有记忆分类、人物含义、压缩策略及已选预算不变；不把收敛扩成向量库迁移或全自动记忆学习。但必须修清五个边界：

1. **读取语义**：普通`get_context`继续不返回被撤回内容。增加host-bound memory snapshot端口，返回活跃facts、scope_revision及必要tombstone元数据，或提供等价的受控元数据查询。不能让provider把普通get_context当作包含墓碑的接口。
2. **版本语义**：scope_revision由该scope的变更序列产生，且每次真实更正/关闭/撤回原子递增；不再取max(row.version)。逐subject expected_version继续保留，二者不能互相替代。
3. **撤回CAS**：forget必须传读到的subject version，Core在同一事务内比较。检查后再调用一个无CAS的withdraw不能消除竞争。新建expected_version=0与已有行冲突也必须明确处理。
4. **会话失效**：更正/撤回后下一次请求重新生成该scope记忆块，保持稳定persona前缀和工具调用配对。宿主不支持安全刷新时先停用失效块并明确状态，不继续注入旧内容。跨进程有真实变化检测，不只更新当前对象内存。
5. **删除范围**：Core tombstone防止旧写复活；派生缓存、session snapshots、旧备份也要处理失效。已经发给模型或出现在原聊天里的信息不能承诺物理撤回，界面说明必须区分这些范围。

2000字符截断是目前实现细节，不是经过通用测量的最佳值。生成快照应按完整记录在预算内选取，不能在JSON行中间截断；选取排序不要悄悄把Core重要性顺序改成字母序。此项由Flash检查真实请求，不因为本方案说了就假定存在可行hook。

## 9. C06：Mimi Search与Research OS

保留模型面向的search_sources/read_source/build_evidence工具，内部增加需要的分页与引文扩展端口。不要先新开一个HTTP服务器来证明“我们有API”；现有进程内端口/MCP足够时直接复用。[E21]

需要区分`lookup`与明确请求多源覆盖的研究检索。lookup可在满足所声明范围时早停；coverage模式必须执行适用的已选择来源或明确记录未执行原因。也不要求每个问题都调用所有来源。当前“第一家有结果就停”的行为不能自动升级成跨源研究。[E12]

候选页必须保留query身份、provider/source namespace、原始排名、来源对象ID、查询页/游标、观察时间、来源声称的数量及可信范围。统一格式不能把OpenAlex、Crossref等来源信息全部隐藏，否则Research OS无法记录可靠的occurrence与覆盖。去重work身份不删除不同查询中的出现记录。

原始来源provider不拥有研究问题、retain/exclude判断或Zotero写入权。Research OS继续掌管自己的run、intent、candidate、reading、停止证据和Zotero交付，Mimi只提供薄检索/材料桥。跨仓通信通过明确工具/消息，禁止Mimi import另仓的Store或直接读写其私有SQLite。[E20]

官方发行删除付费Search默认配置及隐性fallback；保留provider端口不代表必须保留某供应商插件。旧代码是否移到独立扩展由用户决定，不把“保险起见”塞回产品默认。模型推理端点与搜索端点分别验证，避免误把所有OpenRouter模型推理也删掉。native来源失败时如实partial/unavailable，不用旧付费搜索悄悄兜底。

迁移先用冻结query集做只读影子对比；比较来源覆盖、正文可用性、出处定位、失败分类、重复、延迟与实际成本。没有金标准时不能把单一provider结果集当“互联网全集”，也不能把精确率/召回率数字凭空填入报表。

## 10. C07：Universal Intake、Material与Multimodal

新的LinkResolution是**外围清单容器**；MaterialRef v1保持不变。[E03]

```text
resolve(url, request_options) → LinkResolution
  平台、对象ID、内容类型、元数据
  可取得的text/media/attachment候选
  各候选的可用性、覆盖与来源
  host持有的下载locator reference

fetch(selected_candidates) → staged bytes / resumable job

adopt(staged bytes) → 已校验的MaterialRef

derive(MaterialRef) → EvidenceItem / 受控派生文件ref / ProviderJob

publish(selection, delivery_binding) → 真实delivery receipt
```

未下载的视频只有候选，不制造sha256或宣称原件已取得。派生字幕、摘要、ASR输出用EvidenceItem和明确派生文件关系标记，引用原始MaterialRef；不能为它们把MaterialRef.kind扩成transcript/summary并破坏旧consumer。跨多个原件的派生结果需要保存所有derivation_refs。

12个平台provider只做识别、获取和规范化，不做Core写入、记忆授权或Lark发信。AI分享对话里别人的任务或模型建议不自动成为用户事实。正文/视频下载成功而ASR失败时保留原件成功与派生失败两个结果。

大文件走流式取得和host staging，控制面只传ref。现有Core IPC每行8MiB、inline材料更小，不能把视频base64塞进一个“通用JSON”解决。[E10,E11] 拆分包/外部下载链接、磁盘限额、超时、取消、保留时长都由宿主管，provider不能写到任意用户路径。短效媒体URL和cookies不进入公开artifact、日志或Git。

浏览器是按provider需要启用的局部资源，不给每个用户常驻12个登录profile。平台依赖缺失或需要授权时只影响那一项来源。每个平台支持哪些表示必须分别验收，例如视频、图集、字幕、正文、引用附件，不以“URL识别成功”当全部支持。

快照TTL不是持久证据的TTL。用于已确认任务、Case、导出包或运行job的字节要有引用/pin；GC只清理未受保留约束的缓存。明确删除时先撤销授权与引用，再处理字节及外部可见性，不能为了保留证据无限保留用户要求删除的内容。

## 11. C08：执行、预算和长任务

复用现有intelligence、ProviderJob、jobs/attempt、usage与spool；不新建通用工作流编排服务。一次逻辑operation可能产生多个provider attempts，每个attempt记录模型、状态、用量与失败原因。未知费用不是0。账本不可用时留usage_pending，不能像部分旧consumer一样吞异常后永久不记账。[E03,E11,E13]

取消分层：未发出的请求可取消；已提交上游的请求可能仍计费或完成；Core拒绝取消后迟到结果产生新的业务效果；已发生的外部发送不能通过本地cancel“撤销”。超时不能默认解释为没有发生。

总预算在host分配到并行provider前预留；不能每个worker各拿一份完整预算。时间预算也按同一父请求分配；clock用于期限、monotonic用于执行时长，不能混用。长ASR等调用在上层超时前返回running/job_ref或采用已验证的协调等待；MCP、Core、worker和上游超时必须一致，不能只把最里面的timeout改大。

Optional模型、Search、媒体或学校provider失败不应阻塞无依赖的Core读取、手动任务或已有日程。恢复只查同job/attempt，不能为完成账本或补展示再发一次模型请求。

## 12. C09/C10：交付、配置和恢复

### 12.1 交付

保留已有Calendar和Lark delivery日志，不强行合成一个全局万能publisher。统一的是receipt语义和对账规则。生成成功、API接受、确认发送、客户端打开分别有范围；各adapter不能自行把unknown改为success。

当前Share Intake的配置存在即cards_delivered必须改为真实送达依据。异步UI更新以业务/卡片revision防止旧结果覆盖新状态。操作员重启、parser重试或旧卡重复点击不会重新授权已经消费的业务动作。[E13]

### 12.2 配置

产品配置不是取代所有现有文件的巨型YAML。它声明用户想启用的packs、provider选择、账号引用、时区、预算及目标profile，再由编译器对**它拥有的字段**生成变化计划。

| 字段类别 | 写者 | 他人怎么使用 |
|---|---|---|
| packs、模型选择、公开业务policy | 用户声明/产品配置 | installer读取并编译 |
| MCP工具集、声明的plugin开关、目标unit模板 | Release compiler | 手工更改被识别为drift，不静默覆盖 |
| OAuth token、refresh状态、provider pool运行信息 | 各运行管理者 | compiler只保存secret reference |
| 会话、persona side state、送达日志、水位 | 对应runtime | 备份登记；不从mimi.yaml重建 |
| DB schema与契约版本 | I0集成者 | manifest明确兼容组合 |

保留未知字段；禁止把Hermes的整个config.yaml按模板重新输出。字段归属声明本身不能解决两个进程同时重写同一文件：优先使用Hermes真实支持的配置写入口或独立overlay；若当前宿主没有这样的接口，更新时必须在受控窗口暂停该文件的运行写者，按读到的文件revision合并、原子写入并读回，之后再恢复写者。只给installer加一个Hermes不遵守的锁，或先比较文件hash再无条件替换，都不足以防止lost update。`desired`配置、`compiled`结果、已启动进程的`effective`配置、观察到的`observed`状态分别记录。doctor用实际consumer、权限、socket可达性验证，不以“配置文件存在”显示可用。[E10,E18,E19]

一项capability声明依赖、工具、需要的scope、外送数据类别、runtime依赖和健康检查。启用School不自动授予Core host socket；已存在broker和隔离身份继续有效。启用媒体解析不自动启用记忆写入。

### 12.3 备份、恢复、更新

Core备份是底层基础，不是完整产品备份。产品manifest还需包含被引用blobs、审批/外部效果回执、Calendar映射与etag、待处理spool/jobs、撤回元数据及配置版本；密钥单独按用户策略保存。[E16]

备份过程中blob GC受pin约束。恢复前检查manifest、文件存在、逐blob SHA、schema/code/config兼容；恢复到独立新位置，缺任何必需项就不切换。不能直接覆盖正在运行的DB后才检查。旧备份恢复可能包含后来撤回的信息，也可能不知道后来已经发出的动作，故默认禁外发，先对账相关receipts/撤回清单，再决定启用。没有可核实记录时保留unknown，不伪造exactly-once。

主仓先产生RC并验证，最后按allowlist抽取公开发行。不是简单“排除几个private目录”：公开构建必须在空HOME中证明不读取原VPS路径、用户persona、聊天、账户、旧worktree或未声明依赖。普通uninstall默认保留用户数据，显式wipe另行确认。

## 13. 共享文件归属与可并行边界

Flash验证者不等于实施worker。本节是后续施工的候选写集安排。

| 写集 | 唯一owner | 其他worker的交付 |
|---|---|---|
| Core `contracts.py`、`store.py`迁移登记、`server.py`、`core_protocol.py`、`service_host.py`、工具registry/MCP列表 | I0 | 提交接口变更请求与最小适配patch，不直接抢写 |
| `adapters/capability_contracts/models.py`与`mapping.py` | I0 | 尽量外围容器；必要版本变更须列全部consumer |
| Task/Waiting/Case应用器与业务关系 | W_STATE | Mail/Student仅提供Proposal样例和必要effect |
| `core/context.py`、memory provider/core_port | W_MEMORY | I0一次集成schema/IPC；两侧fixture一起改 |
| `events.py`、`scheduling.py`、`day_plans.py`及日历projection | W_PLAN | Mail不import Planner；UI消费既有投影契约 |
| `core/projections.py`这类跨Moodle/Mail的共享映射 | I0 | W_MAIL/W_STUDENT按段提交，禁止同时改整文件 |
| SearchService/provider模块 | W_SEARCH | Research consumer通过端口测试接入 |
| Share Intake服务与平台providers | W_INTAKE | 具体provider可分写集；manifest与共用service单owner |
| `school_ingress`、school config、共享原件publisher | I0 | W_STUDENT/W_INTAKE分别交小patch，不同时改 |
| intelligence共用runner/usage、核心jobs | I0 | provider/consumer提交失败场景，避免重复费用规则 |
| 全部共用config、dependency锁、Docker COPY和systemd清单 | W_RELEASE，经I0集成 | 各pack只提交声明和依赖，不任意追加安装命令 |
| Node spool源及构建副本 | 对应spool owner，经I0集成 | 同一变更同步复制与跨语言fixture。[E17] |

各worker独立worktree；同一个物理文件同一阶段只有一名写者。不同文件也不一定能并行：相同数据库、HOME、socket、端口、共享gateway、OAuth刷新文件、下载目录和部署指针是运行资源耦合，必须额外分配。

现有CoreServiceHost等composition roots允许认识实现；不允许用“所有模块禁止互相import”的口号掩盖它们的职责。检查重点是非法领域依赖、新增循环、导入时I/O和私有状态绕写。

## 14. 后续迁移顺序

**S0，设计反证**：固定本基线，先运行本包Flash测试。此时只在隔离副本写测试/报告，不修改产品实现。针对设计字段不存在的情况输出TARGET_UNIMPLEMENTED或设计反例，不能把“尚未实现”算既有功能回归。

**S1，最小契约补丁**：根据证据修正D0.1，用户审阅后才冻结D0.2。优先解决C01/C05/C07的真实不一致和公共封套。迁移编号由I0依据那时main集中分配；不预留多个worker同时写schema_v19。

**S2，独立实现与只读影子验证**：State/Mail、Planner、Memory、Search、Intake、Student、Release各按契约推进。Mail/Planner先影子输出候选，不改真实状态；新旧路径不能同时应用同一业务领域的写入。Memory从新scope或明确批准的迁移范围启用，不能把旧摘要批量当新已确认事实。

**S3，consumer切换**：一次切一条完整路径并记录有效版本。旧路径先停写再退役；保留必要回执和读取兼容。Search切主链同时移除隐性付费出口；Intake每来源有明确支持表示与失败分类；Student复用经过验证的State提交。

**S4，跨边界RC**：同一候选commit跑共享契约、双模块和三模块测试。真实账号/浏览器/付款或外发只在单独授权的最小canary中使用。不能以离线fake通过替代真实服务，也不因缺真实账号冻结无关模块。

**S5，发行提取**：主仓RC稳定后抽public，跑空环境安装、upgrade、restore、uninstall，并核对产物不依赖private overlay。未通过的可选表示明确标不支持/实验；不能为了发版把既定需求悄悄改为“做完”。

## 15. Flash怎么“撞”，才有证明力

8个包是独立验证面，不是8个人各自修模块。每个包以同一baseline读取源码，提出最小反例并提供一个正控制。找到问题后先停在复现与最小修改建议，不立即修掉证据；确认根因后再单独安排repair worker。

### 两个对象分开测

**BASELINE**：调用当前真实实现，检查它已经承诺的行为。必须留下实际失败断言或能反证风险的调用链。

**TARGET**：检查本设计候选。可用临时harness表达时序/字段冲突，但不能用自己重新实现的理想fake来宣称产品已经通过。如果目标端口尚不存在，如实TARGET_UNIMPLEMENTED；仍可构造规范层反例要求修改设计。

### 三类实验分开

静态依赖检查定位接口/写集；实际集成测试穿过真实Core或consumer，只替换网络边界；受控并发用barrier/event安排交错。不要只靠随机sleep等故障。每个普通验证实例有自己的DB、HOME、socket、port、缓存和输出；只有故意测试共享资源冲突的双模块用例才共享指定临时资源。

先8包各自工作，然后只让独立验证者复跑找到的最小反例。相同根因聚类后再修，不按模型投票。最后重点交叉：
- Mail + School + Planner + Calendar：延期/补材料/用户锁定/旧投影回调；
- Memory + Intake + GC + Restore：修正/忘记/旧快照/持久证据；
- Search + Research OS + Usage：局部失败/分页/重复出现/取消/计费；
- Installer + Hermes + long job + delivery：配置写回/重启/unknown外部效果。


### 四组组合场景的固定交错

这些是48个单项用例之后的组合复验，不额外算作已执行结果。
总控为每组创建一套专用合成环境；只让指定组件共享它，其余worker继续隔离。

**XG01，Mail/School/Planner/Calendar**：先导入有明确课程实例的旧截止与既有计划；
阻塞一轮Planner计算；读取同一作业的正式延期邮件；用户再手工锁定某一天；
恢复旧Planner并送入迟到的旧LMS快照，最后模拟Calendar的etag在GET后改变。
应拒绝旧basis，保留用户锁定，旧LMS观测不能无依据推翻延期，Calendar条件冲突不覆盖用户编辑；
下一合法规划只应用最小差异，Brief不重复同一变更通知。

**XG02，Memory/Intake/GC/Restore**：让记忆或Case引用一份已取得的材料并建立session快照；
启动ASR但暂停结果交付；用户撤回相关记忆，缓存TTL随后到期；再恢复旧快照并收到迟到ASR。
应先拒绝失效授权与记忆复活，仍有其他合法引用的原件不被TTL误删；
明确删除请求按其范围处理，旧备份恢复默认隔离而不把撤回内容重新注入或外发。
无法证明已向外部模型发送的历史内容被删除时明确保留此限制。

**XG03，Search/Research OS/Usage**：两个查询命中同一篇文献但原始rank不同；
来源A第一页返回，第二页限流；来源B仍有新候选；此时用户取消，最后usage持久化失败。
应保留同work的不同occurrence与已读页，标明覆盖不足；取消后不再开始新provider，
已发生的计费留pending并恢复一次，不因补账再搜索；Research OS仍拥有本次run和筛选决定。

**XG04，Installer/Hermes/Long Job/Delivery**：长任务running时运行配置生成预览；
Hermes随后写回自己的运行字段；publisher已向外部提交但回执未收到；
更新进入准备切换阶段，并注入候选版本启动失败。
应避免配置lost update，恢复兼容的运行组合，保留原job/attempt与unknown交付；
重启后先对账，不用新的operation重发。无法安全回退schema时明确停在前滚修复状态，
不能用旧数据库覆盖后来已成功的写入。

### 回执要求

必须记录baseline、设计文件版本、实际模型标识（从运行记录取得；取得不到写unknown）、环境、相关路径、命令、退出码、fixture、交错顺序、断言、预期/实际、阳性对照、影响范围以及raw log位置。无需提交真实账号或私有材料。

`NO_COUNTEREXAMPLE_IN_SCOPE`只说明在该场景与该环境下没找到反例，不等于全系统无耦合。环境缺依赖、AF_UNIX被沙箱禁止或测试资源撞名记BLOCKED_ENV，不能记成产品bug，也不能skip后算通过。

结束条件：每个K边至少有明确验证范围；关键不变量存在真实跨边界证据；高影响已确认缺陷完成修复和独立重跑；未测及可选未启用项有清晰范围。测试数量、文档大小和“接口看起来很优雅”都不替代这些证据。

## 16. 剩余待核项与设计裁决

本方案提供明确默认设计，不需要现在追加大架构。仍需实验验证的实施点包括：Hermes真实生命周期hook能否在不破坏工具配对/缓存的前提下刷新记忆；当前所有生产consumer的有效配置、解释器与版本；所有共享文件的动态加载/import及CLI调用；12个平台实际支持表示与访问条件；备份恢复后的外部对账能力。

这些缺口影响的是实际接线与上线证明，不阻止现在用合成输入验证接口语义、事务、时序和配置所有权。现有声明为dated evidence的内容不能被升格为此刻在线状态。

一项建议若没有反例也没有实际消费者需要，优先不加。Case是薄关联，不是新的全能世界模型；配置是字段级投影，不是统一覆盖所有运行状态；端口是边界，不是为每个模块新建服务器。本设计本身也必须通过同样的简化审查。

## 附录A：同源审阅表

- `module_scope.csv` / Excel“73模块”：73个已讨论触点的owner、协议和建议动作。列出的动作全部是设计建议，不是已执行状态。
- `coupling_edges.csv` / Excel“耦合边”：26个必须保留或限制的依赖面与验证包。
- `contracts.csv` / Excel“契约”：10类边界及兼容/失败语义。
- `invariants.csv` / Excel“不变量”：24条不可破坏的条件。
- `probes.csv` / Excel“反例用例”：48个场景，初始均为NOT_RUN。
- `FLASH_CONTROL.md`：交给Flash总控的整段提示词。
- `flash/F01…F08.md`：独立执行工单，只允许测试与报告。
- `sources.csv`：本轮实际读取来源及范围。

## 附录B：证据索引

- [E01] 主仓基线，元数据。本轮读取；main SHA固定，非生产部署版本。
  https://api.github.com/repos/mor765504-gif/assisthub/branches/main
- [E02] 现行架构，文档全文。单一Core业务写入；逻辑模块不等于独立服务。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/docs/architecture/LEAN_CORE.md
- [E03] 共享数据类型，代码1至310行。严格字段集合；MaterialRef/EvidenceItem/CapabilityResult。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/adapters/capability_contracts/models.py
- [E04] 契约状态映射，代码全文。partial→unknown，原业务状态保留；ObjectRef严格字段。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/adapters/capability_contracts/mapping.py
- [E05] Core Context，代码全文。get_context过滤withdrawn；撤回CAS与行版本。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/core/assisthub_core/context.py
- [E06] MemoryProvider，代码1至370行。scope max(version)、静态prompt、真实port未默认提供。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/deploy/hermes/plugins/mimi_memory/provider.py
- [E07] 日程持久化入口，代码117至300行。远期planned删除重建；近端锁定；plan_runs。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/core/assisthub_core/events.py
- [E08] 邮件对账，代码180至330行。地址/关键词/时间匹配；等待回信只received。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/core/assisthub_core/reconcile.py
- [E09] 学校邮件抽取，代码1至110行。四类日程事件；Monash规则与两阶段模型。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/adapters/google_sources/uni_mail.py
- [E10] Core服务组装，代码1至235行。scope映射、privileged操作、材料adopt、5MiB inline。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/core/assisthub_core/service_host.py
- [E11] Core IPC，代码1至270行。Unix socket v1，8MiB报文上限，薄client。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/core/assisthub_core/core_protocol.py
- [E12] 搜索编排，代码全文。当前逐provider到首批候选即停；预算与取消。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/adapters/search_evidence/service.py
- [E13] Share Intake服务，代码1至260行。原入口ChatGPT；快照、确认、交付与计费处理。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/adapters/share_intake/service.py
- [E14] Calendar投影，代码1至270行。event:id/day:task:date稳定键；etag预检查。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/adapters/gcal_projection/projection.py
- [E15] Calendar HTTP client，代码1至210行。update/delete未传If-Match；网络结果分类。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/adapters/gcal_projection/google.py
- [E16] Core备份恢复，代码全文。SQLite backup+blobs；恢复检查完整性与行数。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/core/assisthub_core/backup.py
- [E17] 主仓工程边界，文档1至180行。共享文件单owner，分支/worktree，发布不等于部署。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/AGENTS.md
- [E18] 上下文编排，代码1至235行。继承压缩器；request-only persona；不是MemoryProvider串行服务。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/deploy/hermes/plugins/mimi_tavern/engine.py
- [E19] Core版本与Envelope，代码1至92行。CONTRACT_VERSION1.0；SCHEMA_VERSION18；envelope固定字段。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/core/assisthub_core/contracts.py
- [E20] Research OS入口，文档1至125行。研究主循环、候选捕获、Zotero/Project归属。
  https://github.com/mor765504-gif/research-agent-v2/blob/918ad81f25c4e5548daf02700d7e44b7a2559c5f/skills/research-v2/SKILL.md
- [E21] Search MCP，代码1至210行。三工具暴露、默认DDG/OpenRouter/direct stub组装。
  https://github.com/mor765504-gif/assisthub/blob/6b6ae24c939ddd9ce9df8c968c0fded6951ce188/adapters/search_evidence/mcp_server.py
- [X01] Google Calendar版本控制，官方英文文档。If-Match保护update/delete；冲突412。
  https://developers.google.com/workspace/calendar/api/guides/version-resources
- [X02] Gmail同步，官方英文文档。history过期404需要full sync；覆盖范围需明确。
  https://developers.google.com/workspace/gmail/api/guides/sync
- [X03] SQLite隔离，官方英文文档。提交事务可见性、单writer、读快照。
  https://sqlite.org/isolation.html
