# U07 attempt3: exact I0 native WeCom contract

This replaces only the missing cross-process producer in item 7 of
`I0-registration.md`. The other I0 registration/migration/auth/consumer requests
remain applicable. No shared registry, middleware, root or migration registration
was changed here. No installation into a running/production gateway was performed.

## Candidate / install

Fixed supplied inputs: lab `f61f64e56d17b0ec7d0b153d02f8a6e036a33297`, backend
`f08dbcf135cb2499e67c1ae6529ffa50f51e1457`, Hermes
`c07501ec411b5364e5b12b7258c25a6a4c758545`, plus this attempt's local scoped edits.
C0 verifies the eventual integrated heads; no Git command was used by this worker.
The three product file hashes are in `a3-isolated-macos/receipt.json`.

I0 applies the additive patch to an explicit **stopped isolated Hermes candidate**:

```sh
python3 /ABS/ASSISTHUB/deploy/hermes/ui26_connections_bridge.py /ABS/ISOLATED_HERMES --check
python3 /ABS/ASSISTHUB/deploy/hermes/ui26_connections_bridge.py /ABS/ISOLATED_HERMES
```

The patcher preflights both source anchors and helper conflicts, compiles all
outputs before writing, and is idempotent. Unknown/partial source is an error.
It installs `gateway/ui26_connections_bridge.py` from the owned helper and adds:

- `gateway/run_startup.py:GatewayStartupMixin._start_impl`: immediately after
  `await self._start_finish_wiring(connected_count)`, call
  `await start_from_config(self)` on the **existing running gateway loop**.
- `gateway/run_shutdown.py:GatewayShutdownMixin.stop`: before native shutdown,
  call `await stop_bridge(self)` to close the listener, cancel/drain bridge
  handlers, and unlink only this listener's inode.

No changes to the native WeCom adapter or credentials. No second gateway, new
WeCom connection object, event-loop thread, TCP endpoint or chat/send handler.
If the opt-in environment variable is absent, the patch opens no listener.

## Host configuration (I0 supplies; not a browser payload)

Core and Hermes must run under the **same non-root service UID**, in the same
local Unix-socket namespace. This contract does not authorize UID/ACL changes.
Create a real absolute private directory owned by that UID, mode `0700`, e.g.
`/run/user/1000/mimi-wecom`. Use its resolved physical path, not a symlink alias.
On macOS, a resolved private temporary directory is supported for isolated tests.
The config is a regular UID-owned file with no group/other permission, normally
`0600`, within a private directory. Its content contains binding identifiers only:

```json
{
  "socket": "/run/user/1000/mimi-wecom/bridge.sock",
  "bindings": {
    "host-wecom-private": {"profile": "private", "bot_id": "EXPECTED_NATIVE_BOT_ID"}
  }
}
```

I0 sets `UI26_CONNECTIONS_BRIDGE_CONFIG` in that isolated gateway process to the
absolute config path. No credentials or token are added to this config. Selectors,
profiles and bot IDs are nonempty strings, maximum 128 characters; profiles and
bot IDs cannot contain `/`. Config/request/response frames are bounded to 4096
bytes. Socket path must fit the OS AF_UNIX path limit.

The helper binds a `0600` AF_UNIX stream socket. Both endpoints authenticate the
peer's kernel UID: Darwin `getpeereid`, Linux `SO_PEERCRED`; unsupported platforms
fail. Parent, config and socket ownership/permissions are checked, and symlink
endpoints are refused. Socket permission failure does not fall back to TCP.
A pre-existing endpoint is refused, never removed by startup. After a crash,
I0 must establish that the old process is gone and clean up only its isolated
stale endpoint; the bridge never guesses that another listener can be removed.

The UID is the trusted host boundary: same-UID code is trusted. The selector is
an allowlist key, **not** a bearer secret or user authentication. Keep browser
requests behind the existing privileged Core host and verified host-session
middleware; do not expose this socket through an unauthenticated HTTP forwarder.

## Exact native profile / adapter authority

For each configured target, startup and every call obtain
`runner._authorization_adapter(Platform.WECOM, profile)`. Additionally:

- The result must be exactly the profile's own transport: `runner.adapters` for
  `_primary_profile_name`, or `_profile_adapters[profile]` otherwise.
- Named missing profiles and shared-bot satellites cannot borrow the default bot
  for lifecycle control, even if native send authorization permits that fallback.
- Adapter `_bot_id` must exactly match the host's configured bot ID.
- Startup rejects two bindings pointing at the same live adapter. Calls are
  serialized per actual adapter and revalidate selection after lock acquisition
  and after native work; a replacement produces `wecom_runtime_changed`.

Native adapter must already be registered in these live maps. This bridge does
not construct a missing source from credentials or make a failed/unconfigured
profile appear installed. An absent profile yields `wecom_profile_adapter_missing`;
a different native bot yields `wecom_bot_binding_mismatch`.

## Core client / composition

I0 replaces only the WeCom source object in the existing host-scoped `sources`
map. It uses the existing Store and current mutable grant maps:

```python
from deploy.hermes.ui26_connections_bridge import BridgeClient
from deploy.mimi_cli.ui26_connections import RemoteWecomSource, compose

wecom = RemoteWecomSource(BridgeClient(
    '/run/user/1000/mimi-wecom/bridge.sock',
    'host-wecom-private', 'private', 'EXPECTED_NATIVE_BOT_ID'))
# Existing other sources are retained; never replace the whole map with this example.
host_sources[('alice', 'private')]['wecom'] = wecom
connections_service = compose(store, sources=host_sources, grants=host_grants)
```

Construct one RemoteWecomSource per `(principal, profile, source)`. Compose
rejects a profile mismatch, wrong source key, shared runtime or duplicate
canonical socket/profile/bot binding, including different selectors for the
same binding. Do not supply objects, paths, selectors or identities from JSON.

`BridgeClient.call(operation)` sends one newline-delimited object with exactly
`selector, profile, bot_id, operation`. Operations are only `observe`, `connect`,
`disconnect`. One connection carries one request/response. There are no auth,
config-write, message-send or arbitrary-method operations.

Success returns `{"observation": {...}}` with exactly configured, authorized,
healthy, target, permissions, lifecycle_enabled, activation_scope, reason.
Target is the exact `profile/bot_id`, permissions is `['receive']`, scope is
`hermes_profile_bot`. Error returns a whitelisted `{"error":{"code":...,"status":...}}`.
No native exception text, config content or provider response crosses IPC.
Client validates response structure and binding; RemoteWecomSource converts
BridgeError to the existing domain ConnectionError for Core receipts.

## Native actions and result semantics

- Observe reads native `is_connected`, nonclosed `_ws`, and live `_listen_task`.
  `_running=True` during native reconnect backoff alone is not healthy.
- Connect awaits **that actual adapter's** native `connect()` when unhealthy,
  requires return value **True**, then reads back live transport/listener state.
  Stale running/resources first go through native `disconnect()` before retry.
  An already healthy adapter is observed without a duplicate authentication.
- Disconnect always awaits native `disconnect()`, including partially failed
  adapters, then verifies native disconnected/no-WebSocket/no-listener state.
  Any exception or mismatch is a failure, not an optimistic flag flip.
- All native operations run on the current Hermes loop. Core's synchronous client
  runs in its own host process/thread, never on that event loop.
- Per-call native dispatch timeout is 33 s, frame timeout 5 s, client socket
  timeout defaults to 35 s. Core's existing host client should retain its bounded
  larger timeout (previous contract 180 s for sequential source calls).
- IPC has **no automatic retries**. Existing durable Core request keys/version
  reservations remain authoritative. On timeout/crash, refresh actual state and
  reconcile uncertainty; never assume an absent reply means no external effect.
- Disconnect stops this native profile bot transport; it does not revoke third
  party credentials or claim any other consumer/channel has been revoked.

`read_binding(..., permission='receive', session_id=...)` still checks **current**
host authority before provider capability/readiness. A native receive capability
never grants a host permission. Receipt replay does not restore revoked grants.
Other real consumers must adopt this gate through their respective owners.

## Isolated reproduction and remaining gates

From the assembled lab worktree, C0 uses Python >=3.11 with aiohttp/httpx:

```sh
python3 tests/features/connections/verify_native_candidate.py \
  --output /ABS/NEW_RECEIPT_DIR \
  --lab-head VERIFIED_LAB_HEAD --backend-head VERIFIED_BACKEND_HEAD
```

No SSH, dependency installation, real credentials, real account access, production
service or systemd command. The script requires a **new** output directory,
checks STOP_REQUESTED, records platform/versions/input hashes/command/exit, runs
all scoped tests, and checks candidate files did not change during that run.
Head arguments are explicitly C0-supplied labels; the script does not verify Git.

Current observed result is macOS only: 31 tests, exit 0. Tests execute unchanged
method bodies from pinned native source AST, including patched native start/stop,
actual WeCom connect/open/handshake/listen/teardown/disconnect and base state
methods. Other gateway services, constructor setup, runtime-status publication,
plugin/media/send hooks are isolated ports. Real aiohttp WebSocket network is
loopback fake-provider only; Core uses a real temporary Store in a **different
process** from the native runner. This is not a full gateway boot or live account
evidence. SHA-checked native source files and their origin are in
`native_c07501ec/manifest.json`.

C0/I0 still owns: independent `gpt-6-luna` high review of the fixed candidate;
Linux reproduction (especially SO_PEERCRED); full isolated candidate gateway boot
with I0's shared Core host/IPC/auth wiring; consumer adoption; final authorized
real candidate/account acceptance. No self-final acceptance is claimed.

Rollback is a scoped revert: while the isolated candidate is stopped, remove
only the marked inserted startup/shutdown blocks and this matching helper, undo
this attempt's RemoteWecomSource/composition delta, and withdraw this bridge's
own config/socket after checking ownership/liveness. Preserve Core bindings,
request receipts, provider data, credentials, existing native patches and every
prior report. No schema/data migration was changed in this attempt.
