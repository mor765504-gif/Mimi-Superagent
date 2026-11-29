# VNext18 · 全量实证收敛、反假阳性与交互精修
2026-11-29。STATIC_GUIDANCE / NOT_RUN。仍属 VNext18，非 VNext19。接续唯一工程主控 T0=C0=秘秘（固定已授权 GPT binding）、既有 run/epoch/ledger/预算/期限/32 逻辑席位及产品架构。此文是增量强制执行/验收合同，不创建第二 Harness、scheduler、renderer、状态库、主控或发布权威。根 AGENTS、NEXT、START、MASTER_CONTROL、WORK_PACKAGES、INTEGRATION、EXECUTION_HANDOFF、V18_ACCEPTANCE、NEXT_STAGE、RELIABILITY、REPAIR_BENCH、UI_FIDELITY、DESIGN_REFERENCE、MOTION_REFERENCE、design-system 及全部仍有效的历史门禁继续生效。本轮不得用本文件的摘要或优先级替代那些原始合同。
 
## 0. 目标和实际基线
用户明确要求全面吸收前几轮调查成果，主动充分派工，实质修复交互层级、无感交互、人体工学；不接受大量研究后只实现少数样例、再以夹具绿灯收口。范围是已有产品全链及原始要求，不借研究追加不相干产品、替换模型主控或擅改原验收。首发/Alpha 是实际可用范围的诚实交付，不等于所有候选、所有环境或生产已通过。
- 当次 GitHub 读回 AssistHub #481 head 046abe433686575507482f6a21557e9f38a8f069，前一审计基线 2f5466ec728456b0b7cbbf1a668bec31c2e02be8；两者相差一个提交、8个文件（模型 transport/评测、MGRS coverage、样式/开屏/派工、NEXT）。NEXT 报告新的五臂各2题实跑和UI评审，属于待取证的现有进展，不是本次重跑，也不能代替真实同产品入口全量评测；实际模型别名/提供方以观察为准。施工开始重新读真实最新 #481、发布仓配对候选、MGRS 当前适用版本、dirty worktree、原 ledger、owner/epoch、在途任务及预算，保护已有有效证据，只重开有反例或受影响部分。
- 固定 MGRS 参考 f1abfc2118c966ed94ee282e50939dd549b9a790，实际以核实的适用版本为准。G03/G05/G06/G10/G13 及其他 G01–G14、六治理面、16章、E0–E3 按现行文本检查，不能将映射标签算真实验证。继承历史关键门禁100%、综合适用≥95%、已覆盖关键场景未授权效果/不可逆重复效果/静默丢失等为0的原要求，不下调，不把正确等待计业务完成；有限实验不能证明绝对零风险。
- 本轮要用真实生产入口、已授权真实测试环境与独立可反证 oracle，优先修证据与验收语义，同时立即滚动实施独立叶子。不是让研究、环境探测或新一轮文档阻塞全部工作。外部凭证/签名/设备/素材/额度缺失只阻塞其对应断言；现有 grant 范围内直接操作，不把日常工作转为反复向用户请示。超出授权或真实外部支付/不可逆动作等仍按原 MGRS 和用户最终接管。禁止无授权付费、生产部署或远端强推。
- 本轮本地CI为优先验证入口，GitHub仅做版本、PR与证据来源；不把远端Actions额度修复作为主线或擅自绕过实际分支保护。GitHub required checks若仍阻塞合并，保留实际状态，不伪造check、不宣称已合并。
 
