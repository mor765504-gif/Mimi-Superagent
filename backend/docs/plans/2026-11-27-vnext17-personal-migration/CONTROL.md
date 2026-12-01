# V17M · Control

状态：PLANNED。以根 AGENTS、NEXT、原运行账本为权威，本文件只冻结本轮目标与建议施工边界；没有新调度器或第二验收账本。

## 收敛目标与非目标

P0：
1. 实际在用 Agent、MCP、Skills、项目指令、模型服务、成果、可迁移历史和持续委托有完整盘点、明确去向；逐项区分已发现、可导入、已配置、已授权、探测可用、真实任务通过、无法迁移。目标是实际使用能力 100% 有去向且通过验证，不是插件数量；不可导入的专有能力保留在缺口中，等效替代必须由用户确认并验收。（VNext18 2026-12-01 补充选型与入口放置，`PLANNED / NOT_IMPLEMENTED / NOT_RUN`：Agent 环境迁移与增量同步复用固定版本上游 **Hermes Agent Importers**；ChatGPT/Claude 历史复用 **LibreChat** 原生解析器，Gemini 补 **Google Takeout** 解析器；快速记忆导入负责文本提取与分类，迁移控制/去重/回滚继续由本 V17M 承担；四向去向路由为对话→`Chat History`、附件→`Library`（接 DSH 预览）、长期记忆→`Memory Management`（Mimi 四层记忆）、Skills/MCP→`Capability Center`；规范主入口 `Settings > Personalization > Import and Migration`〔`Custom Instructions` → `Memory` → `Import and Migration`（副标题 `ChatGPT, Claude, Gemini and other agents`） → `Interaction Preferences`〕及仅两快捷入口〔首次启动模型与执行环境配置之后、记忆管理「导入现有记忆」〕复用同一组件，废止此前单独「数据管理」入口，能力中心与资料库禁止设导入入口，不新增一级导航且不改冻结 R2 布局；固定上游版本、核验 LICENSE 并保留归属，不引入第二套数据库。）
2. 现有 Plugin Gateway 可供主聊天、CLI、桌面实际调用；原生执行器在其真实支持的范围内可启动、续接、停止、交接。MCP-first，保留已有 Hermes、DSH/Cordis、OAR、Cua Driver、EgoLite、VM 等边界。
3. 语言与直接操作共同推进同一对象。普通发送、按钮动作、入队、引导携带经过权威校验的对象/版本/状态，草稿不冒充已确认；支持断线和跨端读回。
4. 同一内容生成视觉与可读文本，来源、数值、选择、文件身份可用于下一轮及委派。扩展高价值 GenUI 布局、输入、图表与受限数据组合，按真实场景评估生成质量，不复制私有运行时代码。
5. 现有主对话中提供脑爆与学习帮助倾向；允许提问、解释、举例、查证、比较、总结、执行及随时改变方向。学习证据按实际概念/材料版本记录。脑爆区分用户表达、推断与待选方向。不得恢复独立 mimi-air 模型或独立 Agent loop。
6. 复用前端素材、原生滚动/动效、卡片、现有控制与恢复，改变交互组织。中大紫仅为已明确的宣发用色，不据此重定产品主题。保持角色原资产，不重画现有角色。
7. 按 ACCEPTANCE 执行完整本地 CI、真实闭环、源仓 GitHub 上传与发布仓实际配对同步，随后在两个固定远端提交的本地洁净检出上验收；原远程 required CI 和未关闭项保留。仓库同步是本轮明确交付，公开发布与生产部署仍另行授权。

非目标：重写 Hermes/Core/MGRS、复制外部 Agent Harness、增加第二权威数据库/调度器/凭证账本/GenUI renderer、复制闭源前端源码或平台私有账号令牌、全量 DeepTutor/ExploreSelf 应用移植、未经许可导入全部聊天历史/训练语料、擅自付费或切换生产。非必要 UI 不强行卡片化。

## 容量与运行纪律

规划容量 15 = C0 一席 + W01–W11 十一席 + T01–T03 三席。实际主机、并发、模型标识、reasoning effort、service tier、预算、授权启动入口均由 C0 开工时核实。初始建议：W01/W03/W04/W05/W06/W07/W09/W10 Gemini 4 Neon High；W02/W08/W11 Gemini 4 Carbon High；T01–T03 GPT-6.1 Terra Fast（沿 V17P 观察到的 gpt-6.1-terra / priority，实际可用性另查）；C0 动态。模型是选择建议，不能伪造调用成功或固定角色限制。若可用席位少于15，优先 W01/W03/W04/W06/W11，并保留独立验收；待依赖完成滚动派工。

继承既有账本（NEXT 记录 .build/gb4-t429u-control-20261122-0050HKT/state.sqlite3，rev=882、epoch=3、active_claims=0 仅为历史观察）。开工必须重新读取实际运行/租约、principal、epoch、容量、累计预算、截止条件和当前写集，不另起账本或复位旧失败次数。C0 独占 Git、根文件、NEXT、跨包接线和发布；worker 使用 C0 分配的隔离 worktree、明确路径、现有 dispatcher，headless codex exec，features.multi_agent=false，闭 stdin，不自行 Git/合并/部署/递归派工。T 席产品源码只读；测试输出放隔离目录，真实宿主及账号按需隔离。两轮同一失败无新证据只阻塞该 lane，其余继续。

## Build DAG 与合流

