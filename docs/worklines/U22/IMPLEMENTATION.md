# U22 · 例程启停、运行记录与花费提醒施工计划

> 状态：本文件是实质施工指导；本次 Draft PR 尚未实现功能、尚未功能验收。PR base 为 main。
> 执行者：按本计划逐步实施，遵循 docs/CONTROL.md 当前 headless vNext 施工通道；既有授权范围内自主完成。

**Goal：** 让例程开关、花费提醒策略、运行记录及额度投影都反映真实来源和可恢复状态。
**Architecture：** Hermes jobs、来源 timer 各走自己的既有入口；运行数与 guard 状态由 Core/现有宿主持久化并被真实消费者读取。lab 负责统一展示，不成为 cron 或账本权威。
**Tech Stack：** 保留原生 HTML/CSS/JavaScript 与 mimi-ui；复用 Python Core/Hermes/工程控制，必要浏览器行为沿 Playwright。
**Spec：** 已审 UI26 总体设计、`docs/CONTROL.md` 与同目录 [task.json](task.json)；本线分支 `feat/ui26-u22-routines_guard`。

## 1. 共用施工约束

- 先读 [CONSTRUCTION](../../CONSTRUCTION.md)、[ARCHITECTURE](../../ARCHITECTURE.md)、[ACCEPTANCE](../../ACCEPTANCE.md) 和 [source-lock.json](../../../source-lock.json)。
- 固定源只读复用；路径、命令、方法凡标“拟新增/拟定”均属后续施工，不代表当前已存在或部署。
- 保留既有布局、样式、丸子和全部本线交互；正常路径完成真实接线，拒绝、失败、unknown/stale 如实展示。
- 沿用既有服务和权限；lab 只做浏览器适配与投影，不另建业务状态权威，不用静态示例或本地成功替代功能。
- 各线只写自身范围；共享变更交唯一 owner。fixture 允许同期开工，真实验收条件仅阻塞对应节点。
- 验证限本线及直接受影响路径并保留既有必需 CI；不新增测试数量、覆盖率、全仓审计或逐线用户批准门槛。

## 2. 完整用户行为与完成边界

- 保留 routine 开关、运行记录、最后查看结果、guard=pause/snooze/keep 和 guard-undo。
- 暂停/恢复必须改真实 Hermes job 或明确的来源 timer，并回读该 provider 的配置。
- “30 天不再问”与“再运行 20 次后提示”必须有持久策略和实际消费者，重启后继续生效。
- 记录真实运行次数、最近运行/结果及 last_viewed_at；不能用界面点击次数充当执行数。
- 撤销按当前版本更正策略；只有本次决定造成的暂停才可在状态仍匹配时恢复，不能强行打开本就暂停的任务。
- 接通额度、容量、用量、重置时间、来源和新鲜度；unknown/stale 保留原状态，不变成 0 或新鲜可用。
- 额度展示保持只读；已有容量建议与调度策略不能被前端展示偷换为已授权控制。

## 3. 固定来源与符号