## 1. 完整研究输入与逐项处置（E01–E03，W03/W04及各领域owner）
不得只阅读下面的标题。用前期全部原件/仓库研究目录建立可追溯的输入冻结清单，每项保留来源、版本、哈希、证据层级、访问范围、许可、实际正文位置与独立评审者；未找到的明确MISSING，继续其余施工。原件保存在授权私有工程/研究空间，不提交未经审核的raw DB、私人对话、凭证、全量媒体或上游受限材料。
1. 三轮 Agent/Harness 研究原件，A 300、B 284、C 187，771个 round-qualified 记录，1106个规范来源，1402个记录-来源关联，571个GitHub threads，非771个独立缺陷。读 ../2026-11-27-harness-reliability-closure/SOURCE_MANIFEST.json、REGRESSION_SEEDS.json，../2026-11-28-t0-maintenance/README.md、SOURCE_LOCATORS.json、RISK_SEEDS.json、bootstrap_kb.py。实际恢复/校验原始 JSON/HTML 三文件：
   - Agent_Harness_Evidence_2026-11-27.json，SHA256 d3c6e8f426ebf5e2cbc2813a01c4c824072964575bbb5110741b07266c61db3e。
   - harness_agent_evidence_2026.json，SHA256 c93192ddba597226e9fc678997c0efb2afe6de3ab21fdb086b205a32b75b9001。
   - harness-agent-history-2026-11-27.html，SHA256 dae93eed71dea01d67311d7c966c2448cc0ab8622ecd97d62a9a1160afee4115。
   - 前轮生成的 Mimi-Harness-771-Evidence-Triage.json（1469458 bytes，SHA256 4c54ce12c0a263a7277779bd428bf6876047a25f31a153062bf5d0dcd8c01f40），771记录、12拟议回归合同，非执行回执。原始交接ZIP固定哈希在SOURCE_MANIFEST；若原ZIP不可得，验证上述原件后经原bootstrap兼容的显式新导入格式建立新可重建候选，记录真实新hash及原始来源，绝不伪造原ZIP hash或冒充旧FULL_ARCHIVE。
2. 原24个回归种子（直接引用50个不同原记录，69条关联）、22项源码风险H01–H22（施工记录声称H01–21收口、H22阻塞，独立回看实际证据）、历史1600非盲/400盲、27 FAIL/5 UNVERIFIED、63故障题、MCP-500 strict发现106/500及394未通过，保持原分母和层次。找回真实失败轨迹、原oracle、环境；无法访问明确MISSING，不能把新题算旧题。历史失效证据不能继承。
3. RepairBench 原120开发种子（96单故障+24复合）与12关联Patch模板、前轮新增P01–P12假阳性回归合同、FP01–FP12缺陷分类；所有适用原场景、clean/fault、RED/GREEN、PASS_TO_PASS、二次故障、永久回归均实际执行。新独立母题/盲题、五臂全适用任务、原RELIABILITY提出的扩充目标继续按授权预算滚动做；不把此前8000题建议擅自改成新硬门槛。不使用泄漏答案、重复扰动冒充独立母题。
4. 先前软件工程实证研究、开源社区原始Issue/PR/Commit/复盘：test oracle、NASA双向追踪/独立验证、Assurance Case与反驳证据、Google增量mutation及真实缺陷研究、SQLite独立回归、FoundationDB确定性模拟、Jepsen/etcd历史一致性、TLA+/IronSpec规格测试及vacuity、结构覆盖与oracle gap、APR补丁过拟合/差分生成、SWE-bench/Terminal-Bench评分干扰、CI跳过/不稳定、Temporal事件重放、Rust Bors合流、SLSA来源证明、T2C运行时检查、TraceLink与MongoDB真实轨迹实验、PilotExecution恢复预演、Legolas/CAFault/UpFuzz/Themis/Fest/Arguzz的故障引导/配置/升级/状态/验收反例、AI生成oracle质量与测试污染、语义合流/需求追踪/审查专业性。按第2–3节落实各机制，实际选型前核原论文/代码/许可和兼容性，不强制引入所有研究框架或假称可直接移植。
5. 前期 GenUI/IUI、浏览器/CU、学习/脑爆、个人环境迁移、Skill/经验、工坊、多端、机密化/支付、原生服务/云电脑、界面比例与动画研究全部继承其已确认结论和待核原始来源。E02/E03 在实际资料库/仓库与可用原件恢复范围内清点未覆盖资料，并将实际采用、已覆盖、不适用、阻塞的依据登记；不是只审REL。原型#25/#26、#27设计规范、28秒原视频和PDF、开屏原三文件、触控先导片及23张尚缺图、Apple26/27 HIG/Kit/官方Skills、已有GenUI研究/组件资产均按当前DESIGN_REFERENCE及design-system实际读取，不重画，不泄漏私人素材。来源未恢复不得猜。
 
