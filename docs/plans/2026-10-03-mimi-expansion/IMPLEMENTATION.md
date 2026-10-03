# Mimi Expansion Implementation Plan

> For agentic workers: 使用既定TDD与隔离工作树流程；本轮按两级总控、Sol High施工、一名事件驱动Luna High监工、临时Luna验收执行。以下是待执行命令与断言，不是测试结果。

**Goal:** 以完整Moodle原件交付为首个贯通任务，扩展可信搜索、多模态API、原生上下文和交付闭环。
**Architecture:** Hermes负责对话/选工具，薄adapter接API，Core单写者持久化，原件保存在私有blob，复用Lark与jobs。
**Tech Stack:** 现有Python/Node ESM/SQLite/兼容PostgreSQL/Hermes；Qwen采用百炼API，普通解析依赖按样本与许可证锁版本。
**Spec:** [DESIGN](DESIGN.md)；[授权](PROVIDERS_AUTH.md)；[验收](ACCEPTANCE.md)。

## Global Constraints

继承CONTROL所有边界。GitHub发布不授权施工以外的生产动作；没有密钥继续fake测试。每个源码共享点一个owner；类型/迁移编号按最新main分配。Moodle的100MiB/文件、512MiB/包、现有15分钟目录/90秒考勤策略、日历默认不自动更正继续有效。第三方API更小限制另行执行，不承诺与本地原件上限一致。

## Review Focus

1. 公共/私有数据或不同owner共缓存，撤权后仍能检索：S2/R2/I0反例测试。
2. 异步submit已接受但响应丢失，自动重试导致重复收费/动作：M2/W0/I0状态恢复测试。
3. 同名课程、A2多部分、旧附件或无课日误判：原G2/G3/GC/G5测试原样保留。
4. 关键词删了但工具未暴露，或上下文压缩丢了例外与审批绑定：R1/D2端到端夹具。
5. “生成ZIP”却混入另一任务、交付只有URL无真实文件：D1/I1解包、hash和发送回读测试。

## 1. 25节点与写集

括号内“新增”是计划路径，不声称文件已存在。所有包包含自己的tests/fixtures/说明，不另外造十套管理服务。

| 包 | 负责人 | 独占写集/产物 | 依赖 |
|---|---|---|---|
| F0 | C0 | 本目录；`adapters/capability_contracts/`类型与夹具；基线/能力/owner/budget manifest | 无 |
| G0 | C1-A | 原Moodle G0路径与契约；对齐MaterialRef映射 | F0 |
| G1 | C1-A/Sol | 原auth/transport/cli/package-lock | G0 |
| G2 | C1-A/Sol | 原catalog/content/fixture | G0；真实接线需G1 |
| G3 | C1-A/Sol | 原assignment/files/fixture | G0；真实接线需G1/G2 |
| GC | C1-A/Sol | 原日历与watcher日历接线/提取回拨测试 | G0 |
| GD | C1-A/Sol | 原部署测试隔离/fixture完整性 | G0 |
| G4 | C1-A/Sol | `adapters/moodle_gateway/`、专用Core工具/测试 | G0；共享注册交I0 |
| G5 | C1-A/Sol | 原changes、collector/watch/capture transport接线 | G1/G2/GC写权交接 |
| G6 | C1-A/Luna | 原Moodle A0–A9证据，源码只读 | G3/G4/G5/GD/I0 |
| S1 | C1-A/Sol | 新`adapters/search_evidence/providers/`与`service.py`及tests；已有WebAdapter桥接片段 | F0 |
| S2 | C1-A/Sol | 同目录`evidence.py,extract.py,ranking.py,cache.py`及tests | F0；集成需S1 |
| S3 | C1-A/Sol | 新`adapters/official_sources/`与声明式source packs/tests | F0；集成需S2 |
| M1 | C1-B/Sol | 新`adapters/multimodal/intake.py,documents.py`及tests | F0 |
| M2 | C1-B/Sol | 同目录`providers/bailian.py,asr.py,jobs.py`及tests；百炼客户端唯一owner | F0/M1契约 |
| M3 | C1-B/Sol | 同目录`vision.py,ocr.py`与可选`omni.py`及tests | F0/M1；客户端依赖M2 |
| M4 | C1-B/Sol | 同目录`video.py,timeline.py`及tests | M1/M2/M3 |
| R1 | C1-B/Sol | 新`deploy/hermes/plugins/mimi_capabilities/`；`school_ingress`仅委派相关段落；上下文实验 | F0 |
| R2 | C1-B/Sol | 新`deploy/hermes/plugins/mimi_memory/`原生provider桥接/tests | F0；真实持久化接I0 |
| R3 | C1-B/Sol | 新`adapters/grounding/`日期/时区tools/tests | F0；教学周只调用GC |
| D1 | C1-C/Sol | `adapters/research_export/`与材料导出薄适配/tests | F0；集成需S2/M1 |
| D2 | C1-C/Sol | #143相关`feishu_*`呈现模块与新视图tests；不改视觉原稿 | F0；使用D1/S2结果契约 |
| W0 | C1-C/Sol | 新`adapters/workbuddy/`与fake测试；可选pilot | F0；真实调用需AUTH-4/I0 |
| I0 | C0/Sol | Core shared files、迁移、工具注册、全局MCP/profile/deploy配置样例、跨线桥接与usage | F0；分波接各包 |
| I1 | C0/Luna | 冻结RC后的组合验收与一份交付记录，产品源码只读 | 所选release必需包 |

