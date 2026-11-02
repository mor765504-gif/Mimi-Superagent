# Dry run of the Core v8 -> v14 migration against a consistent COPY of production data.
# Production DB, releases, symlinks and services are not modified. The copy is deleted at exit.
set -euo pipefail
sec() { printf '\n===== %s =====\n' "$*"; }

REL=/var/tmp/gha/rel-$SRC_REV
WORK=$(mktemp -d /var/tmp/gha/dry-XXXXXX)
trap 'rm -rf "$WORK" "$REL"' EXIT
mkdir -p "$REL" && tar -xzf "$SRC_TGZ" -C "$REL"
OLD=$(readlink -f /opt/assisthub-lean/current)
set -a; . /etc/assisthub-core/core.env; set +a

sec layout
echo "current: $OLD"; ls "$OLD" | tr '\n' ' '; echo
echo "new:     $REL"; ls "$REL" | tr '\n' ' '; echo
/usr/bin/python3 --version
/usr/bin/python3 -c 'import pypdf; print("pypdf", pypdf.__version__)' 2>&1 | tail -1 || true
du -sh "$ASSISTHUB_BLOB_DIR" 2>/dev/null || true

sec snapshot with current release code
PYTHONPATH="$OLD/core:$OLD" /usr/bin/python3 - "$ASSISTHUB_DB_PATH" "$ASSISTHUB_BLOB_DIR" "$WORK/snap" <<'PY'
import sys, json
from assisthub_core import backup
m = backup.snapshot(sys.argv[1], sys.argv[2], sys.argv[3])
print("snapshot schema", m["schema_version"], "blobs", len(m["blobs"]), "tables", len(m["row_counts"]))
PY

sec migrate the copy with new code
cp "$WORK/snap/core.db" "$WORK/work.db"
PYTHONPATH="$REL/core:$REL" /usr/bin/python3 - "$WORK" <<'PY'
import sys, json, sqlite3, time
from pathlib import Path
from assisthub_core import backup, store
w = Path(sys.argv[1])
before = json.loads((w / "snap/manifest.json").read_text())["row_counts"]
t = time.time()
s = store.Store(str(w / "work.db"), str(w / "blobs"))
s.close()
print("migration seconds %.2f" % (time.time() - t))
c = sqlite3.connect(str(w / "work.db"))
print("schema_version", c.execute("select value from schema_meta where key='schema_version'").fetchone()[0])
print("integrity", backup.integrity_check(c))
after = backup.row_counts(c)
changed = {k: (v, after.get(k)) for k, v in before.items() if after.get(k) != v}
print("pre-existing tables", len(before), "changed", changed or "none")
print("new tables", sorted(set(after) - set(before)))
sys.exit(1 if changed else 0)
PY

sec new code tests on server python
set +e
cd "$REL/core" && PYTHONPATH="$REL/core:$REL" PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m unittest discover -s tests -t . > "$WORK/core-tests.log" 2>&1
tail -3 "$WORK/core-tests.log"; grep -hE '^(ModuleNotFoundError|ImportError)' "$WORK/core-tests.log" | sort | uniq -c
cd "$REL" && PYTHONPATH="$REL/core:$REL" PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m unittest discover -s adapters/tests -t . > "$WORK/adapter-tests.log" 2>&1
tail -3 "$WORK/adapter-tests.log"; grep -hE '^(ModuleNotFoundError|ImportError)' "$WORK/adapter-tests.log" | sort | uniq -c
echo DRYRUN_DONE
