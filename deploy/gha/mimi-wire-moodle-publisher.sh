#!/usr/bin/env bash
# C0 only. New public release, unchanged schema 18; never sends a message.
# Usage: SRC_REV=... SRC_TGZ=... bash ... deploy
# rollback <deployment-backup-dir> restores runtime and removes the drop-in.
set -eEuo pipefail
umask 022
exec 3>&1
LEAN=/opt/assisthub-lean
RUNTIME=/etc/assisthub-school/runtime.json
DB=/var/lib/assisthub-core/core.db
LARK_ENV=/etc/assisthub-core/lark.env
P34_ENV=/etc/assisthub-core/p34.env
DROPIN=/etc/systemd/system/assisthub-core.service.d/70-moodle-publisher.conf
PYTHON="$LEAN/closeout-venv/bin/python"
BK=/root/runcaihub-backups/mimi-wire-moodle-publisher-$(date -u +%Y%m%dT%H%M%S)-$$
OLD=''; NEW=''; CANDIDATE=''; CANDIDATE_OWNED=0; FROZEN=0; CHANGED=0; BINDING_CHANGED=0; HAD_DROPIN=0; DEPENDENTS=''
step() { printf '%s\n' "$1"; }
switch_to() { ln -sfn "$1" "$LEAN/current.new"; mv -T "$LEAN/current.new" "$LEAN/current"; }
# Values stay inside root Python memory, never shell variables, argv or logs.
# No sourcing of env files; read only the two named non-secret chat bindings.
delivery_binding() {
  python3 -I - "$1" "${3:-$RUNTIME}" "$P34_ENV" "$LARK_ENV" "${2:-}" <<'PY'
import json, os, stat, sys, tempfile
from pathlib import Path

def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('regular_file_required')
    return info

def config(path):
    regular(path)
    value = json.loads(path.read_bytes())
    if not isinstance(value.get('moodle_gateway'), dict):
        raise ValueError('moodle_gateway_required')
    return value

def chat(path, name):
    regular(path)
    found = []
    with path.open() as f:
        for line in f:
            key, sep, value = line.partition('=')
            if sep and key.strip() == name:
                value = value.strip()
                if len(value) >= 2 and value[0] in ('"', "'") and value[-1] == value[0]:
                    value = value[1:-1]
                if not value or any(c.isspace() or c in ('"', "'", '\\') for c in value):
                    raise ValueError('chat_binding_required')
                found.append(value)
    if len(found) != 1:
        raise ValueError('chat_binding_required')
    return found[0]

def atomic(path, payload, info):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.moodle-binding-')
    try:
        with os.fdopen(fd, 'wb') as f:
            # chown before chmod: chown can clear mode bits on some systems.
            current = os.fstat(f.fileno())
            if (current.st_uid, current.st_gid) != (info.st_uid, info.st_gid):
                os.fchown(f.fileno(), info.st_uid, info.st_gid)
            os.fchmod(f.fileno(), stat.S_IMODE(info.st_mode))
            f.write(payload); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

try:
    action, runtime, p34, lark, backup = sys.argv[1:]
    runtime = Path(runtime)
    info = regular(runtime)
    if action in ('check_restore', 'restore'):
        backup = Path(backup)
        backup_info = regular(backup)
        config(backup)
        if action == 'restore':
            atomic(runtime, backup.read_bytes(), backup_info)
    elif action in ('check', 'patch', 'verify'):
        value = config(runtime)
        def binding(value):
            gateway = value['moodle_gateway']
            if 'delivery_binding' in gateway:
                return gateway['delivery_binding']  # Preserve even empty: fail closed.
            recipient = chat(Path(p34), 'DEFAULT_CHAT_ID')
            if recipient != chat(Path(lark), 'ASSISTHUB_LARK_STATUS_CHAT_ID'):
                raise ValueError('chat_binding_mismatch')
            return {'chat_ref': recipient}
        expected_binding = binding(value)
        if action == 'patch':
            value['moodle_gateway']['delivery_binding'] = expected_binding
            atomic(runtime, (json.dumps(value, ensure_ascii=False) + '\n').encode(), info)
        elif action == 'verify':
            expected = config(Path(backup))
            expected['moodle_gateway']['delivery_binding'] = binding(expected)
            if value != expected:
                raise ValueError('runtime_readback_mismatch')
    else:
        raise ValueError('binding_operation')
except Exception:
    sys.stderr.write('publisher delivery binding check failed; private diagnostics suppressed\n')
    raise SystemExit(1)
PY
}
rollback() {
  trap - ERR HUP INT TERM
  set +e
  step ROLLBACK >&3
  if (( CANDIDATE_OWNED )); then rm -f "$CANDIDATE" || exit 1; fi
  if (( FROZEN )); then
    systemctl stop $DEPENDENTS assisthub-core || { step 'ROLLBACK FAILED: stop failed'; exit 1; }
    if (( CHANGED )); then
      rm -f "$DROPIN.new" || exit 1
      switch_to "$OLD" || exit 1
      if (( BINDING_CHANGED )); then delivery_binding restore "$BK/runtime.json" || exit 1; fi
      if (( HAD_DROPIN )); then cp -a "$BK/publisher.conf" "$DROPIN" || exit 1; else rm -f "$DROPIN" || exit 1; fi
      systemctl daemon-reload || exit 1
    fi
    # Schema is unchanged; never discard post-switch receipts by restoring DB.
    systemctl restart assisthub-core $DEPENDENTS || { step 'ROLLBACK FAILED: restart failed'; exit 1; }
    systemctl is-active assisthub-core $DEPENDENTS || exit 1
  fi
  exit 1
}
trap rollback ERR HUP INT TERM
step PREFLIGHT
[ "$(id -u)" = 0 ]
MODE=${1:-deploy}
[[ "$MODE" == deploy || "$MODE" == rollback ]]
CORE_USER=$(systemctl show assisthub-core --property=User --value)
[[ "$CORE_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] && [ "$CORE_USER" != root ]
OLD=$(readlink -f "$LEAN/current"); [ -d "$OLD" ]
# Same reverse-dependency handling as mimi-wire-moodle-core.sh.
for unit in $(systemctl list-dependencies --reverse --plain --no-legend assisthub-core); do
  case "$unit" in assisthub-core.service) continue;; *.service) ;; *) continue;; esac
  if systemctl is-active --quiet "$unit"; then DEPENDENTS="$DEPENDENTS $unit"; fi
