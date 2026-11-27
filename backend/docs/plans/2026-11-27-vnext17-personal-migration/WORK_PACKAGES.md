# V17M · Work packages

以下均为拟议工作，不表示已领取或已执行。每席开工先读取 AGENTS、NEXT、CONTROL、SEAMS、对应源文件和测试；C0 将目录边界细化为确切路径、可写权限与专属测试。所有输出包含 diff、实际命令/回执、未覆盖范围、回滚和依赖。模型分配为建议；以真实 host dispatcher 支持为准。

## W01 · Plugin Gateway 主聊天接线（Neon High）
输入 S1。阅读 adapters/plugin_gateway/{gateway,inventory,projection,store_adapter,cli_surface}.py、mcp/、security/、frontend/server/features/plugins/feature.py、deploy/hermes/plugins/mimi_capabilities/。定位 ProductRuntime 的 Core MCP 与新 Gateway 注册差异；从现有机制投影已授权真实 tool schema，实际主脑调用经同一受控入口。修 credential_ref / credential_ref_id 一致性，核验单一宿主 owner、冷重启授权/探测及 CLI/桌面管理。禁止改 W09 verticals；共享启动文件由 C0 写。先证明标准 stdio 与 HTTP 受控真实服务，再实测实际在用 MCP。验收安装→授权→普通聊天调用→撤权→拒绝→重启正确恢复；过期代次及错误身份被拒，未知不重发。交付 S1 port/schema、测试及真实/模拟分类。

## W02 · 个人工作环境迁移（Carbon High）
输入 S1/MIGRATION_MATRIX。拟独立 adapters/personal_migration/（或现有等价叶子，由 C0 核对）、专属测试与 UI leaf。只在获准宿主扫描允许的配置目录和可执行档；只读/不跟随越界 symlink，不采集私密内容或裸密钥，不自动执行未知脚本。发现 provider、版本、来源、scope、项目关联、重名冲突、认证需求和能力清单，按 user/project/profile 区分。支持已知格式、未识别报告、plan/dry-run、选择、重复导入幂等、失败撤销，使用 W01 既有接口 apply；不重建 registry 或凭证库。Agent native history 仅经受支持机制恢复，否则导入可访问摘要/文件并标明差异；持续任务保留触发器/期限/最近回执与单一执行归属。与 W08 集成首次迁移向导。真实账号需重新连接时集中呈现；原客户端仍可使用。

## W03 · 原生 Agent 迁移（Neon High）
输入 S1/S2/S3。独占 deploy/hermes/plugins/mimi_orchestration/（C0 细化到 execution/router/oar/process 相关文件）和 deploy/mimi_cli/mimi_execution.py；不重写 Hermes。核对真实 CLI/版本/登录态/模型/工作目录；补 OAR 适配接线，验证 Process 与 OAR 的实际能力差异、native_session_id、resume、停止与交付。使用真实可用的 Codex、Claude Code、Gemini CLI/其他已发现执行器；不得根据品牌列表宣称安装。AGY inference-only 不当完整 Agent。共享 MCP 经受控适配，保留原 Skill 与项目指令边界。真实多席任务避免同一工作目录并发写冲突。输出按 executor 的 observed capabilities、运行结果/失败/取消证据、可恢复原生会话和成果引用。

## W04 · Turn Context 权威契约（Neon High）
输入 S3。独占 frontend/server/features/target_role/、deploy/hermes/ui26_actions.py、既有 server queue/run-control 与必要 Core 接口（明确文件并协调 migration ID）。设计最小 typed locator 与 revision checks；普通 send、queue、steer、button 都消费同一解析逻辑；旧 payload 兼容。用固定 fixture 覆盖 session/branch/message/block/attachment/version 组合；入队快照不可被事后 UI 改变，执行时重验当前权限。读回状态、拒绝无权/过期、队列恢复不重发，记录精确对象与 confirmed state。给 W05/W09/W10 交付 frozen contract 及测试示例；实际模型端证明上下文到达另计。

## W05 · Composer / Artifact 续作（Neon High）
输入 S3/S4。独占 frontend/web/features/target_role/、shared/chat/、gu_actions/feature.js、现有 Artifact/source follow-up action（C0 列具体文件）；使用 W07 store access/flush port，不改 renderer/state 内核。输入区呈现可移除对象及版本；选择文件、来源、当前控件，随普通发送/排队/引导进入 W04；去掉重复 prompt append 路径，保留明确的手工引用。复用已有 stop/queue/steer 和草稿/滚动保护。测试调整已确认值后跨多轮/刷新仍可引用、从旧分支/无授权对象拒绝、入队后更改不影响已冻结任务、运行中的引用错误有可理解恢复提示。真正提交与本地控件修改分开。

## W06 · 富界面与文本一致性（Neon High）
输入 S4。先定位 compileBlockWork→guPlainText→guPlainNode、gu_actions/actions.js、server plain API、chat_cli.py；将已存在丰富 plain converters 组织为独立纯投影接口，不复制源数据。提供引用标题+URL、工具结果有效字段、当前 confirmed 选择/数值、成果身份/版本及文本 fallback。避免浏览器/服务器两份独立逻辑；W07 接入 canonical compiler，W06 接 plain API/CLI 与专属测试，W05 若需改变动作叶子负责最终写入。用同一消息的可见结果、复制、plain tab、server readback、CLI 和后续 agent input 对照；不要求每一视图文字逐字一致，但事实语义和引用一致。

