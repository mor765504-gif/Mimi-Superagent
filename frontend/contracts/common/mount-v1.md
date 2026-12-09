# UI26 mount v1 (I0, frozen 2026-10-26)

Native ES modules; no framework. Each owner writes only its assigned directories.

## Browser feature entry

`web/features/<feature_id>/feature.js` exports **default**:

```js
export default {
  id: 'mimi_tasks', // docs/worklines/index.json feature_id
  async mount(ctx) { /* bind own views; optional cleanup function returned */ },
  actions: {
    // Original data-act names; return value/Promise. No shell edits needed.
    'task-done': async (payload, ctx) => { /* real adapter call */ }
  }
};
```

`node tools/build-feature-registry.mjs` discovers existing entries in workline order,
produces `web/shell/feature-registry.generated.js`; absent owners are permitted.
Duplicate feature IDs/action names fail mounting visibly. U26 may be server-only.
`ctx.dispatch(action, payload)` and DOM `data-act` use the same action table.
`payload = {id, value, element, event, dataset, args?}` (element/event are optional
for programmatic calls). `prototype.call(name,...args)` passes positional arguments directly; event bridges use the named fields below.
A registered owner action takes precedence over prototype fixture behavior.
Unknown domain actions reject with `FEATURE_UNAVAILABLE`, leaving controls visible.
Local navigation, layout, menus and input editing remain shell behavior.

`ctx` is stable for the mounted lifetime:

- `root` (#app), `fixture` (boolean; server-authorized explicit fixture mode).
- `runtimeKey`: one opaque frozen object created per runtime, identical on
  `runtime.ctx` and all of that runtime's feature contexts; independent runtimes
  have distinct keys. It carries identity only, no auth or business data. Owners
  sharing a controller through a WeakMap normalize lookup, store and delete with
  `ctx.runtimeKey ?? ctx`; keep using the scoped context's `on` for subscriptions.
- `http(path, {method, body, headers, signal})`: same-origin JSON fetch; throws an
  Error with `status`, `code`, `details` on failure. No credential in browser JS.
- `auth`: frozen `/api/context` identity `{authenticated, principal, profile,
  allowed_sessions, allowed_seats}`; unknown values are null/empty, never inferred
  from UI labels, headers supplied by the browser or localStorage.
- `dispatch(name,payload)`, `on(name,fn)` (returns unsubscribe), `emit(name,detail)`.
  Each feature receives its own stable context, shared by its mount and actions.
  Subscriptions through that context are released automatically if mount rejects
  or the runtime is disposed; sibling and shell subscriptions remain independent.
  Return a cleanup function for other owned resources (timers, DOM hooks, etc.).
- `prototype.call(name,...args)`, `prototype.get(name)`, `prototype.set(name,value)`:
  narrow compatibility port into the imported original render functions/state.
  Use owner-scoped state only; authoritative business state stays in Core/Hermes.
- `ui.toast(text)`, `ui.refresh()`; `slots` maps existing DOM IDs to elements.

The original renderers remain available behind this port for incremental extraction;
owners can reuse them without editing the shell. `contracts/common/action-map.json`
and `integration-map.md` enumerate original actions, ownership and ports. Register
original `data-act` names where mapped. Do not duplicate U01 transport/U13 renderer.

## Python feature entry

`server/features/<feature_id>/feature.py` exports `register(app)` (synchronous).
The host discovers entries in the same workline order. No root import edits.

```python
def register(app):
    @app.route('GET', '/api/features/mimi_tasks/items')
    def items(request):
        # request.auth, request.query, request.json, request.headers
        return {'items': []}  # actual upstream result, not sample fallback
```

Routes return a JSON value (200), or `(status, json_value)`.
`request.json` is decoded JSON (or None); `request.query` is a dict of lists;
`request.auth` has the same trusted shape as ctx.auth; `request.fixture` is bool.
`app.services` is host-injected, never browser-controlled; `app.transport.request`
is a JSON HTTP port for explicitly configured upstreams. Use `ApiError(status,
code,message,details=None)` from `server.shared.transport` for truthful failures.
Missing feature routes return 503 `FEATURE_UNAVAILABLE`; no lab domain database.
No outbound request occurs merely by starting the host. Streaming/chat remains U01.

U07 exposes trusted identity facts through an optional
`app.set_auth_provider(provider)` during register; `provider(request)` returns the
shape above, after verifying the host session. Default identity is anonymous.
Public shell/context are readable; `/api/features/*` requires authenticated identity
in normal mode, explicit fixture mode permits isolated fixture requests. Feature
handlers must additionally enforce their own owner/session/seat permissions.

## Run and tests

`npm run build` regenerates registry. `npm start` runs Python on loopback:18260.
`python3 server/app.py --port 18261 --fixture` enables visibly labelled sample UI;
normal mode must never fall back to those samples. Ports 18260–18269 are I0 only.
Temporary files belong under `.local/`. Python host uses the standard library.
`npm test` runs I0 Node checks and Python unittest integration checks. Owners keep
feature tests under `tests/features/<feature_id>/` and supply their own commands;
fixtures exercise the real feature adapter, never replace it with cloned logic.
Browser checks of fixture mode are UI evidence only, not live acceptance. C0 owns
cross-machine execution, Git, independent acceptance and producer integration.

## Exact bridge details (v1)

Multiplexed original `data-act="task" data-v="..."` resolves to `task:redo`,
`task:collect`, `task:accept`, `task:deliver`, `task:nudge`. Register these separate
keys (U18/U19/U20), not three competing `task` handlers. `wredo` and `wcollect`
also resolve to the corresponding task key; payload still contains original
`dataset.act`, ID and element. A raw handler is supported for compatibility.
`ctx.dispatch('view',{id:'mimi'})` can invoke local shell actions programmatically.
Missing mapped fixture actions alone may use original fallback; unknown actions
still fail. Non-click keys: `chat:send`, `attachments:file`, `attachments:image`,
`goal:add-step`, `gu:slider`; their additional payload fields are in integration-map.
Owners return from chat send without clearing drafts until accepted by the real
transport. `ctx.prototype.get('original:renderThread')` (also renderList/renderHead/
renderPanel) retains the imported renderer even when an unavailable-mode projection
is active. Compose only your own state/renderer; do not replace another owner's
shared function. `shell:view`, `shell:render-thread`, `shell:render-panel`,
`shell:ready`, `shell:error` are host events; unsubscribe on disposal.

Python routes also accept `<item_id>` or `{item_id}` in paths, exposed in
`request.params`. Header lookup is case-insensitive. `request.body` is raw bytes;
`request.json` is decoded only for JSON (or legacy missing Content-Type), otherwise
None, so U09 can supply its own multipart/raw adapter without shell edits. The
request limit is 32 MiB. `Response` from `server.app` supports raw preview bytes or
an iterable of bytes, e.g. `Response(frames, 'text/event-stream')`; each frame is
flushed immediately and the iterator is closed on disconnect. SSE envelope,
session locking, terminal events and cancellation remain U01's work. `ctx.http`
is JSON-only; streaming/multipart owners use their own same-origin fetch wrappers.
Normal feature routes authenticate before executing any body/stream handler.
`--upstream core=http://127.0.0.1:PORT` configures the generic JSON upstream port;
this does not probe/connect at startup or supply credentials. C0 supplies actual
trusted service bindings; no dirty AssistHub files are imported.
