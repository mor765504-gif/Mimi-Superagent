# U03 · 今天摘要与早报施工指导

> 状态：指导已准备；功能代码尚未实现/未验收。本文件与 Draft PR 只交付施工依据。

- 功能 ID：`mimi_today_brief`；分支：`feat/ui26-u03-mimi_today_brief`；PR 目标：`main`，保持 Draft。
- 本线目录：`docs/worklines/U03/`；机读任务见 [task.json](task.json)。
- 范围：完成审阅版全部承诺行为；同线必要后端差量关联 `assisthub` companion PR。

## 1. 开工前必读

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工边界、共享写入、差量验证与停止条件。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：前端窄拆分、既有后端和状态归属。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：用户行为、证据分层和组合验收。
- [source-lock.json](../../../source-lock.json)：固定 UI、Core、Hermes 和分支候选来源；由 I0 更新。
- 本文引用的源码只读检查相关符号、直接调用者和既有测试；无需重新全仓调查。

## 2. 目标与完整承诺行为

按真实 get_brief、Feed 未读数、目标进度拼接今天面板；保留摘要跳转、早报显示与真实 cron 配置。接入现成日程与每日计划投影。

- 今天面板显示当前日期/时区，任务、等待、日程分别取真实状态；摘要跳转保留并定位对应稳定 ID。
- Feed 新内容数、目标剩余步骤和实际 job 配置取权威提供者；任一来源不可用显示 unknown/unavailable 与来源时间。
- 保留早报显示及真实 cron 配置接入，时间、周末规则以当前 job 为准；不得沿用样例“8 点、周末不发”。
- 接通固定钟点 events 与每日分钟预算 day_plans 的独立投影，保留 commitments、unfinished_yesterday、unplaced、lock_conflicts、last_plan_run。
- 直接复用日程记录/确认/取消、每日计划规划/移动及日历投影；外部冲突保留真实状态，不能显示为已同步。
- 直接复用归属：日程、每日计划与日历投影（固定钟点日程/日期分钟计划分开；日历投影冲突）

## 3. 固定源码与精确入口

下表是已审设计及缓存源码的固定引用；代码存在、候选 PR 存在、宿主已部署和验收通过分别记录。

