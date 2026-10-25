# U01 target_role integration

This feature uses mount-v1. Browser entry: `web/features/target_role/feature.js`
default `{id, mount, actions}`. Server entry: `feature.py:register(app)`.
The host discovers both; no root registry/package/CI changes belong to U01.

## Public chat exports and events

- `web/shared/chat/session.js`: `ChatSession`, `sessionAPI(http)`, `CHAT_BASE`,
  `terminalStatuses`, `chatError`.
- `stream.js`: `parseSSE(response)` and `sessionStream(path,body,options)`.
  Events are `{name,payload,data,id?}`; `data` is an alias of the SAME native
  payload. This is Session SSE, not Runs SSE. Native IDs, seq, ts, runtime and
  effective session IDs are retained. Only run terminal proves completion.
- `send.js`: `ChatSender({http,fetch?,emit?})` with `get(id)`, `history(id)`,
  `recover(id)`, `send({session_id,text,seat_id?,expected_version?,attachments?,
  quote?,group_id?,group_expected_version?,signal?})`.
- `chat:event {name,payload,data,origin_session_id}` is consumed by actual U13.
  `chat:history {session_id,origin_session_id,messages}` uses native IDs.
  `chat:accepted` means native `run.started`, not completion. `chat:recovered`
  reports actual run status. Unknown submissions are never automatically POSTed.
- `chat:session {view,session_id}` feeds U09; emitted after binding and shell ready.
  `groups:changed`, `groups:session-selected`, `groups:history` consume actual U02
  projections. `org:seat-open` consumes U15. U15 keeps `oseat-go`; U01 does not
  register a duplicate action. `chat:bind` accepts an authoritative producer's
  `{view,session_id,seat_id?}`; all server operations reauthorize that session.
- Actions: `mention-menu`, `mention`, `chat:clear-target`, `chat:open-seat`,
  `chat:send`, `chat:recover`, `chat:open`, `chat:new`, `chat:sessions`.
  Drafts/targets belong to captured views. Run events belong to captured sessions.

## Host bindings (I0/C0)

Add the isolated backend checkout to the trusted Python runtime's import path.
Use Python 3.11+ (the macOS system Python 3.9 cannot import existing P1 contracts).
`app.services['target_role']` takes these concrete bindings:

- `hermes`: `server.features.target_role.hermes.HermesClient(base_url,headers)`;
  alternatively `hermes_for(auth)` returns that exact class after resolving the
  trusted host profile. Credentials/headers never come from browser input.
  Only existing native `/api/sessions`, `/messages`, `/chat/stream` and read-only
  `/v1/runs/{run_id}` are used. No Runs submission or Session idempotency claim.
- `registry`: callable returning U15 `RegistryReader(...).read()` seats.v1.
  `roles`: callable returning existing verified `EngineeringRole` objects.
- `seat_bindings`: stable seat ID -> `{role_id,session_id?,model_options?}`.
  `role_id` maps to `EngineeringRole.role`; neither names nor registry model
  labels grant runtime authority. A seat session binding is exposed only when
  authorized for the current principal.
- `dispatcher`: backend `engineering.parallel_control.ui26_dispatch.ControlDispatch`
  constructed with the existing `P1EffectAdapter`, host principal bindings and
  seat -> `{target_ref}` bindings. It MUST share Authority with the actual
  ControlService and an executor-scoped real ControlClient. Host-bound resources
  must exist; mapped control principals and executor grants must already exist.
  Admission uses P1 `accept_operation`, its fencing and existing terminal readback
  plus `release_resources`. The code does not create a scheduler or Core store.
  Unknown outcomes retain P1 claims. Real native run readback releases them.
  Operation result refs project confirmed native assistant message IDs back to
  their stable target on history reload; no text/name/index matching is used.
  P1 enforcement remains its actual ADVISORY/OBSERVE_ONLY mode, not stronger isolation.
- `authorize_session(auth,sid)` may consult the trusted Core mapping. Otherwise
  only host `allowed_sessions` is accepted. `grant_session(auth,sid)` is required
  for native session creation and binds the actual returned ID. It must update
  the host ownership mapping, not browser auth state.