done
if [[ "$MODE" == rollback ]]; then
  # An explicit source avoids selecting a failed attempt or unrelated backup.
  RESTORE_BK=${2:?deployment backup directory required for rollback}
  delivery_binding check_restore "$RESTORE_BK/runtime.json"
  step BACKUP
  install -d -m 0700 "$BK"
  cp -a "$RUNTIME" "$BK/runtime.json"
  if [ -f "$DROPIN" ]; then HAD_DROPIN=1; cp -a "$DROPIN" "$BK/publisher.conf"; fi
  FROZEN=1
  systemctl stop $DEPENDENTS assisthub-core
  CHANGED=1
  BINDING_CHANGED=1
  delivery_binding restore "$RESTORE_BK/runtime.json"
  rm -f "$DROPIN"
  systemctl daemon-reload
  systemctl restart assisthub-core $DEPENDENTS
  systemctl is-active assisthub-core $DEPENDENTS
  trap - ERR HUP INT TERM
  step 'VERIFIED runtime restored; publisher drop-in removed; no send'
  exit 0
fi
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]]
[ -f "${SRC_TGZ:?SRC_TGZ required}" ] && [ -f "$RUNTIME" ] && [ -f "$LARK_ENV" ]
[ -x "$PYTHON" ]
NEW="$LEAN/releases/$SRC_REV-wire-moodle-publisher"
[ ! -e "$NEW" ] && [ ! -e "$NEW.tmp" ]
[ ! -e "$DROPIN.new" ]
delivery_binding check
# Names only. Never source the credential file or print/store any values.
python3 -I - "$LARK_ENV" <<'PY'
import sys
try:
    with open(sys.argv[1]) as f:
        names = {line.partition('=')[0].strip() for line in f
                 if line.strip() and not line.lstrip().startswith('#') and '=' in line}
    assert {'FEISHU_APP_ID', 'FEISHU_APP_SECRET', 'FEISHU_DOMAIN'} <= names
