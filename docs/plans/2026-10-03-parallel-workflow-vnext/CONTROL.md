# 并行工程工作流 vNext（2026-10-03 工程工具）：稳定计划

2026-10-27 路由更正：总控、施工、审查、验收、杂务和接续的模型、推理强度、服务档位均由总控按任务动态指定，无角色默认值。现行规则见 [工程执行原则](../../architecture/PRO_FIRST_ENGINEERING.md#4-current-orchestration)。下文原实验规模、阈值与已发生的结果不因此改写；它们不构成当前模型分配。

状态（2026-10-19 更正）：**P0–P9 已合入仓库范围；真实宿主接线与生产启用未证明**。原 2026-10-03 的 DESIGN_APPROVED / GUIDANCE_READY、未施工标签已过时。按 `engineering/parallel_control` 提交历史、[组件 README](../../../engineering/parallel_control/README.md) 和[2026-10-04 交付记录](DELIVERY.md#final-code-delivery-p2p9--2026-10-04-c0-handed-to-claude-code)，P1–P7 库、P8 CLI/入口、P9 合成故障验收与 dry-run 已施工；原基线 `dd7a6131` 的 207/207 不作为当前实测。未绑定宿主仍为 OBSERVE_ONLY，强制控制为 ADVISORY，真实 launcher/多会话生命周期、pilot 与生产有独立未闭合门槛。

当前唯一入口见 [NEXT](../../program/NEXT.md)；本页是工程工具的稳定计划，与 [vNext18 产品修复 run](../2026-10-18-vnext18/CONTROL.md) 区分。下文保留原 2026-10-03 设计、授权阶段和阈值作为历史；当前角色、无头派工通道与约 300k 交接规则以 [2026-10-27 动态编排](../../architecture/PRO_FIRST_ENGINEERING.md#4-current-orchestration)为准。

批准对象：`Mimi_Parallel_Workflow_vNext_2026-10-03.zip`，SHA256 `772d64e2c716bcc7ddad0df4536066b8d5ddc05a38aa2db8104b20b61fda94de`。原设计观察基线为 `4799e426`；本轮仓库核对基线为 `fe8b90d98acf74004cdf4c1926c981809491065a`。启动必须重新读取最新 main，禁止回退到上述版本。

## 1. 入口与边界

阅读顺序：根 `AGENTS.md`、`README.md`、`docs/architecture/REPOSITORY.md`、`docs/architecture/LEAN_CORE.md`、`docs/program/NEXT.md`，然后本文件、[已批准设计](WORKFLOW.md)、[接口约定](CONTRACTS.md)、[施工计划](IMPLEMENTATION.md)、[验收与对照](VALIDATION.md)。[来源](SOURCES.md)保留原访问范围；[启动提示词](MASTER_PROMPT.txt)只是入口。

这是开发侧工程工具，不是秘秘产品的新 Core、路由器或人物记忆。保留 DS/Qwen 运行时分工、Core 单写者和唯一 persona。原 2026-10-03 盘点时 `engineering/parallel_control/` 尚不存在；2026-10-19 更正：该目录已实现上述仓库范围，后续核实当前 launcher/hooks 时只补真实缺口，不搬入生产业务代码。禁止整套迁移 Agent 平台、采购 GPU、训练模型或扩展其他产品线。

现有 `AGENTS/REPOSITORY` 继续约束正在运行的工程；本计划不让尚未验证的控制器接管当前施工。验收通过后，由 P8 将已经成立的长期规则写回原文档，不提前宣称 lease、热切换或目标侧锁已启用。

## 2. 固定决策

- C0 → C1 两级语义总控；按任务选型的 worker 实现；一个事件触发监工；临时独立验收，用完释放。C1 对完整路径负责；程序负责常规准入、事件、队列、锁和证据绑定。
- 初始 3 个普通执行位＋1 个 I0 集成位，普通位试行上限 6；不是固定最优并发。待集成包超过 2 个先暂停非关键新功能，关键修复占下一空闲位，不强杀无关在途任务。
- 350K 后寻找自然边界，400K 触发换班，目标 450K 前完成，500K 后旧 C0 不再创建新的调度/写入请求。统计当前有效上下文，不用累计 usage。阈值未经最优性验证；不 kill 已接受的部署或迁移。
- 任务、attempt、主控 epoch、外部操作 op_id 分开。切 C0 不废弃正常 worker；单 UID、可绕过执行器的凭据或原生会话内子代理未隔离时，只能标软协作，不宣称强隔离热切换。
- 先验证资源与控制正确性，再验证速度。F01–F18 全部保留；24 次模型对照只是待授权试跑，不是本次已获预算或已有结果。
- GitHub main 仍是代码集成真相；一个本地工程状态库管理工程事件，JSONL/Markdown 是只读投影，不写产品 DB 或用户记忆。

## 3. 四批、十包

| 批次 | 包 | 交付终点 |
|---|---|---|
| A 状态与执行边界 | P0 盘点；P1 状态/准入；P2 独立执行器；P3 目标侧副作用守卫 | 两次认领不重复启动；控制请求不绕过宿主；父 C0 退出不遗失受托进程；冲突副作用互斥 |
| B 安全换班 | P4 epoch/接班/上下文投影 | 旧 C0 恢复后不能派工或合并，合法在途 attempt 继续，unknown 操作不重发 |
| C 调度与集成 | P5 ready/背压；P6 候选组合/证据复用 | 依赖就绪连续拉取；相关 main 变化被重新验证；短任务不饿死长任务 |
| D 验收与试行 | P7 事件监工/校准；P8 CI与接线；P9 故障验收/对照 | 指标可追溯；本地试行先于现网；只有确有证据的机制晋级 |

这些包不是十个同时运行的服务。P0 后冻结接口，P2/P3 和 P7 的离线部分可并行；其余按 IMPLEMENTATION 的 DAG 前进。下游可用 fake 提前开发，但不得据此关闭真实连接验收。

## 4. 组织与所有权

C0 管范围、跨线契约、授权、最终合并；C1-A 管状态/执行/换班，C1-B 管调度/集成，C1-C 管监工/证据/验收。小任务由 C0 兼任对应 C1，不空开三个常驻会话。I0 是共享写入职责，不是第二个全知 Agent。

P1 独占状态 schema 和契约实现，P2 独占 supervisor/CLI runner，P3 独占 effect guard，P4 独占接班，P5 独占 scheduler，P6 独占 integration/evidence，P7 独占 monitor/metrics/eval。各包自带测试，不互改对方文件。

P8/I0 独占公共 `__init__.py`、`cli.py`、总配置样例、依赖与 CI 列表，以及明确批准的入口脚本。P2 交给 P4 的生命周期接口、P1 交给 P5/P6 的准入操作按 CONTRACTS 固定，不让多个 worker 同时编辑共享文件。P0 发现既有实现可复用时记录精确路径；替换计划路径需 C0 更新本计划，不偷加第二份。

本轮工程自身先用既有、经核对的人工/原生调度方式施工。P1–P6 未通过故障验收前，不让它们获得对自身仓库或当前生产的实质控制权。

## 5. 授权时序

| 阶段 | 可做 | 单独门 |
|---|---|---|
| 当前文档发布 | 新指导、规划入口、PR | 不启动产品施工 |
| 用户将 MASTER_PROMPT 交执行端启动 | 仓库实现、隔离工作树、临时 Git/DB/进程、模拟故障、PR 集成 | 工程模型沿已批准订阅和角色；额度/访问不明先报告 |
| 本机真实 runner 试行 | 在本人批准的 CLI/目录启动受托任务与接班测试 | 确认实际身份、沙箱与进程生存能力；不自动 clear 活跃团队 |
| P9 模型对照 | 6 任务×2 策略×2 次，独立回放 | 先给预算和中止条件，另获批准；未授权则完成 dry-run 验证 |
| 安装目标守卫/改实际部署入口 | 用户指定主机、身份、commit、路径、维护窗后执行 | 新凭据、服务身份、生产变更和真实外发分别授权 |

代码 key 由宿主读取；worker、监工/验收者、私有事件日志不包含密钥正文。不得调用 `ops/mimi-deploy` push 或现有 `deploy/gha/RUN` 来做验收。P3/P8 只在隔离环境准备入口；所有现网通道未统一前标 ADVISORY，不谎称可防绕过。

## 6. 验收、回退与交付

阶段状态分别为 DESIGN_APPROVED、CODE_VERIFIED、LOCAL_RUNTIME_VERIFIED、ENFORCEMENT_VERIFIED、PILOT_MEASURED、PRODUCTION_ENABLED。验证状态按实际范围逐项取得；未安装生产守卫不宣称生产强制控制已启用；某平台原生任务不存活就保留“安全点冷换班”，不拿它冒充热切换。

回退时停新认领、保存 attempt/op/证据，核实已接受的外部操作，然后切回旧调度。不能重置 epoch、重建空 DB、重发 unknown、删活动工作树或回退秘秘产品 schema。P9 的性能不佳可退策略，不改验收标准追绿。

只保留一份工作记录：施工时在此目录新增 DELIVERY.md，动态内容来自单一事件投影；人工解释明确区别观察与推断。完成后交 commit/PR、实际模型/版本、F01–F18 结果、权限与平台限制、试验预算/结果、回退步骤。无“已 T0”或未实测加速倍数。
