# U07 a4 — exact I0 process/access and Bili capability contract

Fixed C0-supplied inputs: lab `e57db9d1c7ae414970c26ade009e134c391dd739`,
backend `97b14a138cdee6c55a8a351946f6124a32b3eb9f`, native Hermes
`c07501ec411b5364e5b12b7258c25a6a4c758545`, plus the scoped local a4 delta.
These are supplied labels, not independently verified Git heads. No Git used.

This replaces a3's **same-UID-only requirement**, retaining that default mode and
all its lifecycle/profile/bot/readiness/timeout/no-retry semantics. It adds the
Bili installed-operations constructor below. Other `I0-registration.md` requests
remain owned by I0; this document does not register middleware, ops or migrations.

## Exact process contract

Selected host metadata supplied by C0 says native Hermes and Core have different
existing non-root service UIDs and both already belong to `assisthub-notify`.
C0 supplies their actual numeric IDs; do not change users/groups/services.

Hermes is the server authority:

- `UI26_CONNECTIONS_BRIDGE_CONFIG` is still an absolute regular Hermes-owned
  private file, mode `0600` inside a physical Hermes-owned `0700` directory.
  Core and other group members get no access to that directory/config.
- The socket is in a **different**, physical Hermes-owned directory, mode exactly
  `02710`, group exactly the existing `assisthub-notify` numeric GID. Group gets
  search only; it cannot enumerate, create, remove or rename endpoints.
- Parent setgid supplies the socket GID. Hermes creates its own socket, mode
  exactly `0660`, owner Hermes, group that same configured GID. No chown call or
  account/group change is performed by product code. No other-user access.
- All ancestors must be traversable by both service users; use C0's new isolated
  root-owned `0711` staging directory. Do not place shared IPC inside Hermes'
  private config directory. Real path only, no parent/endpoint symlink.
- Group membership grants filesystem reachability only. Before reading request
  bytes the server obtains kernel peer credentials and accepts only the explicit
  configured UID set; before sending request bytes the client obtains kernel peer
  credentials and accepts only its separately configured trusted server UID set.
  Linux uses genuine `SO_PEERCRED`; Darwin uses `getpeereid`. No browser identity,
  supplied UID field, group-only authorization, token or TCP fallback.
- Configured UID lists are nonempty collections of positive integers (bool/root/
  string values rejected). Cross-UID mode requires explicit existing numeric GID
  present in the process's effective/supplementary groups. A configuration lacking
  those requirements fails. Configure only the actual Core and Hermes UIDs.

Hermes-owned JSON, numbers shown symbolically (C0 substitutes actual integers):

```text
{
  "socket": "/ABS/ISOLATED_ROOT/ipc/bridge.sock",
  "bindings": {
    "host-wecom-private": {"profile": "private", "bot_id": "EXPECTED_NATIVE_BOT_ID"}
  },
  "access": {
    "allowed_peer_uids": [CORE_UID],
    "socket_group_gid": EXISTING_ASSISTHUB_NOTIFY_GID
  }
}
```

Native API: `NativeBridge(runner, path, bindings, Platform.WECOM,
allowed_peer_uids=[CORE_UID], socket_group_gid=EXISTING_GID)`.
`start_from_config` passes the optional `access` object into those two kwargs.
Config remains a server-side file, never a browser action argument.

Core host construction (host-owned numeric constants, not request fields):

```python
wecom = RemoteWecomSource(BridgeClient(
    isolated_socket_path, 'host-wecom-private', 'private', expected_native_bot_id,
    trusted_server_uids=[HERMES_UID], socket_group_gid=EXISTING_GID))
host_sources[('alice', 'private')]['wecom'] = wecom
connections_service = compose(store, sources=host_sources, grants=host_grants)
```

No new transport/sender. Existing host-only Core auth/session/selector middleware,
source ownership and current receive grants stay mandatory. Existing native patch
anchors/install method are in `I0-native-bridge-a3.md`; apply this updated helper
only to a stopped, explicit isolated candidate. If the old helper is already
present, patcher correctly refuses differing helper content; C0 must stop that
isolated candidate and replace only the known previous U07 helper, after checking
its provenance, before reinstalling. Do not overwrite foreign helpers.

Same-UID compatibility: omit `access` entirely and omit both client kwargs.
Existing private `0700` parent / `0600` socket / own-UID checks remain unchanged.

## C0 isolated staging and actual Linux cross-UID proof

Provided scripts have **not** run against Linux here. macOS ran actual processes
under one UID, including real-kernel rejection when that UID was excluded.
The new Linux proof uses both existing service UIDs; it does not create a user.
Core UID is allowed. Hermes UID, although the namespace owner and a member of
the group, is deliberately rejected as a client, including forged Core UID JSON.
The Core process independently observes the actual Hermes server UID through
`SO_PEERCRED`; actual connect/disconnect/readback calls cross the socket.
The test adapter in that proof is explicitly a fixture. The retained native
lifecycle suite must separately run on the real candidate.

C0 must use an isolated Linux checkout/copy of this exact candidate and explicit
existing user names. This is the exact staging/execution command; replace only
uppercase placeholders using already verified non-secret service metadata:

