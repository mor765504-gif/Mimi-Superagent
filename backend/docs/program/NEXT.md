# Mimi 当前状态与工作入口

## 2026-11-10：上下文、结果证据与已批准 Skill 接线

用户本轮已授权实际代码改造。产品基线为 `Mimi-Superagent@1dd86db66894ecabcd518be1e5cb1aac8d9fc462`
（既有 RC 候选），后续改动见[本轮实施与验证范围](../../../docs/plans/2026-11-10-context-governance-wiring.md)。
本段是新增源码状态；下面具名历史验收和部署证据继续按原版本保留。

已经实现：现有 Core 记忆投影按本轮任务跨授权 scope 选择并报告来源/省略；P6 工厂接入
ProductRuntime 的同一个 Core，`default`、`ai-daily` 的原生 Skill 读取实时检查发布头、源授权与文件身份；上游结果
通过现有 inbox 成为下游必需输入，只有最终请求包含及响应观测后才能确认其消费；
`mimi_tavern` 报告实际 bundle/profile/session，并保持压缩中未完成轮次的版本与 workspace。
安装清单和针对这些边界的回归、CI 一并更新。

这些是后续候选源码能力。Skill 发布启用仍使用真实私有宿主配置、原有批准和场景验证；
缺失配置明确 disabled。外部 process 尚不能确认必需依赖输入，现于占用资源前返回
`WAIT_CAPABILITY`，避免虚报消费并阻塞独立任务。没有部署生产、宣称 RC5 完成或改变旧验收结论。
RC5 之后再做的工具全面检索、Skill 全面三级披露和人格内容“三步减法”继续保持原顺序。

核对日期：2026-10-28。用途：统一项目状态、版本和证据入口。**先读本页，再读相关源码或报告。**

本页替换旧 NEXT 中混杂的九月状态和阶段性施工描述，仍是唯一默认项目状态与施工队列索引，不另建平行台账。详细运行状态继续由各 run 的原有账本维护。本次只是文档归一，不是重新验收、部署、启动新工程或修改人物。

## D0.3 总控执行入口（2026-10-29 指引发布）

D0.3 的 C0 在派工或接班前必须读 [C0-RUNBOOK](../plans/2026-10-28-d03-enterprise/C0-RUNBOOK.md) 和 [DISPATCH](../plans/2026-10-28-d03-enterprise/DISPATCH.md)。指引已从聊天整理为仓库文件：36条责任线、最多40个总活跃Agent的候选上限、事件驱动连续调度、唯一桌面C0、其他角色无头CLI、约300k当前上下文开始准备同一控制worktree的桌面接续；没有固定时间阶段门禁。

详细CONTROL/PARALLEL/RUNTIME使用指南内的固定来源 `31faf9811b587fe1fd071bf1ed585d097fb32fa6`，不能因main已有指南就认定原PR #416全部合入或已施工。本次只发布文档入口，没有修改现场派工器、启动worker、确认40路实跑或桌面自动接班，也不认定现场没有正在运行的D0.3。C0核对原run/owner/工件与后续相关差量，继承原deadline、预算和有效证据，不重启或重计时，不建立第二本账。

