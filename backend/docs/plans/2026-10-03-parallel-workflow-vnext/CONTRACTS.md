# 并行控制接口约定 v1

2026-10-27 路由更正：总控、施工、审查、验收、杂务和接续的模型、推理强度、服务档位均由总控按任务动态指定，无角色默认值。现行规则见 [工程执行原则](../../architecture/PRO_FIRST_ENGINEERING.md#4-current-orchestration)。下文原实验规模、阈值与已发生的结果不因此改写；它们不构成当前模型分配。

状态：实施契约；各接口的实际完成度以 DELIVERY 为准，未验收扩展不视为可用 API。只用于开发侧，绝不映射成秘秘产品 Core 的新增业务状态。

## 1. 数据与信任

协议名 `parallel-control/v1`。P1 在 `engineering/parallel_control/contracts.py` 实现不可变数据类型，边界统一校验；路径相对已绑定仓库，拒绝绝对路径、`..`、符号链接逃逸和跨 repo 引用。宿主可在绑定中使用经核实的绝对路径，但模型参数不能选择凭据、服务身份或状态目录。

| 类型 | 字段与语义 |
|---|---|
| TaskSpec | `task_id, repo_id, goal, acceptance_refs, base_sha, dependency_versions, dependencies, read_set, write_set, resource_claims, auth_refs, budget_ref, lane, priority_class`；追加 `decision_refs` 和 `assumption_status`（observed/documented/unverified） |
| Attempt | `attempt_id, task_id, generation, state, runner_ref, process_ref, result_refs`；task 稳定，attempt 重试才递增 |
| ControlRequest | `request_id, expected_revision, action, payload`；认证 principal、epoch、权限来自调用通道的 HostContext，不相信 payload 自述 |
| HostContext | `principal_ref, role, controller_epoch, grant_ref, repo_id`；仅受控入口可创建，验收者只有观测/验收提交范围 |
| ResourceClaim | `resource_id, mode(shared/exclusive), scope, generation`；代码路径与效果目标分开，部署默认主机级 exclusive |
| Operation | `op_id, kind, target_ref, payload_digest, expected_target_version, grant_ref, state, executor_ref, result_refs`；同 op_id 不接受不同 digest |
| EvidenceRecord | `evidence_id, producer, candidate_sha, target_sha, environment_ref, dependency_digest, fixture_digest, assertion_digest, command_ref, observed_at, outcome, output_refs, valid_until`；旧证据不改标新提交 |
| Event | `event_id, seq, event_type, occurred_at, observed_at, task_id, attempt_id, controller_epoch, op_id, incident_id, payload_ref`；没有发生时间就 null，不拿采集时间冒充 |
| Checkpoint | `checkpoint_id, through_seq, state_revision, git_refs, attempts, operations, claims, decision_refs, auth_refs, blockers, ready_refs`；跨源非原子快照附各观察时间，接班再核对 |
| RuntimeCapabilities | `runner_version, model_id, effort, context_metric_source, survive_controller_exit, enforcement_mode, unavailable_reasons`；未知不填 true |

状态库由唯一控制进程经本地 socket 短事务写入；只读客户端通过命名查询获取投影。SQLite 仅本地文件系统，`journal_mode=DELETE, synchronous=FULL` 为初版保守默认；不共用网盘、不用产品数据库。状态根由宿主显式绑定，权限0700/0600或等价沙箱。JSONL和Markdown只是导出，不能反向覆盖状态。

同 UID 有文件访问权时，socket/0600本身不提供隔离。模式分 `OBSERVE_ONLY`（只建议）、`ADVISORY`（合作约束可绕过）、`ENFORCED`（实际入口/凭据/沙箱经过拒绝测试）。P0/P8逐执行面记录模式；不能把某个面ENFORCED泛化到全部。

## 2. 状态流与故障语义

Task：`PLANNED → READY → RUNNING → REVIEW_READY → INTEGRATION_READY → ACCEPTED`。任意未终态可进入 `BLOCKED / CANCEL_REQUESTED`；取消经执行器确认才 `CANCELLED`。模型“做完”最多提交REVIEW_READY，ACCEPTED只能来自规定的有效证据门。失败依现有仓库分类，未执行不算PASS。

Attempt：`RESERVED → STARTING → RUNNING → EXITED`，异常使用 `FAILED / UNKNOWN / CANCEL_REQUESTED / CANCELLED / SUPERSEDED`。认领与占用在一笔事务中；网络/进程启动不在事务中。STARTING崩溃必须按启动token/进程身份对账，不直接再spawn。PID必须连同启动标识、受托runner和boot身份核对，防PID复用。

Operation：`PREPARED → ACCEPTED → RUNNING → SUCCEEDED | FAILED | UNKNOWN`。有 ACCEPTED/UNKNOWN 操作时资源不得因普通租约TTL自动重分配；确认终止、结果读回或受控恢复后再释放。外部端不支持幂等时不能保证exactly-once，只能拒绝盲目重试并保留不确定。

C0：`ACTIVE → PREPARING → DRAINING → RETIRED`；successor先READ_ONLY。handoff阻止旧C0新写，并对已接受控制操作对账，原子CAS增加epoch；事务失败则保留旧状态。不得把未落地checkpoint或不存在的worker当已接管。

## 3. 组件接口

签名均为Python；`Store`为P1内部状态事务对象，跨进程调用通过 `ControlClient`。宿主适配器可实现相同Protocol，不复制业务状态。

- P1 `dispatch(request: ControlRequest, ctx: HostContext) -> ControlResult`；`snapshot(repo_id: str) -> StateView`；`events(after_seq: int, limit: int) -> list[Event]`。action白名单：register_task、claim、transition、reserve_resources、release_resources、accept_operation、settle_operation、record_evidence、append_observation、prepare_handoff、activate_successor、set_capacity。各action有typed payload，不是任意SQL或shell。
- P2 `RunnerPort.start(attempt: Attempt, binding: RunnerBinding) -> ProcessRef`、`inspect(process: ProcessRef) -> ProcessObservation`、`cancel(process: ProcessRef, grant_ref: str) -> CancelReceipt`。stdin关闭，输出进入私有文件；模型ID/effort/service_tier为总控逐任务显式选择并在启动时绑定，sandbox独立指定，不静默fallback。`codex_binding()` 的这四个参数必填；synthetic runner 不调用模型，新增字段可为 None。现有 RuntimeCapabilities 仍只提供已实现的 model_id/effort 观测，服务档位只由可信回执证明，缺失保持 UNKNOWN，不把请求值当实际观测。普通C0关闭不能杀独立supervisor。
- P3 `EffectPort.prepare(op: Operation, ctx: HostContext) -> PreparedEffect`、`execute(prepared_ref: str) -> EffectReceipt`、`reconcile(op_id: str) -> EffectReceipt`。只执行宿主审核的named action和argv，不从模型接受shell串。接受与实际执行前都查有效授权、目标版本及fencing状态；无法核实拒绝新动作。
- P4 `prepare_successor(ctx: HostContext) -> Checkpoint`、`reconcile_successor(checkpoint_id: str, observations: list[Observation]) -> Readiness`、`activate_successor(checkpoint_id: str, expected_epoch: int, new_principal: str) -> Lease`。新C0写权仅在全部已启用sink承认新epoch或唯一执行端完成切换后开放；合法worker attempt与C1范围grant另行检查，不随epoch误废弃。
- P4 `context_action(sample: ContextSample, policy: ContextPolicy) -> ContextAction`。`ContextSample`区分current_tokens与cumulative_tokens；前者unknown则返回需阶段核对，不用后者代替。
- P5 `choose_ready(view: StateView, capacity: CapacityPolicy, now: ClockSample) -> list[DispatchProposal]`；proposal再次经P1原子准入。模型不写active计数。简单顺序：关键修复/解锁工作、已等待超时工作、其他就绪工作；同级ready时间、task_id确定排序。
- P6 `prepare_candidate(base_sha: str, candidate_sha: str, impact: ImpactSpec) -> CandidateRun`；`verify_candidate(run: CandidateRun) -> list[EvidenceRecord]`；`finalize_candidate(run_id: str, ctx: HostContext) -> IntegrationReceipt`。目标head或证据不匹配时返回STALE_CANDIDATE，不强推。实际GitHub仍走PR/有权限的唯一finalizer。
- P6 `can_reuse(evidence: EvidenceRecord, change: ChangeSet, env: EnvironmentRef, now: ClockSample) -> ReuseDecision`。未知依赖/公共锁文件/权限/迁移变化默认扩大验证，live过期不得复用。
- P7 `classify_event(event: Event, view: StateView) -> IncidentProposal | None`、`verify_receipt(receipt: AcceptanceReceipt, baseline: AcceptanceBaseline) -> GateResult`、`summarize_metrics(events: list[Event], usage: list[UsageRecord]) -> MetricReport`。模型解释单独标记，不能覆盖机械执行事实。

初版所有调用返回 `status(ok/blocked/denied/stale/unknown/failed), revision, data, evidence_refs, reason`。外部进程返回失败不自动推断产品缺陷。readonly请求不需要假造拥有C0身份。

## 4. 资源、接班与撤权

代码write_set按文件/目录前缀相交判定，共享读允许；资源claim在实际准入时再次检查。可用端口/数据库由宿主分配，模型不能自选真实生产目标。取消不立即释放仍写文件/持锁的进程。

target-side排他锁与controller lease互补：前者防两个已接受shell并发，后者防旧主控产生新有效请求。单机效果执行器每次执行检查P1当前epoch/grant；远端入口必须有一致的epoch确认/准入路径，无此路径就停在ADVISORY。TTL绝不能作为杀死旧执行器或释放unknown操作的证明。

首次控制租约TTL=60秒、宿主续约20秒，均为隔离试验参数。宿主记录wall/monotonic/boot变化；重启不复活旧lease。真实效果已接受后的锁持有由进程/操作状态决定，不由C0的模型心跳维持。数值调整记配置版本，不声称最优。

## 5. 试行策略与失败保护

P5默认普通worker=3、上限6、I0=1，待集成>2触发背压；测试进程/CPU/RAM/实际可见quota另有硬限。容量每个完整集成周期最多调1格。等待提升初值30分钟，作为可配置且待测参数；每次调度先检查真实ready与依赖，不能提升尚未授权的任务。

P4阈值350000/400000/450000/500000，区分建议/prepare/target/no-new-writes；bootstrap目标10K–30K只限制默认索引，不截断必要决定。初版不自动清空当前CLI或转移原生leader。

P6从单候选队列开始，不实施自动批量二分或跨机合并服务。P7相同incident+相同证据只通知一次，新证据增补同incident；不是按每分钟周期调用模型。所有新能力默认off；失败保留可读状态与未解决操作，不能清库“修好”。

## 6. P1/P4 宿主换班接口增量（2026-10-04 冻结，待实现验收）

已合入的 P1 基线为 PR #170（代码 `80ae703f`）；以下增量由同一 P1 owner
在独立工作树实现。全部数据类型 frozen、keyword-only，嵌套集合不可变。

```python
HostClockSample(wall_time: float, monotonic_time: float, boot_id: str)
Lease(repo_id: str, principal_ref: str, controller_epoch: int,
      issued_at: float, expires_at: float, issued_monotonic: float,
      expires_monotonic: float, boot_id: str, ttl_seconds: float = 60.0,
      renew_after_seconds: float = 20.0, invalid_reason: str | None = None)
HandoffState(view: StateView, through_seq: int, principal_ref: str,
             controller_state: str, checkpoint: Checkpoint | None,
             lease: Lease | None, new_writes_allowed: bool)
```

`Authority` 只增加宿主 `clock: Callable[[], HostClockSample] | None` 注入。
默认使用实际 wall/monotonic/boot，测试可以使用明确的 fake clock。

命名读取：`Store.checkpoint(checkpoint_id, repo_id)`、`handoff_state(repo_id)`、
`lease(repo_id)`、`check_controller_lease(repo_id, principal_ref, expected_epoch)`。
前者返回持久 Checkpoint；handoff_state 原子返回状态与事件水位；lease 可以为 None；
check 返回 ControlResult。ControlClient 提供相同读取，但 checkpoint 的 repo 来自
已绑定通道，所有查询拒绝跨 repo。读取不授予角色或 epoch。

仅宿主可调用以下 Store 方法，必须提供 keyword-only `host_authority` 且对象身份
等于 Store 实际 Authority；不能由 socket JSON 创建此能力：

- `renew_controller_lease(repo_id, principal_ref, expected_epoch, *, host_authority)`；
- `stop_controller_writes(repo_id, principal_ref, expected_epoch, *, host_authority)`，
  同 epoch 内不可逆，供 500K 停新写入策略使用；
- `prepare_reconciled_handoff(repo_id, checkpoint_id, new_principal, *, expected_epoch,
  expected_revision, through_seq, host_authority)`，用于旧 C0 已失联或没有有效 lease
  的恢复，创建 checkpoint/DRAINING，不授予新写权；
- `activate_reconciled_successor(repo_id, checkpoint_id, expected_epoch, new_principal,
  *, expected_revision, through_seq, host_authority)`。

上述修改均返回 ControlResult；checkpoint/lease 放入 data 的同名 wire 字段。
激活在同一短事务中复核 repo、successor、epoch、checkpoint、当前 revision、完整事件
水位和宿主 sink 确认，再 CAS/发 lease/写事件。现有 `ActivateSuccessor` wire action
收紧为拒绝，替代为宿主 API；普通有效 C0 仍可 prepare_handoff。存在
ACCEPTED/RUNNING/UNKNOWN 操作时保守阻断激活，不用换班强杀或重发效果。

新建 DB 才消耗显式 Authority.bootstrap 的初始租约意图。旧 DB 的 v1→v2 迁移只做
事务性增量，保留全部状态和事件，不自动授租约；宿主追平后以 epoch+1 激活。
重启不重置截止时间，过期或旧 boot 租约不能续活。wall 和 monotonic 均必须有效，
时钟异常/过期在同一写者事件链中锁定失效。C0 新修改在 replay 前检查租约和停写门；
P3 执行前也检查该宿主租约。有效 worker/EXECUTOR 的结果授权及已接受操作资源
不随 C0 租约失效。20 秒续约属于宿主职责，不引入模型计时心跳或第二份租约账本。
