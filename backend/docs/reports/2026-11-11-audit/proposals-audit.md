# 固定源码提案处置审计补充

本件为固定审计原件的私有仓发布副本；对应逐文件覆盖为 [proposals-audit.json](proposals-audit.json)。下文原件中的脚本、日志和临时目录名称仍指原私有审计目录，不是本目录的同名全局库存，也不表示这些原始工件全部已发布。当前修复和部署状态只读 [NEXT](../../program/NEXT.md#current-20261111)。

固定基线为 assisthub `87671cddb7c079c09cb8582c579f01a276058ec2` 与 MGRS `6e9d634e55b00dba2bcef4a2055d775a3ccb069b`。先前发布计划固定在 Mimi-Superagent@77c853f1。日期为2026-11-11。

103个tracked docs/plans文件已逐行补读完，原余下73份full/partial已关闭内容阅读缺口。登记的architecture/contracts及MGRS正文、002–005、DECISIONS、OPEN-QUESTIONS、design0.1归档亦已完整阅读。coverage保留每文件固定ref、1-based inclusive读段及原扫描记录。此结论仅涉及本件固定文档审阅与处置，不表示全仓源码、产品或生产接受。

用户本轮提供的root进展另记为GenUI v1.1已采用、A/B/C/D已在独立genui-v11 worktree派工，02963441候选正在closure。该用户提供事实不改变87671cdd源码审阅基线，不构成候选完成/部署证据。当前部署UNKNOWN。root继续独占NEXT和原run动态状态。

## 补读后的实质裁决

- 旧E selector顺序争议已由E-DELIVERY L374–410裁决，config.py L204–207也按selector键排序。没有新的顺序二选一要用户补答。旧不兼容receipt仍拒绝，不能把canonical新安装接受扩为所有历史配置接受。
- 主LINK12 L102–117补足ChatGPT/Gemini真实DNS与MCP/Core/HTTP文本读回。L189–212补足WeChat真实原件与九图，以及独立HTML缺资源缺陷的修复replay。各自媒体/附件/当前部署边界保留。
- memory-recovery旧文L202–211指出B14最终DB路径marker缺口。876源码recovery.py L715–721已直接恢复到final target，并由_memory_outputs核对真实QUARANTINED sibling。此为源码修复观察，不重判旧FAIL，也未作本轮端到端恢复接受。
- student-ics-input L120–166的rowid假设与RC后operation_id方向保留原范围。service.py L584–608仍按key/hash和rowid高水位恢复。无当前合同PR证据时维持UNVERIFIED，不能从max检查宣称通用历史完整性。RC后方向不自动变成本轮新任务。
- MGRS 0.1仍是设计候选。002–005明确实际mimi_dependency_result/1、compiled Persona报告与完整ResultCapsule/ContextEnvelope之间的差别。D05/Q01–Q12保留原开放边界，属于规范讨论，不自动是当前产品阻塞。
- 原审计把隐私网关与TEE列作二选一缺乏依据，已撤销该虚假选择。MGRS正文L60给出近端与远期可共存路径。其他未采用候选保留设计归属，不凭本件新造撤销/采用问题。
- 原研究、D0.1 Flash验证、旧D0.2队列与冻结run不因本轮补读重新启动。后继vNext18明确承接的有效要求、现有产品未完成承诺及root当前广泛目标继续保留。完成的历史slice不替代未完成范围。

## 证据规则

本轮完成固定文档阅读与定向源码调用核对，未运行产品测试。SOURCE_INFERENCE、原日期已复现缺陷/历史接受、当前UNVERIFIED和部署UNKNOWN分开。阅读命令exit0只证明取回正文，文档勾选或测试文件存在不证明产品PASS。代码路径为权威归属，若具体caller未追完则行中保留UNVERIFIED。未来root应回到原NEXT/run/最终证据，不复制本件为第二台账。

## 条目级处置

### REPO · 私有两仓与发布晋级

**adopted**。依据为 AGENTS Repository and source promotion；归档 REPOSITORY-MODEL L3–17,25–40,46–81；NEXT 本轮行。

- 代码归属。`core/`、`adapters/`、`deploy/`、`frontend/`、`mac/`、`tools/repository_consolidation/`
- 源码/接线。源码回流已记录；incoming 是快照；434 历史引用、Wiki/历史日志/外部消费者恢复条件仍未全部闭合
- 验证版本/范围。NEXT 给定 canonical 后端3ad76227、前端21ec5945；旧恢复运行42486157679校验bundle但推送被WORKFLOW_SCOPE_REQUIRED拒绝；不是本轮重跑
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。固定导入基线90d1adc2/bb351475；独有资产及隐私审阅
- owner。root
- 下一动作。先核对尚未保全对象与新变更，再处置旧仓。现行AGENTS替代归档规则权威，归档仍提供用户决定来源。

### GEN-A · SSE退出UI编译关键路径

**adopted**。依据为 docs/plans/2026-11-07-genui-streaming-rendering.md L9–35,213–285；采用用户v1四包并明确替换旧三包；本轮root明确确认GenUI v1.1采用并派发A/B/C/D。

- 代码归属。`deploy/hermes/ui26_blocks.py`、`frontend/server/features/target_role/feature.py`
- 源码/接线。SOURCE_PRESENT旧路径；observe L211调用renderer，U01 SessionProxy L306在yield前publish；按需物化新合同未由此链证明
- 验证版本/范围。87671cdd源码观察；原计划目标设备M2、200历史、10k/50k/100k、50/200 delta/s；p95与硬结构指标均NOT_RUN
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。可信final/terminal/identity及projection键、CAS/fence
- owner。root分配四包owner，非审计worker
- 下一动作。原A/B/C/D owner与root完成02963441受影响闭包、集成与原验收断言。保留实际失败与未证明项，不因已派工或候选存在标记完成。
- root本轮事实。用户本轮提供，独立genui-v11 worktree的02963441候选正在closure。没有本审计接受结论。

### GEN-B · append/full同源增量、有序segments、局部patch

**adopted**。依据为 docs/plans/2026-11-07-genui-streaming-rendering.md L9–35,213–285；采用用户v1四包并明确替换旧三包；本轮root明确确认GenUI v1.1采用并派发A/B/C/D。

- 代码归属。`frontend/web/shared/genui-state.js`、`frontend/server/features/target_role/feature.py`
- 源码/接线。旧rebuild/extractBlocks/onChange(copy)及U13 Object.values/innerHTML截获仍在源码；新增量实现UNVERIFIED
- 验证版本/范围。87671cdd源码观察；原计划目标设备M2、200历史、10k/50k/100k、50/200 delta/s；p95与硬结构指标均NOT_RUN
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。冻结身份/dirty范围及shell插槽
- owner。root分配四包owner，非审计worker
- 下一动作。原A/B/C/D owner与root完成02963441受影响闭包、集成与原验收断言。保留实际失败与未证明项，不因已派工或候选存在标记完成。
- root本轮事实。用户本轮提供，独立genui-v11 worktree的02963441候选正在closure。没有本审计接受结论。

### GEN-C · 本地流式草稿、绝对Checklist与点击编辑屏障

**adopted**。依据为 docs/plans/2026-11-07-genui-streaming-rendering.md L9–35,213–285；采用用户v1四包并明确替换旧三包；本轮root明确确认GenUI v1.1采用并派发A/B/C/D。

- 代码归属。`frontend/web/features/gu_actions/feature.js`、`frontend/server/features/target_role/feature.py`
- 源码/接线。旧队列L58–59等待后替换stateRevision；state store仅允许actions_enabled且数字toggle；新合同未由该链证明
- 验证版本/范围。87671cdd源码观察；原计划目标设备M2、200历史、10k/50k/100k、50/200 delta/s；p95与硬结构指标均NOT_RUN
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。A/B、Core能力确认、409/UNKNOWN对账
- owner。root分配四包owner，非审计worker
- 下一动作。原A/B/C/D owner与root完成02963441受影响闭包、集成与原验收断言。保留实际失败与未证明项，不因已派工或候选存在标记完成。
- root本轮事实。用户本轮提供，独立genui-v11 worktree的02963441候选正在closure。没有本审计接受结论。

### GEN-D · 动效、App连续性、滚动与最终闭环

**adopted**。依据为 docs/plans/2026-11-07-genui-streaming-rendering.md L9–35,213–285；采用用户v1四包并明确替换旧三包；本轮root明确确认GenUI v1.1采用并派发A/B/C/D。

- 代码归属。`frontend/web/shared/genui/renderer.js`、`frontend/server/features/target_role/feature.py`
- 源码/接线。现有renderer目录存在；目标设备结构计数/延迟/文档实例连续性没有本轮实测
- 验证版本/范围。87671cdd源码观察；原计划目标设备M2、200历史、10k/50k/100k、50/200 delta/s；p95与硬结构指标均NOT_RUN
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。A/B/C配套最终候选及真实模型正常入口
- owner。root分配四包owner，非审计worker
- 下一动作。原A/B/C/D owner与root完成02963441受影响闭包、集成与原验收断言。保留实际失败与未证明项，不因已派工或候选存在标记完成。
- root本轮事实。用户本轮提供，独立genui-v11 worktree的02963441候选正在closure。没有本审计接受结论。

### GATEWAY · typed执行路由、受管进程、AGY推理

**adopted**。依据为 docs/plans/2026-11-07-execution-gateway.md L3–31,37–65；NEXT PR15。

- 代码归属。`deploy/hermes/plugins/mimi_orchestration/executor_router.py`、`deploy/hermes/plugins/mimi_orchestration/gateway.py`
- 源码/接线。start_gateway L558–585组装native/process适配器并安装ExecutorRouter；原生默认与宿主opt-in保持
- 验证版本/范围。PR15 1dd86db6/b1ac3d61历史组合；进程/Unix-socket fixture可证明生命周期合同；真实CLI/provider、OS沙箱与24h不在该局部证据
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。trusted profiles、同attempt pinning、UNKNOWN恢复
- owner。root / execution owner
- 下一动作。复用现有执行路由，按真实入口验证。不能把process退出等同业务成功。

### CTX-M · 当前query确定性记忆投影

**adopted**。依据为 prior product plan@77c853f1 2026-11-10 memory package；MGRS D08；NEXT PR17/19/20。

- 代码归属。`deploy/hermes/plugins/mimi_memory/provider.py`、`deploy/hermes/plugins/mimi_memory/projection.py`
- 源码/接线。provider _snapshot→_rebuild_prompt→select_prompt，system_prompt_block刷新完整read set；PROMPT_BUDGET=2000，Core保留事实权威
- 验证版本/范围。prior 77c853f1 记录中文拥挤、跨会话、到期/撤回/读回隔离；NEXT修复组合31fd6f75/533c2fc2；本轮未运行
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。Core当前授权快照、native provider装配
- owner。root / context owner
- 下一动作。继承已采用实现，补固定候选真实最终请求与选择质量证据。完整ContextEnvelope不据此自动采用。

### CTX-S · P6已批准Skill原生消费

**adopted**。依据为 prior product plan@77c853f1 approved skills；MGRS D08；NEXT PR17/19/20。

- 代码归属。`deploy/mimi_cli/mimi_skill_features.py`、`deploy/hermes/plugins/mimi_skills/`、`core/assisthub_core/skills_release/`
- 源码/接线。ProductRuntime L137–139 load并prepare_profiles(skill_views)，L193–199同Core release factory并bind；具体native读门本轮未全读
- 验证版本/范围。prior plan记录真实HermesDiscovery子进程发布/撤回读回，受控无模型；生产配置及实际发布仍需单独证据
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。private skills-release.json、producer OS身份、trusted scenario
- owner。root / skill owner
- 下一动作。验证实际配套安装、授权与撤回读回，禁止把存在插件等同所有profile启用。

### CTX-R · 依赖结果进入下游实际请求

**adopted**。依据为 prior product plan@77c853f1 dependency result package；MGRS integration L24–32,42–45。

- 代码归属。`deploy/hermes/plugins/mimi_orchestration/runtime.py`、`deploy/hermes/plugins/mimi_orchestration/input_adapter.py`
- 源码/接线。先验协议与prior实现记录证明有版本化输入设计；本轮仅核对gateway InputAdapter装配，未全读消费算法
- 验证版本/范围。prior plan保留消息ID冒充/输入遗漏/旧revision修复及socket矩阵；真实最终请求和语义接受分层，未新测
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。上游task/attempt/revision/result和宿主verifier
- owner。root / orchestration owner
- 下一动作。用实际最终请求包含、响应观察、具名语义检查分别证明，不以scheduled/durable代替accepted。process required-input限制保留。

### CTX-P · Persona加载身份与压缩会话连续性

**adopted**。依据为 prior product plan@77c853f1 persona package；NEXT Persona runtime/v2。

- 代码归属。`deploy/hermes/plugins/mimi_tavern/`、`deploy/hermes/persona/card.json`
- 源码/接线。已有ContextEngine；prior计划的compiled报告/同home压缩连续性已采用；人物内容另受版本选择约束
- 验证版本/范围。runtime专项fc4967a 2026-09-25与v2 dfc23130部署记录分别保留；本轮无现场或盲测
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。实际私有bundle/main差异、session与compression
- owner。root / persona owner
- 下一动作。核对实际bundle来源，补原生请求验证。不能用中性样板覆盖私有内容。

### OBS · 组织观察器原生执行hook

**adopted**。依据为 NEXT本轮observer-repair行；固定87671cdd源码。

- 代码归属。`deploy/mimi_cli/mimi_org_native_observations.py`
- 源码/接线。_native_executor L16–24已对ExecutorRouter取.native；install L152–171在原生executor上hook，_NativePort L67–72重验两层引用。旧“router无bridge”不能直接判87671cdd仍失败
- 验证版本/范围。NEXT记载旧完整内核tool-loop失败；此固定源码已有针对性修复形态，当前验证UNVERIFIED，无本轮复现
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。同一实际ProductRuntime、prepared Hermes及组织owner测试
- owner。observer-repair / root
- 下一动作。在根给定已测版本上复验旧失败断言并更新既有NEXT。源码修复存在不抹旧FAIL、不升级PASS。

### PERSONA · 角色运行架构与三窗口

**adopted**。依据为 docs/plans/2026-09-25-persona-runtime.md；LEAN_CORE persona；NEXT专项最终结果。

- 代码归属。`deploy/hermes/plugins/mimi_tavern/`、`deploy/hermes/persona/`
- 源码/接线。现有runtime，非待建；plan开头“未施工”是9月25设计时态
- 验证版本/范围。NEXT专项fc4967a有效接受；可选planner/品味提升、手机与人物v2差异不能由其覆盖 全文补读L897–1077区分E01–12结构、B0/B2固定事实行为、50轮漂移与用户品味；DM缺心理参数为N/A、不阻架构，不能补造参数。B3 planner属默认关闭可选实验，未实测收益不能当已接受。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。私有人物来源、实际profile配置
- owner。persona owner / root
- 下一动作。复用专项证据，只追尚未证明的planner收益与用户品味；不凭假设重构。

### FRUGAL · 独立比价入口、优惠、核价、盯价与渠道覆盖

**adopted**。依据为 docs/plans/2026-09-27-frugal-mimi-flight-compare.md L10–21,552–664,742–785；docs/evidence/2026-09-27-frugal-local-delivery.md。

- 代码归属。`core/assisthub_core/travel/`、`adapters/flight_compare/`、`deploy/hermes/frugal/`
- 源码/接线。FlightTools.call→CoreClient.travel→run_comparison真实源码接线；18渠道目录≠18已实现；README明确P3 discovery executor缺口，不能开flag冒充live discovery
- 验证版本/范围。历史5e415156真实PluginManager→Core socket；9829c09 Agoda supplier_quote；5849b1b真实报价卡后分页/card路由曾失败；不宣称checkout完整或所有OTA
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。逐渠道访问、quote/checkout事实、个人资格、真实watch及新渠道适配
- owner。frugal owner / root
- 下一动作。核对后续分页/卡片修复最终证据；逐渠道实现/验证剩余范围，保留未解析/访问受阻，禁止把T9变可选。

### EXP-MOODLE · 完整Moodle作业原件与日历/考勤消费者

**adopted**。依据为 docs/plans/2026-10-03-moodle-gateway/CONTROL.md L7,23–31；mimi-expansion/DELIVERY L118–281。

- 代码归属。`attendance/moodle/gateway/`、`adapters/moodle_gateway/`、`core/assisthub_core/tools/moodle_gateway.py`
- 源码/接线。canonical目录存在，历史完整链交付记录；未在本轮追完全部调用
- 验证版本/范围。2026-10-04 D015 LTI外部入口不计原件；L269–281主秘秘Core MCP bundle→export→真实交付已接受，原PDF字节与rubric核对；旧62/63缺fixture已由DELIVERY L74替代
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。当前课程/学期身份、会话、原始覆盖清单
- owner。Moodle owner / root
- 下一动作。继承具名完整包证据，不按CONTROL早段重开；仅追当前改动使其失效的节点。

### EXP-SEARCH · 搜索证据与九地区资料包

**adopted**。依据为 docs/plans/2026-10-03-mimi-expansion/DELIVERY.md 全文。

- 代码归属。`adapters/search_evidence/`
- 源码/接线。S1/S2/S3源码历史集成；初始九地区缺名单已在部署§9由PR159解决，不再机械提问
- 验证版本/范围。RC3范围及后续PR159；具体九地区内容当前未全读
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原scope及当前消费者配套
- owner。对应domain owner / root
- 下一动作。保留最终历史范围，核对本次变化后定向复验。后续具体能力未核实项为UNVERIFIED。

### EXP-MM · 百炼ASR/VL/OCR与长媒体

**adopted**。依据为 docs/plans/2026-10-03-mimi-expansion/DELIVERY.md 全文。

- 代码归属。`adapters/multimodal/`
- 源码/接线。历史filetrans/OCR已接线；不是只剩fake
- 验证版本/范围。DELIVERY L237–267合成218s长音频provider与2页OCR真实canary；#206/blob-ref和#207/pypdfium context manager原缺陷已修复部署记录
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原scope及当前消费者配套
- owner。对应domain owner / root
- 下一动作。保留最终历史范围，核对本次变化后定向复验。后续具体能力未核实项为UNVERIFIED。

### EXP-DELIVERY · 原件ZIP、大表CSV、证据卡

**adopted**。依据为 docs/plans/2026-10-03-mimi-expansion/DELIVERY.md 全文。

- 代码归属。`adapters/moodle_gateway/`、`adapters/notify/`
- 源码/接线。历史已交付；29MB分卷与WeCom20MB是不同渠道契约
- 验证版本/范围。DELIVERY L252–281 CSV桌面确认、Moodle ZIP真实收件；手机旧延期与WeCom后续确认按范围区分
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原scope及当前消费者配套
- owner。对应domain owner / root
- 下一动作。保留最终历史范围，核对本次变化后定向复验。后续具体能力未核实项为UNVERIFIED。

### EXP-NATIVE · 原生委派、时间与Core记忆

**adopted**。依据为 docs/plans/2026-10-03-mimi-expansion/DELIVERY.md 全文。

- 代码归属。`deploy/hermes/plugins/`、`adapters/`
- 源码/接线。R1/R2/R3已实现；R2旧共享迁移并未由早期代码证据授权
- 验证版本/范围。RC3 V4局部；现行记忆另见CTX-M，不把R2未启用扩大为现系统无记忆
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原scope及当前消费者配套
- owner。对应domain owner / root
- 下一动作。保留最终历史范围，核对本次变化后定向复验。后续具体能力未核实项为UNVERIFIED。

### WORKBUDDY · 可选WorkBuddy本机执行试点

**pending-decision**。依据为 docs/plans/2026-10-03-mimi-expansion/CONTROL.md L23,68；DELIVERY L131,163。

- 代码归属。`adapters/workbuddy/`
- 源码/接线。fake实现记录；OAuth/app审核与真实pilot未证明
- 验证版本/范围。RC3仅fake；当前LIVE gate UNVERIFIED
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。应用审核、OAuth read/invokable scope、目录/动作与预算
- owner。root / user
- 下一动作。先复用已有fake和申请草稿，独立工作不等待它。
- 来源确有待决时的最小问题。本轮启用已设计的WorkBuddy隔离目录试点，还是保持该可选能力未启用？启用时需明确测试目录和动作。

### LARK · 结果/进度卡与客户端验收

**adopted**。依据为 docs/plans/2026-10-02-lark-ui/CONTROL.md L1–3,59–81；expansion DELIVERY L244,256。

- 代码归属。`deploy/hermes/feishu_task_cards.py`、`deploy/hermes/feishu_result_cards.py`、`adapters/lark_status/`
- 源码/接线。已有patcher与消费；当前平台选择由WeCom决定取代旧对外入口
- 验证版本/范围。73b2368c/fc5476ae桌面交互/动态更新/恢复已接受；expansion后续CSV桌面确认；原手机延期不泛化为新所有平台待测
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。WeCom迁移、旧fallback消费者与配额
- owner。secretary owner / root
- 下一动作。保留旧能力及证据，按现有平台契约核对遗留来源导航/错误进度，不重做已接受桌面。

### WECOM · 三机器人、通知outbox、私群隔离及单次切换

**adopted**。依据为 docs/plans/2026-10-17-wecom-migration/PLAN.md D-W1…D-W8；docs/evidence/2026-10-19-wecom-final-cutover.md。

- 代码归属。`adapters/notify/`、`deploy/hermes/plugins/wecom_outbox/`、`deploy/hermes/plugins/wecom_chat_guard/`
- 源码/接线。get_notifier后端选择可见；真实消费者切换历史已记录；不照旧PLAN开头认未施工
- 验证版本/范围。66550ac60与c8376a0b/075899a5局部；手机已测批次用户确认、A10分卷上传副本重组；A9仅simulation。正常晨报/静默24h/maint码到达仍未由本轮后续证据关闭
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。当前timer回执、最新真实入站基线、已安装版本、密钥手工状态
- owner。notify/WeCom owner / root
- 下一动作。查已有后续回执，缺证据才补测。飞书出站99991403原FAIL保留，不能由配置回退PASS覆盖。

### BINANCE · WeCom原A9真实币安执行

**revoked**。依据为 WeCom final-cutover“币安线冻结，排除本轮”用户最新决定。

- 代码归属。`deploy/hermes/patch_hermes_approval.py`
- 源码/接线。仅安全协议模拟已测，不展开真实业务
- 验证版本/范围。simulation_only=true / real_executor_called=false，真实交易未验
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。用户恢复冻结线的明确决定
- owner。root / user
- 下一动作。保持原冻结，不把“所有方案处置”解释成解冻交易。

### CONVERGE · 成本、邮件阶段恢复与早报配对

**adopted**。依据为 docs/plans/2026-10-01-convergence/CONTROL+DESIGN；docs/evidence/2026-10-01-convergence-delivery.md。

- 代码归属。`adapters/usage_bridge/`、`adapters/google_sources/watch.py`、`core/assisthub_core/reconcile.py`
- 源码/接线。C1–C5有历史实现和20:28部署记录；C5本地投影≠实际闭环；结尾残留“未部署”与部署段冲突按具名对象分开
- 验证版本/范围。779492620b06-convergence schema16历史；school连带停服回归曾发生；未在本轮复验恢复；用量多profile接入已记录，不沿用结尾未计量旧时态
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。实际消费者清点、配对同一写前输入、7天有效覆盖起点
- owner。mail/usage owner / root
- 下一动作。核对最新消费者及固定测试证据，补C5接线/同输入质量比较；不得拿7天作为全局暂停。

### SUB-WRITE · 三个订阅写工具挂起

**adopted**。依据为 convergence DELIVERY 20:28部署段“用户决定已生效”，覆盖DESIGN L106原待决。

- 代码归属。`core/assisthub_core/tools/mcp_server.py`
- 源码/接线。历史tools/list=35；当前运行暴露面未由本轮查询
- 验证版本/范围。7794926历史部署读回；本轮UNVERIFIED
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。实际tools/list和后续明确决定
- owner。root
- 下一动作。先读现配置再作差异，不再泛问是否已批准挂起。

### SECURITY · S1真实验收脱敏/S2目的地与出口/S3主人CI分权

**adopted**。依据为 docs/plans/2026-10-09-incremental-security/CONTROL L5,19–31；当前用户已采用有效方案施工目标。

- 代码归属。`infra/`、`deploy/gha/`、`adapters/`
- 源码/接线。CONTROL只证明设计采用与准备入口；本轮未追完S1/S2/S3对应代码/PR最终结果
- 验证版本/范围。cabc17e3/state-vps8d382a82与#2496bb4d1d是旧基线；没有本轮网络/身份验证
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。当前PR249处置、实际管理恢复通路、可信发布身份
- owner。security/infra owner / root
- 下一动作。先查后续最终交付和消费者，按已定三包补实缺口。具体TLS上游支持UNKNOWN，不能猜选型或扩大网络写集。

### AGY-LINK · 机票规格坏链接维护

**adopted**。依据为 docs/plans/2026-10-09-agy-maintenance.md L15–17。

- 代码归属。`docs/plans/2026-09-27-frugal-mimi-flight-compare.md`
- 源码/接线。历史单行替换已完成
- 验证版本/范围。6d932385+单行替换，方案提交7db2d567；仅链接/diff范围验收
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。无产品依赖
- owner。root
- 下一动作。标记该有界文档包已处置完成，保留旧规格证据。

### AGY-LOADER · 真实patched adapter loader回归

**adopted**。依据为 docs/plans/2026-10-09-agy-loader-test-b2.md L26–39。

- 代码归属。`deploy/hermes/test_feishu_task_card_loader_integration.py`
- 源码/接线。已有合成安装loader回归，不等于真实平台设备
- 验证版本/范围。4f24bf12基线；真实patcher→临时adapter→turn state→loader，历史碰撞TypeError负控和green；本轮未重跑
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。受影响patcher变化才重验
- owner。root / test owner
- 下一动作。继承该局部完成，不能重开为未施工，也不能升级成Lark全局验收。

### HH · HostHatch等价迁移

**adopted**。依据为 docs/plans/2026-09-26-hosthatch-migration.md L265–310。

- 代码归属。`deploy/`、`infra/`、`attendance/`
- 源码/接线。旧机停写、新机激活、旧兼容链为历史已执行，初始公钥阻塞已被后续取代
- 验证版本/范围。2026-09-27实际冻结/同步/激活、GUI与Clash客户端；认证模型/消息回执/IPv6客户端原范围未验
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。任何旧writer恢复先新机停写及数据对账
- owner。root / infra owner
- 下一动作。不重开等价迁移；若需要关闭兼容旧机，先核对当前消费者并保存独有状态。

### ANTI-BASE · HY2混淆跳跃、REALITY目标与8444关闭

**adopted**。依据为 docs/plans/2026-09-26-anti-block-hardening.md L7–18。

- 代码归属。`infra/scripts/subs.py`、`infra/scripts/buildconfig.py`、`infra/scripts/infra_validation.py`
- 源码/接线。9/27选Cathay目标替代当时“偷自己”实施；HY2混淆/跳跃已有历史完成记录
- 验证版本/范围。9/26–27记录；非本轮配置验证，Shadowrocket跳跃仍需真机证据
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。客户端兼容与通知/双入站
- owner。root / infra owner
- 下一动作。复用历史已完成，不按plans索引整体已批准未施工重做。

### ANTI-REST · 自有域名REALITY、脱离代理IP订阅与独立备用

**adopted**。依据为 docs/plans/2026-09-26-anti-block-hardening.md L18–49；plans索引已批准。

- 代码归属。`infra/scripts/subs.py`、`infra/scripts/buildconfig.py`
- 源码/接线。剩余范围仍保留；订阅托管/备用服务具体提供商和购买未定，未宣称实施
- 验证版本/范围。本轮NOT_RUN；当前部署UNKNOWN
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。域名/托管方案、真实独立故障域、客户端导入
- owner。root / user / infra owner
- 下一动作。完成可做配置兼容候选，具体外部选择交用户，不能自动购买。
- 来源确有待决时的最小问题。REALITY迁移使用现有sslip域名，还是购买真实域名？原计划明确将买不买交用户决定，其他配置与备用现状先由root核实。

### VPN · 持久规则、分服务出口与容量治理

**adopted**。依据为 docs/plans/2026-11-02-vpn-repair.md L3–11,31–81,95–124；NEXT PR452记录。

- 代码归属。`infra/scripts/subs.py`、`infra/scripts/netlog.py`、`infra/scripts/buildconfig.py`
- 源码/接线。恢复包与容量治理为两批；真实纳管/配额映射未证明前不叫全局配额
- 验证版本/范围。NEXT 11/2模板/u1/netlog与Codex真实请求历史接受；Claude账号限制与其他设备仍分列
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。真实上游资源/消费者维度、Mac/VPS并用
- owner。唯一发布者root / infra owner
- 下一动作。继续已批准容量工作，先测计量维度和受控挂载点。Gatus/GOST为条件候选，未满足选型条件不盲装。

### PARALLEL · 开发侧P0–P9控制工具与真实host接线

**adopted**。依据为 docs/plans/2026-10-03-parallel-workflow-vnext/CONTROL L3–25；DELIVERY Final code delivery；engineering README。

- 代码归属。`engineering/parallel_control/`、`deploy/gha/controlled-run.sh`
- 源码/接线。库/CLI已合入；README明确外部dispatch.sh/failover不由该包修改，OBSERVE_ONLY/ADVISORY边界
- 验证版本/范围。dd7a6131历史合成F01–F18，F05原native hot handoff BLOCKED；24-run对照需预算；当前host未验
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。实际launcher/OS身份、目标guard、原run
- owner。root / host owner
- 下一动作。对照D0.3后继实际调度证据复用重叠范围，只补未闭合真实host控制；不重建第二套平台。

### D02 · 旧D0.2 R1–R7/I0施工队列

**replaced**。依据为 vNext18 CONTROL L9–13；NEXT D0.2 disposition，用户2026-10-19决定。

- 代码归属。`docs/plans/2026-10-06-release-convergence/`
- 源码/接线。旧队列10/12退役；原有效代码/要求/失败未撤销
- 验证版本/范围。D0.2裁决原基线6b6ae24c；T02/T37/T39拒绝误报；XG合成target不能叫产品E2E 补读I0全文确认A/B/C各自冻结接受、response-only1.1而source1.0/socketv1/capabilityv1保持。E全文L374–410已裁决selector-key大小写敏感词法序，166c562c fresh-install与旧不兼容receipt拒绝已接受，原unsorted选择不再待用户决定。E L499–540 Linux安装Student组合保留旧失败及count修复，Core+Lark后续仅source-ready，不能当完整D08恢复接受。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。现行vNext18原账本
- owner。root / original C0
- 下一动作。旧46文件逐文件保留来源归类，后继能力按VN条目核对，不启动旧初始队列。

### VN-S01 · 状态入口与证据

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`docs/program/NEXT.md`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。无
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-S02 · 人物卡CI负控

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`deploy/hermes/persona/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。无
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-S03 · LINK12测试注册

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`.github/scripts/run_required_tests.py`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B01 · Mail checkpoint fence与stop/drain

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/google_sources/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。宿主fork/signal合同
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B02 · Python/Node spool恢复

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/spool-node/spool.mjs`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B01，必须同步attendance/moodle/lean_spool.mjs
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B03+B04 · Memory guard与真实host联合

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`core/assisthub_core/memory_service.py`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。联合接受，不能拆开解除guard
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B05 · MM处理授权与结果释放

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/multimodal/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。可信processing授权，不提升read票据
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B06 · Calendar身份/GET对账/If-Match

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/gcal_projection/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。当前account/host、412与手工编辑
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B07 · ICS五维身份原生入口

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`core/assisthub_core/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。native→signed broker→Core
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B08 · 十二来源LINK12整合

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/link_intake/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。PR298既有实现，不能重造
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B09 · DNS至body绝对deadline

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/link_intake/fetch.py`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08 fetch ownership交接
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B10 · typed evidence与fresh consent

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/share_intake/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08，Core I0接线
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B11 · manual School真实消费者

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/secretary_school/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B07+B10
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B12 · document/PDF/image至School

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/secretary_school/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B05+B07+B10
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B13 · export/publish/delivery授权与恢复

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`adapters/share_intake/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08+B10，真实authority/receipt/GC
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B14 · 完整跨域恢复

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`deploy/mimi_cli/recovery.py`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B01+B02+B03/B04+B05+B06+B10+B13
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### VN-B15 · 安装物/Hermes/update生命周期

**adopted**。依据为 docs/plans/2026-10-18-vnext18/CONTROL.md L9–13,23–159；原run codex/vnext18-c0-20261018:work/vnext18/STATE.json。

- 代码归属。`deploy/mimi_cli/`
- 源码/接线。该项被明确采用。路径为合同归属候选，未逐项完整源码/调用审计，SOURCE_PRESENT细分及当前wired状态UNVERIFIED
- 验证版本/范围。固定34项原矩阵、8组G、4组XG、7CLI、LINK12 main/link 24通路不得删；本轮均NOT_RUN；历史S01/S02/B01/B14合并记录仅属于其scope
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B07+B11+B12+B14
- owner。原run owner由root从原STATE读取，本报告不另任命
- 下一动作。root回原账本取下一未证明动作和有效最终证据，按当前源码补缺并部署已采用有效工作，禁止因旧标签重开整run。

### D03 · D0.3 36责任线的产品与调度范围

**adopted**。依据为 NEXT D0.3章节；2026-10-28-d03-enterprise/DISPATCH L3–70；当前AGENTS routing优先。

- 代码归属。`research/research-os/`、`core/`、`frontend/`、`deploy/`
- 源码/接线。调度原型已由NEXT V58/PR38接受；业务包并不由调度COMPLETE自动接受
- 验证版本/范围。NEXT保留finance六控制场景与Linux Core/School、schema41、UI42局部；真实provider/客户/生产另列；不重开被用户接受的调度目标
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原D0.3 run/owner/期限/预算，固定CONTROL/RUNTIME/PARALLEL原件
- owner。original C0 / root
- 下一动作。原run合同保留，不因固定指南正文重新派36项或重启期限。当前root广泛目标按有效未完成承诺继续；业务/浏览器/MLRA/ASR/客户与生产各自回原run证据裁决。

### DEADLINE · Deadline独立对象、事件证据关系与等待闭环

**adopted**。依据为 plans README L45、LEAN_CORE Business semantics。

- 代码归属。`core/assisthub_core/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。原需求的Deadline语义保留；D0.1 DESIGN L140及D0.2 thin Case明确本轮不新建全局Deadline引擎，Task/Event规范字段表达多个截止。按现有消费者补真实缺口，不从旧索引字样派新引擎任务。

### SEMIFIXED · SEMI_FIXED移动提案显式流程

**adopted**。依据为 plans README L46、LEAN_CORE Scheduling。

- 代码归属。`core/assisthub_core/scheduling.py`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### SENT-WAIT · 已发邮件未回复形成waiting与Gmail草稿

**adopted**。依据为 plans README L47，继承旧NEXT §5。

- 代码归属。`adapters/google_sources/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### FOLLOWUP · P2跟进草稿与具名批准

**adopted**。依据为 plans README L48、LEAN_CORE P2。

- 代码归属。`core/assisthub_core/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### USAGE · 全部真实生产方直报与价格确认

**adopted**。依据为 plans README L50，CONVERGE部署段优先旧末段。

- 代码归属。`adapters/usage_bridge/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### DOM-RESEARCH · 科研证据与工程履历

**adopted**。依据为 plans README L52、CAPABILITY_COVERAGE AH030–044。

- 代码归属。`research/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### DOM-STUDENT · 校务截止/证件出行与签证

**adopted**。依据为 plans README L52、CAPABILITY_COVERAGE AH047–052。

- 代码归属。`adapters/secretary_school/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### DOM-HEALTH · 医疗报告/用药/复查材料

**adopted**。依据为 plans README L52、CAPABILITY_COVERAGE AH053–058。

- 代码归属。`core/assisthub_core/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### DOM-FINANCE · 账单导入/去重/多币种/现金流

**adopted**。依据为 plans README L52、CAPABILITY_COVERAGE AH059–065。

- 代码归属。`core/assisthub_core/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### DOM-SUBS · 订阅资产/续费/基础设施到期

**adopted**。依据为 plans README L52、CAPABILITY_COVERAGE AH066–069,110。

- 代码归属。`core/assisthub_core/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### INFRA-SOURCE · VPS部署源切到assisthub/infra

**adopted**。依据为 pending-decisions L16；plans README L53。

- 代码归属。`infra/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### INFRA-DEVICE · u2/HY2实际设备验收

**adopted**。依据为 plans README L53；anti-block L14,39。

- 代码归属。`infra/`
- 源码/接线。已采用需求保留。此路径为领域归属，未逐项遍历实现/调用方，当前细粒度实现与wired为UNVERIFIED，不能写未实现
- 验证版本/范围。原NEXT旧条目只描述原日期；本轮未复验相应业务；参照下方全文件覆盖限制
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原run/消费者与后续有效证据
- owner。root读取现有domain owner
- 下一动作。在既有NEXT对应事项合并事实，先读最终交付及真实代码再补缺；不能因功能目录存在判整项完成，也不能当作可选优化搁置。

### LEGACY · 旧PG/API/bridge与shadow退役

**pending-decision**。依据为 plans README L49；convergence DESIGN L105–110、C6 census。

- 代码归属。`ops/`
- 源码/接线。这是来源明确列出的选择，未在本轮找到其后续正式取代决定；当前状态UNKNOWN
- 验证版本/范围。NOT_RUN；先核对后续决定/当前消费者才能提问
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。独有资产恢复、业务消费者、后续授权
- owner。root / user
- 下一动作。root先核对后续已作决定，再只对仍互斥项提出该最小问题，不在审计中默认选择。
- 来源确有待决时的最小问题。旧API与shadow分别选择保留兼容，还是消费者清零后分阶段停用？须以当前调用/回滚清点结果分别裁决。

### WHATSAPP · WhatsApp接收/重连修复后启用

**pending-decision**。依据为 plans README L51；LEAN_CORE upstream ACK limitation。

- 代码归属。`adapters/`
- 源码/接线。这是来源明确列出的选择，未在本轮找到其后续正式取代决定；当前状态UNKNOWN
- 验证版本/范围。NOT_RUN；先核对后续决定/当前消费者才能提问
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。独有资产恢复、业务消费者、后续授权
- owner。root / user
- 下一动作。root先核对后续已作决定，再只对仍互斥项提出该最小问题，不在审计中默认选择。
- 来源确有待决时的最小问题。接收/重连修复验证后重新启用WhatsApp，还是继续保持停用？未决定停用不等于撤销AH-002/003。

### SECOND-MAIL · 第二邮箱自动对账

**pending-decision**。依据为 convergence DESIGN L108。

- 代码归属。`adapters/google_sources/`
- 源码/接线。这是来源明确列出的选择，未在本轮找到其后续正式取代决定；当前状态UNKNOWN
- 验证版本/范围。NOT_RUN；先核对后续决定/当前消费者才能提问
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。独有资产恢复、业务消费者、后续授权
- owner。root / user
- 下一动作。root先核对后续已作决定，再只对仍互斥项提出该最小问题，不在审计中默认选择。
- 来源确有待决时的最小问题。在已有账号授权可复用范围启用第二邮箱对账，还是继续只处理现有邮箱？先核对账号/scope缺口。

### OLD-BRANCH · 删除已合入旧远端分支

**pending-decision**。依据为 pending-decisions L15。

- 代码归属。`tools/repository_consolidation/`
- 源码/接线。这是来源明确列出的选择，未在本轮找到其后续正式取代决定；当前状态UNKNOWN
- 验证版本/范围。NOT_RUN；先核对后续决定/当前消费者才能提问
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。独有资产恢复、业务消费者、后续授权
- owner。root / user
- 下一动作。root先核对后续已作决定，再只对仍互斥项提出该最小问题，不在审计中默认选择。
- 来源确有待决时的最小问题。核实每个head仍可从main找回后删除旧远端分支，还是保留这些分支？

### LOCAL-B0 · 无远端本地runcaihub B0的独有41文件

**pending-decision**。依据为 pending-decisions L16。

- 代码归属。`tools/repository_consolidation/`
- 源码/接线。这是来源明确列出的选择，未在本轮找到其后续正式取代决定；当前状态UNKNOWN
- 验证版本/范围。NOT_RUN；先核对后续决定/当前消费者才能提问
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。独有资产恢复、业务消费者、后续授权
- owner。root / user
- 下一动作。root先核对后续已作决定，再只对仍互斥项提出该最小问题，不在审计中默认选择。
- 来源确有待决时的最小问题。脱敏后以archive引用保全B0，还是仅保留现有本地副本？当前是否仍独有须先核对。

### CHECKOUTS · 旧本地checkout清理

**pending-decision**。依据为 pending-decisions L17。

- 代码归属。`tools/repository_consolidation/`
- 源码/接线。这是来源明确列出的选择，未在本轮找到其后续正式取代决定；当前状态UNKNOWN
- 验证版本/范围。NOT_RUN；先核对后续决定/当前消费者才能提问
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。独有资产恢复、业务消费者、后续授权
- owner。root / user
- 下一动作。root先核对后续已作决定，再只对仍互斥项提出该最小问题，不在审计中默认选择。
- 来源确有待决时的最小问题。保全并切换全部部署消费者后删除旧checkout，还是保留本地归档？

### AH037 · RA岗位监测

**revoked**。依据为 CAPABILITY_COVERAGE L3与AH-037行，用户明确退役。

- 代码归属。`docs/architecture/CAPABILITY_COVERAGE.md`
- 源码/接线。保留原要求与退役出处，不开启新实现
- 验证版本/范围。仅需求处置，不是测试结果
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。无
- owner。root
- 下一动作。从有效施工范围排除，保留历史及独有资料。

### LINK-CHATGPT · ChatGPT exact capture与全文导出

**adopted**。依据为 docs/plans/2026-10-13-link12.md L36–100。

- 代码归属。`adapters/link_intake/providers/chatgpt.py`
- 源码/接线。固定来源在canonical源码库存存在；除明确调用读证据外逐入口wired/配置仍UNVERIFIED
- 验证版本/范围。主计划L102–117 ba197484真实DNS，ChatGPT GET与Gemini POST，经MCP/daemon/Core/签名HTTP读回，原件SHA及消息首尾/计数匹配；各文本scope通过，ChatGPT图缺失、Gemini附件/媒体UNKNOWN，整体partial。原fixture DNS无效live记录保留。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08/B09/B10/B13、真实transport与当前授权、原source stop条件
- owner。original LINK12/domain owner / root
- 下一动作。保留每来源独立partial/unknown与原attempt，核对后续最终证据及真实调用；按已有有效计划补缺，禁止换ID盲重试或把所有来源并为通过。

### LINK-AI · Gemini/Claude公开快照

**adopted**。依据为 docs/plans/2026-10-13-link12-ai.md L7–38。

- 代码归属。`adapters/link_intake/providers/gemini.py`
- 源码/接线。固定来源在canonical源码库存存在；除明确调用读证据外逐入口wired/配置仍UNVERIFIED
- 验证版本/范围。Gemini两个匿名wire叶子读取可复用原SHA；Claude snapshot403未取得原件；Canvas/Artifact渲染/附件完整性未证。 本轮没有网络请求/测试。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08/B09/B10/B13、真实transport与当前授权、原source stop条件
- owner。original LINK12/domain owner / root
- 下一动作。保留每来源独立partial/unknown与原attempt，核对后续最终证据及真实调用；按已有有效计划补缺，禁止换ID盲重试或把所有来源并为通过。

### LINK-MEDIA · 媒体字节、声轨、时长与完整decode

**adopted**。依据为 docs/plans/2026-10-13-link12-media.md L12–72；主计划L304–366。

- 代码归属。`adapters/link_intake/media_backend.py`
- 源码/接线。固定来源在canonical源码库存存在；除明确调用读证据外逐入口wired/配置仍UNVERIFIED
- 验证版本/范围。D006最终ffprobe/30s失败保留；0835cf25受控AV与真实旧Bili字节replay完成Core/adopt/HTTP/full decode，仅selected media完整、subtitle unknown/overall partial。 本轮没有网络请求/测试。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08/B09/B10/B13、真实transport与当前授权、原source stop条件
- owner。original LINK12/domain owner / root
- 下一动作。保留每来源独立partial/unknown与原attempt，核对后续最终证据及真实调用；按已有有效计划补缺，禁止换ID盲重试或把所有来源并为通过。

### LINK-DOUYIN · 抖音公开detail/guest取件

**adopted**。依据为 docs/plans/2026-10-13-link12-douyin.md L65–170。

- 代码归属。`adapters/link_intake/douyin_backend.py`
- 源码/接线。固定来源在canonical源码库存存在；除明确调用读证据外逐入口wired/配置仍UNVERIFIED
- 验证版本/范围。bfe92010 repaired jar一次正常page，仅__ac_nonce被拒，guest字段缺失，detail GET0/media0；local inode/cookie修复不证明旧live UNKNOWN根因。当前host有public_guest opt-in装配，live仍UNVERIFIED。 本轮没有网络请求/测试。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08/B09/B10/B13、真实transport与当前授权、原source stop条件
- owner。original LINK12/domain owner / root
- 下一动作。保留每来源独立partial/unknown与原attempt，核对后续最终证据及真实调用；按已有有效计划补缺，禁止换ID盲重试或把所有来源并为通过。

### LINK-AV · Bili/Youtube/Instagram字幕与图文辅助

**adopted**。依据为 docs/plans/2026-10-13-link12-av-aux.md；主计划L304–366。

- 代码归属。`adapters/link_intake/auxiliary_capture.py`
- 源码/接线。固定来源在canonical源码库存存在；除明确调用读证据外逐入口wired/配置仍UNVERIFIED
- 验证版本/范围。叶子全文L113–207明确旧Bili opus412、IG200无matching payload/因果UNKNOWN、YT sign-in拒绝。e302e8ca后修复IG source-SHA/候选绑定、未知Opus节点、惰性LaTeX、selected-P证据与字幕转义。主计划0835cf25补共享集成和旧Bili真实字节Core/HTTP/full-decode replay，当前原生字幕/opus/IG成功与生产仍UNKNOWN。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08/B09/B10/B13、真实transport与当前授权、原source stop条件
- owner。original LINK12/domain owner / root
- 下一动作。保留每来源独立partial/unknown与原attempt，核对后续最终证据及真实调用；按已有有效计划补缺，禁止换ID盲重试或把所有来源并为通过。

### LINK-CONTENT · 微信公众号/小红书原文

**adopted**。依据为 docs/plans/2026-10-13-link12-content.md。

- 代码归属。`adapters/link_intake/`
- 源码/接线。content叶子与主计划已全文补读。主计划D009已完成同capture解析→Core adoption→ZIP/HTTP接线，当前安装配置仍UNKNOWN。
- 验证版本/范围。95d853c8在02:34UTC以真实DNS取得WeChat页面与9图，实际MCP/daemon/Core/签名HTTP读回，文本/图完整、附件UNKNOWN。独立HTML资源缺失为原已复现PRODUCT_DEFECT，8bd459cf修复后零外网replay核对ZIP资源与9图SHA。XHS匿名/token/LivePhoto及真实Lark仍未证。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08/B09/B10/B13、真实transport与当前授权、原source stop条件
- owner。original LINK12/domain owner / root
- 下一动作。保留每来源独立partial/unknown与原attempt，核对后续最终证据及真实调用；按已有有效计划补缺，禁止换ID盲重试或把所有来源并为通过。

### LINK-SOCIAL · X/Reddit原文与离线Article

**adopted**。依据为 docs/plans/2026-10-13-link12-social-content.md；主计划L268–302。

- 代码归属。`adapters/link_intake/x_content.py`
- 源码/接线。固定来源在canonical源码库存存在；除明确调用读证据外逐入口wired/配置仍UNVERIFIED
- 验证版本/范围。主计划NASA eabbb1b9官方embed经真实DNS/GET/Core/签名HTTP五附件读回，text完整、media unknown、overall partial；Reddit评论loaded_snapshot与more未展开不证明全帖。 本轮没有网络请求/测试。 叶子全文L144–191保留0cdf04da曾因URL/TWEET-ID插值泄露与完整性误报被拒绝；后继限制投影/asset白名单、unknown实体partial与source-child容器修复有定向证据。旧失败不被NASA文本成功抹去。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08/B09/B10/B13、真实transport与当前授权、原source stop条件
- owner。original LINK12/domain owner / root
- 下一动作。保留每来源独立partial/unknown与原attempt，核对后续最终证据及真实调用；按已有有效计划补缺，禁止换ID盲重试或把所有来源并为通过。

### LINK-X-OPT · X FxEmbed结构化优先与原件

**adopted**。依据为 docs/plans/2026-10-13-link12-x-opt.md L71–79；固定源码link_host L171–174,705–706。

- 代码归属。`adapters/share_intake/link_host.py`
- 源码/接线。固定来源在canonical源码库存存在；除明确调用读证据外逐入口wired/配置仍UNVERIFIED
- 验证版本/范围。旧7a8ffc55未接线已被876源码事实取代，fxembed host默认与leaf enum都有；Article/thread闭合、新鲜media和Core readback不由枚举证明。 本轮没有网络请求/测试。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08/B09/B10/B13、真实transport与当前授权、原source stop条件
- owner。original LINK12/domain owner / root
- 下一动作。保留每来源独立partial/unknown与原attempt，核对后续最终证据及真实调用；按已有有效计划补缺，禁止换ID盲重试或把所有来源并为通过。

### LINK-DISK · 磁盘耗尽WIP保存与AV恢复

**adopted**。依据为 docs/plans/2026-10-13-link12-disk-checkpoint.md；主计划L304–366。

- 代码归属。`adapters/share_intake/av_content.py`
- 源码/接线。固定来源在canonical源码库存存在；除明确调用读证据外逐入口wired/配置仍UNVERIFIED
- 验证版本/范围。57MiB旧事故checkpoint为历史，后续0835cf25恢复已记录；不能据旧checkpoint宣称本机仍缺磁盘或AV从未接线。 本轮没有网络请求/测试。
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。B08/B09/B10/B13、真实transport与当前授权、原source stop条件
- owner。original LINK12/domain owner / root
- 下一动作。保留每来源独立partial/unknown与原attempt，核对后续最终证据及真实调用；按已有有效计划补缺，禁止换ID盲重试或把所有来源并为通过。

### MGRS-CONFIRMED · MGRS为Mimi内部治理协议、公开讨论与Hermes底座

**adopted**。依据为 MGRS@6e9d634 docs/DECISIONS D01/D02/D03/D06–D15，D04范围认可。

- 代码归属。`deploy/mimi_cli/mimi_product_runtime.py`、`deploy/hermes/plugins/`、`core/`
- 源码/接线。协议说明仓已存在；D06公开归档完成。执行仍由现有Hermes/Core/P6/Workshop，MGRS无第二runtime
- 验证版本/范围。MGRS sources 2026-11-11-integration指77c853f1与后续31fd6f75局部；公开文档检查不等于符合性或产品部署
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。真实产品合同及证据、每项具体采用决定
- owner。root / docs owner
- 下一动作。保留技术说明分层，源码变化时同步精确边界，不以D15自主性推导验收目标任意修改权。

### MGRS-Q01 · C0内部验证调整权

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q01；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。哪些内部检查可自主调整；什么变化构成用户目标的实质降低；由谁授权？

### MGRS-Q02 · 轻量/完整路径

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q02；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。哪些任务需要持久合同、独立复核；普通聊天如何不承担不必要的流程成本？

### MGRS-Q03 · 最终上下文装配权

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q03；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。MemoryProvider、Persona、任务输入与 Hermes 谁负责预算、去重和最终校验？

### MGRS-Q04 · 必需内容超预算

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q04；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。记忆块、任务约束、Skill 正文如何分配；必需内容超出预算时怎样处理？

### MGRS-Q05 · 团队语义验收

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q05；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。请求包含和模型响应之外，哪些内容用测试、原件核对或主控判断接受？

### MGRS-Q06 · Skill自主晋级

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q06；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。纯提示词、用户主动安装、脚本技能、自动生成候选的不同晋级成本？

### MGRS-Q07 · Profile共享

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q07；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。哪些稳定偏好可共享，哪些项目状态或私人资料必须隔离，写入权怎么分配？

### MGRS-Q08 · Persona切面

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q08；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。同一个人格怎样跨场景保持连续；自然表达和任务事实如何分开验证？

### MGRS-Q09 · 单宿主生命周期

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q09；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。UI 退出、睡眠、断网与系统重启时，已接任务的具体存续与恢复政策？

### MGRS-Q10 · 重复组件归属

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q10；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。通知、技能发布、缓存、压缩、调度等组件的唯一写入和输出归属？

### MGRS-Q11 · 符合性与性能

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q11；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。必须遵守、建议优化、按需启用怎样区分；测试集与通过条件怎样定？

### MGRS-Q12 · 公开与许可

**pending-decision**。依据为 MGRS docs/OPEN-QUESTIONS Q12；DECISIONS D04/D05/D15保留未定边界；完整002–005正文已补读，Q边界未被候选实现自动解决。

- 代码归属。`MGRS/docs/OPEN-QUESTIONS.md`
- 源码/接线。开放规范边界，现有具体代码行为不是用户自动采用所有候选的证据
- 验证版本/范围。设计0.1与产品当前实现分别记录，本轮未做符合性测试
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。先查后续任务决定是否已明确解决该具体边界
- owner。root / user
- 下一动作。仅保留原协议开放问题。当前已采用的CTX/GenUI等工作继续，若具体未定边界影响实际合同才提出原问题，不新增管理Agent或通用方案选择。
- 来源确有待决时的最小问题。规范仓已公开；仍待定：可提供哪些脱敏材料、哪些源码/测试能公开、许可条款？

### MGRS-CAND-ENVELOPE · 完整ContextEnvelope宿主审计结构

**pending-decision**。依据为 MGRS archive/2026-11-07/docs/plans/2026-11-07-mgrs-native-governance.md archive设计§4 L65–139。

- 代码归属。`deploy/mimi_cli/`、`deploy/hermes/plugins/`
- 源码/接线。DESIGN_CANDIDATE。本轮明确采用的子集仅见CTX-M/S/R/P；不能据设计标题或规范must将整套P0–P4晋级实施
- 验证版本/范围。archive基线a8c5bd8a/Hermes c07501ec，非876当前运行；现行边界UNVERIFIED
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。具体采用范围与已有owner，保持唯一事实权威
- owner。root / user
- 下一动作。保留为未获具体采用依据的设计候选，root按广泛目标逐项判其有效性与已有实施子集。没有实施选择证据不默认采用，也不制造必须先问用户的新产品选择。

### MGRS-CAND-CAPSULE · ResultCapsule规范投影

**pending-decision**。依据为 MGRS archive/2026-11-07/docs/plans/2026-11-07-mgrs-native-governance.md archive设计§5 L141–179。

- 代码归属。`deploy/mimi_cli/`、`deploy/hermes/plugins/`
- 源码/接线。DESIGN_CANDIDATE。本轮明确采用的子集仅见CTX-M/S/R/P；不能据设计标题或规范must将整套P0–P4晋级实施
- 验证版本/范围。archive基线a8c5bd8a/Hermes c07501ec，非876当前运行；现行边界UNVERIFIED
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。具体采用范围与已有owner，保持唯一事实权威
- owner。root / user
- 下一动作。保留为未获具体采用依据的设计候选，root按广泛目标逐项判其有效性与已有实施子集。没有实施选择证据不默认采用，也不制造必须先问用户的新产品选择。

### MGRS-CAND-SKILL-FAMILIES · 探索/表达/交付三族原生Skill

**pending-decision**。依据为 MGRS archive/2026-11-07/docs/plans/2026-11-07-mgrs-native-governance.md archive设计§8 L213–229。

- 代码归属。`deploy/mimi_cli/`、`deploy/hermes/plugins/`
- 源码/接线。DESIGN_CANDIDATE。本轮明确采用的子集仅见CTX-M/S/R/P；不能据设计标题或规范must将整套P0–P4晋级实施
- 验证版本/范围。archive基线a8c5bd8a/Hermes c07501ec，非876当前运行；现行边界UNVERIFIED
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。具体采用范围与已有owner，保持唯一事实权威
- owner。root / user
- 下一动作。保留为未获具体采用依据的设计候选，root按广泛目标逐项判其有效性与已有实施子集。没有实施选择证据不默认采用，也不制造必须先问用户的新产品选择。

### MGRS-CAND-PERSONA-EXP · Persona概率门、表达检索与新输出策略

**pending-decision**。依据为 MGRS archive/2026-11-07/docs/plans/2026-11-07-mgrs-native-governance.md prior release plan Results的further behavior changes；archive P3。

- 代码归属。`deploy/mimi_cli/`、`deploy/hermes/plugins/`
- 源码/接线。DESIGN_CANDIDATE。本轮明确采用的子集仅见CTX-M/S/R/P；不能据设计标题或规范must将整套P0–P4晋级实施
- 验证版本/范围。archive基线a8c5bd8a/Hermes c07501ec，非876当前运行；现行边界UNVERIFIED
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。具体采用范围与已有owner，保持唯一事实权威
- owner。root / user
- 下一动作。保留为未获具体采用依据的设计候选，root按广泛目标逐项判其有效性与已有实施子集。没有实施选择证据不默认采用，也不制造必须先问用户的新产品选择。

### MGRS-CAND-LONGRUN · 设计0.1的24h单宿主正式符合性

**pending-decision**。依据为 MGRS archive/2026-11-07/docs/plans/2026-11-07-mgrs-native-governance.md archive P4 L302与§11。

- 代码归属。`deploy/mimi_cli/`、`deploy/hermes/plugins/`
- 源码/接线。DESIGN_CANDIDATE。本轮明确采用的子集仅见CTX-M/S/R/P；不能据设计标题或规范must将整套P0–P4晋级实施
- 验证版本/范围。archive基线a8c5bd8a/Hermes c07501ec，非876当前运行；现行边界UNVERIFIED
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。具体采用范围与已有owner，保持唯一事实权威
- owner。root / user
- 下一动作。保留为未获具体采用依据的设计候选，root按广泛目标逐项判其有效性与已有实施子集。没有实施选择证据不默认采用，也不制造必须先问用户的新产品选择。

### POST-RC5 · 广泛工具检索与Persona内容减法

**adopted**。依据为 prior release plan@77c853f1 Scope明确用户deferred broad tool retrieval/persona-content subtraction until after RC5。

- 代码归属。`deploy/hermes/plugins/mimi_tavern/`、`deploy/mimi_cli/`
- 源码/接线。已采用延期顺序；不是撤销。RC5完成未由prior证据证明
- 验证版本/范围。prior 77c853f1明确RC5 completion not evidenced；当前root后续证明UNKNOWN
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。原RC5完成条件与实际验收
- owner。root
- 下一动作。核对RC5是否已完成，满足依赖后继续既有工作。该延期只覆盖具名两项，不能推广为所有未实现提案延期。

### OFFICIAL · 官方DeepSeek首版默认与派生profile迁移

**adopted**。依据为 NEXT本轮官方API行，既有首版DeepSeek Flash决定。

- 代码归属。`deploy/mimi_cli/config.py`、`mac/`
- 源码/接线。NEXT记录候选首次配置为空、旧derived profile保留；VPS主控/Worker已有官方配置。并行provider-implementation候选不属于87671cdd审阅对象
- 验证版本/范围。root给定11/11 01:41+08官方endpoint读回及已安装隔离A→C真实canary；不扩大到新安装默认或其他profile
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。官方配置与明确BYOK保留、mac导入与既有profile迁移
- owner。provider-implementation / root
- 下一动作。按已采用决定完成新安装和派生迁移，验证请求实际endpoint与身份；不让旧第三方配置意外覆盖选择。

### UI26 · UI26现有前后端工程范围与候选修复

**adopted**。依据为 NEXT当前结论及最终UI26接受链接；本轮单一开发源回流行。

- 代码归属。`frontend/`、`core/`、`deploy/hermes/`
- 源码/接线。UI26前后端已按原有范围接受，不重判为从未接通；本轮frontend-repair及release-tooling修复候选不在固定876审计范围
- 验证版本/范围。原接受后端12b54a99与前端7940c2f9；当前配套候选与安装需独立验证，原四任务精确B回复FAIL仍保留
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。最终配套前后端、实际Hermes与安装路径映射
- owner。frontend-repair / release-tooling / root
- 下一动作。继承未变有效证据，修复当前注册/安装/fixture差异并对受影响闭包和最终正常入口验收。

### PRIVACY-DIRECTION · BYOK与中心隐私服务、零访问推理目标

**adopted**。依据为 NEXT Issue411设计归档；MGRS D10；AGENTS隐私baseline。

- 代码归属。`deploy/`、`core/`
- 源码/接线。目标方向已记录，未证明TEE/零访问实现；普通加密或API脱敏不能升级为零访问保证
- 验证版本/范围。仅设计与已授权风险baseline，生产安全结论UNKNOWN
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。具体技术路线与可信算力/密钥管理合同
- owner。root / user
- 下一动作。按已授权施工继续，不将理论风险变全局停工；具体实现路线单独处置。

### PRIVACY-MECHANISM · 零访问路线的具体实施合同尚待确定

**pending-decision**。依据为 NEXT Issue411为DESIGN_ONLY；MGRS D10路径尚待证。

- 代码归属。`deploy/`
- 源码/接线。MGRS正文L60明确近端网关脱敏、远期TEE路径，两者可分期共存，原审计将其列为二选一没有依据，现撤销该虚假选择。
- 验证版本/范围。没有具名候选/实测
- 当前部署。UNKNOWN，历史部署只归原版本/环境/日期。
- 依赖。算力端支持、密钥持有者与威胁模型
- owner。root / user
- 下一动作。保留已采用隐私方向，具体工程切片需root对照Issue411原文与后续采用依据确定。未实测不声称零访问，不以此阻塞已授权独立工作。

## 全部tracked plans内容覆盖

| 文件 | 固定ref | 已读行段 | 处置关联 |
|---|---|---|---|
| `docs/plans/2026-09-25-persona-runtime.md` | 87671cdd | 1–1319 | PERSONA |
| `docs/plans/2026-09-26-anti-block-hardening.md` | 87671cdd | 1–49 | ANTI-BASE,ANTI-REST |
| `docs/plans/2026-09-26-hosthatch-migration.md` | 87671cdd | 1–310 | HH |
| `docs/plans/2026-09-27-frugal-mimi-flight-compare.md` | 87671cdd | 1–817 | FRUGAL |
| `docs/plans/2026-10-01-convergence/CONTROL.md` | 87671cdd | 1–136,18–73 | CONVERGE,SUB-WRITE,LEGACY,SECOND-MAIL |
| `docs/plans/2026-10-01-convergence/DESIGN.md` | 87671cdd | 1–100,101–126 | CONVERGE,SUB-WRITE,LEGACY,SECOND-MAIL |
| `docs/plans/2026-10-01-convergence/IMPLEMENTATION.md` | 87671cdd | 1–216 | CONVERGE,SUB-WRITE,LEGACY,SECOND-MAIL |
| `docs/plans/2026-10-02-lark-ui/CONTROL.md` | 87671cdd | 1–81 | LARK |
| `docs/plans/2026-10-02-lark-ui/IMPLEMENTATION.md` | 87671cdd | 1–159 | LARK |
| `docs/plans/2026-10-02-lark-ui/VISUAL_SPEC.md` | 87671cdd | 1–246 | LARK |
| `docs/plans/2026-10-03-mimi-expansion/ACCEPTANCE.md` | 87671cdd | 1–86 | EXP-MOODLE,EXP-SEARCH,EXP-MM,EXP-DELIVERY,EXP-NATIVE,WORKBUDDY |
| `docs/plans/2026-10-03-mimi-expansion/CONTROL.md` | 87671cdd | 1–72 | EXP-MOODLE,EXP-SEARCH,EXP-MM,EXP-DELIVERY,EXP-NATIVE,WORKBUDDY |
| `docs/plans/2026-10-03-mimi-expansion/DELIVERY.md` | 87671cdd | 1–281 | EXP-MOODLE,EXP-SEARCH,EXP-MM,EXP-DELIVERY,EXP-NATIVE,WORKBUDDY |
| `docs/plans/2026-10-03-mimi-expansion/DESIGN.md` | 87671cdd | 1–100 | EXP-MOODLE,EXP-SEARCH,EXP-MM,EXP-DELIVERY,EXP-NATIVE,WORKBUDDY |
| `docs/plans/2026-10-03-mimi-expansion/IMPLEMENTATION.md` | 87671cdd | 1–139 | EXP-MOODLE,EXP-SEARCH,EXP-MM,EXP-DELIVERY,EXP-NATIVE,WORKBUDDY |
| `docs/plans/2026-10-03-mimi-expansion/MASTER_PROMPT.txt` | 87671cdd | 1–25 | EXP-MOODLE,EXP-SEARCH,EXP-MM,EXP-DELIVERY,EXP-NATIVE,WORKBUDDY |
| `docs/plans/2026-10-03-mimi-expansion/PROVIDERS_AUTH.md` | 87671cdd | 1–69 | EXP-MOODLE,EXP-SEARCH,EXP-MM,EXP-DELIVERY,EXP-NATIVE,WORKBUDDY |
| `docs/plans/2026-10-03-mimi-expansion/SOURCES.md` | 87671cdd | 1–45 | EXP-MOODLE,EXP-SEARCH,EXP-MM,EXP-DELIVERY,EXP-NATIVE,WORKBUDDY |
| `docs/plans/2026-10-03-moodle-gateway/ACCEPTANCE.md` | 87671cdd | 1–64 | EXP-MOODLE |
| `docs/plans/2026-10-03-moodle-gateway/CONTROL.md` | 87671cdd | 1–47 | EXP-MOODLE |
| `docs/plans/2026-10-03-moodle-gateway/DESIGN.md` | 87671cdd | 1–118 | EXP-MOODLE |
| `docs/plans/2026-10-03-moodle-gateway/IMPLEMENTATION.md` | 87671cdd | 1–142 | EXP-MOODLE |
| `docs/plans/2026-10-03-parallel-workflow-vnext/CONTRACTS.md` | 87671cdd | 1–118 | PARALLEL |
| `docs/plans/2026-10-03-parallel-workflow-vnext/CONTROL.md` | 87671cdd | 1–67 | PARALLEL |
| `docs/plans/2026-10-03-parallel-workflow-vnext/DELIVERY.md` | 87671cdd | 1–237 | PARALLEL |
| `docs/plans/2026-10-03-parallel-workflow-vnext/IMPLEMENTATION.md` | 87671cdd | 1–265 | PARALLEL |
| `docs/plans/2026-10-03-parallel-workflow-vnext/MASTER_PROMPT.txt` | 87671cdd | 1–25 | PARALLEL |
| `docs/plans/2026-10-03-parallel-workflow-vnext/PUBLICATION.md` | 87671cdd | 1–22 | PARALLEL |
| `docs/plans/2026-10-03-parallel-workflow-vnext/SOURCES.md` | 87671cdd | 1–124 | PARALLEL |
| `docs/plans/2026-10-03-parallel-workflow-vnext/VALIDATION.md` | 87671cdd | 1–146 | PARALLEL |
| `docs/plans/2026-10-03-parallel-workflow-vnext/WORKFLOW.md` | 87671cdd | 1–186 | PARALLEL |
| `docs/plans/2026-10-06-release-convergence/CONTRACTS.md` | 87671cdd | 1–22 | D02 |
| `docs/plans/2026-10-06-release-convergence/CONTROL.md` | 87671cdd | 1–67 | D02 |
| `docs/plans/2026-10-06-release-convergence/COUPLING-MATRIX.md` | 87671cdd | 1–20 | D02 |
| `docs/plans/2026-10-06-release-convergence/D0.2-ADJUDICATION.md` | 87671cdd | 1–149 | D02 |
| `docs/plans/2026-10-06-release-convergence/D0.2-CONSTRUCTION-DESIGN.md` | 87671cdd | 1–570 | D02 |
| `docs/plans/2026-10-06-release-convergence/DESIGN.md` | 87671cdd | 1–445 | D02 |
| `docs/plans/2026-10-06-release-convergence/E-DELIVERY.md` | 87671cdd | 1–683 | D02 |
| `docs/plans/2026-10-06-release-convergence/FLASH-VALIDATION.md` | 87671cdd | 1–48 | D02 |
| `docs/plans/2026-10-06-release-convergence/FLASH_CONTROL.md` | 87671cdd | 1–140 | D02 |
| `docs/plans/2026-10-06-release-convergence/I0-DELIVERY.md` | 87671cdd | 1–382 | D02 |
| `docs/plans/2026-10-06-release-convergence/L-DELIVERY.md` | 87671cdd | 1–540 | D02 |
| `docs/plans/2026-10-06-release-convergence/Q-DELIVERY.md` | 87671cdd | 1–121 | D02 |
| `docs/plans/2026-10-06-release-convergence/README.md` | 87671cdd | 1–21 | D02 |
| `docs/plans/2026-10-06-release-convergence/WAVE-R-DELIVERY.md` | 87671cdd | 1–115 | D02 |
| `docs/plans/2026-10-06-release-convergence/contracts.csv` | 87671cdd | 1–11 | D02 |
| `docs/plans/2026-10-06-release-convergence/coupling_edges.csv` | 87671cdd | 1–27 | D02 |
| `docs/plans/2026-10-06-release-convergence/findings/README.md` | 87671cdd | 1–11 | D02 |
| `docs/plans/2026-10-06-release-convergence/flash/F01.md` | 87671cdd | 1–87 | D02 |
| `docs/plans/2026-10-06-release-convergence/flash/F02.md` | 87671cdd | 1–82 | D02 |
| `docs/plans/2026-10-06-release-convergence/flash/F03.md` | 87671cdd | 1–82 | D02 |
| `docs/plans/2026-10-06-release-convergence/flash/F04.md` | 87671cdd | 1–83 | D02 |
| `docs/plans/2026-10-06-release-convergence/flash/F05.md` | 87671cdd | 1–83 | D02 |
| `docs/plans/2026-10-06-release-convergence/flash/F06.md` | 87671cdd | 1–83 | D02 |
| `docs/plans/2026-10-06-release-convergence/flash/F07.md` | 87671cdd | 1–82 | D02 |
| `docs/plans/2026-10-06-release-convergence/flash/F08.md` | 87671cdd | 1–86 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/E-release-engineering.md` | 87671cdd | 1–159 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/I0-shared-contracts.md` | 87671cdd | 1–124 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/INDEX.md` | 87671cdd | 1–125 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/L-universal-intake.md` | 87671cdd | 1–133 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/P-stable-planner.md` | 87671cdd | 1–111 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/Q-mimi-search.md` | 87671cdd | 1–125 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/R1-context-idempotency.md` | 87671cdd | 1–99 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/R2-mail-safety.md` | 87671cdd | 1–109 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/R3-scheduler-deadline.md` | 87671cdd | 1–76 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/R4-gcal-if-match.md` | 87671cdd | 1–98 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/R5-memory-consistency.md` | 87671cdd | 1–115 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/R6-delivery-truth.md` | 87671cdd | 1–77 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/R7-backup-integrity.md` | 87671cdd | 1–83 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/S-state-convergence.md` | 87671cdd | 1–142 | D02 |
| `docs/plans/2026-10-06-release-convergence/implementation/U-student-pack.md` | 87671cdd | 1–125 | D02 |
| `docs/plans/2026-10-06-release-convergence/invariants.csv` | 87671cdd | 1–25 | D02 |
| `docs/plans/2026-10-06-release-convergence/manifest.json` | 87671cdd | 1–43 | D02 |
| `docs/plans/2026-10-06-release-convergence/module_scope.csv` | 87671cdd | 1–74 | D02 |
| `docs/plans/2026-10-06-release-convergence/probes.csv` | 87671cdd | 1–49 | D02 |
| `docs/plans/2026-10-06-release-convergence/research-service-census.md` | 87671cdd | 1–115 | D02 |
| `docs/plans/2026-10-06-release-convergence/sources.csv` | 87671cdd | 1–25 | D02 |
| `docs/plans/2026-10-09-agy-loader-test-b2.md` | 87671cdd | 1–39 | AGY-LOADER |
| `docs/plans/2026-10-09-agy-maintenance.md` | 87671cdd | 1–17 | AGY-LINK |
| `docs/plans/2026-10-09-incremental-security/CONTROL.md` | 87671cdd | 1–51 | SECURITY |
| `docs/plans/2026-10-09-incremental-security/DESIGN.md` | 87671cdd | 1–86 | SECURITY |
| `docs/plans/2026-10-09-incremental-security/IMPLEMENTATION.md` | 87671cdd | 1–139 | SECURITY |
| `docs/plans/2026-10-09-incremental-security/MASTER_PROMPT.txt` | 87671cdd | 1–44 | SECURITY |
| `docs/plans/2026-10-13-link12-ai.md` | 87671cdd | 1–38 | LINK-AI |
| `docs/plans/2026-10-13-link12-av-aux.md` | 87671cdd | 1–207 | LINK-AV |
| `docs/plans/2026-10-13-link12-content.md` | 87671cdd | 1–149 | LINK-CONTENT |
| `docs/plans/2026-10-13-link12-disk-checkpoint.md` | 87671cdd | 1–19 | LINK-DISK |
| `docs/plans/2026-10-13-link12-douyin.md` | 87671cdd | 1–170 | LINK-DOUYIN |
| `docs/plans/2026-10-13-link12-media.md` | 87671cdd | 1–72 | LINK-MEDIA |
| `docs/plans/2026-10-13-link12-social-content.md` | 87671cdd | 1–191 | LINK-SOCIAL |
| `docs/plans/2026-10-13-link12-x-opt.md` | 87671cdd | 1–79 | LINK-X-OPT |
| `docs/plans/2026-10-13-link12.md` | 87671cdd | 1–366 | VN-B08,LINK-CHATGPT |
| `docs/plans/2026-10-17-wecom-migration/PLAN.md` | 87671cdd | 1–100,101–212 | WECOM,BINANCE |
| `docs/plans/2026-10-18-vnext18/CONTROL.md` | 87671cdd | 1–159 | VN-S01,VN-S02,VN-S03,VN-B01,VN-B02,VN-B03+B04,VN-B05,VN-B06,VN-B07,VN-B08,VN-B09,VN-B10,VN-B11,VN-B12,VN-B13,VN-B14,VN-B15 |
| `docs/plans/2026-10-28-d03-enterprise/C0-RUNBOOK.md` | 87671cdd | 1–117 | D03 |
| `docs/plans/2026-10-28-d03-enterprise/DISPATCH.md` | 87671cdd | 1–121 | D03 |
| `docs/plans/2026-11-02-vpn-repair.md` | 87671cdd | 1–124 | VPN |
| `docs/plans/2026-11-07-execution-gateway.md` | 87671cdd | 1–65 | GATEWAY |
| `docs/plans/2026-11-07-genui-streaming-rendering.md` | 87671cdd | 1–305 | GEN-A,GEN-B,GEN-C,GEN-D |
| `docs/plans/README.md` | 87671cdd | 1–61 | REPO,GEN-A,GEN-B,GEN-C,GEN-D,GATEWAY,CTX-M,CTX-S,CTX-R,CTX-P,OBS,PERSONA,FRUGAL,EXP-MOODLE,EXP-SEARCH,EXP-MM,EXP-DELIVERY,EXP-NATIVE,WORKBUDDY,LARK,WECOM,BINANCE,CONVERGE,SUB-WRITE,SECURITY,AGY-LINK,AGY-LOADER,HH,ANTI-BASE,ANTI-REST,VPN,PARALLEL,D02,VN-S01,VN-S02,VN-S03,VN-B01,VN-B02,VN-B03+B04,VN-B05,VN-B06,VN-B07,VN-B08,VN-B09,VN-B10,VN-B11,VN-B12,VN-B13,VN-B14,VN-B15,D03,DEADLINE,SEMIFIXED,SENT-WAIT,FOLLOWUP,USAGE,DOM-RESEARCH,DOM-STUDENT,DOM-HEALTH,DOM-FINANCE,DOM-SUBS,INFRA-SOURCE,INFRA-DEVICE,LEGACY,WHATSAPP,SECOND-MAIL,OLD-BRANCH,LOCAL-B0,CHECKOUTS,AH037,LINK-CHATGPT,LINK-AI,LINK-MEDIA,LINK-DOUYIN,LINK-AV,LINK-CONTENT,LINK-SOCIAL,LINK-X-OPT,LINK-DISK,POST-RC5,OFFICIAL,UI26,PRIVACY-DIRECTION,PRIVACY-MECHANISM |
| `docs/plans/hosthatch-migration-assets/installed-source-baselines.json` | 87671cdd | 1–20 | HH |
| `docs/plans/hosthatch-migration-assets/installed-source-drift.redacted.patch` | 87671cdd | 1–43 | HH |
| `docs/plans/pending-decisions.md` | 87671cdd | 1–19 | OLD-BRANCH,LOCAL-B0,CHECKOUTS,INFRA-SOURCE |

## 原需求保留范围

CAPABILITY_COVERAGE全文保留AH-001至AH-112，AH-037按原用户决定退役，其余为有效需求范围。coverage.json逐条保存原文与原处置，不将其自动转成新的施工任务或未实现判定。领域医疗/财务/学术/校务、账户/权限/恢复与设备入口等未被本轮已完成slice缩减。

## 未覆盖范围与root接续

当前生产、运行中配置、真实provider/设备/客户/生产API、原run可变STATE与外部固定合同原件不属于本worker新的实测。定向源码阅读不等于穷尽全部调用者。现行部署仍UNKNOWN，原有历史成功与失败保留。root继续广泛审计/实施/部署目标，把本件事实合并入既有NEXT与原run，不重新派原已接受工作，不因本件读完而关闭整项目。

## 产物检查

仅写本目录report.md与coverage.json。全文覆盖、固定blob行数、JSON、条目ID/归属和报告章节检查通过。未改Git、guides、NEXT、产品或生产，未创建递归/native worker。撤销本件仅删除两份静态产物，无产品回滚动作。
