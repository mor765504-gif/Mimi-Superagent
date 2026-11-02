# Production Core v14 -> v15 (brief phase 2: day_plans; reconcile_mail; confirm notices).
# Order: stop Core -> snapshot with current code -> migrate offline with new code -> verify
# -> switch Lean current -> start Core -> ping -> restart drain and Hermes gateway.
# Any failure after the snapshot restores it and returns to the previous release.
set -eEuo pipefail
cd /
sec() { printf '\n===== %s =====\n' "$*"; }
TS=$(date -u +%Y%m%dT%H%MZ)
LEAN=/opt/assisthub-lean
NEWNAME="$SRC_REV-brief2"
NEW="$LEAN/releases/$NEWNAME"
OLD=$(readlink -f "$LEAN/current")
set -a; . /etc/assisthub-core/core.env; set +a
DB="$ASSISTHUB_DB_PATH"; BLOBS="$ASSISTHUB_BLOB_DIR"
SNAP="$(dirname "$DB")/backups/pre-v15-$TS"
AS_CORE="runuser -u assisthub-core --"

schema() { /usr/bin/python3 -c 'import sqlite3,sys; c=sqlite3.connect("file:%s?mode=ro"%sys.argv[1],uri=True); print(c.execute("select value from schema_meta where key=\"schema_version\"").fetchone()[0])' "$DB"; }

sec preflight
echo "old release: $OLD"; echo "new release: $NEW"
V=$(schema); echo "schema_version: $V"
if [ "$V" = 15 ] && [ "$OLD" = "$NEW" ]; then echo "already deployed"; exit 0; fi
[ "$V" = 14 ] || { echo "ABORT: expected schema 14"; exit 1; }
[ ! -e "$NEW" ] || { echo "ABORT: $NEW already exists"; exit 1; }

sec unpack release
mkdir "$NEW.tmp" && tar -xzf "$SRC_TGZ" --no-same-owner -C "$NEW.tmp" adapters core deploy ops && mv "$NEW.tmp" "$NEW"
chmod -R go-w "$NEW"

rollback() {
  trap - ERR
  set +e
  sec "ROLLBACK: $1"
  systemctl stop assisthub-core
  if [ "$(schema 2>/dev/null)" != 14 ]; then
    for f in "$DB" "$DB-wal" "$DB-shm"; do [ -e "$f" ] && mv "$f" "$f.failed-$TS"; done
    $AS_CORE env PYTHONPATH="$OLD/core:$OLD" /usr/bin/python3 - "$SNAP" "$DB" "$BLOBS" <<'PY'
import sys
from assisthub_core import backup
print("restore ok", backup.restore(sys.argv[1], sys.argv[2], sys.argv[3]))
PY
  fi
  ln -sfn "$OLD" "$LEAN/current.new" && mv -T "$LEAN/current.new" "$LEAN/current"
  systemctl start assisthub-core; sleep 3
  echo "after rollback: schema $(schema) current $(readlink -f "$LEAN/current") core $(systemctl is-active assisthub-core)"
  systemctl restart assisthub-drain
  exit 1
}
trap 'rollback "command failed at line $LINENO"' ERR

sec stop core
systemctl stop assisthub-core
STOPPED_AT=$(date -Is); echo "stopped $STOPPED_AT"

sec snapshot with current code
install -d -o assisthub-core -g assisthub-core -m 0750 "$(dirname "$SNAP")"
$AS_CORE env PYTHONPATH="$OLD/core:$OLD" /usr/bin/python3 - "$DB" "$BLOBS" "$SNAP" <<'PY'
import sys
from assisthub_core import backup
m = backup.snapshot(sys.argv[1], sys.argv[2], sys.argv[3])
print("snapshot tables", len(m["row_counts"]), "blobs", len(m["blobs"]))
PY
echo "snapshot: $SNAP"


sec migrate offline with new code
$AS_CORE env PYTHONPATH="$NEW/core:$NEW" /usr/bin/python3 - "$DB" "$BLOBS" "$SNAP" <<'PY'
import sys, json, sqlite3
from pathlib import Path
from assisthub_core import backup, store
db, blobs, snap = sys.argv[1:4]
before = json.loads((Path(snap) / "manifest.json").read_text())["row_counts"]
s = store.Store(db, blobs); s.close()
c = sqlite3.connect(db)
v = c.execute("select value from schema_meta where key='schema_version'").fetchone()[0]
ic = backup.integrity_check(c)
after = backup.row_counts(c)
changed = {k: (n, after.get(k)) for k, n in before.items() if after.get(k) != n}
print("schema", v, "integrity", ic, "changed", changed or "none", "new tables", len(set(after) - set(before)))
sys.exit(0 if (v == "15" and ic == "ok" and not changed) else 1)
PY

sec switch release and start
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
sys.exit(0 if r["ok"] and r["result"]["schema_version"] == 15 else 1)
PY
trap - ERR

sec restart consumers
systemctl restart assisthub-drain
systemctl restart hermes-gateway-7944f2ae
sleep 8
systemctl is-active assisthub-core assisthub-drain hermes-gateway-7944f2ae
journalctl -u assisthub-core --since "$STOPPED_AT" --no-pager | tail -5
echo "DEPLOYED $NEWNAME (previous $OLD, snapshot $SNAP)"
