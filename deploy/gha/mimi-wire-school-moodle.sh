#!/usr/bin/env bash
# C0 only: broker runs inside Core, so this is a new schema-18 Core release.
# No worker deployment; no Core socket/group/ACL grant to the school user.
# Estimated outage 10-60s plus live read verification, not measured.
set -eEuo pipefail
umask 022
LEAN=${WIRE_SCHOOL_MOODLE_LEAN:-/opt/assisthub-lean}
RUNTIME=${WIRE_SCHOOL_MOODLE_RUNTIME:-/etc/assisthub-school/runtime.json}
PY=${WIRE_SCHOOL_MOODLE_PYTHON:-/opt/assisthub-lean/closeout-venv/bin/python}
SCHOOL_PY=${WIRE_SCHOOL_MOODLE_SCHOOL_PYTHON:-/opt/assisthub-school/venv/bin/python}
BK=${WIRE_SCHOOL_MOODLE_BACKUPS:-/root/runcaihub-backups}/mimi-wire-school-moodle-$(date -u +%Y%m%dT%H%M%S)-$$
UNIT=assisthub-school.service
SCHOOL_USER=''; SCHOOL_HOME=''; OLD=''; NEW=''; CORE_CANDIDATE=''; SCHOOL_CANDIDATE=''
FROZEN=0; CHANGED=0
step() { printf '%s\n' "$1"; }
switch_to() { ln -sfn "$1" "$LEAN/current.new"; mv -T "$LEAN/current.new" "$LEAN/current"; }
helper() { env PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$NEW/core:$NEW" "$PY" -B -m adapters.secretary_school.school_moodle "$@"; }
rollback() {
  trap - ERR HUP INT TERM
  set +e
  local failed=0
  step 'ROLLBACK school Moodle; backups retained'
  if (( FROZEN )); then
    systemctl stop "$UNIT" assisthub-core.service || { step 'ROLLBACK FAILED: stop failed'; exit 1; }
    if (( CHANGED )); then
      helper restore "$BK/config.yaml" "$SCHOOL_HOME/config.yaml" || failed=1
      helper restore "$BK/runtime.json" "$RUNTIME" || failed=1
      switch_to "$OLD" || failed=1
    fi
    # Same schema: never restore the old DB over new receipts/business writes.
    if (( failed == 0 )); then
      systemctl restart assisthub-core.service || failed=1
      systemctl restart "$UNIT" || failed=1
      systemctl is-active --quiet assisthub-core.service "$UNIT" || failed=1
    fi
  fi
  [[ -z "$CORE_CANDIDATE" ]] || rm -f "$CORE_CANDIDATE" || failed=1
  [[ -z "$SCHOOL_CANDIDATE" ]] || rm -f "$SCHOOL_CANDIDATE" || failed=1
  if (( failed )); then step 'ROLLBACK incomplete; C0 recovery required'; fi
  exit 1
}
trap rollback ERR HUP INT TERM
step PREFLIGHT
[[ "$(id -u)" = 0 ]]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]]
[[ -f "${SRC_TGZ:?SRC_TGZ required}" && -x "$PY" && -x "$SCHOOL_PY" ]]
CORE_USER=$(systemctl show assisthub-core.service --property=User --value)
[[ "$CORE_USER" =~ ^[a-z_][a-z0-9_-]*$ && "$CORE_USER" != root ]]
SHOWN=$(systemctl show "$UNIT" -p User -p Environment)
TARGET=$("$PY" - "$SHOWN" <<'PYTARGET'
import pathlib, re, shlex, sys
try:
    rows=sys.argv[1].splitlines()
    users=[r.removeprefix('User=') for r in rows if r.startswith('User=')]
    environments=[r.removeprefix('Environment=') for r in rows if r.startswith('Environment=')]
    if len(users)!=1 or len(environments)!=1: raise ValueError()
    user=users[0]
    if not re.fullmatch('[a-z_][a-z0-9_-]*',user) or user=='root': raise ValueError()
    homes=[v.partition('=')[2] for v in shlex.split(environments[0]) if v.startswith('HERMES_HOME=')]
    if len(homes)!=1: raise ValueError()
    home=homes[0]
    if not pathlib.Path(home).is_absolute() or any(ord(c)<32 for c in home): raise ValueError()
except Exception:
    raise SystemExit('ABORT school service target missing or ambiguous')
print(user+'\n'+home)
PYTARGET
)
SCHOOL_USER=${TARGET%%$'\n'*}; SCHOOL_HOME=${TARGET#*$'\n'}
# Production identities are distinct; test doubles still supply unit readback.
[[ "$SCHOOL_USER" != "$CORE_USER" || -n "${WIRE_SCHOOL_MOODLE_LEAN:-}" ]]
OLD=$(readlink -f "$LEAN/current"); [[ -d "$OLD" ]]
NEW="$LEAN/releases/$SRC_REV-school-moodle"
[[ ! -e "$NEW" && ! -e "$NEW.tmp" ]]
CORE_CANDIDATE="$(dirname "$RUNTIME")/school-moodle-$SRC_REV-candidate.json"
SCHOOL_CANDIDATE="$SCHOOL_HOME/.school-moodle-$SRC_REV-candidate.yaml"
[[ ! -e "$CORE_CANDIDATE" && ! -L "$CORE_CANDIDATE" && ! -e "$SCHOOL_CANDIDATE" && ! -L "$SCHOOL_CANDIDATE" ]]
node -e 'if(Number(process.versions.node.split(".")[0])<20)process.exit(1)'
step BACKUP
install -d -m 0700 "$BK"
cp -a "$RUNTIME" "$BK/runtime.json"
cp -a "$SCHOOL_HOME/config.yaml" "$BK/config.yaml"
step CANDIDATE
mkdir "$NEW.tmp"
tar -xzf "$SRC_TGZ" --no-same-owner --no-same-permissions -C "$NEW.tmp" adapters core deploy attendance/moodle ops sre
mv "$NEW.tmp" "$NEW"
# Preserve installed Node dependencies, never fetch packages at deployment.
docker cp assisthub-moodle:/app/node_modules "$NEW/attendance/moodle/node_modules"
chown -R root:root "$NEW"
chmod -R u=rwX,go=rX "$NEW"
helper runtime-candidate "$RUNTIME" "$CORE_CANDIDATE" "$LEAN/current"
chown "$CORE_USER:$CORE_USER" "$CORE_CANDIDATE"; chmod 0600 "$CORE_CANDIDATE"
helper school-candidate "$SCHOOL_HOME/config.yaml" "$SCHOOL_CANDIDATE" "$SCHOOL_USER"
helper check-binding "$CORE_CANDIDATE" "$SCHOOL_CANDIDATE" "$SCHOOL_USER"
CORE_SOCKET=$(helper core-socket "$RUNTIME")
DB=$("$PY" - "$RUNTIME" <<'PYDB'
import json,sys
with open(sys.argv[1]) as stream: print(json.load(stream)['core']['db'])
PYDB
)
step SERVICE_PREFLIGHT
# Reuse host's existing Moodle drop-in without rewriting/printing any secrets.
AUTH=/var/lib/assisthub-core/moodle-auth/session.json
STAGING=/var/lib/assisthub-core/moodle-staging
runuser -u "$CORE_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$NEW/core:$NEW" \
  MOODLE_GATEWAY_AUTH_STATE_REF="$AUTH" ASSISTHUB_MATERIAL_STAGING_DIR="$STAGING" \
  "$PY" -B -m adapters.secretary_school.school_moodle preflight-core "$CORE_CANDIDATE" > "$BK/core-preflight.log" 2>&1
runuser -u "$CORE_USER" -- node --input-type=module -e "await import('file://$NEW/attendance/moodle/gateway/wire_cli.mjs')" >> "$BK/core-preflight.log" 2>&1
runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$NEW/core:$NEW" \
  "$SCHOOL_PY" -B -m adapters.secretary_school.school_moodle preflight-school "$SCHOOL_CANDIDATE" "$SCHOOL_USER" "$LEAN/current" > "$BK/school-preflight.log" 2>&1
runuser -u "$SCHOOL_USER" -- test ! -r "$CORE_SOCKET"
runuser -u "$SCHOOL_USER" -- test ! -w "$CORE_SOCKET"
env PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$NEW/core:$NEW" "$PY" -B -m adapters.moodle_gateway.deployment check_schema "$DB"
step FREEZE
FROZEN=1
systemctl stop "$UNIT" assisthub-core.service
env PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$NEW/core:$NEW" "$PY" -B -m adapters.moodle_gateway.deployment snapshot "$DB" "$BK/core.sqlite"
helper check-baseline "$RUNTIME" "$BK/runtime.json"
helper check-baseline "$SCHOOL_HOME/config.yaml" "$BK/config.yaml"
step SWITCH
CHANGED=1
helper apply "$CORE_CANDIDATE" "$RUNTIME" "$BK/runtime.json"
helper apply "$SCHOOL_CANDIDATE" "$SCHOOL_HOME/config.yaml" "$BK/config.yaml"
switch_to "$NEW"
systemctl restart assisthub-core.service
systemctl restart "$UNIT"
step VERIFY
systemctl is-active --quiet assisthub-core.service "$UNIT"
runuser -u "$SCHOOL_USER" -- test ! -r "$CORE_SOCKET"
runuser -u "$SCHOOL_USER" -- test ! -w "$CORE_SOCKET"
runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$NEW/core:$NEW" \
  "$SCHOOL_PY" -B -m adapters.secretary_school.school_moodle preflight-school "$SCHOOL_HOME/config.yaml" "$SCHOOL_USER" "$LEAN/current"
# Exactly one current search, via AuthenticatedBridge -> signed broker socket.
# Only status/count are printed; no material, account ID, credential or URL.
runuser -u "$SCHOOL_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$NEW/core:$NEW" \
  "$SCHOOL_PY" -B -m adapters.secretary_school.school_moodle verify-search "$SCHOOL_HOME/config.yaml" "${MOODLE_VERIFY_QUERY:-MGM3782}"
env PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$NEW/core:$NEW" "$PY" -B -m adapters.moodle_gateway.deployment check_schema "$DB"
rm -f "$CORE_CANDIDATE" "$SCHOOL_CANDIDATE"
trap - ERR HUP INT TERM
step 'VERIFIED school Moodle P0 through signed broker; schema 18; no export/send'