- Optional `instructions(auth,sid)` supplies trusted existing instructions.
  When U26 registers its real `app.services['gu_injection']`, U01 calls its exact
  `prepare_session_chat` after authorization and before submission on both the
  normal and streaming paths; U26 owns catalog/persona composition. A declared
  U26 feature with no service rejects with `GENUI_UNAVAILABLE`. Permission and
  capability errors reject before native requests (403/503 respectively).
- Actual U09 `app.services['attachments'].call('lookup',payload,identity)` verifies
  submitted request keys and immutable MaterialRefs before their existing
  `mimi-materials` envelope is sent. Browser actions call U09 prepare/commit/release
  ports. A non-unique native user-message readback leaves binding unknown.
- Every turn in a host declaring groups first calls U02's trusted
  `group_for_session` reverse lookup. Missing/substituted browser group bindings
  reject with `GROUP_BINDING_REQUIRED`; normal and side sessions with no group
  mapping retain ordinary behavior. A declared groups host without its Core or
  adapter rejects with `GROUPS_CORE_UNAVAILABLE`, rather than treating missing
  authority as a normal session. Standalone hosts without a groups domain keep
  their existing explicit session grants.
- Group sends call actual U02 `dispatch_group(app,payload,identity,admit)` at the
  physical admission boundary. `group_expected_version` becomes U02's native
  `expected_version`; U01's `expected_version` remains the registry version.
  U02 Core owns membership/version persistence and its writer lock. These files
  must be integrated for group sends; plain/seat chats start independently.

`register` also exports the host-only
`app.services['u01_authenticated_request'](method,path,body,identity=...)` for
U14's actual `NativeSessionSender`. It accepts native session history and
ordinary chat/chat-stream only, reuses U01's authorized HermesClient, session
busy lock and the same U26 preparation, and returns the original native normal
completion or streaming Response. It adds no browser endpoint. Bind the export
to U14's `CoreActionService` sender after U01 registration; U14's existing
`chat:refresh` is consumed by U01's ordinary history recovery. No browser
instructions, runtime/target overrides or arbitrary proxy paths are accepted.
Group action turns still need a trusted current group/target binding; an
ordinary U14 envelope cannot bypass this requirement.

Feature routes (new lab adapters, not claimed preexisting upstream endpoints):
`GET /api/features/target_role/targets`, `GET|POST .../sessions`,
`GET .../sessions/{session_id}/messages`,
`GET .../sessions/{session_id}/runs/{run_id}`,
`POST .../sessions/{session_id}/chat/stream`.
Only trusted authenticated principal/profile/session/seat facts authorize effects.
No Core schema or migration registration is needed: existing P1 operations own
new admission/readback evidence; Hermes owns sessions/messages/runs.

## Exact shared integration request

`tests/features/target_role/I0-render-hook.patch` is an unapplied, owner-scoped
request to I0. U01 already consumes `shell:before-render-thread` and marks a bound
projection handled. The hook must run BEFORE I0's unavailable-mode replacement.
With U13 wrapping `renderThread`, U01's original renderer then runs inside U13's
DOM morph. Without this hook the standalone U01 UI works, but combined U13 iframe
preservation through shell redraws is NOT accepted. U02's history-only shell
subscriber should honor handled projections when I0 composes that group view.
Do not install a competing shared renderer or apply the patch outside I0 ownership.

## Checks and boundaries

From this worktree:

```
node --test tests/features/target_role/chat.test.mjs
PYTHONDONTWRITEBYTECODE=1 python3.11 -m unittest discover -s tests/features/target_role -p 'test_*.py' -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.local/backend python3.11 -m unittest discover -s .local/backend/tests/ui26/target_role -p 'test_*.py' -v
node tests/features/target_role/browser-check.mjs
```

This host's Node v26.10.0 rejects `--experimental-default-type=module` (exit 9);
its native module detection runs the unchanged ES modules. No root package or lock
was modified. Tests use temporary data, actual I0 App/Response, actual P1
SQLite/Unix-socket/Authority/ControlClient and a clearly labelled Hermes HTTP
protocol fixture. The browser copies only direct I0 assets to a temporary site
and uses ports 18310/18319. No production store, external model or external send
is used. The actual U13 block store is a direct consumer smoke, not full UI
combination acceptance. Independent Luna acceptance and a real isolated Hermes
model/seat round remain C0's gates. Revert scoped source normally; preserve P1
operations and Hermes/domain data.
