# V17M · Acceptance

定义的是本轮验收场景和所需证据，不是结果。沿用根 AGENTS 与 V16/V17/V17P 验收；各节点以 PASS / FAIL / NOT_RUN / UNVERIFIED 和原实际 stage/evidence 记录。测试只在允许环境运行，任何外部写入/消费均使用已有授权与预算。验收席与实施席独立。以下十项均为本轮必须覆盖的目标；不适用的具体 provider 或平台要按真实使用范围和既有发布合同明确，不能静默减分母。

| ID | 场景与可核查断言 | Owner |
|---|---|---|
| A01 | 真实环境盘点/迁移：全量实际使用能力清单、来源与 scope 可追踪；dry-run 不修改原客户端；同一导入重跑幂等；需重授权与不能迁移项明确；实际工作流验证覆盖率。VNext18 选型与入口补充（`PLANNED / NOT_IMPLEMENTED / NOT_RUN`）：复用固定版本 Hermes Agent Importers（实测 OpenClaw/Claude Code/Codex/Cursor/Grok Bot 等支持范围）+ LibreChat（ChatGPT/Claude 历史）+ Gemini Google Takeout + 快速记忆导入（V17M 控制/去重/回滚）；**四向去向**（对话→`Chat History`、附件→`Library`/DSH 预览、长期记忆→`Memory Management`/Mimi 四层记忆单库检索、Skills 与 MCP→`Capability Center`）；**入口放置**（仅 `Settings > Personalization > Import and Migration`〔顺序 `Custom Instructions` → `Memory` → `Import and Migration`（副标题 `ChatGPT, Claude, Gemini and other agents`） → `Interaction Preferences`〕、首次启动模型与执行环境配置之后、记忆管理「导入现有记忆」三路由复用同一组件；废止此前单独「数据管理」入口；能力中心与资料库无导入入口、无新增一级导航、冻结 R2 布局不变）；固定上游版本并保留 LICENSE 归属；分项列明 ①真实来源导入 ②重复导入去重 ③回滚 ④四层记忆检索与四向去向路由 ⑤附件入资料库及 DSH 预览 证据，未实施/未实测须明示 | T01 |
| A02 | 从普通聊天或明确 @ 指定真实外部 Agent，原生 session ID/工作目录/能力正确；至少两项不同原生执行器实际协作（实际在用不足两项如实记缺口）；停止/失败/续接有真实回执，返回可用文件/代码结果；无假 steer/错误 fallback | T01 |
| A03 | 实际应用 MCP 由主脑 tools discovery 进入普通 chat；真实 read-only 任务、适用 OAuth、stdio/HTTP、CLI/Mac owner 与状态一致；撤权、账户/作用域冲突、冷重启不再错误调用；合法应用副作用测试另需用户批准 | T01 |
| A04 | 调控件 2→3、确认保存、普通打字“按现在继续”，真实模型输入有 3；先问无关问题、刷新再问仍保留当前对象。入队 3 后改为4，旧任务实际使用3；过期版本/跨会话/错误分支拒绝，未确认草稿不伪称保存；steer 真确认才标已引导 | T02 |
| A05 | 选两条真实来源，委派 Agent，回到同一任务；选产物第2版，后续只改指定部分，真实引用/版本/字节可读回；复制/plain/API/CLI/模型后续读取保留主要事实、出处和选择；局部失败不会吞正文 | T02 |
| A06 | 脱敏融资与开放研究案例：用户能理解每次提问、无需先接受预设分类；AI 主动提供合理新方向但区分假设；反问、纠正、跳过、换方向、回访分支、总结与执行可自然切换；真实模型对照 baseline，人工盲审准确理解/增量价值/可行动性 | T03 |
| A07 | 学习材料引用真实；生成讲义不等于已读；一个概念答对不等于全课掌握；反复卡住时改为提示/解释/例子；材料/大纲改动与反证不抹历史却重新判断；脱离辅助的独立应用检查和恢复；真人学习效果与模拟检查分别记录 | T03 |
| A08 | 持续委托从旧系统迁入，唯一执行归属、条件/期限/原回执保留；关闭前端后真实宿主继续，恢复后状态正确；重启、未知效果不重复触发，回滚不会两边同时启用 | T01 |
| A09 | 真 Mac WKWebView + Web/CLI：普通使用、390px 窄屏、布局与键盘焦点、真实进展、能力授权返回任务、对象/状态恢复；适用的 Cua/EgoLite/VM 真实机与 TCC；晚到数据、用户编辑保护、部分失败、文本 fallback；各层证据独立 | T02 |
| A10 | 源仓完整本地 CI、正常 GitHub 上传，私有发布仓真实配对同步、双方远端 SHA/来源锁回读及本地洁净检出复验；远程 required/product/engineering 等原必需检查实际通过；Linux clean build，Mac 装包及 CLI；依赖/SBOM/NOTICE、干净安装/升级/卸载与恢复、映射一致性；公开发布/生产仍另行授权 | T03 |

