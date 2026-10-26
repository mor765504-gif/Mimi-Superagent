# U02 · 自建群与成员管理施工指导

> 状态：指导已准备；功能代码尚未实现/未验收。本文件与 Draft PR 只交付施工依据。

- 功能 ID：`groups`；分支：`feat/ui26-u02-groups`；PR 目标：`main`，保持 Draft。
- 本线目录：`docs/worklines/U02/`；机读任务见 [task.json](task.json)。
- 范围：完成审阅版全部承诺行为；同线必要后端差量关联 `assisthub` companion PR。

## 1. 开工前必读

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工边界、共享写入、差量验证与停止条件。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：前端窄拆分、既有后端和状态归属。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：用户行为、证据分层和组合验收。
- [source-lock.json](../../../source-lock.json)：固定 UI、Core、Hermes 和分支候选来源；由 I0 更新。
- 本文引用的源码只读检查相关符号、直接调用者和既有测试；无需重新全仓调查。

## 2. 目标与完整承诺行为

保留现有建群、群名、成员增删、删群与独立聊天；新增 group_id 到原生 session_id、member seat_id 的最小持久映射与发言路由。

- 保留建群、群名编辑、成员增删、删群、群内独立历史，以及从群/岗位入口切换聊天。
- group_id 与原生 session_id、member seat_id 建立最小持久映射；重载后名称、成员和历史一致。
- 成员变更生效后，下一次发言必须按最新成员权限判定；已移除成员不可继续获得新的定向轮次。
- 原生侧聊新建、更名、删除、fork 与标签映射全部接通；fork 指向明确原生会话/分叉位置。
- 删除群或侧聊只影响选择的资源及其映射；主聊、其他群和原会话保留。
- 直接复用归属：侧聊创建、分叉与删除（原生session创建/更名/删除/fork及侧聊标签映射）

## 3. 固定源码与精确入口

下表是已审设计及缓存源码的固定引用；代码存在、候选 PR 存在、宿主已部署和验收通过分别记录。

