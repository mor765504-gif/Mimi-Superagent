# MM-PROCESS/1 processing authority

B05 blueprint (2026-10-18), fixed source baseline
`6c76c411d952a0bed7c3adf5e00d66accdb6f515`.
This is an adapter contract; the real Core issuer/revocation/release gate is
**not wired or accepted**. Synthetic authorities/providers prove local behavior only.

The trusted host supplies `processing_authority.begin(envelope, binding=...)`
returning `{ticket, binding, allowed_actions}`; `check(ticket=..., binding=...,
action=...)` and `release(ticket=..., binding=..., action='release')` must return
`{allowed: true}` explicitly. The decision must contain only the `allowed` key.
Missing ports/fields, mismatched grants or denial
fail closed, independently of MaterialReadGuard. `_processing_turn` is separate
from `_material_turn` and is never a principal or attempt source.

Binding: `contract='MM-PROCESS/1'`, `principal={owner,chat,profile,host,task}`
from trusted `owner_ref/chat_id/profile_ref/host_ref/task_ref`, complete
`material_ref`, `operation` (MCP tool), canonical `arguments_sha256`, trusted
`attempt_id` (start) / existing `options.job_ref` (resume), and `store_epoch`
from the current real MM operation. Allowed actions are an explicit subset of
`dispatch/resume/release`; no read-to-processing promotion or prefix grants.

Build: service authority adapter -> invocation wrapper of existing
`MMJobStore.for_invocation` -> MCP/ASR/vision. Keep claim-once, unknown reconciliation,
usage/artifact idempotency and recovery publication fences. Add immutable origin
binding to existing job metadata; never add another durable job/authority ledger.
Authority RPC runs outside JSON transactions. The real operation spans final ASR/vision
conversion/release; every dispatch, poll and release checks current authority.

Acceptance: causal negative tests first; then real MCP -> real ASR/vision -> disk store
with synthetic ports: one dispatch, same-job restart, missing/unknown no redispatch,
wrong bindings/actions denied, revoked cached/final results suppressed, epoch fence.
Video and arbitrary derived audio/image attempts remain unsupported at MCP.
PDF OCR uses only the exact host-issued sequential batch scopes in step ③;
there is no generic unguarded client fallback.
Rollback: remove this package's patch; preserve existing disk jobs/control state.

## Local adapter contract

The MCP transport removes both reserved envelopes before validating model
arguments. The tool schemas never accept host principals, provider configuration,
attempt IDs or epochs. The processing envelope must be a nonempty object; its
opaque issuer proof is verified by the trusted port, not by this adapter.
A ticket is a nonempty opaque string. Begin must return exactly the three grant
fields above, with the complete binding equal to the requested JSON value and
an explicit, duplicate-free action list. No wildcard, extra binding field, read
action, truthy `1`, missing decision or RPC error grants permission. Grant/ticket
and every RPC argument are invocation-local copies; grants are not saved to disk.
The port must implement current issuer validation, revocation and release;
returning a syntactically valid object is not evidence of a real Core decision.

Canonical arguments use sorted-key, compact UTF-8 JSON (`ensure_ascii=False`,
`allow_nan=False`), with omitted `options` normalized to `{}`. Envelopes are
excluded. A resume grant hashes the full resume arguments including `job_ref`.
Its disk-origin comparison removes only that selector, reconstructs the original
start hash and compares the immutable job identity in `processing_binding` saved
in the existing job metadata: principal, original material, operation, attempt and
options must match. The saved `store_epoch` remains immutable historical issuance
provenance; it is **not** the epoch of a fresh resume grant. A known job may resume
after a legitimate snapshot/restore/reconcile lifecycle using a fresh explicit
grant bound to the real current operation epoch. Old grants, live callbacks and
publication epochs still fail full current-epoch checks; historical metadata is
never rewritten to make them current. Jobs without that metadata are denied;
this package does not migrate/adopt old jobs or authorize a replacement attempt.
A fresh host invocation ID may differ on resume; the selected existing job ID
is used only after disk binding checks. Trusted task/principal must remain the
same: a model-selected job ID cannot restore the principal from disk.

