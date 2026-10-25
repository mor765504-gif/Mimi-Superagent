# U23 concrete integration handoff

Feature entry: `web/features/mimi_goals/feature.js` default `{id,mount,actions}`;
server entry: `server/features/mimi_goals/feature.py:register(app)`.
No root/shared files are modified. All new routes below are implemented here,
not claims about existing deployed endpoints.

## I0 / Core

Apply `.local/backend/core/assisthub_core/ui26_schema_mimi_goals.sql` through the
existing Core migration mechanism at the version I0 assigns. Register that SQL
in `store.py:MIGRATIONS` and update `contracts.py:SCHEMA_VERSION` only at integration.
Never run this fragment against a production database for this acceptance.

Use the host's **already open** Store, keeping its writer lock:

```python
from assisthub_core.goals import GoalsService
app.services['mimi_goals'] = GoalsService(core_host.store)
```

Alternatively inject `app.services['core_host'] = core_host`; the implemented
adapter constructs GoalsService(core_host.store) without opening another Store.
Core package must be on that host's Python import path. The adapter runs inside
the same host process as the existing Store. A remote-only Core process still
needs I0's trusted IPC/service registration; no remote URL is fabricated here.
Public Core service_host, tools registry, MIGRATIONS and SCHEMA_VERSION remain
unchanged. The companion backend files must be collected from `.local/backend`.

`GoalsService.call(operation, args, identity)` accepts list_goals/get_goal/summary,
create_goal/append_step/set_step_done/delete_goal/restore_goal. `execute(conn,...)`
is also available for an already-held Core transaction. Never nest GoalsService
under an already-held Store lock. Identity is the mount-v1 trusted auth object;
Core uses principal + profile, rejects owner/profile in business arguments, and
returns not_found without leaking another owner's goal.

Browser routes under `/api/features/mimi_goals`:

- `GET /items?include_deleted=0|1`: `{goals:[Goal]}` (default active only).
- `GET /goal?goal_id=...`: receipt with current Goal; scoped absence is 404.
- `GET /summary`: `{goal_count,step_count,completed_step_count,progress,goals}`.
- `POST /command`: `{operation,args}`, receipt
  `{applied,reason,goal,request_key,replayed}`. Business conflicts return 200 with
  applied=false + current goal; UI reads current authority and preserves input.

Goal includes goal_id, owner, profile, title, sub, version, deleted_at,
created_at, updated_at, ordered steps `{step_id,title,position,done}` and
progress `{completed,total,ratio}`. All mutations require request_key; all but
create also require expected_version. set_step_done requires a boolean, not a
relative toggle. Identical keys replay the original receipt; changed payloads
under the same scoped key refuse with request_key_conflict. Receipts and writes
share one transaction. Delete is a recoverable tombstone without expiry or hard
purge; every deleted goal has a persisted undo entry after browser/service reload.
Restoration preserves goal ID, step IDs, sequence and completion state.

## U07 / U03

U07/I0 installs the trusted auth provider. No identity is read from browser data,
headers, UI labels or storage. Even explicit fixture mode needs a trusted principal
for this domain's real persistent commands.

U03 can consume GET /summary with the same host identity. In the browser,
`goals:changed` emits `{goals:[active Goal]}` and the original owner GOALS projection
contains original `{id,title,sub,steps:[[title,done],...]}` shape with full metadata.
U23 appends only its own native goal section in shell:render-panel; it does not
own the default panel, U03 sections, root renderer or global shell wiring.

## U01 joint acceptance

`push-goal` calls frozen `ctx.dispatch('chat:send', payload)` with **value**, captured
**view**, attachments=[], source='mimi_goals', request_key and goal_context
`{goal_id,version,title,sub,steps:[Step]}`. Text contains that complete snapshot as
JSON data, no system/persona injection. An explicit allowed session_id is forwarded;
otherwise U01 resolves the captured view to its native session and must never use
a later selected view. The required U01 result is the real native receipt
`{session_id,message_id?,run_id?,status?}` with at least message_id or run_id.
A rejected send must throw a definite unsent error or return accepted=false.
Missing native IDs or ambiguous transport errors are unknown, never success.

No Session POST idempotency is assumed. Double clicks share the pending send;
a browser session journal retains its receipt/unknown state per view + session +
goal/version, including reload. Unknown results are never automatically resubmitted.
Definite FEATURE_UNAVAILABLE/BUSY/AUTH_REQUIRED/SEND_REJECTED permits another
attempt. The same unchanged snapshot with a recorded receipt returns that receipt,
not another chat turn. Mutation request keys also survive reload after ambiguous
transport failures. This storage is request bookkeeping, never domain authority.

Missing U01 handler is visibly unavailable. No fixture sender ships in production.
No click on push-goal writes completion state. U01 real send, native IDs/rotation,
U03 composed panel, U07 deployed auth, I0 registered migration and independent Luna
acceptance still require C0 collection on one integrated candidate.

## Reproduce locally (no external network)

```sh
PYTHONPATH=.local/backend/core python3 -m unittest discover -s .local/backend/core/tests -p test_ui26_mimi_goals.py
python3 -m unittest discover -s tests/features/mimi_goals -p 'test_*.py'
node --test tests/features/mimi_goals/actions.test.mjs
python3 tests/features/mimi_goals/isolated_host.py --port 18530 --data-dir /private/tmp/ui26-u23-a1-data
```

Node on this host is v26.10.0 and rejects --experimental-default-type=module
because the flag was removed. Native module syntax detection runs the .mjs tests
and their .js imports; `node --input-type=module --check < file.js` checks syntax
without changing package.json. The old flag failure is environment evidence.

The test host copies exact I0 shell/CSS + this feature into a temporary static
root, applies pending SQL only to its disposable Core Store and binds an explicit
isolated identity. It supplies no live chat or private stores. I0's normal app,
feature registry and shared source are never edited. Kill/restart with the same
data-dir for actual process restart/readback. C0 owns any cross-machine/live test.
Rollback: normal scoped revert of this feature/companion source; retain domain
rows and request receipts. Do not drop tables or reset user steps.
