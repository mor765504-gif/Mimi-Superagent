# U16 · 实际协作图、30 天调用与建议 · 施工指导

> 当前是施工指导 Draft。功能代码尚未实现，真实应用和外部 live 尚未验收；本文件不是完成回执。

- 分支：`feat/ui26-u16-org_actual`；PR base：`main`。
- 本线任务卡：[task.json](task.json)。
- 功能承诺沿已审阅 UI26 设计；本文新增适配字段/接点均按 proposed 待施工实现。

## 1. 先读共用约束

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工顺序、最小差量、共享写入与跨仓协作。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：lab 薄适配、Hermes/Core/控制宿主的权威边界。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：fixture、真实应用、外部 live 与候选证据规则。
- [source-lock.json](../../../source-lock.json)：固定源码与特殊分支版本；与下列引用不符时报告具体差异。

## 2. 完整交付行为

- 保留当前实际协作图、30 天调用计数、正式与实际差异及组织建议；当前协作树和历史计数各自标注来源与时间。
- 以实际事件聚合固定窗口，显示观察覆盖和同步时间；未观察的历史不补零为完整结论，也不要求先等待 30 天才能交付。
- 调用按稳定 seat_id 归属，临时 agent 依 spawned_by 计入岗位；缺归属数据明确显示未归属与证据口径。
- 采纳建议必须真实修改对应正式组织或成员配置，并持久记录决定与写回回执；刷新后可回读实际配置和决定。
- 撤销对仍可恢复的配置执行有版本更正；并发变更时冲突回读，保留旧决定，不只切回本地 PROPOSALS.st。

原任务卡验收：当前协作与30天计数分别标注窗口/覆盖；采纳建议完成对应真实配置写回并可回读，刷新保留决定；撤销对尚可恢复的配置产生有版本更正并回读；无正式写入口是本线待补工作，不以只读呈现算完成。

## 3. 固定源与准确复用点

