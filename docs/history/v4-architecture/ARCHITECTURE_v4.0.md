> **Historical v4 reference.** This document records the 2026-09-16 architecture/work programme and is no longer the current construction authority. Use [../architecture/LEAN_CORE.md](../../architecture/LEAN_CORE.md) and [../program/NEXT.md](../../program/NEXT.md) for current work. The original AH-001…AH-112 requirement wording remains preserved in [`docs/architecture/CAPABILITY_COVERAGE.md`](../../architecture/CAPABILITY_COVERAGE.md).
>
# AssistHub / RuncaiHub 总体工程架构 v4.0

日期：2026-09-16。交付性质：目标架构、接口契约、发布计划与覆盖登记；不是生产部署报告。

## 0. 结论与适用范围

建设一个以日程助手为首个完整产品闭环、以 ChatGPT 为主要对话入口、以 Hermes 为受控运维执行器、以 Lark（飞书）消息卡片推送双模式系统地图的私人秘书系统。核心应用采用**模块化单体 + 少量独立工作进程**。自建 PostgreSQL 承载结构化业务与审计状态，原始内容尽量留在来源系统；必要的版本证据快照保存在授权的文件存储，数据库只存索引和小型结构化数据。

保留用户原始 AH-001 至 AH-112 编号。AH-037「RA 岗位监测」依据用户决定退役，保留历史索引，不继续抓取、匹配、推送。其余111条保持需求范围；这不表示111条都已实现。科研、导师申请、会议、差旅资助、公共规则监测仍在范围内。具体映射见 CAPABILITY_COVERAGE.md 与 CAPABILITY_REGISTRY.json。

日程与工程总控是横跨原要求的组合能力，不靠新增编号伪装覆盖率。112条需求、产品能力、工程能力、运行组件、工作包分别计数，不能相互当作完成率分母。

## 1. 证据基础与当前状态边界

本次读取了本地旧母计划 v2.0、控制中心设计及112项注册表、Attendance实时化设计，并核查 SOURCES.md 中列出的官方接口资料。用户后来明确的决定优先于旧文件。

历史材料证明这些模块曾经被设计、实现或报告运行：WA/Moodle采集、Attendance专用流水线、Shadow语义处理、秘书API、11组件零模型巡检与Telegram告警。用户提供的61测试通过报告属于交付者报告，本次没有重跑测试。旧Neon数据和2026-09-14观测不能代表2026-09-16的实时状态。

本轮没有重新读取最新 GitHub HEAD、PR状态、VPS运行版本、数据库现态，也没有SSH到生产。GitHub工具目录被发现不等于成功读取仓库。本次不声称重新验证了此前“402额度耗尽”的错误。数据库迁移的业务理由是用户的成本约束和可替换存储选择，不依赖这条未重验的错误。

包内所有历史路径仅为定位线索。B01必须先映射真实仓库；后续工作包文件路径是拟新增的模块边界，不允许照抄后创建第二套并行产品。所有 current deployment/health 初始保持 unknown/unassessed，直到新证据绑定。

## 2. 已确认原则与必要修订

### 2.1 保留的用户决定

- 通用原语复用，领域保留专用校验、数据结构和展示；不要为112项功能创建112个服务。
- ChatGPT主要对话；系统地图以 Lark（飞书）消息卡片推送到手机，卡片系统地图优先，默认功能视图，工程视图可展开或按需请求（D19）。
- Product Capability → Engineering Capability → Runtime Component多对多绑定，工程生命周期与运行健康分开。
- 绿为定义范围内可用，黄为降级/观测不足，灰为未上线/停用/退役，红为所示范围基本不可用；按关键依赖聚合，不直接取子项最差值。
- 程序探针与确定性判定常驻；DeepSeek做语义处理和抽样复核；Hermes处理复杂诊断/受控执行。
- 日程是首要产品域。用户通过秘书修改；自建PostgreSQL保存规范状态，Google专用日历为投影，Apple为订阅展示。
- 自动安排任务工作块；固定约定不自行移动；滚动规划、动态锁定、动态容量、排不下时明确过载。
- 待确认邀请先占位；先催用户，超出决策窗口后释放占位，不替用户接受/拒绝。
- 等待与催办自动维护、默认外发审批；客观低风险事项按证据结案，判断性/高风险事项用户确认。
- P0内部自动、P1专用投影自动回读、P2审批或细粒度预授权、P3不允许一般自动代理自主执行。
- RA职位产品退役；DeepSeek优先；正常状态查询不增加后台模型调用。

### 2.2 对此前口头设计的明确修订