G0–G6/GC/GD的具体算法、测试及路径以[原 IMPLEMENTATION](../2026-10-03-moodle-gateway/IMPLEMENTATION.md)为准。本表只把原“controller写共享文件”映射到C0下I0。GC→G5共享watcher、M2→其他多模态共享客户端、R1/I0 profile配置必须显式交接；workers不共同修改这些文件。

I0专属包括Core的contracts/store/server/registry/mcp/schema、现有context命名操作映射、顶层依赖锁、组合构建清单与profile allowlist。专用工具文件可由G4等写，注册由I0接。实际路径F0读取最新目录后固定在owner manifest；不存在的文件不凭记忆冒充已有。

## 2. Build DAG与提前量

```text
F0
 ├─ G0 → G1 → G2 → G3 ──────────────────┐
 │      ├ GC ───────┐                   │
 │      ├ GD       └─ G5 ← G1/G2        ├─ G6
 │      └ G4 ──────────────────────────┘
 ├─ S1 → S2 → S3
 ├─ M1 → M2/M3 → M4
 ├─ R1 / R2 / R3（教学周使用GC）
 ├─ D1 / D2（先契约夹具，后S2/M1接线）
 └─ W0（可选授权与集成）
各线定版接口 → I0分波接线 → 冻结RC → G6 + I1按Acceptance DAG并行验收
```

G6不阻塞I0基础接线，I0也不等G6才开始；这里I0是多次小集成活动，不是一个全功能大提交。首次波先完成F0/G0/GD和端口；下一波可并行G1/G2/G3 parser、S1、M1、R1；以后按真实依赖推进。F0起提交WorkBuddy应用资料、准备百炼区域与预算选择，不等所有代码完成才请求批准。

每个ready包写一份简短派工票：包ID、baseline、spec、in/out协议、write set、fixture、验收命令、auth gate、预算、rollback。C1至少提前一个wave准备这些票。跨线契约变更由C0更新版本/受影响测试，不能让worker各自理解。

所有下列命令均在隔离checkout执行，`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:.`。不存在的测试模块是应创建的计划项；没有收集到测试不得PASS。

## 3. F0与Moodle执行

- [ ] F0核对main/活动PR/实际Hermes commit、Sol/Luna/Opus调用方式、现有provider、私有配置加载器和Core context操作；只记录匿名能力状态，不导出密钥。
- [ ] 固定MaterialRef映射及CapabilityResult失败分类的fixture；`python -m unittest discover -s adapters/capability_contracts/tests -v`先RED后实现最小类型校验GREEN。
- [ ] 记录worker模型实际ID/effort、总并发、每包预算和auth状态；凭据缺失仅阻塞对应live节点。工具discover包含一条“没有新模型登录就不切换”的反例。
- [ ] G0至G5照原计划RED→GREEN，G4共享注册交I0；#149缺fixture和GD隔离测试必须关闭。正常Okta/MFA认证在G1只读探测准备好时请求，而不是要求用户cat会话文件。
- [ ] G6以MGM3782 A2完整原件包验证，原Moodle A0–A9不能被组合工程的其他PASS代替。