| 来源文件（固定 SHA） | 符号与复用范围 | 来源限制 |
|---|---|---|
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `crew / renderList / renderPanel / go / create-group / drop-group / manage-members / member`；保留现有布局、样式、丸子与交互入口；样例对象不是领域状态权威。 | UI 固定源 |
| [deploy/hermes/plugins/wecom_chat_guard/__init__.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/plugins/wecom_chat_guard/__init__.py) | `pre_tool_call`；可信 dm/group 会话上下文与 public_tools 群权限守卫 | main；群权限保护已实现；不提供 UI 自建群成员 CRUD。 |
| [deploy/hermes/wecom-office/README.md](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/wecom-office/README.md) | `office profile isolation`；企微 office profile 的会话、记忆与工具隔离约定 | main |
| [gateway/platforms/api_server.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server.py#L2884) | `_handle_create_session / _handle_patch_session / _handle_delete_session / _handle_fork_session`；POST /api/sessions；PATCH/DELETE /api/sessions/{session_id}；POST /api/sessions/{session_id}/fork | 上游固定版本 |

## 4. 写集与唯一所有者

| 允许本线写入 | 用途 |
|---|---|
| `web/features/groups/` | 本线专属适配/动作/行为验证 |
| `server/features/groups/` | 本线专属适配/动作/行为验证 |
| `tests/features/groups/` | 本线专属适配/动作/行为验证 |
| `web/shared/chat/sides.js` | 仅 U02 维护 sides.js 的原生侧聊 CRUD/fork 与 UI 标签映射。 |


- I0 独占 `index.html`、`web/shell/**`、`web/styles/**`、`web/shared/http.js`、`server/app.py`、`server/auth/**`、`server/shared/transport.py`、`contracts/common/**`、根依赖与 CI；本线提交挂载需求，由 I0 集成。
- C0 独占 `control/ui26` 的运行账本与公共控制文档；本线回报证据，不手改第二份总状态。
- U01 拥有 session/stream/send.js；U15 拥有 seat 契约。U02 消费它们，不复制 SSE、消息持久层或正式岗位 registry。
- `server/features/` 仅转发、绑定身份、转换字段和投影回执；Core/Hermes 继续拥有领域状态，不在 lab 另建领域数据库。
- 同线 companion PR 落点：`core/assisthub_core/groups.py（拟新增）`。拟新增/接点不是现有文件事实；共享注册、迁移编号由 I0 单一写入。

## 5. 消费与产出契约

下列契约在本线既有 feature 路径或本指导中固定；公共契约缺口提交其 owner，不主动新增公共 contracts 目录。既有字段按原名引用，新增投影不得冒充当前已有 HTTP 路由。

| 方向 | 最小契约 | owner / 消费者 |
|---|---|---|
| 消费 | U01 的原生会话身份、会话 CRUD 调用能力、发送回执和标准消息事件。 | U01 |
| 消费 | 正式 `seat_id`、可用性和允许参与范围；同名岗位不能合并。 | U15 |
| 产出 | 可信 owner 下 `group_id -> session_id`、群名、成员 seat_id 集合与版本。 | Core 新增最小群聚合；本线 UI |
| 产出 | 建群/改名/改成员/删除的 request_key、expected_version 和权威回读；具体命名施工冻结。 | 本线 companion PR |
| 产出 | 群发言请求绑定 group/session、目标 seat 与当前成员版本；派发时再验证成员资格。 | U01 派发接点 |
| 产出 | 侧聊标签稳定映射原生 session，fork 记录原 session/分叉依据，删除回执只指向当前选择。 | 聊天壳、U01 |

## 6. 必须消除的设计歧义

- wecom_chat_guard 的可信 dm/group 守卫保护工具调用，不提供 UI 自建群 CRUD；不能把该文件存在当成员持久化已完成。
- 群只持久化新增群/成员关系，消息历史仍在 Hermes；lab 不维护第二套群消息数据库。
- U01/U02/U15 在最终群发言组合验收相遇；先冻结成员/派发契约即可并行，不形成三线启动环。
- 群成员移除的承诺针对移除后的新发言路由；正在执行的 run 停止沿用 U11 的真实 stop 语义，不伪造已经停止。

## 7. 可执行施工步骤

### 步骤 1：定义群与侧聊映射

以稳定 group/session/seat ID 确定群读取、变更、删除回执和版本冲突结果；列明侧聊标签与原生 fork 的映射。用 fixture 驱动原有面板和列表。
产出检查：CRUD 和路由双方使用同一契约，样例 GROUPS/THREADS 明确仅用于 fixture。

### 步骤 2：补最小群持久化

在 assisthub 同线 companion PR 建群聚合与成员持久命令，使用现有 owner 绑定、去重和版本冲突惯例；共享迁移/注册交 I0。
产出检查：建群、成员变更和删除可权威回读，重载不依赖浏览器数组。

### 步骤 3：接完整群管理交互

在 feature/actions/adapter 接 create-group、manage-members、member、drop-group，保留群名和成员管理布局；提交失败回读当前版本并保留用户可修正输入。
产出检查：所有原承诺按钮产生真实动作及可解释回执，没有只读替代。

### 步骤 4：接原生侧聊与群发送

sides.js 接创建/改名/删除/fork；调用 U01 的发送桥并把 group_id/成员版本送到可信派发层，服务端验证最新成员资格。
产出检查：新侧聊/分叉历史可恢复，移除成员不能获得新的定向发言。

### 步骤 5：验证隔离与交付组合

验证刷新、冲突、重复提交、群/侧聊删除隔离，再与 U01/U15 跑一次群内真实发言；给 I0 提交本线注册与组合场景。
产出检查：群/侧聊原生 ID、持久状态和消息路由证据可连接到同一候选。

## 8. 必要用户行为验证

所有 fixture 均经过本线实际 renderer / adapter / action 入口；不能测试复制的业务逻辑或用源码字符串匹配代替行为。

| 层级 | 用户动作 / 边界 | 必须观察的结果 |
|---|---|---|
| fixture | 建群、更名、增删成员后再次打开管理面板。 | 展示使用回执中的群名/成员/版本，失败不伪装保存。 |
| fixture | 两个客户端同时改成员；重放同一请求。 | 冲突返回当前版本；重复提交不重复创建群或追加成员。 |
| fixture | 发送中切换群或侧聊；另一个会话返回迟到消息。 | U01 事件仍归原会话，不串历史。 |
| 真实应用测试环境 | 创建群、修改成员、刷新。 | Core 持久群关系与 Hermes 会话/历史一致。 |
| 真实应用测试环境 | 移除一名成员后继续对该成员发言。 | 最新成员守卫拒绝新派发；其他成员仍可参与。 |
| 真实应用测试环境 | 新建、更名、fork、删除侧聊，再删一个群。 | 选择的资源准确变化，主聊/原会话/其他群不受删除影响。 |
| 外部 live | 授权测试岗位宿主参与群回合。 | 实际参与者符合最新成员集合；外部渠道未测试不声称其已接通。 |

施工后应提供以下本线命令；当前脚手架/测试文件尚未建立，下面是待建立的调用形态，未执行：

```sh
python -m unittest discover -s tests/features/groups -p 'test_*.py'
npx playwright test tests/features/groups
```

若 I0 已选定其他现有 runner，登记等价且实际可运行的命令、工作目录与环境变量名称；不为本文另造测试框架。外部 live 单列必要授权与服务条件，不在日志保存凭据。

## 9. 真依赖与并行边界

| 条件 | 本线实际要求 |
|---|---|
| `start_requires` | group/session/member 契约、CRUD/fork fixture 和独占写集固定即可，先不依赖 U01/U15 页面完成。 |
| `integration_requires` | 同线 Core 群持久层、U01 原生会话/发送、U15 正式 seat 提供者、U07 可信 dm/group 绑定可用。 |
| `acceptance_requires` | 隔离 Core/Hermes 测试资源和可派发成员；群内权限、刷新及删除隔离获得真实应用证据。 |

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
