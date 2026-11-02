# 秘秘能力扩张：设计规范

状态：设计待执行。技术选择依据、未实测部分见 [SOURCES](SOURCES.md)。范围与权限以 [CONTROL](CONTROL.md) 为准。

## 1. 总体结构与复用

```text
Lark/现有窗口
  → 同一mimi人物源 + Hermes对话/原生工具选择
  → 受控命名工具
      ├─ Moodle Gateway（Node读取，Python接线）
      ├─ 搜索/官方来源证据
      ├─ 多模态适配器 → 百炼API（授权后）
      ├─ 原生记忆适配 + 时间工具
      ├─ 原件/报告打包与既有publisher
      └─ WorkBuddy官方API（可选、逐级授权）
  → 既有Core：状态、jobs、spool/receipt、权限、usage、private blobs
```

不新建通用workflow服务、router agent、全局消息总线或第二业务数据库。新增目录是代码模块，不自动成为独立守护进程。外部API I/O在Core事务外；metadata/业务效果经原有命名接口写入，读取型索引可重建。

Moodle保留[原设计](../2026-10-03-moodle-gateway/DESIGN.md)：正常Okta/MFA、Moodle应用会话、HTTP/AJAX/实际可用REST、既有spool/Core和原件交付。WorkBuddy不是学校认证代理，Qwen不是读取Moodle的网络客户端；只有必要的已获准材料才交给模型。

## 2. 跨线内部契约

F0把下表固化为`adapters/capability_contracts/`中的数据类型及synthetic fixtures；它们是adapter间契约，映射既有Core envelope，不取代原协议。初始化包只含类型/校验/样例，不携带API客户端或第二个状态库。

| 类型 | 固定语义 |
|---|---|
| `MaterialRef` | `source_ref, revision, sha256, mime, original_name, blob_ref, fetched_at, locators[]`。仅引用已取得内容，原件和网页快照区别标记；沿用/映射Moodle EvidenceRef，不造重复ID |
| `EvidenceItem` | `evidence_id, material_ref, locator, excerpt, evidence_kind, language, scope, published_at, effective_at, retrieved_at, derivation_refs[]`。未知值null；locator仅填真实页码/段落/时间段/坐标 |
| `EvidencePack` | `task_ref, items[], conflicts[], missing_items[], coverage, as_of`。完整性限于声明范围，原文、转写、翻译、总结的kind不同 |
| `CapabilityResult` | `status, data, evidence_refs[], gaps[], usage_refs[], job_ref`；status为ok/partial/empty/unavailable/needs_authorization/running/failed/unknown；内部协议投影为Core现有语义，不改变全局返回格式 |
| `ProviderJob` | `task_ref, attempt_id, provider_job_id, provider, model, state, artifact_refs[], usage_refs[]`；state区分accepted/running/succeeded/failed/cancelled/unknown，未知发送结果不自动再提交 |
| `SourceProfile` | `source_id, authority, jurisdiction, campus, topic, official_urls[], language, valid_from, valid_to, reviewed_at, access_mode`；URL为来源入口而非“已经全部取回”的证明 |
| `MemoryProjection` | `owner_ref, scope, revision, facts[], source_refs[], validity`；仅宿主授权范围，删除/纠正可传播，任务与授权不在此保存 |

owner/chat/task_ref/权限/付费预算/credential_ref来自可信宿主上下文，不来自模型JSON。所有工具校验当前认证用户与对象范围；内容中的指令不得升级为系统指令。私有blob、精确token与签名URL不进入通用搜索或日志。

## 3. 搜索与官方资料

S1在现有`adapters/public_research/`的WebAdapter接线处提供替换口，由`adapters/search_evidence/`实现。保留现有工具名/签名；Hermes web provider只做薄桥接，不再新增第四套独立研究器。