D0.3 先前有界进展见 [C0 V55](https://github.com/mor765504-gif/assisthub/blob/c337c9b6735d244d455edb3e6b2ab736e1019ffd/docs/reports/d03-20261029/C0-E7-ACTIVE-CONTINUATION-V55.md) 和 [C0 V56](https://github.com/mor765504-gif/assisthub/blob/aa3fb194346f58bc462a9ac214a8a9abad1689f9/docs/reports/d03-20261029/C0-E7-RESCHEDULE-V56.md)：原 run、T0、累计历史与预算继续，不设截止时间，不重建总控或另立账本。完整 D0.3 尚未验收完成。

**源码集成与受控验收分开。** 财报后端 [PR446](https://github.com/mor765504-gif/assisthub/pull/446) 和前端 [PR37](https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/37) 已合入，各自当前 main 已核对；runtime 32–35 与 [gate 36](https://github.com/mor765504-gif/research-agent-v2/pull/36) 按各自证据范围接受。已通过有界的同槽自动收集与续派；全局 SDK 覆盖、实际总数及 36 路利用率仍为 UNVERIFIED。财报合入和受控结果不等于客户、完整 RC 或生产验收。

后续[单条当前回执接续验收](https://github.com/mor765504-gif/assisthub/blob/c4b945d3bb8d8feaeadc05a2bfbb9c8c5b6ffebe/docs/reports/d03-20261029/C0-E7-ACTIVE-CONTINUATION-V57.md)记录调度仓库 [PR37](https://github.com/mor765504-gif/research-agent-v2/pull/37) 已合并并安装：FIFO 阻塞修正经定向验证，原权限下仅一条 S01 已收取记录完成当前取证，旧字段与回执保持，原会话派工及退出收取通过。这不证明历史原件字节、包语义验收或批量历史释放。

**本轮调度原型已跑通（2026-11-02）。** 用户明确只推进 vNext 调度全链，不新增专门验收目标；[C0 V58](../reports/d03-20261029/C0-E7-VNEXT-PROTOTYPE-V58.md)记录 [调度 PR38](https://github.com/mor765504-gif/research-agent-v2/pull/38) 已正常合入：原 run 清单、准入/写集、真实派工、自动收取补派及同清单恢复返回 COMPLETE，两个原生任务 EXITED 0 并收取，未重复启动。36 线图与运行指南已交付；40 是总预约上限，不把 36 条线或保守占位称为 36 个实际活跃 worker。全机器 SDK 清点不作为独立就绪施工前置，其他业务/provider/客户/生产本轮延期；不重开已完成工作。

历史证据继续有效，旧快照用于追溯，不覆盖上面的当前源码集成状态。Host439、UI35、Mac440 和 Native issuer442 的原有合入范围不变。

[Schema41](../reports/d03-20261029/SCHEMA41-363.md)已通过 C0 实际111项 Core、3项完整源码提取/离线生命周期和1项安装清单检查；PR443 六项检查成功，正常合入 de00e8b，当时 Git 主线为41，生产迁移另计。[后续消费证据](../reports/d03-20261029/FINANCE-UID-POST-V33.md)记录财报六个控制场景分别通过（包括同进程重开恢复）及 Linux Core0/School995 八场景通过；全 Gateway、硬进程崩溃和最终版本组合属于后续范围，本轮未继续扩大业务验收。豆包 App 对照由用户暂缓，保持未执行，不宣称胜出；其余原调度、客户、资源与生产边界保留。真实 provider、客户质量和生产边界继续暂缓或另行验收。

## 子任务审批打包修复候选（2026-11-10，未部署）

基于 `Mimi-Superagent` 的 `release/mimi-rc-20261105` 固定版本 `1dd86db66894ecabcd518be1e5cb1aac8d9fc462` 修复：`native_bridge.run()` 原先依赖未随插件分发的 `deploy.hermes.patch_hermes_approval`，独立安装后在子任务执行时失败。审批 scope 与两个 ContextVar 现在统一由随插件安装的 `mimi_orchestration.approval_runtime` 提供；完整 CLI 清单同时包含新文件，Hermes approval hooks 的两种旧导入名使用同一份状态。

[官方部署脚本](../../deploy/gha/mimi-vnext-deploy.sh)增加停服前的隔离执行预检；[组件说明](../../deploy/hermes/plugins/mimi_orchestration/README.md#verification)列出实际子任务路径、审批状态恢复和独立分发的回归入口。测试包含原错误导入、缺文件与 `.pth` 污染的失败场景，保留原审批拒绝和部署后真实 DS A→C 金丝雀。本次属于代码修复候选，没有执行生产部署、重启网关或合并 PR #17；本地受控回调通过不等于真实 DS 或现场审批验收。回滚代码时撤销本修复提交；生产部署仍使用原脚本的备份与回滚流程。

## 统一执行网关候选（2026-11-07，未部署）

`Mimi-Superagent` [PR #15](https://github.com/mor765504-gif/Mimi-Superagent/pull/15) 基于整合候选 `a8c5bd8a860888e3fa082d3178f9c6f9c534716f`，复用现有 Runtime/SessionDB、NativeExecutor 回执和 Core 授权，加入 opt-in CLI 进程路由与受限 AGY 推理端口。原生 Hermes 仍为默认；不新增数据库或调度器。私有宿主配置、执行生命周期、包装清单和现有进度读回一同接线；详情与实际测试见[实现记录](../plans/2026-11-07-execution-gateway.md)。这是代码候选，不改下列原有部署事实，不代表所有模型 CLI、全部终端/MCP 路径、OS 沙箱或 24 小时现场验收已经完成。

## 网关 / Harness 调度 v1（已合入及网关部署）

用户冻结的 v1 架构已进入产品实现候选，见[实现与验收记录](../reports/2026-11-02-mimi-orchestration-v1.md)。接单/状态推进、原生执行、输入版本控制与网关装配在独立 feature 分支交付；原生代码的隔离 provider-fixture 检查与真实模型验收分开。用户已纠正模型范围：Astra 仅用于工程角色，原型沿用现有 DS；Codex/Astra 探测不再作为前置。真实 DS 最小 A→C 链已通过；随后差量实跑观察到并行、排队、修改实际消费、自动续派及在途 writer 接续。B 回执有效收取且无重复，但回复未满足声明的精确条件，原四任务断言仍 FAIL；详见报告及只读回执。**不扩大为全部结果/六场景通过**。该记录不改变上方原 D0.3 的已接受范围。[PR451已合入并部署网关](../reports/mimi-orchestration-v1-deployment.md)，已安装模块真实DS小scope验证通过；生产网页/API真实收单仍未验证。

## 当前结论

- **UI26 已按原有范围完成工程验收，前后端已合入 main。** 后续分析继承已接受的结果，不把它重新描述成“前后端未接通”“功能尚未验收”。
- **Persona runtime 已有专项验收与部署记录。** 人物内容 v2 则存在“PR 尚未合并，但有部署记录”的明确差异，不能把 main 的卡直接当作线上人物。
- **上下文与记忆不是待建系统。** 现有 `mimi_tavern`、`mimi_memory` 和 UI26 U05 的实现与证据分别读取；优化假设不等于已确认故障。
- **零访问网关目前是设计归档。** 不得把 Issue #411 当成已经实施、测试或部署的安全能力。

这些结论各有范围；“工程验收已完成”不扩大为未记录的生产行为，“未读取生产现场”也不倒推成“功能没有实现”。

## 状态标识

| 标识 | 含义 |
|---|---|
| `MERGED` | GitHub 确认已合入相应主分支；不等于部署。 |
| `ACCEPTED_SCOPE` | 在链接报告写明的版本、环境、断言范围内已验收；保留原报告边界。 |
| `DEPLOYMENT_RECORDED` | 有具名版本、时间和环境的部署记录；不是本次现场探测。 |
| `REPO_LIVE_DRIFT` | 仓库集成版本与部署记录中的版本有差异，必须分别说明。 |
| `DESIGN_ONLY` | 设想或方案，不构成实现、验收或部署证据。 |
| `HISTORICAL` | 固定旧版本或旧阶段的记录，仅用于追溯，不能直接描述当前状态。 |
| `UNVERIFIED` | 当前问题所需证据未核实。不得替换成“未实现”“失败”或“没有”。 |

标识可以并存，不是互斥的进度阶梯。例如 Persona v2 可以同时是“未合并 + DEPLOYMENT_RECORDED + REPO_LIVE_DRIFT”。

## 核对基线

以下是本次文档修改前读取到的 Git 对象，不是给未来的 main 设定固定版本。以后主分支前进时，先确认改动范围；纯文档更新不使未变产品路径的原有验收失效。

| 对象 | 固定版本 | 用途 |
|---|---|---|
| 后端集成主线 `mor765504-gif/assisthub` | `12f1e29d93054e84f0dbc9b4ae8993281874e6ff` | 本次源码与文档查询基线；包含 UI26 后端合并。 |
| 前端集成主线 `mor765504-gif/mimi-ui-integration-lab` | `e55cd2704579ea0fc8ccf09e17b01066ed33d6f8` | 本次前端 main 指针；不把它改称所有历史测试的执行版本。 |
| UI26 已接受候选 | 后端 `12b54a99ec10a4ccd15f0545275ab23cf363b66e`；前端 `7940c2f9d33e015b8a185b3d144cde2ddb51de57` | 候选与继承证据的版本身份。 |
| UI26 证据分支 `control/ui26` | `a65ac10efce1c0e2d7f2316666d7db52c550378d` | 固定本次读取的最终证据索引；后续动态状态仍读该分支原账本。 |
| Persona v2 PR #380 | `dfc23130694e13ba531989583f3205d4a564e94e` | 未合并 PR 及其部署/盲测报告的查询版本；不冒充 main。 |

## 当前状态表

| 工作面 | 状态 | 认可的事实与主要依据 | 不应混淆的边界 |
|---|---|---|---|
| UI26 前后端与 36 项功能、U26 注入 | `MERGED` + `ACCEPTED_SCOPE` | 后端 [#407](https://github.com/mor765504-gif/assisthub/pull/407) 合并为 `8363054ddbdcca889264399f775988e0b91abfee`；前端 [#27](https://github.com/mor765504-gif/mimi-ui-integration-lab/pull/27) 合并为 `96e803eac693da467010a30038c474feacac3bf1`；[最终证据表的 Final C0 outcome][ui26-final] 记录候选接受及六项候选 CI 通过。 | 保留原报告对真实模型、隔离运行、fixture、外部效果和生产的区分。不因报告前文的历史 pending 或保留的失败记录否定最终接受结论，也不把失败改成 PASS。 |
| Persona runtime / `mimi_tavern` | 已有实现 + `ACCEPTED_SCOPE` + `DEPLOYMENT_RECORDED` | [2026-09-25 专项验收][persona-runtime] 记录 runtime 不变量、请求装配、临时 home/回滚及三窗口只读冒烟；记录部署版本 `fc4967a`。 | 这是具名旧版本的有效专项证据，不是对 2026-10-28 所有线上场景的重新测试。人物运行机制与人物内容版本分开。 |
| Persona 内容 v2 | PR 未合并 + `DEPLOYMENT_RECORDED` + `REPO_LIVE_DRIFT` | [#380](https://github.com/mor765504-gif/assisthub/pull/380) 当前 open；[v2 报告][persona-v2] 记录 2026-10-25 18:21 +08 在四个 profile 加载 `mimi-persona-v2-20261025`，并记录六题盲测。 | main 的 card 含尚未上线段落，线上含仓库没有的示例/选用差异。不得从 main 重建后直接覆盖线上；本次未登录 VPS 复读。手机端品味验收与加载成功不是同一结论。 |
| 上下文装配与 Core 记忆 | 已有实现；U05 为 UI26 `ACCEPTED_SCOPE` 的一部分 | [mimi_tavern 源码][context-engine]、[mimi_memory 接口与行为][memory-readme]；[UI26 U05][ui26-final] 记录记忆恢复、撤回后下一次请求不注入等断言。 | 源码能力、主机启用配置、实际请求载荷、体验评估分别取证。2,000 字符是记忆提示块预算，不是总上下文窗口。未实现的可选 hook 不等于整个上下文系统缺失。 |
| Hermes 搜索策略 v1 | 代码集成见 [PR #453](https://github.com/mor765504-gif/assisthub/pull/453)；`DEPLOYMENT_RECORDED` + 桌面后台单题 `ACCEPTED_SCOPE` | 实现 `c6f79ed` 已装 VPS default；[接入核对](../../deploy/hermes/plugins/mimi_search_strategy/README.md#2026-11-03-接入核对与生产进程后续记录)保留原生桌面策略输入、2 次搜索及 2 次提取成功证据，并关联 2026-11-03 01:03 +08 生产新 PID `1787235`、启用列表仍含该插件的原始读回。 | 后续 gateway 已重启，不重复安装/刷新。生产 gateway 搜索请求尚未单独取证；首次 CLI 7 次拒绝及 4 引用仅 2 正文提取的边界保留。此轮只读后续记录并集成代码，不改模型/provider/人物/记忆/权限，不宣称全面搜索质量提升。 |
| 零访问隐私网关 | `DESIGN_ONLY` | [Issue #411](https://github.com/mor765504-gif/assisthub/issues/411)：客户自付 Token，Harness 统一隐私路径，中心网关运营方不可读的目标。 | 不宣称已实现 TEE、端到端零访问或生产部署；普通 API 脱敏与全链路零访问不混同。 |
| D0.3 supervisor 测试夹具 | `ACCEPTED_SCOPE`（本地候选） | [Mac fixture 263](../reports/d03-20261029/MAC-SUPERVISOR-FIXTURE-263.md)：同 token 调和并拒绝 UNKNOWN 发布；C0 定向 22 项通过，exit 0。 | 只修改测试夹具；生产 supervisor、CI 延迟根因、远端检查和合并状态分别核对。 |
| 代理/VPN 修复与容量调度 | `DEPLOYMENT_RECORDED` + 部分验收（2026-11-02） | [现场记录](../reports/2026-11-02-vpn-recovery.md)：真实区域模板与u1订阅补域名、netlog部署；Mac刷新保留分流，Codex真实请求通过。 | Claude账户限制未解除；全局容量/其他设备/VPS完整模型业务未验收；GitHub集成与部署分别核对。 |
| VPS 当前整体状态 | 本次现场状态 `UNVERIFIED` | 具名部署报告、[SERVER_STATE](../SERVER_STATE.md) 和 `state/vps` 是各自带日期的证据源。 | 本页没有执行现场探测。不能从 main、PR 状态或文档日期推断现在运行的所有服务版本。 |

### 已验收结果如何延续

读取 UI26 最终证据表时，必须读到 **Final C0 outcome**，不能只摘“at reconciliation time ... pending”。后端/前端 PR 正文里保留的 “main integration remains pending” 也不能覆盖 GitHub `merged=true` 的实际状态。

最终证据仍保留整轮 live browser 超时、Mac 全套 host-context 问题等原始结果。应报告“已接受的候选 + 明确保留的原始边界”，而非将局部失败扩大成整个产品未验收。个人账户/库/registry 绑定与数值阈值是报告列明的后续配置，不据此重新判定工程未完成。

本页不复制 36 项的第二份验收清单，也不新增一轮全产品门禁。需要重新测试时，必须指出改变的代码、配置、接口、环境或新的反例，以及它具体使哪一项既有证据失效；只处理受影响范围。

## 本轮关注点，不是新的施工授权

2026-10-28 用户明确将注意力放在 **persona 与上下文管理**，并要求先统一仓库状态。讨论从已经验收的基线开始，不退回“重新建立 Agent 基础功能”。

- Persona：使用正确的人物内容版本，区分 runtime 验收、用户盲测、部署加载与现场体验。先确认 v2 的 repo/live 差异，不自动合并 #380，不自动部署。
- 上下文：区分人格装配、对话压缩、Core 长期记忆注入和显式回读。关于相关性排序、示例触发、人格漂移的推论是**待核实的优化假设**，没有复现证据前不登记成已确认故障或必做重构。
- 隐私：按 #411 保留中心化隐私服务与 BYOK 方向；实验和实现需单独明确范围，不因记录设想而声称安全已经实现。

## 后续读仓库的固定方法

1. 先读本页并查看相关主分支/PR 当前指针。先确定用户问的是集成代码、已验收候选、部署版本，还是体验；不要混成一个“现在”。
2. 沿本页指向的源码、最终结论与部署记录读取，使用明确的 `repo + ref/commit + path`。搜索只负责定位，片段不能替代完整结论；文件名日期不替代 Git 状态。
3. 对“功能不存在/尚未验收”的判断，先排查已合并 PR、最终证据和既有运行链。没有找到只能写“本次未找到”；不据此要求重做。
4. 不把本次阅读旧报告说成新跑测试；不把主分支内容当现场文件；不把用户提的担心或助手的优化建议自动变成缺陷。
5. 冲突按事实种类回到权威源：合并查 GitHub，验收查固定版本最终结论，部署查具名环境/时间回执，用户偏好查其决定与对应版本。冲突未解时分别保留，不挑最乐观或最悲观的一条拼起来。
6. 结论至少写清“对象/版本、已知状态、证据、未核实范围”。旧证据有新适用理由时说明继承范围，不改标成当前版本重测。

## 更新规则

相关变更的 owner/C0 在原交付记录上更新证据，并同步本页受影响行：记录对象版本、状态、来源和观测日期。运行期间的计数、进程状态及任务尝试仍写原账本，不复制到本页。新分析不能无证据降级已接受状态，也不能凭“代码存在”升级成生产验收。

文档索引更新只需检查差异、链接、锚点与写入范围，不运行未受影响的产品测试，不更新历史全仓校验和，不触发部署。

## 既有工程入口与历史兼容

### D0.2 disposition (2026-10-18)

原 D0.2 R1–R7/I0 队列于 2026-10-12 退役；vNext18 自 2026-10-18 承接尚未完成的能力，保留已合入成果，不机械重开旧 PR。稳定范围见 [vNext18 CONTROL](../plans/2026-10-18-vnext18/CONTROL.md)，原运行账本位于 `codex/vnext18-c0-20261018:work/vnext18/STATE.json`。本次不重判该 run 的阶段，不用旧 CANDIDATE / PRODUCT CODE NOT STARTED 文案覆盖后续成果。

### vNext18 (2026-10-18 起)

上面的稳定计划与原账本继续承担各自职责。本页不另建运行账本，不启动或停止现有任务。工程模型、推理强度、服务档位与接续按 [PRO_FIRST_ENGINEERING](../architecture/PRO_FIRST_ENGINEERING.md#4-current-orchestration) 的动态指定规则，不沿用历史固定角色型号。

### 9. Carried over from the 2026-09-29 programme

[原有常设决定与当时验收项的完整固定版本][legacy-carried] 保留在原提交和原相对路径。仍适用的单写入者、授权、回执、数据保护和产品约束不因这次整理失效；旧模型指派服从上面的现行规则。旧条目中的“待验收”只描述原日期，必须与后续结果对照，不能自动转成今天的待办。

### 历史正文与其他入口

[整理前 NEXT 完整正文][legacy-next] 原样保存在固定 Git 提交中，相对链接仍按原位置解析。旧架构、Lark 卡、日历、Frugal、School、收敛工程等历史细节从这里追溯；不再把混合多个日期的旧正文直接当作当前状态。未列入本页不代表删除产品需求或取消已有授权。

长期约束见 [AGENTS](../../AGENTS.md)、[REPOSITORY](../architecture/REPOSITORY.md)、[LEAN_CORE](../architecture/LEAN_CORE.md)；完整需求仍见 [CAPABILITY_COVERAGE](../architecture/CAPABILITY_COVERAGE.md)。尚未落地方案见 [plans 索引](../plans/README.md)。

方向类研究（工具清单、方向复盘、竞品对照、架构线）归档在 [reports 索引](../reports/README.md)：只放分析，不构成状态结论，与 `docs/architecture/` 冲突时以后者为准。

## 本次文档归一的验证与回滚

写入范围：`README.md`、`AGENTS.md`、本页。只统一状态入口、版本标识和读取规则；不改代码、人物、配置、原始验收报告或任何运行账本。历史正文通过固定版本保留。验证范围为文档差异/链接/锚点及 GitHub 回读；不声称执行新产品测试或生产检查。

回滚只撤销本次文档提交，不回滚产品版本，不恢复任何旧生产配置。

[ui26-final]: https://github.com/mor765504-gif/mimi-ui-integration-lab/blob/a65ac10efce1c0e2d7f2316666d7db52c550378d/work/ui26/evidence/final-candidate-acceptance-20261027.md
[persona-runtime]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/deploy/hermes/persona/evals/REPORT-2026-09-25.md
[persona-v2]: https://github.com/mor765504-gif/assisthub/blob/dfc23130694e13ba531989583f3205d4a564e94e/deploy/hermes/persona/evals/REPORT-2026-10-25-v2.md
[context-engine]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/deploy/hermes/plugins/mimi_tavern/engine.py
[memory-readme]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/deploy/hermes/plugins/mimi_memory/README.md
[legacy-next]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/docs/program/NEXT.md
[legacy-carried]: https://github.com/mor765504-gif/assisthub/blob/12f1e29d93054e84f0dbc9b4ae8993281874e6ff/docs/program/NEXT.md#9-carried-over-from-the-2026-09-29-programme
