# U17 producer port v1

`server.shared.workshop_control.WorkshopControl.call(operation, payload, identity)`
with host-injected `HostBinding(client, supervisor, cancel_grant, confirm_exit)`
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
