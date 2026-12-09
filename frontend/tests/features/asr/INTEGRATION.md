# U10 exact integration needs (2026-10-26)

Implementation is in the allocated U10 directories. No shared source or producer
worktree has been edited. This file requests wiring; it does not claim it exists.

## I0 / Core

- Discover `web/features/asr/feature.js` (default id `asr`) and
  `server/features/asr/feature.py:register(app)` through mount-v1.
- Register pending `core/assisthub_core/ui26_schema_asr.sql` through the existing
  Core migration mechanism; assign the version at integration. No schema version
  or root migration registry was modified by U10.
- On the trusted host, expose
  `app.services['asr'] = ASRService(core_host.store, attachments, executor)`.
  `ASRService`, `NativeASRExecutor`, `recovery_registry_factory` and `ASRError`
  are exported from `adapters.multimodal.ui26_asr` in the backend companion files.
- `executor = NativeASRExecutor(grants, context_factory)` calls the existing
  `asr.transcribe_audio` with `ProcessingJobStore`, `ProcessingClient`, native
  `MaterialReadGuard` where required, and final current-authority release. It
  neither replaces JobRunner nor invents a provider endpoint.
- `context_factory(identity, row)` returns the real native trusted context for
  the stored attempt. Enforced values are owner_ref = compact JSON
  `[identity.principal, identity.profile]`, chat_id = stored session_id,
  profile_ref = stored profile, task_ref and attempt_id = stored host-generated
  values. Host binding, registry, original resolver, audio_profile/audio_source
  or authorized audio_upload, limits, budget, provider, recovery and processing
  authority remain real host ports. No browser field can supply them.
- Alternatively `NativeASRExecutor(grants, host_ref=<trusted configured host>)`
  uses the existing production ProcessingHostContext/load_host_context. The host
  configuration must match the above identity and U09 registry; do not use an
  unrelated deployment config or private production root for validation.
- `grants(ctx, arguments)` obtains current native `_processing_turn` and, where
  required, `_material_turn`; grants are host-only and never persisted here.
  I0/native issuer admits the stored attempt in the existing recovery guard.
  Feature startup does not initialize stores or authorize any attempt.

## U09 recovery binding

Real U09 upload/lookup/policy/original routes were exercised from its read-only
worktree with actual Core adoption and the native MaterialRegistry. U09's media
registry must use the same recovery guard as the ASR MMJobStore. An unmanaged
registry cannot write a root after MM bootstrap; a separate job root cannot
satisfy native snapshot reference checks.

U10 provides `recovery_registry_factory(store_for_root)`, which constructs the
actual MaterialRegistry with that guard. `store_for_root(root)` is host-owned
and returns an already provisioned MMJobStore for exactly that root. The
isolated cross-boundary checks use the currently available
`attachments._registry_type = recovery_registry_factory(store_for_root)`
composition seam before upload; no U09 file is changed. The adjacent
`u09-registry-factory.patch` requests an explicit constructor injection seam from
U09, preserving the existing default, for final integration.

Provision/bootstrap/recovery authorization remain C0/I0 actions on the approved
isolated or live host. Never bootstrap a populated root to make a test pass.

U09's canonical MaterialRef.source_ref includes `session_id`. The generic model
MCP parser rejects that field as `model_supplied_host_binding`. U10 therefore
uses a trusted, exact-shape browser ingress into native ASR and its original
processing/read guards. It preserves the exact MaterialRef; it does not rename
source fields, weaken the model parser or bypass processing authorization.

## U01 draft producer (requested, not yet present in inspected source)

U10 dispatches these narrow actions; U01 retains sole draft ownership:

1. `chat:draft-capture`, payload `{}` ->
   `{session_id, draft_id, revision}`. Capture the current genuine session and
   durable draft identity/revision. Restored drafts must retain these identities
   across refresh. Do not map prototype view labels into trusted session IDs.
2. `chat:draft-insert`, payload
   `{session_id,draft_id,expected_revision,text,request_key,explicit}` ->
   `{inserted:boolean}`. Atomically compare ownership, draft identity and revision;
   append to that draft only. Deduplicate `request_key` (original ASR attempt_id)
   in the draft across refresh. Persist draft and dedup marker together. Do not
   send a message. Return false when the bound draft was replaced or edited.
3. Emit `chat:session` with `{session_id}` when a genuine session becomes active.