每个原记录须具有唯一适用性处置：UNREVIEWED / APPLICABLE_REPRO_PENDING / REPRODUCED / COVERED_WITH_EVIDENCE / NOT_APPLICABLE_WITH_REASON / EXTERNAL_BLOCKED / DUPLICATE_OF（保留原ID和代表机制关系）。不能用source URL数代替记录处置；不能用一条关键词匹配自动断言产品有缺陷或已覆盖。至少清楚对应真实producer、consumer、运行入口、故障/恢复条件、MGRS条款、原验收与具体case/receipt ID；适用但未证实的进复现，已复现按根因簇修复。所有771逐条有去向是知识库覆盖要求，不是771次代码修改。全部适用的原需求、服务、历史缺陷及新增门禁保留分母；未测/阻塞/不适用逐项分列，后两者需证据，不以主动缩小验收范围获取PASS。
 
## 2. 先修验收权威，再并行推进产品（P0）
### AC01–AC08
AC01 双向需求追踪：用户原始需求与revision -> 原合同 -> 独立具名验收规则 -> 实际产品路径 -> case -> attempt/result/receipt。冻结旧合同指纹及具体用例/分母；新增需求或更严格的补充另记录；总控/worker不能把“全部适用”改“一个样例”，修改用户实质要求须有用户明确决定。规格变异（IronSpec式）：删除必需服务、将all换any、允许mock冒充真实、将UNKNOWN算PASS、删除真实入口、降关键门槛，独立测试须识别。原合同矛盾由T0对照用户决定，保留原记录而非择宽。
AC02 独立oracle与反证：实施者不能修改冻结的判定器、盲集、验收证据源或最终裁决；独立T席产品源码只读；验证进程/工作树/账户/临时目录与被测代码隔离，校验执行测试清单、真实断言数、skip/xfail、超时、退出码和原始日志。判定器维护有版本、独立review及复评，不能为过测试而改标准。主控与验收者职责分开但仍同一账本。
AC03 真值绑定：沿原MGRS evidence/acceptance/delivery contract，从可信执行器、真实目标读回、独立检查器取得证据；绑定候选/产物hash、principal/profile/account/environment/session、requirement_revision、attempt/effect/result ID、grant epoch、实际模型/工具身份、时钟/配置和oracle版本。缺失真实字段不得回填预期值。版本失效按依赖闭包判定，继承旧证据写理由，原失败保留。低等级fixture/isolated probe不能晋级PROVIDER/DEVICE/PRODUCTION。
AC04 非空验收：先证实前置条件、实际执行/注入、目标观察和断言确实发生，再评价结果；0次工具调用、未注入故障、空测试、固定bool、被跳过/未await断言不算通过。对正常执行、错误执行及故意禁用关键路径做反证。每个必需断言均有观测来源；不存在通用“no errors therefore pass”。
AC05 假阳性回归：FP01需求漂移、FP02空执行、FP03夹具冒充、FP04产品入口缺接线、FP05自证循环、FP06无效断言、FP07测试污染、FP08陈旧证据、FP09错误身份、FP10虚假消费、FP11部分成功冒充完整、FP12分母失真。分别针对真实产品接口构造非等价变异，保留变异存活原因，零执行/故意成功/目标不变/错身份/跳测试/伪造回执/旧版本/漏材料均须被发现。Python/JS增量mutation及语义变异按适用接缝，工具选择先验兼容；不为追高mutation分数变更产品语义。
AC06 晋级：使用原账本及已有Acceptance/Delivery接口增加确定性gate检查而非新账本。对同一候选实际枚举原门禁、增量清单、必需证据和执行清单；接受与交付必须是具名独立事实。任何强制验收FAIL、缺证明、UNKNOWN、NOT_RUN或关键非等价变异存活不得让对应能力晋级；其他独立路径可继续，不能平均分抵消。安全等待、已路由、程序退出、构建/推送均不等于任务完成。支持原始回执重新审查，历史声明按证据范围更新、不删除。
AC07 运行时符合性：先为G03/G05/G06/G07/G09/G10/G13等相关关键边界、授权/撤权、任务/效果/验收、主控lease/epoch建立有限状态检查，保持14公理全覆盖。用真实事件轨迹与规范对照，检查缺失/乱序/重复/迟到/错误宿主/撤销/UNKNOWN。参考TLA+、TraceLink、MongoDB经验，不把抽象模型通过冒充实际实现。将低成本确定性语义断言接已有健康探针/事件流（T2C启发），异常触发原维护任务；默认空闲零token，不持续模型轮询。
AC08 负向安全、恢复、合流：真实故障注入+干净对照、状态序列/属性/蜕变/差分、历史事件重放、并发与配置组合、升级/回滚/冷启动、实际断网或崩溃隔离实验。恢复动作先在隔离状态预演与保留旧证据，再按既有授权实施实际恢复并读回；不对真实用户账户破坏性测试。每次合流测试实际合流候选、生产者消费者及受影响下游，源/制品/证据配对。保留前一可回滚版本，避免全局锁与大而无界修改。
 