- C0-0：重新核对基线与权限，建立唯一候选，锁 SEAMS、精确写集（先列真实文件，不自动扩大目录）、样本和验收；确认 W11 实际 CI 权限/runner、T 席 socket/TCC/Seatbelt/账号环境。
- 第一波：W01/W02/W03/W04/W06/W07/W08/W09/W10/W11 均可进行各自源码核对及叶子实现。W05 以 SEAMS 固定样例开始。依赖未就绪时仅做独立叶子/契约测试，不能声称真实链路通。W11 并行收集 CI 失败原始日志和 Linux 准备，不阻塞独立开发。
- 接线依赖：W02 应用导入执行依赖 W01；W03 共享能力访问依赖 W01；W05 真实提交依赖 W04；W06→W07 的 renderer 接线用冻结接口，W07 先做 schema/组件叶子；W08 与 W02/W05/W07 合流；W09/W10 共享 mode/request context，依赖 W04 及 W10 定义的薄策略契约，不复制 loop；W10 与 W09 可独立构建评测与业务状态。I0 是 C0 集成阶段，不是新席位。
- I0 按依赖就绪滚动合流：I-A 能力、账号、执行器；I-B 对象、控件、队列、内容；I-C 交互、学习、脑爆；I-D 安装/恢复、跨端与真实场景。允许顺序调整但每次记录候选、输入、测试和影响。
- T01/T02/T03 先审查已冻结合同和已就绪包；最终对同一固定候选执行 ACCEPTANCE。修复后仅重验受影响节点及后继闭包，未受影响证据保留原 SHA 与复用理由。
- 核心合流：通过真实应用取得材料，选中两项，普通输入委派指定 Agent，结果返回同一工作；选择明确产物版本并继续修改。另验证排队条件快照、学习卡点转换、脑爆转执行。真实模型/账号缺失只阻塞对应真实测试，不用 fixture 或另一个账号冒充通过。

## 合并与停机条件

逐包至少有可审阅 diff、实际运行证据、未覆盖项、回滚范围；C0 验证无越界写入与重复权威，核对所有 producer/consumer。外部费用、权限、真实修改与生产操作沿已有用户授权与预算，不把本文件当授权。CODE_INTEGRATED、RC_ACCEPTED、PRODUCTION_ACCEPTED 分开记录。旧 required CI 失败需取日志确定原因，不假定为环境。禁止通过删断言、降级必需门禁、自动放宽 TCC 或凭证范围使结果变绿。C0 必须实际完成下述 GitHub/配对交付；不以报告或提案代替。无额外授权不发 Tag/Release、不公开仓库、不部署。

## 最终交付顺序（用户明确补充）

1. **本地预验收**：W11 在独立洁净 worktree 固定源候选 SHA/tree，读取该版本实际 workflow 与 runner 脚本，按真实 CI 的命令、依赖、版本、环境、fixture 及平台矩阵复跑 required / engineering / product / public-extract / installed-student 等适用套件。Mac 实机与 Linux 洁净构建分别取证；不能在 Mac 模拟 Linux 后写 PASS。原远程失败留证，不把本地 CI 简化为 lint 或局部单测。T03 独立核对覆盖和结果，修复后冻结新 SHA，重验受影响闭包。
2. **源仓上传**：C0 核对 Git remote、父基线、提交范围和隐私/许可边界，正常提交与 push integration/vnext17-personal-migration 到 AssistHub，查询远端 head/tree 与本地已验收对象相符，创建正常 PR。符合原 required checks、分支保护和独立验收时，按原流程合入 main，并以实际合并 commit/tree 作为正式配对源。远程门禁因外部故障或缺权限未关闭时，不绕过保护；上传候选与 PR，保留 RC 未验收状态及真实失败，允许下一步在发布仓独立候选分支完成配对而非强行合入 main。
3. **发布仓同步**：C0 以远端可获取的固定 canonical SHA 按 Mimi-Superagent docs/SOURCE-PROMOTION.md 与 sources.lock.json 做三方差异和精确映射，保留独立资产、十二 exclusions、六 overlays 及私有范围，更新 release_mapping.source_commit/相应树与历史导航。不得复制整个私有开发仓或将 release 当第二开发源。W11 在本地 paired 候选完成适用 CI 与安装验证后，由 C0 真实提交、push 发布仓独立 release 配对分支、开正常 PR；正式 main 晋级需符合原保护与 required checks、源 main 身份及验收。若门禁未关闭，仍须留下真实可获取的配对候选、PR 和明确未验收状态，不能仅交配对方案或假称 main 已同步。
4. **双仓本地最终验收**：以已 push 的两个固定远端 SHA 分别重新 fetch/洁净检出，核对 source lock、映射文件 hashes、树和实际安装制品，执行源仓及配对仓对应 CI 工作流的适用命令、安装/升级/恢复和真实跨域场景；记录 runner、平台、命令、退出码、日志/产物哈希及原失败。发现 source bug 回 canonical 修复，重新上传、重新配对和受影响复验。仅当最终两仓实际身份与所测制品一致、规定门禁通过，才关闭 A10。若采用同树合并提交，需记录树等价及受影响范围，不用旧候选回执掩盖新变更。
5. **交付回执**：在既有 NEXT/账本记 source 本地 CI、source 远端 SHA/PR/main 状态、release 本地 CI、release 远端 SHA/PR/main 状态、来源锁对应关系、远程 checks 与 RC/production 独立结论。同步实际完成是交付要求；不可用的 CI/账号/平台如实保留。禁止把本地通过冒充 GitHub Actions 成功、把同步候选冒充正式晋级或生产部署。此次用户明确要求上传 GitHub 和同步私有发布仓，无需再就同一正常候选上传与配对同步重复确认；不授权强推、绕过门禁、额外付费、公开发布或生产变更。
