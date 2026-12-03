# Mimi T0=C0 · 统一主控、自主开发与持续维护（2026-11-28）
状态：PLANNED / NOT_RUN。基线为 AssistHub #478 `e252817c36253128622a8606dd32c2b31810a947`，不等于已发布版本。根 AGENTS 与实际 NEXT 优先。

## 用户决定（2026-11-28 更新）
**T0=C0=秘秘，是同一逻辑 Agent、同一工程主控责任主体，而不是前台秘书与后台总控两个模型角色。** 本条替代本计划先前 T0 向 C0 转交需求的设计。用户在正常手机/桌面会话说“开发这个功能”“把 TestFlight 做完”“检查秘秘故障”“修复”“看进度”“停止维护”，或已授权后台事件触发时，由秘秘自己理解目标、查询历史、制定和修订计划、拆包、派工、协调、收取成果、组织独立验收、跟进 Git/发布并向用户交付。禁止再设置接受秘秘转述需求的第二个 C0 Agent、独立规划模型、模型级代理总控或要求用户联系 agy。工坊、普通对话、后台维护是同一主控的不同入口/工作状态；可有不同会话、并发读取及隔离工作上下文，但均归同一工程身份和同一权威工程状态，工程决策只有一个有效 owner/epoch。不是要求一个永不退出的进程或无限长度上下文。

秘秘自身的统一主控固定使用 GPT，优先复用用户本人已登录的官方 Codex 客户端及订阅额度。由实际宿主确认可用 GPT model ID/effort/tier 后固定工程主控绑定，不按任务动态切换，不另设主控路由器。额度/认证/宿主暂不可用则等待并恢复同一主控；DeepSeek 与 GPT 的模型测试在独立测试范围进行，DeepSeek 不充当自动 fallback。施工 worker 与独立验收席可按实际授权选择模型。

保留现有确定性工程 control plane、账本、权限检查、调度、writer lease/epoch、Git 与 release authority：它们是秘秘直接调用的执行和约束机制，不是另一位负责决策的 Agent。秘秘取得既有 C0/Root 所需权威必须通过实际授权和原 succession 协议从旧 owner 完成移交；移交前不得并行发号施令，移交后旧 C0 不再作为独立模型主控运行。后台恢复、线程重建、模型上下文压缩后仍保持秘秘同一逻辑主控、原任务、决策与授权连续。