`ProcessingJobStore` accepts the existing `production.MMJobStore` or its exact
material-bound `BoundMMJobStore` composition, installs its own release callback
through `for_invocation`, and opens a real operation before admission. An old
bound store's permissive callback cannot bypass the new check. The unchanged
`JobRunner` still rejects raw stores used directly. The adapter reuses the open
operation for runner start/resume scopes and rejects arbitrary nested/child attempts.
The step ③ PDF parent closes before each independently issued child operation.
Every current dispatch/claim and resume/poll/fetch is rechecked, including cached
resume. The narrow `ProcessingClient` has no generic attribute fallback; request
and submit require the exact ASR task/attempt/options/category/model scope.
Vision and PDF OCR requests have separate exact validators (steps ②/③);
their submit/poll/fetch methods are denied. ASR poll requires the existing provider job ID. Material extraction to a child is
rejected before media tooling. Original wav/mp3/flac/ogg ASR is supported;
m4a/aac/video extraction and video remain unsupported through this MCP contract.
Native document reading remains local and requires no processing grant. Standalone
vision remains outside this entry point. PDF has no direct provider fallback: an
explicit PDFProcessing scope is required even when pdf_ocr_enabled is true.

`release_result` delegates to the existing production publication fence inside
the real operation. Current `check(action='release')` and `release` both must allow;
the final converted ASR/vision/PDF result is checked again before MCP projection. The release
port must tolerate repeated checks/releases of this invocation (runner results,
polls and final conversion); release is a current publication decision, not a
one-shot lease disposal. JSON state transactions are closed before any authority
RPC; only the real lifecycle/attempt lease spans external work. Existing claim,
usage/artifact idempotency and recovery state remain authoritative. Missing and
unknown rows never imply permission to resubmit, even after disk data loss.

## Remaining real gate

I0/T0 must wire a trusted host `processing_authority` with actual Core issuance,
current revocation and result release, and trusted `profile_ref`, `host_ref` and
stable task/principal context. Start attempts still require the existing host-side
MM recovery issuance (`authorize_attempt`); this adapter never issues them.
The production host now has the narrow trusted-context/broker-client injection
described below. The old parameterless factory does not manufacture native
processing identity. Until the native context and real issuer ports are supplied,
processing fails closed; a local synthetic PASS does **not** pass
real Core acceptance, provider acceptance, deployment or end-user acceptance.
No shared Core, School broker/runtime/turn_auth/ingress, runner, registry, admin
or backup source is changed. Production edits are restricted to trusted host
identity configuration and the processing broker client; MM recovery, original
material handling and provider routes remain unchanged.


## D-MM1 production broker client

`production.ProcessingBrokerAuthority` uses exactly:

```python
BrokerClient.call_sync('processing_begin', {'envelope': envelope, 'binding': binding}, {})
BrokerClient.call_sync('processing_check', {'ticket': ticket, 'binding': binding, 'action': action}, {})
BrokerClient.call_sync('processing_release', {'ticket': ticket, 'binding': binding, 'action': 'release'}, {})
```

The outer credential is empty. The independent native signed envelope is
`{payload, credential}`, with:

```text
payload = {
  binding: <full MM-PROCESS/1 binding, using material_ref>,
  allowed_actions: <explicit subset of dispatch/resume/release>,
  consent: {
    kind: explicit_processing_approval,
    event_id: <actual native approval event>,
    action: <exact binding.operation>
  }
}
signature purpose = processing_issue
```

This client checks the shape, exact binding, frozen operation, consent shape and
non-widening action subset; it forwards the signed credential unchanged. It does
not sign, verify a MAC, establish that an event actually happened or issue a
recovery dispatch claim. B07 owns native signing and authenticated event provenance;
I0 owns the independent Core issuer/current check/revoke/release. Neither read nor
upload consent, a model-provided credential nor a nonempty event string is itself
processing authorization. Broker replies must provide `status='ok', data=<object>`;
denial/unavailability/malformed replies and transport failures fail closed.

## Trusted native context and actual ASR caller

The host-owned JSON projection must provide `owner`, `chat`, `profile_ref`,
`host_ref`, an absolute `processing_authority_broker` path and the existing blob/MM
control-root configuration. `task_ref` in that configuration is an optional extra
constraint; it cannot override a different native task. Each processing invocation
must also come through a trusted native caller, for example:

```python
identity = ProcessingHostContext(
    owner_ref=authenticated_owner, chat_id=authenticated_chat,
    profile_ref=authenticated_profile, host_ref=authenticated_host,
    task_ref=verified_native_task, attempt_id=verified_native_attempt)
ctx = load_host_context(processing_context=identity)
arguments = {'material_ref': ref.to_dict(), 'options': options,
             '_processing_turn': independently_signed_native_envelope}
if ctx['material_authority_required']:
    arguments['_material_turn'] = independent_current_read_envelope
result = call_tool('transcribe_audio', arguments, host_ctx=ctx)
```

`ProcessingHostContext` is a frozen trusted-code input, **not** a verification
receipt or authority grant. The factory has no envelope/model argument and never
copies identity out of unsigned payloads. It checks owner/chat/profile/host against
the host projection and preserves explicit task/attempt instead of the legacy
random IDs. Production clients/binding continue through the existing host path;
this package does not choose a provider or read credentials. Start dispatch still
requires existing trusted recovery issuance. With no native context, the factory
keeps legacy random IDs for local read flows and supplies no processing authority.
Missing/mismatched context, host identities or broker path cannot open processing.

For resume, `options.job_ref` selects the existing attempt; disk metadata and the
fresh signed binding must match it. Native principal/task stay stable; the grant's
arguments hash includes that job selector, and its epoch must equal the real
current operation epoch. Historical `processing_binding.store_epoch` is retained
as provenance across legitimate snapshot/restore/reconcile, never copied into the
fresh grant. Stale signed envelopes/callbacks remain rejected. A fresh grant can
poll a known remote job; unknown/missing attempts only reconcile and cannot create
a replacement dispatch.

The existing environment entry is a parameterless factory. B07 must supply the
trusted invocation to the API above, or a deployment-owned parameterless wrapper
that calls it from authenticated/verified native context. There is intentionally
no shared mutable “current identity” slot, model-argument extraction or static
random-ID workaround. Where the read gate is required, its independently verified
identity must agree with the processing principal/task; read permission remains
read-only.

Pending integration: I0/B07 must implement the three frozen broker operations,
independent `processing_issue` signature/event validation and current Core decisions,
and B07 must add processing-specific response validation to the shared
`BrokerClient` (including needs_authorization/unavailable); its present generic
response branch does not fully support these routes. T1 owns real host socket
verification. Local tests use mocked BrokerClient responses and synthetic providers;
no socket bind, real native signature, real issuer, provider call or deployment is
claimed by this package.


## 第①步：冻结的 operation 与绑定对象（2026-10-19）

唯一授权端口是 `service.ProcessingAuthority`，宿主 broker client 是
`production.ProcessingBrokerAuthority`。binding 顶层字段**精确**为
`{contract, principal, material_ref, operation, arguments_sha256, attempt_id, store_epoch}`；
`principal` 精确为 `{owner,chat,profile,host,task}`，`contract='MM-PROCESS/1'`。
完整 MaterialRef 为 `{source_ref,revision,sha256,mime,original_name,blob_ref,fetched_at,locators,kind}`。
grant 仍精确为 `{ticket,binding,allowed_actions}`，decision 仍精确为 `{allowed:true}`。
PID、deadline 不增加到这些结构中。read/upload 票据不能签发 processing 权限。

operation 仅接受以下三个完整工具名，不接受 asr/ocr 别名、前缀或通配符。
`consent.action` 必须逐字等于本次 `binding.operation`，ASR 票据不可转用于其他操作。
下表是签发及未来调用方必须遵守的范围，不表示三条 provider 调用方已全部接通。

| operation | 独立宿主明确签发的 allowed_actions | 必须绑定的对象 |
|---|---|---|
| `transcribe_audio` | start 为 dispatch+release，需轮询时另加 resume；续接为 resume+release | 原始音频、完整规范化 MCP 参数、既有精确 attempt；ASR 原有行为不变 |
| `inspect_visual` | start 为 dispatch+release；恢复缓存为 resume+release，禁止重发 | 原始图像、question/options、精确 attempt；同步 UNKNOWN 无远端 ID 只能对账 |
| `parse_document` | PDF OCR 每批 start 为 dispatch+release；恢复为 resume+release；父汇总仅 release | 原始 PDF、精确派生页批次、独立 child attempt；父授权不自动下放 |

