# U10 attempt5 — C0's bounded real ASR canary contract

This is a test-owned adapter, not production configuration or final acceptance.
Read `U10-a5.md` and `evidence/attempt5/selected-inputs.json` with this contract.
Ownership follows `deploy/hermes/MULTIMODAL-OWNERSHIP.md`: school multimodal was
retired October 15; default Mimi owns the existing Bailian account/ledger.
Historical `school:` binding identifiers remain unchanged compatibility values.

## Entry and evidence boundary

`attempt5/live_candidate.py:LiveASRCandidate(new_state, provider_factory)` uses
the documented I0 ASRCandidate ports, actual native SessionDB/ownership,
NativeASRScopeVerifier/NativeASRAuthority, private broker, NativeMMHost, U09
upload/registry and U10 ASRService/routes. It does **not** construct, call, inherit
from or relabel I0's explicitly fake ASRCandidate provider.

The new host has synthetic principal `u10-canary`, profile `default`, session
`u10-canary-session`, and I0's fixed in-memory test signing key. These test-only
signatures and native rows are isolated; no installed identity/signing/provider
key is generated, copied or changed. Real-provider mode uses the actual
BailianClient and leaves its sanitized provider outcome/transcript unchanged.
This can prove a real ASR leaf and isolated native/Core composition; final I0
browser/auth/U01/target-machine acceptance remains distinct.

All candidate state must be new, absolute, canonical, under existing Hermes UID,
and disjoint from the canonical account root. Core/native/session/material/job/
MM recovery state live there. Schema scripts apply once to this **new test Core
only**; reopen performs no schema bootstrap/migration. Shared migration/root/
middleware and I0-a12 lease lifecycle remain I0-owned and untouched.

## Canonical account and the one native journal

`attempt5/real_provider.py:provider_factory(...)` requires:

- `host_projection`: C0's existing nonsecret root-managed projection, with root-
  owned non-writable ancestry and the existing outbound flag true. The canonical
  account root is derived exclusively from its `blob_root`; there is no budget-
  root override. Projection changes fail closed at dispatch.
- `binding_file`: path to the **existing** authorized host binding. Existing
  `load_bailian_binding` selects metadata; existing `controlled_secret_reader`
  performs lazy request-time lookup as Hermes. No actual path or credential is
  embedded in these files. No key value belongs in argv/env/output or a copy.
- `verified_account_policy=True`: C0 has reviewed the existing account policy
  and user's existing small monthly cap. This does not promise zero billing or
  authorize a new quota/attestation/model/account/permission.
- `confirmed_unmanaged_account=True` only after C0 explicitly confirms no
  `mm-domain.json` marker exists in that canonical account root. The pre-existing
  `budget.json` is mandatory, including under its file lock. Missing ledger
  cannot bootstrap/reset a new one.

If a marker exists, the CLI refuses with
`existing_managed_account_owner_port_required`. The only supported Python
composition is an **existing** `owner_budget` MonthlyBudget with its current
guard, clock and correct invocation/dispatch lifecycle already supplied by I0.
There is no host bootstrap, migration, reset, owner adoption or manufactured
lease for a populated account root. This managed-owner route has not been live
verified; if unavailable, hand C0/I0 this exact blocker and do not dispatch.

`AccountUsageMirror` delegates account reservation first, then mirrors just the
same attempt's original reservation row into the isolated MM journal. Account
claim happens first, followed by the existing local MM claim check and identical
claim row. Account record_once happens first, followed by the identical account
usage record and `usage:<same-attempt>` reference. Existing account lock/cap,
200 requests / 10800000 audio_ms policy and no-refund semantics are unchanged.
Old account entries are never copied into the isolated journal. The journal's
native schema totals describe its mirrored entries; they authorize no capacity.
No native `_files()` cross-file validation is weakened.

Global deny/cap, duplicate claim and missing managed owner all prevent key/
provider access even with an empty local journal. If an account operation
succeeds and mirroring fails, the reservation/claim remains consumed. Never
refund, reset, resend UNKNOWN, copy the account ledger or rebuild failed state.

The client accepts only one attempt, synchronous `qwen3-asr-flash`, PCM16 WAV,
one/two channels, 0 < duration <=10 seconds and <=1 MiB. The real transport
reuses FreeOnlyTransport and additionally admits only the exact synchronous
DashScope chat-completions POST. No OSS/filetrans/upload, fallback or model
switch. HTTP retries remain zero.

## C0 commands, after independent gpt-6-luna high review