## 4. S1/S2/S3 搜索、证据、资料包

**接口**：S1 `search(query, scope, freshness, budget)`；S2 `build_evidence_pack(task_ref, candidates, policy)` / `read(...)`；S3 `check_updates(source_profile, checkpoint)`。均消费F0类型，状态经现有Core接口持久化。

- [ ] 先建`test_providers.py`：单源失败另一源可返回partial；401不返回empty；超预算不发第三个请求；关键词/来源指令不能变更owner；取消后不新发请求。
- [ ] `python -m unittest discover -s adapters/search_evidence/tests -p 'test_providers.py' -v`确认RED，实现现有OpenRouter bridge与可选direct provider后GREEN。
- [ ] `test_evidence.py`：同URL换内容产生新revision；转载合并但保留独立更正；published/effective/retrieved不混；无页码不虚构；跨owner缓存命中被拒；私人query日志脱敏。
- [ ] RED后实现native文本读取与可插拔parser/reranker；读取失败保留source gap。`python -m unittest discover -s adapters/search_evidence/tests -v` GREEN，真实搜索须AUTH-3。
- [ ] S3创建九地区空值可解释的官方source目录，不填未核实官站；Monash MY/AU campus分开，课程与年份分开。`test_source_packs.py`/`test_changes.py`测换版/导航噪声/404/日期未知/通告不自动覆盖原规则。
- [ ] `python -m unittest discover -s adapters/official_sources/tests -v` GREEN；记录实际核对过的来源、覆盖范围与时间，不以目录条数充当服务完整性。

## 5. M1至M4 多模态

**接口**：DESIGN中的inspect/parse/transcribe/visual/video接口；M2提供`BailianClient.request(task, binding)`及`submit/poll/fetch_result`，binding由宿主提供且不写入模型参数。

- [ ] M1 `test_intake.py/test_documents.py`：原生PDF先读文本，原件hash不变；HTML假PDF、zip穿越、重定向私网、超限拒绝；native parser低质量仅标partial，不默认成功；不读取用户给出的任意绝对路径。
- [ ] RED→实现→`python -m unittest discover -s adapters/multimodal/tests -p 'test_intake.py' -v`与文档tests GREEN。
- [ ] M2 `test_bailian.py/test_asr_jobs.py`：region/key不匹配先阻止错误host发送；filetrans走异步，不伪装chat；accepted≠complete；submit超时unknown不重发；重启继续同job；失效结果URL/轨道计费/缺usage保留状态。
- [ ] RED→实现→相关tests GREEN；AUTH-2后用公开/合成音频最小canary核查返回字段。逐字稿与清理稿分开，无word timestamps不拼造。
- [ ] M3 `test_vision.py/test_ocr.py`：复杂表格保留原始行列和定位；否定/金额/日期未识别标uncertain；陌生模型或不支持input modality不静默换provider；截断回答不作为完整提取。
- [ ] RED→实现→相关tests GREEN；以同一素材测VL/OCR候选、记录实际model_id而非开源checkpoint假等价。Omni未配置时正常返回unavailable，不影响ASR+帧路径。
- [ ] M4 `test_video.py/test_timeline.py`：ASR段落/帧时码对齐，跨段去重不丢尾句；frame预算未覆盖全片必须有gap；有原字幕和ASR时不混成同一原文。真实媒体外送须AUTH-2数据范围覆盖。
- [ ] `python -m unittest discover -s adapters/multimodal/tests -v` GREEN，I0接job/usage后跨边界验证，再提交。

## 6. R1/R2/R3 原生上下文

