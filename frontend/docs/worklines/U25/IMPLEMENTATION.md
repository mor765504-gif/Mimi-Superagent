# U25 · 聊天消息赞与踩施工计划

> 状态：本文件是实质施工指导；本次 Draft PR 尚未实现功能、尚未功能验收。PR base 为 main。
> 执行者：按本计划逐步实施，遵循 docs/CONTROL.md 当前 headless vNext 施工通道；既有授权范围内自主完成。

**Goal：** 把聊天消息赞、踩、取消接到可信身份下的真实助手消息持久评价。
**Architecture：** 新增 Core chat_feedback.py 保存 owner/session_id/message_id 的轻量状态。lab 使用 U01 原生历史与消息身份装饰菜单，不新建反馈分析或模型训练系统。
**Tech Stack：** 保留原生 HTML/CSS/JavaScript 与 mimi-ui；复用 Python Core/Hermes/工程控制，必要浏览器行为沿 Playwright。
**Spec：** 已审 UI26 总体设计、`docs/CONTROL.md` 与同目录 [task.json](task.json)；本线分支 `feat/ui26-u25-chat_feedback`。

## 1. 共用施工约束

- 先读 [CONSTRUCTION](../../CONSTRUCTION.md)、[ARCHITECTURE](../../ARCHITECTURE.md)、[ACCEPTANCE](../../ACCEPTANCE.md) 和 [source-lock.json](../../../source-lock.json)。
- 固定源只读复用；路径、命令、方法凡标“拟新增/拟定”均属后续施工，不代表当前已存在或部署。
- 保留既有布局、样式、丸子和全部本线交互；正常路径完成真实接线，拒绝、失败、unknown/stale 如实展示。
- 沿用既有服务和权限；lab 只做浏览器适配与投影，不另建业务状态权威，不用静态示例或本地成功替代功能。
- 各线只写自身范围；共享变更交唯一 owner。fixture 允许同期开工，真实验收条件仅阻塞对应节点。
- 验证限本线及直接受影响路径并保留既有必需 CI；不新增测试数量、覆盖率、全仓审计或逐线用户批准门槛。

## 2. 完整用户行为与完成边界

- 保留消息菜单的点赞、点踩、再次点同值取消与当前选中状态。
- 同一真实助手消息 up→down→null 后刷新、切会话再回来和另一会话读取都正确。
- 评价绑定原生 session_id/message_id，不能用渲染序号、内容文本或临时流式块 ID。
- 只有服务确认原消息属于当前可信 owner 且可评价，才允许保存；跨用户或伪造会话被拒绝。
- 流式临时消息在获得 U01 原生稳定身份后可评价；缺身份显示真实状态，不建立猜测映射。
- 重复提交不重复写，版本冲突回读当前评价；未知结果查同一请求。
- 保存文案只说明已记录/已取消；删除“已经学会偏好、下次必定改变”一类无证据承诺。

## 3. 固定来源与符号

