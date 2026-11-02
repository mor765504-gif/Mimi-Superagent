#!/usr/bin/env bash
# Reviewed offline artifact; run only after C0 review and AUTH-6 on ops/mimi-deploy.
# Steps: preflight -> SQLite backup -> unpack -> COPY migration probe -> freeze/final
# backup -> switch -> restart dependencies -> verify. Expected Core outage: 10-60s
# plus service startup (estimate, unmeasured). Never open production with old code
# after migration: retain failed DB/WAL/SHM and restore the schema-16 snapshot first.
set -eEuo pipefail
umask 077
LEAN=/opt/assisthub-lean
BK=/root/runcaihub-backups/mimi-expansion-core-$(date -u +%Y%m%dT%H%M%S)-$$
OLD=''; DB=''; CORE_USER=''; SOCKET=''; NEW=''; FROZEN=0; LIVE_CHANGED=0; FINAL_READY=0
DEPENDENTS=''
step() { printf '%s\n' "$1"; }
switch_to() { ln -sfn "$1" "$LEAN/current.new" && mv -T "$LEAN/current.new" "$LEAN/current"; }
rollback() {
  trap - ERR HUP INT TERM
  set +e
  step "ROLLBACK core (line $1); backups retained"
  if (( FROZEN )); then
    # Never restore underneath a writer or start older code over schema 18.
    systemctl stop assisthub-api assisthub-drain $DEPENDENTS assisthub-core || {
      step 'ROLLBACK FAILED: could not stop writers; operator recovery required'; exit 1;
    }
    if (( LIVE_CHANGED )); then
      (( FINAL_READY )) || { step 'ROLLBACK FAILED: no final snapshot'; exit 1; }
      mkdir -p "$BK/failed-core"
      for f in "$DB" "$DB-wal" "$DB-shm"; do
        if [ -e "$f" ]; then mv "$f" "$BK/failed-core/" || exit 1; fi
      done
      cp -a "$BK/core.sqlite" "$DB" || exit 1
      switch_to "$OLD" || exit 1
    fi
    systemctl restart assisthub-core
    systemctl restart assisthub-api assisthub-drain $DEPENDENTS
    systemctl is-active assisthub-core assisthub-api assisthub-drain $DEPENDENTS
    step "ROLLBACK status recorded; failed database retained for recovery"
  fi
  exit 1
}
trap 'rollback "$LINENO"' ERR HUP INT TERM

