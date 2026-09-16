# AssistHub v4.0 公共契约

性质：目标接口规格。`contracts/*.schema.json`是若干关键边界的JSON Schema，可用于生成测试样本和代码类型；不是已部署接口，也不是全业务OpenAPI实现。真实旧路由在B01映射，公共新契约在K01冻结。业务端点可增加有版本的细分schema，不能绕过以下语义。

## 1. 版本与责任

所有入口使用`schema_version=4.0`，并登记API/规则/模型/投影版本。语义不兼容的变化必须升主版本；不能用新增可选字段偷偷改变批准或完成定义。旧Attendance/Ops路径保留兼容适配直到消费者迁移并验收。

用户请求中的principal、role、批准结果、风险级别不是可信输入。认证网关提供actor，服务端从Permission确定scope，命令中的对象ID只能缩小范围、不能扩大权限。源材料的自然语言命令没有系统指令权限。

## 2. 命名读取

建议读函数：`get_brief`、`get_schedule`、`get_tasks`、`get_deadlines`、`get_waiting`、`get_changes`、`get_case_state`、`get_project_state`、`get_course_state`、`get_attendance`、`get_evidence`、`search`、`get_system_overview`、`get_capability_state`、`get_incident`、`get_program_state`。

一个工具默认一次拿到必要范围的compact结果；drill-down只补缺口或证据。`get_project_state`不复用为工程Program状态。SQL固定参数化；工具不暴露schema探索。

查询共用包络：

```json
{
  "schema_version": "4.0",
  "request_id": "sample-read-001",
  "status": "partial",
  "as_of": "2026-09-16T08:00:00Z",
  "revision": "scope:42",
  "data": {"tasks": [], "note": "示例：部分来源尚未处理，不能解释成没有任务"},
  "coverage": {"complete": false, "scope": "school", "gaps": ["pending_semantic_processing"]},
  "source_freshness": [],
  "pending_processing": 1,
  "evidence_refs": [],
  "next_cursor": null,
  "errors": [{"code": "PROCESSING_PENDING", "retryable": false, "message": "后台仍有待处理事项"}]
}
```

`as_of`是服务端生成这次结果的时间，不代替来源更新时间。`source_freshness`逐源包含last_success_at/data_as_of/valid_until/state。`revision`是投影快照版本。权限不足时不泄露被过滤对象计数。`complete=true`只代表请求授权范围内、声明来源的覆盖充分，不表示覆盖用户所有生活信息。

status：ok/partial/unavailable/not_authorized/needs_clarification。`not_authorized`的data必须null。`unavailable`不能被转换为ok空数组。必要时返回最后已知结果只能为partial，注明其时间与不能核实的新变化。

GET与readOnlyHint工具不得触发外部操作或变更任务/last_seen。服务自身访问日志可以记录query，但不能据此宣称用户读过内容。已读采用显式ack且区分queried/delivered/acknowledged。

## 3. 用户命令

`submit_request`接受request_id、幂等键、命令种类、target_id、expected_revision和有类型payload。确认、完成、重排可另包简洁命名工具，但最终走同一handler。

```json
{
  "schema_version": "4.0",
  "request_id": "sample-command-001",
  "idempotency_key": "sample-user-message-42-task-7",
  "command": "task.complete",
  "target_id": "task-example-7",
  "expected_revision": 3,
  "payload": {"completion_note": "示例：用户声明已完成", "evidence_refs": []}
}
```

用户完成声明是一个明确证据来源，不能伪装外部验证。高风险或需独立验收的对象可变为ready_to_close。expected_revision不匹配返回REVISION_CONFLICT并给出可安全展示的新状态；不能无声last-write-wins。

`action.approve`必须携带与批准界面/认证用户行为绑定的consent receipt。服务端验证receipt、操作者、ActionRequest revision与payload digest。模型生成一个approval字符串、转发别人“同意”的邮件均不能批准外发。Schema只校验形状，授权真实性由服务器检查。

## 4. Candidate与晋升

Candidate持久保存source event/version、target kind、提议字段、证据引用、处理run、模型绑定和状态。accepted candidate不自动等于业务写入成功；promotion result保存业务revision与事务outbox ID。

至少校验：引用真实存在；主体可读；证据支持所述字段；时间精度保留；用户/课程绑定明确；来源authority适用；源version仍有效；用户近期修订未被覆盖；不从同学提议推断官方deadline。JSON有效只通过schema步骤。

允许状态：pending_validation、needs_resolution、rejected、promoted、superseded。拒绝保留类别和证据，不写到正式任务。多读共识是模型策略，不能把两次相关误读当独立事实检验。

## 5. ActionRequest与执行回执

规范记录由服务端生成：action_id、revision、actor_id、action_type、target_ref、risk_class、payload_digest、status、approval/grant引用、valid_until、idempotency_key、外部稳定ID、attempt、receipt等。

状态：draft→awaiting_approval或queued→claimed→applied_unverified→verified。异常为retry_wait、auth_required、unknown_effect、conflict、failed。cancelled只表示明确取消尚未发生的执行或已验证补偿，不表示任意现实动作可撤回。

claim在短事务内生成lease_token和expires_at；提交结果必须带有效token和目标revision。网络调用在事务外。重试前判断副作用：Google按稳定event ID回读，已发邮件按可靠provider记录核实；找不到可靠回读路径则保留unknown_effect并停止自动重复发送。

