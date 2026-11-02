#!/usr/bin/env bash
# C0 only. Browser transport is preserved. One container recreation, no migration.
# Estimated collector interruption 30-90s + full sync (up to 20min, unmeasured).
set -eEuo pipefail
umask 022
BASE=/opt/assisthub/attendance
WIRE=/opt/assisthub-moodle-wire
EXPORT=/var/lib/assisthub-moodle-wire/export
AUTH=/var/lib/assisthub-core/moodle-auth
UNIT=/etc/systemd/system/mimi-moodle-session.service
TIMER=/etc/systemd/system/mimi-moodle-session.timer
BK=/root/runcaihub-backups/mimi-wire-moodle-session-$(date -u +%Y%m%dT%H%M%S)-$$
CHANGED=0; OLD=''; NEW=''; OLD_IMAGE=''; HAD_UNIT=0; HAD_TIMER=0; HAD_RELAY=0
TIMER_ENABLED=0; TIMER_ACTIVE=0
step() { printf '%s\n' "$1"; }
compose() { docker compose --project-name "$PROJECT" -f "$BASE/current/moodle/compose.yaml" -f "$BASE/current/moodle/compose.gateway.json" "$@"; }
switch_to() { ln -sfn "$1" "$BASE/current.new"; mv -T "$BASE/current.new" "$BASE/current"; }
rollback() {
  trap - ERR HUP INT TERM
  set +e
  step ROLLBACK
  if (( CHANGED )); then
    systemctl disable --now mimi-moodle-session.timer || exit 1
    systemctl stop mimi-moodle-session.service || exit 1
    switch_to "$OLD" || exit 1
    for name in unit timer relay; do
      case "$name" in unit) target="$UNIT"; had=$HAD_UNIT;; timer) target="$TIMER"; had=$HAD_TIMER;; relay) target="$WIRE/session-relay.py"; had=$HAD_RELAY;; esac
      if (( had )); then cp -a "$BK/$name" "$target" || exit 1; else rm -f "$target" || exit 1; fi
    done
    systemctl daemon-reload || exit 1
    if (( TIMER_ENABLED )); then systemctl enable mimi-moodle-session.timer || exit 1; fi
    if (( TIMER_ACTIVE )); then systemctl start mimi-moodle-session.timer || exit 1; fi
    # Pin the preserved image even if compose's mutable tag changed earlier.
    printf '{"services":{"moodle-collector":{"image":"%s"}}}\n' "$OLD_IMAGE" > "$BK/rollback-image.json"
    if [ -f "$OLD/moodle/compose.gateway.json" ]; then
      docker compose --project-name "$PROJECT" -f "$OLD/moodle/compose.yaml" -f "$OLD/moodle/compose.gateway.json" -f "$BK/rollback-image.json" up -d --no-build --force-recreate > "$BK/rollback-container.log" 2>&1 || exit 1
    else
      docker compose --project-name "$PROJECT" -f "$OLD/moodle/compose.yaml" -f "$BK/rollback-image.json" up -d --no-build --force-recreate > "$BK/rollback-container.log" 2>&1 || exit 1
    fi
  fi
  exit 1
}
trap rollback ERR HUP INT TERM
step PREFLIGHT
[ "$(id -u)" = 0 ]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]]
[ -f "${SRC_TGZ:?SRC_TGZ required}" ]
[[ "${MOODLE_GATEWAY_BASE_URL:?base URL required}" =~ ^https://[A-Za-z0-9.-]+/?$ ]]
CORE_USER=$(systemctl show assisthub-core --property=User --value)
[[ "$CORE_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] && [ "$CORE_USER" != root ]
CORE_UID=$(id -u "$CORE_USER");CORE_GID=$(id -g "$CORE_USER")
PW_UID=$(docker exec assisthub-moodle id -u pwuser)
[[ "$PW_UID" =~ ^[0-9]+$ ]] && [[ "$CORE_UID" =~ ^[0-9]+$ ]] && [[ "$CORE_GID" =~ ^[0-9]+$ ]]
OLD=$(readlink -f "$BASE/current"); [ -d "$OLD" ]
OLD_IMAGE=$(docker inspect --format='{{.Image}}' assisthub-moodle)
PROJECT=$(docker inspect --format='{{index .Config.Labels "com.docker.compose.project"}}' assisthub-moodle)
[[ "$PROJECT" =~ ^[a-zA-Z0-9_-]+$ ]]
NEW="$BASE/releases/$SRC_REV-wire-moodle"
[ ! -e "$NEW" ] && [ ! -e "$NEW.tmp" ]
IMAGE="mimi-moodle-wire:$SRC_REV"
step BACKUP
install -d -m 0700 "$BK"
if [ -f "$UNIT" ]; then HAD_UNIT=1; cp -a "$UNIT" "$BK/unit"; fi
if [ -f "$TIMER" ]; then HAD_TIMER=1; cp -a "$TIMER" "$BK/timer"; fi
if [ -f "$WIRE/session-relay.py" ]; then HAD_RELAY=1; cp -a "$WIRE/session-relay.py" "$BK/relay"; fi
if systemctl is-enabled --quiet mimi-moodle-session.timer; then TIMER_ENABLED=1; fi
if systemctl is-active --quiet mimi-moodle-session.timer; then TIMER_ACTIVE=1; fi
step CANDIDATE
mkdir "$NEW.tmp"
cp -a "$OLD/." "$NEW.tmp/"
# Preserve extractor and all existing browser collector paths; overlay public code.
tar -xzf "$SRC_TGZ" --no-same-owner --no-same-permissions -C "$NEW.tmp" --strip-components=1 attendance/moodle
mkdir -p "$BK/source"
tar -xzf "$SRC_TGZ" --no-same-owner --no-same-permissions -C "$BK/source" adapters/moodle_gateway/session_relay.py
mv "$NEW.tmp" "$NEW"
chown -R root:root "$NEW"
chmod -R u=rwX,go=rX "$NEW"
install -d -o "$PW_UID" -g "$PW_UID" -m 0700 "$EXPORT"
install -d -o "$CORE_USER" -g "$CORE_USER" -m 0700 "$AUTH"
docker build --tag "$IMAGE" "$NEW/moodle" > "$BK/build.log" 2>&1
# Import as image's pwuser before affecting the live container.
docker run --rm --entrypoint node "$IMAGE" --input-type=module -e 'await import("/app/gateway/session_export.mjs")' > "$BK/image-preflight.log" 2>&1
cat > "$NEW/moodle/compose.gateway.json" <<EOF
{"services":{"moodle-collector":{"image":"$IMAGE","environment":{"MOODLE_GATEWAY_SESSION_EXPORT":"/gateway-session/session.json"},"volumes":["$EXPORT:/gateway-session"]}}}
EOF
# Resolve/validate browser mode without dumping env_file secrets.
docker compose --project-name "$PROJECT" -f "$NEW/moodle/compose.yaml" -f "$NEW/moodle/compose.gateway.json" config --quiet > "$BK/compose-check.log" 2>&1
step SWITCH
SWITCH_AT=$(date -u +%s)
CHANGED=1
install -d -m 0755 "$WIRE"
install -o root -g root -m 0644 "$BK/source/adapters/moodle_gateway/session_relay.py" "$WIRE/session-relay.py"
cat > "$UNIT" <<EOF
[Unit]
Description=Private Moodle session relay
[Service]
Type=oneshot
User=root
UMask=0077
ExecStart=/usr/bin/python3 $WIRE/session-relay.py --source $EXPORT/session.json --target $AUTH/session.json --source-uid $PW_UID --target-uid $CORE_UID --target-gid $CORE_GID --base-url $MOODLE_GATEWAY_BASE_URL
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=$AUTH
PrivateTmp=true
EOF
cat > "$TIMER" <<EOF
[Unit]
Description=Refresh private Moodle session handoff
[Timer]
OnBootSec=30s
OnUnitActiveSec=60s
[Install]
WantedBy=timers.target
EOF
chmod 0644 "$UNIT" "$TIMER"
switch_to "$NEW"
compose up -d --no-build --force-recreate > "$BK/container-up.log" 2>&1
systemctl daemon-reload
systemctl enable --now mimi-moodle-session.timer
step VERIFY
# Wait for a successful full sync AND fresh private export; no raw health/session logs.
READY=0
for attempt in $(seq 1 120); do
  if docker exec -e MOODLE_WIRE_SWITCH_AT="$SWITCH_AT" assisthub-moodle node -e '/* verify-session */const f=require("fs");const h=JSON.parse(f.readFileSync("/data/health.json"));const s=f.statSync("/gateway-session/session.json");const since=Number(process.env.MOODLE_WIRE_SWITCH_AT)*1000;if(Date.parse(h.at)<since||s.mtimeMs<since||process.env.MOODLE_TRANSPORT||h.status!=="ready"||Date.now()-Date.parse(h.at)>1200000||Date.now()-s.mtimeMs>1200000||(s.mode&63))process.exit(1)' > "$BK/session-verify.log" 2>&1; then READY=1; break; fi
  sleep 10
done
[ "$READY" = 1 ]
systemctl start mimi-moodle-session.service
runuser -u "$CORE_USER" -- test -r "$AUTH/session.json"
trap - ERR HUP INT TERM
step 'VERIFIED passive session export/relay; browser full sync healthy'
