# U17 producer port v1

`server.shared.workshop_control.WorkshopControl.call(operation, payload, identity)`
with host-injected `HostBinding(client, supervisor, cancel_grant, confirm_exit,
redo=..., acceptance=..., delivery=..., flags=...)`
keyed by `(trusted principal, repo_id)`. `identity` is mount-v1 `request.auth`;
`allowed_sessions/allowed_seats` do not confer repository authority. No browser
host fields or credentials. Install as `app.services['workshop_control']`.

- `snapshot {repo_id}` → native P1 StateView plus workers, holds, source,
  observed_at. Missing model stays null; holds=null means missing companion.
- `events {repo_id,after_seq,limit}`, `event_payload {repo_id,payload_ref}`,
  `checkpoint {repo_id,checkpoint_id}`, `handoff_state {repo_id}`, `lease {repo_id}`.
- `dispatch {repo_id,request}` → existing typed P1 ControlRequest; P1's issued
  channel enforces role/scope. Browser attempt lifecycle/release forbidden here.
- `hold {repo_id,task_id,reason,resume_rule,request_key,expected_revision}`;
  resume_rule is `manual_after_terminal_and_claims_released`.
- `resume {repo_id,task_id,request_key,expected_revision}`.
- `stop/release {repo_id,task_id,attempt_id,request_key,expected_revision}`;
  stop uses current snapshot ProcessRef and native cancel_controlled; no release.
- `inspect {repo_id,task_id,attempt_id}` reconciles, invokes publish_control with
  host-only confirm_exit, returns snapshot. UNKNOWN retains claims. Requerying
  snapshot is read-only; inspect may publish genuine lifecycle observations.

Errors are WorkshopError(status,code,message,details), converted to I0 ApiError
by this line's register(app). Normal mode never falls back to fixture success.
U18-U21 may read/import this module; do not fork its authority or Supervisor.

## attempt2: exact companion composition

The original four positional HostBinding fields retain their order. Optional
companion fields use `CompanionPort` (`call(str, dict, dict) -> dict`) and
`AcceptancePort` (`context(task_id, identity, attempt_id=None) -> dict`,
`dispatch_acceptance(payload, identity) -> dict`) structural types. Bind concrete
owner implementations, never a browser-supplied service, runner, argv or grant.

| Operation | HostBinding field / concrete invocation | Missing port |
| --- | --- | --- |
| workshop_redo.tasks, workshop_redo.redo, workshop_redo.collect | redo: WorkshopRedo.call(operation, payload, identity) | 503 REDO_COMPANION_UNAVAILABLE |
| workshop_accept.current | acceptance: WorkshopAcceptance.context(payload['task_id'], identity, payload.get('attempt_id')) | 503 ACCEPTANCE_COMPANION_UNAVAILABLE |
| workshop_accept.dispatch | acceptance: WorkshopAcceptance.dispatch_acceptance(payload, identity) | 503 ACCEPTANCE_COMPANION_UNAVAILABLE |
| delivery.describe, delivery.execute, delivery.reconcile, delivery.artifacts, delivery.resolve_artifact, delivery.preview, delivery.runs, delivery.github_status, delivery.github_refresh | delivery: DeliveryService.call(operation, payload, identity) | 503 DELIVERY_UNAVAILABLE |
| read_ui_incidents, read_ui_decisions, record_ui_decision, correct_ui_decision, resume_ui_redo | flags: WorkshopFlagsClient.call(operation, payload WITHOUT repo_id, identity) | 503 FLAGS_COMPANION_UNAVAILABLE |

All operations first pass the same authenticated principal/repository binding and
host-field rejection. Repo stays in U18/U19/U20 payloads; U21 requires exact IPC
payload shapes and derives repository from its issued P5 channel. Unknown names,
including delivery.github_merge, remain 400 UNKNOWN_CONTROL_OPERATION. There is
no prefix fallback, success stub, new controller or copied domain state machine.

### I0 trusted construction contract

I0 owns the root and service registration. Its existing
`engineering.parallel_control.ui26_host.UI26ControlService` composes the actual
U21 threaded handler -> U17 hold handler -> native P5 handler, using ONE
WorkshopStore and its exact Authority. It installs U21's P5 schema there, never
in the Core migrations list. Keep this existing composition; U17 does not edit it.

At that trusted root, use the following concrete construction order. Names
prefixed `host_` are required existing deployment configuration/capabilities,
not browser fields or newly claimed public APIs:

```python
from engineering.parallel_control.ui26_host import UI26ControlService
from engineering.parallel_control.ui26_workshop_hold import WorkshopControlClient
from engineering.parallel_control.ui26_workshop_redo import WorkshopRedo
from engineering.parallel_control.ui26_workshop_accept import WorkshopAcceptance
from engineering.parallel_control.ui26_workshop_deliver import DeliveryService, bind_accepted_candidate
from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsClient, U18RedoPort
from server.shared.workshop_control import HostBinding, WorkshopControl

# store is the existing WorkshopStore; authority is store.authority.
service = UI26ControlService(store, host_socket, authority).start()
client = WorkshopControlClient(service.socket_path, authority.bind_channel(host_principal))
redo = WorkshopRedo(client=client, supervisor=host_supervisor, repo_id=host_repo_id,
    journal_root=host_redo_journal, cancel_grant=host_cancel_grant,
    confirm_exit=authority.confirm_exit, authorize=host_authorize_task)
service.flags.redo = U18RedoPort(store, redo, runner_for=host_runner_for)
acceptance = WorkshopAcceptance(client=client, evidence_client=host_evidence_client,
    integration=host_integration, repo_id=host_repo_id, journal_root=host_accept_journal,
    plan_for=host_plan_for, authorize=host_authorize_acceptance,
    target_reader=host_target_reader)
# Only once the actual U19 Integration-issued run exists/restores, bind it.
delivery_binding = bind_accepted_candidate(acceptance=acceptance,
    run_id=host_run_id, task_id=host_task_id, session_id=host_session_id,
    attempt_id=host_attempt_id, port=host_effect_port, action_ref=host_action_ref,
    context_for=host_context_for, operation_for=host_operation_for,
    authorize=host_authorize_delivery, artifacts=host_u09_artifacts,
    atomic_compare_and_swap=True, github=host_github_monitor)
delivery = DeliveryService((delivery_binding,))
flags = WorkshopFlagsClient(client, host_principal)
binding = HostBinding(client, host_supervisor, host_cancel_grant,
    authority.confirm_exit, redo=redo, acceptance=acceptance, delivery=delivery, flags=flags)
app.services['workshop_control'] = WorkshopControl({(host_principal, host_repo_id): binding})
for feature in ('workshop_redo', 'workshop_accept', 'workshop_deliver', 'workshop_flags'):
    app.services[feature + '_repo_id'] = host_repo_id
```

Do not open a second writer, bootstrap an active state root, replace an active
socket or restart a production service to apply this example. The root retains
its lifecycle and may install/rebind a delivery port after acceptance; before a
real run exists leave delivery absent (503), or use the real empty DeliveryService
(404 for an unissued task), never manufacture a CandidateRun or accepted=True.

The native UI principal and the issued P5 channel principal must match for the
U21 binding. All clients (including the evidence-authorized channel) use the SAME
service/socket/Authority and repository. `host_supervisor` is the SAME instance
for stop/inspect and redo. `host_integration` is U19's actual repo-bound
Integration; U20 receives its SAME issued run, evidence and EffectPort, with
host-issued contexts/grants and atomic CAS/readback. U09 artifacts and GitHub
status adapters remain their owners' actual host inputs; none are synthesized.
`host_plan_for` returns U19 CandidatePlan from the immutable candidate and actual
impact/check/evidence configuration. The boundary cannot provide this authority.

### Reproduction and final candidate gate

Worker-local command (Python 3.11; no Git or external network):

```sh
python3.11 -B tests/features/workshop_hold_stop/test_companion_routes.py CompanionRoutes
python3.11 -B tests/features/workshop_hold_stop/test_control.py WorkshopTests
```

This loads actual owner modules read-only from sibling U18/U19/U20/U21 paths and
I0's existing native host composition. Input hashes and exact logs are in
`tests/features/workshop_hold_stop/evidence/attempt2/`. No patched source strings
or forwarding doubles are used. P5/process evidence is isolated and real;
incident input is explicitly synthetic. U19 unbound/not-ready and U20 unissued
candidate paths are verified rejections, not positive candidate acceptance or
successful delivery evidence.

C0 must instantiate the above in its actual collected candidate, then run
`tests/features/workshop_hold_stop/real_candidate_gate.py` using a trusted factory
as described in that script. It exercises the actual mounted U19/U20 routes and
requires acceptance, real Integration identity, canonical delivery operation and
authoritative CAS readback. Cross-machine execution and subsequent independent
gpt-6-luna high review belong to C0. This original-owner worker does not dispatch
recursively or self-accept. See `tests/features/workshop_hold_stop/U17-a2.md` for
the precise completed scope and remaining gates.

Host companion: select WorkshopStore, WorkshopControlService and
WorkshopControlClient from engineering.parallel_control.ui26_workshop_hold.
These subclass actual P1 components, preserve ordinary methods and add named
workshop_hold/resume/holds socket methods. They do not mutate shared contracts
or registry. Hold metadata and BLOCKED/READY changes commit in the same P1
transaction, including request replay binding. Direct READY cannot bypass a
manual hold. SQL is additive engineering metadata in the private P1 DB (not
Core business state); no Core SCHEMA_VERSION/MIGRATIONS allocation needed.
A normal Store/ControlService pair remains usable for other P1 clients but is
not sufficient for U17 hold/resume. Revert only scoped code, preserve DB/data.

Browser feature routes: GET snapshot/events, POST hold/resume/stop/inspect/release
under /api/features/workshop_hold_stop. Repo selection uses the explicit
`data-workshop-repo-id` attribute on #app (set by trusted deployment config), or
an explicit programmatic action repo_id. No inferred sample/default repo.

Events: `workshop:snapshot` native snapshot for consumer projections;
`workshop:receipt {operation,target,result}` and `workshop:error` for outcomes.
Consumers keep ownership of TASKS/acceptance/artifacts/flags. U17 only projects
WORKERS and appends controls to real task IDs. I0 owns mounting and host binding;
C0 owns producer composition, independent Luna acceptance and Git operations.
