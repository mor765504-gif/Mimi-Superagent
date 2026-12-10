# U20 · 交付动作与权威回读施工计划

> 状态：本文件是实质施工指导；本次 Draft PR 尚未实现功能、尚未功能验收。PR base 为 main。
> 执行者：按本计划逐步实施，遵循 docs/CONTROL.md 当前 headless vNext 施工通道；既有授权范围内自主完成。

**Goal：** 把交付按钮接到具体目标的真实执行与版本回读，并接通产物、运行结果及 GitHub 证据查看。
**Architecture：** 复用 Integration finalizer 和 EffectPort，lab 负责目标选择与状态投影。产物读取沿既有 output_refs/MaterialRef，交付权威仍在实际目标与工程控制层。
**Tech Stack：** 保留原生 HTML/CSS/JavaScript 与 mimi-ui；复用 Python Core/Hermes/工程控制，必要浏览器行为沿 Playwright。
**Spec：** 已审 UI26 总体设计、`docs/CONTROL.md` 与同目录 [task.json](task.json)；本线分支 `feat/ui26-u20-workshop_deliver`。

## 1. 共用施工约束

- 先读 [CONSTRUCTION](../../CONSTRUCTION.md)、[ARCHITECTURE](../../ARCHITECTURE.md)、[ACCEPTANCE](../../ACCEPTANCE.md) 和 [source-lock.json](../../../source-lock.json)。
- 固定源只读复用；路径、命令、方法凡标“拟新增/拟定”均属后续施工，不代表当前已存在或部署。
- 保留既有布局、样式、丸子和全部本线交互；正常路径完成真实接线，拒绝、失败、unknown/stale 如实展示。
- 沿用既有服务和权限；lab 只做浏览器适配与投影，不另建业务状态权威，不用静态示例或本地成功替代功能。
- 各线只写自身范围；共享变更交唯一 owner。fixture 允许同期开工，真实验收条件仅阻塞对应节点。
- 验证限本线及直接受影响路径并保留既有必需 CI；不新增测试数量、覆盖率、全仓审计或逐线用户批准门槛。

## 2. 完整用户行为与完成边界

- 保留 task=deliver、交付阶段、运行结果、产物查看和 GitHub 状态展示。
- 明确 target/action/expected_version 与权限后执行；“已验收”不能自动变成“已发布”。
- 动作实际完成且权威 readback 与目标版本一致，才展示交付成功和可定位 result_refs。
- 受理、执行中、失败、UNKNOWN、stale 分开显示；缺回读仍可查询，不伪装成功。
- UNKNOWN 或断连恢复只能 reconcile 同一 op_id；重复点击不换 ID 重做可能已有的外部效果。
- 读取真实 output_refs、验收证据、PR/分支/CI 状态及可授权产物；替换 ARTS 内存字符串。
- “刷新 GitHub”仅重采状态；查看产物、刷新状态与实际合并/发布分别绑定现有动作。

## 3. 固定来源与符号