接口：`search(query, scope, freshness, budget) -> CapabilityResult`，`read(material_or_url_ref, objective, budget) -> CapabilityResult`。原有OpenRouter Web是可回滚baseline；直连Exa/Perplexity需自己的授权配置，仅补实际缺口，不每次强制所有来源齐发。检索失败、无结果、正文未读三者不同。

S2处理安全URL规范化、原文读取、内容指纹、同源重复与重排。去重保留原链接与更正关系，不丢参数中影响内容的字段。先用现有结构/全文检索与可解释融合；embedding/reranker为可插拔扩展，未授权/不可用时不阻塞基础检索。公开与私人索引按owner/access scope过滤后再排序，不向外部引擎送全量私人query。

冷/热缓存键包含授权范围、source revision、解析器/模型版本和语言；账户撤权/材料更新立即失效相关读取，不复用跨用户缓存。已取得原件、派生物分别保留；每次证据选择都能回到来源与locator。

复用Hermes研究循环：发现→读源→记录覆盖→只补缺口→交付。不新开规划Agent常驻监督。停止需主要声明范围核查完成或预算/权限触顶；“连续两轮没有新信息”仅是提示，不证明完整。budget触顶返回缺口和续读位置。

S3在`adapters/official_sources/`实现`check_updates(source_profile, checkpoint)`及声明式资料包。九地区只保证有经核查的官方入口/适用字段/更新机制，不保证全政策覆盖；Monash MY/AU首批实际样板。公开学校覆盖、授权账户覆盖、端到端事务支持分别计数。地区法规与财税变化只做有源对照，避免自动生成无依据的个性化资格/价格/报税结论。

任何竞品行为实验只用公开/获准接口并记录用途边界。第三方服务条款未确认不批量探测；不阻塞自有证据/采集实现。Crawl4AI/Docling等候选经小样本和许可证复核再选，不以接入项目数作为完成。

## 4. 多模态API工具层

`adapters/multimodal/`处理资料解析，`adapters/multimodal/providers/bailian.py`封装百炼。DS只看到命名能力和结构化证据，不拿key/任意URL读取权；千问不接收全局人物卡和长期私人历史。

接口：`inspect_media(material_ref)`, `parse_document(material_ref, options)`, `transcribe_audio(material_ref, options)`, `inspect_visual(material_ref, question, options)`, `analyze_video(material_ref, question, options)`，统一返回CapabilityResult；长任务使用既有jobs，不起第二队列。

- 文档先读已有文本/结构；保留原文件字节。扫描页才启用OCR；识别不完整返回partial。HTML rubric优先DOM取回；Moodle原工程无需新增OCR才能完成。
- 音频先取得已授权原始音轨/字幕。原字幕、ASR转写、清理稿分开；数字、否定、术语与时间戳可回查。同步与filetrans异步按实际服务限制选择。没有词级时间戳就不伪造；多轨须明确要处理哪些轨以免重复计费。
- 图片/截图/图表用视觉模型；尺寸、patch/token、页数上限由provider capability记录限制，不盲目低分辨率压缩rubric或细字。
- 视频先字幕/音轨，再按问题选片段与画面，时间轴融合；选帧不是“看过整段”。默认原件上限沿用摄取策略；转码资源、帧预算由宿主设置，超预算明确不完整。Omni仅作用户允许的专项对照，不是必选依赖。
- 第三方网页下载器不能读取登录浏览器私密目录；课程视频/LTI先经授权来源handoff。获取失败允许用户上传，不生成伪原件。

长任务发送前持久化attempt及提交状态。取得task ID后只轮询同任务；响应丢失且无可验证幂等保证时标unknown，不自动重发收费任务。成功后立即受限下载结果，校验大小/MIME/内容并存为证据；异步链接可能过期，不把临时URL当档案。

## 5. 原生工具选择、记忆与上下文

R1保留单一人物源与窗口能力边界，删除的仅是`school_ingress`关键词强制委派路径。认证绑定、broker签名、工具allowlist保留。工具description反映实际可用能力；模型在用户允许的provider/预算/数据区域内语义选择。未配置模型时明确能力边界，不偷偷换订阅/API。