except Exception:
    sys.stderr.write('publisher credential names check failed\n')
    raise SystemExit(1)
PY
step BACKUP
install -d -m 0700 "$BK"
printf '%s\n' "$OLD" > "$BK/release.before"
cp -a "$RUNTIME" "$BK/runtime.json"
if [ -f "$DROPIN" ]; then HAD_DROPIN=1; cp -a "$DROPIN" "$BK/publisher.conf"; fi
# Discovery uses the existing P0 overview; it never calls a Moodle read/export.
tool_list() {
  runuser -u "$CORE_USER" -- env PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$1/core:$1" "$PYTHON" -I - "$1" "$RUNTIME" "$2" <<'PY'
import json, sys
sys.path[:0] = [sys.argv[1] + '/core', sys.argv[1]]
from assisthub_core.tools.mcp_server import CoreDispatcher, handle_message
with open(sys.argv[2]) as f:
    config = json.load(f)
listed = handle_message({'id': 1, 'method': 'tools/list'}, CoreDispatcher(config['core']['socket']))
names = sorted(t['name'] for t in listed['result']['tools'])
assert len(names) == len(set(names))
assert {'get_moodle_assignments', 'search_moodle', 'read_moodle', 'get_moodle_assignment_bundle',
        'get_moodle_changes', 'export_moodle_materials'} <= set(names)
print(json.dumps(names))
PY
}
tool_list "$OLD" moodle-publisher-tools-before > "$BK/tools.before.json"
step CANDIDATE
# 3529b0a85411-wire-moodle predates #195 and this factory injection.
# Always publish the reviewed archive; a drop-in alone cannot update runtime code.
mkdir "$NEW.tmp"
tar -xzf "$SRC_TGZ" --no-same-owner --no-same-permissions -C "$NEW.tmp" adapters core deploy attendance/moodle ops sre
mv "$NEW.tmp" "$NEW"
docker cp assisthub-moodle:/app/node_modules "$NEW/attendance/moodle/node_modules"
chown -R root:root "$NEW"
chmod -R u=rwX,go=rX "$NEW"
step SERVICE_PREFLIGHT
CANDIDATE=/etc/assisthub-school/moodle-publisher-$SRC_REV-candidate.json
[ ! -e "$CANDIDATE" ]
CANDIDATE_OWNED=1
cp -a "$RUNTIME" "$CANDIDATE"
delivery_binding patch '' "$CANDIDATE"
runuser -u "$CORE_USER" -- test -r "$NEW/adapters/secretary_school/core_runtime.py"
# Assemble the real factory under the service UID using synthetic credentials.
# No credential file reads, Node call, Store writer, upload or token request.
runuser -u "$CORE_USER" -- env PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH="$NEW/core:$NEW" "$PYTHON" -I - "$NEW" "$CANDIDATE" moodle-publisher-preflight > "$BK/service-preflight.log" 2>&1 <<'PY'
import json, sys
sys.path[:0] = [sys.argv[1] + '/core', sys.argv[1]]
from adapters.moodle_gateway.runtime import runtime_factory, publisher_status
from adapters.moodle_gateway.ports import DocumentPublisher, MoodleLarkFiles
from adapters.p34_host.documents import LarkHTTP
from adapters.moodle_gateway.lark_transport import MoodleLarkHTTP
from assisthub_core.contracts import SCHEMA_VERSION
assert SCHEMA_VERSION == 18
with open(sys.argv[2]) as f:
    config = json.load(f)['moodle_gateway']
