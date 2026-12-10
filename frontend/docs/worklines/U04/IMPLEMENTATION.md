# U04 · 待办列表、完成与续费提醒施工指导

> 状态：指导已准备；功能代码尚未实现/未验收。本文件与 Draft PR 只交付施工依据。

- 功能 ID：`mimi_tasks`；分支：`feat/ui26-u04-mimi_tasks`；PR 目标：`main`，保持 Draft。
- 本线目录：`docs/worklines/U04/`；机读任务见 [task.json](task.json)。
- 范围：完成审阅版全部承诺行为；同线必要后端差量关联 `assisthub` companion PR。

## 1. 开工前必读

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工边界、共享写入、差量验证与停止条件。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：前端窄拆分、既有后端和状态归属。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：用户行为、证据分层和组合验收。
- [source-lock.json](../../../source-lock.json)：固定 UI、Core、Hermes 和分支候选来源；由 I0 更新。
- 本文引用的源码只读检查相关符号、直接调用者和既有测试；无需重新全仓调查。

## 2. 目标与完整承诺行为

将 TRACK 拆为任务、等待、日程与订阅提醒的展示投影；接完成、稍后、改期等现有任务命令，保留现有待办列表和展开。维护直接复用的 waiting 适配。 核对原UI双向勾选承诺对应的领域类型；缺少恢复命令时在同线补最小reopen/恢复能力，保留完整交互。

- 保留“要盯着的”列表、展开/收起、完成与恢复的双向勾选；状态只在领域回执确认后更新。
- TRACK 条目必须带领域类型与原 ID：task、waiting、event、subscription reminder 各走对应动作。
- 任务完成、稍后、改期及恢复操作真实生效，重载可回读；缺失 reopen 能力在本线补齐。
- 等待回复读取 counterparty/channel/since/expect_by/last_event_at，保留 overdue、quiet、waiting、needs_more、received 五类投影与 record/update。
- 续费提醒使用真实 renewal_at 和 reminder 策略；处理/恢复提醒不等于已经付款或已续费。
- 直接复用归属：等待回复与追踪状态（waiting五类分组及record/update回执）

## 3. 固定源码与精确入口

下表是已审设计及缓存源码的固定引用；代码存在、候选 PR 存在、宿主已部署和验收通过分别记录。

| 来源文件（固定 SHA） | 符号与复用范围 | 来源限制 |
|---|---|---|
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `todayHTML / mimiPanel / renderPanel / track / more-track`；保留现有布局、样式、丸子与交互入口；样例对象不是领域状态权威。 | UI 固定源 |
| [core/assisthub_core/tasks.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tasks.py) | `record_task / complete_task / snooze / reschedule_task / update_task / open_tasks`；Core task commands；expected_version、request_key | main |
| [core/assisthub_core/tools/registry.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tools/registry.py) | `_dispatch_get_tasks`；get_tasks：overdue/today/upcoming/undated/snoozed | main |
| [core/assisthub_core/subscriptions/tools.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/subscriptions/tools.py) | `NAMES / TOOL_SPECS / spec`；get_subscriptions、record_subscription、record_subscription_observation、manage_subscription_reminder 的工具声明 | main；TRACK 的 VPN 续费可取 renewal_at；提醒不等于购买或续费。 |
| [core/assisthub_core/waiting.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/waiting.py) | `record_waiting / update_waiting / open_waiting`；Core waiting commands；waiting/needs_more/received/done/cancelled | main |
| [core/assisthub_core/tools/registry.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tools/registry.py) | `get_waiting`；get_waiting：overdue/quiet/waiting/needs_more/received | main |
| [core/assisthub_core/subscriptions/service.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/subscriptions/service.py) | `get_subscriptions / record_subscription / record_subscription_observation / COMMANDS`；订阅资产读取/记录；manage_subscription_reminder 从 reminders 引入 | Core 固定 main 来源 |

## 4. 写集与唯一所有者

| 允许本线写入 | 用途 |
|---|---|
| `web/features/mimi_tasks/` | 本线专属适配/动作/行为验证 |
| `server/features/mimi_tasks/` | 本线专属适配/动作/行为验证 |
| `tests/features/mimi_tasks/` | 本线专属适配/动作/行为验证 |
| `web/shared/tracking/waiting.js` | U04 唯一维护 waiting.js 的等待分组、record/update 与状态投影。 |