`parse_document` 的 processing operation **只指 PDF provider OCR 分支**；原生本地解析不需要
processing grant。vision/PDF 接线分属第②③步；第②步接通 vision 后，MCP 仍关闭 PDF provider 分支；原生
PDF 解析保持可用。第①步只扩展 binding/consent 校验及合同，未加入 vision task 校验器、
PDF 批次签发器或新的 provider 入口。

ASR/vision 的 `arguments_sha256` 是完整规范化 MCP 参数的 canonical JSON 摘要。
PDF 子 grant 的规范参数固定为：

```text
{
  mcp_arguments: <完整规范化 MCP 参数，包括 material_ref/options>,
  processing_input: {
    parent_attempt_id: <可信父 attempt>,
    batch_index: <精确批次序号>,
    pages: [{page: <页号>, sha256: <实际发送 PNG 字节的 SHA256>}],
    raster: {dpi: <实际 DPI>, max_pixels: <实际像素上限>}
  }
}
```

整个对象进入既有 `arguments_sha256`，顶层 `material_ref` 始终保留完整原始 PDF。
不得伪造 `kind=derived`。宿主须为每批签发精确 child attempt/envelope，在现有 job metadata
保存不可变父子关系与页清单；字符串拼接 child ID 不构成授权。页号、PNG 摘要、批次、
父 attempt、raster 或 MCP 参数变化都需独立精确 grant。第③步须把此规则同时接到
签发端与真实调用验证端；本步测试仅证明摘要绑定和替换拒绝，不证明实际 PDF 栅格/发送。
逐批独立 operation 顺序执行，汇总前 fresh 父 release；不得打开任意嵌套 operation。

## 第②步：inspect_visual 同步生命周期（2026-10-19）

MCP `inspect_visual` 与 ASR 共用唯一 `ProcessingAuthority`、独立
`_processing_turn` 和真实 `ProcessingJobStore(..., 'inspect_visual', ...)` operation。
read guard 的 task 必须与可信 processing task 相同，不能从 read binding 补齐或覆盖。
缺端口、缺 processing envelope、ASR grant、read-only actions 或精确绑定不匹配时
零 provider I/O，返回 unavailable/needs_authorization。

`ProcessingClient._task` 按 operation 分派；vision 只接受精确 task 字段
`{task_ref,attempt_id,model_id,data_category,options,payload}`。model 必须等于
宿主 `visual_model_id`，binding 必须等于宿主配置；options 去除恢复选择器 `job_ref`
后逐值匹配。payload 精确匹配 system 指令/options、user question、受控原始图像的
inline MIME/base64 字节、宿主 `max_output_tokens` 和 JSON response_format。
验证器重新受控读取原图并校验摘要；不接受任意 URL、额外属性、子 attempt 或异步方法。
ASR 验证器不用于 vision，也不增加通用属性转发。

真实 vision 经既有 `JobRunner` 同步 start/resume：一次 durable claim，发送前持久
UNKNOWN/submitting，usage/artifact 仍由原 runner/store 幂等写入。缺失或 UNKNOWN
无远端 ID 只对账，不重发；vision 不 poll/fetch。恢复仍需同一材料、question/options、
principal/attempt、当前 epoch 的 fresh grant，并核对磁盘 model/provider/category/options。
`options.job_ref` 仅用于选择已有 job，不传入 provider options。未提供该选择器但同 attempt
已存在时也恢复已有行，不能第二次 claim。转换后的最终 CapabilityResult 由 MCP 再经
`release_final` 检查当前授权与 production publication fence，撤权时不发布 data、
evidence/usage refs。已有私有磁盘 job/artifact 保留供恢复，不因拒绝发布而删除。

Standalone vision API 保留原行为；它不是 MCP 授权入口。MCP 不存在绕过 ProcessingClient
而直接调用 vision 的分支。视频帧/派生图像及 `analyze_video` 仍不可用；本步不接 PDF OCR，
不证明真实 native 签发、Core、broker socket、provider 或部署。