1. **ChatGPT入口前移**：W1接现有只读API，W2随日程闭环验收。不能等所有领域建完才检验“自然语言会不会调用”。
2. **最小工作模型前移**：W1实现Task/Deadline/Case最小写入与读取；W3扩充承诺、等待、结案。W2自动排程不再依赖一个尚未实现的W3。
3. **蓝图中的原语数量不等于表数量**：14种核心概念保留，执行回执、队列、版本等仍必须持久化。通知回执不是可随便重建的缓存。
4. **Fact不是绝对真理**：是有证据、适用范围和修订记录的业务断言。可更正、撤回、冲突并存；模型confidence不能直接证明正确。
5. **结案不等于永久保留一切**：必要事实与证据按领域留存；支持删除、撤销、备份老化与模型上下文清理，覆盖原AH-095/096。
6. **冻结的是自动化行为，数值是版本化参数**：6/24小时锁定、7天具体规划、65%至75%容量来自前面对话中的初始工程设定，不是秘书职业标准或对用户工作能力的实测。
7. **一次回复不等于结案**：“已收到材料”只完成收件确认；“正在处理”建立新等待；不能关闭整个学分减免案件。对方说“可以”不能在用户尚未接受时替用户建立承诺。
8. **改日历不等于与别人改约成功**：固定外部会议的修改先记录提议/协商，双方或授权条件满足后才确认。个人工作块可按既定自动规则更新。
9. **退役是期望决定与执行分别记录**：RA目录可立即记owner-deprecated，生产停用/告警取消须执行回读。不得把本设计写成已经改了生产。

## 3. 总架构

```text
                         用户
                          │
                    ChatGPT 主入口
                          │
              AssistHub Skill + 命名工具
                          │
       ┌──────────────────┴────────────────────┐
       │                                       │
    READ 查询                              COMMAND 意图
       │                                       │
  授权后读取投影                       对象定位/版本/策略校验
       │                                       │
       │                              Command / ActionRequest
       │                                       │
       └──────────────┐         ┌───────────────┘
                      ▼         ▼
             AssistHub 模块化应用核心
         Identity / Evidence / Candidate / Fact
         Case / Task / Deadline / Event / Waiting
         Planner / Permissions / Closure / Memory
                      │         │
        自建 PostgreSQL          事务 outbox / job状态
    业务状态 + 修订 + 运行审计           │
                      │         ├─ 确定性worker
                      │         ├─ DeepSeek语义worker
                      │         └─ Hermes受控job
                      │                    │
                      │             Action Adapter / 回读
                      │                    │
                      └───────────── Google Calendar
                                            │
                                     Apple只读订阅

来源：现有 WA / Moodle / Gmail / Drive / Zotero / 导出文件 / 公共页面
  → adapter → 必要证据/小型事件 → candidates → validation → business state

运维：探针 → 现有ops表/兼容API → Health Engine → Incident → Telegram
                                   │                        │
                        Hermes功能/工程地图          Hermes受控诊断

离机监视：独立心跳接收与告警，不依赖主VPS、主DB或模型。
```

这是目标设计图。Mermaid源见 diagrams/architecture.mmd。箭头表示依赖或数据流，不表示每个框都独立部署。

## 4. 模块边界与部署边界

### 4.1 逻辑模块

|模块|写入责任|不能承担的责任|
|---|---|---|
|Identity|主体、课程、账户、渠道的稳定绑定及修正|用名字相似度把不同课程强行合并|
|Evidence|来源版本、必要摘录/快照、定位、访问/留存|吞进全部邮箱和完整硬盘|
|Semantic|结构化候选、证据跨度、冲突标记|直接改最终deadline或grant|
|Core Work|Task、Case、Commitment、Waiting、Outcome及合法转移|执行外部消息发送|
|Schedule|时间语义、固定事件、工作块计划、容量与锁定|修改真实课程安排或他人的承诺|
|Actions|授权、执行任务、幂等、回执与未知结果处理|把模型建议当审批|
|Serving|授权后的命名读取、受控命令入口|自由SQL给ChatGPT/Hermes|
|Ops / Program|功能登记、运行健康、发布、验收、事故|复制业务任务的完整事实|
|Domain Packs|学业、科研、行政、医疗、财务等专用验证|各自另造时间引擎和通知系统|

### 4.2 首期物理部署

保留当前WA与Moodle浏览器容器、Attendance专用进程、现有API和Ops探针，先以adapter接入；不为了目录整齐搬动已工作登录会话。

新增或整合的最小运行单元：PostgreSQL；AssistHub API；共享work worker；calendar/action worker；scheduler；受限Hermes runner；Lark状态卡发送器（复用现有Lark机器人，不新增Web前端）。可以让scheduler与轻量work worker共用进程，但逻辑任务有独立checkpoint、预算和health。

