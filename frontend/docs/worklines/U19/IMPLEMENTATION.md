# U19 · 派验收与证据门禁施工计划

> 状态：本文件是实质施工指导；本次 Draft PR 尚未实现功能、尚未功能验收。PR base 为 main。
> 执行者：按本计划逐步实施，遵循 docs/CONTROL.md 当前 headless vNext 施工通道；既有授权范围内自主完成。

**Goal：** 把“派验收”接到当前候选的真实检查、可信证据登记与权威 ACCEPTED 状态。
**Architecture：** 保留任务卡与阶段时间线；lab 调用 U17 的工程控制适配及现有 Integration/Store。独立验收 producer 执行既有检查，浏览器只展示回读。
**Tech Stack：** 保留原生 HTML/CSS/JavaScript 与 mimi-ui；复用 Python Core/Hermes/工程控制，必要浏览器行为沿 Playwright。
**Spec：** 已审 UI26 总体设计、`docs/CONTROL.md` 与同目录 [task.json](task.json)；本线分支 `feat/ui26-u19-workshop_accept`。

## 1. 共用施工约束

- 先读 [CONSTRUCTION](../../CONSTRUCTION.md)、[ARCHITECTURE](../../ARCHITECTURE.md)、[ACCEPTANCE](../../ACCEPTANCE.md) 和 [source-lock.json](../../../source-lock.json)。
- 固定源只读复用；路径、命令、方法凡标“拟新增/拟定”均属后续施工，不代表当前已存在或部署。
- 保留既有布局、样式、丸子和全部本线交互；正常路径完成真实接线，拒绝、失败、unknown/stale 如实展示。
- 沿用既有服务和权限；lab 只做浏览器适配与投影，不另建业务状态权威，不用静态示例或本地成功替代功能。
- 各线只写自身范围；共享变更交唯一 owner。fixture 允许同期开工，真实验收条件仅阻塞对应节点。
- 验证限本线及直接受影响路径并保留既有必需 CI；不新增测试数量、覆盖率、全仓审计或逐线用户批准门槛。

## 2. 完整用户行为与完成边界

- 保留 task=accept、只读验收派工、运行中状态、检查详情和来源；移除原型 800ms 后自动通过的模拟。
- 派工绑定当前 task/attempt、candidate/target 与现有 acceptance_refs；点击后显示已受理或实际拒绝。
- 检查失败、证据过期、独立 producer 不符、candidate 不符时，保留具体结果并维持未通过。
- 只有 Store 接受当前候选的有效 PASS 证据并回读 ACCEPTED，才能显示“验收通过”。
- 重复点击、断连重试与页面重载查询同一验收请求，不重复派工或拼接另一候选的证据。
- 本线不承担发布动作；为 U20 提供当前验收状态、候选身份及证据引用。

## 3. 固定来源与符号

