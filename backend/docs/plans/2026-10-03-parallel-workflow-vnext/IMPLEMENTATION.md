# 并行工程控制层 Implementation Plan

2026-10-27 路由更正：总控、施工、审查、验收、杂务和接续的模型、推理强度、服务档位均由总控按任务动态指定，无角色默认值。现行规则见 [工程执行原则](../../architecture/PRO_FIRST_ENGINEERING.md#4-current-orchestration)。下文原实验规模、阈值与已发生的结果不因此改写；它们不构成当前模型分配。

> **For agentic workers:** 使用 superpowers:subagent-driven-development 或在无子代理能力时使用 superpowers:executing-plans。保持用户确定的 C0/C1、动态选型的施工与独立验收分工；不要假装派工。下列步骤和命令均为待执行项，不是本次测试结果。

**Goal:** 在现有 CLI/Git 之上交付单机、可换班、资源感知且证据可追溯的薄工程控制层。
**Architecture:** 本地独立 supervisor 与事务状态负责确定性准入，C0/C1提出受控请求，施工 worker 只写包内源码，验收者不参与施工。GitHub仍是代码集成真相，产品Core与人物不改。先用受控进程与临时Git证明边界，再经授权连接本人CLI，最后才考虑生产入口。
**Tech Stack:** Python 3.11+ 标准库、SQLite本地事务、Git worktree、现有Node/Python测试；Linux目标侧守卫与macOS控制机分别验证，不假设二者进程/锁语义完全相同。
**Spec:** [WORKFLOW](WORKFLOW.md)、[CONTRACTS](CONTRACTS.md)、[VALIDATION](VALIDATION.md)、[CONTROL](CONTROL.md)。

## Global Constraints

- 本次前置发布是docs-only；执行端得到用户启动指令后才写下面的新代码。
- 不改 `core/`、秘秘人物、Hermes运行时路由、Moodle功能、VPN或生产DB；工程状态与产品状态分开。
- 当前工程先用已存在的调度方法实施新控制器，未验证的新控制器不能控制自己的生产合并/部署。
- 不运行 `deploy/gha/RUN`、`ops/mimi-deploy` push、生产SSH、真实外发或私有记忆迁移。
- 3普通执行+1集成位、普通上限6、积压>2背压；350K/400K/450K/500K换班参数是试行值。
- 旧C0 epoch与有效worker attempt分开；已接受效果不因租约到期重发或强杀；同UID绕过路径未关闭不宣称ENFORCED。
- 所有测试先RED再GREEN，产品/环境/测试错误分开；必需测试0收集、skip或fixture缺失不能PASS。审查只覆盖受影响对象。
- 一个包一个隔离写集；一次有意义的逻辑变更一个可回退提交。接口变化先更新本契约再继续。

## Review Focus

1. STARTING记录已提交而spawn回执丢失：P2先对账启动token，不重复启动；F01/F05/F06。
2. TTL已过但旧部署shell尚存：P3不释放目标锁，P4不让新主控并行发冲突操作；F04/F07。
3. 同UID或者继承的Git/SSH凭据可绕过broker：P0/P8如实降为ADVISORY，负测不通过不能宣称强隔离。
4. 摘要、人工PR说明或旧CI绿灯篡改完成度：P4/P6/P7校验证据与基线，F08/F12/F18。
5. 依赖与资源未就绪却凭优先级开工，或短任务饿死长任务：P1/P5再检查准入，F02/F03/F10/F11。

## 1. 目录和唯一owner

`engineering/parallel_control/` 是新计划目录，不是已存在的框架。P0先核查现有私有launcher/hooks；可复用则适配相同接口，不把私人源码/日志/凭据整包复制入Git。

| 包 | 专属新增文件（相对 engineering/parallel_control/） | 依赖 |
|---|---|---|
| P0 盘点 | `probe.py`、`tests/test_probe.py`；本计划DELIVERY中的盘点结论 | 无 |
| P1 状态与准入 | `contracts.py, schema.sql, store.py, authority.py, service.py`；对应tests | P0 |
| P2 独立执行 | `supervisor.py, runners.py`；对应tests/合成子进程fixture | P1 |
| P3 副作用守卫 | `effects.py, target_guard.py`；对应tests/模拟服务fixture | P1 |
| P4 换班与上下文 | `succession.py, context.py, projections.py`；对应tests | P1/P2/P3 |
| P5 连续调度 | `scheduler.py, capacity.py`；对应tests | P1/P2/P4 |
| P6 集成与证据 | `integration.py, evidence.py`；对应tests | P1/P3/P4 |
| P7 监工与校准 | `monitor.py, metrics.py, evaluator.py, eval_cases.json`；对应tests | P1；离线样例可早准备 |
| P8 接线与CI | `cli.py, __init__.py, config.example.json, README.md`；公共包装/注册及tests | P4/P5/P6/P7 |
| P9 验收与对照 | `experiments.py, acceptance/`与合成任务fixtures；候选源码只读验收 | P8 |

P8/I0独占 `.gitignore`、`.github/scripts/run_required_tests.py`、`.github/workflows/convergence-tests.yml`（仅必要时）、`.github/workflows/vps-run.yml`、新`deploy/gha/controlled-run.sh`和入口测试。必须先读当前文件；其它deploy脚本仅在P0确认显式handoff后接入，不能擅自全量替换。不能修改 `deploy/gha/RUN` 或推送触发部署的分支。

P1接口文件若需调整，其他包交需求，P1 owner按版本变更；P8可在交接后注册，但不与P1同时写。P9新增验收驱动属于独立工程测试实现，由施工 worker 编写，实际验收由独立验收者执行；验收者不改驱动/断言/产品来消除FAIL。

## 2. Build / Acceptance DAG

```text
P0 → P1 → P2 ─┐
        └→ P3 ─┼→ P4 → P5 ─┐
        └→ P7  │      └→ P6 ┼→ P8 → P9
               └───────────┘
```

P2/P3可以在P1契约稳定后并行。P7的样例和指标可早做，真实事件接线须P1/P2。P5/P6的纯函数可用已批准fake提前开发，但它们的交付门仍依赖P4。不存在“Wave全部完成才开始下一件”的全局屏障。

验收门：A=F01/F02/F03/F06/F07/F15/F16；B=A+F04/F05/F12/F14/F17；C=B+F08/F09/F10/F11；D=C+F13/F18及校准/指标。各包的首次连接测试在当时做，最终RC重验受影响门。控制正确性未通过不跑扩大并发性能实验。

## 3. 实现任务

全部下列命令从仓库根运行；`PYTHONPATH=.`，`PYTHONDONTWRITEBYTECODE=1`。新测试模块按表创建。必要模块未实现时应因行为断言失败，不把拼错路径/缺环境当有意义RED。测试可用fake clock加速，不能等待30分钟才能测饥饿。

### P0：盘点实际能力，确认复用与隔离边界

**Files:** 新增 `engineering/parallel_control/probe.py`；测试 `engineering/parallel_control/tests/test_probe.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：无；HostBindings由操作者提供的最小私有配置，不接受模型凭据。
- Produces：`probe_runtime(bindings: HostBindings) -> RuntimeCapabilities`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_probe_no_secret_disclosure：返回实际CLI版本/模型字段来源与unknown，不返回key/env正文。
  - test_probe_legacy_runner：已有launcher可用时只适配，不创建第二runner；原生进程不独立时survive_controller_exit=false。
  - test_probe_authority_mode：worker和旧C0可直读写凭据/状态时ENFORCED被拒；bootstrap无需调用付费模型。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/tests -p 'test_probe.py' -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** 只读核对当前根目录/活动PR/本机CLI。用合成子进程验证父退出、生存与输出回收，记录平台差异。CLI真实模型试调用须已有工程预算；不可用角色不fallback。对照fe8b90d9之后变化，保护并行Jeon与Lark工作。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P0写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

### P1：事务状态、任务认领和资源准入

**Files:** 新增 `engineering/parallel_control/contracts.py, schema.sql, store.py, authority.py, service.py`；测试 `engineering/parallel_control/tests/test_store.py, tests/test_authority.py, tests/test_resources.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：CONTRACTS §1–3全部数据类型；P0能力与宿主配置。
- Produces：`dispatch(request, ctx), snapshot(repo_id), events(after_seq, limit)`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_atomic_claim：两个并发客户端认领同task，只产生一个有效attempt/资源预留；另一方不启动。
  - test_resources_and_auth：相交write_set或相同服务exclusive冲突；独立环境并行；已决定地区可由decision_refs读取但不生成额外授权。
  - test_event_transaction：状态和事件原子提交；同request_id同payload幂等，不同payload拒绝；DB重启保留seq/epoch，损坏时停写而非清库。
  - test_principal_not_payload：自报C0/epoch无效；只读监工/验收者不能claim/merge；C1只可处理原范围grant。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/tests -p 'test_store.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_authority.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_resources.py' -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** 采用单控制进程+Unix本地socket/显式受控入口，SQLite短事务。类型/命令白名单与数据迁移只属于工程库。原操作被取消但执行未停，资源不自动释放。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P1写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

### P2：独立supervisor与动态模型 runner 适配

**Files:** 新增 `engineering/parallel_control/supervisor.py, runners.py`；测试 `engineering/parallel_control/tests/test_supervisor.py, tests/test_runners.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：P1 Attempt/ControlClient；P0真实CLI特性。
- Produces：`RunnerPort.start/inspect/cancel；ProcessRef含启动token、pid、start identity、boot identity`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_parent_exit_survival：关闭模拟C0后受托进程不重启，输出回执只收一次；supervisor重启先inspect再决定。
  - test_spawn_uncertainty：STARTING后崩溃/返回丢失不二次spawn，缺可核对启动身份时UNKNOWN。
  - test_cancel_reap：取消请求不等于退出；只清理属于本attempt的进程树，不误杀PID复用进程。
  - test_runner_binding：关闭stdin、argv不经shell插值、敏感env最小化；模型/effort/service_tier 变化被报告，不静默换账号；验收者产品工作树只读。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/tests -p 'test_supervisor.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_runners.py' -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** sup由操作系统认可的独立启动方式托管，不假设start_new_session就一定穿过CLI沙箱。先合成进程，再经授权的真实CLI能力测试。worker不给GitHub主干/SSH/控制socket写凭据；做不到即ADVISORY。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P2写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

### P3：效果执行端、目标排他锁与服务用户预检

**Files:** 新增 `engineering/parallel_control/effects.py, target_guard.py`；测试 `engineering/parallel_control/tests/test_effects.py, tests/test_target_guard.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：P1 Operation/ResourceClaim/HostContext；执行端自己核实授权和目标。
- Produces：`EffectPort.prepare/execute/reconcile`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_effect_dedup_unknown：同op提交两次只执行一次；接受后响应丢失查询同op，不能换ID重发。
  - test_target_lock_outlives_lease：C0租约到期且模拟deploy仍运行时，第二入口不执行；退出/对账后才释放。
  - test_service_user_before_stop：root可读但服务用户不可读时在stop前失败；一次配置重写失效必须被生命周期预检发现。
  - test_fence_at_sink：旧epoch或改payload/目标/授权的请求在执行端拒绝，不能只由C0 prompt保证。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/tests -p 'test_effects.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_target_guard.py' -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** 初版只接临时Git与模拟服务。目标锁覆盖prepare/readback/恢复，全程由执行器持有，不依赖LLM心跳。跨主机guard先做隔离实现；未覆盖全部真实入口不标强制互斥。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P3写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

### P4：接班、事件追平和上下文投影

**Files:** 新增 `engineering/parallel_control/succession.py, context.py, projections.py`；测试 `engineering/parallel_control/tests/test_succession.py, tests/test_context.py, tests/test_projections.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：P1事件/epoch；P2进程观测；P3未决操作/写入fence。
- Produces：`prepare_successor/reconcile_successor/activate_successor/context_action`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_stale_controller_resume：暂停旧C0、接班、恢复旧C0，旧派工/取消/merge全部拒绝；新epoch唯一。
  - test_worker_authority_separate：换C0不改变正常attempt，接收一次结果；SUPERSEDED旧attempt不得覆盖新结果。
  - test_checkpoint_catchup：checkpoint后到达的回执被seq追平，不重复派工；未对账op或sink未确认阻止新写权。
  - test_context_thresholds：current100K/cumulative2M不换班，400K prepare、500K禁新写；unknown不猜；不能触发杀在途进程。
  - test_projection_evidence：partial不能由摘要升级complete；已有决定不遗失；时效/授权例外按需展开不硬截30K。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/tests -p 'test_succession.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_context.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_projections.py' -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** 用CAS切换并发接班，过程可重试但不重复效果。未支持独立进程的原生团队只允许安全点冷换班。实测后才打开自动轮换，禁止对正在工作的真实主控直接/clear。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P4写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

### P5：连续ready队列与集成背压

**Files:** 新增 `engineering/parallel_control/scheduler.py, capacity.py`；测试 `engineering/parallel_control/tests/test_scheduler.py, tests/test_capacity.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：P1原子claim；P2容量；P4有效epoch；CONTRACTS试行值。
- Produces：`choose_ready(view, capacity, now) -> list[DispatchProposal]`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_ready_not_wave_barrier：同wave未完但依赖已就绪且资源不冲突的任务可运行；依赖未就绪不启动。
  - test_backpressure：待集成=3时非关键新feature暂停，已有attempt不杀；关键修复优先占下一空闲位。
  - test_fairness：短任务连续到达、长任务已等待超过30分钟时获得提升；无权限任务不能因aging启动。
  - test_capacity_hysteresis：初始3/上限6/I0=1；完整集成周期最多变化1，未知quota不扩容，不借切provider绕限流。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/tests -p 'test_scheduler.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_capacity.py' -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** 先顺序优先级与确定性tie-break，不引入未校准打分、强化学习或更大模型router。只调度可验证ready，所有proposal执行前再检查资源、grant与epoch。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P5写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

### P6：短候选集成与证据复用

**Files:** 新增 `engineering/parallel_control/integration.py, evidence.py`；测试 `engineering/parallel_control/tests/test_integration.py, tests/test_evidence.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：P1状态；P3唯一效果端；P4控制权；固定assertion/environment references。
- Produces：`prepare_candidate/verify_candidate/finalize_candidate/can_reuse`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_main_moves_after_verify：候选测试后目标前进，旧组合不能finalize；不force-push，重建受影响组合。
  - test_scope_and_interfaces：未授权路径、公共schema/config变更未登记、缺对端smoke均不晋级。
  - test_evidence_invalidation：只改docs可复用未受影响证据；锁文件/权限/环境或assertion改动扩大验收，live过期失效。
  - test_interaction_failure：两候选交互失败不能只凭二分认定唯一坏MR；初版单候选，保留冲突证据。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/tests -p 'test_integration.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_evidence.py' -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** 在临时integration worktree验证最新main+候选，prepare与finalize均绑定SHA。真实GitHub以PR和唯一finalizer为准；不假定付费merge queue可用。尚不能原子防目标漂移的入口保持人工最终确认。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P6写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

### P7：事件监工、校准集与可审计指标

**Files:** 新增 `engineering/parallel_control/monitor.py, metrics.py, evaluator.py, eval_cases.json`；测试 `engineering/parallel_control/tests/test_monitor.py, tests/test_metrics.py, tests/test_evaluator.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：P1事件和决定索引；P6 EvidenceRecord接口；监工仅分析受限证据。
- Produces：`classify_event/verify_receipt/summarize_metrics`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_incident_dedup：同故障同证据10次只通知一次；新证据更新同incident，不启动10个监工会话。
  - test_receipt_tampering：worker修改断言或虚报PASS不能晋级；跳过/0tests/旧CI/未知回执被识别。
  - test_metrics_cost：累计usage按session/attempt去重求差，缺字段unknown；所有失败/评审/接班计入，不把订阅换算成API价。
  - test_decisions_and_counterexamples：已给地区不再问；成对有错/无错样例区分误放行与误阻断，不以多数票验真。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/tests -p 'test_monitor.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_metrics.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_evaluator.py' -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** 正常心跳只由程序记录。有权限的监工最多一个有效事件消费者；临时验收有独立session、只读候选、允许的临时输出。校准真值先由固定机械断言或人工审阅确定。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P7写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

### P8：公共CLI、CI与受控入口接线

**Files:** 新增 `engineering/parallel_control/cli.py, __init__.py, config.example.json, README.md`；测试 `engineering/parallel_control/tests/test_cli.py, tests/test_entrypoints.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：P1–P7；显式真实宿主binding；沿原GitHub/部署路径接线。
- Produces：`python -m engineering.parallel_control.cli --state-root <PRIVATE_ABSOLUTE_PATH> <command>`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_cli_safe_defaults：默认OBSERVE_ONLY、新能力off；无state-root拒绝；status不回传密钥。
  - test_ci_discovers_new_suites：新增tests不遗漏，0tests和非允许skip失败；不删除或放宽旧required套件。
  - test_all_advertised_entrypoints：CI/本地wrapper对同模拟目标互斥；未覆盖的手工入口在capability manifest中显式未强制。
  - test_roll_back_control_only：停新调度保留inflight/unknown/epoch；恢复旧策略不清产品DB、不重发效果、不杀无关会话。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/tests -p 'test_cli.py' -v && python -m unittest discover -s engineering/parallel_control/tests -p 'test_entrypoints.py' -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** 仅在后续源码PR接入现有run_required_tests，新增linux/macOS隔离CI按需；新deploy/gha/controlled-run.sh先只收host-approved descriptor并走guard，原脚本不在测试中执行。实际安装/新服务账号/密钥迁移另授权。通过后将长期规则与实际状态回写原AGENTS/REPOSITORY，不制造第二套当前架构。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P8写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

### P9：独立故障验收与受控对照

**Files:** 新增 `engineering/parallel_control/experiments.py, acceptance/`；测试 `engineering/parallel_control/acceptance/test_faults.py, tests/test_experiments.py`。P8共享路径另见§1。

**Interfaces:**
- Consumes：P8固定RC、F01–F18断言、预算和平台能力记录。
- Produces：`run_experiment(manifest: ExperimentManifest, authorization: BudgetGrant) -> ExperimentReport`（精确类型见CONTRACTS）。

- [ ] **写行为失败测试。**
  - test_fault_suite_all_18：真实执行18项合成故障，结果绑定RC/平台；缺原生能力标BLOCKED不冒充热切换。
  - test_trial_manifest：6tasks×2strategies×2runs=24，运行顺序预定/随机化，独立初始snapshot，策略B不读A答案。
  - test_budget_and_failures：无BudgetGrant只允许dry-run；超预算停新任务，保留失败/超时，不挑最佳样本。
  - test_report_boundaries：报告已接受工作、时间/成本/人工介入与不确定；不能由24次pilot输出T0排名或虚构加速。
- [ ] **运行RED。** `python -m unittest discover -s engineering/parallel_control/acceptance -v`；保存目标断言的预期失败，不以缺环境/拼错路径代替。
- [ ] **实现最小行为。** 施工 worker 写测试/实验驱动，独立验收者只执行对应验收节点；修复交回施工 worker。故障先绿再真人CLI pilot，再经独立批准做模型性能24次。验收后按受影响断言复验，不重标旧证据。
- [ ] **运行GREEN与首次跨边界smoke。** 重跑上述命令并验证实际连接；exit0且必需断言全过，未执行的live另列。
- [ ] **提交与交回。** 只交P9写集、测试与回退；C1复核后由I0/C0集成，worker不merge。

## 4. 收尾与真实启用

先冻结RC，然后按VALIDATION映射派临时验收者。不同端口/目录/DB可并行，同生产目标绝不靠不同worktree允许并发。验收失败先归PRODUCT_DEFECT、ENVIRONMENT、TEST_HARNESS、EXTERNAL_TRANSIENT、STALE_STATE；同失败两轮无新证据只阻塞相应节点。

至少运行：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -m unittest discover -s engineering/parallel_control/tests -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -m unittest discover -s engineering/parallel_control/acceptance -v
python .github/scripts/run_required_tests.py engineering/parallel_control/tests
```

第三条须P8已把该目录纳入显式required规则；F0前原脚本只覆盖旧列表。被改到的deploy/CI入口在临时目标另跑其测试，不执行现网脚本。Linux/macOS特性分别给证据，不能用一个平台结果覆盖另一平台。

LOCAL_RUNTIME_VERIFIED前必须证实真实launcher与CLI生命周期；ENFORCEMENT_VERIFIED前必须证实旧C0/worker不能绕过，target sink fence和操作恢复有效。环境没有所需隔离则交ADVISORY版本且关闭自动热换班/现网执行，不为了过门更改权限。

最终交付同一份DELIVERY：commit/PR、实际模型/CLI、包与F场景结果、剩余门、是否真调度/真运行模型、总usage与预算、接班和故障记录、退出/回退。P9性能对照未获授权不等于整个代码工程未完成，但不得填造PILOT_MEASURED。
