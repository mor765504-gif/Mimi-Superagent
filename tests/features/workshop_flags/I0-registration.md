# U21 registration and producer binding

Source implementation only; I0/C0 owns these host changes. No production action.

1. Discover `web/features/workshop_flags/feature.js` and
   `server/features/workshop_flags/feature.py` using mount-v1's existing registry.
   There are no root package/lock/CI edits. The feature owns `flag`, `flag-undo`,
   `flag-ev` (optional override of I0's local action), and `flag-redo-retry`.
2. Apply `core/assisthub_core/ui26_schema_workshop_flags.sql` **on the existing
   engineering control Store connection**, not the Lean Core business DB or a lab
   DB. `install_schema(store)` is an explicit host migration helper; no version is
   claimed or changed. Assign final migration/registration at integration.
3. Construct `WorkshopFlagsControlService(store, socket_path, authority)` in place
   of the native ControlService at this host. It retains native methods/handler,
   adds named `ui26_workshop_flags`, and serves concurrent socket requests so U18
   can call back through ControlClient. Store's lock and process writer lock
   continue to serialize database writes. If I0 composes another service subclass,
   integrate its `_handle` branch and the threaded server requirement there.
4. Bind `app.services['workshop_flags_repo_id']` from trusted host configuration
   (never a query/body/header). U21 adds this repo_id to U17 calls. Apply the
   supplied `u17-flags-routing.patch` under U21 backend tests to U17's shared port.
   U17's `workshop_control.call(operation, payload, identity)` routes the five
   exported operations below to `WorkshopFlagsClient(native_client, principal)`.
   `native_client` is an ACTUAL ControlClient issued by the trusted host. Its
   channel principal and `principal` must match the trusted mount identity; no
   caller-supplied headers/body fields may select channels or authors. This
   package restricts decision writes to the current ACTIVE C0 with a valid lease;
   other host-issued repository readers may read. U17/I0 owns user-to-authority
   binding. Anonymous fixture mode does not bypass this restriction.
5. Bind the actual U18 `WorkshopRedo` instance using:

   ```python
   service.flags.redo = U18RedoPort(store, workshop_redo, runner_for=host_runner_for)
   ```

   `host_runner_for(task_id, ctx)` is optional when U18 can derive the runner from
   the incident's original attempt. For attempt-less incidents, the host must
   supply a configured runner. U21 never accepts a browser runner or target spec.
   The adapter uses U18's actual `call('workshop_redo.redo', payload, identity)`;
   payload is exactly `{task_id, attempt_id, request_key, expected_version,
   task_spec, runner_ref?}`. `task_spec` is the original native TaskSpec plus the
   decision_ref in `decision_refs`, causing U18's supported linked-task path.
   The original task and its acceptance state remain unchanged. The complete send
   payload and principal are durable in the effect row before dispatch. Recovery
   continues the SAME U18 journal intent, never generates a new logical redo.
6. Apply the supplied `store-snapshot.patch` to include the durable decision index
   in native monitor snapshots. This is an I0-owned shared modification; U21 has
   not applied it. Event payloads already resolve through native `event_payload`.

## Exact U17 call exports

- `read_ui_incidents`, `{}` -> `{incidents:[Incident + DecisionProjection]}`.
- `read_ui_decisions`, `{incident_id}` -> DecisionProjection.
- `record_ui_decision`, `{incident_id,action:ok|redo,expected_version,request_key}`.
- `correct_ui_decision`, `{incident_id,supersedes,expected_version,request_key,reason}`.
- `resume_ui_redo`, `{decision_ref}` -> durable effect receipt.

The control response never waits on a slow Supervisor startup: durable redo intents
advance in a deduplicated host thread and return pending/dispatching/unknown until
actual receipts exist. A normal host restart uses resume_ui_redo on the same
decision_ref; unknown outcomes continue the exact U18 send journal.

DecisionProjection: `{incident_id,version,current,history,effects}`; mutation
responses additionally contain `decision` (the exact requested historical record,
which may differ from `current` on replay). `effects` is keyed by decision_ref;
`related_op_ref`/`new_attempt_id` are the separate authoritative execution receipt,
not a rewrite of the immutable decision. `ok` closes only its incident. `correct`
reopens it by appending a supersedes record. Execution receipts/history remain.

The incident read adapter derives real incidents from canonical Store events and
`monitor.classify_event` + native evidence, paginated without a 1000-row ceiling.
No arbitrary browser incident/evidence/task labels are persisted.

## Verification commands

Use Python 3.11+; system Python 3.9 cannot load the existing backend's UnionType.
From U21 worktree:

```sh
PYTHONPATH=.local/backend /Users/run176504/.local/bin/python3.11 -m unittest discover -s .local/backend/core/tests -p test_ui26_workshop_flags.py -v
/Users/run176504/.local/bin/python3.11 -m unittest discover -s tests/features/workshop_flags -p 'test_*.py' -v
PYTHONPATH=.local/backend /Users/run176504/.local/bin/python3.11 -m unittest discover -s .local/backend/tests/ui26/workshop_flags -p 'test_*.py' -v
/Users/run176504/.local/node/bin/node --test tests/features/workshop_flags/actions.test.mjs
```

Node v24.16.0 here rejects the removed `--experimental-default-type=module` flag.
The `.mjs` test imports the **actual** feature source as a data module; no root
package edits or duplicate implementation are used. Set `UI26_U18_SOURCE` to the
integrated producer file for the real U18 composition test after collection.

Rollback: scoped normal revert of U21 code and host registrations. Preserve
existing decision/effect/event data and U18 journal/attempt/process evidence.
