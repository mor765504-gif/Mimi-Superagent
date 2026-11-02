#!/usr/bin/env bash
# C0 only, after I0 MCP allowlist integration. Schema remains 18, no migration.
# Estimated Core outage 10-60s plus live verification (unmeasured).
set -eEuo pipefail
umask 022
LEAN=/opt/assisthub-lean
RUNTIME=/etc/assisthub-school/runtime.json
DB=/var/lib/assisthub-core/core.db
P34_ENV=/etc/assisthub-core/p34.env
LARK_ENV=/etc/assisthub-core/lark.env
AUTH=/var/lib/assisthub-core/moodle-auth/session.json
STAGING=/var/lib/assisthub-core/moodle-staging
DROPIN=/etc/systemd/system/assisthub-core.service.d/70-moodle-gateway.conf
BK=/root/runcaihub-backups/mimi-wire-moodle-core-$(date -u +%Y%m%dT%H%M%S)-$$
CANDIDATE=''; NEW=''; OLD=''; FROZEN=0; CHANGED=0; HAD_DROPIN=0; DEPENDENTS=''
step() { printf '%s\n' "$1"; }
switch_to() { ln -sfn "$1" "$LEAN/current.new"; mv -T "$LEAN/current.new" "$LEAN/current"; }
rollback() {
  trap - ERR HUP INT TERM
  set +e
  step ROLLBACK
  if [[ -n "$CANDIDATE" ]]; then rm -f "$CANDIDATE"; fi
  if (( FROZEN )); then
    systemctl stop assisthub-core $DEPENDENTS || { step 'ROLLBACK FAILED: stop failed'; exit 1; }
    if (( CHANGED )); then
      switch_to "$OLD" || exit 1
      cp -a "$BK/runtime.json" "$RUNTIME" || exit 1
      if (( HAD_DROPIN )); then cp -a "$BK/moodle.conf" "$DROPIN" || exit 1; else rm -f "$DROPIN" || exit 1; fi
      systemctl daemon-reload || exit 1
    fi
    # Same schema: do not discard post-switch receipts by restoring an older DB.
    systemctl restart assisthub-core $DEPENDENTS || { step 'ROLLBACK FAILED: restart failed'; exit 1; }
    systemctl is-active assisthub-core $DEPENDENTS || exit 1
  fi
  exit 1
}
trap rollback ERR HUP INT TERM
step PREFLIGHT
[ "$(id -u)" = 0 ]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]]
[ -f "${SRC_TGZ:?SRC_TGZ required}" ]
[[ "${MOODLE_GATEWAY_BASE_URL:?base URL required}" =~ ^https://[A-Za-z0-9.-]+/?$ ]]
[ -f "$AUTH" ] && [ -f "$RUNTIME" ]
CORE_USER=$(systemctl show assisthub-core --property=User --value)
[[ "$CORE_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] && [ "$CORE_USER" != root ]
PYTHON=/opt/assisthub-lean/closeout-venv/bin/python
[ -x "$PYTHON" ]
node -e 'if(Number(process.versions.node.split(".")[0])<20)process.exit(1)'
OLD=$(readlink -f "$LEAN/current"); [ -d "$OLD" ]
NEW="$LEAN/releases/$SRC_REV-wire-moodle"
CANDIDATE=/etc/assisthub-school/moodle-$SRC_REV-candidate.json
[ ! -e "$CANDIDATE" ]
[ ! -e "$NEW" ] && [ ! -e "$NEW.tmp" ]
# Preserve active reverse dependents during the one-writer switch.
for unit in $(systemctl list-dependencies --reverse --plain --no-legend assisthub-core); do
  case "$unit" in assisthub-core.service) continue;; *.service) ;; *) continue;; esac
  if systemctl is-active --quiet "$unit"; then DEPENDENTS="$DEPENDENTS $unit"; fi
done
step BACKUP
install -d -m 0700 "$BK"
cp -a "$RUNTIME" "$BK/runtime.json"
if [ -f "$DROPIN" ]; then HAD_DROPIN=1; cp -a "$DROPIN" "$BK/moodle.conf"; fi
step CANDIDATE
mkdir "$NEW.tmp"
# Archive is the C0-reviewed git archive; no private runtime files are unpacked.
tar -xzf "$SRC_TGZ" --no-same-owner --no-same-permissions -C "$NEW.tmp" adapters core deploy attendance/moodle ops sre
mv "$NEW.tmp" "$NEW"
# Reuse installed package versions from the collector; no npm install/lock edits.
docker cp assisthub-moodle:/app/node_modules "$NEW/attendance/moodle/node_modules"
chown -R root:root "$NEW"
chmod -R u=rwX,go=rX "$NEW"
install -d -o "$CORE_USER" -g "$CORE_USER" -m 0700 "$STAGING" /var/lib/assisthub-core/moodle-spool
export PYTHONPATH="$NEW/core:$NEW" PYTHONDONTWRITEBYTECODE=1
export ASSISTHUB_MATERIAL_STAGING_DIR="$STAGING" MOODLE_GATEWAY_AUTH_STATE_REF="$AUTH"
python3 -m adapters.moodle_gateway.deployment patch_runtime "$BK/runtime.json" "$BK/runtime.candidate.json" "$LEAN/current" "$MOODLE_GATEWAY_BASE_URL" "$AUTH" "$STAGING" "$P34_ENV" "$LARK_ENV"
python3 -m adapters.moodle_gateway.deployment verify_delivery_binding "$BK/runtime.json" "$BK/runtime.candidate.json" "$P34_ENV" "$LARK_ENV"
# Service preflight cannot traverse root's private backup directory.
install -o "$CORE_USER" -g "$CORE_USER" -m 0600 "$BK/runtime.candidate.json" "$CANDIDATE"
step SERVICE_PREFLIGHT
runuser -u "$CORE_USER" -- test -r "$NEW/adapters/secretary_school/core_runtime.py"
runuser -u "$CORE_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$NEW/core:$NEW" \
  ASSISTHUB_MATERIAL_STAGING_DIR="$STAGING" MOODLE_GATEWAY_AUTH_STATE_REF="$AUTH" MOODLE_GATEWAY_BASE_URL="$MOODLE_GATEWAY_BASE_URL" \
  "$PYTHON" -I -c "import sys; sys.path[:0]=['$NEW/core','$NEW']; from adapters.moodle_gateway.deployment import preflight_config; preflight_config('$CANDIDATE')" > "$BK/service-preflight.log" 2>&1
runuser -u "$CORE_USER" -- node --input-type=module -e "await import('file://$NEW/attendance/moodle/gateway/wire_cli.mjs')" >> "$BK/service-preflight.log" 2>&1
# Check the candidate's two MCP surfaces without contacting Core or Moodle.
# The unchanged expansion-core gate applies to hosts without a gateway; this
# gateway-specific release must additionally expose all five after the switch.
runuser -u "$CORE_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$NEW/core:$NEW" \
  "$PYTHON" -I - "$NEW" moodle-tools-preflight >> "$BK/service-preflight.log" 2>&1 <<'PY'
# moodle-tools-preflight
import sys
sys.path[:0] = [sys.argv[1] + '/core', sys.argv[1]]
from assisthub_core.tools import ALLOWED_TOOLS, EXPOSED_TOOLS
from assisthub_core.tools.mcp_server import CoreDispatcher, handle_message
expected = {'search_moodle', 'read_moodle', 'get_moodle_assignment_bundle',
            'get_moodle_changes', 'export_moodle_materials'}
assert expected <= ALLOWED_TOOLS and expected <= set(EXPOSED_TOOLS)
for enabled in (False, True):
    dispatcher = CoreDispatcher('/synthetic/unused')
    dispatcher.client.tool = lambda name, args: {'data': {'capabilities': {'moodle_gateway': enabled}}}
    listed = handle_message({'id': 1, 'method': 'tools/list'}, dispatcher)
    names = {t['name'] for t in listed['result']['tools']}
    assert {'get_moodle_assignments', 'get_attendance'} <= names
    assert names & expected == (expected if enabled else set())
PY
python3 -m adapters.moodle_gateway.deployment check_schema "$DB"
step FREEZE
FROZEN=1
systemctl stop $DEPENDENTS assisthub-core
python3 -m adapters.moodle_gateway.deployment snapshot "$DB" "$BK/core.sqlite"
step SWITCH
CHANGED=1
install -o "$CORE_USER" -g "$CORE_USER" -m 0600 "$BK/runtime.candidate.json" "$RUNTIME"
install -d -m 0755 "$(dirname "$DROPIN")"
cat > "$DROPIN" <<EOF
[Service]
Environment=ASSISTHUB_MATERIAL_STAGING_DIR=$STAGING
Environment=MOODLE_GATEWAY_AUTH_STATE_REF=$AUTH
Environment=MOODLE_GATEWAY_BASE_URL=$MOODLE_GATEWAY_BASE_URL
EOF
chmod 0644 "$DROPIN"
switch_to "$NEW"
systemctl daemon-reload
systemctl restart assisthub-core $DEPENDENTS
step VERIFY
# Compare only; helper never prints recipient IDs. ERR triggers rollback.
python3 -m adapters.moodle_gateway.deployment verify_delivery_binding "$BK/runtime.json" "$RUNTIME" "$P34_ENV" "$LARK_ENV"
systemctl is-active assisthub-core $DEPENDENTS
# Actual Core host discovery must advertise every reviewed tool, including the
# P1 export. Listing it does not invoke export or send any material.
runuser -u "$CORE_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$NEW/core:$NEW" \
  "$PYTHON" -I - "$NEW" "$RUNTIME" moodle-tools-verify <<'PY'
# moodle-tools-verify
import json, sys
sys.path[:0] = [sys.argv[1] + '/core', sys.argv[1]]
from assisthub_core.tools.mcp_server import CoreDispatcher, handle_message
with open(sys.argv[2]) as f:
    config = json.load(f)
dispatcher = CoreDispatcher(config['core']['socket'], timeout=125)
listed = handle_message({'id': 1, 'method': 'tools/list'}, dispatcher)
names = {t['name'] for t in listed['result']['tools']}
assert {'get_moodle_assignments', 'get_attendance', 'search_moodle', 'read_moodle',
        'get_moodle_assignment_bundle', 'get_moodle_changes', 'export_moodle_materials'} <= names
PY
# One real-session read as Core user. Output is status/count only, never content.
runuser -u "$CORE_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$NEW/core:$NEW" \
  "$PYTHON" -m adapters.moodle_gateway.deployment verify_core "$RUNTIME" "${MOODLE_VERIFY_QUERY:-MGM3782}"
docker exec assisthub-moodle node -e 'if(process.env.MOODLE_TRANSPORT)process.exit(1);const h=JSON.parse(require("fs").readFileSync("/data/health.json"));if(h.status!=="ready"||Date.now()-Date.parse(h.at)>1200000)process.exit(1)'
rm -f "$CANDIDATE"
trap - ERR HUP INT TERM
step 'VERIFIED Core Moodle tools/session read; local ZIP only, no Lark send'
