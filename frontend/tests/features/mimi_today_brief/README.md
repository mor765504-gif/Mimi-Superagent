# U03 integration contract and local checks

This line owns the today projection and `web/shared/tracking/schedule.js`. It imports
mount-v1 native shell ports; it does not own task, Feed, goal or routine mutations.
All routes below are **new U03 lab adapter routes**, not pre-existing Core HTTP APIs.

## I0 registration

Discover default `web/features/mimi_today_brief/feature.js` and Python
`server/features/mimi_today_brief/feature.py:register(app)` through mount-v1.
No root package, registry, migration or shell changes are included.

Configure `app.services['mimi_today_brief'] = BriefAdapter(...)`, or these services:

- `ui26.core_tools`: `BoundCoreTools({(principal, profile): ToolContext(...)})` or
  `SocketCoreTools({(principal, profile): CoreClient(actual_socket)})`. These are
  concrete adapters to existing `registry.call_tool` / `CoreClient.tool`.
  Core tasks/events are store scoped: the host must authorize the entire bound
  Core store for that principal/profile; a shared reader is not row isolation.
  Profile is a stable string or None (None maps to the explicitly bound empty
  profile); objects are rejected. Identity comes only from trusted `request.auth`.
- `ui26.goal_summary`: `GoalsSummary(actual_U23_GoalsService)` uses its actual
  `call('summary', {}, identity)` and `goals[].progress.{total,completed}`;
  alternatively registration wraps `app.services['mimi_goals']` automatically.
- `ui26.feed_summary`: a host adapter with `read(identity)` returning
  `{status,as_of,version,unread_count,items:[{content_id,title,provider,published_at,unread,...}]}`.
  `content_id` is U06/U24 provider/native identity. U24 producer source was not
  available during this execution; C0 must bind its actual aggregate, not copy
  Feed state into lab. Missing provider remains unavailable.
- `ui26.morning_job`: `RoutineMorningJob(actual_U22_RoutineService, bindings)`
  uses its real `get`/`result` operations; `bindings[(principal,profile)]` is
  `{provider,job_id}` from host configuration. Registration wraps `routines_guard`
  with `ui26.morning_bindings` automatically. Alternatively
  `HermesMorningJob(app.transport, bindings)` reads actual Hermes
  `GET /api/jobs/{job_id}`; binding holds `service,job_id` and host-only `headers`.
  This retains native schedule, enabled, timezone, next_run and output fields.
  U22 currently omits next_run in its `_view`; it displays unknown until that
  owner exposes the actual provider field. No cron parsing, 08:00 default or job
  mutation is duplicated in U03. U22 retains routine controls and policy ownership.
- `ui26.calendar_projection`: `CalendarProjection(bindings)` calls the existing
  `adapters.gcal_projection.projection.desired_events/reconcile`. Each identity's
  host binding supplies `load(),client,identity_provider(client),persist(state)`.
  These must use the existing calendar adapter's durable state and serialize with
  its writer. Calendar ID/account/host identity never come from the browser.
  Results retain bindings, etags, drift, pending/unknown, recovery/readback errors.
  A stored mapping or a Core write does not display as a verified external sync.

Actual local adapter routes, prefix `/api/features/mimi_today_brief`:

- `GET /today`, `GET /schedule?days=14`, `GET /calendar`.
- `POST /schedule/{record_event,confirm_event,cancel_event,plan_schedule,move_day_plan}`:
  unchanged native payload, including request_key/expected_version where supported.
- `POST /calendar/reconcile`: empty body; target is host-bound.

Core's `cancel_event` and `move_day_plan` do not enforce expected_version in the
fixed source. U03 does not claim stronger concurrency semantics. `confirm_event`
checks it. Event record request keys deduplicate; the UI retains a retry's key.
Native `applied=false`, overlap conflicts and errors remain visible.

UI observes `tasks:changed`, `waiting:changed`, `goals:changed`, `feed:changed`,
`routines:changed`, and `domain:receipt` for tasks/waiting/goals/feed/jobs. On a
receipt it rereads authority; it does not decrement a local success counter.
U04's real `track` action uses `task:<native task_id>`; U03's detail delegates that
ID without duplicating task commands. Feed and goal buttons preserve content_id /
goal_id for their actual owner actions. U03 emits `today:navigate {kind,id,item}`.
Own action names are `today-*` only. Cleanup restores wrapped shell ports.

The current implementation refreshes the aggregate after a domain receipt. It
preserves a schedule/move editor and form drafts while updating the underlying
model; no background polling or external calls occur on server import.

## Backend collection and PR374

Collect from the isolated `.local/backend` checkout only:

- `core/assisthub_core/tools/brief.py`: additive native status/version/expect_kind
  fields and schedule.last_plan_run retained by get_brief.
- `deploy/hermes/cron/morning-brief.md`: exact prompt changes from cached PR374,
  removing retired Moodle/attendance reads while retaining write/refresh limits.
- `core/tests/test_ui26_mimi_today_brief.py`.
- `tests/ui26/mimi_today_brief/upstream-374-checker.patch`.

No database/schema/registry change is needed. I0/C0 must apply the accompanying
**exact upstream PR374 checker/test patch** to its two shared cron files along
with the prompt. Those paths are outside U03 allocation and are not modified here.
The local prompt test applies it in a disposable copy and runs all 7 upstream
assertions. This is source-candidate evidence, not PR374 merge/deployment evidence.
The baseline checker still asks for attendance.week, contradicting PR374.

## Commands

From this worktree:

```sh
python3 -m unittest discover -s tests/features/mimi_today_brief -p 'test_*.py'
node --test tests/features/mimi_today_brief/test_frontend.mjs
```

Node v26.10.0 rejects `--experimental-default-type=module` (exit 9); its native
module detection runs these files successfully. The root package is unchanged.
Python 3.9 runs the adapters; the existing python3.11 runtime runs upstream cron
checks, whose annotations require Python >=3.10.

From `.local/backend/core`:

```sh
PYTHONPATH=. python3 -m unittest tests.test_tool_brief tests.test_ui26_mimi_today_brief
```

For a disposable, visibly FIXTURE browser application using real I0 shell, real
U03 routes and an isolated Core Store (Feed/Goal/job are fixtures):

```sh
python3 tests/features/mimi_today_brief/serve_isolated.py
# http://127.0.0.1:18330
```

The harness never reads production stores or credentials and closes its temporary
Core DB on termination. C0 owns real service bindings, cross-line integration,
independent gpt-6-luna high acceptance, deployment candidates and any external runs.
Rollback: normal scoped revert of U03 files/prompt; preserve all Core domain data.
