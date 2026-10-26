#!/usr/bin/env bash
# C0 ONLY, on an isolated Linux host, using existing service accounts/groups.
# This script never modifies accounts, groups, services or production paths.
set -euo pipefail
: "${HERMES_USER:?set existing native Hermes service user}"
: "${CORE_USER:?set existing Core service user}"
: "${STOP_FILE:?set C0 absolute STOP_REQUESTED path}"
SHARED_GROUP=assisthub-notify
PYTHON=${PYTHON:-/usr/bin/python3}
[[ $(uname -s) == Linux && $(id -u) == 0 ]]
[[ $STOP_FILE = /* && ! -e $STOP_FILE ]]
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
bridge_path="$script_dir/../../../.local/backend/deploy/hermes/ui26_connections_bridge.py"
"$PYTHON" - "$HERMES_USER" "$CORE_USER" "$SHARED_GROUP" <<'PY'
import grp, os, pwd, sys
assert sys.version_info >= (3, 11)
a, b = [pwd.getpwnam(x) for x in sys.argv[1:3]]
gid = grp.getgrnam(sys.argv[3]).gr_gid
assert a.pw_uid > 0 and b.pw_uid > 0 and a.pw_uid != b.pw_uid and gid > 0
for user in (a, b):
    assert gid in os.getgrouplist(user.pw_name, user.pw_gid), 'existing shared membership required'
PY
stage=$(mktemp -d /tmp/u07-a4.XXXXXX)
# Only fresh, explicitly named isolated paths are chmod/chown'd by these installs.
chmod 0711 "$stage"
install -d -o "$HERMES_USER" -g "$(id -gn "$HERMES_USER")" -m 0700 "$stage/config"
install -d -o "$HERMES_USER" -g "$SHARED_GROUP" -m 2710 "$stage/ipc"
install -d -o root -g root -m 0555 "$stage/tools"
install -o root -g root -m 0444 "$bridge_path" "$stage/tools/bridge.py"
install -o root -g root -m 0444 "$script_dir/verify_cross_uid_linux_a4.py" "$stage/tools/proof.py"
"$PYTHON" - "$stage" "$CORE_USER" "$SHARED_GROUP" <<'PY'
import grp, json, os, pathlib, pwd, sys
stage = pathlib.Path(sys.argv[1])
config = dict(socket=str(stage / 'ipc/bridge.sock'),
    bindings={'isolated': dict(profile='isolated', bot_id='isolated-bot')},
    access=dict(allowed_peer_uids=[pwd.getpwnam(sys.argv[2]).pw_uid],
                socket_group_gid=grp.getgrnam(sys.argv[3]).gr_gid))
path = stage / 'bridge.pending.json'
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as stream:
    json.dump(config, stream)
PY
install -o "$HERMES_USER" -g "$(id -gn "$HERMES_USER")" -m 0600 "$stage/bridge.pending.json" "$stage/config/bridge.json"
rm -- "$stage/bridge.pending.json"
printf 'Isolated staging path (preserved): %s\n' "$stage"
[[ ! -e $STOP_FILE ]]
PYTHONDONTWRITEBYTECODE=1 "$PYTHON" "$stage/tools/proof.py" --stage "$stage" \
  --bridge "$stage/tools/bridge.py" --hermes-user "$HERMES_USER" \
  --core-user "$CORE_USER" --group "$SHARED_GROUP" --stop-file "$STOP_FILE"