| 来源文件（固定 SHA） | 符号与复用范围 | 来源限制 |
|---|---|---|
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `todayHTML / mimiPanel / renderPanel / panel / panel-close / sub-back`；保留现有布局、样式、丸子与交互入口；样例对象不是领域状态权威。 | UI 固定源 |
| [core/assisthub_core/tools/brief.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tools/brief.py) | `tasks_section / waiting_section / schedule_section`；get_brief 聚合：schedule、tasks、waiting、actions、system、ai_cost、revision、notification | main |
| [core/assisthub_core/tools/registry.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tools/registry.py) | `get_brief / _dispatch_get_brief`；Core 工具 get_brief | main |
| [deploy/hermes/cron/morning-brief.md](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/cron/morning-brief.md) | `morning brief instructions`；现有早报 cron prompt；main 指定 07:45 | main |
| [deploy/hermes/cron/morning-brief.md](https://github.com/mor765504-gif/assisthub/blob/b3cf0b6f4968a3965933b536a1b36d4b7fe37c36/deploy/hermes/cron/morning-brief.md) | `morning brief instructions`；删除退休源读取的 prompt 修复 | PR 374；open，未合入 main |
| [core/assisthub_core/events.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/events.py) | `record_event / confirm_event / cancel_event`；Core canonical event commands | main |
| [core/assisthub_core/day_plans.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/day_plans.py) | `grouped / move_day_plan / unfinished`；日期与分钟预算计划；不能伪装成固定钟点事件 | main |
| [core/assisthub_core/tools/registry.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tools/registry.py) | `get_schedule / plan_schedule / move_day_plan`；Core schedule 查询与规划工具 | main |
| [adapters/gcal_projection/google.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/gcal_projection/google.py) | `CalendarClient.update / CalendarClient.delete / GoogleApi / GooglePreconditionFailed`；日历客户端写入与 If-Match etag / HTTP 412 保护 | main |
| [adapters/gcal_projection/projection.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/gcal_projection/projection.py) | `desired_events / reconcile / readback_ok`；现有计划到日历的差量投影、身份绑定和写后读回 | Core 固定 main 来源 |

## 4. 写集与唯一所有者

| 允许本线写入 | 用途 |
|---|---|
| `web/features/mimi_today_brief/` | 本线专属适配/动作/行为验证 |
| `server/features/mimi_today_brief/` | 本线专属适配/动作/行为验证 |
| `tests/features/mimi_today_brief/` | 本线专属适配/动作/行为验证 |
| `web/shared/tracking/schedule.js` | U03 唯一维护 schedule.js 的日程/每日计划与投影适配。 |


- I0 独占 `index.html`、`web/shell/**`、`web/styles/**`、`web/shared/http.js`、`server/app.py`、`server/auth/**`、`server/shared/transport.py`、`contracts/common/**`、根依赖与 CI；本线提交挂载需求，由 I0 集成。
- C0 独占 `control/ui26` 的运行账本与公共控制文档；本线回报证据，不手改第二份总状态。
- U04 维护 tasks/waiting，U23 维护目标，U24 维护 Feed 未读状态，U22 维护 job 策略；U03 读取其权威结果，不复制相应命令或数据表。
- `server/features/` 仅转发、绑定身份、转换字段和投影回执；Core/Hermes 继续拥有领域状态，不在 lab 另建领域数据库。
- 同线 companion PR 落点：`core/assisthub_core/tools/brief.py`；`deploy/hermes/cron/morning-brief.md`。拟新增/接点不是现有文件事实；共享注册、迁移编号由 I0 单一写入。

## 5. 消费与产出契约

下列契约在本线既有 feature 路径或本指导中固定；公共契约缺口提交其 owner，不主动新增公共 contracts 目录。既有字段按原名引用，新增投影不得冒充当前已有 HTTP 路由。

| 方向 | 最小契约 | owner / 消费者 |
|---|---|---|
| 消费 | get_brief 的 schedule/tasks/waiting 等分区、as_of/状态/来源；缺失分区与真实空列表区分。 | 现有 Core tools |
| 消费 | Feed `content_id` 与 U24 未读计数/版本；目标 goal/step 当前状态。 | U06/U24、U23 |
| 消费 | 实际 job ID、启停、时区、计划与下一次运行字段；保留未知/过期来源。 | U22 / 现有 Hermes job |
| 产出 | 今天摘要按用户时区展示，跳转携带原领域 ID/类型，领域状态变化后刷新相应摘要。 | 今天面板与壳导航 |
| 消费/产出 | events 固定起止与状态、day_plans 日期/分钟预算/冲突；各自原生命令与回执。 | 现有 Core，U03 schedule.js |
| 产出 | 日历投影回执保留目标日历身份、etag、写后回读和冲突/未知原因。 | 现有 gcal_projection，不在 lab 写日历影子权威 |

## 6. 必须消除的设计歧义

- “今天”聚合不能相加不同领域未归一的状态；任务、等待、续费和日程保留类型，避免把同一事项重复计为多件待办。
- day_plans 代表日期/分钟预算，events 代表固定钟点；具体函数为 grouped/move_day_plan/unfinished，日历类名为 CalendarClient/GoogleApi。
- PR374 的退休来源修复固定在 b3cf0b6f4968a3965933b536a1b36d4b7fe37c36；缓存记录 open，不能宣称已合入或部署。该修复只约束对应早报验收。
- 摘要可直接读现有 Core 后端；U04/U23/U24/U22 的前端未完成不阻塞聚合契约和 fixture 施工。

## 7. 可执行施工步骤

### 步骤 1：冻结聚合与日期规则

对照 get_brief 与原 todayHTML，列清每块字段、领域 ID、时间基准和缺源显示；接任务/等待/目标/未读/job 的冻结 fixture。
产出检查：来源和计数规则可解释，未知与空值分开，跳转目标可追溯。

### 步骤 2：接真实摘要和来源跳转

在薄服务适配调用既有聚合/读口，映射到保留的今天布局；每项用原领域 ID 导航，动作回执后只更新受影响分区。
产出检查：标题、日期、数量不再来自 TRACK/FEED/GOALS/MEMORY 样例。

### 步骤 3：接日程与每日计划

schedule.js 区分 events 与 day_plans，接现成查询/记录/确认/取消及规划/移动命令，传版本前置条件；沿用日历 reconcile 与读回。
产出检查：固定钟点与分钟预算各自准确，计划冲突和投影漂移可呈现。

### 步骤 4：绑定早报与修复候选

读取实际 job 配置和输出，不硬写早报时间；按测试宿主选择包含 PR374 的候选，记录实际 head。若缺工具字段，只补本线最小 Core/prompt 差量。
产出检查：早报使用真实排程；退休来源场景的版本条件明确且已接线。

### 步骤 5：验收来源变化和投影

在隔离应用中改任务、等待、目标/未读源并观察摘要更新；验证跨日、缺源与 etag 冲突。把今天/任务/目标/Feed 组合场景交 I0。
产出检查：真实后端回读与面板一致；外部日历及早报发送未执行部分单列。

## 8. 必要用户行为验证

所有 fixture 均经过本线实际 renderer / adapter / action 入口；不能测试复制的业务逻辑或用源码字符串匹配代替行为。

| 层级 | 用户动作 / 边界 | 必须观察的结果 |
|---|---|---|
| fixture | 固定时区下跨日、来源缺失/过期、空列表。 | 日期与分组正确；未知不变成零、正常或全完成。 |
| fixture | 点击任务、Feed、目标摘要后返回。 | 导航保留真实领域类型/ID，收起和返回交互不丢失。 |
| fixture | 固定钟点会议与 90 分钟日计划、未排事项、锁冲突并存。 | 两类语义分开展示，冲突原样呈现，计数不重叠冒充。 |
| 真实应用测试环境 | 改任务/等待状态，再刷新今天面板。 | get_brief 与 UI 状态、来源时间一致；U04 页面是否完成不影响后端验证。 |
| 真实应用测试环境 | 目标步骤、Feed 未读与 job 配置发生变化。 | 对应分区由实际提供者更新；早报显示当前配置而非样例。 |
| 真实应用测试环境 | 记录/确认/取消日程、规划/移动日计划，模拟投影 etag 冲突。 | Core 状态持久，冲突不被吞掉或错误显示已同步。 |
| 外部 live | 授权测试日历写后读回、实际早报 job 在测试渠道运行。 | 投影目标/版本正确，包含 PR374 的场景不读取退休源；未执行的发送明确未验收。 |

施工后应提供以下本线命令；当前脚手架/测试文件尚未建立，下面是待建立的调用形态，未执行：

```sh
python -m unittest discover -s tests/features/mimi_today_brief -p 'test_*.py'
npx playwright test tests/features/mimi_today_brief
```

若 I0 已选定其他现有 runner，登记等价且实际可运行的命令、工作目录与环境变量名称；不为本文另造测试框架。外部 live 单列必要授权与服务条件，不在日志保存凭据。

## 9. 真依赖与并行边界

| 条件 | 本线实际要求 |
|---|---|
| `start_requires` | get_brief/日程读写及 Feed/Goal/job 计数契约固定即可，允许同契约 fixture 并行。 |
| `integration_requires` | 现有 Core 读写可达，U23/U24 的真实聚合读口与 U22 job 配置提供者就绪，I0 挂载 schedule.js。 |
| `acceptance_requires` | 可信测试 owner、隔离日历/job 数据和必要计数来源；退休源验收使用包含 PR374 的实际部署候选，外部发送另记 live。 |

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
