# U02 exact integration exports and requests

U02 owns `feature.js` default `id:groups` and `feature.py:register(app)`.
Browser `resolveChatTarget(ctx, view, seat_id)` and `groupItems(ctx)` are named
exports from `web/features/groups/feature.js`. `groups:changed` emits actual
Core mappings, `groups:session-selected` emits captured view/session IDs,
`groups:history` retains the Hermes history envelope and native message IDs.
U01 consumes these instead of interpreting group labels or view IDs as sessions.
The actual U01 browser send uses group_id, session_id, seat_id,
group_expected_version (Core membership), plus expected_version (U15 registry).
resolveChatTarget returns group_expected_version. U01 maps it to expected_version
only when calling the internal U02 server admission gate.
`server.features.groups.feature.dispatch_group(app,payload,identity,admit)` is
the mandatory server send admission port; `admit(route)` returns the real U01
admission receipt and MUST NOT re-enter the Core Store or wait for the model run.
Checking a membership before a separate send is insufficient. This port orders
new admissions against committed member removals using the existing Store lock.
It does not cancel runs already admitted; U11 owns that behavior.
The authorize_session helper also avoids re-entering the non-reentrant Core
writer lock during U01's synchronous recursive admission check. Do not bind a
raw Core read callback in its place. The temporary ContextVar grant is scoped to
the already admitted principal/profile/session and is reset on all outcomes.

## Concrete host binding (I0 only)

Core-side construction after installing the SQL fragment on the Core Store:

```python
from assisthub_core.groups import GroupsService
groups = GroupsService(existing_core_store)
# In an in-process isolated or actual host:
app.services['groups'] = {'core': groups}
from server.features.groups.feature import authorize_session
app.services['target_role']['authorize_session'] = lambda auth,sid: authorize_session(app,auth,sid)
# With U01 mounted, U02 reuses target_role_adapter.client(auth), the actual
# profile-bound HermesClient, including trusted host headers. Standalone hosts
# may configure app.transport service `hermes` to the real Hermes API origin.
# Transport accepts only server-configured headers; browser API keys are absent.
# A credentialed upstream needs I0's existing trusted transport binding.
```

`GroupsService.call(operation,payload,identity)` is implemented against the actual
Core Store, not a new lab store. `dispatch` is also a real Core method. Do not
expose `activate` or the trusted identity parameter as browser-controlled fields.
If Core and lab are separate processes, register a privileged finite `groups`
service-host domain that invokes this same service; do not add a new public HTTP
endpoint in the adapter or clone its SQLite logic. Native U02 routes are new
implemented lab endpoints, not claims of existing Core/Hermes routes.

I0 must copy `ui26_schema_groups.sql` into its next unique Core migration and
update `store.py:MIGRATIONS` / `contracts.py:SCHEMA_VERSION`. This lane does not
claim a migration version. No root registry or tool edits are required for the
in-process binding. U15's `org_formal` host config/RegistryReader is consumed
lazily for actual stable active seats; `groups.seats` is an injectable same-schema
provider for isolated checks. No fixture fallback exists in normal mode.

## Required original bot lookup compatibility (I0 owns prototype.js)

The fixed shell's `bot(id)` only searches sample BOTS. Group `members` now contain
real seat_id values (not c0/w1/a1 aliases). The original `crew`, `stackOf`, and
`renderHead` dereference bot(member). Replace just that lookup in I0, preserving
sample BOTS behavior and consulting the already U15-owned SEATS projection:

```js
const bot = id => BOTS.find(b=>b.id===id) || (()=>{
  const s=SEATS.find(x=>x.seat_id===id || x.id===id);
  return { ...(s || {}), id, seat_id:id, kind:'seat',
    name:s?.name || id, face:'idle', st:s?.status==='active'?'ok':'rest',
    act:s?.purpose || '', t:'' };
})();
```

U02 does not replace shared render functions or mutate BOTS/SEATS. If U15 has not
yet projected the registry, the ID remains visible rather than claiming a display
name or availability. This lookup patch is needed before real seat groups can be
rendered by I0; fixture/API leaf tests are independent of it.

## Behaviors and failure recovery

Core reserve durably allocates a random Hermes session ID before POST. Native
POST is not idempotent: retry performs GET and reconciles only that reserved ID;
409 does not imply success without a matching readback. Fork uses the actual
full-history endpoint; Hermes also marks the source ended with reason branched.
No message-position fork is advertised. Parent session remains intact on delete.

PATCH and DELETE update Core first (permissions take effect immediately), then
project into Hermes. A failed native projection returns failure. Replay the
original request_key/body to retry the native effect. Pending creates stay out
of the active list. Deleted resources reject sends even when native cleanup is
pending. Retrying DELETE tolerates native 404 only for its exact mapped session.
A rename retry projects the latest authoritative name rather than an old cached
receipt. Browser rename drafts survive conflicts/readback.

U01 now consumes groups:changed/session-selected/history and dispatch_group.
U02 observes chat:projection and leaves U01's THREADS/DOM ownership intact.
Combined runtime/live conditions remain NOT_RUN until I0/U01/U07/U15 are wired together and Luna
accepts the same candidate. No production or remote service has been touched.

## Mandatory U01 owner patch: group scope cannot come from the request body

Apply `u01-membership-binding.patch` to the actual U01 ChatService.chat. The current
consumer only calls dispatch_group when body.group_id is present. An omitted
field reaches ordinary seat dispatch instead. `group_for_session(app,auth,sid)`
is now implemented via Core's owner/profile-scoped session_binding reverse lookup
(including tombstones). U01 must use it for EVERY turn, reject a missing/wrong
group binding, then enter dispatch_group. Normal non-group sessions remain U01.
The existing unmodified consumer regression FAILS with DISPATCH_UNBOUND instead
of GROUP_BINDING_REQUIRED; this demonstrates that it reaches the dispatch path.
The same assertion PASSES with the exact requested patch in a temporary module.
It has not been applied to U01 or independently accepted.

Reproduction (existing Python 3.11 is required by U01's actual contracts):

```sh
PYTHONPATH=.local/backend/core python3.11 tests/features/groups/check_u01_binding.py
PYTHONPATH=.local/backend/core python3.11 tests/features/groups/check_u01_binding.py --with-requested-patch
```

The first must PASS only AFTER the U01 owner applies the change. The second is
patch verification, not an integrated-candidate PASS. Unmodified assertions are
preserved. U02 never edits the U01 or I0 worktrees.

This host's Node 26.10.0 and Node 24.16.0 reject the requested
--experimental-default-type=module flag (exit 9). Tests use native .mjs entry
points and `node --input-type=module` imports; no root package/lock/CI edit occurs.
