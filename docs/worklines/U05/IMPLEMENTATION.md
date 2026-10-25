# U05 · 记忆列表、记住与删除施工指导

> 状态：指导已准备；功能代码尚未实现/未验收。本文件与 Draft PR 只交付施工依据。

- 功能 ID：`mimi_memory`；分支：`feat/ui26-u05-mimi_memory`；PR 目标：`main`，保持 Draft。
- 本线目录：`docs/worklines/U05/`；机读任务见 [task.json](task.json)。
- 范围：完成审阅版全部承诺行为；同线必要后端差量关联 `assisthub` companion PR。

## 1. 开工前必读

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工边界、共享写入、差量验证与停止条件。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：前端窄拆分、既有后端和状态归属。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：用户行为、证据分层和组合验收。
- [source-lock.json](../../../source-lock.json)：固定 UI、Core、Hermes 和分支候选来源；由 I0 更新。
- 本文引用的源码只读检查相关符号、直接调用者和既有测试；无需重新全仓调查。

## 2. 目标与完整承诺行为

现有记忆列表与记住、删除接 context/snapshot/provider；显示真实 context_id/version，删除走 withdraw/forget 并刷新 scope_revision。

- 保留记忆列表、进入/返回、记住与删除入口，展示真实 context_id、时间、版本及当前可读 scope。
- “让秘秘记一条”通过既有记忆工具/明确记忆动作产生 Core 事实；普通聊天文本或浏览器数组追加不能算记住。
- 保存后刷新仍可见，删除走 withdraw/forget，列表按权威回执移除并刷新 scope_revision。
- 删除后的下一轮会话请求不再注入旧内容，包括另一个已打开会话的下一轮；模型口头说已忘记不能代替证据。
- 版本冲突、不可读 scope、当前权威不可用和未知结果如实呈现；旧缓存不得重新写回已删除事实。
- 直接复用归属：本线没有额外分配的 11 项直接复用包；消费别线能力不改变其 owner。

## 3. 固定源码与精确入口

下表是已审设计及缓存源码的固定引用；代码存在、候选 PR 存在、宿主已部署和验收通过分别记录。

