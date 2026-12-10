# U23 · 目标、步骤与推进施工计划

> 状态：本文件是实质施工指导；本次 Draft PR 尚未实现功能、尚未功能验收。PR base 为 main。
> 执行者：按本计划逐步实施，遵循 docs/CONTROL.md 当前 headless vNext 施工通道；既有授权范围内自主完成。

**Goal：** 完整接通目标列表、新建、步骤追加/勾选、删除恢复与真实“让秘秘推进”回合。
**Architecture：** 新目标聚合放 AssistHub Core goals.py，由 Core 单 writer 持久化。lab 仅做可信身份适配及原型接线，推进复用 U01 会话发送。
**Tech Stack：** 保留原生 HTML/CSS/JavaScript 与 mimi-ui；复用 Python Core/Hermes/工程控制，必要浏览器行为沿 Playwright。
**Spec：** 已审 UI26 总体设计、`docs/CONTROL.md` 与同目录 [task.json](task.json)；本线分支 `feat/ui26-u23-mimi_goals`。

## 1. 共用施工约束

- 先读 [CONSTRUCTION](../../CONSTRUCTION.md)、[ARCHITECTURE](../../ARCHITECTURE.md)、[ACCEPTANCE](../../ACCEPTANCE.md) 和 [source-lock.json](../../../source-lock.json)。
- 固定源只读复用；路径、命令、方法凡标“拟新增/拟定”均属后续施工，不代表当前已存在或部署。
- 保留既有布局、样式、丸子和全部本线交互；正常路径完成真实接线，拒绝、失败、unknown/stale 如实展示。
- 沿用既有服务和权限；lab 只做浏览器适配与投影，不另建业务状态权威，不用静态示例或本地成功替代功能。
- 各线只写自身范围；共享变更交唯一 owner。fixture 允许同期开工，真实验收条件仅阻塞对应节点。
- 验证限本线及直接受影响路径并保留既有必需 CI；不新增测试数量、覆盖率、全仓审计或逐线用户批准门槛。

## 2. 完整用户行为与完成边界

- 保留目标概览、展开更多、目标详情、新建目标、添加步骤、勾选/取消完成及进度展示。
- 新建、步骤追加和切换在刷新或另一会话后仍存在；稳定 goal_id/step_id 不使用数组位置充当身份。
- 标题不能为空；保留原型未填首步骤时“想清楚第一步”的行为，新增步骤的空文字给出明确校验。
- 删除写入 tombstone；撤销/恢复恢复同一 goal_id、步骤与顺序，不靠 window._g 临时对象。
- 进度由当前步骤完成数计算；没有步骤时显示零进度，不生成虚假预测或执行状态。
- “让秘秘推进”携带目标标题、当前步骤和版本进入原生会话，等待真实回合回执；点击不把步骤改完成。
- 并发更新返回冲突与当前值；重试不重复建目标、步骤或聊天回合。

## 3. 固定来源与符号