| 来源 | 固定 SHA 源文件 | 读取符号与实际用途 |
|---|---|---|
| UI | [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `rated / THREADS / renderThread / case m-rate；本地评价及提示文案` |
| Hermes | [gateway/platforms/api_server.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server.py) | `_prepare_session_chat / _get_existing_session_or_404；原生 session 与消息运行入口` |
| Core | [core/assisthub_core/service_host.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/service_host.py) | `CoreServiceHost / environment_scopes；可信 scope 选择身份` |
| Core | [core/assisthub_core/tasks.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tasks.py) | `record_task / _load_for_change；去重与版本回执惯例` |
| Core | [core/assisthub_core/store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/store.py) | `MIGRATIONS；当前 Core schema_v*.sql 入口` |
| Core | [core/assisthub_core/contracts.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/contracts.py) | `SCHEMA_VERSION；公共版本由 I0 统一更新` |
| 排除误配 | [db/migrations/011_personal_feedback.sql](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/db/migrations/011_personal_feedback.sql) | `feedback_events 是 task/assignment 反馈，不支持消息 up/down` |

## 4. 允许写集与共享唯一所有者

- `web/features/chat_feedback/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `server/features/chat_feedback/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `tests/features/chat_feedback/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- 本线指导与契约差量仅维护 `docs/worklines/U25/`；C0 的 control/ui26 运行账本不能由本线手改。
- 拟新增 `server/features/chat_feedback/contracts.py`（拟新增，位于已批准写集内） 维护本线消息评价字段。
- 必须同线 companion PR：`core/assisthub_core/chat_feedback.py` 与 `core/tests/test_ui26_chat_feedback.py`（拟新增）。
- 迁移为 `core/assisthub_core/schema_v<N>.sql`，N 由 I0 按集成顺序分配；本线先准备 pending SQL。
- `store.py:MIGRATIONS`、`contracts.py:SCHEMA_VERSION`、工具/服务注册归 I0；不写旧 `db/migrations/`，不预占20/21/22。
- U01 独占原生会话/history/消息身份；renderThread 公共挂载交 I0，本线只写消息装饰和 action。

## 5. 消费与产出契约

- 消费：U01 原生 session_id/message_id、assistant 角色、稳定终态与 history；U07 可信 owner/profile。
- 拟新增 `MessageFeedback={session_id,message_id,rating:up|down|null,version,updated_at}`；存储键包含可信 owner。
- 拟新增 `get_chat_feedback(session_id,message_ids)` 与 `set_chat_feedback(session_id,message_id,rating,request_key,expected_version)`。
- Core 宿主注入真实消息归属校验器，验证消息属于该会话/owner 且为助手消息；浏览器声明角色不能替代校验。
- 拟新增回执 `{applied,reason,feedback,request_key}`；业务冲突与网络错误分别呈现，返回当前值供回读。
- 同值再点在 UI 转为显式 null；不向后端发送 toggle，重试保持同一 request_key。
- 新消息还没有原生 ID 时保留 pending 说明；ID 到达后通过 U01 映射恢复动作，不能永久隐藏交互。
- 会话切换后异步回执写回最初 session/message，不能用当前全局 view 把评价套到另一条消息。
- 反馈只保存评价事实；未来模型训练/偏好消费不在本线完成声明内，也不是保存成功的推论。

## 6. 三段依赖，分别判断

| 条件 | 具体输入与解除方式 |
|---|---|
| `start_requires` | 原生助手消息 ID fixture 与最小评价契约；不需要反馈分析系统。 |
| `integration_requires` | 同线 Core companion PR、I0 迁移/注册、U01 身份/history、U07 owner 与真实消息归属验证。 |
| `acceptance_requires` | 真实助手消息和可校验会话归属、持久服务重载；主聊/侧聊切换组合只验受影响路径。 |

## 7. 五个可执行步骤

### 1. 冻结消息评价键与回执

- [ ] 在本线 feature 内契约定义 owner 作用域、原生双 ID、显式 rating、版本和幂等键。
- [ ] 准备两用户/两会话/临时流式消息 fixture，交 I0 pending schema 与归属校验接线需求。

### 2. 实现 Core 轻量持久服务

- [ ] 在 chat_feedback.py 实现读/设评价；通过可信宿主校验原消息后再进入写事务。
- [ ] 测试真实临时库重载、同键重试、跨用户/错误会话拒绝和旧版本冲突。

### 3. 接消息菜单与稳定身份

- [ ] 将 m-rate 接本线 action/adapter，消息装饰消费 U01 原生 ID 和 history。
- [ ] 保留赞踩取消；未获得稳定 ID 时准确说明，稳定后正常可操作。

### 4. 处理回执、切会话与文案

- [ ] 异步请求捕获初始 session/message，成功后局部更新正确消息，不重置其他会话状态。
- [ ] 失败/unknown 显示可查询状态；文案改为已记录评价/已取消评价，不声称训练已发生。

### 5. 验证完整评价循环与权限

- [ ] 运行下表并串联一次真实助手回复→评价→重载→切会话返回。
- [ ] 提交 lab/Core PR、消息归属校验及持久回读证据；不扩展为反馈分析平台。

## 8. 必要用户行为验证

| 场景 | 应观察结果 |
|---|---|
| 完整评价循环 | 同一助手消息 up→down→null；同值再点也取消，刷新均恢复正确。 |
| 跨会话回执 | A 会话提交后切 B，迟到回执只更新 A 原消息，B 不出现评价。 |
| 真实身份 | 临时流式消息不伪造 ID，稳定原生 ID 到达后可评价并与历史对应。 |
| 权限和角色 | 跨 owner、错误 session/message 对、非助手消息都被真实服务拒绝。 |
| 重试/冲突 | 同 request_key 不重复写；旧 expected_version 返回当前值而不覆盖。 |
| 迁移与重启 | Core 重启后同消息评价存在；保存提示只表达评价已记录。 |

## 9. 执行命令与证据口径

- 拟新增 `tests/features/chat_feedback/test_contract.py`：通过真实本线 adapter/服务入口证明上表持久化、转换与必要负例。
- 拟新增 `tests/features/chat_feedback/journey.spec.mjs`：驱动实际原型 action/renderer；只验证上表需要浏览器证明的用户路径。
- 后续拟执行 `python -m unittest discover -s tests/features/chat_feedback -p 'test_*.py'`；使用真实临时状态/服务和冻结 fixture。
- 后续拟执行 `npx playwright test tests/features/chat_feedback/journey.spec.mjs`；依赖 I0 已接好的应用、Playwright 入口与隔离测试数据。
- 上述测试文件/命令尚未创建或运行；若 I0 既有测试入口名称不同，采用其真实入口并在回执记录确切命令，不新建第二套框架。
- fixture、真实隔离宿主、外部 live 分别标明。截图、日志文案、源码字符串匹配不能替代动作后的权威回读。
- 证据保留 candidate commit、Core/Hermes 来源、环境、观测时间、命令、实际结果和必要对象引用；私密数据不进 Git。

## 10. 交付收口与当前具体条件

- 功能实现后提交有意义的本线变更组；需要后端差量时关联同线 companion PR，26 是工作线数量而非最终 PR 数上限。
- 回执沿用 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact；必需但未执行的验收不能报 PASS。
- 一次范围复核集中处理真实问题；修复只重验受影响差量，无新增证据不反复全仓审查。
- 本线承诺接通、必要验证有结果且已证实的相关阻塞解决即交付；不以扩展平台或新增治理工作推迟收口。
- 代码回退用本线有意义提交的 revert；持久数据保留兼容，外部已发生效果只按真实取消/补偿处理。
- 具体接线说明：已核对原型评价与历史 task feedback 不同构。消息归属验证需要 U01/可信 Hermes 读口参与，不能只验证 ID 格式或把浏览器 owner 当授权。
- 本轮只核对指导、任务卡、固定源和所有权；未启动产品、未写业务状态、未执行功能验收，也未证明任何 live 宿主已就绪。
- 现有信息足够完成并部署施工指导；未实测的服务可达性和共享接线在 task.json 按真实依赖登记，不凭假设把整线标 BLOCKED。