| 来源 | 固定 SHA 源文件 | 读取符号与实际用途 |
|---|---|---|
| UI | [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `ROUTINES / RUNS / SPARK / routinesHTML / runsHTML / routine / guard / guard-undo` |
| Hermes | [gateway/platforms/api_server.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server.py) | `_handle_list_jobs / _handle_get_job / _handle_pause_job / _handle_resume_job / _handle_run_job` |
| Core | [core/assisthub_core/jobs.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/jobs.py) | `enqueue / lease / complete / fail；持久队列，不是 cron CRUD` |
| Core | [engineering/parallel_control/metrics.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/metrics.py) | `UsageRecord / summarize_metrics；失败等结果也计入实际用量` |
| Core | [core/assisthub_core/usage/ledger.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/usage/ledger.py) | `record / replay_jsonl；attempt 用量与回放` |
| Monitor | [tools/agent-monitor/agent_monitor.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/agent_monitor.py) | `quota_item / collect_quotas / claude_quota_items / codex_quota_items / agy_quota_items` |
| Monitor | [tools/agent-monitor/monitor_view.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/agent-monitor/monitor_view.py) | `build_execution；confirmed count / lower_bound` |

## 4. 允许写集与共享唯一所有者

- `web/features/routines_guard/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `server/features/routines_guard/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `tests/features/routines_guard/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- 本线指导与契约差量仅维护 `docs/worklines/U22/`；C0 的 control/ui26 运行账本不能由本线手改。
- `web/shared/workshop/quota.js` 由 U22 独占，保持额度、容量、用量各自口径与来源。
- 同线 companion PR 拟增 `core/assisthub_core/routines_guard.py`、`deploy/hermes/plugins/mimi_routines_guard/` 及专属测试，只补 guard/运行计数缺口。
- 如需 Core schema 差量，交 I0 分配 `schema_v<N>.sql` 并接 MIGRATIONS/SCHEMA_VERSION；不争写公共注册。
- B 站来源为独立分支 `e49f38bce1d83c54bb26716f95f362b343be631a` 的 `deploy/mimi-bili/`；timer 的实际 unit/binding 由宿主提供，不能推定已部署。

## 5. 消费与产出契约

- 消费：U07 可信 profile/来源能力，原生 `GET /api/jobs`、`GET /api/jobs/{job_id}`、`POST /api/jobs/{job_id}/pause` 与 `POST /api/jobs/{job_id}/resume`。
- 拟新增 `RoutineView={provider,job_id,enabled,timezone,run_count,last_run_at,last_result_ref,last_viewed_at,observed_at}`。
- 拟新增 `GuardState={decision_ref,provider,job_id,mode,suppress_until,remind_at_count,version,previous_state}`。
- 拟定计数口径：同一 provider run_id 首次终结计一次，成功/失败均计；重放不重复，未知来源计数保持 unknown。
- 拟定边界：snooze 从宿主 decision_at 起满 30×24 小时到期；显示使用 provider 时区，比较使用带时区时间。
- 拟定 keep 边界：保存当前 run_count+20；达到该计数时重新提示，不能等第21次，也不按页面刷新增加。
- 拟新增 `set_guard` / `undo_guard` / `mark_result_viewed` 为持久服务操作；真实提示消费者必须读取这些值。
- 撤销带 expected_version 与旧 decision_ref，只更正仍由该决定控制的配置；其他会话新修改返回冲突。
- 用量含 counter_scope、billing_mode、currency、observed_at；不从 token 数推算未提供价格，不合并不同口径余额。

## 6. 三段依赖，分别判断

| 条件 | 具体输入与解除方式 |
|---|---|
| `start_requires` | provider/job_id、计数与时间口径 fixture、可控时钟；可与 U07/U11 并行。 |
| `integration_requires` | 真实 jobs/timer 适配、Core guard 存储、实际提示消费者、I0 注册；quota.js 接现有 monitor/ledger。 |
| `acceptance_requires` | 隔离 job/timer 可读写，重启后策略仍生效；来源身份与 U07、必要审批语义与 U11 组合。 |

## 7. 五个可执行步骤

### 1. 冻结来源、计数与时间边界

- [ ] 把上述拟定 provider/run_id、30天/20次和撤销口径写入本线契约并交给消费者 owner。
- [ ] Hermes job 与 systemd timer 分别保留来源 ID 和能力，不能将 B 站 timer 填成 Hermes job。

### 2. 接例程真实启停和结果读口

- [ ] 在本线 adapter 调现有 jobs API 或宿主 timer 入口，操作后重新读取 enabled 状态。
- [ ] 聚合运行与 last_viewed_at；只在实际查看结果成功后记录查看时间。

### 3. 补 guard 持久化与消费

- [ ] 在同线后端实现 set/undo 事务和真实提示消费者，保留版本、request_key 及决定前状态。
- [ ] 消费者以宿主时钟/终结 run 事件检查边界；重复事件和服务重启不改变累计口径。

### 4. 接 UI 与额度投影

- [ ] 保留原 routinesHTML、guard 文案和撤销入口，成功文案来自回执与后续读回。
- [ ] quota.js 消费现有 monitor/usage，显示 stale/unknown、重置时间及实际覆盖，不增加额度修改按钮。

### 5. 验证边界、恢复与来源差异

- [ ] 用固定时钟测30天前/到期，用去重run事件测第19/20次；再验证真实 provider 开关与重启。
- [ ] 提交 scoped 证据与实际来源绑定状态，未接通的 timer live 仅影响相关节点。

## 8. 必要用户行为验证

| 场景 | 应观察结果 |
|---|---|
| 启停与重载 | 暂停/恢复真实测试 job，回读 provider 状态一致，刷新不回到内存初值。 |
| 30天边界 | 到期前不提示，到期时可重新提示；服务重启保留同一 suppress_until。 |
| 20次边界 | 第19次不提示，第20次重新提示；重复终结事件不多计。 |
| 撤销与并发 | 原本暂停的 job 不被误恢复；其他会话已改配置时旧版本撤销报冲突。 |
| 计数与查看 | 实际 run 产生记录，查看结果更新 last_viewed_at；刷新和失败读取不伪造执行。 |
| 额度与 timer | unknown/stale 与 lower_bound 如实显示；B 站 timer 来源不显示为 Hermes job。 |

## 9. 执行命令与证据口径

- 拟新增 `tests/features/routines_guard/test_contract.py`：通过真实本线 adapter/服务入口证明上表持久化、转换与必要负例。
- 拟新增 `tests/features/routines_guard/journey.spec.mjs`：驱动实际原型 action/renderer；只验证上表需要浏览器证明的用户路径。
- 后续拟执行 `python -m unittest discover -s tests/features/routines_guard -p 'test_*.py'`；使用真实临时状态/服务和冻结 fixture。
- 后续拟执行 `npx playwright test tests/features/routines_guard/journey.spec.mjs`；依赖 I0 已接好的应用、Playwright 入口与隔离测试数据。
- 上述测试文件/命令尚未创建或运行；若 I0 既有测试入口名称不同，采用其真实入口并在回执记录确切命令，不新建第二套框架。
- fixture、真实隔离宿主、外部 live 分别标明。截图、日志文案、源码字符串匹配不能替代动作后的权威回读。
- 证据保留 candidate commit、Core/Hermes 来源、环境、观测时间、命令、实际结果和必要对象引用；私密数据不进 Git。

## 10. 交付收口与当前具体条件

- 功能实现后提交有意义的本线变更组；需要后端差量时关联同线 companion PR，26 是工作线数量而非最终 PR 数上限。
- 回执沿用 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact；必需但未执行的验收不能报 PASS。
- 一次范围复核集中处理真实问题；修复只重验受影响差量，无新增证据不反复全仓审查。
- 本线承诺接通、必要验证有结果且已证实的相关阻塞解决即交付；不以扩展平台或新增治理工作推迟收口。
- 代码回退用本线有意义提交的 revert；持久数据保留兼容，外部已发生效果只按真实取消/补偿处理。
- 具体接线说明：设计未细化“30天”与“20次”的边界，本文已给出拟定可执行口径；需随本线契约冻结传给消费者，不能在实现或验收时各自解释。
- 本轮只核对指导、任务卡、固定源和所有权；未启动产品、未写业务状态、未执行功能验收，也未证明任何 live 宿主已就绪。
- 现有信息足够完成并部署施工指导；未实测的服务可达性和共享接线在 task.json 按真实依赖登记，不凭假设把整线标 BLOCKED。