| 来源文件（固定 SHA） | 符号与复用范围 | 来源限制 |
|---|---|---|
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `settingsPanel / renderPanel / send / memory / add-mem / del-mem`；保留现有布局、样式、丸子与交互入口；样例对象不是领域状态权威。 | UI 固定源 |
| [core/assisthub_core/context.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/context.py) | `get_context / get_memory_snapshot / upsert_context / withdraw_context`；真正定义记忆快照、active facts/tombstones 与 scope_revision；持久事实命令 | main |
| [core/assisthub_core/memory_service.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/memory_service.py) | `MemoryService.call / call_bound / bound_port`；可信 selector/owner/scope 分派；调用 context.get_memory_snapshot 并验证权限、revision 与 authority | main |
| [deploy/hermes/plugins/mimi_memory/provider.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/plugins/mimi_memory/provider.py) | `MimiMemoryProvider.handle_tool_call / system_prompt_block`；mimi_memory_recall/remember/forget 工具分派与 prompt 消费；PR368 候选补下一轮刷新 | main |
| [deploy/hermes/plugins/mimi_memory/provider.py](https://github.com/mor765504-gif/assisthub/blob/7d00409af372d72d84f847e8b65a3c150202171c/deploy/hermes/plugins/mimi_memory/provider.py) | `MimiMemoryProvider.handle_tool_call / system_prompt_block`；mimi_memory_recall/remember/forget 工具分派与 prompt 消费；PR368 候选补下一轮刷新 | PR 368；open，未合入 main |
| [core/assisthub_core/context.py](https://github.com/mor765504-gif/assisthub/blob/458faa35c6a2a28f3351794e717675ae30cbc40b/core/assisthub_core/context.py) | `get_context / get_memory_snapshot / upsert_context / withdraw_context`；真正定义记忆快照、active facts/tombstones 与 scope_revision；持久事实命令 | 2026-10-25 缓存：PR361 open；PR368 基于此 head |

## 4. 写集与唯一所有者

| 允许本线写入 | 用途 |
|---|---|
| `web/features/mimi_memory/` | 本线专属适配/动作/行为验证 |
| `server/features/mimi_memory/` | 本线专属适配/动作/行为验证 |
| `tests/features/mimi_memory/` | 本线专属适配/动作/行为验证 |


- I0 独占 `index.html`、`web/shell/**`、`web/styles/**`、`web/shared/http.js`、`server/app.py`、`server/auth/**`、`server/shared/transport.py`、`contracts/common/**`、根依赖与 CI；本线提交挂载需求，由 I0 集成。
- C0 独占 `control/ui26` 的运行账本与公共控制文档；本线回报证据，不手改第二份总状态。
- U01 提供会话/发送身份，U07 提供可信 owner/profile。U05 只在自身目录适配记忆，沿用已有 provider 与 Core 权威，不另造本地记忆库。
- `server/features/` 仅转发、绑定身份、转换字段和投影回执；Core/Hermes 继续拥有领域状态，不在 lab 另建领域数据库。
- 同线 companion PR 落点：`deploy/hermes/plugins/mimi_memory/provider.py`；`core/assisthub_core/context.py`。拟新增/接点不是现有文件事实；共享注册、迁移编号由 I0 单一写入。

## 5. 消费与产出契约

下列契约在本线既有 feature 路径或本指导中固定；公共契约缺口提交其 owner，不主动新增公共 contracts 目录。既有字段按原名引用，新增投影不得冒充当前已有 HTTP 路由。

| 方向 | 最小契约 | owner / 消费者 |
|---|---|---|
| 消费 | 可信 memory selector 及其 read/write 许可；owner/scope 从绑定来源注入，不相信任意浏览器声明。 | U07 + MemoryService |
| 消费 | `context_id/subject_key/version`、facts、无原文 tombstones、`scope_revision`。 | context.get_memory_snapshot |
| 产出 | remember/forget 或对应 Core 命令的 request_key、expected_version/expected_scope_revision；保留现有字段转换。 | 现有 provider / Core |
| 产出 | 回执 applied/reason、当前事实或冲突、revision；提交已发生但读回未知时不能谎称未写入。 | 记忆列表与后续回读 |
| 消费/产出 | provider 每个下一轮读取可读 scopes 的当前 revision，无法确认时清除旧 prompt 缓存。 | PR361 + PR368 对应候选 |
| 产出 | 同一 owner/scope 下保存、删除、刷新与下一轮请求组装证据；删除事实不通过旧会话复活。 | U01 组合场景 / C0 验收 |

## 6. 必须消除的设计歧义

- get_memory_snapshot 的函数定义在 context.py；memory_service.py 是 MemoryService 的可信调用/校验入口，不能据错误符号定位另写快照实现。
- PR361 固定 head 为 458faa35c6a2a28f3351794e717675ae30cbc40b；PR368 为 7d00409af372d72d84f847e8b65a3c150202171c，缓存显示叠加且未合并。复用原修复，不重写。
- forget/withdraw 的 tombstone 不等于从数据库物理清空；当前承诺是不可继续注入和不可被陈旧写回复活，保留既有领域删除语义。
- 列表删除成功与下一轮 prompt 已刷新是两个观察点；跨会话验收必须经过真实 provider/请求组装入口，不能只断言 DOM 消失。

## 7. 可执行施工步骤

### 步骤 1：冻结记忆与宿主绑定

对照 context/MemoryService/provider 确定列表、remember/forget 的 ID、revision、请求键与错误映射；记录实际候选包含的 PR361/368 head。
产出检查：不存在未授权 scope 选择；fixture 与真实调用使用同一契约。

### 步骤 2：接列表和显式记忆动作

保留 settingsPanel 的 memory/add-mem/del-mem 流程；列表读快照，记住调用既有工具或明确的 Core 命令，显示实际回执并重载。
产出检查：记住不是 push 浏览器数组，刷新后的事实来自同一 owner/scope。

### 步骤 3：完成删除和冲突回读

将 splice 替换为 withdraw/forget；携带原事实版本与 scope revision。成功后读取新快照；未知/冲突回读当前权威，不吞异常或重建旧内容。
产出检查：删除后的 UI、tombstone 和 revision 对应；旧请求不覆盖更新。

### 步骤 4：复用下一轮刷新修复

与原修复 owner 接入组合候选，核验 provider 的 system_prompt_block 及真实 Hermes 请求组装是否消费新 revision；只修本线仍存在的接线缺口。
产出检查：会话 A 删除后，会话 B 下一轮不注入 sentinel；无需重造记忆 provider。

### 步骤 5：验证并交付记忆组合

跑隔离持久层、provider 和浏览器必要场景；把两个真实会话的下一轮请求证据、使用 head 和未执行外部模型部分交 C0/I0。
产出检查：证明保存、重载、删除、下一轮均闭合，未以模型回答或截图代替请求证据。

## 8. 必要用户行为验证

所有 fixture 均经过本线实际 renderer / adapter / action 入口；不能测试复制的业务逻辑或用源码字符串匹配代替行为。

| 层级 | 用户动作 / 边界 | 必须观察的结果 |
|---|---|---|
| fixture | 记住、重载、删除，以及空列表/权限拒绝。 | 真实动作入口发正确字段；拒绝不变本地成功。 |
| fixture | 旧 version/revision、重复相同请求、写成功后回读中断。 | 不覆盖新数据；已提交与未知读回区分，后续可恢复。 |
| 真实应用测试环境 | 在隔离 Core/provider 中记一条唯一 sentinel，刷新 UI。 | 同一 scope 快照可读回 context_id/version，列表持久。 |
| 真实应用测试环境 | 删除 sentinel 后立刻重载。 | 当前 facts 无旧内容、tombstone/revision 有据，UI 与快照一致。 |
| 真实应用测试环境 | 会话 A 删除；已打开的会话 B 触发下一轮。 | 经过真实 provider/请求组装检查，完整请求不包含 sentinel；陈旧写回被拒绝。 |
| 真实应用测试环境 | provider 重建或发生当前权威未知。 | 清掉不能确认的旧 prompt，不继续注入缓存；错误可追溯。 |
| 外部 live | 可选：授权模型完成下一轮真实回合。 | 只补充端到端观察；不以模型声称“忘记”替代上述请求证据，未执行明确记录。 |

施工后应提供以下本线命令；当前脚手架/测试文件尚未建立，下面是待建立的调用形态，未执行：

```sh
python -m unittest discover -s tests/features/mimi_memory -p 'test_*.py'
npx playwright test tests/features/mimi_memory
```

若 I0 已选定其他现有 runner，登记等价且实际可运行的命令、工作目录与环境变量名称；不为本文另造测试框架。外部 live 单列必要授权与服务条件，不在日志保存凭据。

## 9. 真依赖与并行边界

| 条件 | 本线实际要求 |
|---|---|
| `start_requires` | context/snapshot/remember/forget 与 revision 契约固定即可；provider 修复未部署不阻塞 UI/fixture 开工。 |
| `integration_requires` | U07 可信 owner/scope，现有 Core/provider 调用入口，实际候选按原 owner 组合 PR361/368。 |
| `acceptance_requires` | 隔离真实 Core/provider/Hermes 请求组装环境；跨会话下一轮使用包含修复的宿主，外部模型 live 仅在相应场景确需时执行。 |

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