| 来源 | 固定 SHA 源文件 | 读取符号与实际用途 |
|---|---|---|
| UI | [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `TASKS / RUNS / ARTS / taskHTML / chainHTML / task=deliver` |
| Core | [engineering/parallel_control/integration.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/integration.py) | `Integration.bind_finalizer / finalize_candidate；目标 CAS 与候选回读` |
| Core | [engineering/parallel_control/effects.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/effects.py) | `EffectPort.prepare / execute / reconcile；UNKNOWN 保留 claims` |
| Core | [engineering/parallel_control/cli.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/cli.py) | `controlled-run --descriptor <approved-basename>；既有命令` |
| Core | [engineering/parallel_control/contracts.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/contracts.py) | `EvidenceRecord / Operation；output_refs 与目标版本` |
| Monitor | [tools/github-branch-monitor/github_branch_monitor.py](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/tools/github-branch-monitor/github_branch_monitor.py) | `Monitor.status / refresh / build_view / GBMHandler` |

## 4. 允许写集与共享唯一所有者

- `web/features/workshop_deliver/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `server/features/workshop_deliver/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `tests/features/workshop_deliver/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- 本线指导与契约差量仅维护 `docs/worklines/U20/`；C0 的 control/ui26 运行账本不能由本线手改。
- `web/shared/workshop/artifacts.js` 由 U20 独占，负责跨任务的授权产物与结果投影。
- 拟新增 `server/features/workshop_deliver/contracts.py`（拟新增，位于已批准写集内） 及后端 `engineering/parallel_control/ui_delivery.py`、专属测试；仅在具体 finalizer 接点缺失时补。
- `server/shared/workshop_control.py` 归 U17；根服务注册、共享 EffectPort/Integration 接线归 I0。
- 云端 storyboard 源 `fc079e2dbefb78e7f093638be7495c8fc40979f2` 及 asset-hub PR372 源 `8cae9c9516c5d9bd8c81646be10bd8bb6cdbf1b2` 均非 main 已合入能力；只按 source-lock 中实际来源读取。

## 5. 消费与产出契约

- 消费：U19 当前候选及 evidence_refs、U17 可信宿主上下文、既有 finalizer/Operation/EffectReceipt。
- 拟新增请求 `DeliveryRequest={request_key,task_id,run_id,target_ref,action_ref,expected_target_version}`；动作参数来自宿主命名绑定。
- 拟新增输出 `DeliveryView={op_id,state,target_ref,expected_version,observed_version,result_refs,reason,observed_at}`。
- 首个明确测试交付类型为“隔离 Git 仓库目标引用的候选更新”；按旧 SHA→combined SHA 原子比较更新并读回。
- 此测试类型不自动授权生产发布；实际 UI 所选交付类型由宿主现有授权绑定，不能用沙箱结果冒充该目标。
- 拟新增 `deliver_candidate(request)` / `read_delivery(op_id)` 为 lab 操作名；真实效果沿既有 finalizer，不向浏览器暴露 shell。
- 产物视图至少保留 ref、来源任务/attempt、candidate、媒体类型、可访问状态及来源时间；U09 MaterialRef 优先复用。
- GitHub 状态的仓库、分支、PR、CI 和采集时间如实透传；刷新结果 202/429/409 不等于交付结果。
- 对 UNKNOWN 仅 reconcile；成功必须同时满足 EffectReceipt 和目标 readback，跨版本成功文案不得复用。

## 6. 三段依赖，分别判断

| 条件 | 具体输入与解除方式 |
|---|---|
| `start_requires` | 明确隔离 Git 目标、target/action/version 与 receipt fixture；不等待 U19 前端页面通过。 |
| `integration_requires` | U17 控制适配、I0 命名 finalizer/授权注册、U19 candidate/evidence 输出；产物读取对接 U09。 |
| `acceptance_requires` | 隔离目标真实 CAS 执行和 readback、授权产物存储；组合 U19→U20，外部 live 仅验证已授权目标。 |

## 7. 五个可执行步骤

### 1. 固定一个完整交付目标

- [ ] 在本线 feature 内契约及 adapter 中明确隔离 Git 目标的 target_ref、expected_version、action_ref 与回读规则。
- [ ] 给 I0 提交 finalizer 绑定输入，沿现有宿主权限和命名动作；不设计通用发布平台。

### 2. 接 finalizer 与恢复查询

- [ ] 经 U17 调用既有 prepare/execute/finalize 流程，保存 request_key→op_id 关联。
- [ ] UNKNOWN、进程仍运行、丢回执均走同一 op_id 的 reconcile；不要盲目重发。

### 3. 接产物与证据展示

- [ ] 在独占 artifacts.js 聚合真实 output_refs、运行结果及 GitHub 只读投影。
- [ ] 授权读取或签名预览沿现有入口；失效、缺权限、缺产物准确显示并保留原引用。

### 4. 替换交付模拟状态

- [ ] 将 task=deliver 绑定上述 adapter；显示执行、拒绝、UNKNOWN、stale、成功及实际版本。
- [ ] 只有 readback 与 candidate 一致才推进交付阶段，阶段变化由权威回读驱动。

### 5. 验证目标、版本与恢复

- [ ] 在隔离 Git 目标做真实成功、版本冲突、缺回读和重复查询路径；验证一个授权产物及 GitHub 刷新。
- [ ] 交付行为证据交 I0；涉及外部效果的回退记录真实补偿能力，不能用 Git revert 声称外部已撤销。

## 8. 必要用户行为验证

| 场景 | 应观察结果 |
|---|---|
| 成功交付 | 已验收候选提交动作，目标引用读回 combined SHA；仅此时显示成功与 result_refs。 |
| 版本竞争 | 提交前目标已变化，CAS 拒绝或 stale；不覆盖新版本、不沿用旧验收。 |
| 执行结果未知 | 丢失回读保持 UNKNOWN，刷新查询同一 op_id；补回读后转实际终态。 |
| 重复点击/重启 | 原操作只执行一次；已受理或未知操作恢复查询，不创建第二次外部动作。 |
| 产物与 GitHub | 真实授权产物可打开；拒绝/失效准确，GitHub 刷新不会合并或发布。 |
| 验收与交付分离 | 只有 ACCEPTED 且尚无效果回读时，界面仍显示待交付。 |

## 9. 执行命令与证据口径

- 拟新增 `tests/features/workshop_deliver/test_contract.py`：通过真实本线 adapter/服务入口证明上表持久化、转换与必要负例。
- 拟新增 `tests/features/workshop_deliver/journey.spec.mjs`：驱动实际原型 action/renderer；只验证上表需要浏览器证明的用户路径。
- 后续拟执行 `python -m unittest discover -s tests/features/workshop_deliver -p 'test_*.py'`；使用真实临时状态/服务和冻结 fixture。
- 后续拟执行 `npx playwright test tests/features/workshop_deliver/journey.spec.mjs`；依赖 I0 已接好的应用、Playwright 入口与隔离测试数据。
- 上述测试文件/命令尚未创建或运行；若 I0 既有测试入口名称不同，采用其真实入口并在回执记录确切命令，不新建第二套框架。
- fixture、真实隔离宿主、外部 live 分别标明。截图、日志文案、源码字符串匹配不能替代动作后的权威回读。
- 证据保留 candidate commit、Core/Hermes 来源、环境、观测时间、命令、实际结果和必要对象引用；私密数据不进 Git。

## 10. 交付收口与当前具体条件

- 功能实现后提交有意义的本线变更组；需要后端差量时关联同线 companion PR，26 是工作线数量而非最终 PR 数上限。
- 回执沿用 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact；必需但未执行的验收不能报 PASS。
- 一次范围复核集中处理真实问题；修复只重验受影响差量，无新增证据不反复全仓审查。
- 本线承诺接通、必要验证有结果且已证实的相关阻塞解决即交付；不以扩展平台或新增治理工作推迟收口。
- 代码回退用本线有意义提交的 revert；持久数据保留兼容，外部已发生效果只按真实取消/补偿处理。
- 具体接线说明：具体生产交付目标尚未由本指导证明绑定；以隔离 Git CAS 目标完成可执行验证，实际目标 live 证据单列，不能混称生产已交付。
- 本轮只核对指导、任务卡、固定源和所有权；未启动产品、未写业务状态、未执行功能验收，也未证明任何 live 宿主已就绪。
- 现有信息足够完成并部署施工指导；未实测的服务可达性和共享接线在 task.json 按真实依赖登记，不凭假设把整线标 BLOCKED。