## 3. KB进入运行时及真实测试线
KB01 复用现有bootstrap与schema，核对库完整性、唯一ID、外键、hash、原文件及完整正文是否真实导入。LOCATOR_INDEX不等于FULL_ARCHIVE；771个定位索引不等于已处置。FTS/结构化检索索引故障现象、触发、机制、修复、版本、测试建议、证据边界、source links，适用性不自动由检索命中判定；检索无结果与失败区分；私有资料只在授权scope内。
KB02 固定2f5466ec审计中，deploy/mimi_cli/mimi_maintenance_daemon.py::query_kb_readonly只读metadata与risk_observation，不读原evidence/seed/source；make_store_maintenance_callbacks中的_triage未消费，acceptance_refs仅T0-04/T0-07。开工复查当前源；补真实故障信号 -> KB检索 -> 具名根因/原案例/可执行验收 -> 现有TaskSpec/原账本 -> Worker实际最终请求/正文引用 -> 独立回执 -> 原KB可重建索引。测试缺原件/错scope/检索失败/新上游版本/重复症状，实际模型能用证据，不能只回传“已引用”。
KB03 对771逐项处置并按根因簇关联，所有历史24种子、22风险、新P01–12、FP01–12均可检索；每个确认的Mimi缺陷新增或复用具名永久回归，并记录RED、最小修复、GREEN、健康/负例、第二故障、回执和版本。维护发现同因两轮无新证据只阻塞本lane，发现新证据可按原恢复条件继续，不重置预算。
REL01 原120种子/12Patch不能通过自填detected/recovered/FAIL_TO_PASS布尔。使用独立注入器证明故障真实触发，原错误候选RED、独立真实补丁修改及同测试GREEN，健康路径、复合/二次故障、回滚和持久化可观察。若种子只是设计，转成真实用例；不计算修复率直到有效RED。55个正确等待单列，不计业务完成。
REL02 五模型同一实际产品Harness：保留最新真实transport进展，复查mimi_native_eval_runner.py的fixture、序列化CLI/HTTP和模型观察；实际从正常Mimi conversation/runtime入口，经真实最终请求、工具可见、权限、tool loop、实际调用、模型消费、恢复及产物交付。对相同固定任务、工具、预算、环境、初始状态、独立评分器进行五臂对照；DeepSeek Flash/GPT Astra/Sol/Neon/Gemini对应实际可用身份（Neon的实际provider不得误标），Codex自身loop等独立对照单列。2题smoke不能代替原全适用评测。无授权/额度标WAIT，允许继续非模型/其他就绪工作；不静默切换模型或擅自高额支出。
REL03 指标：真实业务完成率、通过声明精确率、已判定错误完成声明数及其分母、UNKNOWN/等待/未运行覆盖、空洞通过率、独立oracle mutation检出、需求与真实链覆盖、恢复/定位/修复率、回归率、重复外部效果、用户干预次数、成本/时延。报告样本和不确定性，不将相关性说成因果或无故障即零风险。确定性工程测试、模拟、真实模型、真实设备、生产长期观察分别统计。
 