## Invocation 的 PID、期限与一次领取

可信宿主配置 `processing_grant_ttl_s`，缺省 **600 秒**；仅接受有限的正 int/float，
上限 3600 秒，bool/字符串/null/非有限值/非正值均拒绝。配置来自宿主 JSON 或可信 ctx，
不从模型参数、信封或 grant 提取。`_processing_host_ports` 将配置注入 broker 与 ctx。

`production.ProcessingBrokerAuthority._Lifetime` 在创建时记录 PID 和 `time.monotonic()+ttl`。
`ProcessingBrokerAuthority` 记录宿主 client 的期限；`ProcessingAuthority` 同时保护
包括合成/注入端口在内的 invocation。每次 begin/check/release 的 RPC **前后**均检查：
跨 PID 或 `now >= deadline` 拒绝；等待 issuer 导致到期也不能接受返回值。两者同时存在时
以较早到期者为界，包装 client 不会延长宿主期限。这些值只驻内存、不落盘、不跨进程传递。
重启须 fresh begin；本地期限不替代独立 issuer 对期限、撤销、签发证明的当前校验。

`ProcessingJobStore.claim_dispatch` 在底层 claim 调用**之前**置
`_dispatch_consumed=True`，异常也不清除；同 invocation 再次 claim 明确拒绝。
只有底层 claim 正常返回后才置 `_dispatch_claimed=True`；不确定时 provider scope 拒绝发送，
交现有恢复流程。`check(dispatch)` 可重复调用，不消费资格或计作发送。

持久顺序保持原有 **claim_dispatch → unknown/phase=submitting → provider_call → request/submit**。
不增加第二账本，也不修改 MMRecoveryGuard。claim 与 job create 是两次既有提交；
中间进程退出或丢失 acknowledgement 后，原控制记录仍阻止重启重发。
missing/UNKNOWN 无远端 ID 只对账。领取后撤销会阻断 provider，领取资格不回退。
running/UNKNOWN 可在当前 release 允许时发布真实进度；进度不能冒充完成产物。
缓存/完成状态也必须通过当前 resume/release，不能绕过撤销。

## 与 #322 的合并依据

吸收 #322 的逐维身份/材料/operation/attempt/epoch 绑定、read 不晋升 processing、
当前撤销、进程绑定、期限、一次预留、预留异常不重试、预留后撤销、UNKNOWN 只对账与
完成结果仍需当前授权的语义。A 的完整 principal/material、参数摘要和合同版本更精确，
不新增 B 的 task/source/hash 顶层别名。PID/期限属于 invocation 有效性，不属于业务 binding。

不保留独立四回调模块：授权职责已由唯一 ProcessingAuthority/broker client 承接，
持久 reserve/status 已由 MMJobStore/现有恢复机制承接；再保留一份会形成双端口和第二账本。
旧的“UNKNOWN 一律不能 release”断言按批准设计替换为“合法进度可发布，但不能冒充完成产物”。
原测试名称未实际覆盖 changed attempt，本次补入；另补 claim 已落盘后真实进程退出、
新磁盘 store 零发送，以及 claim 异常后同 invocation 拒绝再尝试/发送。

下表旧名及新名均省略 `test_` 前缀；新名统一加 `egress_` 保留可追溯性。
A=`adapters/multimodal/tests/test_processing_authority.py`，
H=`adapters/multimodal/tests/test_processing_host.py`，R=`adapters/multimodal/tests/test_recovery.py`。

| #322 原测试 | 去向 | 新测试 |
|---|---|---|
| one_durable_dispatch_then_read_only_reconciliation_and_bound_release | A | egress_one_durable_dispatch_then_read_only_reconciliation_and_bound_release |
| read_ticket_does_not_grant_egress_and_no_reservation_occurs | A | egress_read_ticket_does_not_grant_egress_and_no_reservation_occurs |
| exact_identity_operation_and_store_epoch_are_bound | A | egress_exact_identity_operation_and_store_epoch_are_bound |
| current_revocation_denies_resume_and_result_release | A | egress_current_revocation_denies_resume_and_result_release |
| old_attempt_and_expired_or_revoked_ticket_refuse | H | egress_old_attempt_and_expired_or_revoked_ticket_refuse |
| revocation_during_durable_reservation_denies_provider_dispatch | R | egress_revocation_during_durable_reservation_denies_provider_dispatch |
| unknown_reservation_failure_not_retried | R | egress_unknown_reservation_failure_not_retried |
| forked_process_and_invalid_claims_fail_closed | H | egress_forked_process_and_invalid_claims_fail_closed |