## GenUI 和回应质量专项

固定任务：参数比较（控件值和图形同步）；开放选题（能自然深入或横向展开）；概念解释（图确有价值才用）；文献比较（来源随复制/选择保留）；工具结果（不重新编造数据）；成果续作（版本及回执）。增加负例：普通事实不需要表单；不懂时不能继续同一句追问；缺真实 ref 时降级；未完成/失效操作不能提交。分别记录语法/组件可渲染、交互可用、结果正确、后续模型真正能读、用时/调用次数（UNKNOWN 不填0）。未测用户学习保持或创造力不宣称改善。

## 继承门禁与最终合流

P11 OAuth、P17 真实付费模型、P19 Linux 构建；V16/V17 的图搜/真实 provider 流、OAR、TCC、真实 EgoLite/GUI VM、Windows/Linux/跨机适用项按原验收保留。V17P 主机 21/21 和原 WKWebView/CLI 是历史证据，只有明确不受本轮影响的节点可带理由复用。W11 提供原失败 CI 日志或访问限制，不能从空 steps 断定原因。T 席先以低层单元/协议确定缺陷，再用非沙盒授权环境执行所需真实测试；禁止把 fixture 模拟账号算 OAuth、测试服务器算实际用户任务、Socket EPERM 算通过。

固定同一候选 commit/tree、环境、账号作用域、制品哈希、真实调用方式、时间、命令与退出码；receipt 包含 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact。模型自报、截图、进程 liveness 不单独证明成功。适用的无副作用测试必须独立于生产；外部效果 UNKNOWN 先读回，不盲重发。C0 汇总原账本和 NEXT，不建新动态验收账本。CODE_INTEGRATED 可通过不代表 RC_ACCEPTED；所有必需真实门禁达到才可宣布 RC，生产另行执行。

建议 RC 后进行七天个人真实使用验收，以研究、开发、办公、创作、持续委托尽量从秘秘发起；原客户端作为备用，记录每次不得不离开的原因（能力缺口、操作麻烦、无法恢复、结果不可靠、发现困难）。七天为提议的体验观察期，不当作已完成或用户已授权的强制日期，不延伸原预算/截止条件。目标实际工作覆盖率逐项验收，非功能数量。

## A10 最终双仓交付细分断言

- A10.1 SOURCE_LOCAL_CI：固定源 SHA/tree；按源仓实际 workflows（基线 convergence-tests.yml、mimi-product.yml、public-extract.yml、installed-student.yml 等适用项）复跑完整必需本地命令与真实平台/依赖；保存日志、退出码、原失败及未运行项。旧 yml 名只作定位，最终以固定候选工作流为准。
- A10.2 SOURCE_PUSHED：GitHub 实际可读取源提交、候选分支、正常 PR；main 是否已正常合入单列，未经 required checks 不绕过保护。
- A10.3 RELEASE_PAIRED_AND_PUSHED：在 Mimi-Superagent 私有仓真实生成配对源码、更新来源锁、正常提交/push/PR，远端可读；固定源 SHA 可追溯，检查选定路径映射、排除、overlay、哈希及独立资产，不接受只交脚本或 diff 方案。
- A10.4 RELEASE_LOCAL_CI：实际执行配对仓 workflow（基线 context-governance.yml、execution-gateway.yml、paired-source.yml，以最终版本为准）和适用的源 CI helper、安装/产品/原生宿主测试；保留各平台证据、真实运行回执和来源映射。
- A10.5 FINAL_READBACK：从两个已上传 SHA 洁净检出复验实际配对对象、安装制品与受影响完整门禁，记录最终 PR/main、GitHub checks、源码/配对 SHA/tree、source lock、环境与结果。若正式合并树与已测候选一致，记录可复用依据；否则重验。只有全部必需门禁通过才把 RC_ACCEPTED 写为 PASS；本地 CI 与远程 checks 分列。远程外部阻塞时仍应完成候选上传和配对分支同步，A10/RC 保留未关闭；不冒充正式晋级。生产状态不因同步改变。