- [ ] R1 `deploy/hermes/plugins/mimi_capabilities/tests/`覆盖：无关键词的复杂任务可语义委派；说“opus”但仅要导出不重新研究；工具不可用不声称可用；用户指定DS不暗切；保留school身份签名/停止/allowlist。
- [ ] 先确定实际Hermes可用hook，RED后最小替换正则路径，候选tool schema可见性实测。`python -m unittest discover -s deploy/hermes/plugins/mimi_capabilities/tests -v` GREEN；真实模型评测是独立费用门。
- [ ] R1上下文回放包括高/低effort、128K/160K历史对照、压缩后纠正与例外；保存实际配置/样本/置信范围，不按单题胜负全局迁移。质量失败即保留原配置。
- [ ] R2 `mimi_memory/tests/`覆盖共享allowed preference可读、working scope不串、不同owner不可见、纠正revision更新、删除不被旧session再写回、无权限不得自开后台review。
- [ ] RED后实现Hermes原生provider桥接，Core写请求经现有命名接口，不直接连DB。`python -m unittest discover -s deploy/hermes/plugins/mimi_memory/tests -v` GREEN；新home+原home隔离测试，AUTH-5前不迁移真实记忆。
- [ ] R3 `test_time.py`：2026-10-05周一；跨UTC日期、DST重复/不存在时间、date-only保持日期、未知timezone拒绝或澄清。`test_calendar_port.py`只消费GC revision，未知教学周不推算。
- [ ] `python -m unittest discover -s adapters/grounding/tests -v` RED→GREEN；向工具schema描述能力，不加自然语言关键词router。

## 7. D1/D2与W0

- [ ] D1新增`test_bundle.py/test_refs.py`：两任务同12小时缓存不串、ref越scope拒绝、原件hash不变、MD每关键项可回证据；zip无路径穿越/重复文件名、未知不写成否、正文与CSV/JSONL同来源。
- [ ] RED后扩展现有research_export，兼容已有format；`python -m unittest discover -s adapters/research_export/tests -v` GREEN。真实发件需AUTH-5，不能仅凭MEDIA标签报DELIVERY_VERIFIED。
- [ ] D2在#143现有文件增视图与测试，保留重复点击互斥、expired、unknown和restart恢复。`python -m unittest discover -s deploy/hermes -p 'test_feishu_*.py' -v`；相关patcher tests需实际固定Hermes源码，缺失只说明未验证。
- [ ] #143已通过的未变功能复用原证据并标原commit；改动依赖及新增卡片须新证据。设备端U5独立测试群由用户授权，不往日常工作聊天盲发。
- [ ] W0 `test_auth.py/test_actions.py`：OAuth state/redirect校验，明确最小scope；invokable不是read；返回message_id不能标完成；permission_response永不代答；未知任务结果不重发；token刷新与轮询取消使用锁。
- [ ] RED→实现→`python -m unittest discover -s adapters/workbuddy/tests -v` GREEN；app审核与AUTH-4不通过仅阻塞W0 live。真实pilot限定用户自己建立的测试目录和本机批准，不能把自然语言“只动此目录”当技术隔离证明。

## 8. I0/I1集成与收尾

I0按协议版本分波接现有Core registry/context/jobs/usage、Hermes MCP与host-owned env loader；新增依赖仅本包必要项。所有sample config默认新功能off，旧路径可回滚。不要自动分发生产key到worker。

- [ ] `core/tests/test_expansion_integration.py`先测两任务/两owner隔离、stale attempt fence、providerusage一次记账、消息accepted与delivered分离、旧Moodle工具/IDs兼容；RED→接线→GREEN。
- [ ] 用临时Core和PG跑跨Node/Python/API-fake/MCP/export流程；真实provider与liveMonash分门，不因fake成功标上线。
- [ ] 固定RC后按[验收DAG](ACCEPTANCE.md)启动临时Luna；源码只读、各自临时目录、fixtures/命令/期望提前提供；结束交回receipt即释放会话。
- [ ] C1归并同根因FAIL，C0批准Repair Wave，Sol在指定路径修，更新RC，只使相关验收及下游失效。不让Luna边验边改。
- [ ] I1输出release matrix、原件包、基准差异、费用、授权缺口与回滚。生产deploy另走AUTH-6；不会为跑测试执行release/all。