以上是离线合成授权/provider 加真实磁盘生命周期的覆盖；不证明 native 签名、Core issuer、
真实 broker socket、真实 provider、部署或用户验收。原合同的剩余真实 gate 继续有效。


## 第③步：parse_document 的 PDF OCR 批次生命周期（2026-10-19）

MCP 先走既有原生解析；仅发现 PDF `needs_ocr` 才进入 `PDFProcessing`。
任何非空原生文本页（包括短文本）均不栅格化、不发送。纯原生解析不 begin
processing，也不以 processing principal/task 替换 read task。OCR 入口另检查
read task 与可信 processing task 一致。缺端口、信封、父 grant、签发回调或必要
宿主持久端口时，在栅格化前拒绝；扫描页保留 unavailable + needs_ocr。

宿主注入的 **签发回调** 为 `processing_pdf_batch_issuer(**kwargs)`；它不是第二个
授权检查端口，返回值仍须经同一个 `service.ProcessingAuthority` begin/check/release：

```text
kwargs = {
  material_ref: <完整原始 PDF>, arguments: <上文冻结的 PDF 子规范参数>,
  parent_attempt_id: <可信父 attempt>, batch_index: <从 0 起的精确批次>,
  attempt_id: <已有 manifest 的 child ID；首次为 null>,
  store_epoch: <真实当前 parent operation epoch>
}
return = {attempt_id: <可信宿主签发的非空 child ID>, envelope: <独立 signed envelope>}
```

宿主负责既有 recovery `authorize_attempt` 及独立 processing 签发，不能只返回拼接
字符串；未签 recovery claim 或未获精确 child grant 都零发送。恢复回调必须返回同一
child ID 与当前完整参数的 fresh envelope；不得替换 ID、复用父 ID或复用另一批 ID。
回调自行基于既有 job/claim 状态签发 dispatch+release 或 resume+release；父仅需 release。
适配器不实现 native 签名、Core issuer 或宿主回调的生产安装。

首次发送前，在既有 MMJobStore 的父 job metadata 冻结 `pdf_batches`，每项精确为
`{attempt_id, processing_input}`；child job 同时保存不可变 `processing_input` 和
`processing_binding`。其中 `processing_input` 就是上文的 parent_attempt_id、batch_index、
页号/实际 PNG SHA256 和 raster；所有 metadata 的 material_ref 仍为原始 PDF。
不保存 envelope/ticket，不新增文件账本。栅格失败页以显式 gap 保留；整批栅格失败
记录空 pages/空 child ID，不会发送；重启若栅格结果或清单变化则拒绝，需新授权尝试。

每批最多三页，按 batch_index 顺序执行，parent scope 与 child scope 不嵌套。
每批使用原 JobRunner：dispatch claim → UNKNOWN/submitting 持久预留 → 一次 request →
usage/artifact 幂等归档。ProcessingClient 在请求前受控重读原 PDF，并精确校验页标签、
实际出站 PNG 字节摘要、固定 qwen3-vl-plus model、完整 prompt/options/max_tokens/format。
异步方法拒绝。恢复时规范参数包含本次 MCP job_ref，磁盘 origin 比较仅移除该选择器；
完整已完成批只读缓存，UNKNOWN/丢失 receipt 无论如何不重发且不越过该不确定批。

文档结果含父 job_ref；未覆盖页、栅格/输出/归档/usage gap 均使 complete=false/partial，
不把进度当成完成。完成转换及 EvidenceItem 构造后重新 begin 父 grant，以当前 release
和现有 production publication epoch fence 检查汇总。撤权时不向 MCP 发布 data、
evidence_refs 或 usage_refs；既有私有子批缓存/归档保留供恢复，拒绝发布不删除它们。
这里的合成测试不证明 native 签发、真实 Core/broker/provider 或部署验收。
