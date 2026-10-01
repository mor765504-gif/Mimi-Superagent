# AssistHub / 秘秘：收敛工程设计 v1.1

日期：2026-10-01。状态：用户已确认设计并批准前置文档发布；产品实现、生产部署和七天测量尚未由本次发布执行。

评审及本稿源码基线：`f9a86120cd118b218035ae6aa2569c5e714d520b`。发布前重新读取 main，仍为该提交。运行事实只引用注明日期的记录；本次未进入 VPS、未使用生产凭据、未调用业务模型。

本稿由用户确认的《AssistHub_收敛工程_施工方案_v1.1.md》按职责拆分，不另起一轮设计。设计决定见本文件，C0–C7 实施见 [IMPLEMENTATION.md](IMPLEMENTATION.md)，派工、状态和启动 prompt 见 [CONTROL.md](CONTROL.md)。旧版建议与本版冲突时采用本版；原始功能承诺和未完成验收不会因此消失。

## 1. 范围与顺序

这是收敛工程，不是第二次大架构施工。三个方向为 API 成本优化、闭环与指引收敛、按证据瘦身。产品阶段仍是 Truth → Efficiency → Slim；同一功能的依赖要满足，独立工作不受七天观察窗口统一阻塞。

前置交付分三步：已确认设计 → 发布三份 GitHub 指导文件及索引 → 用读回验证的版本生成启动指令。本次只交付后两步，不启动产品 worker。

## 2. 目标和不变项

目标：同类、同验收标准的业务任务，更少重复模型加工，更少重复运行路径，证据与回执更可靠，维护更轻。

不降低既有功能、准确性、时效、权限、取消恢复、秘秘人设体验。费用统计包含失败与重试，unknown 不补零。仅保留源码行数、文件数或调用量下降，不足以验收。

不重写 Core、不新建通用缓存/工作流平台、不新增功能域、不默认换模型、provider 或推理档位，不动 VPN 路由与仍有消费者的 PostgreSQL/旧 API。

继续沿用用户明确提出的审批范围。未在本轮明确处理的动作权限维持原状，不从“其他动作不弹卡”泛化出额外权限。

保持按功能编排。现有 Core 是规范业务状态的唯一写入进程；适配器可持有受控临时文件、处理检查点和待送回执，不成为第二个业务数据库。

学校只学习明确喂入材料。首次正式技能发布须批准；首次批准不自动授权以后任意更新。同一批准仍绑定具体内容、版本与目标，除非用户另给明确常设许可。

## 3. 本次核对形成的实质更正

### 3.1 backfill 不是重新分析

watch.py 的 backfill 仍调用 read_university；后者遇到已在 read_ids 中的 latest_id，或 read_threads 已记录相同最新消息时，会直接跳过。

因此既有 --backfill-since 只能当“补漏发现/处理”，不能写成“规则改变后重跑已处理邮件”。C4 补一个明确、有限、先预览的重新分析入口；默认 backfill 行为不改，不清空整个 state.json。

### 3.2 一个关闭写入口已经部分成立

reconcile_mail 已调用 tasks.complete_task 和 waiting.update_waiting，并传入读取时的版本；任务关闭带 by 和 evidence。

因此不新造 complete_task_v2。核对交互早报和自动对账是否都保留相同证据、版本与回执要求，在现有写入口补缺。waiting 收到回信只进入 received，不进入 done。

### 3.3 多窗口账本不是多遍历几个目录

当前 hermes_key 包含 session/task/model/base_url 摘要，不含数据库来源身份。run_hermes 在本地计数文件缺失且 Core 存在任意 Hermes 用量时，会以当前计数建立基线而不导入历史。

扩大范围前必须区分真实用量源、别名路径、源代际、源内计数和已直报的 API 用量。新窗口不能因为 default 已记账就被误认为全有历史；同一真实请求也不能被窗口与子代理重复统计。

另需检验：Core 接受某个增量后、计数文件落盘前崩溃，若源计数又增长，重算出的更大增量可能与已接受部分重叠。此为根据现有顺序识别的测试风险，本次未执行故障注入。

### 3.4 CI 不靠跳过必需测试变绿

test_waiting 中的 socket 测试写死 expect_by=2026-09-30，却用实际服务器时钟并断言它位于 waiting；应修这条时间依赖。采用固定 NOW 并显式传入时钟的其他单元测试不因日期字面量较旧就需要改。

只有明确依赖真人凭据或部署环境的 live 测试可以在普通 CI 中跳过。核心正确性测试、普通缺依赖、破损 fixture 不可直接 skip。必需测试组及其收集数量、可选组及跳过原因分别报告。

### 3.5 早报对照不能拿旧版当真值

新旧链面对同一个写前状态和同一来源截止点。候选链只提出动作，不写生产，不发用户消息。旧链继续作为当期生产路径，但其判断也要按原始邮件与用户既定规则核验。

“新版找回旧版多少条”只能叫与旧版的一致/保留情况，不是真实召回率。标注集合来自两方案结果的并集、额外抽样和边界测试；无法覆盖的部分明确未知。

### 3.6 已核查但没有完成证据是必要状态

待办的真实业务状态与本轮对账判断分开。对账判断至少区分 matched、suspected、checked_no_evidence、unresolved。closed/done 等实际状态由 Core 写回回执决定。

checked_no_evidence 只对该任务版本、该账号覆盖范围、该来源水位有效；新邮件、任务变化或覆盖变化才使相关判断失效。不能把所有尚未完成的任务每天都当 unresolved 重新全量搜索。

### 3.7 观察期不是删除证明

7 天是初始观察窗口，不是充分性的保证。影子链和旧快照还需排除月度/学期触发、写后无读但有其他副作用、动态导入、部署脚本和回滚用途。

