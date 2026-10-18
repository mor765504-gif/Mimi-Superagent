# Convergence deploy (2026-10-01): new Lean release with C2-C5 code, the three subscription
# write tools suspended, Hermes usage counted per profile from now on (baseline), the updated
# sre collector, plus read-only observations needed before the shadow-chain step.
# No schema change (stays 16). Order: preflight -> backups -> unpack -> snapshot -> switch ->
# restart Core and consumers -> verify -> usage units -> sre collector -> observations.
# Any failure before "verify" completes rolls back to the previous release and backups.
set -eEuo pipefail
cd /
sec() { printf '\n===== %s =====\n' "$*"; }
TS=$(date -u +%Y%m%dT%H%MZ)
LEAN=/opt/assisthub-lean
NEWNAME="$SRC_REV-convergence"
NEW="$LEAN/releases/$NEWNAME"
OLD=$(readlink -f "$LEAN/current")
BK=/root/runcaihub-backups/convergence-$TS
set -a; . /etc/assisthub-core/core.env; set +a
DB="$ASSISTHUB_DB_PATH"; BLOBS="$ASSISTHUB_BLOB_DIR"
SNAP="$(dirname "$DB")/backups/pre-convergence-$TS"
AS_CORE="runuser -u assisthub-core --"
UNITS=/etc/systemd/system

schema() { /usr/bin/python3 -c 'import sqlite3,sys; c=sqlite3.connect("file:%s?mode=ro"%sys.argv[1],uri=True); print(c.execute("select value from schema_meta where key=\"schema_version\"").fetchone()[0])' "$DB"; }

sec preflight
echo "old release: $OLD"; echo "new release: $NEW"
V=$(schema); echo "schema_version: $V"
[ "$V" = 16 ] || { echo "ABORT: expected schema 16"; exit 1; }
[ ! -e "$NEW" ] || { echo "ABORT: $NEW already exists"; exit 1; }
df -h / | tail -1
for p in ai-daily frugal link-intake maint; do
  f=/home/hermes/.hermes/profiles/$p/state.db
  [ -f "$f" ] && echo "profile db ok: $p" || { echo "ABORT: missing $f"; exit 1; }
done
SCHOOL_DB=/var/lib/assisthub-school/.hermes/profiles/school/state.db
[ -f "$SCHOOL_DB" ] && echo "school db ok" || echo "school db missing: school usage unit will not be enabled"

sec backups
install -d -m 0700 "$BK"
cp -a /var/lib/assisthub-usage-hermes/counters.json "$BK/" 2>/dev/null && echo "counters.json saved" || echo "no counters.json"
[ -f /var/lib/assisthub-mail/state.json ] && cp -a /var/lib/assisthub-mail/state.json "$BK/mail-state.json" && echo "mail state saved"
for u in assisthub-usage-hermes.service assisthub-usage-school.service assisthub-usage-school.timer; do
  [ -f "$UNITS/$u" ] && cp -a "$UNITS/$u" "$BK/"
done
cp -a /usr/local/lib/sre/state "$BK/sre-state"
echo "$OLD" > "$BK/previous-release"

sec unpack release
mkdir "$NEW.tmp" && tar -xzf "$SRC_TGZ" --no-same-owner -C "$NEW.tmp" adapters core deploy ops sre && mv "$NEW.tmp" "$NEW"
chmod -R go-w "$NEW"
EXPOSED=$(cd "$NEW" && PYTHONPATH="$NEW/core:$NEW" /usr/bin/python3 -c 'from assisthub_core import tools; print(len(tools.EXPOSED_TOOLS), sorted(set(["record_subscription","record_subscription_observation","manage_subscription_reminder"]) & set(tools.EXPOSED_TOOLS)))')
echo "new release exposes: $EXPOSED"
[ "$EXPOSED" = "35 []" ] || { echo "ABORT: unexpected tool surface"; rm -rf "$NEW"; exit 1; }