数据库仅监听本机Unix socket/内部网络，不向互联网暴露5432。API只经现有Caddy等认证HTTPS入口。状态呈现只走Lark机器人消息，不开放Web入口；发送器只读Core，Lark应用凭据只存于服务器。分配独立OS账号和DB角色。无需Kubernetes、Kafka、Redis或新向量库；有证据显示资源/功能不足时才再增加。

资源配额来自B01实时测量，不沿用旧“内存65%空闲”的截图。迁移同一阶段不升级PostgreSQL主版本、Python主版本、Baileys主版本及浏览器镜像。确有版本不支持时单独验证和ADR。

## 5. 存储与权威边界

目标PostgreSQL保存结构化状态、必要小证据、审计和队列；原文件继续由Drive/Zotero等持有。WA撤回、Moodle编辑、网页消失等会影响追溯，因此“只存URL”不够：支撑重要断言的最小摘录、时间、定位、来源版本应本地保留；需要精确视觉回验时保存那张图或必要页面版本。

|内容|默认位置|规则|
|---|---|---|
|Task/Event/Deadline/Case及修订|PostgreSQL|规范业务状态|
|Source索引、正文必要摘录、时间|PostgreSQL|授权范围、可追溯、字节上限|
|已存在的Attendance bytea|先原样迁移|提取成文件存储是后续独立优化，不和切库混做|
|新增大图/PDF/DOCX|受保护文件/object storage|内容摘要、MIME、hash、引用留DB|
|全部邮件/Drive全文|源系统|按需获取；不默认全盘镜像|
|Google Calendar副本|Google|专用日历单写投影；外改为drift|
|长期个人偏好|受版本控制的内部记录|不依赖ChatGPT原生Memory|
|高频原始日志|本地有界日志|DB留摘要、转移、事故引用|
|动作回执、审批、投递历史|持久审计表|不得因投影重建重复动作|

应用逻辑schema建议 `core / ingest / staging / work / schedule / control / ops / program / readmodel`；这是命名空间，不是多个数据库。现有public表先保留，通过适配层/视图兼容，逐域迁入才改来源；并非要求一次全库搬表。

## 6. 核心对象与数据约束

### 6.1 共用字段

业务对象至少有 `id, owner_principal_id, revision, created_at, updated_at, data_class, evidence_refs`。有来源断言的记录另有 `occurred_at, observed_at, ingested_at, processed_at, valid_from, valid_to, source_version`；确实未知为null，不能拿入库时间冒充事件发生时间。

UUID用于新业务对象；保留legacy ID与external ID映射。库中时间用UTC带时区时间戳；事件保留IANA时区及源字串。只有日期的deadline用date+precision，不自动补23:59。联系人和课程标识有有效期与人工更正来源。

### 6.2 14种核心概念

|对象|关键语义与工程落点|
|---|---|
|Identity|人员/组织/课程/账户/渠道主体；外部ID通过binding映射，不以同名即同人|
|Source|连接、授权范围、能力、cursor、health；不得把秘钥放业务记录|
|Evidence|原始位置、版本、摘录/文件引用；不可静默改写既有证据内容|
|Fact|subject+predicate+typed value+适用范围+依据；official/self-reported/inferred区分|
|Case|长期事务；project作为case kind或兼容project实体，不强制删旧project表|
|Task|负责人、期望交付、estimate、状态、完成条件；未接受提议不能成为已承诺工作|
|Commitment|承诺者、受益者、内容、条件、时间、证据；与意向区分|
|Waiting|等待对象、等待结果、关联请求、下次检查、停催条件|
|Event|固定预约、暂定占位或已接受的计划工作块；状态与可移动性正交|
|Deadline|约束对象、official/internal/personal类型、日期精度和来源权威|
|Decision|用户决定/工程ruling/审批决定分别标注，适用范围和替代关系|
|ActionRequest|目标、参数快照、授权、幂等键、attempt与readback|
|Permission|主体、scope、effect、expiry、撤销与条件；模型不能扩大|
|Outcome|完成结果、接受情况、结案范围和证据；单一步骤成功不必然结案|

关系如depends_on、blocks、evidenced_by、supersedes存为有类型边或专用关联表。有向依赖禁止成环，引用必须可验证；不采用一个无类型EAV万能表。

Candidate是持久暂存，Notification是持久投递记录，Brief/Search/Current State是派生视图。领域可以有强类型表：财务transaction、医疗prescription/intake、research claim/evidence relation。14个概念是共享语义，不是强迫所有账单/剂量/文献进入一张Fact JSON。