## W07 · GenUI 组件、数据与生成指导（Neon High）
输入 S4/S5。独占 frontend/web/shared/genui/{catalog.js,renderer.js,validate.mjs}、genui-state.js、gu_renderer/feature.js、gu_injection 的 schema/指引、专属测试。复用现有25标签、增量解析、稳定节点、Core 持久化、bindRefs，按任务最小扩充：响应式布局、折叠/选项页、文本/数字输入、只读受限列表绑定、数据图表。新增类型需验证范围/表达式预算和跨端 plain 语义，不建第二 renderer。异步数据失败/迟到、用户编辑不被 streaming morph 重置、跨分支读回、无障碍/reduced-motion。使用 W06 converter 和 W04/W05 上下文接口。生成指导增加有用与不适用场景、源数据必须真实、控件草稿与动作不同、状态归属正确。交付真实模型候选任务、人工 rubric 与组件回归；不通过训练质量的证据就不宣称对齐 ChatGPT。

## W08 · 产品体验重构（Carbon High）
输入 S3/S5/S6 与 W02。主要写集 frontend/web/shell/{overview.js,prototype.js,capability-center.js}、features/plugins/feature.js、分配的视觉 CSS；共享 main/index 由 C0。主对话、能力发现、当前任务、活动与右栏工作对象自然衔接。首次使用可选择导入已有环境；日常不强制先挑工具或模式，任务内连接后返回原目标。运行细节默认适量折叠，需要用户决定时动作可见；回到任务优先成果/未决项，保护当前阅读和编辑位置；减少工程术语。复用已有图标 manifest、Mimi 素材、视觉主题及活动动画，保留现有工坊/组织/专业控制；不把宣发紫指定为 UI 基线。桌面/390px 等真实布局验证，保留 keyboard/focus/reduced-motion。

## W09 · 学习业务与教学支架（Neon High）
输入 S6，W10 薄回应契约。独占 adapters/plugin_gateway/verticals/learning*、对应测试；保留 core learning / secretary_school 的资料证据与用户教学的边界。当前 build_lesson 默认 mark_read、submit_answer 单次通过置整个 session mastered：修为 concept/section 与材料、大纲、题目、真实回答证据绑定，变更后重新评估受影响项。复用现有六工具、HTTP tutor、引用校验与存储兼容。借 DeepTutor 的共享模式/材料上下文、OpenTutor 卡点处理：解释、举例、提示、引导、独立理解检查、复习；用户说不懂就换帮助，不无限追问。验收生成内容不等于阅读，局部掌握不等于全课掌握，答错/材料变更保留历史与修订结论，重启恢复；真实学习效果另行小规模人工验证，不把模拟答题当学生掌握。

## W10 · 脑爆与共享回应策略（Neon High）
输入 S6/S3。独占 deploy/hermes/plugins/mimi_tavern/ 分配的上下文/策略文件与独立探索叶子（C0 核对实际接线）；复用现有主模型与消息定位，提供 mode 指引及上下文选择；无每轮额外分类模型、无独立 mimi-air、无关键词强制路由。借 GATE 的问题质量规则、ExploreSelf 用户方向/原话、CoQuest 的分支回访。能直接答、问、解释、提出新方向、比较、查证、总结、执行；不用固定顺序。区分用户明确陈述、AI 假设、讨论中变化，保留原消息引用，临时分支不进入长期记忆。采用脱敏融资示例与学术探索案例，验证不强加术语/分类、用户反问可接住、跳过/撤回/重新打开分支、转执行保留选定方向。向 W09 提供共享行为约束，不替代其课程状态。

## W11 · CI、安装与发布闭包（Carbon High）
贯穿全部阶段。写集 .github/workflows/、tools/public_release/ 及被分配的发布/安装测试；分发清单和共享 payload 由 C0 最终接入。核对 11-25 main 失败的原始 job logs/环境/checkout/runner，根因未证实不得臆断。新候选 Linux clean build 与实际 Mac bundle、依赖锁/SBOM/NOTICE、安装/升级/卸载/回滚、主链测试完整进入安装产物。准备真实付费模型、OAuth、OAR、TCC、GUI/VM 测试前提；仅实际许可的调用，记录阻塞和费用；不使用隐藏明文凭证。保留原验收范围与 source lock。W11 必须准备并实际执行源仓本地 CI、配对仓本地 CI 与最终洁净检出复验，并向 C0 提交精确同步 delta、命令/环境/日志/哈希及失败根因；C0 负责真实 GitHub 提交、push、正常 PR、发布仓配对同步与满足门禁后的 main 晋级，W11 不自行操作 Git。不能以配对提案代替实际远端同步。CI 受服务阻塞时提供证据，不删测试或改保护规则；未获真实门禁证据保持 UNVERIFIED。

## T01–T03 · Independent acceptance

T01 Terra Fast：A01/A02/A03/A08，真实迁移/Agent/权限、冷重启、实际应用与任务委派；继承 P11/P17 与相关 V17 真运行项。T02 Terra Fast：A04/A05/A09，GenUI 交互、普通续问/队列/分支、内容投影、WKWebView/跨端；继承受影响 V16/V17 门禁。T03 Terra Fast：A06/A07/A10，真实自然对话/学习证据，本地双仓 CI/远程 CI/clean build/真实 GitHub 上传与发布仓配对回读/回滚、P19 及剩余安装门禁。T03 独立核对远端固定 SHA、source lock 与本地测试身份，不执行写仓操作。三席只读产品源，从 ready 包开始，固定候选后共同完成最终 acceptance；不同席不得在同一有副作用账号/工作目录重放。真实环境授权与非沙盒权限由 C0 在派工前准备，不能把 EPERM 当 PASS。发现问题提交精确复现给 owner，由其修复并重新验收。