- I0 独占 `index.html`、`web/shell/**`、`web/styles/**`、`web/shared/http.js`、`server/app.py`、`server/auth/**`、`server/shared/transport.py`、`contracts/common/**`、根依赖与 CI；本线提交挂载需求，由 I0 集成。
- C0 独占 `control/ui26` 的运行账本与公共控制文档；本线回报证据，不手改第二份总状态。
- U03 拥有 schedule.js 和日程接线；本线将 event 类型动作交给其契约，必要后端事件差量由 I0 协调单一写入。U03 摘要消费本线回读，不另造任务状态。
- `server/features/` 仅转发、绑定身份、转换字段和投影回执；Core/Hermes 继续拥有领域状态，不在 lab 另建领域数据库。
- 同线 companion PR 落点：`core/assisthub_core/tasks.py（补缺失最小reopen能力）`；`core/assisthub_core/tools/registry.py（完成/恢复工具接点）`；`core/assisthub_core/subscriptions/（原UI承诺类型所需恢复语义）`。拟新增/接点不是现有文件事实；共享注册、迁移编号由 I0 单一写入。

## 5. 消费与产出契约

下列契约在本线既有 feature 路径或本指导中固定；公共契约缺口提交其 owner，不主动新增公共 contracts 目录。既有字段按原名引用，新增投影不得冒充当前已有 HTTP 路由。

| 方向 | 最小契约 | owner / 消费者 |
|---|---|---|
| 消费 | typed item：领域类型、原 task/waiting/event/asset/reminder ID、版本、状态、日期精度与来源时间。 | 既有 Core；U03 日程 |
| 消费/产出 | task 命令沿用 complete_task/snooze/reschedule_task/update_task；reopen 为待补最小领域动作。 | U04 companion PR |
| 消费/产出 | waiting 原生状态与五类查询分组分开；update_waiting 携带 expected_version/request_key。 | U04 waiting.js |
| 消费/产出 | subscription 的 renewal_at、资产版本与 reminder create/update/pause/resume/cancel/list 回执。 | 现有订阅域 |
| 产出 | 每种类型明确“处理/恢复”的命令表、允许前态和成功回读；不可统一写本地 done。 | U04；event 交 U03 契约 |
| 产出 | applied/reason/current record/version 的权威投影；冲突/未知不覆盖，重复请求不重复产生效果。 | U03 摘要与当前列表 |

## 6. 必须消除的设计歧义

- complete_task 当前没有对应 reopen，update_task 仅允许改指定字段且要求 open；不能把修改本地 done 或调用 update_task 当恢复完成。
- 事件勾选不能偷换成取消会议，续费勾选不能宣称完成购买。施工第一步为每个真实类型冻结处理/恢复含义，缺命令由本线最小后端差量补齐。
- waiting 的五类读取分组与 waiting/needs_more/received/done/cancelled 领域状态不同，不能用分组名直接覆盖状态。
- 旧版本重复完成可能返回 already_done 或 version_conflict；验收关键是不重复写、不覆盖新状态，并向用户解释当前权威结果。

## 7. 可执行施工步骤

### 步骤 1：建立按类型动作表

把 TRACK 样例替换成带领域类型和原 ID 的投影，逐项写明完成、恢复、稍后、改期的命令、前态和回执。与 U03 对齐会议处理语义。
产出检查：所有可操作条目都能追到对应领域动作；恢复承诺没有被删减。

### 步骤 2：复用读取与 waiting 接线

调用 get_tasks/get_waiting/get_subscriptions 和日程读口；waiting.js 保留五类分组和真实字段，列表使用实际日期、状态与来源。
产出检查：收起/展开和空态保留，样例数量与 done 不再影响真实显示。

### 步骤 3：补缺失恢复命令

在 assisthub 同线 PR 为任务补最小 reopen，并按实际类型补必要恢复语义；沿用版本、事件记录、请求去重，核对完成任务对 day_plans 的既有影响。
产出检查：完成后可真实恢复，历史可追溯；不凭空重启已完成的外部执行。

### 步骤 4：接写动作与冲突回读

