# Read-only production observation. Prints names, links, unit wiring and schema; never secret values.
set -u
sec() { printf '\n===== %s =====\n' "$*"; }

sec host; date -Is; uptime; df -h / /var /opt 2>/dev/null | sort -u

sec lean releases
readlink -f /opt/assisthub-lean/current
ls -1t /opt/assisthub-lean/releases | head -8
sec frugal releases
ls -la /opt/assisthub-frugal 2>/dev/null; ls -1t /opt/assisthub-frugal/releases 2>/dev/null | head -5
find / -xdev -maxdepth 6 -type l -name frugal_ingress -printf '%p -> %l\n' 2>/dev/null | head

sec units
systemctl list-units --no-pager --plain 'assisthub*' 'hermes*' 'sre-*' | head -40
sec core unit
systemctl cat assisthub-core --no-pager 2>/dev/null | grep -vE '^\s*#' | grep -vE 'Environment=.*(KEY|TOKEN|SECRET)'
systemctl show assisthub-core -p ActiveEnterTimestamp -p MainPID --no-pager
sec drain unit
systemctl cat assisthub-drain --no-pager 2>/dev/null | grep -E 'ExecStart|WorkingDirectory|EnvironmentFile|User'

sec "core schema, read-only"
python3 - <<'PY'
import sqlite3
c = sqlite3.connect("file:/var/lib/assisthub-core/core.db?mode=ro", uri=True)
tabs = [r[0] for r in c.execute("select name from sqlite_master where type='table' order by 1")]
print("tables", len(tabs))
if "schema_meta" in tabs:
    print("schema_meta", c.execute("select * from schema_meta").fetchall())
print("user_version", c.execute("pragma user_version").fetchone()[0])
print("quick_check", c.execute("pragma quick_check").fetchone()[0])
PY
ls -1t /var/lib/assisthub-core/backups 2>/dev/null | head -5
du -sh /var/lib/assisthub-core/core.db* 2>/dev/null

sec "env files, names only"
ls -la /etc/assisthub-core/
for f in /etc/assisthub-core/luna.env /etc/assisthub-core/azure.env; do
  [ -f "$f" ] && { echo "$f keys:"; sed -E 's/=.*//' "$f"; }
done

sec hermes profiles
ls -1 /home/hermes/.hermes/profiles 2>/dev/null
for p in /home/hermes/.hermes/profiles/*/config.yaml /home/hermes/.hermes/config.yaml; do
  [ -f "$p" ] && { echo "-- $p"; grep -nE '^\s*(provider|model|default):' "$p" | head -4; }
done
exit 0