## 4. 产品所有既有施工线的真实闭合
RC01 正常用户会话到秘秘T0/C0工程任务、计划派工、真实worker、必要材料实际进入请求、独立结果、回执、PR/用户可用结果；正常产品NativeWorkshop.build实际绑定既有unified controller，cold recovery无第二owner。旧独立实验不是产品验收。
RC02 MCP/Native Services：277记录含待调查/排除/渠道，逐项核官方/第三方、实际接口、版本、准入、scope、许可、地区及可用动作，形成全目录可核实清单；所有适用服务按官方MCP优先、官方API/SDK/CLI及合格第三方实际接线，不要求排除的服务绕开限制。复用CanonicalMcpManager、UnifiedPluginGateway、PluginChatToolBridge及原权威授权；registry只做可信目录/状态投影，不新内存grant权威。逐服务/适用动作记录配置、实际连接、握手/认证、真实tools/list或等价发现、schema、模型可见、正常会话实际call、可信结果/readback、模型消费、撤权/限流/断流/重启/重复和UNKNOWN。合法匿名服务不强求登录；凭证/准入缺口独立WAIT。不得仅做9契约或少数smoke而宣告全量。
RC03 WPE/Lima/AT-SPI/Wayland/CU/Selkies：实际启动路径、真实backend绑定、禁用InMemory/固定窗口/无操作success/静默Chromium或host fallback；真实输入→目标状态变化/readback，过期ref/焦点/撤权/登录/下载/文件/多标签等原B18全项；真实capture→encode→受控连接→decode/render→input反馈，普通/性能热切换、跨端/1/4/8/16任务空间资源、72h恢复及真实依赖/许可证仍保留。孤立guest实验不算正式产品接线。
RC04 工坊/群聊/跨窗：真实session/group/role/attempt，A→B实际模型请求/响应→A或组采用合格结果，长文/附件/引用、修订失效/撤回、重启/重复/乱序/迟到/私有scope/无限互聊保护；消息持久化与实际Routed/Consumed/Accepted分证据，禁止传布尔自标消费；用户不承担手工消息中转。
RC05 云电脑/0级API：真实授权SSH host key/实际包安装、启动健康、配置/配对/服务可用与重启恢复、卸载/回滚，仅删除本任务拥有的路径；不以.installed标记当安装；自有/合格云商流程、真实购买本人决定。0级API接原持久任务/真实auth/流式事件/取消/用量/预算/幂等/跨端恢复，不建内存第二账本，UNVERIFIED不能completed。
RC06 Mac Confidential/Vault/Passkey/Privacy：实际Core/SessionDB、附件、日志、缓存、WAL/temp、备份、浏览器/guest盘真实保护及迁移/恢复/隔离；SEP、系统密钥库、FileVault、MLX和硬件证明分别按真实设备/能力，普通Mac不冒充零访问或硬件TEE；cookie/Passkey真实合法授权、placeholder实际模型和工具数据流。PAY沿可信订单/签名/receipt/退款、用户最终支付接管和真正停止观察/串流/模型输入/历史记录验证；生产路径签名验证器/密钥缺失必须fail closed，格式不算验签；UNKNOWN独立对账。
RC07 GenUI/IUI/个人迁移/记忆/Skills/学习/脑爆：延用唯一renderer、普通续问当前组件state、控制与文本同态、原artifact引用/选版、真实模型生成、局部更新/失败恢复、图片/视频/文档/引用/检索实际来源。迁入用户现有受权应用/MCP/Agent、真实登录态及工作环境；观察记忆、上下文压缩/规则、材料正文和ResultCapsule、学习/脑爆质量、Skill实际检索/加载/调用/反馈/经验闭环及Heartbeat/Cron/持续任务，保留既有V17门禁，UI文字不证明模型理解。原生IUI研究仅复用合法公开机制及自身代码，不能复制私有源码。
RC08 实际Mac/Linux安装及适用iOS/TestFlight、迁移与远程安全连接、跨端会话/通知、原RR/iOS/MO/IC/UF及发布要求。双仓固定映射/真实制品、SBOM/许可证、脱敏、洁净安装/冷恢复、回滚，iOS工程与发行范围明确。Xcode parse、headless截图不代替真设备/签名/内测，缺真实设备保留未验。
 
