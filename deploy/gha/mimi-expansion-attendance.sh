#!/usr/bin/env bash
# Reviewed script only; C0 + AUTH-6 before ops/mimi-deploy execution.
# Calendar is the default. Operator rollback may set ATTENDANCE_CALENDAR_SOURCE to
# legacy in the existing compose environment; this script does not change that setting.
# Steps: preflight -> backup runtime + pin old image -> unpack -> copy release files
# -> compose build -> existing extractor migrate -> switch -> compose up -> health gates.
# Outage estimate: 30-90s container replacement; build/migrate happen before switch.
# Verification can wait up to 20 minutes for the 15-minute full-sync / Core health bridge.
# Rollback restores old release/files/image. PG migrate must be backward compatible:
# no destructive down-migration; retained PG state is not restored by this script.
set -eEuo pipefail
umask 077
# Keep rollback receipts visible even when the failing command has private log redirection.
exec 3>&1
BASE=/opt/assisthub/attendance
MOODLE=/opt/assisthub/moodle
BK=/root/runcaihub-backups/mimi-expansion-attendance-$(date -u +%Y%m%dT%H%M%S)-$$
PROJECT=''; OLD=''; OLD_IMAGE=''; OLD_REF=''; NEW=''; MUTATED=0; SWITCHED=0; IMAGE_PINNED=0
step() { printf '%s\n' "$1"; }
switch_to() { ln -sfn "$1" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"; }
compose() { docker compose --project-name "$PROJECT" --project-directory "$MOODLE" "$@"; }
rollback() {
  trap - ERR HUP INT TERM
  set +e
  step "ROLLBACK attendance (line $1); backups retained" >&3
  if (( MUTATED )); then
    # Restore exact files, including compose overrides; preserve mounted /data/spool.
    if [ -d "$MOODLE" ]; then mv "$MOODLE" "$BK/failed-moodle" || exit 1; fi
    cp -a "$BK/moodle" "$MOODLE" || exit 1
    if (( IMAGE_PINNED )); then docker tag "$ROLLBACK_TAG" "$OLD_REF" || exit 1; fi
  fi
  if (( SWITCHED )); then
    switch_to "$OLD" || exit 1
    compose up -d --no-build --force-recreate || exit 1
    docker inspect --format='{{.State.Health.Status}}' assisthub-moodle >&3
    systemctl is-active assisthub-core >&3
  fi
  exit 1
}
trap 'rollback "$LINENO"' ERR HUP INT TERM

step PREFLIGHT
[ "$(id -u)" = 0 ]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]] || false
[ -f "${SRC_TGZ:?SRC_TGZ required}" ]
NEW="$BASE/releases/$SRC_REV-mimi-expansion"
[ ! -e "$NEW" ] && [ ! -e "$NEW.tmp" ] || false
OLD=$(readlink -f "$BASE/current")
[ -d "$OLD" ] && [ -f "$MOODLE/compose.yaml" ] || false
OLD_IMAGE=$(docker inspect --format='{{.Image}}' assisthub-moodle)
OLD_REF=$(docker inspect --format='{{.Config.Image}}' assisthub-moodle)
[[ "$OLD_IMAGE" == sha256:* ]] && [ -n "$OLD_REF" ] && [[ "$OLD_REF" != *@* ]] || false
PROJECT=$(docker inspect --format='{{index .Config.Labels "com.docker.compose.project"}}' assisthub-moodle)
SERVICE=$(docker inspect --format='{{index .Config.Labels "com.docker.compose.service"}}' assisthub-moodle)
[[ "$PROJECT" =~ ^[a-z0-9][a-z0-9_-]*$ ]] && [ "$SERVICE" = moodle-collector ] || false
ROLLBACK_TAG="moodle-rollback:$SRC_REV-$(date -u +%Y%m%dT%H%M%S)-$$"

step BACKUP
install -d -m 0700 "$BK"
printf '%s\n' "$OLD" > "$BK/previous-release"
printf '%s\n%s\n' "$OLD_IMAGE" "$OLD_REF" > "$BK/previous-image"
cp -a "$MOODLE" "$BK/moodle"
docker tag "$OLD_IMAGE" "$ROLLBACK_TAG"
IMAGE_PINNED=1
step UNPACK
mkdir "$NEW.tmp"
tar -xzf "$SRC_TGZ" --no-same-owner -C "$NEW.tmp" attendance
# The GHA archive is the whole monorepo; attendance release root is the subtree.
mv "$NEW.tmp/attendance" "$NEW"
rmdir "$NEW.tmp"
chown -R root:root "$NEW"
chmod -R u=rwX,go=rX "$NEW"
step SERVICE_READABILITY
# assisthub is the extractor/migration user below. Also check container build inputs
# with this non-root reader; the Docker build daemon can read the same public source.
# Exclude python -c's cwd entry so an old checkout cannot shadow the candidate.
if ! runuser -u assisthub -- test -r "$NEW/extractor/attendance/__main__.py" ||
   ! runuser -u assisthub -- test -r "$NEW/moodle/Dockerfile" ||
   ! runuser -u assisthub -- test -r "$NEW/moodle/entrypoint.sh" ||
   ! runuser -u assisthub -- env PYTHONPATH="$NEW/extractor" PYTHONDONTWRITEBYTECODE=1 \
       python3 -c 'import sys; sys.path = [p for p in sys.path if p]; import attendance.__main__'; then
  step 'ABORT: attendance release is unreadable or extractor import failed for service user'
  exit 1