```sh
sudo env HERMES_USER=EXISTING_HERMES_SERVICE_USER \
  CORE_USER=EXISTING_CORE_SERVICE_USER \
  STOP_FILE=/ABS/C0_HOME/.control-plane/failover/STOP_REQUESTED \
  PYTHON=/ABS/PYTHON_3_11_OR_NEWER \
  bash /ABS/U07/tests/features/connections/stage_cross_uid_linux_a4.sh
```

The script validates Linux, existing distinct non-root UIDs, existing shared GID
and both memberships before staging. It uses `mktemp -d /tmp/u07-a4.XXXXXX` and
only `install -d/-o/-g/-m` and chmod on new isolated directories/files. It never
writes production paths or changes systemd, accounts, groups, ACLs or network.
It stages Hermes config `0700/0600`, Hermes/shared IPC `02710/0660`, root-owned
readable test tools, and launches the two local test processes by dropping UID/GID
and using their **existing** supplementary memberships. Parent root only manages
staging/child credentials and receipts; no bridge serves under root.

Output `/tmp/u07-a4.XXXXXX/evidence/` has exact commands, observed exits, server/
allowed/denied logs, actual IDs/groups/kernel label and fixed input hashes.
A new staging/evidence directory is required on each run; old data is preserved.
No SSH/external access, credentials, full native boot or live provider effects.
Worker ran only `bash -n`, Python compile and the explicit Darwin NOT_RUN guard.
Do not call this script verified Linux evidence until C0 returns its receipt.

C0 also runs the retained native suite on the assembled sibling U07/U08 tree:

```sh
PYTHONDONTWRITEBYTECODE=1 /ABS/PYTHON_3_11 tests/features/connections/verify_native_candidate_a4.py \
  --output /ABS/NEW_RECEIPT_DIR \
  --lab-head C0_VERIFIED_LAB_HEAD --backend-head C0_VERIFIED_BACKEND_HEAD
```

Requires aiohttp/httpx and read-only U08 `bili_api.py`, `ui26_preferences.py` and
producer contract at the sibling paths hashed in the receipt; no dependency
installation is performed. This script does not itself change service UIDs.

## Exact Bili constructor / U08 consumer contract

Actual U08 direct producer files were read, not modified:
`U08/tests/features/preferences/U08-a3-producer-contract.md` and
`U08/.local/backend/deploy/mimi-bili/{bili_api.py,ui26_preferences.py}`.
U08's additive `BiliAPI.collect(aid, folder_id)` and `BiliAPI.follow(mid)` are the
installed operations. They perform real writes only when their consumer invokes
them; U07 never invokes them during probe, connect or capability checks.

```python
# I0 uses the SAME account-bound API instance actually installed in the U08 job.
# Its existing cookie/CSRF loaders remain host-owned. No credential reads here.
source = BilibiliSource(
    host_cookie_reader, actual_account_mid, lifecycle=dedicated_bili_lifecycle,
    installed_operations={'collect': installed_bili_api.collect,
                          'follow': installed_bili_api.follow})
host_sources[(principal, scope_profile)]['bilibili'] = source
# Host approval is a separate current map, changed ONLY by real host authority.
# Include collect/follow there only if currently granted by the host.
service = compose(store, sources=host_sources, grants=current_host_grants)
current_bili_grant = U07BiliGrant(service, current_u07_identity,
                                account_mid=actual_account_mid)
```

`installed_operations` is optional, defaults to `{}`. Only `collect` and `follow`
keys with callable implementations are accepted; the mapping is copied and
exposed read-only. Omit an operation if its actual implementation is not installed
for this bound account. Boolean/string capability claims and unknown ops reject.
This is a **trusted host declaration**, not introspection proving credentials,
provider write permission or job wiring. I0 must bind the exact current account
and same concrete methods its U08 consumer uses; don't supply unused marker
callbacks or accept a map/factory name from the browser/model. Replace the source
through trusted host composition if installed operations change.

`probe` still requires actual authenticated nav account MID to match account_id
before projecting `read` + explicitly installed operation names. Successful nav
alone remains read-only. Capability is not a grant. `read_binding` still requires
current principal/profile/session scope, current matching enabled Core binding,
fresh healthy authenticated account and exact current operation host grant.
`U07BiliGrant` maps browse->read, collect->collect, follow->follow without changes.
Revocation or uninstall denies subsequent checks even after a historic successful
connect receipt is replayed. No schema migration/ratings/policy defaults or real
Bili writes were introduced.

## Remaining gates / rollback

I0 still owns shared mount/auth/registration, selected-host candidate composition,
actual U08 account/job method installation and grant authority. C0 owns subsequent
independent gpt-6-luna high review, actual Linux two-UID receipt, real native
candidate run and final acceptance. No final acceptance is claimed here.

Rollback only the a4 deltas in the two allocated backend files and this attempt's
own test artifacts; preserve original a3 mode/evidence, all bindings, receipts,
Core/provider data and credentials. In stopped isolated candidate restore the
known a3 helper/config/client together if returning to sameUID, or stop the bridge
until compatible config is supplied. Do not change service users to force a3 to
fit this host. Stop isolated processes before removing only their matching fresh
staged socket/config; never delete pre-existing endpoints or evidence.