| 来源 | 固定 SHA 源文件 | 读取符号与实际用途 |
|---|---|---|
| UI | [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `TASKS / RUNS / taskHTML / chainHTML / advance / logTo / task=accept` |
| Core | [engineering/parallel_control/integration.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/integration.py) | `Integration.prepare_candidate / verify_candidate；EvidenceRecord.candidate_sha 来自 combined_sha` |
| Core | [engineering/parallel_control/store.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/store.py) | `Store._acceptance / _apply；RecordEvidence 与 INTEGRATION_READY→ACCEPTED` |
| Core | [engineering/parallel_control/contracts.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/contracts.py) | `EvidenceRecord / CandidateRun；候选、环境、命令、摘要与有效期字段` |
| Core | [engineering/parallel_control/runners.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/engineering/parallel_control/runners.py) | `codex_binding；只读 acceptance runner 配置` |

## 4. 允许写集与共享唯一所有者

- `web/features/workshop_accept/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `server/features/workshop_accept/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `tests/features/workshop_accept/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- 本线指导与契约差量仅维护 `docs/worklines/U19/`；C0 的 control/ui26 运行账本不能由本线手改。
- 拟新增 `server/features/workshop_accept/contracts.py`（拟新增，位于已批准写集内），仅保存本线跨界字段；不得重复定义完整 P1 状态机。
- 同线 companion PR 仅补 `engineering/parallel_control/ui_acceptance.py` 与对应专属测试（均拟新增）；现有方法可直接绑定时不造新业务层。
- `server/shared/workshop_control.py` 由 U17 独占；Store、公共 contracts、runner 注册和根入口接线交 I0。

## 5. 消费与产出契约

- 消费：U17 的可信 ControlClient/宿主绑定；既有 CandidateRun、ImpactSpec、EvidenceRecord、acceptance gate。
- 拟新增本线请求 `AcceptanceRequest={request_key,task_id,attempt_id,expected_revision,base_sha,candidate_sha,acceptance_refs}`；target 由可信宿主读出。
- 拟新增输出 `AcceptanceView={request_key,run_id,task_id,attempt_id,candidate_sha,combined_sha,target_sha,state,evidence_refs,reason}`。
- 输入 candidate_sha 是待组合提交，实际证据 candidate_sha 是 combined_sha；保留两者，不对外用同名字段隐去差别。
- 宿主将 task baseline、gate 和 combined candidate 做一致绑定；Store 不匹配时如实 blocked，不改字段凑通过。
- 沿用证据的 producer、environment_ref、command_ref、dependency/fixture/assertion_digest、observed_at、valid_until、output_refs。
- 拟新增 `dispatch_acceptance(request)` / `read_acceptance(request_key)` 是 lab 适配操作名；HTTP 注册交 I0，当前没有现成浏览器端点。
- 输出供任务时间线、U18 新 attempt 与 U20 交付消费；候选改变使相关旧证据失效，原始证据仍可查看。

## 6. 三段依赖，分别判断

| 条件 | 具体输入与解除方式 |
|---|---|
| `start_requires` | 固定源码、candidate/evidence 字段及只读 runner fixture；不等待 U18 页面验收。 |
| `integration_requires` | U17 控制宿主适配、I0 注册、实际 Integration 与 Store gate 绑定；需后端差量时关联同线 companion PR。 |
| `acceptance_requires` | 隔离候选仓库、可执行的既有检查、独立可信 producer 和当前 candidate；与 U18→U19 组合核对身份。 |

## 7. 五个可执行步骤

### 1. 固定验收请求和候选身份

- [ ] 在本线 adapter 与 feature 内契约文件中落实上述字段，覆盖 candidate_sha 与 combined_sha 的区分。
- [ ] 为已受理、检查失败、stale、拒绝及通过准备真实入口 fixture；复用现有验收规则。

### 2. 接候选准备与只读检查

- [ ] 经 U17 绑定调用 prepare_candidate，再以返回的 CandidateRun 调用 verify_candidate；不能浏览器提交任意 argv。
- [ ] 检查前后保留 candidate/target/environment，记录同一 request_key 到 run_id 的关联。

### 3. 登记证据与接受状态

- [ ] 将真实产出的 EvidenceRecord 经现有 ControlClient 登记，再按原门禁请求 ACCEPTED；缺接点由同线后端补齐。
- [ ] 独立 producer、有效期和 gate 匹配交现有 Store 判断；UI 不从报告文字推断通过。

### 4. 替换任务卡模拟动作

- [ ] 在 feature.js、actions.js、adapter.js（均拟新增）接原 task=accept，展示受理、检查与权威终态。
- [ ] 重载和未知结果回读同一请求；详情展示实际命令、输出引用与候选版本。

### 5. 完成当前候选的行为验证

- [ ] 用本线真实 adapter/action 入口执行下表，串联一次 U18 新 attempt→派验收。
- [ ] 把通过或失败回执交 I0/C0；仅重跑修改影响的验收节点。

## 8. 必要用户行为验证

| 场景 | 应观察结果 |
|---|---|
| 正常派验收 | 点击当前候选→只读检查→证据登记→回读 ACCEPTED，任务卡与证据同一 candidate。 |
| 检查失败 | 实际检查返回非零，卡片显示失败及输出，任务没有进入 ACCEPTED。 |
| 陈旧或错配证据 | 替换 candidate/target、过期 valid_until 或不可信 producer，Store 拒绝且 UI 显示理由。 |
| 重复与重载 | 双击、断连后刷新仍绑定同一请求/run；不重复派工。 |
| 重派后的验收 | 旧 attempt 证据可看但不能接受新候选；U18 新 attempt 的当前证据才有效。 |

## 9. 执行命令与证据口径

- 拟新增 `tests/features/workshop_accept/test_contract.py`：通过真实本线 adapter/服务入口证明上表持久化、转换与必要负例。
- 拟新增 `tests/features/workshop_accept/journey.spec.mjs`：驱动实际原型 action/renderer；只验证上表需要浏览器证明的用户路径。
- 后续拟执行 `python -m unittest discover -s tests/features/workshop_accept -p 'test_*.py'`；使用真实临时状态/服务和冻结 fixture。
- 后续拟执行 `npx playwright test tests/features/workshop_accept/journey.spec.mjs`；依赖 I0 已接好的应用、Playwright 入口与隔离测试数据。
- 上述测试文件/命令尚未创建或运行；若 I0 既有测试入口名称不同，采用其真实入口并在回执记录确切命令，不新建第二套框架。
- fixture、真实隔离宿主、外部 live 分别标明。截图、日志文案、源码字符串匹配不能替代动作后的权威回读。
- 证据保留 candidate commit、Core/Hermes 来源、环境、观测时间、命令、实际结果和必要对象引用；私密数据不进 Git。

## 10. 交付收口与当前具体条件

- 功能实现后提交有意义的本线变更组；需要后端差量时关联同线 companion PR，26 是工作线数量而非最终 PR 数上限。
- 回执沿用 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact；必需但未执行的验收不能报 PASS。
- 一次范围复核集中处理真实问题；修复只重验受影响差量，无新增证据不反复全仓审查。
- 本线承诺接通、必要验证有结果且已证实的相关阻塞解决即交付；不以扩展平台或新增治理工作推迟收口。
- 代码回退用本线有意义提交的 revert；持久数据保留兼容，外部已发生效果只按真实取消/补偿处理。
- 具体接线说明：最容易误接的是 combined_sha 与 task baseline/gate 的绑定。已在源中确认约束，真实宿主需提供一致绑定；这不是增加验收门槛。
- 本轮只核对指导、任务卡、固定源和所有权；未启动产品、未写业务状态、未执行功能验收，也未证明任何 live 宿主已就绪。
- 现有信息足够完成并部署施工指导；未实测的服务可达性和共享接线在 task.json 按真实依赖登记，不凭假设把整线标 BLOCKED。