rollback() {
  trap - ERR
  set +e
  sec "ROLLBACK: $1"
  ln -sfn "$OLD" "$LEAN/current.new" && mv -T "$LEAN/current.new" "$LEAN/current"
  [ -f "$BK/counters.json" ] && cp -a "$BK/counters.json" /var/lib/assisthub-usage-hermes/counters.json
  for u in assisthub-usage-hermes.service; do [ -f "$BK/$u" ] && cp -a "$BK/$u" "$UNITS/$u"; done
  systemctl disable --now assisthub-usage-school.timer 2>/dev/null
  [ -d "$BK/sre-state" ] && cp -a "$BK/sre-state/." /usr/local/lib/sre/state/
  systemctl daemon-reload
  systemctl restart assisthub-core; sleep 3
  systemctl restart assisthub-drain assisthub-mail-watch assisthub-share-intake hermes-gateway-7944f2ae
  systemctl reset-failed assisthub-school 2>/dev/null; systemctl start assisthub-school
  sleep 5
  echo "after rollback: schema $(schema) current $(readlink -f "$LEAN/current") core $(systemctl is-active assisthub-core) gateway $(systemctl is-active hermes-gateway-7944f2ae)"
  exit 1
}
trap 'rollback "command failed at line $LINENO"' ERR

sec snapshot with current code
systemctl stop assisthub-core
STOPPED_AT=$(date -Is)
install -d -o assisthub-core -g assisthub-core -m 0750 "$(dirname "$SNAP")"
$AS_CORE env PYTHONPATH="$OLD/core:$OLD" /usr/bin/python3 - "$DB" "$BLOBS" "$SNAP" <<'PY'
import sys
from assisthub_core import backup
m = backup.snapshot(sys.argv[1], sys.argv[2], sys.argv[3])
print("snapshot tables", len(m["row_counts"]), "blobs", len(m["blobs"]))
PY
echo "snapshot: $SNAP"

sec switch release and start core
ln -sfn "$NEW" "$LEAN/current.new" && mv -T "$LEAN/current.new" "$LEAN/current"
systemctl start assisthub-core
sleep 3
systemctl is-active assisthub-core
$AS_CORE env PYTHONPATH="$NEW/core:$NEW" /usr/bin/python3 - "$ASSISTHUB_CORE_SOCKET" <<'PY'
import sys, json, socket
s = socket.socket(socket.AF_UNIX); s.settimeout(10); s.connect(sys.argv[1])
s.sendall(b'{"v":"1","id":"deploy","op":"ping","args":{}}\n')
buf = b""
while not buf.endswith(b"\n"):
    buf += s.recv(65536)
r = json.loads(buf)
print("ping", r)
sys.exit(0 if r["ok"] and r["result"]["schema_version"] == 16 else 1)
PY

sec restart consumers
systemctl restart assisthub-drain assisthub-mail-watch assisthub-share-intake
systemctl restart hermes-gateway-7944f2ae
# school Requires=assisthub-core: stopping Core above stopped it too.
systemctl reset-failed assisthub-school 2>/dev/null; systemctl start assisthub-school
sleep 10
systemctl is-active assisthub-core assisthub-drain assisthub-mail-watch assisthub-share-intake hermes-gateway-7944f2ae assisthub-school

sec verify
# Core MCP as Hermes launches it: list tools without touching the socket.
FIX=$(mktemp); echo '{}' > "$FIX"
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | \
  env ASSISTHUB_MCP_FIXTURES="$FIX" PYTHONPATH="$NEW/core:$NEW" /usr/bin/python3 -m assisthub_core.tools.mcp_server | \
  /usr/bin/python3 -c 'import json,sys; t=[x["name"] for x in json.loads(sys.stdin.readline())["result"]["tools"]]; print("tools/list", len(t)); sys.exit(0 if len(t)==35 and not {"record_subscription","record_subscription_observation","manage_subscription_reminder"} & set(t) else 1)'
rm -f "$FIX"
journalctl -u assisthub-mail-watch --since "$STOPPED_AT" --no-pager | tail -5
trap - ERR

sec usage units
set +e
install -m 0644 "$NEW/deploy/systemd/assisthub-usage-hermes.service" "$UNITS/"
systemctl daemon-reload
systemctl start assisthub-usage-hermes.service; RC=$?
journalctl -u assisthub-usage-hermes --since "$STOPPED_AT" --no-pager | tail -12
if [ $RC -ne 0 ]; then
  echo "usage-hermes FAILED; restoring previous unit and counters"
  cp -a "$BK/assisthub-usage-hermes.service" "$UNITS/" ; cp -a "$BK/counters.json" /var/lib/assisthub-usage-hermes/counters.json
  systemctl daemon-reload
