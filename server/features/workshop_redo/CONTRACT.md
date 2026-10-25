# U18 exported contract

Browser: `web/features/workshop_redo/feature.js` default mount-v1 feature;
actions `task:redo`, `task:collect` (also shell-mapped `wredo`/`wcollect`),
`workshop:refresh`. Original native task renderers use prototype ports. No fixed
stage counters. `projectTasks`, `tasksHTML`, `taskSummary`, `taskDetail`, `taskHTML`
are named exports from `web/shared/workshop/tasks.js`; `createWorkshopActions`
from `web/shared/workshop/collect.js` owns UI send receipts only.

The native task detail keeps `task:redo` as same-brief redo. Its visible
“换思路重派” editor uses `workshop:redo-revised` to read user text into the
existing TaskSpec `goal`, retaining all other fields from the authoritative
task snapshot. Blank/unchanged input and `workshop:redo-cancel` do not send.
Cancel closes/reset the editor only; it does not cancel an already sent request.
Pending redo shows its retained goal and a continuation label; a competing
revised spec is rejected locally until that intent resolves. Continuation
reuses the exact request body/key. Linked results show native task/attempt IDs
and offer navigation between the original and new task with old result refs.
No new host fields or routes are introduced by this editor.

Python `register(app)` adds actual local routes:

- GET `/api/features/workshop_redo/tasks`
- POST `/api/features/workshop_redo/redo`
- POST `/api/features/workshop_redo/collect`

Host injects `app.services['workshop_control']` (U17 WorkshopControl) and
`app.services['workshop_redo_repo_id']` (trusted repository selection). Routes
call `call('workshop_redo.tasks'|'workshop_redo.redo'|'workshop_redo.collect',
payload_with_host_repo_id, request.auth)`. Browser cannot supply identity or repo.
U17 currently needs the exact extension in `u17-companion-registration.patch`
under this line's tests; U18 never edits that shared file.

Backend export: `engineering.parallel_control.ui26_workshop_redo.WorkshopRedo`.
Constructor requires real ControlClient, Supervisor, repo_id, absolute private
journal_root, host cancel_grant, Authority.confirm_exit registrar, and
`authorize(identity, operation, task_id)` host permission callback. Bind as U17's
`HostBinding.redo`. That companion uses native RegisterTask/Transition/ClaimTask,
Supervisor reconciliation/publication/start/cancel, never SQL against Store.
No Core migration/version or service_host registration is needed for this control
journal; no lab database is introduced. Request/link receipts remain private host
state alongside Supervisor journals. Back them up with that host state.

Mutation payload: `task_id`, current `attempt_id` (null only before first claim),
`expected_version` (native snapshot revision), stable `request_key`; redo also
accepts optional existing host `runner_ref` and full native `task_spec`. Changed
spec must retain original task_id/repo_id in the request; host assigns the linked
new task ID. Dependencies stay native execution dependencies, never retry links.
No arbitrary argv, PID, grant, exit proof, or supplied principal is accepted.

Redo result status: `pending`, `unknown`, `started`; collect: `pending`,
`collected`. Every result includes source_task_id, old_attempt_id, task_id,
linked, revision. Started includes actual new attempt_id/generation/process_ref.
Unknown includes the same claimed attempt and start_token: continue the exact
request, never claim another attempt. Collected includes terminal result_refs
and actual task_state; it does not grant ACCEPTED. Failed/cancelled collection
from RUNNING moves to BLOCKED; successful exit moves to REVIEW_READY.

GET returns `{repo_id,revision,tasks,attempts,claims,events,links}` using native
TaskRecord/Attempt/ClaimRecord wire values. Events retain native event_id/seq,
occurred_at/observed_at and full payload. Null occurred_at is explicitly shown
as record time, never a fabricated lifecycle timestamp. Links contain
`source_task_id,old_attempt_id,task_id,attempt_id,linked`; old failures and
result_refs stay on old attempts. U19–U21 consume these same native IDs.

Each intent persists its exact body and per-step ControlRequest before effects.
Duplicate key with changed body returns REQUEST_CONFLICT; new stale requests
return STALE_STATE. Ambiguous socket failure retains the prepared request;
continuation replays that exact request (including revision) before proceeding.
Private per-repository lock serializes U18 calls; Store remains the cross-owner
CAS/resource authority. Normal rollback reverts this code and preserves journals,
Store attempts, evidence and linked tasks; never delete domain data.
