# U10 attempt4 — exact normal-profile host signing/verification contract

This closes the a3 school-only construction limitation. It does not claim I0
shared composition or final candidate acceptance. The a3 source/task/attempt,
explicit consent, revoke, expiry, original-byte and recovery contracts remain.
Only the two runtime files below change from the supplied a4 baseline.

## Trusted construction, before serving requests

`TurnSigner` and `TurnVerifier` in `adapters.secretary_school.turn_auth` now
accept keyword-only `profile`. Omitting it still binds exactly
`secretary-school`. There is no wildcard, prefix, profile relabelling, owner/chat
rewrite or change to the envelope, HMAC, purpose/hash, TTL or consumed nonce.

For each **already host-configured and currently native-owned** exact scope,
I0 supplies existing key/signers through its trusted bootstrap. Equivalent
constructor mapping (not a request endpoint):

```python
owner = canonical([native_principal, native_profile])  # Core compact JSON string
signer = TurnSigner(existing_host_key, owner=owner, chat=native_session_id,
                    profile=native_profile, clock=shared_native_clock)
verifier = TurnVerifier(existing_host_key, owner=owner, chat=native_session_id,
                        profile=native_profile, clock=shared_native_clock)
# Existing instances belong to the host's exact (owner, session, profile) mapping.
# Return those same verifier instances on every lookup, retaining nonce caches.
```

Here `canonical` is the existing string helper from
`assisthub_core.material_authority`, not the bytes helper in turn_auth. The
runtime additions never load/generate keys or key files. The example describes
binding the key already supplied by the trusted host; it does not authorize
loading new keys/config, or constructing signers on browser/model demand.

I0 must provide the following **current native host ports**:

- `selector_for(identity)`: trusted principal/profile-to-host selector mapping;
  reject unregistered/revoked mappings. Never take a browser selector.
- `identity_for(selector)`: current authenticated principal/profile and current
  native `allowed_sessions` using `NativeSessionOwnership.sessions`, including
  native revocation. Do not cache/snapshot membership.
- `signer_for_scope(owner, chat, profile)` and
  `verifier_for(owner, chat, profile)`: consult the same trusted exact host
  registration, its revocation flag and current native session ownership. Return
  an existing matching signer/verifier only when all match, otherwise `None`.
  Do not create/register a scope from these arguments or a credential event.
  No wildcard or fallback-to-school selection. Verifiers use the **same callable
  clock object** as the Core router below.
- `native_context(identity, persisted_row)`: the unchanged a3 exact native MM
  host/store/root/task/attempt/provider ports. The persisted row's session,
  original and task/attempt remain authoritative; no remapping is permitted.

The new `NativeASRScopeVerifier` derives source enrollment's requested scope
from `identity_for(selection.selector)` plus current owned session membership.
For read/revoke/processing it derives an exact lookup tuple from the payload
binding. This tuple is only a lookup request: the trusted resolver must approve
it before the existing exact verifier verifies the real signature/event. The
credential's unverified owner/profile/session is **never** used for selection.
The existing Core delegate then re-reads original bytes, stored task/attempt,
current native identity and held source exactly as in a3.

Install the router at the **one existing CoreServiceHost construction point**:

```python
from deploy.mimi_cli.ui26_asr_authority import NativeASRAuthority, NativeASRScopeVerifier

verifier = NativeASRScopeVerifier(identity_for=current_native_identity_for_selector,
    verifier_for=current_exact_host_verifier, clock=shared_native_clock)
core_host = CoreServiceHost(existing_core_store, scopes=existing_core_scopes,
                           material_turn_verifier=verifier)
# Preserve all other existing host constructor ports.

authority = NativeASRAuthority(core_host, attachments,
    selector_for=trusted_selector_for_identity,
    identity_for=current_native_identity_for_selector,
    native_context=current_native_mm_context,
    signer_for_scope=current_exact_host_signer,
    material_broker=existing_private_broker_path)
```

Do not create a second Core authority, swap a live authority's verifier, or
replace the host clock. This narrow router admits only
`ui26_asr_source_issue`, `material_read` for `transcribe_audio`,
`material_revoke`, `processing_issue`/`processing_revoke` for `transcribe_audio`.
It does not route `material_issue`, manual issuance, arbitrary tools or other
processing operations. A host that combines other existing authority consumers
must have I0 compose its existing verifier routing with this finite ASR branch;
this worker does not change shared root/auth or invent a generic routing system.
Legacy consumers retain their existing school verifier and constructor behavior.

`signer_for_scope` receives the exact owner/session/profile obtained from the
validated persisted row/context, so two requests cannot accidentally select a
global last-selected session's signer. The old `signer_for(identity)` port
remains compatible for a3's single-scope host. Supply **exactly one** signer port.

Continue the a3 native binding:

```python
binding = dict(store=existing_mm_store,
               context_factory=authority.context, grants=authority.grants)
# NativeMMHost gets this binding under (native_principal, native_profile).
service = ASRService(core_host.store, attachments, native_mm_host.executor,
                     request_authority=authority.request)
```

Use the same actual MM guard for U09's registry **before upload**. Keep the a3
existing private BrokerServer/Client finite material/processing adapter and
trusted `material_authority/ui26_asr_issue` suboperation. I0 owns lifecycle,
shared composition/operation registration, middleware and migrations. Do not
reopen/bootstrap an existing recovery owner, persist grants, or replace native
read/processing gates. Mapping removal/revocation is rechecked by the Core
source snapshot even for cached check/release; revocation at provider return
withholds transcript/evidence.

## Bounded reproduction and acceptance handoff

From the staged candidate's U10 root, using an already available runtime:

```sh
PYTHONDONTWRITEBYTECODE=1 /path/to/existing/python tests/features/asr/check_attempt4.py \
  --python /path/to/existing/python \
  --output tests/features/asr/evidence/attempt4/new-candidate-check
```

The output directory must be new. Set `UI26_U10_ROOT`, `UI26_U09_ROOT`,
`UI26_I0_ROOT`, `UI26_NATIVE_ROOT` to explicit staged producers when needed.
`UI26_I0_HOST_SHA256` can pin the selected I0 module; otherwise the check captures
and pins that input at launch. The runner fingerprints consumed source inputs
before/after checks, records actual commands/exits and fails on producer drift.
No Git, SSH, install, external provider send, installed credential/config read
or production action occurs. Cross-machine execution belongs to C0.

Local proof: non-school profile `daily`, same principal, two separately created
and actually owned Hermes sessions `native-one`/`native-two`, mounted actual
U09/U10/native MM/Core verifier and private broker. They keep distinct original
MaterialRefs/task/attempts. The deterministic 10ms WAV, identity and key are
synthetic; only the provider is the fake I/O leaf. Native/Core reopen and MM
recovery fences reuse each original attempt, exactly two provider calls total.
This is isolated mounted-route evidence, not a human microphone/browser/login,
speech accuracy, real provider or deployed candidate claim. a3 school proof
stays historical and byte-preserved.

Required handoff gates: focused independent **gpt-6-luna high** review, I0 wiring
with its actual current native profile/session mapping, and C0's final real
candidate acceptance. No self-final acceptance or STATE edit. Rollback is a
scoped normal source revert, preserving all original bytes, persisted jobs,
attempts, MM/budget/artifacts, revocation state and historical reports/failures.