08:00 旧早报即使已 disabled，也应先核对消费者及回滚引用，再在受控变更中删除。不要给它免检例外。

### 3.8 活跃计划不是授权文件

NEXT 链接表示该计划是当前选用的施工依据，不等于授予所有外部动作权限。

三个订阅写工具挂起、具体敏感上游白名单、旧链停用/删除、第二邮箱接入，仍按用户稿第5节保留待决状态。不能写成“用户已经同意”或因缺决定冻结所有独立工作。

### 3.9 e4d03749 之后的现行 intelligence 事实（C0 吸收）

public-research 已在生产使用 Luna High subscription，明确 quota / 401 / 403 / 404 / 推理前凭据不可用及有界 502/503 之后，同一 execution 内回退一次到 OpenRouter DeepSeek；下一次 execution 重新从 Luna 开始。它属于公开材料路径，不自动归入 sensitive_text，也不证明私人邮件路径的 provider 政策已解决。五个 Hermes 主模型仍为 OpenRouter DeepSeek；school / flight / ebook 未切换。除非有新的明确决定，不删除 fallback、不把主模型切成 Luna、不自动迁移其他 consumer、不让 runtime Luna 成为 builder。

成本口径：每次真实 provider attempt 一条 usage；Luna attempt 为 `provider=openai-codex`、`billing_mode=subscription`、`cost_status=unknown`，可统计调用数、input/cached/output、reasoning、quota 事件与业务归因，但不按公开 API 单价补算美元；fallback 的 DS attempt 单独一条；同一 execution 可有多个 usage refs，最终成功不吞掉前面的失败/quota attempt。intelligence UsageSink 已直接写 Core，usage_bridge 不得再计一次。

## 4. 需要保留的行为边界

文档归档先提取有效决定和未完成承诺；不把冻结当作全部验收完成。SERVER_STATE 保留带日期来源、实际部署、例外及观测局限，不手抄整份机器状态。

订阅工具显式白名单先做等效固定：范围等于核对过的当前暴露面。挂起三个写工具是后续独立开关，不与纯白名单固定混为一谈。

“固定模型”和“固定供应商”分别表达：如果要改现有供应商顺序为单上游，属于行为改变，不能藏在文档清理中。

敏感策略按实际 endpoint/API 路径及数据类别核对。保留训练政策、保留期、平台日志和外部工具边界。data_collection:deny 与 zdr 不是相同保证；未确认的自定义 BASE_URL 不能套用厂商官网另一端点说明。

未知上游期间不扩大私人内容处理范围；是否暂停原有语义处理另记决定。确定性 Gmail 同步保持。脱敏配置检查尽量在宿主就地比较，只输出结构、允许公开的端点身份和差异，不收集秘密值或可被猜测的低熵 secret hash。

第二邮箱先检查已授权的 Google Workspace/学校账号和 scope 能否复用，只有确有缺口才请求新增凭据，不预设“必须再给一份”。

## 5. 与 v1.1 原稿一致的待决事项

| 项目 | 当前处理 |
|---|---|
| 敏感内容 endpoint 白名单及现有未知路径处置 | 可先核对；不扩大私人内容范围，不擅自换供应商或停原链 |
| 三个订阅写工具挂起 | 尚未批准；先按实际清单等效固定，不能在配置清理时直接移除 |
| 旧影子链停用与删除 | 分阶段取得对应批准；当前可做只读消费方普查 |
| 第二邮箱加入自动对账 | 先核对既有授权能否复用，再报告具体缺口，不预设必须再交凭据 |

“好的，继续”确认本版设计和前置文档发布，不把这张待决表改成已批准。其余独立本地工作在用户启动实施后按既有权限继续，不反复申请已经有效的授权。

## 6. 证据和验收口径

下列链接是设计核验使用的固定源码，不是这次重新跑过的测试：

- [邮件已读跳过、两次模型处理和 backfill](https://github.com/mor765504-gif/assisthub/blob/f9a86120cd118b218035ae6aa2569c5e714d520b/adapters/google_sources/watch.py)
- [用量 key 和累计差量](https://github.com/mor765504-gif/assisthub/blob/f9a86120cd118b218035ae6aa2569c5e714d520b/adapters/usage_bridge/mapping.py)
- [首次基线与 checkpoint 顺序](https://github.com/mor765504-gif/assisthub/blob/f9a86120cd118b218035ae6aa2569c5e714d520b/adapters/usage_bridge/cli.py)
- [现有关闭入口与 dry_run](https://github.com/mor765504-gif/assisthub/blob/f9a86120cd118b218035ae6aa2569c5e714d520b/core/assisthub_core/reconcile.py)
- [waiting 测试的时钟混用](https://github.com/mor765504-gif/assisthub/blob/f9a86120cd118b218035ae6aa2569c5e714d520b/core/tests/test_waiting.py)

用户转交的评审记录称：10月1日早报10轮模型、25次工具调用，其中11次Gmail，约3分钟；9月30日为3轮、7次，约1分钟。仅两天的观察不是可归因的A/B，本轮未复测。邮件监听运行、实际BASE_URL未知及其他宿主事实亦按组织者记录保留，不冒充本次实测。

敏感内容政策施工时按实际端点、协议和供应商合同核验，可从 [OpenRouter数据边界说明](https://openrouter.ai/blog/insights/zero-data-retention/) 定位官方资料；不能把另一端点或另一API的说明套用到现行请求，也不把文档声明当作网络流量审计结果。

成功标准是同类合格任务的总费用、等待和人工介入下降，失败/重试也计入；正确性、时效、权限、取消、证据和回执不退步。文件数、token数、缓存命中率或七天无告警均不能单独证明成功。
