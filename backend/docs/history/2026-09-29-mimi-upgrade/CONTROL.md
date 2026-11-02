> **已归档（2026-10-01 收敛工程 C0）**：本目录为 2026-09-29 秘秘升级的历史施工计划与 2026-09-30 交接，**不再有默认施工权**，其中启动 prompt 不得作为当前命令执行。仍有效的决定和未验收项已迁至 [NEXT §9](../../program/NEXT.md#9-carried-over-from-the-2026-09-29-programme)；当前施工依据见 [收敛工程 CONTROL](../../plans/2026-10-01-convergence/CONTROL.md)。

# 秘秘本轮升级：总控入口

日期：2026-09-29  
状态：方案已批准；本文件与同目录其余文件属于施工前置指导。产品代码、付费 API 实测、VPS 部署尚未因本文档自动执行。

本目录是本轮唯一总控入口。它不取代现行架构文档，也不删除原有 AH-001…AH-112 产品范围。总控先读本文件与 WORKPACKAGES.md，再按当前工作包读取对应规格和源码；worker 不重读整段历史聊天。

配套规格：
- [EXECUTION.md](EXECUTION.md)：Luna、函数调用、公网/GitHub、usage/evidence。
- [FRUGAL.md](FRUGAL.md)：既有机票链恢复与智能增强。
- [EBOOKS.md](EBOOKS.md)：中英文电子书搜索、获取、核验、交付。
- [SCHOOL.md](SCHOOL.md)：指定教材学习、记忆与秘书 Skill。
- [SUBSCRIPTIONS.md](SUBSCRIPTIONS.md)：订阅资产、余额观测与提醒。
- [WORKPACKAGES.md](WORKPACKAGES.md)：P0–P9 施工接口、测试、停止条件和回滚。

## 1. 本轮目标

本轮不是重写 AssistHub，也不是搭一个新的通用 Agent 平台。目标是保留当前 Hermes + Lean Core，把几个新增能力以独立功能流程接入：

1. 恢复并真实验收「勤俭持家的秘秘」既有机票链。
2. 增加统一、低成本的语言执行接口，运行时主要交给 GPT-6 Luna。
3. 增加公网与 GitHub 调查能力，结果必须带来源与覆盖缺口。
4. 在 Frugal 窗口增加中英文电子书搜索、版本识别、文件获取与交付。
5. 增加独立「准备读博的秘秘」窗口，只学习用户明确喂入的书。
6. 把阅读知识、技能候选、正式秘书 Skill 分层保存并支持撤回。
7. 增加订阅资产基础版，管理套餐、账单/余额观测、续费与提醒。
8. 把新增模型调用接入现有 usage/health，而不是另起账本。
9. 不顺手重构 VPN、SRE、Google、Moodle、研究代理、人设主卡和网络路由。

「准备读博的秘秘」只是戏谑名，不负责用户博士申请、导师选择或读博规划。

## 2. 两套模型分工必须分开

工程施工：
- Opus 5.5：总控。负责读计划、派发一个工作包、审必要 diff、决定下一步。
- GPT-6：worker。负责当前工作包的实际代码、测试、局部故障定位。
- 工程 worker 使用实际工程环境已登录的 Codex/开发工具，不默认偷用秘秘运行时的 OpenAI API key，不默认全部 high reasoning。

秘秘运行：
- DeepSeek：保留当前聊天、人设、意图理解和工具选择职责。
- GPT-6 Luna：承担明确的廉价语义劳动，如搜索、筛选、抽取、版本判断、阅读笔记和技能草稿。
- Python/API/浏览器：承担计算、下载、状态、授权、版本、校验和回执。
- 业务功能决定流程；模型只是具体步骤的执行资源。

不以 OpenRouter、免费账号轮换、自动模型切换作为本轮生产主链。

## 3. 总体结构

触发来自用户消息、文件、卡片、已授权定时任务或既有数据源。Hermes 负责会话、人设、自然语言和命名工具选择；每个业务模块拥有自己的流程和状态；需要语义判断时调用 intelligence；需要确定性处理时调用普通代码；所有规范状态、权限、jobs、回执、usage 仍回到 AssistHub Core。

逻辑关系：

    Lark / Hermes profiles
        -> named capability tools
            -> flight / public research / ebook / secretary-school / subscriptions
                -> deterministic code | external APIs | browser | Luna
                -> AssistHub Core
        existing Google/Moodle/SRE/infra remain separate

本轮不新增总 Router Agent、Planner Agent、全局 Workflow Engine、Redis、Kafka、Temporal 或第二个 SQLite 业务真相源。

## 4. 已核对的仓库基线

本次文档准备时读取到：
- main：49f45626ea0bd19edd4139d5509c6b6e0f144393。
- main 的 Core contracts 仍标记 schema 7。
- area/frugal：5849b1b011a1b51657e76d0ef62c87e31c41e6b5。
- area/frugal 已包含 schema_v8.sql、五个机票工具和后续入口修复。
- 5849b1b 已加入 plugins.enabled: [frugal_ingress]、关闭该 profile 的通用 onboarding，并增加原生插件发现/工具参数消费测试。
- 9 月 27 日失败复盘记录的是修复前的真实失败，不能继续把“插件尚未启用”当作当前代码事实。
- 当前还有独立 Google 审批卡工作；本轮不要顺手覆盖或合并其变化。

因此 P0 必须先重新比较 main、area/frugal、当时部署记录和当前实际生产版本。不能把 main 的 schema 7 Core 直接覆盖一个已升级到 schema 8 或更高的生产数据库。

## 5. 功能与工作包

| 包 | 功能 | 依赖 |
|---|---|---|
| P0 | 基线、分支、迁移和运行前提对账 | 无 |
| P1 | Frugal 旧链集成与真实入口验收 | P0 |
| P2 | 共享 intelligence：Luna、函数循环、usage、取消/错误 | P0 |
| P3 | 公网与 GitHub 调查 | P2 |
| P4 | 电子书搜索、资源、核验、交付 | P2；公网补搜复用 P3 |
| P5 | 「准备读博的秘秘」学习窗口与阅读进度 | P2、P4 的资料基础 |
| P6 | 秘书技能候选、验证、批准、发布和撤回 | P5 |
| P7 | 机票活动理解与来源增量 | P1、P2；公开发现复用 P3 |
| P8 | 订阅资产基础版 | P0，可独立施工 |
| P9 | 集中收口、回归、部署说明和回滚说明 | 已完成的包 |

阻塞只传播到真正依赖该结果的包。P1 若等待生产授权，P2/P8 可以继续本地实现。P5 可以用用户直接上传的已授权书籍验证，不必等所有公开书源接完。

## 6. 状态词

代码状态只用：
- NOT_STARTED
- IN_PROGRESS
- LOCAL_VERIFIED
- BLOCKED

运行状态只用：
- NOT_DEPLOYED
- LIVE_PENDING
- LIVE_VERIFIED

“单测通过”“部署完成”“用户真实可用”必须分开。unknown、empty、unavailable、failed 不能互相替代。

## 7. 吸取 9 月 27 日复盘的施工纪律

1. 一个活跃写代码 worker。总控不同时写第二套实现。
2. 每次只下发一个可独立验收的工作包和必要上下文。
3. 真实入口和跨边界 smoke 提前做，不把它拖到扩完十个来源以后。
4. 同一故障两轮没有新增证据就停止重复探测，返回阻塞与已验证部分。
5. 不用模型高频轮询另一个模型“做到哪了”；由进程等待或任务状态提供完成信号。
6. 未变区域不反复跑全量测试；接口变化检查两端并做一次跨边界 smoke。
7. 数据库、权限、外部发送、文件交付、技能发布保留负向、幂等和恢复测试。
8. 一个有意义变更组一个可回退提交；不 force push，不清理独有分支资产。
9. 代码回退不能删除上线后新增业务数据或外部回执。
10. 文档、代码、部署、用户端验收分别写事实，不能相互冒充。

## 8. 总控派工格式

每次派工只给：
- Package：P0–P9
- Goal：一句话
- Base：基线 SHA / 工作树
- Allowed paths：允许修改路径
- Read first：本包规格与少量源码
- Interfaces：必须消费/产出的接口
- Tests：本包要求的具体测试
- Live gate：是否需要真实外部动作
- Stop conditions：哪些情况应停止并汇报
- Return：提交 SHA、修改文件、实际测试、真实链路状态、缺口、回滚

原始长日志留本机私有；回执不粘整段 JSONL 或整仓源码。

## 9. 给 Opus 5.5 总控的启动 prompt

你负责 AssistHub 2026-09-29 这轮升级总控。用户已经批准 docs/plans/2026-09-29-mimi-upgrade/ 下的方案与施工前置文件，不重新发起架构辩论。

先读 AGENTS.md、CONTROL.md、WORKPACKAGES.md 和 P0。一个 GPT-6 Codex worker 顺序实现当前包；你不同时写另一套实现，不频繁询问进度。使用当前工程登录与用户实际选择的 GPT-6 worker 型号，不把工程任务默认转成付费 Luna，也不默认全部 high reasoning。

P0 先对账 main、area/frugal、实际工作树、5849b1b 修复、Core schema 和并行 PR。保留独有成果，确认真实插件启用和消息工具链，不能只看 connected 或 tools/list。随后按功能流程施工，不建另一套通用 Agent/Workflow 平台。

每次只下发一个可验收包及必要上下文。worker 自测后回报提交、定点测试、运行验收、缺口和回滚；你检查必要 diff 与边界，再推进。网络、密钥或生产动作阻塞只暂停相关步骤，继续不依赖它的本地工作。同一失败两轮无新证据就停止重复探测。

运行时保留 DS 对话与人设，Luna 官方 API 只用于已定义语义步骤。电子书与学习分离：用户明确喂书才进入学习，正式技能初版必须用户批准。订阅基础版独立交付。VPN、网络、SRE、Google/Moodle、research-agent-v2 不顺手重构。

代码、部署、用户端成功分开记录。未知不写成零、空或成功；不把内部 request_key、owner id 或材料句柄交给用户补。保留原数据和可回退提交。最终只做一次集中评审。

开始 P0。只核对必要基线和当前可执行范围，不先扫描全部仓库或全部网站。

## 10. 发布与回滚边界

本目录批准的是施工指导和后续按包实现，不等于无条件授权任何生产变更。真正部署 VPS、改凭据、改网络、发真实外部消息或执行有副作用的第三方动作，仍以当时已经存在的用户授权和仓库权限规则为准；不要为已明确授权的同一动作重复索取许可，也不能把 GitHub 合并当作生产部署。

整体落地后，把稳定结论写回 architecture/NEXT/组件 README，并将本计划按仓库规则移入 history。