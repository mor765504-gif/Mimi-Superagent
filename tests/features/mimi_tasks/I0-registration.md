# U04 exact integration needs (not applied to shared owners)

Source baseline: lab feature head cb1910415c880a4a12a1cd3f71d6d1906d51f5cf;
isolated backend 6c09ec925395ead87fd97c95198a6c34b3db872d. No Git operations by U04.

1. Merge the U04 backend write set, then assign the pending
   `core/assisthub_core/ui26_schema_mimi_tasks.sql` fragment a current Core
   migration version using existing Store.MIGRATIONS/contracts.SCHEMA_VERSION.
   No version was reserved; product code never auto-installs it.
2. The existing I0 feature discoverer finds the default browser entry and Python
   `register(app)` without root edits. Rebuild the I0 registry after collection.
3. Bind the existing trusted Core Store explicitly, before feature registration:

   ```python
   from assisthub_core.ui26_task_restore import TrackingCore
   from server.features.mimi_tasks.adapter import TasksAdapter
   app.services['mimi_tasks'] = TasksAdapter(TrackingCore({
       (verified_principal, verified_profile_or_none): existing_core_store,
   }))
   ```

   This uses the real `Store.command` single writer and read transaction. Core
   task/waiting/event/subscription rows have **no row-level owner column**. Bind
   only a principal/profile authorized for the entire selected store. A missing
   principal/profile binding denies reads/writes; do not bind all profiles to a
   default global store. Never take a store path, owner or scope from the browser.
   `principal` must be a trusted stable nonempty string; profile is a stable
   string or null, not a display-name object. I0/U07 supply verified facts.
4. For a separate native Core socket process, use
   `SocketCoreTasks({(principal, profile): existing_CoreClient})`, behind the same
   TasksAdapter. It calls actual `.tool(name, payload)`. Existing commands remain
   existing Core tool calls. The **new** get_task_tracking/reopen_task/
   manage_event_tracking tool registrations need I0's included
   `core-registration.patch`. This patch is an exact proposed delta, not an
   applied change or an already-existing endpoint. No new HTTP upstream assumed.
   These names do not need exposure to Hermes/model tools.

## Owned lab API and exact exports

- `web/features/mimi_tasks/feature.js`: default `{id:'mimi_tasks',mount,actions}`.
  Original actions: `track`, `more-track`; extra native controls: track-details,
  tracking-refresh, tracking-confirm-read, task-snooze, task-reschedule,
  waiting-status, waiting-new, waiting-record.
- `web/shared/tracking/waiting.js`: WAITING_GROUPS, WAITING_STATUSES,
  projectWaiting(groups), createWaiting(http,emit) -> read/record/update.
- `GET /api/features/mimi_tasks/items`: `{items,waiting_groups,as_of}`. Each item
  retains domain, original_id, typed native record, version, done; event adds
  state_revision; subscription uses reminder_id as original_id and keeps asset_id,
  asset_version, renewal_at. IDs are domain-prefixed for UI only.
- `POST /api/features/mimi_tasks/commands/<name>`: explicit registered name in
  adapter.FIELDS; version + request_key required for mutations. Browser identity
  fields/unknown fields reject. No generic upstream forwarding.
- `server/features/mimi_tasks/feature.py:register(app)` accepts
  app.services['mimi_tasks'] or app.services['ui26.task_core'].
- Backend `TrackingCore(stores,clock).call(operation,payload,identity)` supports
  get_task_tracking and real Core commands; `read_tracking(conn,now)`,
  manage_event_tracking(conn,args,now); tasks.COMMANDS adds reopen_task and the
  narrow event acknowledgement command. New commands use Store's transaction.

## Frozen per-type meaning and recovery

| Domain | Check / undo | Version / persistence |
|---|---|---|
| task | complete_task / reopen_task | task.version; task_events; reopening clears completed_at and restores only untouched day-plan rows changed by this completion |
| waiting | update_waiting done / previous open status | waiting.version; five query groups never become domain statuses; Core projects prior waiting/needs_more/received status from existing event history |
| event | manage_event_tracking handled true / false | native event expected_version + acknowledgement expected_revision; Core sidecar row; event remains confirmed and calendar unchanged |
| subscription | manage_subscription_reminder pause / resume | reminder.version; actual renewal_at/lead_days retained; no asset/payment/renewal mutation |

The event sidecar means “this tracking reminder was handled”, not “meeting took
place”. Native event edits invalidate an older acknowledgement. U03 is the owner
of actual event creation/scheduling/cancellation; U04 does not implement or call a
meeting cancel/confirm shortcut for the checkbox. U03 can consume
read_tracking(...).events[*].tracking or the mounted items read. This additional
U04-owned Core fragment requires I0's integration; U03 source is not edited.

## Composition with U03

U04 uses prototype TRACK for the typed projection and replaces only the native
“要盯着的” section. It observes the existing p-body after U03's paint and leaves
U03's todayHTML/renderPanel functions intact. Original native item/chk/t classes,
mascot and surrounding panel layout remain. It publishes tasks:model,
waiting:receipt and domain:receipt; U03's actual domain:receipt listener rereads its
summary. Browser checks load the actual I0 and U03 source alongside U04 and use a
real isolated Core store. This is observed local composition, not collection into
an integrated RC or live acceptance.

## Retry and rollback

Stable request key and expected version remain frozen for a pending/unknown
intent. Read before retry; an unknown completion retry never turns into reopen
because the checkbox changed. Double clicks share an in-flight request. A user
may explicitly confirm fresh state to end an unresolved attempt. Business conflicts
show fresh Core state without retrying against a new version. Task event history
makes late complete/reopen/snooze/reschedule/update replays no-ops, including after
an opposite command. Subscription native dedupe is reused; waiting versions
prevent repeated effects. No browser localStorage authority.

Rollback: normal scoped source revert, preserve Core tasks/events/receipts and
pending schema data. Reverting the UI does not undo domain writes or re-enable a
paused reminder. Pre-U04 task history has no day-plan snapshot: reopen still
restores the task and never guesses historic plan statuses. No external execution
or completed calendar event is restarted.

C0 retains Git/PR collection, cross-machine/live execution and independent
`gpt-6-luna high` acceptance. U04 does not self-accept or recursively delegate.