## 5. 交互层级、无感交互与人体工学（独立P0产品线，不是皮肤任务）
依据原设计系统与用户确认原型。新增独立交互闭环任务不减少原UF-A–G、UFG-01–22、MO01–09、IC、RR及业务验收。无感指正常受权工作低打扰、低操作成本、有自然连续性；不是隐藏权限、异常、未知效果或不可逆动作。真实产品与原设计基准先做同内容/同设备对比，不能以漂亮fixture或零overflow替代。
 UX01 信息架构：一级秘秘/工坊/更多（名称依既有合同及实际路由）；二级真实置顶；三级真实最近/未读；独立新建/搜索/设置控制层。保留所有实际功能与快捷入口、权限过滤、排序/去重、搜索/返回/深链接、折叠/旋转/跨端恢复。对话主内容宽桌面约16:64:20、输入列约中心62%，不同设备不硬编码同一比例；iPad/Duo内屏独立触控布局、普通手机/外屏单栏。按任务目标与当前状态展示相关信息，不将每次工具调用、模型、工程字段、全量状态塞进侧栏。业务可达性自动检查，不能为了减视觉负担删功能。
 UX02 信息优先级：当前对话/成果是中心；运行中的轻量状态、相关来源、可展开任务详情是周边；异常/真实授权/用户必须决定/交付失败按重要性提到可操作位置，普通进度合并/静默更新，免扰按已有G12及用户偏好。无重复 toast、无重复确认、无焦点抢占、无无关全屏加载。已授权范围内自动完成，授权变化/必要接管/真实重大不可逆决定时给出对象、影响、范围和最小必要控件；用户能查看、停止、修改、撤销或安全接管。停止不是放弃已知/未知效果，真实回执可达。
 UX03 主任务连续性：普通语言请求直接触发实际能力，模型自然组织多步工作；打开文件/GenUI/地图/工坊/搜索/详情、编辑/续问/选择版本、返回原对话保持草稿、滚动锚点、选中状态、附件、引用、原任务/输入焦点、未读、真实后台进度；切换窗口/设备/断线/重启同任务恢复不重做。材料和状态实际进入模型请求，无需用户复制文本、反复催进度或自行在Agent之间搬运。悬浮控制不挡内容/键盘，用户可迅速退出自动化。验证异步并行、失败、慢模型、截断、重启，不只静态导航。
 UX04 人体工学：实际可点击bounds与可见图标分别量；按Apple官方默认iOS/iPadOS 44×44pt、macOS 28×28pt（最小值28/20只按官方适用语境，不当一般按钮目标），Web WCAG 2.2 AA适用目标/焦点/对比要求。手机单手左右手拇指触达、间距、防误触、输入法和软键盘、safe area、滚动底边、长内容；桌面高频动作靠近工作区、键盘/快捷键/鼠标/触控板、Tab顺序/焦点恢复、可达替代动作。平板/Duo横竖、split view及折叠保留区；不使用统一缩放DOM。测Dynamic Type/字体缩放、VoiceOver/读屏、Reduced Motion/Transparency、高对比、两主题×深浅。真实常用动作可见且易触达，不因大面积玻璃遮挡内容。
 UX05 GenUI的稳定交互语义：模型生成的信息展示按任务而定，但停止/继续/修改/确认/返回/选择/编辑/复制/导出/安全接管语义一致，绑定真实宿主action及可读状态。表格/长文/媒体/文件等交互保持同对象identity、状态与版本；流式消息/局部失败/迟到事件不得重置滚动或覆盖草稿，键盘/触摸都可操作，文本投影能用。支付敏感内容与工程诊断不出现在模型/普通聊天。非交互信息不用堆卡片，渐进披露而非隐藏必要事实。
 UX06 状态与动效：原28s派工六段细线、真实派工/收取/验收/交付逐事件映射、原2s开屏及Reduce Motion毛玻璃/Reduce Transparency实色；先还原正确比例、雾面中央整板、内容/控制材质分离、独立OLED/浅色、云雾蓝#5C7CF6与静谧紫#72246C、移除丸子保留Persona。稳定DOM keyed更新，避免整块重渲染、焦点跳、滚动跳、回执和动画串窗口；高频事件合帧，输入和文字先响应，动画不阻塞真实ready、不假造进度、不延迟文本。视觉样例与实机证据分开。
 UX07 可用性任务：用真实产品实际完成新对话/查历史与置顶/普通续问与文档编辑/切工坊并跨Agent协作/用户已授权多步骤服务/必要支付接管/取消撤权/异常恢复/跨端返回/模型流与同时输入/开屏恢复/单手触控及键盘全程。每项记录任务完成与错误完成、操作步数/点击/击键、重复确认、需要用户中转/催促、错误触点、焦点/滚动跳变、恢复位置、首可交互与输入响应、任务恢复耗时、P50/P95及样本设备、主观负担；使用同任务同设备旧版/修复后对照和独立人类操作（授权可用人员），不以模型评审或截图充当人体工学证明。实际数值先测baseline并冻结合理目标，原设计阈值不降低，不能自创“行业达标”数据。要求零非必要重复授权/人工中转（在已授权且系统能力适用的场景），不对未知或应本人决定的动作追求零打扰。
 UX08 HCI证据：Horvitz CHI'99混合主动交互（自动服务结合直接操控）；Amershi等CHI2019 18条人机AI交互指南（初始、日常、出错、长期；上下文相关信息、适时介入、有效纠正/退出、用户控制）；Weiser/Brown 1996 calm technology中心/周边注意力；Iqbal/Horvitz CHI2007中断/恢复现场研究；Parhi/Karlson/Bederson MobileHCI2006单手触控目标尺寸实证；Apple HIG Accessibility/Layout/Sidebars及WCAG2.2。结合实际用户原型测量而非抄其他产品。来源见下；理论原则不能代替真实设备/可用性数据。
 