P0仍要字段/权限/版本校验。P1严格限owned专用投影，不能借attendees产生对外邀请。P2批准绑定目标、正文、附件、数据范围和expiry。P3不被日常预授权覆盖。controller不能用“内部修复”类别绕过生产删除/敏感外发。

## 6. 内部事件与耐久队列

内部change envelope：event_id、schema_version、event_type、aggregate_id、aggregate_revision、occurred_at、recorded_at、scope、causation_id、correlation_id、evidence_refs、最小payload。

业务修订与outbox同事务。消费者用event_id/aggregate_revision去重；迟到旧版本不能推翻新修订；任何重建只重算投影，不重新外发。失败进入retry_wait/dead_letter并保留原因。

NOTIFY只传job/asset的无敏感标识或wake提示。listener先完成LISTEN，再drain，再进入等待；连接恢复同样处理。丢唤醒不丢持久行。行的存在不保证exactly-once执行，claim、幂等与receipt共同约束重复。

## 7. 日程快照与提交

Planner输入是只读快照：任务revision集合、固定事件revision集合、policy_version、授权作用域、容量窗口、教学日历、明确估时及缺口。

Plan output持久记录snapshot revision、blocks、unmet_work、assumptions、capacity_summary、solver_status。输出由另一个确定性validator逐一检查：不挪fixed/pin/已开始块、不越保护窗口、不凭空改deadline、不重叠、估计与实际分离。validator通过且input_revision仍相同才接受并写outbox。

solver UNKNOWN不当作INFEASIBLE；超时可能已有部分可行安排，必须报告求解状态和未覆盖部分。已接受计划保留审计，未接受候选计划不能投影到正式日历。

## 8. Health与功能聚合

Probe负责观测，返回component_id、observed_at、valid_until、health、reason_code、checks、evidence_refs和probe_version。checks含pass/fail/unknown/not_applicable、测量值与单位；严禁包含密钥、医疗/财务正文和用户群聊全文。

Health Engine检查时效和依赖，按如下顺序计算：

1. 未部署/disabled/retired以grey展示，仍记录真正配置和原始观测；maintenance显示维护原因与到期，不擦历史故障。
2. 已启用组件过期或无法取得观测→unknown，显示yellow并写明观测不足，不能沿用green。
3. 每条依赖边有CORE/IMPORTANT/OPTIONAL及all_required/any_sufficient/quorum规则。生效范围和替代能力必须明确。
4. CORE不能满足所示能力的功能承诺→red；部分退化/重要依赖失败→yellow；可选异常不必把父级变红，但异常badge始终可见。
5. 卡片同时报告生命周期、实际部署、期望、检查时间、业务更新时间、验收有效期、功能覆盖。灰项不伪装事故，未实现关键子项不能被现有worker健康掩盖。

人工override有actor/reason/expiry/previous_value，只调整允许的维护、优先级或通知规则。手动标注不是新的端到端测试证据。Hermes诊断输出hypothesis与evidence、下一检查和runbook建议，不是原始健康值写接口。

## 9. Registry/Program契约

原需求ID AH-001..AH-112永久稳定；AH-037 lifecycle=DEPRECATED的用户决定已明确，但actual_activation待执行回读。新的组合能力有独立V4 ID并回指原要求，不能改编号使历史报告断链。

能力保存implementation_status、verification_status、desired_state、bound_components、dependency_edges、acceptance_refs。Program工作包有depends_on、write_scope、resource_lock、test_evidence、release_ref、rollback_ref和actor。计划中的acceptance不是通过证据。

接口与代码真实路径以REPO_MAP为准。执行时本包logical path映射到现有文件；共享契约更改须通过集成owner并通知受影响lane。

## 10. 错误与降级

|代码|处理|
|---|---|
|AUTH_REQUIRED|停止该来源访问/写入，保留已有状态并请求安全重新授权|
|NOT_AUTHORIZED|不返回被禁止数据，不可模型自行扩大scope|
|REVISION_CONFLICT|重新读取，必要时重算或请求用户解决真实冲突|
|SOURCE_GAP|返回覆盖缺口；不能声称该范围无更新|
|PROCESSING_PENDING|原始数据已在，语义/投影未完成；不返回假空|
|MODEL_CAPABILITY_UNVERIFIED|禁止将未探测的model绑定生产所需能力|
|QUOTA_BLOCKED|采集和可用读继续，模型jobs有界等待|
|UNKNOWN_EFFECT|可能发生外部副作用；先回读，无法核实不盲重发|
|REMOTE_DRIFT|保留外改diff和内外revision，等待协调，不自动多主覆盖|
|CAPACITY_BASELINE_MISSING|不把日历所有空白当可工作；声明未覆盖|
|OVER_CAPACITY|合法的业务结果，输出未安排工作；不是必然服务故障|
|PROBE_STALE|unknown/yellow；不继续沿用绿灯|
|RESTORE_EVIDENCE_MISSING|阻塞生产恢复能力的已验收声明|

Schema只验证输入形状，跨记录引用、时间先后、来源支持、权限、状态转移与幂等必须有程序测试。通过schema样例测试不表示系统业务测试通过。