按钮带真实 ID、expected_version 和稳定 request_key；成功后回读列表/摘要，冲突显示当前记录，未知先查结果。提醒动作只改变对应提醒策略。
产出检查：重复点击、断网重试和双客户端更改均不会重复写或静默覆盖。

### 步骤 5：验证双向交互并交付

在隔离 Core 数据上分别完成/恢复任务、更新等待、处理/恢复提醒与事件，刷新后核对；只补本线受影响测试及与 U03 的一次跨边界场景。
产出检查：每种类型都有行为证据；需要外部日历的部分单列，不假称付款/发信已发生。

## 8. 必要用户行为验证

所有 fixture 均经过本线实际 renderer / adapter / action 入口；不能测试复制的业务逻辑或用源码字符串匹配代替行为。

| 层级 | 用户动作 / 边界 | 必须观察的结果 |
|---|---|---|
| fixture | 混合任务、等待、会议、续费条目并切换展开。 | 列表保留原布局；每个动作路由到正确领域与原 ID。 |
| fixture | 完成请求重复、超时未知、旧版本恢复。 | 无第二次效果；未知先回读，冲突不覆盖新状态。 |
| fixture | waiting 五类分组和 received/done 等状态。 | 分组与领域状态分别映射，人物/渠道/时间可见。 |
| 真实应用测试环境 | 完成任务后恢复、稍后和改期，再刷新。 | Core 回读与界面一致，reopen 实际执行，day_plans 影响符合领域语义。 |
| 真实应用测试环境 | record/update waiting；处理与恢复订阅提醒。 | 记录持久、版本正确；续费金额/付款状态未被伪造。 |
| 真实应用测试环境 | 对会议类型执行冻结的处理/恢复语义。 | 真实事件域回读一致；勾选没有意外取消会议或删除日历。 |
| 外部 live | 仅在确需验证外部投影时使用授权测试日历/提醒渠道。 | 真实外部回读单列；纯 Core 待办成功不声称购买、续费或外发成功。 |

施工后应提供以下本线命令；当前脚手架/测试文件尚未建立，下面是待建立的调用形态，未执行：

```sh
python -m unittest discover -s tests/features/mimi_tasks -p 'test_*.py'
npx playwright test tests/features/mimi_tasks
```

若 I0 已选定其他现有 runner，登记等价且实际可运行的命令、工作目录与环境变量名称；不为本文另造测试框架。外部 live 单列必要授权与服务条件，不在日志保存凭据。

## 9. 真依赖与并行边界

| 条件 | 本线实际要求 |
|---|---|
| `start_requires` | task/waiting/subscription 字段、版本/请求键和各类型处理/恢复契约冻结即可，可用 fixture 并行。 |
| `integration_requires` | U07/I0 的可信 Core 调用、同线 reopen/恢复差量、U03 event 契约和实际后端命令可用。 |
| `acceptance_requires` | 隔离 Core 持久数据与真实 owner/scope；所有承诺可恢复类型获得回读，外部投影仅约束对应节点。 |

- 其他前端页面未 `ACCEPTED` 不等于后端不可调用；冻结契约和 fixture 足够即可开始本线施工。
- 只阻塞缺少真实提供者的接线/验收节点。相同根因两轮没有新证据时报告最小解除条件，其余就绪工作继续。

## 10. 交付条件与结束标准

- 本节是后续功能交付标准；当前指导 PR 不勾选、不宣称功能完成。
- 上述承诺交互和分配的直接复用接线可在真实应用入口操作，刷新与回读符合权威状态。
- 必要 companion PR 与实际使用 head 已关联；保留原修复 owner 和已有可复用证据。
- 每份回执记录候选 SHA、环境层级、实际命令、expected / actual / evidence 和未验证边界；未执行验收不写 PASS。
- 完成本线及直接受影响检查，保留既有必需 CI；一次有范围审查集中返回问题，修复后仅检查差量和受影响路径。
- 不以禁用/隐藏承诺按钮、只读替代写动作、吞异常、skip 或弱化断言换取完成。
- 回退有意义提交；持久数据走兼容回退，已产生外部效果依据真实取消/补偿回执处理。
- 向 C0/I0 交付代码、接线需求、必要组合场景、证据位置和具体未验证部分；原完成定义满足后停止扩展。