step PREFLIGHT
[ "$(id -u)" = 0 ]
[[ "${SRC_REV:-}" =~ ^[a-f0-9]{7,40}$ ]] || false
[ -f "${SRC_TGZ:?SRC_TGZ required}" ]
NEW="$LEAN/releases/$SRC_REV-mimi-expansion"
[ ! -e "$NEW" ] && [ ! -e "$NEW.tmp" ] || false
OLD=$(readlink -f "$LEAN/current")
[ -d "$OLD" ]
SETTINGS=$(python3 - core-settings <<'PY'
# core-settings
import pathlib, re, shlex, subprocess, sys
try:
    def prop(name):
        return subprocess.check_output(['systemctl','show','assisthub-core',
            '--property='+name,'--value'], text=True).strip()
    wanted = {'ASSISTHUB_DB_PATH', 'ASSISTHUB_CORE_SOCKET'}
    values = {}
    for item in shlex.split(prop('Environment')):
        k, sep, v = item.partition('=')
        if sep and k in wanted: values[k] = v
    raw = prop('EnvironmentFiles')
    entries = re.findall(r'(\S+) \(ignore_errors=(yes|no)\)', raw)
    if re.sub(r'\S+ \(ignore_errors=(?:yes|no)\)', '', raw).strip():
        raise ValueError('unsupported systemd environment file syntax')
    for filename, optional in entries:
        path = pathlib.Path(filename)
        if not path.exists() and optional == 'yes': continue
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition('=')
            if sep and key in wanted:
                parts = shlex.split(value, comments=True)
                if len(parts) != 1: raise ValueError('ambiguous literal value')
                values[key] = parts[0]
    for key in ('ASSISTHUB_DB_PATH','ASSISTHUB_CORE_SOCKET'):
        value = values[key]
        if not pathlib.Path(value).is_absolute() or any(x in value for x in ('\n','\r','$','%','`')):
            raise ValueError('nonliteral runtime path')
        print(value)
    user = prop('User')
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*', user): raise ValueError('invalid service user')
    print(user)
except Exception:
    print('ABORT: Core unit paths could not be resolved', file=sys.stderr)
    sys.exit(1)
PY
)
DB=$(printf '%s\n' "$SETTINGS" | sed -n '1p')
SOCKET=$(printf '%s\n' "$SETTINGS" | sed -n '2p')
CORE_USER=$(printf '%s\n' "$SETTINGS" | sed -n '3p')
[ -f "$DB" ]
VERSION=$(python3 - schema "$DB" <<'PY'
# schema
import pathlib, sqlite3, sys
with sqlite3.connect(pathlib.Path(sys.argv[2]).resolve().as_uri()+'?mode=ro', uri=True) as c:
    print(c.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
PY
)
[ "$VERSION" = 16 ]
# Check actual uncompressed archive sizes and DB + WAL, not a guessed compression ratio.
python3 - core-space "$DB" "$SRC_TGZ" "$LEAN" /root <<'PY'
# core-space
import os, pathlib, shutil, sys, tarfile
try:
    db, archive, lean, backups = sys.argv[2:6]
    db_bytes = sum(os.path.getsize(p) for p in (db, db+'-wal') if os.path.exists(p))
    with tarfile.open(archive, 'r:gz') as tgz:
        release_bytes = sum(m.size for m in tgz.getmembers() if m.isfile() and
                            m.name.split('/')[0] in {'adapters','core','deploy','ops','sre'})
    margin = 1024**3
    # Charge all space to each FS conservatively, including when roots share a FS.
    need = release_bytes + db_bytes*5 + margin
    for path in (lean, backups, str(pathlib.Path(db).parent)):
        assert shutil.disk_usage(path).free >= need
except Exception:
    raise SystemExit('ABORT: Core disk/archive preflight failed')
PY
# Preserve active reverse dependents (not merely Wants= or an inactive unit).
REVERSE=$(systemctl list-dependencies --reverse --plain --no-legend assisthub-core)
for unit in $(printf '%s\n' "$REVERSE" | awk '{sub(/^[[:space:]]+/, "")} /^[a-zA-Z0-9_.@-]+\.service$/ {print $1}'); do
  case "$unit" in assisthub-core.service|assisthub-api.service|assisthub-drain.service) continue;; esac
  if systemctl is-active --quiet "$unit"; then DEPENDENTS="$DEPENDENTS $unit"; fi
done

step BACKUP
install -d -m 0700 "$BK"
printf '%s\n' "$OLD" > "$BK/previous-release"
python3 - core-backup "$DB" "$BK/core.sqlite" <<'PY'
# core-backup
import pathlib, sqlite3, sys
with sqlite3.connect(pathlib.Path(sys.argv[2]).resolve().as_uri()+'?mode=ro', uri=True) as src:
    with sqlite3.connect(sys.argv[3]) as dst:
        src.backup(dst)
        assert dst.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
PY

step UNPACK
mkdir "$NEW.tmp"
tar -xzf "$SRC_TGZ" --no-same-owner -C "$NEW.tmp" adapters core deploy ops sre
mv "$NEW.tmp" "$NEW"
chown -R root:root "$NEW"
chmod -R u=rwX,go=rX "$NEW"
step SERVICE_READABILITY
# Fail explicitly before FREEZE: a rejected candidate needs no rollback or outage.
# Exclude python -c's cwd entry so an old checkout cannot shadow the candidate.
if ! runuser -u "$CORE_USER" -- test -r "$NEW/adapters/secretary_school/core_runtime.py" ||
   ! runuser -u "$CORE_USER" -- test -r "$NEW/core/assisthub_core/server.py" ||
   ! runuser -u "$CORE_USER" -- env PYTHONPATH="$NEW/core:$NEW" PYTHONDONTWRITEBYTECODE=1 \
       python3 -c 'import sys; sys.path = [p for p in sys.path if p]; import adapters.secretary_school.core_runtime; import assisthub_core.server'; then
  step 'ABORT: Core release is unreadable or entry imports failed for service user'
  exit 1
