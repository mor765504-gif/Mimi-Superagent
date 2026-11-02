# Capability contracts

`capability/v1` (`PROTOCOL_VERSION`, alias `protocol_version`), Python 3.11+, pure
stdlib. **不含客户端/状态库**：没有 API、网络调用、数据库或宿主状态存储。
权威语义：[expansion DESIGN §2](../../docs/plans/2026-10-03-mimi-expansion/DESIGN.md)。

七个契约为 `MaterialRef`, `EvidenceItem`, `EvidencePack`, `CapabilityResult`,
`ProviderJob`, `SourceProfile`, `MemoryProjection`；另含 `EngineeringRole`。
全部为 frozen dataclass，构造即校验，提供 `from_dict/to_dict/validate`。
JSON 必须显式提供所有字段（包括 null 字段），拒绝额外字段。内部嵌套字典/数组
冻结为只读 mapping/tuple；`to_dict()` 返回独立的 JSON 字典/数组。
未知标量用 null，不用空串；空数组表示无已知条目。

- `MaterialRef` 沿用 §2 字段，加必要区分字段 `kind=original|web_snapshot`。
  sha256 为 64 位 hex；内容已取得，因此 source_ref、hash、MIME、blob_ref、
  fetched_at 必填。revision/original_name 可 null。网页内容快照不是官方原件。
- `EvidenceItem.material_ref` 为完整 MaterialRef。八种 evidence_kind 为
  original/web_snapshot/transcript_raw/transcript_clean/translation/summary/ocr/derived；
  original/web_snapshot 必须与 material kind 一致。三个日期独立，不自动填充。
- `EvidencePack.coverage={status, scope}`，status=complete|partial|unknown，
  scope 为非空声明范围文本。complete 仅指该范围，missing_items 或未决 conflicts
  非空时不可 complete；本包不声称已核查任何实际来源。
- `CapabilityResult` 使用 DESIGN 八状态；ok 无 gaps，running 有 job_ref。
  empty 必须无缺口且 data 为 null/空数组/空对象，不能掩盖抓取失败。
- `ProviderJob` 六状态沿用 DESIGN；`may_resubmit(None)` 仅代表宿主确认从未提交。
  对已存在 job 只有 failed 返回 True，cancelled/succeeded/unknown/accepted/running
  全部 False。丢失响应或记录不可传 None，要用 unknown；是否重试仍由宿主审批/预算决定。
- `SourceProfile.official_urls` 仅为无用户密码的 HTTP(S) 入口，不证明已取回内容。
- `MemoryProjection.validity` 为 null/active/corrected/withdrawn/expired/unknown，
  只表达快照状态，不保存任务或授权。源引用与事实仍须宿主做 owner/scope 检查。
- 所有时间字段为有时区的 ISO-8601 字符串或 null；fetched_at 必填。
  SourceProfile.valid_from/valid_to 使用同一时间格式。

Locator 仅接受以下形状，额外字段一律拒绝：

| kind | 字段（除 kind） | 约束 |
|---|---|---|
| page | page | 从 1 开始整数 |
| paragraph | paragraph | 从 1 开始整数 |
| time_range | start_s, end_s | 有限非负秒数，end > start |
| bbox | x, y, width, height | 源图像像素，非负坐标，正尺寸 |
| table_cell | table, row, column | 从 1 开始整数 |
| dom_path | path | 已观察到的非空 DOM 路径 |

没有实际定位时 `EvidenceItem.locator=null`，`MaterialRef.locators=[]`。
校验器只校验结构，无法从一个正确格式的数字判断页码真假；提供方必须核对原件，
宿主不可直接信任模型生成的 locator。本包不推断或补造位置。