| 固定源文件 | 现存符号/入口 | 版本边界 |
|---|---|---|
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `orgOverview / propsHTML / calledN / offCalls / graphPaint / graphHL`；动作 `og-collab / org-prop / prop / prop-undo` | UI 固定源；演示行为须替换真实接线 |
| [assisthub/deploy/runcaihub-monitor/panels/agent_monitor.py](https://github.com/mor765504-gif/assisthub/blob/fc079e2dbefb78e7f093638be7495c8fc40979f2/deploy/runcaihub-monitor/panels/agent_monitor.py) | `collect_hierarchy / Monitor.collect_once` | runcaihub-monitor-cloud；不在 main |
| [research-agent-v2/tools/agent-monitor/monitor_view.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/monitor_view.py) | `describe / build_execution` | main（已核验固定源） |
| [research-agent-v2/docs/ui/org/seats-registry.md](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/docs/ui/org/seats-registry.md) | `运行日志里临时 agent 的最少字段` | main（已核验固定源） |

- collect_hierarchy/Monitor.collect_once 位于 runcaihub-monitor-cloud 固定分支，不是 main 已部署证明。
- monitor 的当前层级/执行投影不能直接证明 30 天调用；历史事件时间和去重身份需要单独接入。
- 原型采纳会修改 SEATS/群成员；正式写入口缺失是本线待实现后端工作，不能改成交付只读建议。

## 4. 写集、唯一所有者与 companion PR

本线在 lab 的独占写路径：

- `web/features/org_actual/`
- `server/features/org_actual/`
- `tests/features/org_actual/`

- 消费 U15 唯一 contracts/seats.json；需要群成员调整时调用 U02 的领域契约，不能直接改 GROUPS 或复制群服务。
- U17 拥有 server/shared/workshop_control.py；本线复用宿主绑定与现有观察源，U21 决定语义交点共享必要字段，不互改目录。
- assisthub companion PR 在 engineering/parallel_control/ 补历史调用聚合、建议决定及对应合法配置写入口；具体模块为 proposed。
- I0 唯一注册公共路由和迁移；lab 只做查询/动作投影，不持有另一份权威组织配置或建议决定数据库。

共享文件变更给对应 owner 提供具体 patch/接口需求，由唯一 owner 接线；不通过复制实现绕开所有权。

## 5. 消费与产出契约

| 方向 | 最小内容 | 来源/规则 |
|---|---|---|
| 消费 | run_id、seat/spawned_by、call 事件与事件时间 | 来源见运行日志约定；缺字段不凭当前图推算历史。 |
| 拟新增 | window_start/window_end/as_of/timezone、coverage（proposed） | 冻结半开窗口边界、去重键和部分覆盖含义。 |
| 产出 | 当前协作与 30 天计数两种读模型 | 带 source、同步时间、归属规则和可追溯事件引用。 |
| 拟新增 | proposal_id、decision_ref、expected_version、请求身份 | 决定与配置写回是同一可回读操作，具体入口待 companion PR。 |
| 产出 | before/after version、mutation receipt、决定状态 | 记录实际修改哪个 registry/成员配置，不只记录采纳文本。 |
| 产出 | 撤销更正引用与冲突结果 | 指向原决定；不能覆盖用户在采纳后另作的新配置。 |

这里的 proposed 是待实现的窄接点，不是已存在 HTTP API；编码时记录实际符号、字段与注册位置，不编造可调用路由。

## 6. 可执行施工步骤

1. **固定计数口径。** 与 U15/宿主确定岗位归属、窗口时间、去重和覆盖定义，准备跨边界及部分历史 fixture。

2. **接历史和当前读源。** 保持当前 hierarchy/执行投影来源时间，独立聚合历史 calls；缺时间或归属明确列出，不能填成完整历史。

3. **实现采纳领域写回。** 在 assisthub 补版本化 proposal decision 与合法 registry/成员变更；同线保留原值、写后回读和决定引用。

4. **接撤销与 UI。** 复用 propsHTML/graphPaint；采纳/不采纳/撤销均由回执驱动，冲突显示最新配置而不静默覆盖。

5. **完成真实配置闭环。** 在隔离配置通过应用采纳后刷新、撤销后再回读；同时抽查计数到实际事件的映射。

## 7. 必要验证与环境边界

| 层次 | 执行内容与可以证明的事实 |
|---|---|
| Fixture | 固定时钟与事件覆盖 30 天边界、重复、临时归属、部分覆盖；建议 fixture 覆盖采纳/拒绝/撤销/冲突。 |
| 真实应用测试环境 | 真实聚合服务、决定持久化与隔离 registry/成员配置写入口，经真实应用完成写后回读及重启恢复。 |
| 外部/目标宿主 live | 真实宿主事件与 cloud 同步时间验证所声明覆盖；配置变更只用已授权测试目标，缺合法写入口不能宣称完成。 |

至少证明下列行为，复用已有正确测试；不机械增加条数、覆盖率或全仓回归：

- 窗口边界外事件不计入，重复事件不重复计数；部分覆盖和最新同步时间准确可见。
- 临时 agent 调用按 spawned_by 归属；未知归属单列，计数可追溯到实际 run/call 证据。
- 采纳后配置版本实际变化、决定有引用且刷新保留；不采纳只记录决定，不改配置。
- 撤销生成更正并恢复可恢复配置；采纳后出现第三方变更时版本冲突，不覆盖新值。
- 当前协作树、30 天调用数和正式组织分别呈现事实，不能以当前进程数量代替历史次数。

测试数据、端口、临时目录/数据库按本线隔离；只跑本线和直接受影响路径及仓库既有必需 CI。

**命令状态：待施工实现。** 本 Draft 不提供虚构的启动或测试命令；I0 可运行壳就绪后，将实际命令、工作目录、环境变量名称和退出结果补入本线回执。
真实环境缺项记具体 ENVIRONMENT/BLOCKED；fixture 通过不能替代真实应用或外部 live 通过。

## 8. 开工、集成、验收条件

| 条件 | 本线真实依赖 |
|---|---|
| start_requires | run/seat/call、时间窗/覆盖与 proposal 决定契约固定即可开发，不等待 30 天真实观察。 |
| integration_requires | U15 seats、历史事件源、可信控制宿主及本线决定/配置写回 companion PR；群变更使用 U02 契约。 |
| acceptance_requires | 声明窗口有对应覆盖证据，cloud 来源时间可验证；采纳/撤销真实写回和刷新回读已完成。 |

跨线引用是接口/组合验收交点，不以另一条前端尚未 ACCEPTED 构造启动环；可用同版 fixture 先行施工。

## 9. 交付与停止条件

- 本线承诺行为完整保留；不隐藏原按钮、不改弱断言，也不引入无需求依据的平台/框架。
- 应用代码、契约、必要行为测试、真实后端 companion PR 与公共接线需求形成一个可核对变更组。
- 证据标明候选 head、环境层次、对象 ID、预期/实际、命令和输出引用；未执行项与具体阻塞单列。
- 交出时间/覆盖口径、可追溯计数样例、配置前后版本及采纳/撤销决定链，记录缺少的历史范围。
- 完成功能与直接边界复核后只修真实缺陷并补验受影响路径；不另加多轮审查或每线全仓测试。
- C0 更新唯一账本；单份指南或 Draft PR 发布不等于 CODE_INTEGRATED、RC_ACCEPTED 或生产部署。

**本次文档状态：** 仅依据已核验固定源编制施工包；尚未运行产品测试、尚未取得本线 live 证据。