fi
step PROBE
PYTHONPATH="$NEW/core:$NEW" PYTHONDONTWRITEBYTECODE=1 python3 - core-probe "$BK/core.sqlite" "$BK/schema-probe.sqlite" "$BK/probe-blobs" <<'PY'
# core-probe
import pathlib, shutil, sqlite3, sys
from assisthub_core import store
backup, probe, blobs = sys.argv[2:5]
assert pathlib.Path(backup).resolve() != pathlib.Path(probe).resolve()
shutil.copy2(backup, probe)
s = store.Store(probe, blobs)
s.close()
with sqlite3.connect(probe) as c:
    assert c.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0] == '18'
    assert c.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
PY

# Close the live-backup/probe write window: final snapshot with the only writer stopped.
step FREEZE
FROZEN=1
systemctl stop assisthub-api assisthub-drain $DEPENDENTS assisthub-core
python3 - core-freeze-backup "$DB" "$BK/final.sqlite" <<'PY'
# core-freeze-backup
import pathlib, sqlite3, sys
with sqlite3.connect(pathlib.Path(sys.argv[2]).resolve().as_uri()+'?mode=ro', uri=True) as src:
    with sqlite3.connect(sys.argv[3]) as dst:
        src.backup(dst)
        assert dst.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
        assert dst.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0] == '16'
PY
mv "$BK/final.sqlite" "$BK/core.sqlite"
chown --reference="$DB" "$BK/core.sqlite"
chmod --reference="$DB" "$BK/core.sqlite"
FINAL_READY=1
step SWITCH
LIVE_CHANGED=1
switch_to "$NEW"
systemctl restart assisthub-core
systemctl restart assisthub-api assisthub-drain $DEPENDENTS
step VERIFY
systemctl is-active assisthub-core assisthub-api assisthub-drain $DEPENDENTS
runuser -u "$CORE_USER" -- env PYTHONPATH="$NEW/core:$NEW" PYTHONDONTWRITEBYTECODE=1 python3 - core-verify "$SOCKET" "$DB" <<'PY'
# core-verify
import json, pathlib, sqlite3, sys, time
from assisthub_core.core_protocol import CoreClient
from assisthub_core.tools.mcp_server import CoreDispatcher, handle_message
client = CoreClient(sys.argv[2], timeout=5)
for attempt in range(12):
    try:
        assert client.call('ping')['schema_version'] == 18
        with sqlite3.connect(pathlib.Path(sys.argv[3]).resolve().as_uri()+'?mode=ro', uri=True) as db:
            assert db.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0] == '18'
            assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
        dispatcher = CoreDispatcher(sys.argv[2], timeout=5)
        listed = handle_message({'id':1,'method':'tools/list'}, dispatcher)
        names = {t['name'] for t in listed['result']['tools']}
        assert {'get_moodle_assignments','get_attendance'} <= names
        assert not {'search_moodle','read_moodle','get_moodle_assignment_bundle',
                    'get_moodle_changes','export_moodle_materials'} & names
        for name in ('get_moodle_assignments','get_attendance'):
            r = handle_message({'id':2,'method':'tools/call','params':{'name':name,'arguments':{}}}, dispatcher)
            assert 'error' not in r and not r['result'].get('isError')
            payload = json.loads(r['result']['content'][0]['text'])
            assert payload['status'] not in ('unavailable','error') and not payload.get('error')
            # Do not print private assignment/attendance payloads.
        break
    except Exception:
        if attempt == 11: raise SystemExit('ABORT: Core health/tools verification failed')
        time.sleep(2)
PY
trap - ERR HUP INT TERM
step 'VERIFIED core; previous release and DB snapshot retained in backups'
