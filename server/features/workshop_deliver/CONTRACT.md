# U20 integration contract

`feature.py:register(app)` registers this new adapter's own routes. These routes
are newly implemented here, not claimed as pre-existing upstream endpoints.

| Method | Suffix under `/api/features/workshop_deliver/` | U17 operation |
|---|---|---|
| GET | binding?task_id= | delivery.describe |
| POST | execute | delivery.execute |
| POST | reconcile | delivery.reconcile |
| GET | artifacts?task_id= | delivery.artifacts |
| GET | artifact?output_ref= | delivery.resolve_artifact |
| POST | preview | delivery.preview |
| GET | runs?task_id= | delivery.runs |
| GET | github?task_id= | delivery.github_status |
| POST | github/refresh | delivery.github_refresh |

Host configuration: `app.services['workshop_control']` is the U17
`WorkshopControl`; `app.services['workshop_deliver_repo_id']` is a fixed trusted
repository ID, just as U18 has its own trusted repository binding. Browser
repo/principal/grant/argv fields never create host bindings. The U17 producer now
exists; its current HostBinding lacks a delivery extension. Exact owner patch:
`tests/features/workshop_deliver/u17-delivery-registration.patch`. It was **not**
applied to U17. I0/U17 assigns `HostBinding.delivery = DeliveryService(...)`.
The U20 service also checks trusted principal, session and per-target authorization.

Backend module:
`engineering.parallel_control.ui26_workshop_deliver` exports
`DeliveryBinding`, `DeliveryService`, `DeliveryError`, `git_cas_action`,
`bind_accepted_candidate`, `DeliveryMaterials`, `GithubMonitor`.
`DeliveryService.OPERATIONS` is the exact extension operation set; `.call` takes
`(operation, payload, identity)`. It wraps the actual Integration/EffectPort,
never Supervisor or a second domain ledger. No SQL migration is necessary:
canonical P1 Operation persists the stable request_key/run_id/op_id binding.

Create each host DeliveryBinding from the **same actual U19/P6 Integration object
and its issued CandidateRun**, a concrete EffectPort and named ActionBinding.
Supply `atomic_compare_and_swap=True` only for a sink that actually implements
CAS. `operation_for(run, host_context)` supplies a typed Operation with
`op_id=run.run_id`, expected version=run.target_sha, the named action digest,
host grant and executor. HostContext must come from the same P1 Authority;
`context_for(identity)` never accepts a browser-created context. `accepted(identity)`
must query U19's current authoritative acceptance for this exact candidate,
target and evidence, not return a hardcoded true. Integration independently
checks its own actual verified candidate/evidence before a new effect.

U19 now publishes actual `WorkshopAcceptance.context(task_id,identity,attempt_id)`.
Use `bind_accepted_candidate(acceptance=<that actual U19 object>, run_id=...,
attempt_id=..., ...)` for the concrete consumer: it retains the same Integration
and CandidateRun and checks `accepted is True`, `state == ACCEPTED`, run_id,
combined_sha and target_sha freshly before any new effect. Its evidence getter
converts the unchanged native U19 records; it never relabels candidate SHA.
The U19 producer object plus actual host permissions must be bound by I0.

The service reads canonical operations first on every retry/restart. A restored
producer binding must retain the same run_id and exact action/version/digest.
ACCEPTED/RUNNING/UNKNOWN are recovery-only and use EffectPort.reconcile(op_id).
Success additionally requires SUCCEEDED + result refs + authoritative current
version equal to combined_sha. A changed current target produces UNKNOWN in a
subsequent display even if the historical effect succeeded. No rollback or new
request key is synthesized. Pre-acceptance CAS refusal is STALE/DENIED, never success.

`artifacts(operation,payload,identity)` is a trusted U09 adapter with operations
`lookup` and `original`, bound to this task's real output_refs. `lookup` returns
`{items:[{name,output_ref?,material_ref:<exact existing MaterialRef>}...]}`; it
must perform current authorization and expiry checks. `original` consumes the
exact selected material_ref and returns U09's actual
`{material_ref, content_base64, bytes}` response (or an authorized same-origin
preview URL/text). U20 checks membership before invoking it; U09 must recheck
its own authority. No raw filesystem path/URL becomes an openable artifact.
The concrete `DeliveryMaterials(<U09 AttachmentMaterials>, requests_for).call`
translates host output refs into U09's actual `(session_id, request_key)` lookup
and original calls. `requests_for(run_id,identity)` returns producer-owned
`[{output_ref,request_key}]`; the browser cannot supply a transfer key. The
returned full MaterialRef must match at original readback. No unsupported U09
material_ref-based original endpoint is assumed.
Browser previews decode text safely, show supported raster images and provide
an explicit original-file download for other binary formats. Blob URLs are
revoked on replacement/disposal. The existing Core MaterialRef schema is passed
through intact; no parallel schema is introduced.

`github(operation,identity)` binds **only** the existing monitor's status/refresh
read methods. It never receives an arbitrary browser URL/action or a merge port.
`GithubMonitor(partial(app.transport.request,'github_monitor'))` concretely maps
to the existing GET `/api/status` and POST `/api/refresh` endpoints, with a fixed
host upstream and no user-selected URL. Supply that concrete monitor through I0; missing binding returns 503. The
monitor's native JSON, observation times, branch/PR/check data remain intact in
the readonly projection. `evidence(identity)` supplies actual producer EvidenceRecords.

The browser entry default exports `id='workshop_deliver'`. Actions are
`task:deliver`, `delivery-load`, `delivery-query`, `delivery-artifacts`, `delivery-github`, `art`.
The feature uses ctx.prototype.call('chainHTML', ...) and existing panel classes,
adds its own section and emits `workshop:delivery` with the authoritative view.
It never mutates U18 TASKS stages or overwrites U18/shared renderer functions.
U18/I0 may consume this event to project the main task's completed stage. Its
`art` override handles authorized material chips, with a stable MaterialRef key,
or exact output_ref in the current task. Original run chips outside a task
resolve their actual output_ref through the authorized host and open the native
artifact panel with the existing back behavior; it never reads prototype ARTS strings.
Read-only evidence UI is separate from the actual execute action. Failed/unknown
operations retain their identity, remain visible and offer same-operation query.

Build DAG: frozen mount/U17 call port -> U20 leaf. Acceptance DAG: U17 extension
+ actual U19 binding + U09 authorization -> isolated Git CAS -> Luna independent
acceptance -> authorized live target (C0 only). No frontend-start dependency on
U19's page. No production/GitHub execution was performed by this worker.

C0 commands (not run by the worker):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.local/backend python3.11 .local/backend/tests/ui26/workshop_deliver/isolated_git_acceptance.py
PYTHONDONTWRITEBYTECODE=1 python3.11 tests/features/workshop_deliver/browser_host.py
```

The first script creates only temporary isolated Git repositories and tests real
P6 checks, CAS/readback, stale target, UNKNOWN and host restart. Its U19
acceptance projection and U09/monitor inputs remain labelled fixtures; the real
U19-to-U20 joint gate is separate. It is separate
from default test discovery so U20's no-Git restriction is preserved. The browser
harness copies I0's actual original shell and mounts U20's real entry on 18500,
with real P1/P3 but labelled P6/U09/monitor fixtures. It restores readback on the
first query to exercise UNKNOWN -> success without a second effect. It is not
live or independent acceptance. Browser observations must be recorded separately.

Normal scoped revert removes U20 source and U17's accepted extension only;
canonical P1 operations/claims/domain data must be preserved. Unknown or already
executed external effects require authoritative reconciliation/compensation,
not a code revert represented as cancellation.
