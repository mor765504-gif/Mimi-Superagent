# U24 · Feed 已读与有用评价施工计划

> 状态：本文件是实质施工指导；本次 Draft PR 尚未实现功能、尚未功能验收。PR base 为 main。
> 执行者：按本计划逐步实施，遵循 docs/CONTROL.md 当前 headless vNext 施工通道；既有授权范围内自主完成。

**Goal：** 为 Feed 接通持久已读、有用/没用/取消评价和不吞新内容的全部已读。
**Architecture：** 本站 Feed 状态放 Core feed_state.py，以可信 owner/content_id 为权威键。U06 提供内容身份与详情，lab 接操作；U08 的来源收藏/关注消费者保持独立责任。
**Tech Stack：** 保留原生 HTML/CSS/JavaScript 与 mimi-ui；复用 Python Core/Hermes/工程控制，必要浏览器行为沿 Playwright。
**Spec：** 已审 UI26 总体设计、`docs/CONTROL.md` 与同目录 [task.json](task.json)；本线分支 `feat/ui26-u24-mimi_feed_state`。

## 1. 共用施工约束

- 先读 [CONSTRUCTION](../../CONSTRUCTION.md)、[ARCHITECTURE](../../ARCHITECTURE.md)、[ACCEPTANCE](../../ACCEPTANCE.md) 和 [source-lock.json](../../../source-lock.json)。
- 固定源只读复用；路径、命令、方法凡标“拟新增/拟定”均属后续施工，不代表当前已存在或部署。
- 保留既有布局、样式、丸子和全部本线交互；正常路径完成真实接线，拒绝、失败、unknown/stale 如实展示。
- 沿用既有服务和权限；lab 只做浏览器适配与投影，不另建业务状态权威，不用静态示例或本地成功替代功能。
- 各线只写自身范围；共享变更交唯一 owner。fixture 允许同期开工，真实验收条件仅阻塞对应节点。
- 验证限本线及直接受影响路径并保留既有必需 CI；不新增测试数量、覆盖率、全仓审计或逐线用户批准门槛。

## 2. 完整用户行为与完成边界

- 保留开详情自动已读、单项已读、全部已读、有用/没用和同值再次点击取消评价。
- 只有详情打开成功并且状态写入有成功回执，未读数才按真实状态减少；失败保持可重试。
- 全部已读固定点击时的明确 content_id 集合；提交后新到的内容继续未读。
- 评价采用 up/down/null，切换与取消经 Core 回读，刷新和另一会话显示同一用户状态。
- content_id 来自 U06 稳定来源映射；重复同步不产生新身份，不以标题、数组下标或展示顺序标识。
- 本站评价与 Gmail 已读、第三方点赞/收藏、任务反馈分开；U08 自动习惯按其真实消费者处理。
- 保留失败、unknown 和版本冲突的反馈，不用隐藏按钮或本地 FEED 覆盖掩盖缺口。

## 3. 固定来源与符号