| 来源 | 固定 SHA 源文件 | 读取符号与实际用途 |
|---|---|---|
| UI | [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `GOALS / showAllGoals / mimiPanel / goal / save-goal / step / push-goal / del-goal / restore-goal` |
| Core | [core/assisthub_core/tasks.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tasks.py) | `record_task / _load_for_change / _update；可借鉴请求去重与版本回执，非目标聚合` |
| Core | [core/assisthub_core/service_host.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/service_host.py) | `CoreServiceHost / environment_scopes；可信 owner/profile 绑定` |
| Core | [core/assisthub_core/store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/store.py) | `MIGRATIONS；沿现有 Core schema_v*.sql 迁移入口` |
| Core | [core/assisthub_core/contracts.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/contracts.py) | `SCHEMA_VERSION；共享版本由 I0 更新` |
| 排除误配 | [deploy/hermes/plugins/mimi_tavern/planner.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/plugins/mimi_tavern/planner.py) | `PlannerDecision.interaction_goal 是人格场景字段，不是用户目标 CRUD` |
| 排除误配 | [core/assisthub_core/learning/service.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/learning/service.py) | `LearningService 的 enrollment goal 文本不是多步骤目标` |

## 4. 允许写集与共享唯一所有者

- `web/features/mimi_goals/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `server/features/mimi_goals/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `tests/features/mimi_goals/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- 本线指导与契约差量仅维护 `docs/worklines/U23/`；C0 的 control/ui26 运行账本不能由本线手改。
- 拟新增 `server/features/mimi_goals/contracts.py`（拟新增，位于已批准写集内） 负责本线 Goal/Step 跨界字段。
- 必须同线 companion PR：`core/assisthub_core/goals.py`、`core/tests/test_ui26_goals.py`（拟新增）。
- 迁移最终为 `core/assisthub_core/schema_v<N>.sql`；本线交 pending SQL/断言，I0 按集成次序分配 N。
- `store.py:MIGRATIONS`、`contracts.py:SCHEMA_VERSION`、service/tool 注册由 I0 单写；不写旧 `db/migrations/`，不预占20/21/22。
- U01 独占 `web/shared/chat/send.js`；本线通过其冻结契约消费，不能另建会话发送器。

## 5. 消费与产出契约

- 消费：U07/I0 的可信 owner/profile 绑定和 U01 的原生 session_id、发送回执；浏览器不得自报 owner 成为权限。
- 拟新增 `Goal={goal_id,owner,title,sub,steps,version,deleted_at,created_at,updated_at}`。
- 拟新增 `Step={step_id,title,position,done}`；步骤身份稳定，沿已审设计使用 title/done；完成态写显式布尔值，不传 toggle 指令。
- 拟新增 Core 操作 `list_goals`、`create_goal`、`append_step`、`set_step_done`、`delete_goal`、`restore_goal`。
- 变更参数包含 request_key、goal_id/step_id、expected_version；创建无既有版本，服务生成 ID。
- 拟新增回执 `{applied,reason,goal,request_key}`，冲突返回当前 Goal；请求去重受 owner 作用域约束。
- 删除规则采用可恢复 tombstone，保留原步骤/顺序；不新增定时硬删除，恢复时校验当前版本。
- 推进请求将目标标题、步骤完成态、goal_id/version 作为数据交 U01 发送；关联返回的原生 session/message/run 身份。
- 向 U03 输出真实目标数和步骤进度读模型；不能用 task、persona 或学习 goal 偷换本领域。

## 6. 三段依赖，分别判断

| 条件 | 具体输入与解除方式 |
|---|---|
| `start_requires` | 本线 Goal/Step 最小契约及原生消息 fixture；无需等待另一套目标系统或聊天页面完成。 |
| `integration_requires` | 同线 Core companion PR、I0 迁移/服务注册、U07 owner 绑定；推进出口接 U01。 |
| `acceptance_requires` | 真实 Core 持久化与重启回读、真实会话发送；U03 摘要和 U01 推进只做受影响组合。 |

## 7. 五个可执行步骤

### 1. 冻结聚合与迁移差量

- [ ] 在本线契约中定义稳定 ID、显式完成态、版本、tombstone、幂等回执和恢复规则。
- [ ] 准备包内 pending schema 与迁移断言交 I0；最终 N 未分配前不修改公共迁移表。

### 2. 实现 Core 持久命令

- [ ] 在同线 goals.py 实现上述六类操作，沿 Core 单 writer、可信 owner 与现有去重/冲突惯例。
- [ ] 用真实临时数据库验证新建、追加、勾选、删除恢复及另一 owner 拒绝；不另建 lab 数据库。

### 3. 接目标 UI 与回执

- [ ] 在 feature.js/actions.js/adapter.js（拟新增）映射既有目标入口，追加步骤动作按相同 UI 语言补齐。
- [ ] 刷新从 Core 回读，冲突保留用户输入并展示最新值；删除恢复按服务状态呈现。

### 4. 接真实目标推进回合

- [ ] 调用 U01 冻结发送入口，提交当前目标与步骤数据并记录原生回执。
- [ ] 双击/未知结果按同一请求查询；只有后续真实工具结果支持时才另行写步骤完成，不从点击推断。

### 5. 验证持久、恢复与推进

- [ ] 通过本线真实 adapter/action 运行下表；迁移与服务注册集成后验证重启和一次目标推进。
- [ ] 给 U03 提交稳定读字段，记录 lab/Core 两个 PR、候选和实际未验证节点。

## 8. 必要用户行为验证

| 场景 | 应观察结果 |
|---|---|
| 完整 CRUD | 新建→追加步骤→勾选/取消→刷新，ID、顺序、完成数与 Core 一致。 |
| 输入与重试 | 空标题拒绝、默认首步骤一致；同 request_key 不重复建目标或步骤。 |
| 删除恢复 | 删除后重载默认列表不含该项，恢复后同 goal_id 与步骤回归。 |
| 冲突与归属 | 另一会话旧 version 得到冲突；其他 owner 不能读改该目标。 |
| 真实推进 | 一次点击产生正确 session 的真实回合，文本包含当前步骤；完成数在没有结果时不变。 |
| 迁移与重启 | I0 分配的 schema 迁移可重开库，旧数据和 tombstone 保留；关闭重开服务后状态一致。 |

## 9. 执行命令与证据口径

- 拟新增 `tests/features/mimi_goals/test_contract.py`：通过真实本线 adapter/服务入口证明上表持久化、转换与必要负例。
- 拟新增 `tests/features/mimi_goals/journey.spec.mjs`：驱动实际原型 action/renderer；只验证上表需要浏览器证明的用户路径。
- 后续拟执行 `python -m unittest discover -s tests/features/mimi_goals -p 'test_*.py'`；使用真实临时状态/服务和冻结 fixture。
- 后续拟执行 `npx playwright test tests/features/mimi_goals/journey.spec.mjs`；依赖 I0 已接好的应用、Playwright 入口与隔离测试数据。
- 上述测试文件/命令尚未创建或运行；若 I0 既有测试入口名称不同，采用其真实入口并在回执记录确切命令，不新建第二套框架。
- fixture、真实隔离宿主、外部 live 分别标明。截图、日志文案、源码字符串匹配不能替代动作后的权威回读。
- 证据保留 candidate commit、Core/Hermes 来源、环境、观测时间、命令、实际结果和必要对象引用；私密数据不进 Git。

## 10. 交付收口与当前具体条件

- 功能实现后提交有意义的本线变更组；需要后端差量时关联同线 companion PR，26 是工作线数量而非最终 PR 数上限。
- 回执沿用 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact；必需但未执行的验收不能报 PASS。
- 一次范围复核集中处理真实问题；修复只重验受影响差量，无新增证据不反复全仓审查。
- 本线承诺接通、必要验证有结果且已证实的相关阻塞解决即交付；不以扩展平台或新增治理工作推迟收口。
- 代码回退用本线有意义提交的 revert；持久数据保留兼容，外部已发生效果只按真实取消/补偿处理。
- 具体接线说明：目标 CRUD 在已核对范围没有同构后端，必须完成本线 Core companion PR。迁移序号尚待 I0 集成分配，是共享接线条件，不是停止 lab/Core 独立施工的理由。
- 本轮只核对指导、任务卡、固定源和所有权；未启动产品、未写业务状态、未执行功能验收，也未证明任何 live 宿主已就绪。
- 现有信息足够完成并部署施工指导；未实测的服务可达性和共享接线在 task.json 按真实依赖登记，不凭假设把整线标 BLOCKED。