## 统一主控到执行的真实接线
1. 复用正常产品会话的可信 HostIdentity 和现有工具发现，接通统一主控的工程计划/派工/状态/停止等命名能力；优先复用 mimi_submit_plan、mimi_list_tasks、mimi_status 等已有管理任务接口及现有 Core 调度。若这些接口未接工程账本，新增最小宿主适配器/命名 port，禁止模型自行执行任意 shell/SSH 或写账本。验收看真实模型 tool schema 和 transport，不是提示词承诺。
2. 秘秘自身生成工程目标、证据 ID、固定 SHA、预期不变量及用户请求；宿主解析实际授权、预算、截止、允许仓库/范围和当前 owner/epoch。请求模型不提供 principal、grant、epoch、执行命令、凭据或自授权布尔值。沿用现有 request_id、原 run、attempt、claim/lease 和重放/对账规则。只有真实工程账本 durable ACK 后才可显示“已接收”，无绑定返回 WAIT_CAPABILITY，无在线宿主返回 WAIT_HOST。
3. 由秘秘（统一 GPT T0=C0）直接制定施工/验收席位及其模型、effort/tier、sandbox 和 write set，经现有确定性控制面核验并记入唯一账本；不将计划交给另一个 C0 模型再规划，秘秘自身固定绑定，不参与动态选型。实际主机仍沿用根 AGENTS 指定的授权 launcher（dispatch.sh/现有宿主入口；核验真实 argv 和 observed identity）。不构造第二套排程、控制数据库或 recursive worker。agent_discovery.py 将 agy 分类为 inference_only：它可提供推理/诊断建议，不能被冒充 full_agent 或执行宿主。写入任务选择真实可用、授权的 full_agent 或现有受控执行路径。模型/执行器不可用时明示等待，不静默 fallback。
4. 以证据→适用性→RED/确认缺失合同→最小 write set→GREEN→负例/真实入口→独立验收→候选 PR→状态读回为闭环。修复席不能修改验收者、阈值、权限或自评。原始失败、SHA、命令/退出、环境和实际效果计数保留；未知副作用先读回。秘秘在取得现有 Root 权威后经受控 Git 工具发布候选 PR；没有该授权则报告等待，不另设模型 Root；配对 Mimi-Superagent、required CI、平台实测和 release policy 原样保留。生产部署、自动合并需已有明确授权；默认先到已验证候选 PR。
5. 后台由已有持久调度触发健康探针/上游增量/回归。宿主外部轻量 supervisor 只监测现有 owner、恢复和回滚，不另建 Agent Runtime 或调度权威。宿主休眠、断网或关机时只能 WAIT_HOST；要实现真正无人值守，须在已授权在线宿主（现有 Mac 常驻或 VPS/受控工程机）验收从手机发起、退出客户端仍执行、跨重启恢复。不能声称本 PR 已提供在线主机。
6. 普通对话及时返回带 run/task ID 的受权接收回执，后台任务持续运行；同一秘秘主控按既有通知/ResultCapsule 消费真实进度、失败、PR、独立验收和待批准事项，主动更新工程计划并交付。任务完成 ≠ 代码合并 ≠ RC ≠ 生产交付。撤销维护授权只停止新增 dispatch，现有 attempt 先停止/对账并保留原证据。

## 初始知识库
- 原始交接 ZIP `V17R-evidence-handoff-20261127.zip` 已在用户历史文件中找回，SHA256 `7bae43b58f89fa2ba8ed991b5aebe2bbb4d30ddd7b8ad18d1d419e12f7eb8902`；三轮源字节核验一致，771条、1106规范链接、1402关联、571 GitHub threads。完整离线 SQLite ZIP SHA256 `c53651e39b5bfcd5cca320d38e5f1fda6d891d0a04b6093045f3830dc9848cd8`。原始 ZIP/DB 有完整未脱敏历史资料，遵循根 AGENTS 不直接提交私有 raw DB，也不进入发布 payload。
- 同仓上一轮 `../2026-11-27-harness-reliability-closure/` 的24种子和固定 SOURCE_MANIFEST 直接复用。新增 `SOURCE_LOCATORS.json`：已从三轮源档案提取771个原记录 ID、项目、分类、1106个 HTTPS 来源定位、1402条记录与链接关联（571 GitHub threads），剥离 query/fragment，不包含原始证据正文或私有会话。所有记录为 LOCATOR_ONLY，未经新一轮 upstream 查证。`RISK_SEEDS.json` 保存22项待复现风险。
- 初始化由授权宿主自动执行，不要求用户重新转发研究文件：在固定 Git checkout 运行 `python3 docs/plans/2026-11-28-t0-maintenance/bootstrap_kb.py --output /private/state/maintenance.sqlite3`（实际已授权的绝对路径，文件须不存在）；即可建立 LOCATOR_INDEX，覆盖全部771个来源记录。只有获得并核实原始交接 ZIP 后再用 `--archive /private/path/V17R-evidence-handoff-20261127.zip` 构建新的 FULL_ARCHIVE 候选并按迁移协议保留旧账本。禁止把 LOCATOR_INDEX 宣称为完整原始证据导入。
- KB 是可重建工程证据索引，而非第二动态工程验收/调度总账。真实任务、预算、attempt、owner、claim/lease、PASS/FAIL 等权威仍在已有账本。KB 只保存证据、适用性及权威 receipt/task ref。不要将 ZIP、DB、token、私有会话、模型请求原文放进产品包或第三方模型。后续增量导入以版本和来源哈希记录。
- 首先修复原 V17R 漏掉的证据传递，按完整原始记录判断适用性；找回 27 fail/5 unverified 的盲测轨迹及 394 strict MCP fail（不同层口径，不直接诊断）。优先 H01/H02/H05-H13/H18；已经被既有防护解决的风险登记原证明，不重复修复。