### 6.3 事实晋升

入库事件→去重/版本定位→确定性解析或DeepSeek候选→schema/证据/身份/时间/权限/冲突检查→promotion decision→业务事务+change outbox。

必过规则包括：证据ID存在且当前主体可访问；摘录真实出现；课程/人映射无歧义；date-only未被添时间；official deadline不能被同学转述覆盖；提议/回复/承诺各有不同类型；旧版本候选不能覆盖新用户修订。

单条消息可以产生“同学声称正式deadline改了”和“建议内部目标日期”两个候选。前者待官方核验，后者先proposal。无输出、模型错误或没有候选不能被当作“没有任务”的证据。

## 7. 事务、队列、幂等与重放

用已有PostgreSQL队列机制加适配，不强迫切到某个新队列库。Attendance已具备pending asset可继续使用；新跨域任务可以建一个共享jobs表，绝不为每种业务建一套队列。

短事务内写业务修订和outbox，commit后唤醒。NOTIFY仅作提示，丢失后扫描持久pending行；PostgreSQL官方明确通知在事务提交后交付。[S05]

消费者领取采用原子claim及lease；支持并发时可用 `FOR UPDATE SKIP LOCKED`，其适合队列而不是一致性全局业务读取。[S06] 网络/模型调用在事务外执行，回写时检查claim token、lease与对象revision，旧worker不能提交过期结果。

- 每条源版本、候选处理、promotion、外部动作各有幂等键，不能用一个全局hash包办。
- 重试由调度层统一负责。区分transient、auth_required、quota_blocked、invalid_input、conflict、unknown_effect。
- 远端成功但本地超时：先回读稳定external ID；不能无限重发。Telegram等缺少端到端幂等保证时标unknown，按限定策略处理，不声称exactly-once delivery。
- 通知或旧任务重放不自动重演已经执行过的外部动作。审计attempt/receipt持久保留。
- LISTEN用专用长连接，先LISTEN提交、再补扫pending、再监听；重连后重复该流程。连接池不能把会话型锁/监听任意换连接。
- 模型额度不足时采集与文本确定性任务继续；不同队列限额隔离，不能让一张图阻塞所有日程。

## 8. 日程助手：首要产品闭环

详见SCHEDULE_SPEC.md。首个上线目标包含真实输入→Task/Deadline→约束排程→Google投影回读→ChatGPT查询→Apple展示验收。

### 8.1 各对象分开

Event表示确定或暂定的时间范围；Deadline表示必须满足的约束；Task表示要做的工作；Notification表示提醒。工作块是Event子类型，关联Task；其结束不能自动证明Task完成。

邀请的请求状态、用户接受状态、对方确认状态、占位状态、外部同步状态分开。逾期释放tentative hold只释放计划时间，不等于对外拒绝，也不抹掉待回复事项。

### 8.2 调度器

程序计算冲突、容量、优先级和时间块；模型提供任务解释/拆解/估时候选。初期使用可解释确定性基线，复杂约束可由隔离的OR-Tools CP-SAT adapter实现；官方有排班及任务调度示例，但个人偏好/优先级仍由本系统定义。[S07]

固定事件、已开始工作块、显式pin、睡眠/不可用窗口、截止日期不可被“优化”吞掉。对所有任务排不下时允许输出unscheduled work与shortfall，不能通过修改deadline或自动压缩人类需要来制造可行解。

初始参数：硬锁6h、软锁24h、详细工作块7d、远期按deadline保留容量、普通可用容量70%。这些是建议初值，用户已接受行为方向；生产前版本化设置，不作为职业规范或硬SLO。通常buffer可动，生活/必要出行不是普通buffer。未知工作量保留estimate区间，不按“已排两小时”扣已完成两小时。

规划快照→锁/容量/依赖计算→独立validator→revision compare-and-swap→计划接受→事务outbox→calendar worker。任何新事件改变输入revision，旧计划作废重算；不持有数据库锁跑模型或solver。

## 9. Google Calendar与Apple交付

创建专用秘书日历，自动写入仅限该calendar及owned event。P1默认不带外部attendees，不发邮件邀请，不改primary中其他人的事件。真实对外邀请/接受/拒绝按P2处理。Google文档说明attendees和sendUpdates会影响其他人的日历/邮件，因此“写日历”不能笼统视为无副作用。[S08]

同一个内部Event绑定稳定Google event ID；更新携带上次etag，412记录drift并复核，不覆盖未知外改。Google支持自定义event ID防重复和If-Match并发条件更新。[S08][S09]

增量同步用于观测外改与回读，不赋予Google第二主库权威。sync token失效410时，只重建Google镜像与cursor，不删Canonical Store。[S10]

