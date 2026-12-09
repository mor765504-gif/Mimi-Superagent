# U10 attempt3 — exact I0 native authority integration contract

Supersedes only the native browser-source authorization gap in INTEGRATION.md.
This is a wiring request, not a claim that the shared candidate is wired.

## Constructor and ownership

Use the **existing** CoreServiceHost/Store, U09 AttachmentMaterials and already
provisioned native MMJobStore. Before the first upload, U09's media registry
factory must reference that exact MM store's guard via NativeMMHost.registry_factory
or the existing recovery_registry_factory. Do not initialize/reopen a recovery
owner, copy materials or remap a MaterialRef/task/attempt.

Instantiate once per Core MaterialAuthority:

```python
authority = NativeASRAuthority(
    core_host, attachments,
    selector_for=trusted_selector_for_identity,
    identity_for=current_native_identity_for_selector,
    native_context=current_native_mm_context,
    signer_for=existing_native_signer_for_identity,
    material_broker=private_native_broker_path,
)
```

Import from `deploy.mimi_cli.ui26_asr_authority`. Ports are mandatory:

- `selector_for(identity)` maps trusted identity to a host-owned selector. No
  selector, owner, host, credential or grant comes from browser JSON.
- `identity_for(selector)` re-reads authenticated principal/profile and native
  session membership, including revocation. Do not snapshot allowed_sessions.
- `native_context(identity, persisted_row)` supplies exact owner/chat/profile/
  host/task/attempt, `blob_root`, the existing `job_store`, actual provider/
  binding, artifact sink and supported ASR limits. Owner is compact JSON
  `[principal,profile]`; task and attempt come unchanged from the persisted row.
  The callback must not issue grants, start another recovery owner or recurse
  into ASR. The helper supplies the real registry/audio/read/processing ports.
- `signer_for(identity)` supplies the **existing** trusted native signer paired
  with `core_host.material_authority.verifier`. No key loading/creation or
  browser signing API is introduced. The inspected TurnSigner/TurnVerifier
  supports `secretary-school`; this repair preserves that profile restriction.
  I0 must supply the actual supported signer/verifier for its chosen scope;
  other profiles are not implicitly authorized or tested as positives here.

Then supply to the existing NativeMMHost binding:

```python
binding = dict(store=existing_mm_store,
               context_factory=authority.context,
               grants=authority.grants)
service = ASRService(core_host.store, attachments, native_mm_host.executor,
                     request_authority=authority.request)
```

`request_authority` is essential: ASRService invokes it on authenticated submit/
resume after loading the durable job, before claiming dispatch. The current I0
compose() only passes three arguments to ASRService; **I0 must wire this keyword**.
Do not wrap upload, original-read, prepare or jobs as processing consent.
`NativeASRExecutor` itself and its native parser/read/processing gates are reused.

## Existing broker and finite operation contract

Point `material_broker` to the existing private broker connected to this same
Core authority, or have I0 start its existing `BrokerServer(path, authority,
school_uid=actual_host_uid)` using the helper's finite adapter. The latter is
the tested in-process composition. It uses the real BrokerServer/Client,
MaterialReadGuard and ProcessingBrokerAuthority, including UID and payload
checks. Do not replace a running school broker. Start/stop belongs to I0/C0's
runtime lifecycle; stop the broker and close the helper before closing Core.

Only existing `material_begin/check/release` and
`processing_begin/check/release` are forwarded by this adapter, with empty outer
credential and the existing signed inner envelopes. `material_source`, issuance,
selectors and arbitrary Core operations are unavailable there.

New trusted-only Core suboperation: `material_authority/ui26_asr_issue` with
`{payload:{challenge,selection},credential}`; signature purpose is
`ui26_asr_source_issue`. Selection contains exact host selector, session,
request_key, stored task/attempt, host, store_id/epoch, original MaterialRef and
options. The helper alone calls it on its held source. The allocated
MaterialAuthority registration/delegation implements it. I0 owns any required
shared operation registration; no generic MCP/model/public issuance endpoint,
service_host, protocol or shared registry was edited by U10.

Core independently re-reads U09 lookup/original and U10 job, verifies bytes,
current native membership, exact registry owner/root/guard and READY MM epoch.
Its existing lock, source/grant/ticket tables, verifier and revoke/disconnect
fences remain authoritative. `processing_authority.py` is unchanged: its held
source gate still runs. A narrow delegate also pins this source's processing
binding to its exact task, attempt, host, epoch, original and options.

## Consent, renewal and recovery

Authenticated `submit` is the separate explicit processing approval event.
Read enrollment and processing approval have distinct event IDs/purposes.
Automatic resume requires the held current source and never invents approval.
Expiry or a legitimate recovery epoch change blocks automatic resume. A fresh
explicit submit may renew an active same-store source, preserving exact
original/task/attempt and incrementing generation. It cannot renew revocation.
Signed wall time and a monotonic deadline both fence consent; once observed,
expiry stays terminal across wall-clock rollback until new explicit consent.
The existing durable dispatched claim makes every repeated submit resume-only;
UNKNOWN and ambiguous sends cannot be replayed.

Successful native processing revoke also revokes this browser source through
the existing active/generation fence, preventing automatic re-signing of the
remembered approval. Material revoke, EOF, changed owner/profile/session/source/
job/host/store and stale generation deny publication. No bearer grants persist.

After process/Core recreation no volatile grant is restored. Jobs lists contain
references/status only. New explicit consent can read the original completed
attempt; it does not create a new attempt or send provider work again.

## C0 / Luna reproduction

Use an existing Python environment with the pinned Hermes SessionDB dependencies:

```sh
PYTHONDONTWRITEBYTECODE=1 python tests/features/asr/check_attempt3.py \
  --python /path/to/existing/python \
  --output tests/features/asr/evidence/attempt3/new-candidate-check
```

The output directory must be new, preserving previous runs. For an integrated
candidate set `UI26_U10_ROOT`, `UI26_U09_ROOT`, `UI26_I0_ROOT` to the staged lab
root, and `UI26_NATIVE_ROOT` to its explicit pinned Hermes source. Scripts never
SSH, install, use Git, submit real audio, load keys or send provider requests.
The native test uses isolated account/session/Core/MM state, actual signatures
from an in-memory test key and a fake provider; it does not establish human
microphone/consent, speech accuracy, real provider credentials/billing or final
browser/live acceptance. This test's refresh is actual mounted jobs/resume
route dispatch, not a new CDP/browser observation.

Run the copied script from the staged candidate with its companion backend
files. `UI26_I0_HOST_SHA256` can pin the selected I0 module; direct producer
bytes are fingerprinted at load and checked again at suite teardown. A producer
edit during the check fails the check instead of silently changing its input.

C0 must collect exact heads/content hashes, wire the shared composition, schedule
independent **gpt-6-luna high** review, then run the final real candidate. U01a4
draft integration was optional and is not newly claimed here. There is no second
chat sender. Rollback is a scoped source revert preserving all original bytes,
Core jobs, MM attempts/artifacts/budget, revocation state and prior evidence.