| 来源 | 固定 SHA 源文件 | 读取符号与实际用途 |
|---|---|---|
| UI | [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `FEED / mimiPanel / mark-read / rate；现状为本地状态` |
| Core | [core/assisthub_core/tasks.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tasks.py) | `record_task / _load_for_change；请求去重/版本回执惯例` |
| Core | [core/assisthub_core/service_host.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/service_host.py) | `CoreServiceHost / environment_scopes；可信身份绑定` |
| Core | [core/assisthub_core/store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/store.py) | `MIGRATIONS；当前迁移入口` |
| Core | [core/assisthub_core/contracts.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/contracts.py) | `SCHEMA_VERSION；I0 统一接线` |
| 排除误配 | [adapters/google_workspace_mcp/mcp_server.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/google_workspace_mcp/mcp_server.py) | `gmail_modify / gmail_bulk_modify 是 Gmail UNREAD，不是 Feed 状态` |
| 排除误配 | [db/migrations/011_personal_feedback.sql](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/db/migrations/011_personal_feedback.sql) | `feedback_events 只针对 task/assignment；只读排除证据，不是新增迁移位置` |

## 4. 允许写集与共享唯一所有者

- `web/features/mimi_feed_state/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `server/features/mimi_feed_state/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `tests/features/mimi_feed_state/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- 本线指导与契约差量仅维护 `docs/worklines/U24/`；C0 的 control/ui26 运行账本不能由本线手改。
- 拟新增 `server/features/mimi_feed_state/contracts.py`（拟新增，位于已批准写集内），唯一维护本站内容状态操作字段。
- 必须同线 companion PR：`core/assisthub_core/feed_state.py` 与 `core/tests/test_ui26_feed_state.py`（拟新增）。
- 最终迁移 `core/assisthub_core/schema_v<N>.sql` 由 I0 集成分配 N；本线先交 pending SQL 和断言。
- `store.py:MIGRATIONS`、`contracts.py:SCHEMA_VERSION`、公共 service/tool 注册由 I0 写；不写旧 `db/migrations/`，不预占20/21/22。
- U06 内容源/详情、U08 习惯消费者分别由原 owner 写；本线不能共同修改来源实现或自动收藏动作。

## 5. 消费与产出契约

- 消费：U06 稳定 content_id、详情打开结果和内容集合；U07 可信 owner/profile。
- 拟新增 `FeedState={content_id,read_at,rating:up|down|null,version,updated_at}`，主键含可信 owner。
- 拟新增 `get_feed_states(content_ids)`、`mark_feed_read(content_ids,request_key,expected_versions)`、`set_feed_rating(content_id,rating,request_key,expected_version)`。
- 全部已读传点击时的完整 ID 集合与相应版本；不使用“所有当前或未来条目”条件，也不以服务器收到请求时重新查询范围。
- 批量写在一个事务检查权限/版本；若任一版本冲突则不部分伪成功，回读冲突项后重新提交明确集合。
- 写回执拟为 `{applied,reason,states,request_key}`；首次无状态的内容视未读/null，并由服务确定初始版本。
- 同值再次点击由 UI 计算为显式 null；后端接受目标值，不执行不幂等的 toggle。
- 向 U03/U06 输出按实际内容集合统计的 unread_count；无此集合时不宣称全来源精确计数。
- 评价变更若供 U08 消费，传 content_id、rating、version/事件引用并由 U08 去重；本站保存不等于第三方动作完成。

## 6. 三段依赖，分别判断

| 条件 | 具体输入与解除方式 |
|---|---|
| `start_requires` | U06 content_id 契约与固定内容 fixture；不等真实抓取或来源页面验收。 |
| `integration_requires` | 同线 Core companion PR、I0 迁移/注册、U06 真实身份、U07 owner；可选习惯交点对接 U08。 |
| `acceptance_requires` | 真实内容 ID 联调、Core 写回与重载/并发回读；U03 未读摘要使用同一集合口径。 |

## 7. 五个可执行步骤

### 1. 冻结状态和批量边界

- [ ] 定义 owner/content_id 键、read_at、rating、version、批量明确集合及冲突语义。
- [ ] 以 U06 fixture 验证同步前后同内容 ID 一致，交 I0 本线 pending schema。

### 2. 实现 Core 状态服务

- [ ] 在 feed_state.py 实现批量读取、明确集合已读和显式评价写入，沿 Core 单 writer。
- [ ] 真实临时库验证 request_key 去重、事务冲突、owner 隔离及恢复读取。

### 3. 接详情与全部已读

- [ ] 将 U06 详情成功事件接到本线 read 动作；全部已读在点击瞬间捕获 content_ids。
- [ ] 收到服务回执才更新未读投影；请求途中到来的内容不加入原集合。

### 4. 接评价、取消及消费者

- [ ] 保留 rate 的 up/down/null 交互，写入后回读当前版本并恢复菜单状态。
- [ ] 给 U08 发送已约定的真实变更引用，界面分清本站评价与来源收藏/关注结果。

### 5. 验证并发内容和持久显示

- [ ] 从真实 adapter/action 入口验证下表，串联一次 U06 详情与 U03 未读摘要。
- [ ] 记录 lab/Core PR、迁移分配、回读证据和仅受真实来源条件影响的 live 项。

## 8. 必要用户行为验证

| 场景 | 应观察结果 |
|---|---|
| 详情成功/失败 | 详情成功且已读回执成功后未读减少；打开失败或写失败不误扣。 |
| 全部已读快照 | 点击集合 A/B 后插入 C，写完 A/B 已读，C 仍未读。 |
| 评价与取消 | up→down→null、同值再点取消，刷新和另一会话均一致。 |
| 重复/冲突 | 重试同 request_key 无重复写；批量冲突按契约回读，不能部分成功却报全成。 |
| 身份与隔离 | U06 重复同步保持 ID；另一 owner 不能改状态，Gmail/第三方状态未被冒充。 |
| 迁移与重启 | Core 重启后 read_at/rating/version 保留，U03/U06 用同一状态计未读。 |

## 9. 执行命令与证据口径

- 拟新增 `tests/features/mimi_feed_state/test_contract.py`：通过真实本线 adapter/服务入口证明上表持久化、转换与必要负例。
- 拟新增 `tests/features/mimi_feed_state/journey.spec.mjs`：驱动实际原型 action/renderer；只验证上表需要浏览器证明的用户路径。
- 后续拟执行 `python -m unittest discover -s tests/features/mimi_feed_state -p 'test_*.py'`；使用真实临时状态/服务和冻结 fixture。
- 后续拟执行 `npx playwright test tests/features/mimi_feed_state/journey.spec.mjs`；依赖 I0 已接好的应用、Playwright 入口与隔离测试数据。
- 上述测试文件/命令尚未创建或运行；若 I0 既有测试入口名称不同，采用其真实入口并在回执记录确切命令，不新建第二套框架。
- fixture、真实隔离宿主、外部 live 分别标明。截图、日志文案、源码字符串匹配不能替代动作后的权威回读。
- 证据保留 candidate commit、Core/Hermes 来源、环境、观测时间、命令、实际结果和必要对象引用；私密数据不进 Git。

## 10. 交付收口与当前具体条件

- 功能实现后提交有意义的本线变更组；需要后端差量时关联同线 companion PR，26 是工作线数量而非最终 PR 数上限。
- 回执沿用 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact；必需但未执行的验收不能报 PASS。
- 一次范围复核集中处理真实问题；修复只重验受影响差量，无新增证据不反复全仓审查。
- 本线承诺接通、必要验证有结果且已证实的相关阻塞解决即交付；不以扩展平台或新增治理工作推迟收口。
- 代码回退用本线有意义提交的 revert；持久数据保留兼容，外部已发生效果只按真实取消/补偿处理。
- 具体接线说明：“全部已读”采用点击时明确集合和原子批量写的拟定契约；U06 内容全集边界必须传入。没有可确认全集时仅报告该集合的未读数。
- 本轮只核对指导、任务卡、固定源和所有权；未启动产品、未写业务状态、未执行功能验收，也未证明任何 live 宿主已就绪。
- 现有信息足够完成并部署施工指导；未实测的服务可达性和共享接线在 task.json 按真实依赖登记，不凭假设把整线标 BLOCKED。