env = {'ASSISTHUB_MATERIAL_STAGING_DIR': config['staging_dir'],
       'MOODLE_GATEWAY_AUTH_STATE_REF': '/var/lib/assisthub-core/moodle-auth/session.json',
       'FEISHU_APP_ID': 'synthetic-preflight-id', 'FEISHU_APP_SECRET': 'synthetic-preflight-secret',
       'FEISHU_DOMAIN': 'lark'}
def forbid(*args, **kwargs):
    raise AssertionError('preflight_external_io_forbidden')
LarkHTTP.request = forbid
MoodleLarkHTTP.request = forbid
service = runtime_factory(config, environ=env)(None, owner_ref=config['owner_ref'], scope='shared')
assert isinstance(service.publisher, DocumentPublisher)
assert isinstance(service.publisher.documents, MoodleLarkFiles)
assert service.publisher.documents.chat == config['delivery_binding']['chat_ref']
assert publisher_status(environ=env) == 'configured'
assert not {'FEISHU_APP_ID', 'FEISHU_APP_SECRET', 'FEISHU_DOMAIN'} & service.node.env.keys()
print('publisher assembly preflight=ok')
PY
export PYTHONPATH="$NEW/core:$NEW" PYTHONDONTWRITEBYTECODE=1
python3 -m adapters.moodle_gateway.deployment check_schema "$DB"
step FREEZE
FROZEN=1
systemctl stop $DEPENDENTS assisthub-core
python3 -m adapters.moodle_gateway.deployment snapshot "$DB" "$BK/core.sqlite"
step SWITCH
CHANGED=1
BINDING_CHANGED=1
delivery_binding restore "$CANDIDATE"
install -d -m 0755 "$(dirname "$DROPIN")"
# Only an EnvironmentFile directive. systemd reads it as root: no new groups,
# file permissions, credential copies or changes to school/broker isolation.
printf '[Service]\nEnvironmentFile=%s\n' "$LARK_ENV" > "$DROPIN.new"
chmod 0644 "$DROPIN.new"
mv -f "$DROPIN.new" "$DROPIN"
switch_to "$NEW"
systemctl daemon-reload
systemctl restart assisthub-core $DEPENDENTS
step VERIFY
systemctl is-active assisthub-core $DEPENDENTS
delivery_binding verify "$BK/runtime.json"
tool_list "$NEW" moodle-publisher-tools-after > "$BK/tools.after.json"
cmp -s "$BK/tools.before.json" "$BK/tools.after.json"
# root-only in-memory read of the actual systemd process environment. Never
# output any environment value or save it to a file/log/service-user argv.
PID=$(systemctl show assisthub-core --property=MainPID --value)
[[ "$PID" =~ ^[1-9][0-9]*$ ]]
python3 -I - "$NEW" "$PID" <<'PY'
import sys
sys.path[:0] = [sys.argv[1] + '/core', sys.argv[1]]
try:
    from adapters.moodle_gateway.runtime import publisher_status
    with open('/proc/' + sys.argv[2] + '/environ', 'rb') as f:
        records = f.read().split(b'\0')
    wanted = {'FEISHU_APP_ID', 'FEISHU_APP_SECRET', 'FEISHU_DOMAIN'}
    env = {}
    for record in records:
        key, sep, value = record.partition(b'=')
        name = key.decode(errors='replace')
        if sep and name in wanted:
            if name in env:
                raise ValueError('duplicate_environment_name')
            env[name] = value.decode()
    assert publisher_status(environ=env) == 'configured'
except Exception:
    sys.stderr.write('publisher process configuration check failed\n')
    raise SystemExit(1)
print('publisher=configured')
PY
rm -f "$CANDIDATE"
CANDIDATE=''
CANDIDATE_OWNED=0
trap - ERR HUP INT TERM
step 'VERIFIED Core active; tools unchanged; publisher configured; no send'