else
  /usr/bin/python3 -c 'import json; s=json.load(open("/var/lib/assisthub-usage-hermes/counters.json")); print("state version", s.get("version"), "sources", sorted(s.get("sources",{})), "pending", bool(s.get("pending")))'
fi
if [ -f "$SCHOOL_DB" ]; then
  install -m 0644 "$NEW/deploy/systemd/assisthub-usage-school.service" "$NEW/deploy/systemd/assisthub-usage-school.timer" "$UNITS/"
  systemctl daemon-reload
  systemctl start assisthub-usage-school.service; RC=$?
  journalctl -u assisthub-usage-school --since "$STOPPED_AT" --no-pager | tail -8
  if [ $RC -eq 0 ]; then systemctl enable --now assisthub-usage-school.timer; else echo "usage-school FAILED; timer left disabled"; fi
fi

sec sre collector
install -m 0644 "$NEW"/sre/state/*.py /usr/local/lib/sre/state/
# The separately installed agent imports notifications from its script directory.
install -d -m 0755 /usr/local/lib/sre/agent/adapters/notify /usr/local/lib/sre/agent/adapters/lark_status /usr/local/lib/sre/agent/deploy/hermes
install -m 0644 "$NEW/adapters/__init__.py" /usr/local/lib/sre/agent/adapters/
install -m 0644 "$NEW"/adapters/notify/*.py /usr/local/lib/sre/agent/adapters/notify/
install -m 0644 "$NEW"/adapters/lark_status/*.py /usr/local/lib/sre/agent/adapters/lark_status/
install -m 0644 "$NEW/deploy/hermes/wecom_cards.py" /usr/local/lib/sre/agent/deploy/hermes/
for f in /usr/local/lib/sre/state/*.py; do cmp -s "$f" "$NEW/sre/state/$(basename "$f")" || echo "sre mismatch: $f"; done
systemctl start sre-state.service; echo "sre-state run: $?"

sec "observe: provider endpoints (hostnames only)"
for f in /etc/runcaihub/secrets/attendance-deepseek.env /etc/runcaihub/secrets/intelligence-model.env; do
  /usr/bin/python3 - "$f" <<'PY'
import sys, urllib.parse
path = sys.argv[1]
try:
    lines = open(path).read().splitlines()
except OSError as e:
    print(path, "unreadable", e.__class__.__name__); sys.exit(0)
for line in lines:
    k, _, v = line.partition("=")
    if k.strip().endswith("BASE_URL"):
        v = v.strip().strip('"').strip("'")
        u = urllib.parse.urlparse(v)
        print(path, k.strip(), "host=%s path=%s" % (u.hostname, u.path))
PY
done
grep -nE '^\s*(provider|base_url|model):' /home/hermes/.hermes/config.yaml | sed -n '1,12p'
grep -c '' /home/hermes/.hermes/.env >/dev/null && sed -E 's/=.*//' /home/hermes/.hermes/.env | grep -iE 'deepseek|base_url' || true

sec "observe: shadow chain consumers"
echo "--- assisthub-api requests to /v1/secretary/brief, last 14 days"
journalctl -u assisthub-api --since "-14 days" --no-pager 2>/dev/null | grep -c "/v1/secretary/brief" || true
journalctl -u assisthub-api --since "-14 days" --no-pager 2>/dev/null | grep "/v1/secretary/brief" | tail -5 | sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/<ip>/g' || true
echo "--- api listener"; ss -ltnp 2>/dev/null | grep -E ':8787\b' || true
echo "--- ops_components (shadow)"
runuser -u postgres -- psql -d assisthub -Atc "select component_id, desired_state from ops_components where component_id in ('shadow-discovery','shadow-workers','strategy-discovery')" 2>&1 | head -5 || true
echo "--- recent queue/results volume"
runuser -u postgres -- psql -d assisthub -Atc "select 'queue_7d', count(*) from ai_shadow_queue where created_at > now() - interval '7 days' union all select 'results_7d', count(*) from ai_shadow_results where created_at > now() - interval '7 days'" 2>&1 | head -5 || true

sec done
systemctl --failed --no-pager | head -10
echo "DEPLOYED $NEWNAME (previous $OLD, snapshot $SNAP, backups $BK)"