Stage the complete selected U10 backend and direct I0/U09 producers. Runtime
already exists; this package installs nothing. `UI26_I0_ROOT`, `UI26_U09_ROOT`
and `UI26_NATIVE_ROOT` may name C0's staged **source** roots. The manifest rebases
producer paths, checks exact selected bytes and executes the frozen direct
modules. The supplied Git SHA labels were not independently verified because
Git was prohibited. C0 must reconcile to its final candidate explicitly.

Local-only proof, from U10 root:

```sh
PYTHONDONTWRITEBYTECODE=1 /path/to/existing/python tests/features/asr/check_attempt5.py \
  --python /path/to/existing/python --output /new/local-evidence-directory
```

Choose **one** real canary path, as the existing Hermes UID. C0 supplies a short
synthetic voice WAV; do not record ambient microphone. These variables name
runtime paths, never credential values. Do not run both paths against a provider.

API path (worker did not execute this command):

```sh
PYTHONDONTWRITEBYTECODE=1 /path/to/existing/python tests/features/asr/attempt5/run_canary.py \
  --real-provider --submit --verified-account-policy --confirmed-unmanaged-account \
  --host-projection "$EXISTING_HOST_PROJECTION" \
  --binding-file "$EXISTING_BINDING_FILE" \
  --state-root "$NEW_ISOLATED_HERMES_STATE" --audio "$SYNTHETIC_SHORT_WAV"
```

`--confirmed-unmanaged-account` is an affirmative C0 check, not a way to bypass a
marker. The runner uploads, prepares, explicitly submits, resumes/lists the same
attempt, performs an actual native snapshot fence/manifest, reopens only the
isolated native/Core stores with the **same existing MM owner**, and reads the
same original attempt under renewed explicit consent. A second API `submit`
here is re-consent/readback; both account and native claims forbid provider
resend. Local proof observes one key call/transport call throughout success and
UNKNOWN journeys. Provider outcome is checkpointed before recovery actions.

`canary-result.json` contains this attempt/outcome, current account month totals
before/after, this one account reservation/usage row, input fingerprint and
native snapshot commitments. It never emits older account rows or credentials.
Exit 0 means observed completed outcome and matching persisted readback with
zero native chat messages; it is not final acceptance. UNKNOWN/denial/incomplete
is nonzero. Preserve all state after every run; do not rerun with a new attempt
to disguise a failed/unknown outcome.

`api_journey(..., draft_insert=...)` accepts an owner-supplied existing U01 port.
Without it, draft insertion is explicitly NOT_RUN. Its callback supplies the
original `session_id,draft_id,revision,attempt_id,text`; I0 maps revision to U01
`expected_revision`, attempt_id to idempotent `request_key`, and calls existing
`chat:draft-insert` atomically. Never chat-send the transcript.

Optional existing-browser path: C0 mounts `browser_adapter.mjs` at its isolated
same-origin test URL and uses actual `window.ui26.ctx` on the composed candidate.
`prepareCanary(ctx, suppliedSyntheticWav)` calls actual U09 upload and U10 prepare
using `chat:draft-capture`. C0 explicitly invokes returned `submitOnce()`, then
`resume()`/`persistedReadback()`/`insertOriginalDraft()`. It uses the unchanged
U10 controller and U01 draft dispatch, with no microphone/chat path. This module
has syntax proof only here; real browser/U01 behavior needs C0 evidence.

## I0 final wiring and remaining gates

I0 retains its one Core host and current native selector/scope/signers/verifiers
from a4, with the same clock callable and current native ownership checks. Supply
the one actual client with `client.binding` and `client.usage_sink` kept coherent
through NativeASRAuthority.context/grants, NativeMMHost and ASRService. The U09
registry must share that **same local MM guard before upload**. Keep
`request_authority=authority.request`, existing broker and unchanged material/
processing checks; no cached grants, school remapping or browser-supplied signer.
Actual existing I0 host ports are described in `INTEGRATION-a4.md`; this adapter
does not alter their authority. C0/I0 alone composes them into its final root.

Start requirements: fixed producer contracts, satisfied. Integration requirements:
I0 shared candidate wiring, staged selected bytes and managed owner port if
applicable. Acceptance requirements: subsequent independent **gpt-6-luna high**,
C0's exactly-one genuine ASR canary and final real candidate/browser/U01 proof.
No STATE edit or self-final acceptance. Cross-machine execution is C0's job; no
SSH command is supplied or executed by this worker.

Rollback: scoped normal source revert of these test-owned adapter/check files.
Keep canonical ledger, original audio/material bytes, isolated Core/native/MM/
attempt/recovery data and every prior report/failure. Never reset/refund/replay.