Automatic insertion uses the recorded revision. Explicit insertion first
recaptures the active draft and requires the same original draft/session, then
uses its current revision. A result for another session stays pending. U10 does
not fall back to writing the current prototype textarea.

`isolated_host.py` includes a visibly test-only draft port fixture. It is never
part of the production feature. Leaf tests validate the U10 consumer; actual U01
producer integration remains untested until U01 implements the actions.

## Actual U10 HTTP surface

- `POST /api/features/asr/prepare`:
  `{session_id,request_key,upload_request_key,draft_id,draft_revision,material_ref,options}`.
  Checks U09's actual registered original and persists association before dispatch.
- `POST /api/features/asr/submit`: `{session_id,request_key}`. Claims dispatch
  durably first. Repeated submit reads/polls the original attempt, never sends again.
- `POST /api/features/asr/resume`: `{session_id,request_key}`. Always resume-only.
- `GET /api/features/asr/jobs?session_id=...`: durable identity/status list.
  Does not expose cached transcript without fresh native authorization.

Receipts contain `{session_id,request_key,upload_request_key,draft_id,draft_revision,
attempt_id,job_ref,material_ref,options,state,capability_result?}`; job_ref equals
the original native attempt_id. `capability_result` retains exact native status,
data, gaps, usage/evidence refs. UI maps running to processing, ok to completed,
partial to partial, and keeps failed/unknown/unavailable/needs_authorization
separate. Unknown does not auto-submit or auto-poll. Its visible action resumes an
existing attempt, or recovers a pre-attempt registration with the original
upload/request key, exact MaterialRef/options and captured session/draft binding.
Recovery queries U09 and reuses idempotent prepare only when the source is
registered; it never submits. Same-tab reload hints contain only binding
metadata, not audio or business authority. If no bytes reached U09 and no local
Blob remains, recovery shows the missing source and does not prepare.
Processing polls at three seconds. A prepared job after refresh requires
explicit submission; a claimed attempt can never be reset to prepared.

## Validation and C0 commands

From U10 worktree, using the existing installed runtime:

```sh
node --test tests/features/asr/asr.test.mjs
node --test tests/features/asr/asr.test.mjs tests/features/asr/recovery.test.mjs
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.local/backend:.local/backend/core /private/tmp/ui26-u09-runtime/bin/python -m unittest discover -s .local/backend/tests/ui26/asr -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.local/backend:.local/backend/core /private/tmp/ui26-u09-runtime/bin/python -m unittest discover -s tests/features/asr -p 'test_*.py' -v
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-u09-runtime/bin/python tests/features/asr/http_smoke.py
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-u09-runtime/bin/python tests/features/asr/isolated_host.py --port 18400
node tests/features/asr/recovery_browser.mjs
```

Node 26.10.0 rejects `--experimental-default-type=module`; its native ESM detection
was used instead (root package untouched). System Python 3.9 cannot load the
existing backend's Python 3.10+ annotations; installed Python 3.11 plus existing
httpx runtime was used. No dependency installation or lockfile change occurred.

The attempt2 recovery browser harness owns HTTP 18400 and CDP 18409 while it runs;
it refuses occupied ports and launches its own temporary Chrome profile with a
fake microphone. It blocks non-loopback page requests and closes its own
processes. Do not run it alongside other harnesses on these ports. Evidence is
in `evidence/attempt2/`; it proves visible recovery/reload and native capture of
synthetic audio, not real speech transcription. U01 draft actions, auth and the
provider are explicit fixtures. The original a1 NOT_RUN browser record is
retained without relabelling.

The original a1 loopback harness uses real I0 shell/HTTP, U09 upload, Core SQL and native MM
files, but synthetic auth/processing authority/provider and a test-only draft
port. Actual microphone audio, real provider transcription, real U01 refresh
dedup and live-host processing authorization must be checked by C0/Luna. A1
browser tab creation timed out twice. A2 adds isolated Chrome fake-microphone
capture/recovery evidence; it does not supersede the remaining live conditions.

For live acceptance use C0's approved isolated host/provider/consent and actual
U01 ports: record a distinctive phrase, stop, inspect stopped tracks and WAV
header, retain exact MaterialRef/job/attempt/evidence references, refresh during
processing, verify one provider submission, verify original-draft-only insertion,
then induce UNKNOWN and use only resume. Cancel a recording and verify no upload
or chat send. Deny microphone/upload/processing authorization and inspect truthful
states. These are not executed live results.