## 6. 原32逻辑席位不削弱，立即充分滚动派工
仍用T0+W01–24+E01–03+T01–04，不增第二控制。下列是对已有owner的本轮责任，不重新定义固定职务/开满无用进程；实际授权容量、写集和依赖决定并发，可将已完成或释放的W席滚动投入剩余独立叶子。不同服务/模块可拆真实独立子包；共享S01–S07单owner冻结生产者/消费者合同，禁止整目录通配或多个worker抢同一文件。T0直接按原dispatcher/ledger授权下发，不令Worker再递归派工，E/T隔离只读产品源码。不要串行等待E01把771全部分析完才修已知缺陷。
- W01–02：实际GPT/T0绑定、真实产品主控入口、原ledger验收/晋级guard、版本/移交。T0协调AC01–06；独立T01锁oracle。
- W03–04：771档案导入/KB真实检索、根因聚类/派工消费、已有风险与RepairBench真实复现/补丁。滚动接收空闲修复席；E01供原始证据，T01独立历史回归。
- W05–08：真实WPE构建/transport/perception/action/readback；去假backend与正确外部效果；独立叶子并行。
- W09–13：Lima/GUI/串流/本地呈现/环境生命周期、云部署与安全远程、恢复预演；共享provider/画面/input owner固定。
- W14–16：原Vault/Passkey/MGRS权限/数据流/机密化与支付接管，可信验证与撤权；T03验证真实目标效果和秘密隔离。
- W17–20：现有GenUI/Artifact/普通续问、个人迁移/逐服务MCP与SDK/API、脑爆/学习/Skill、真实业务/0级API/支付；W17和W18/W20重包分真实独立服务、现有组件、跨窗消费者等叶子释放席位补足。交互语义共享owner不重写renderer。
- W21–24：iOS/Mac/Web真实设备、通知和跨端，W23原比例/四层信息架构/人体工学/无感操作/原动效、W24洁净交付、本地CI/配对发行；与W12/W17/W22划清共享文件。不能只让一个W23写CSS就算全部UX，W17/21/22/23及释放席共同承担UX01–08。T04独立实际设备/操作及人因报告，T02测真实响应/资源。
- E01：三轮771/历史题/失败轨迹逐条处置及证据；E02：软件工程研究、真实依赖、视觉和人体工学原件、许可/基线；E03：模型/账户/实际应用/工具/GenUI和MGRS/HCI适用合同。分批交付给owner，保存原证据不等待一次总报告。
- T01：需求/验收反证、形式化/轨迹、KB链、故障/五模型/历史；T02：Browser/CU/VM/资源/恢复/交互响应；T03：身份/权限/支付/机密化/外部效果；T04：真实入口整任务、导航/UX/GenUI/工坊/跨端/发行。T席冻结可执行独立oracle及结果清单，不能替实施者修产品。
 