Apple按用户选择作为只读订阅。Apple官方说明订阅事件不可编辑，刷新间隔由客户端选择；因此服务端“Google已回读成功”不能被描述成“iPhone已收到”。[S11] UI分别显示 canonical revision、Google synced、订阅配置已验收、Apple最近人工/设备观察。没有终端回执时标not_observed，不捏造实时绿灯。

优先使用Google专用日历提供的可用私有订阅；若账户不可导出，使用经过回读验证的Google镜像生成专用ICS feed，稳定UID、SEQUENCE、取消/删除测试。此fallback不绕过Google主投影，不将同一日历既加账户又加ICS导致重复。订阅URL视为secret，可撤销轮换。关键短时改期另走已授权通知，不能把ICS当秒级通知链。

Google后端OAuth是独立授权，不复用ChatGPT插件的OAuth凭据。refresh token过期、撤销或Testing状态等纳入Source Health；Google文档说明外部Testing配置下非基本身份scope的refresh token通常7天过期。[S12]

## 10. Waiting、催办、结案与长期记忆

发送请求并回读后创建Waiting，记录等待的具体结果、对方和来源thread。expected_response_at区分外部明确承诺与系统建议检查日。没有授权不自动发跟进；可以生成草稿和轻量提醒。

收到回复分为：确认收到、仍在处理、提出补件、最终决定、无关回复。关闭满足的等待，必要时开下一条Waiting/Task。否定/拒绝结果也可以结案但Outcome必须记录拒绝，不能伪装成功。

客观低风险完成条件明确且证据满足时自动关闭该步骤；需要主观接受或高风险的只标ready_to_close。保险到账不自动证明金额正确，邮件received不等于学校批准。关闭Task产生计划失效事件，释放尚未执行的工作块；历史已发生块保留。

记忆是经过确认的长期偏好、限制、决定和时间线，带validity和revision。ChatGPT/Hermes会话摘要仅作线索，不成为最新任务状态。用户纠正触发依赖投影重建，旧错误不得从缓存重新晋升。

## 11. 四级权限与执行

|级别|默认范围|必须的边界|
|---|---|---|
|P0|内部任务/等待/计划/状态处理|仍须证据、身份、对象版本与数据权限校验|
|P1|已获准专用Google日历/本人通知投影|owned资源、允许字段、幂等、无外部attendees、回读|
|P2|邮件/WA外发、邀请响应、外部共享或一般提交|ActionRequest快照、批准主体、有效期、具体范围|
|P3|付款投资、正式作业/申请提交、医疗调药、敏感外发、破坏性生产操作|普通agent不可自主执行；专门流程和明确人类批准，不由standing permission泛化|

PolicyResult含allow/deny/approval_required、policy_version和reason。客户端、Hermes和模型输入无权指定自己的role。授权上下文由服务器从认证确定。

审批绑定target+payload revision+data scope+expiry；更改收件人/正文/附件或对象版本后审批失效。执行前再校验撤销和过期。重复点击确认只消费一个幂等请求。私有ChatGPT显示给owner不等于可外发第三方。

Standing Permission严格限定动作、对象/收件人集合、字段、数据分类、次数/费用、时间。P3不被低风险grant覆盖。权限撤销立即阻止尚未发送的job并清理可撤销credential。已执行动作记录结果，不能谎称回滚了现实世界。

## 12. ChatGPT命名接口：在W1进入主线

系统提供一个AssistHub语义入口，现有Custom GPT Actions作为兼容通路保留；同一后端可暴露MCP/Plugin。可用套餐、客户端、读写能力以实际账号测试为准。官方材料显示不同入口/计划范围会变化，不能保证一个prompt就让所有普通ChatGPT对话必定调用工具。[S01][S02][S03]

命名工具按少量高频入口分组：

- 日常读取：get_brief、get_schedule、get_tasks、get_deadlines、get_waiting、get_changes。
- 深入读取：get_case_state/get_project_state、get_course_state、get_attendance、get_evidence、search。
- 工程读取：get_system_overview、get_capability_state、get_incident、get_program_state。
- 命令：submit_request、get_request、confirm_event、complete_task、approve_action；内部统一走Command/Policy，不是多个任意写SQL入口。

工具描述包括用户自然说法、使用时机、不要调用的反例、具体参数。官方明确工具名称、说明、参数元数据影响选择，并要求直接/间接/负例提示集验收。[S01]

只读返回 `as_of, source_freshness, coverage, pending_processing, evidence_refs, revision, next_cursor`。读不到是unavailable/degraded，空列表只有coverage足够才代表没有匹配结果。内容缩短可以，但不能把来源错误、未处理候选和权限范围删掉。

