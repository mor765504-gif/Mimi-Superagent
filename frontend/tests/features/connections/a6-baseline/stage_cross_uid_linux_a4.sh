#!/usr/bin/env bash
# C0 ONLY, on an isolated Linux host, using existing service accounts/groups.
# Optional HERMES_UNIT + CORE_UNIT copy verified current runtime groups, including
# systemd SupplementaryGroups; expected User/Group must match /proc credentials.
# This script never modifies accounts, groups, services or production paths.
set -euo pipefail
: "${HERMES_USER:?set existing native Hermes service user}"
: "${CORE_USER:?set existing Core service user}"
: "${STOP_FILE:?set C0 absolute STOP_REQUESTED path}"
SHARED_GROUP=assisthub-notify
PYTHON=${PYTHON:-/usr/bin/python3}
HERMES_GROUP=${HERMES_GROUP:-$(id -gn "$HERMES_USER")}
CORE_GROUP=${CORE_GROUP:-$(id -gn "$CORE_USER")}
[[ $(uname -s) == Linux && $(id -u) == 0 ]]
[[ $STOP_FILE = /* && ! -e $STOP_FILE ]]
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
bridge_path="$script_dir/../../../.local/backend/deploy/hermes/ui26_connections_bridge.py"
"$PYTHON" -c 'import sys; assert sys.version_info >= (3, 11)'
identity_args=(--hermes-user "$HERMES_USER" --core-user "$CORE_USER"
  --hermes-group "$HERMES_GROUP" --core-group "$CORE_GROUP" --group "$SHARED_GROUP")
if [[ -n ${HERMES_UNIT:-} || -n ${CORE_UNIT:-} ]]; then
  : "${HERMES_UNIT:?select both existing units}"
  : "${CORE_UNIT:?select both existing units}"
  identity_args+=(--hermes-unit "$HERMES_UNIT" --core-unit "$CORE_UNIT")
fi
# Read-only preflight before even allocating a fresh isolated staging directory.
PYTHONDONTWRITEBYTECODE=1 "$PYTHON" "$script_dir/verify_cross_uid_linux_a4.py" \
  --stage /tmp/u07-a5-preflight-not-created --bridge "$bridge_path" \
  "${identity_args[@]}" --stop-file "$STOP_FILE" --check-identities
stage=$(mktemp -d /tmp/u07-a4.XXXXXX)
# Only fresh, explicitly named isolated paths are chmod/chown'd by these installs.
chmod 0711 "$stage"
install -d -o "$HERMES_USER" -g "$HERMES_GROUP" -m 0700 "$stage/config"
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
install -o "$HERMES_USER" -g "$HERMES_GROUP" -m 0600 "$stage/bridge.pending.json" "$stage/config/bridge.json"
rm -- "$stage/bridge.pending.json"
printf 'Isolated staging path (preserved): %s\n' "$stage"
[[ ! -e $STOP_FILE ]]
PYTHONDONTWRITEBYTECODE=1 "$PYTHON" "$stage/tools/proof.py" --stage "$stage" \
  --bridge "$stage/tools/bridge.py" "${identity_args[@]}" --stop-file "$STOP_FILE"