fi
# Use the same file list as attendance/deploy/deploy.sh, with gateway + calendar.
FILES=(package.json entrypoint.sh collector.mjs assignment_titles.mjs calendar.mjs
  attendance_helpers.mjs attendance_capture.mjs attendance_watch.mjs login_monitor.mjs
  lean_spool.mjs lean_mapping.mjs gateway/auth.mjs gateway/cookie_jar.mjs
  gateway/transport.mjs gateway/contracts.mjs gateway/cli.mjs gateway/catalog.mjs
  gateway/content.mjs gateway/assignment.mjs gateway/files.mjs gateway/changes.mjs
  gateway/sync_bridge.mjs Dockerfile compose.yaml)
for file in "${FILES[@]}"; do [ -f "$NEW/moodle/$file" ]; done
MUTATED=1
mkdir -p "$MOODLE/gateway"
for file in "${FILES[@]}"; do cp -a "$NEW/moodle/$file" "$MOODLE/$file"; done
# Docker's gateway stage copies the whole directory: include additional new modules.
cp -a "$NEW/moodle/gateway/." "$MOODLE/gateway/"
step BUILD
compose build > "$BK/build.log" 2>&1
# Only check resolved environment; never print its private values.
python3 - attendance-transport "$MOODLE" <<'PY'
# attendance-transport
import json, subprocess, sys
try:
    resolved = json.loads(subprocess.check_output(['docker','compose','config','--format','json'],
                                                   cwd=sys.argv[2], stderr=subprocess.DEVNULL))
    env = resolved['services']['moodle-collector'].get('environment', {})
    assert 'MOODLE_TRANSPORT' not in env
except Exception:
    raise SystemExit('ABORT: expected unset Moodle transport (browser)')
PY
step MIGRATE
if [ -f "$NEW/extractor/attendance/__main__.py" ]; then
  # As in deploy.sh: systemd manager loads the existing secret, no source/cat/echo.
  systemd-run --quiet --wait --pipe --collect -p User=assisthub -p Group=assisthub \
    -p EnvironmentFile=/etc/runcaihub/secrets/neon-prod.env \
    -p WorkingDirectory="$NEW/extractor" \
    /opt/assisthub/intelligence-eval/venv/bin/python -m attendance migrate > "$BK/migrate.log" 2>&1
fi
step SWITCH
SWITCHED=1
switch_to "$NEW"
compose up -d --no-build --force-recreate > "$BK/compose-up.log" 2>&1
step VERIFY
# Poll actual container health; don't accept merely running/starting.
HEALTHY=0
for attempt in $(seq 1 60); do
  STATUS=$(docker inspect --format='{{.State.Health.Status}}' assisthub-moodle)
  if [ "$STATUS" = healthy ]; then HEALTHY=1; break; fi
  sleep 10
done
[ "$HEALTHY" = 1 ]
PYTHONPATH=/opt/assisthub-lean/current/core:/opt/assisthub-lean/current PYTHONDONTWRITEBYTECODE=1 \
python3 - attendance-verify <<'PY'
# attendance-verify
import json, pathlib, re, shlex, subprocess, sys, time
from assisthub_core.core_protocol import CoreClient
try:
    def prop(name):
        return subprocess.check_output(['systemctl','show','assisthub-core',
            '--property='+name,'--value'],text=True).strip()
    values = dict(i.split('=',1) for i in shlex.split(prop('Environment')) if '=' in i)
    raw = prop('EnvironmentFiles')
    if re.sub(r'\S+ \(ignore_errors=(?:yes|no)\)', '', raw).strip():
        raise ValueError('unsupported unit paths')
    for filename, optional in re.findall(r'(\S+) \(ignore_errors=(yes|no)\)', raw):
        path = pathlib.Path(filename)
        if not path.exists() and optional == 'yes': continue
        for line in path.read_text().splitlines():
            k,sep,v = line.strip().partition('=')
            if sep and k == 'ASSISTHUB_CORE_SOCKET':
                parts = shlex.split(v, comments=True)
                if len(parts) != 1: raise ValueError('invalid socket')
                values[k] = parts[0]
    sock = values['ASSISTHUB_CORE_SOCKET']
    if not pathlib.Path(sock).is_absolute(): raise ValueError('invalid socket')
    client = CoreClient(sock, timeout=5)
    for attempt in range(120):
        try:
            r = client.tool('get_source_health', {})
            components = {c['component_id']: c for s in r['data']['sources'].values() for c in s['components']}
            assert all(components[k]['color'] == 'green' and
                       components[k]['freshness_s'] is not None and
                       0 <= components[k]['freshness_s'] <= 180
                       for k in ('attendance-watcher','moodle-full-sync'))
            running = json.loads(subprocess.check_output(['docker','inspect','assisthub-moodle'],
                                                         stderr=subprocess.DEVNULL))
            assert not any(e.split('=',1)[0] == 'MOODLE_TRANSPORT' for e in running[0]['Config']['Env'])
            break
        except Exception:
            if attempt == 119: raise ValueError('health not restored')
            time.sleep(10)
except Exception:
    raise SystemExit('ABORT: attendance container/Core health/transport verification failed')
PY
trap - ERR HUP INT TERM
step 'VERIFIED attendance; previous release/files/image retained in backups'
