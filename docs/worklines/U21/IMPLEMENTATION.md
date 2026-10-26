# U21 · 督工疑点、决定与撤销施工计划

> 状态：本文件是实质施工指导；本次 Draft PR 尚未实现功能、尚未功能验收。PR base 为 main。
> 执行者：按本计划逐步实施，遵循 docs/CONTROL.md 当前 headless vNext 施工通道；既有授权范围内自主完成。

**Goal：** 把疑点的“重做、没问题、撤销”接到可回读、幂等且保留历史的真实决定。
**Architecture：** 读取既有 monitor/observation，沿同一工程控制 writer 追加决定与更正。lab 保留原疑点 UI，重做动作调用 U18，不复制任务状态机。
**Tech Stack：** 保留原生 HTML/CSS/JavaScript 与 mimi-ui；复用 Python Core/Hermes/工程控制，必要浏览器行为沿 Playwright。
**Spec：** 已审 UI26 总体设计、`docs/CONTROL.md` 与同目录 [task.json](task.json)；本线分支 `feat/ui26-u21-workshop_flags`。

## 1. 共用施工约束

- 先读 [CONSTRUCTION](../../CONSTRUCTION.md)、[ARCHITECTURE](../../ARCHITECTURE.md)、[ACCEPTANCE](../../ACCEPTANCE.md) 和 [source-lock.json](../../../source-lock.json)。
- 固定源只读复用；路径、命令、方法凡标“拟新增/拟定”均属后续施工，不代表当前已存在或部署。
- 保留既有布局、样式、丸子和全部本线交互；正常路径完成真实接线，拒绝、失败、unknown/stale 如实展示。
- 沿用既有服务和权限；lab 只做浏览器适配与投影，不另建业务状态权威，不用静态示例或本地成功替代功能。
- 各线只写自身范围；共享变更交唯一 owner。fixture 允许同期开工，真实验收条件仅阻塞对应节点。
- 验证限本线及直接受影响路径并保留既有必需 CI；不新增测试数量、覆盖率、全仓审计或逐线用户批准门槛。

## 2. 完整用户行为与完成边界

- 保留疑点列表、证据展开、flag=redo、flag=ok 与 flag-undo。
- 每次决定绑定真实 incident_id，持久保存 decision_ref、版本、作者来源及时间，刷新后可回读。
- 同一请求重试返回同一决定；冲突版本回读当前决定，不能静默覆盖。
- “没问题”只关闭该疑点，不改变 task/attempt 的 ACCEPTED 或交付状态。
- “重做”产生有 decision_ref 关联的真实 U18 重派请求，展示其已受理、失败或未知状态。
- “撤销”追加 supersedes 指向旧决定的更正，保留旧记录；已经发生的执行不能靠撤销标签倒转。

## 3. 固定来源与符号