执行波次：D0当即取证/核ledger与现有有效成果、冻结原需求/必需测试清单、真模型/宿主/权限与共享接口；T先做最小反证并隔离oracle，各独立修复叶子立即开始。D1完成验收guard/KB真实链，同时修产品P0接线与UX主线。D2滚动合流，真实产品全链/复合故障/局部UI验证与已覆盖历史回归；发现反例立即修，不等所有工作完成。D3固定整合候选，独立全适用门禁和原分母、真实用户任务/设备、五模型按真实预算推进、版本/回滚/双仓本地CI；D4在原有授权范围提交/同步固定配对候选及实证报告，正式生产/上架另按实际权威。没有就绪条件的工作记录缺口、具体恢复条件，释放其资源继续其他包；不得将BLOCKED写成完成。
 
## 7. 强制交付物与机器可查门禁
本轮每个真实任务下发包含原需求及revision、来源记录ID和正文引用、固定候选/配置、实际生产者消费者、精确写集、原/新增具名oracle、可反证负例、独立验收者、实际执行路径、允许权限预算、回执与回滚。不能用泛化“修复”“测试通过”结案。按原task/attempt/result/receipt系统，不建立第二动态真值库。静态附表 FULL_CLOSURE_GATES.json 列出新增门禁；施工者必须在原CI/晋级接口中实现独立机器校验与测试，而不是以JSON存在或自述证明通过。原已确认门禁按全文枚举，新增表是补充而非覆盖。
最终须给出：原始需求逐项映射及未验；771逐项处置及真实关联/原件可查、24/22/120/12/P01–12/FP01–12实际状态；277候选逐项服务+适用动作状态与真实证据；原历史题/五臂分母与待核；各端真实入口/人因对照、完整截屏和动作日志（脱敏私存）、实际model/host/artifact/receipt与oracle版本；反证、失效证据与未完成任务、已确认缺陷及永久回归；固定开发/发布/MGRS引用、实际本地CI执行与clean build、阻塞和用户必须处理的少数事项。验收表同时保存FAIL/NOT_RUN/UNVERIFIED，综合不得冒充全部完成。用户层只呈现实质成果、实际未完成和必要选择，工程细节渐进展开。
 
## 8. 研究核查入口（补充原归档，不替代原件）
- IronSpec OSDI 2024 https://www.usenix.org/conference/osdi24/presentation/goldweber
- Pilot Execution NSDI 2026 https://www.usenix.org/conference/nsdi26/presentation/li-zhenyu ; https://github.com/LiftLab-UVA/PilotExecution
- 原前轮T2C、TraceLink、合流/CI/变异/规格、Claw Orchestrator、Hermes、Browser-use等具体研究和上游记录：以771原档、前轮triage及实际恢复的文献索引逐条读回，不将标题当结论；对未访问全文/复现的结论明确范围。
- Horvitz, Principles of Mixed-Initiative User Interfaces, CHI 1999 https://doi.org/10.1145/302979.303030
- Amershi et al., Guidelines for Human-AI Interaction, CHI 2019 https://doi.org/10.1145/3290605.3300233 ; https://www.microsoft.com/en-us/haxtoolkit/ai-guidelines/
- Iqbal & Horvitz, Disruption and Recovery of Computing Tasks, CHI 2007 https://www.microsoft.com/en-us/research/publication/disruption-recovery-computing-tasks-field-study-analysis-directions/
- Weiser & Brown, Coming Age of Calm Technology, 1996 https://calmtech.com/papers/coming-age-calm-technology
- Parhi, Karlson & Bederson, Target Size Study for One-Handed Thumb Use on Small Touchscreen Devices, MobileHCI 2006 https://www.microsoft.com/en-us/research/publication/target-size-study-for-one-handed-thumb-use-on-small-touchscreen-devices/
- Apple Accessibility https://developer.apple.com/design/human-interface-guidelines/accessibility ; https://www.w3.org/TR/WCAG22/ ; 其余见现有design-system/references/APPLE.md。官方默认尺寸非所有CSS像素直接等价；使用真实设备验证。
 
本次指导制定未运行产品测试、未开启worker、未取得实际宿主或发布权限。所有新增门禁NOT_RUN。32席逻辑安排及任务组、指标补充为本轮施工设计；不得覆盖用户原标准或将尚未测量的体验阈值伪装为用户/行业指定数值。