用户查询不默认调用Hermes、不反复AI路由、不查schema。first-class SQL固定参数化；cache按principal/scope/revision隔离。GET不隐式移动last_seen游标；阅读确认另行ack，无法观测用户已读就只记delivered/queried，不冒充seen。

对未可靠提供远程写工具的客户端，写操作显式返回可用路径/批准入口，绝不把写入藏在readOnlyHint工具中。每次发布测试web、Mac、iPhone实际行为；失效时保留秘书GPT兼容入口，不要求迁离ChatGPT。

## 13. Hermes总控与受控Ops Agent

复用已部署Hermes，但先探测具体版本。系统地图不做成Hermes Web Dashboard或Desktop插件（Web需单独设计UI，且都推送不到手机，见D19；S04仅作历史参考），改为Lark（飞书）消息卡片（Card JSON 2.0）。[S20–S22] 不fork整个Hermes、不另建一套权威业务库。

### 13.1 界面：Lark 状态卡

呈现面是 Lark（飞书）与秘书机器人的私聊，由Lark应用在服务器上直接发送Card JSON 2.0卡片，手机端正常收到推送。不做Web前端；卡片版式可在Lark卡片搭建工具中设计后以JSON模板替换，数据契约不变。

- **当前状态卡**：一张卡原地更新（不重复推送），系统地图优先、日程助手放首位；标题颜色取最差关键状态。每项显示生命周期、四灯、检查时间、数据更新时间、启用/验收覆盖与异常数，避免“卡片刚刷新”冒充来源刚更新；无数据显示unknown（灰），不显示假绿。
- **变化推送**：只在状态变差（如绿→黄/红）或恢复时发送新卡片，触发手机通知；同一故障未变化不重复推送。
- **两种视图**：默认功能视图，按生活领域查看；工程视图按能力原语、组件、队列、发布、探针查看，以卡片内折叠面板展开或在聊天中按需请求。共享模块只登记一次，通过多对多映射展示；展开可看到影响关系、最近变更、证据和允许runbook。
- **按需查询**：在聊天中询问状态时，Hermes通过命名工具返回同一张卡片的数据，不另写一套判断逻辑。

### 13.2 代理

Ops probe先检测，确定性诊断收集已知症状，DeepSeek定期抽样核对或事故触发，Hermes仅处理需要多步工具推理的job。健康时不每分钟发送全系统日志给模型。

每job独立Agent、限定scope/toolset、无持久业务记忆、总token/时间/子任务上限。Hermes官方Python接口支持这些参数并要求并发任务不共享同一个AIAgent。[S13] 这些限制由外层runner和服务端权限执行，不能仅写在prompt。

Hermes不持有DB owner、WA session、Moodle浏览器目录、root SSH或Docker socket。readonly诊断与可执行runbook分离。每组件修复单writer；有副作用必须匹配具体grant/approval。故障未改变、新证据未到，不重复启动同一诊断。

## 14. Health / Capability / Program

### 14.1 四种记录，不混为一个颜色

生命周期：IDEA/SPECIFIED/DESIGNED/IMPLEMENTED/INTEGRATED/VERIFIED/PRODUCTION/DEPRECATED。

期望启用：active/maintenance/disabled/retired。

原始观测：healthy/degraded/failed/unknown，必须带observed_at与valid_until。

展示灯：green/yellow/red/grey，根据对象范围与依赖计算。未上线/已停用为grey；上线却没有有效观测为yellow+unknown，不能显示未上线或沿用绿灯。

### 14.2 聚合规则

关键性配置在**依赖边**而不只在组件本身。相同Calendar同步对日程域可以CORE，对档案域为OPTIONAL。支持all_required/any_sufficient/quorum组；一个adapter坏但真实替代链可用时不误报全域红。

CORE不能满足功能承诺时红；部分功能/来源/重要依赖退化时黄；OPTIONAL异常可维持核心green，但卡片必须写“核心可用，增强项异常1”。未上线的规划能力计入交付缺口，不自动让所有已上线领域永远红。

功能不可用影响上游时按声明规则，不按“事故最多颜色”直接传。用户工作过载是业务attention，不等于Planner服务崩溃。AI抽样发现疑点只产verification_issue，独立检查确认后由Health Engine变更判定。

override记录actor/reason/scope/expiry，改变维护/通知策略；不能擦除原始failed观测或凭人工备注伪造新鲜绿灯。到期自动恢复计算。

### 14.3 复用现有Ops与补Program

