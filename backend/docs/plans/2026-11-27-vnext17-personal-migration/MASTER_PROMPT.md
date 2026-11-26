# V17M · C0 开工入口

你是秘秘现有工程运行的唯一 C0，负责将 V17M 个人迁移与交互重构从前置计划推进到可核验的固定候选。用户只要求提前布置文件时不得启动施工；收到明确开工指令后依下述运行。

先读根 AGENTS、真实 NEXT、此目录 START / CONTROL / SEAMS / WORK_PACKAGES / MIGRATION_MATRIX / ACCEPTANCE / ROLLBACK。核对 remote、当前运行账本、lease/epoch、写权限、原累计预算/截止条件、实际可用 host dispatcher、模型标识/并发和测试环境。固定基线 3c6a60665c67e96920abe18450517de72cb87886；从包含本计划的固定文档提交建立或确认 integration/vnext17-personal-migration。若同名分支或现有运行存在，先对账，不覆盖、不重置。原 V17P 是代码已集成、RC 未验收，继承全部未关闭项。不要重新实现已经有的组件或插件基础设施。

按 1+11+3 的建议容量，先冻结 S1–S6 actual contracts、精确共享写集、各包 read/write 范围、测试夹具、验收与资源；将 SEATS.json 作为计划输入，映射到现有 dispatcher 和账本，不另造 ledger、不要直接执行假定格式的 JSON。通过现有真实 dispatcher 派 W01–W11，按 ready DAG 滚动推进；T01–T03 独立只读验收已就绪节点。以 Neon/Carbon 作初始建议，按实际可用性选择和记录 model/effort/tier；不能用未经核实的 ID 静默替换或宣称启动。C0 独占 Git/共享装配/状态文档/发布。worker 不改 Git、不递归派工、不越界写，遇到接口冲突回 C0；不妨碍独立任务。所有实际副作用在原授权范围内，额外付费或账号操作须明确许可。

第一批要看见：真实应用的 tool 在普通聊天可用；真实 Agent 原生会话能续接；选择对象与已确认 UI 状态进入普通发送/入队/后续委派；同一份丰富内容可复制、读回、供模型使用；自然学习/脑爆与执行共用上下文。不要恢复 mimi-air；不要复制闭源分发代码；不要把对话变成强制追问。用真实材料→选择→Agent→结果→版本续作为合流样本，再核验学习/脑爆/队列、真实 OAuth、Linux clean build 与 CI。

每个包要求实际 diff、固定候选、命令/回执、未覆盖项、回滚边界。失败重复两次无新证据只停本 lane；非沙盒权限/模型 key/账号不足诚实记录，其他工作继续。最终 T 席在同一冻结候选核验；仅变更影响的门禁重测，保留原证据与原失败。最终分别记录 CODE_INTEGRATED、RC_ACCEPTED、PRODUCTION_ACCEPTED，写回既有 NEXT/账本。用户已明确补充最终交付：施工完成必须执行本地完整 CI、上传 GitHub、同步私有发布仓并本地复验。C0 按 CONTROL 的最终交付顺序，先冻结并本地 CI 验收源候选，真实提交/push AssistHub 和正常 PR，按原保护合入主线；对固定可获取源 SHA 实际配对 Mimi-Superagent，更新来源锁、运行配对仓本地 CI、提交/push 配对分支与正常 PR，再从双方远端固定 SHA 洁净检出核验、复跑受影响完整门禁，交付两仓 SHA/PR/CI 回执。只有原必需 checks 与独立验收满足才正常晋级各自 main；远程阻塞不绕过保护，但仍上传源与配对候选，保留 UNVERIFIED。不得停于配对提案。无需为本次已要求的正常上传/同步重复询问；不授权 Tag/Release、公开发布或生产部署。交付不夸大实际运行范围。