## 施工阶段与 owner
D0 原授权施工负责人读取实际 NEXT、主机、权限、容量/账本；取证席核完整语料和失败轨迹；冻结统一秘秘主控到确定性控制面/host port 的 seam、旧 owner 退出与授权移交、验收矩阵。D1 一席负责 KB 私有导入和实际 receipt 索引，一席负责统一秘秘主控的工程计划/状态/取消接线，一席负责现有 dispatcher/host port 与授权移交，另一席负责后台触发/supervision，修复席处理已确诊根因，独立 T 席只读产品验收。施工/验收席数及其模型/effort/tier 按真实容量配置；秘秘（GPT T0=C0）使用固定主控绑定，不复用旧固定席位分配，不动态更换主控。D2 在非生产隔离实例跑 RED→GREEN，保留现有预算、停止和 UNKNOWN 合同。D3 固定 SHA 并独立验收。D4 正常双仓配对和授权推广；不跳过已有 V17R 门禁。

## T0 的验收门槛（全部待执行）
- T0-01：正常手机会话自然语言提出检查/修复，在实际模型可见工具中调用；真实工程账本产生唯一任务；实际计划由秘秘本人主控身份提交，期间不转交第二 C0 Agent；用户不接触 agy/终端；返回 receipt/task ID。
- T0-02：同一用户重试、断网、退出客户端、冷启动后不重复派工；未授权 principal/profile/仓库、过期 grant、旧 epoch 零写入。
- T0-03：agy 只推理；full_agent 实际宿主由授权绑定决定，模型/provider/effort/tier/身份真实可查；缺在线宿主/额度/工具显式等待。
- T0-04：模拟外部源报告、实际运行故障、轻量探针，三种 trigger 汇入同一证据/派工通道，按 fingerprint 归并，后台无需用户再发消息。
- T0-05：注入一个真实可复现故障，自动定位、隔离修补、独立 RED→GREEN/真实路径和负例验证、候选 PR，回到手机真实可见结果；失败必须保持原证据，不能用 ACK 或 worker exit 0 代替。
- T0-06：控制器崩溃/恢复时无双 owner；维护自身故障时外部 supervisor 仍可阻止新任务和读回；未知外部效果不重复；停止、授权撤销、限额与 circuit breaker 生效。
- T0-07：受权后台运行至少一个完整故障循环，观察 24h 的 host liveness、预算、永久回归及其他会话不被干扰。此为建议验收窗而非已实测。两轮同因无新增证据 BLOCKED；不存在持续消耗模型或无限递归。
- T0-08：固定源/配对 SHA、洁净 Mac/Linux、原 required checks、V17R 未验项及灰度回滚真实验收；P11/P17/P19 外部阻塞保持可见。未获真实 gate 通过不能宣称 RC/生产完成。

## 自主开发、统一 GPT 主控与自主底座（用户确认）

### 目标与施工权威

秘秘不是 Hermes 上游的薄封装。Hermes 是已采用的参考/继承底座，不是产品设计权威。秘秘的产品目标、MGRS/权限与用户决定、已验证的产品行为和固定接口是施工依据。允许直接改造、替换、移除或重写与目标不符的上游实现，包括 tool loop、记忆/压缩、委派、恢复、模型接入和事件流；不为保持上游代码原样而增加绕路、套壳或重复运行时。先查 Mimi 实际安装态/现有 fork/patch/已验证行为；保留已正确实现的语义，补必要 RED/GREEN、影响回归、可回滚变更与来源/许可记录。不全量升级或回退覆盖秘秘既有修改，不因上游缺功能认定秘秘不能做。上游/其他项目的 issue 与源码是证据和可选方案，不是不可更改的架构约束。