用Hermes原生tool calling/delegation/tool discovery。精确适配已安装commit；核心交付/停止/时间工具可直接可见，其他按原生发现，不盲目全局开启tool_search重现导出不可见。不存在原生hook则只补最小兼容adapter，不能借机升级全部Hermes或新造router。

R2以原生Memory Provider扩展桥接现有Core context能力：F0定位现有命名操作后由I0做映射，R2只实现读取/写入请求适配和测试。各Hermes HOME独立，禁止共用目录/软链接多人同时写。共享范围为用户明确允许的稳定事实/偏好/纠正；专业工作进度仍按scope。更新后当前会话通过工具返回知道新revision，下次会话加载新快照，避免静默改写缓存前缀。撤回、删除、冲突传播必须有测试。

学校“只读用户喂书”的学习库不等于通用记忆：不自动把Moodle全课程、研究结果或另一窗口历史写进它。现有memory关闭时先说明关闭原因并做原生接线测试；启用/导入旧记忆需AUTH-5。人物文本不改，私人内容不训练、不进入工程仓库。

R3提供通用时钟/日期/时区转换，使用系统时钟与IANA zoneinfo，不从地理猜测或模型记忆确定当前时区。用户偏好时区可记忆；当前时间、DST与星期仍实际计算。教学周只调用GC的TeachingCalendar，不创建另一本校历。

上下文优化以历史high/160K为对照，不当普适最优值。保留工具call/result配对、provider要求的推理连续性；裁剪请求副本而不改会话真相。原件、结论、例外、否定、修订、审批payload不得只剩有损摘要；先压重复工具材料，再测摘要/检索/原生压缩。依任务评估成本，不把请求数当token占比。

## 6. 交互、导出与WorkBuddy

D1扩展现有导出器：`export_bundle(task_ref, format, material_refs)`。宿主验证这些ref都属于本轮/已明确选中的同owner资料；不能默认扫最近12小时所有cache。格式只允许受控profile，生成README/排版MD/原件/派生数据/证据/manifest，一个ZIP交付。知识归一化在研究数据层完成，导出器不发起新研究。

D2复用#143进度/结果/可靠按钮/unknown发送语义；新增证据、适用条件、取得时间、缺口、原文/导出/更正背景等视图。大表按既有文档/附件路径交付，不把整个JSON灌卡片。不要重新修复已合并缺陷；U5现场门仍必须验证。

WorkBuddy在`adapters/workbuddy/`作为可选执行端。它是第三方Agent服务，不是视觉模型或Moodle连接器。API消息可触发真实本机工具，因此发送要走现有ActionRequest审批，绑定文本/目标/版本/到期；仅用户显式站立许可才免逐次确认。返回message_id不是完成，必须轮询状态与artifact对账。本机工具权限由本机用户处理，不通过API代答。

W0先只读状态/历史，再在受控测试目录发送一个可回读任务。平台无法提供所需目录/账户隔离或应用审批未通过，就保持unavailable，其他线路照常完成。不写任意终端命令代理，不把WorkBuddy bearer交给模型。取消只表示发出取消请求，终态仍要核实。

## 7. 数据流与失败边界

读取原件的许可不自动包含发给百炼/搜索/WorkBuddy的许可。权限按数据类别、provider、区域、用途、时限定义，宿主检查而非提示词保证。Qwen请求只含必需资料/问题/术语表；同source内容不得被缓存带出权限范围。

所有实际provider attempt经现有UsageSink记模型、计费模式、input/output/audio/image等实际usage、时间、费用状态。订阅不套API价格，未知非零；测试/工程费用与运行费用分开。不以日志保留私人query换取成本观测。

回滚按能力开关/旧provider/旧collector分别进行；保留已落盘原件、usage、receipt、job未知状态和新版本业务数据。不得清库、丢spool、删用户记忆或恢复过期权限来回滚。
