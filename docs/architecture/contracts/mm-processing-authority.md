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
`MMJobStore.for_invocation` -> MCP/ASR. Keep claim-once, unknown reconciliation,
usage/artifact idempotency and recovery publication fences. Add immutable origin
binding to existing job metadata; never add another durable job/authority ledger.
Authority RPC runs outside JSON transactions. The real operation spans final ASR
conversion/release; every dispatch, poll and release checks current authority.

Acceptance: causal negative tests first; then real MCP -> real ASR -> disk store
with synthetic ports: one dispatch, same-job restart, missing/unknown no redispatch,
wrong bindings/actions denied, revoked cached/final results suppressed, epoch fence.
Direct vision/PDF/video and derived audio attempts are unsupported in this bounded
package and safely denied at MCP; there is no generic unguarded client fallback.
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
operation for runner start/resume scopes and rejects nested/child attempts.
Every current dispatch/claim and resume/poll/fetch is rechecked, including cached
resume. The narrow `ProcessingClient` has no generic attribute fallback; request
and submit require the exact ASR task/attempt/options/category/model scope, and
poll requires the existing provider job ID. Material extraction to a child is
rejected before media tooling. Original wav/mp3/flac/ogg ASR is supported;
m4a/aac/video extraction, vision/video and provider PDF OCR are not supported
through this MCP contract. Native document reading remains available with OCR
turned off and no provider client. Direct standalone vision/PDF APIs are unchanged
and are not processing-authority entry points delivered by this package.

`release_result` delegates to the existing production publication fence inside
the real operation. Current `check(action='release')` and `release` both must allow;
the final converted ASR result is checked again before MCP projection. The release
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
    action: transcribe_audio
  }
}
signature purpose = processing_issue
```

This client checks the shape, exact binding, ASR operation, consent shape and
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