| 来源 | 固定 SHA 源文件 | 读取符号与实际用途 |
|---|---|---|
| UI | [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `FLAGS / openFlag / needYou / flag-ev / flag / flag-undo` |
| Monitor | [tools/agent-monitor/agent_monitor.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/agent_monitor.py) | `Watcher.evaluate / collect_control；anomalies 与最近决定投影` |
| Core | [engineering/parallel_control/monitor.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/monitor.py) | `classify_event / EventConsumer.consume / P1Monitor.poll；incident/evidence 去重` |
| Core | [engineering/parallel_control/contracts.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/contracts.py) | `AppendObservation；只提供追加观察，不是完整决定 CRUD` |
| Core | [engineering/parallel_control/store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/store.py) | `Store._apply / snapshot；现有持久追加与 decision_refs 投影` |

## 4. 允许写集与共享唯一所有者

- `web/features/workshop_flags/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `server/features/workshop_flags/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `tests/features/workshop_flags/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- 本线指导与契约差量仅维护 `docs/worklines/U21/`；C0 的 control/ui26 运行账本不能由本线手改。
- 拟新增 `server/features/workshop_flags/contracts.py`（拟新增，位于已批准写集内）；只定义 UI 决定请求/投影，不重复定义完整控制协议。
- 同线 companion PR 拟新增 `engineering/parallel_control/ui_decisions.py` 与专属测试，补决定/更正事务。
- Store、公共 contracts/schema、工具注册仍归 I0；交接本线命令和索引差量，由同一 writer 持久化。
- `server/shared/workshop_control.py` 由 U17 独占；U18 redo 接口是消费者契约，不在 U21 另造 Supervisor。

## 5. 消费与产出契约

- 消费：incident_id、task_id/attempt_id、evidence_refs、来源时间；使用 U17 可信控制绑定和 U18 重派入口。
- 拟新增 `Decision={decision_ref,incident_id,action,version,supersedes,author_ref,created_at,related_op_ref}`。
- 拟新增请求 `DecisionRequest={request_key,incident_id,action:redo|ok,expected_version}`；身份由宿主提供。
- 拟新增 `CorrectionRequest={request_key,incident_id,supersedes,expected_version,reason}`；更正不会删除旧决定。
- 拟新增操作 `record_ui_decision` / `correct_ui_decision` / `read_ui_decisions`；这些不是现存 AppendObservation 的别名。
- 决定落库与用于回读的索引在同一权威事务中完成；AppendObservation 可复用事件载体，不能只留无消费者日志。
- 重做效果绑定同一 decision_ref/request_key；写决定与外部重派若不能原子完成，回读分开显示，恢复查询已有 op。
- 输出给 monitor 的 decision_refs 与前端疑点状态；“决定已记录”不等于“重派已启动”或“任务验收通过”。

## 6. 三段依赖，分别判断

| 条件 | 具体输入与解除方式 |
|---|---|
| `start_requires` | incident/decision/supersedes、版本与动作字段 fixture；不等待 U18 页面或 live monitor。 |
| `integration_requires` | U17 控制适配、同线决定持久化 companion PR、I0 公共注册；重做出口对接 U18。 |
| `acceptance_requires` | 真实疑点/事件读源、持久事务及重载回读；重做组合路径需要 U18 的真实 attempt 转换。 |

## 7. 五个可执行步骤

### 1. 定义决定与更正模型

- [ ] 在本线 feature 内契约及 adapter 中固定 incident_id、decision_ref、supersedes、CAS 和幂等键。
- [ ] 用现有 monitor 事件作 fixture，区分未决定、决定已存、重做效果进行中与已更正。

### 2. 补权威决定事务

- [ ] 在同线 ui_decisions.py 实现拟新增命令逻辑；共享 Store/schema 接线需求交 I0。
- [ ] 一次请求持久保存决定、相关索引与事件；重复请求复用同一 decision_ref，旧版本返回冲突。

### 3. 接只读证据与决定动作

- [ ] 将 flag-ev、flag=ok、flag-undo 绑定读写 adapter；展示权威回读和更正关系。
- [ ] 错误留在对应疑点上；未得到持久回执不把 FLAGS 本地字段当事实。

### 4. 把重做连到真实 U18

- [ ] 将 flag=redo 的决定引用、原 task/attempt 与证据传入 U18 的冻结入口。
- [ ] 记录相关 op/new_attempt；失败或未知只反映实际状态，撤销不反转已启动的尝试。

### 5. 验证幂等、更正及重做

- [ ] 通过真实 action/adapter 入口执行下表，完成一次疑点→决定→重派→更正的隔离场景。
- [ ] 核对重载、任务状态和历史引用；只复核本线及 U18 受影响契约。

## 8. 必要用户行为验证

| 场景 | 应观察结果 |
|---|---|
| 决定持久化 | 点没问题后重载，仍有同一 decision_ref；对应疑点关闭，task 状态不被改为 ACCEPTED。 |
| 重复与竞争 | 同 request_key 重试无重复决定；并发旧 version 显示冲突并回读当前值。 |
| 追加更正 | 撤销得到新 decision_ref/supersedes，旧决定及证据仍可查看。 |
| 真实重派 | 重做调用 U18 并得到真实 op/attempt；失败、未知与启动成功分别展示。 |
| 撤销的界限 | 重派已发生后撤销仅更正决定，任务执行和产物不被伪造回滚。 |

## 9. 执行命令与证据口径

- 拟新增 `tests/features/workshop_flags/test_contract.py`：通过真实本线 adapter/服务入口证明上表持久化、转换与必要负例。
- 拟新增 `tests/features/workshop_flags/journey.spec.mjs`：驱动实际原型 action/renderer；只验证上表需要浏览器证明的用户路径。
- 后续拟执行 `python -m unittest discover -s tests/features/workshop_flags -p 'test_*.py'`；使用真实临时状态/服务和冻结 fixture。
- 后续拟执行 `npx playwright test tests/features/workshop_flags/journey.spec.mjs`；依赖 I0 已接好的应用、Playwright 入口与隔离测试数据。
- 上述测试文件/命令尚未创建或运行；若 I0 既有测试入口名称不同，采用其真实入口并在回执记录确切命令，不新建第二套框架。
- fixture、真实隔离宿主、外部 live 分别标明。截图、日志文案、源码字符串匹配不能替代动作后的权威回读。
- 证据保留 candidate commit、Core/Hermes 来源、环境、观测时间、命令、实际结果和必要对象引用；私密数据不进 Git。

## 10. 交付收口与当前具体条件

- 功能实现后提交有意义的本线变更组；需要后端差量时关联同线 companion PR，26 是工作线数量而非最终 PR 数上限。
- 回执沿用 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact；必需但未执行的验收不能报 PASS。
- 一次范围复核集中处理真实问题；修复只重验受影响差量，无新增证据不反复全仓审查。
- 本线承诺接通、必要验证有结果且已证实的相关阻塞解决即交付；不以扩展平台或新增治理工作推迟收口。
- 代码回退用本线有意义提交的 revert；持久数据保留兼容，外部已发生效果只按真实取消/补偿处理。
- 具体接线说明：已核对 AppendObservation 只提供追加观察，完整决定事务仍需同线后端施工；此缺口不可通过重命名现有方法消除。
- 本轮只核对指导、任务卡、固定源和所有权；未启动产品、未写业务状态、未执行功能验收，也未证明任何 live 宿主已就绪。
- 现有信息足够完成并部署施工指导；未实测的服务可达性和共享接线在 task.json 按真实依赖登记，不凭假设把整线标 BLOCKED。