自主开发和维护走同一个既有工程任务生命周期：用户目标或已授权后台异常 → 原任务/缺口与 KB 检索 → 秘秘（GPT T0=C0）持续制定/更新验收目标、依赖、写集 → 已授权 worker 隔离施工 → 实际测试和独立验收 → 秘秘通过原 Root 授权 Git/双仓同步/发布工具交付。普通开发不强求先有故障 RED，而须有可测需求和负例；维护必须确认缺陷或缺失合同再修。秘秘持续读取实际 ledger、NEXT、变更、证据、阻塞和恢复条件，主动推进待办，不将每轮当新项目。已存在任务不得重复创建；同因两轮无新证据只阻塞该 lane。目标完成、代码集成、RC、生产交付分别裁定。

7×24 指常在线 supervisor/确定性触发与可恢复工程任务，不是模型不停空转。复用既有 scheduler/routine、事件/派工账本和授权宿主，建议健康检查5–15分钟、上游增量每小时、回归每晚、洁净平台每周；实际周期/预算按宿主配置。发现已确认可修复问题即进入既有队列；空闲时无模型轮询。控制器掉线恢复原 run、owner/epoch、预算、待办及 UNKNOWN 效果，不重启一套主控。用户关手机不影响在线宿主；Mac 关机无其他在线宿主则 WAIT_HOST。先自动交付独立验证的候选 PR；已有预授权合并/灰度/回滚按原发布权威，不让模型自行扩大权限。

### 首轮 GPT 主控接线

固定 V17R 源码已有 `engineering/parallel_control/runners.py::codex_binding`（显式 model/effort/tier/sandbox、保留 HOME/CODEX_HOME 选择而不复制凭证）与 `deploy/hermes/plugins/mimi_orchestration/execution_port.py`（codex_jsonl 终态解析）。现有控制面的自主功能仍需真实 host binding。直接复用这些入口，在真实用户已登录且授权的工程宿主通过官方 Codex CLI 或 app-server 调用 GPT。由 Codex 自身管理原登录态与刷新；GPT 生成的工程决策就是秘秘的统一主控决策，直接通过现有受权命名工具进入确定性控制面；不构建另一个 GPT C0 对话角色供秘秘调用。秘秘宿主消费结构化结果和脱敏身份/额度状态；不将 token 转移至手机、产品网关、其他 worker 或 Git，不破坏已有 agent_task private HOME 隔离。需要另一台在线宿主时使用官方登录/受控认证配置，不冒充当前 Mac 的已登录状态。

先由实际宿主核实 `codex --version`、`codex login status`、官方 app-server `account/read`、`account/rateLimits/read`、`model/list`（按实际版本能力）；检查真实 ChatGPT 认证、固定可用 GPT model ID、实际 provider/账户绑定、effort/tier、是否有意外 API key/custom endpoint、批准预算。然后以现有 codex_binding 构造只读 `codex exec --json`，闭 stdin，用无个人数据的小型工程 fixture，要求输出结构化诊断/计划，经 host 校验才可进入 DAG。记录固定 SHA、实际请求/观察的模型、认证模式、终态、用量/额度窗口（无法观测记 UNKNOWN）、退出码和真实断言。通过才连接秘秘自身常驻主控，并按原协议完成旧 C0 owner 的实际移交。认证或额度不可用等待恢复原 GPT，不自动改 DS、不自动额外付费、不把构造 argv 当成功调用。普通计划/恢复使用持久 checkpoint 与官方可恢复 thread 绑定；若原线程不可恢复，从原权威账本恢复决策上下文，不能重复施工。