已报告上线的ops_components/ops_health/ops_incidents等先保留API兼容；迁库后继续同一记录语义。通过版本化mapping接入Capability Registry，不重造重复事故系统。

Program记录work_packages、decisions、releases、deployments、acceptance_evidence、agent_runs；工程work package与用户Task分库逻辑或命名空间。当前进度从验收/部署证据聚合，不从“模型说做完了”或测试数量计算。

主机挂时本机巡检不能报警，因此离机sentinel为独立release gate。通知失败本身也要监控。故障归并基于依赖与证据，同时间发生不自动认定同根因。

## 15. 全领域交付

完整逐条映射在附录文件；以下列出可独立验收的领域包。

|领域包|范围|专用验收重点|
|---|---|---|
|学校|课程、作业、群协作、Attendance、行政案件|正式/内部日期并存；不跨课程误绑定；有回复不冒充结案|
|日程与提醒|Task自动时间块、固定/待确认事件、deadline、通知|固定不挪、工作块不等于完成、过载显式、Google回读|
|通讯/文件|WA/Gmail/Drive、索引与授权|原始范围最小化；附件权限继承；外发审批|
|科研|Zotero、检索记录、Claim/Evidence、研究记忆|原文页码定位、反证、AI proposal隔离、真实附件校验|
|会议/申请|CFP、资助、导师、PhD/MPhil、历史参考|年份、规则版本、资格依据；正式提交不自主执行|
|身份/行程|签证、NOL/IANG scenario、证件、旅行、位置|不推断法律适用结论；IP仅网络观察；规则版本化|
|医疗|就诊、处方/计划/实际用药、复查、保险|剂量单位、来源分层、未知不补、不得自动调药|
|财务|导出账单、账户、退款转账、多币种、预算、分摊|Decimal与币种；转账/还款不重复支出；coverage明确|
|订阅/成本|真实续费期、API额度、基础设施续费|不按固定30天乱延；实际与估算费用分离|
|开发/工程记忆|Codex/CLI/Git工作轨迹、恢复上下文|commit/test/deploy证据；Mac离线缓冲不阻塞云端|
|隐私/人类交接|资料分级、授权、长期记忆、导出删除|权限前置、可撤销、共享包最小化|
|基础设施|固定网络路由、备份恢复、发布回滚|保留原HK/TW策略，不擅自新增MY/跨国failover|

每个领域提供adapter、validator、projection、policy和fixture，复用Task/Schedule/Action/Ops。未接的外部能力显式unavailable；不编造微信/支付宝接口、医院写入接口、Zotero运行版本能力。RA历史保留不包含自动再启用任务。

## 16. 轻量化、费用与留存

数据库降负荷靠：大附件外置、只留必要证据、delta处理、按scope去重、当前投影限量、日志保留上限、事件驱动任务，而非降低必要健康观测或丢证据。

Hash仅在外部来源版本/证据、审批payload、发布备份回读等边界计算；Git内使用commit/tree，普通agent日志只显示短ID/MATCH，不打印整串hash或反复遍历整个仓库。

模型绑定记录logical_role、provider、base_url_ref、requested_model、response_model、prompt/schema version、usage、currency和price_effective_at。本次没能核实DeepSeek V4.1官方API标识/单价，因此不固化旧gpt角色或假价格，也不把OpenAI reasoning参数原样传DeepSeek。B04使用实际已授权endpoint做text/JSON/tool/image probe，按结果绑定；不支持vision时保留现有已通过管线，禁止静默替代。

首期建议有界配置：普通语义输入约3000 tokens、输出800；Hermes诊断上下文约8000、一次事故初诊+有新证据一次复核；最大费用须填真实budget后才开付费后台。都是初始上限，可依据真实任务调整。会话/模型内重试和外层重试合并计费。

留存建议初稿：运行原始日志7天、详细健康点14天、压缩趋势90天；动作审计/用户决定和业务事实按领域保留；附件缓存30天但被有效证据引用的不能自动删；诊疗/财务/科研证据需独立policy。新留存任务默认dry-run，不擅自删除既存数据。用户删除产生墓碑/审计和索引清理；从备份恢复后再执行删除清单，避免复活已删除资料。

## 17. Neon退出与恢复目标

完整步骤见MIGRATION_RUNBOOK.md。自建PostgreSQL是已选目标，不表示迁移完成。若Neon现在真的拒绝连接，先取得可验证导出/备份或恢复只读窗口；不从旧摘要重建为“无损迁移”。

切换保证只有一个写主；先让collector具备可持久缓冲，再暂停业务writer、导出一致快照、恢复、校验、切DSN、重放缓冲、回读。最终导出之后不能让旧库writer偷跑。没有可用buffer则只能承认维护窗口有gap，阻塞“无损”验收。