宿主绑定：`from_dict()` 仅接受可信 adapter/宿主数据，并不证明认证。
模型入口用 `strip_model_supplied_bindings()` 递归剥离 owner/owner_id/owner_ref、
chat/chat_id、task_ref、credential_ref、budget/paid_budget、permission/permissions、
account_ref、request_key、authorization/auth_scope。
`from_model_dict(payload, host_bindings=...)` 先剥离再注入顶层可信绑定；必需绑定
未由宿主补全则拒绝。嵌套引用由宿主重新绑定和范围验证，不从模型恢复账号。
剥离不等于授权，不做跨 owner 缓存或权限存储。

Core 投影使用 `to_core_semantics(result)`，返回
`make_tool_response(..., **projection)` 的参数子集；宿主提供已注册 tool、实际 as_of
及 freshness_s。不产生假的 Core receipt 或 request ID，不修改 Core。

| CapabilityResult.status | Core 工具 status | 说明 |
|---|---|---|
| ok | ok | 无缺口 |
| partial | unknown | 缺口保留，不能称成功 |
| empty | empty | 真正为空，无缺口 |
| unavailable | unavailable | 不可用原因保留 |
| needs_authorization | unavailable | 授权未具备 |
| running | unknown | pending_count=1，job_ref 保留 |
| failed | unavailable | 明确失败，不伪装为空 |
| unknown | unknown | 不推断成功/失败 |

原 CapabilityResult（含 usage/job/data）保留在 `data.capability_result`；Core
unavailable 要求 data=null，因此保留在 `error.capability_result`，error.code 保留
原失败分类。所有 gaps/evidence_refs 映射为 coverage_gaps/evidence。
Core socket 外层 ok=true 只代表返回业务结果；与业务成功不同。
测试实际调用现有 Core envelope 校验和 socket response 构造，未调用网络。

Moodle 映射：`moodle_evidence_ref_to_material_ref()` / `material_ref_to_moodle_evidence_ref()`。
[Moodle DESIGN](../../docs/plans/2026-10-03-moodle-gateway/DESIGN.md) 尚未固定 EvidenceRef
字段拼写；本包的 **共同字段 profile** 为 MaterialRef 的九个同名字段。
source_ref 直接复用 `{site_ref, account_ref, course_id, kind, object_id}` ObjectRef，
不造 ID。可额外输入 url、parser_version、cmid、module_instance_id；这些元数据
不属于 MaterialRef，反向仅投影共同字段，不是完整 EvidenceRef 的无损重建。
G0 必须保留原 EvidenceRef，包括去凭据 URL、解析版本与两个独立 ID。
本 profile 约定 kind=course_module 时 object_id 与 cmid 一致，kind=assignment
时与 module_instance_id 一致；有显式 ID 则检查，不跨 namespace 推断或互填。
网页快照必须显式 kind=web_snapshot；不从 MIME 猜测它是老师附件还是页面。
GatewayResult 具体定义位于 Moodle IMPLEMENTATION §4 G0：partial 对应 Core unknown，
login_required/denied 由 G4/I0 归为 needs_authorization，不能归为 empty。

`resolve_role(roles, wanted_role)` 只查同名角色；无记录、available!=True 或未核验
返回 unavailable。成功返回该记录；同名重复记录拒绝。绝不选择另一模型/渠道。
这里只保存合成可用性记录，不执行登录或探测；核验时间的新鲜度由宿主策略决定。

`fixtures/*.json` 都带 protocol_version，字段 snake_case，无真实课程/个人资料。
valid.json 每类型一个样例；invalid.json 是可供 Node 复用的非法/禁止操作用例，
operation=parse/moodle/resubmit/strip；moodle.json 含原件与网页快照共同字段样例。
unknown job 本身是合法记录，非法的是自动重发操作（expected_may_resubmit=false）。

在仓库根运行（测试文件及实现均留在本 checkout）：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/capability_contracts/tests -t . -v
```

接线交 I0：绑定认证 owner/chat/task/credential/budget，构造 Core envelope、注册工具，
将 get_context/upsert_context/close_context 适配为 MemoryProjection。
close_context 当前只历史化，真正撤回/删除传播及 revision 一致性须 I0/R2 验证；
此契约包不执行任何持久化、授权、收费任务提交或外部发送。