GPT 是秘秘统一主控的目标模型；另设受控测试会话验证 GPT 直接驱动 Mimi native Harness 的完整能力，并以独立 DeepSeek 测试作对照。测试不是第二工程主控，不获得在途工程的 owner/写权。优先使用符合资格的官方 Sign in with ChatGPT plan usage 或明确批准的官方 Responses API；官方计划用量适用于符合条件的本地/开源工具及获准私有应用，远程商业服务须确认资格。不是把 Codex 私有 OAuth token 当通用 API key。固定 Hermes pin c07501ec411b5364e5b12b7258c25a6a4c758545 的 codex app-server 文档列出原生 delegate_task、memory、session_search、todo 在上游 Codex loop 下不可用；这些只是上游当前限制，不是秘秘的限制。可改造 provider seam、工具桥或原生 loop，保持 Mimi 统一主控权威与功能；不要为了继承该上游限制而关闭 Mimi 已有能力。必须在真模型请求、跨轮记忆/工具、持续委托、GenUI/真实交付中实测，不能把纯 Codex loop 的结果当 Mimi native Harness 成绩。DeepSeek 与 GPT 在独立、等价的固定候选/评测条件下对照；不调度两套竞争主控，也不按分数自动替换秘秘的固定 GPT 主控。

参考（已查阅）：
- [官方 Codex non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode)：保存认证复用、JSONL/结构化输出、resume。
- [官方 Codex app-server](https://learn.chatgpt.com/docs/app-server)：按安装版本核实账户、模型、额度、会话接口。
- [官方 ChatGPT plan usage](https://developers.openai.com/siwc/quickstart) 与 [本地/开源接入说明](https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt)。
- [固定 Hermes runtime 文档](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/website/docs/user-guide/features/codex-app-server-runtime.md)。

### 新增强制验收（NOT_RUN）

- T0-09：真实已登录 Codex 使用本人订阅完成只读 GPT smoke；核对真实路由、模型/认证、额度与终态，权限未扩大、无额外 API 消费；原登录仍可用。若无法观测账单归属，不标该断言 PASS。
- T0-10：同一秘秘（固定 GPT T0=C0）从手机接收至少一个自主开发目标及一个可复现维护故障，由自身提交计划和决策、经原确定性 controller 派工、组织独立验收、执行授权 PR 与结果读回。核对实际主控身份、lease/epoch、计划与决策记录、worker 结果消费，证明没有另一个模型 C0 接收转述或接管决策。原任务和知识持续累积。旧 C0 owner 退出须有真实移交回执；换手机/关闭客户端、主控冷恢复、额度暂停恢复不另起 C0、不更换模型、不重复派工。
- T0-11：对改造过的 Hermes 接缝，真实产品覆盖记忆、工具发现/调用、权限、持续委托、GenUI、恢复和交付。不能因上游 app-server 限制而删现有功能；不改变已确认需求，受影响和下游回归均保留。
- T0-12：GPT 与 DeepSeek 的产品原生推理实验独立记账；固定相同输入、工具、上下文、rubric 与实际模型观察，完整记录执行/未验证/失败、时延、用量和副作用。Codex harness 路径与 Mimi native harness 分开统计，不将对照试验变成主控选型。
- 本次对固定源码和官方资料已核验；当前会话可用执行环境为 Linux，codex 与 hermes 可执行文件均不在 PATH，未获得真实在线宿主的 Codex 登录/额度/运行回执。以上验收仍 NOT_RUN；不要求用户复制提示词，待原授权宿主实施。

## 回滚
撤回本计划文件不会改变任何运行态。未来实现关闭新 maintenance trigger 和 admission，经已有 authority 停止新 dispatch，并协调/保留 in-flight 与 UNKNOWN；如需恢复旧工程主控，必须先协调秘秘持有的 lease/epoch 与在途效果，再按原 succession 协议明确移交，不能同时启用两个主控；回到最后验证的产品版本，保留知识库和既有控制账本。严禁重置用户任务或盲重放。