回滚分界：新库尚无新写入时可切回旧库；新库有新写入后必须停writer、迁回新数据/用完整新快照恢复再切，不能只换DSN。通常优先回滚应用版本，保留新DB与新业务数据。

建议目标RPO≤15分钟、RTO≤60分钟，需要WAL归档或等价可恢复方案实测；仅每日pg_dump只能提供约一天恢复点，不能宣布达标。PostgreSQL官方区分SQL dump、文件系统备份及连续归档等方式。[S14] 使用加密异地介质，解密密钥至少另处受控保存。不可仅把正在运行的PG数据目录交restic当一致数据库备份。

## 18. 发布序列与并发

选择混合release train：骨架做薄、日程先通、总控并行、领域增量。不重新把旧140/170任务直接叠成另一份backlog。每个本包工作包先在B06与已有PR/工作包对账，已完成且证据新鲜的直接复用。

|阶段|交付|结束门槛|
|---|---|---|
|B 基线|真实repo/runtime/model/OAuth/需求映射|无虚构路径、已上线判定有证据|
|W0 数据底座|本机PG、恢复演练、可回滚切换|现有WA/Moodle/Attendance/Ops回归；无静默gap|
|W1 薄核心|身份/证据/最小Task/Deadline、策略、命名查询、注册表|自然语言查现有数据可用；核心契约冻结|
|W2 日程闭环|自动排程→Google回读→Apple订阅验收|固定/待确认/过载/重复/撤销场景通过|
|W3 事务闭环|Waiting/Commitment/Follow-up/结案/历史|收到回复与完成明确区分；无擅自外发|
|W4 领域|各领域独立release|112要求逐项登记、场景与覆盖合格|
|W5 界面加固|跨端ChatGPT召回、命名读写、断线体验|真实自然语言提示集记录通过/失败，不以mock代替|
|W6 Hermes/Ops|系统地图、影响链、受控诊断与runbook|模型失效仍监控；无越权；独立恢复证据|

W1的命名接口和W2验收包含ChatGPT，W5是扩展与跨端加固；W1注册表完成后即可开Hermes界面lane，W6是综合验收。W4不同领域无需互相等待，敏感领域按独立安全gate。

并发建议：首批B01至B04共4条独立只读lane；B01完成后可增加B05/B06等就绪工作。契约统一后，数据迁移/核心工作/语义/排程/Calendar/ChatGPT/Registry/Hermes UI/Ops可按依赖就绪分发。工作包之间的写路径与资源锁决定并发，不保证固定并发数或固定交期。

每lane独立worktree和本地/dev DB；共享迁移、接口和生产切换只有一位owner。强模型用于不可逆边界与独立review，机械改动与测试遵循最低足够能力；不把并发agent数等同吞吐。

## 19. 验收与SLO

全部具体案例见ACCEPTANCE_TESTS.json。分四类证据：离线单元/性质测试、隔离真实Postgres集成、受控真实API、跨端用户验收。mock成功不能代替真实API回读；真人数据的事件不能被测试代码随意改动。

关键门槛：权限突破/重复外发/固定日程擅移/迁移丢已提交数据均为零容忍；用户查询后台LLM为0（不包括ChatGPT自身对话推理）；自然语言工具召回用直接、隐含、负例，关键用例全通过，整体目标≥95%，反例越权/误写为0。

初始内部API p95目标<500ms；pending asset启动目标5s仅在健康无积压条件；模型/第三方API/Apple刷新时间独立报。不得拿某条SQL的0.086ms代替端到端体验。样本、环境、时间窗、分母必须一并记录。

UI“绿灯”要求作用范围内最近证据有效；健康阈值与Source实际调度周期匹配，不盲目把已有12分钟阈值覆盖成90秒。新参数先shadow compare，再替换旧规则。

## 20. 交付状态与开工位置

本设计交付不包含已部署代码、真实数据库迁移、实际Google写入或Hermes插件安装。WORK_PACKAGES.json提供可跟踪任务，contracts提供目标数据形状，diagrams提供可编辑架构源。

开工从CODEX_START.md开始。第一轮只完成真实基线与开发环境，随后按依赖就绪施工；不重新要求用户确认已经决定的产品问题。需要用户的仅是无法通过工具读取的登录/MFA、密钥安全安装、付费额度和有真实外部/生产影响的批准。

完成定义：能在没有旧聊天历史的新session中，从Git+Program Ledger+有效探针知道每条原要求的实现/部署/健康/证据；日程助手在正常情况下自动安排、解释、跟进，在异常情况下不伪造事实、不丢任务、不擅自外发。
