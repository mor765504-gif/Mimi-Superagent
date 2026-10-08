# Read-only verification of the AGY Remote Workbench environment.
# Checks:
# 1. Network egress (direct HK, 18082 KR, 18083 KR).
# 2. Existing inference gateway non-interference (18082 socket healthy).
# 3. Remote Control daemon state (agy remote-control status, user unit active).
# 4. Daemon environment (persisted 18083 proxy variables).
# 5. Isolation & permissions (UID assisthub-agy, no public 0.0.0.0/:: ports,
#    Core DB unreadable, production release read-only, workspace isolated).
set -u
sec() { printf '\n===== %s =====\n' "$*"; }
U=assisthub-agy
H=/var/lib/assisthub-agy
P_INF=http://127.0.0.1:18082
P_REM=http://127.0.0.1:18083
W=$H/workspaces/assisthub
UID_AGY=$(id -u "$U")

as_agy() {
  runuser -u "$U" -- env -i USER="$U" LOGNAME="$U" HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
    XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
    AGY_CLI_DISABLE_AUTO_UPDATE=true HTTPS_PROXY="$P_REM" https_proxy="$P_REM" \
    HTTP_PROXY="$P_REM" http_proxy="$P_REM" ALL_PROXY="$P_REM" all_proxy="$P_REM" \
    NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 "$@"
}

sec "1. Network Egress"
echo "direct:            $(curl -s --max-time 15 https://ipinfo.io/country || echo 'timed out')"
echo "via 18082 (infer): $(curl -s --max-time 15 -x "$P_INF" https://ipinfo.io/country || echo 'failed')"
echo "via 18083 (remote):$(curl -s --max-time 15 -x "$P_REM" https://ipinfo.io/country || echo 'failed')"
ss -ltnp 'sport = :18082'
ss -ltnp 'sport = :18083'

sec "2. Inference Gateway Health (18082 non-interference check)"
if [ -S /run/assisthub-agy/agy.sock ]; then
  echo "/run/assisthub-agy/agy.sock: present"
  ls -l /run/assisthub-agy/agy.sock
  as_agy systemctl --user is-active assisthub-agy || echo "warning: assisthub-agy service not active"
else
  echo "note: /run/assisthub-agy/agy.sock not present"
fi

sec "3. Remote Control Daemon State"
as_agy agy remote-control status || true

UNIT="antigravity-cli-daemon.service"
if ! as_agy systemctl --user cat "$UNIT" >/dev/null 2>&1; then
  UNIT=""
  for candidate in $(as_agy systemctl --user list-units --all --no-legend 2>/dev/null | awk '{print $1}' | grep -iE 'antigravity|remote|agy'); do
    if [ "$candidate" != "assisthub-agy.service" ]; then
      UNIT="$candidate"
      break
    fi
  done
fi
if [ -n "$UNIT" ]; then
  echo "Remote Control Unit: $UNIT"
  as_agy systemctl --user is-active "$UNIT" || echo "Unit $UNIT not active"
  sec "4. Daemon Environment (18083 Proxy check)"
  as_agy systemctl --user show "$UNIT" -p Environment
  sec "4.1 Recent Daemon Logs"
  as_agy journalctl --user -u "$UNIT" -n 30 --no-pager || true
else
  echo "No dedicated systemd user unit found; checking background processes:"
  pgrep -u "$U" -a -f "remote-control" || true
fi

sec "5. Security & Isolation"
# Remote control daemon must NOT run as root
if pgrep -u 0 -f "remote-control" >/dev/null 2>&1; then
  echo "FAIL: remote-control process found running as root!"
else
  echo "OK: No remote-control process running as root"
fi

# Check for unexpected public listeners
echo "Checking for unexpected public listeners from assisthub-agy processes:"
PUBLIC_LISTEN=$(ss -tulpn | grep "uid:$UID_AGY" | grep -E '0\.0\.0\.0|:::' || true)
if [ -n "$PUBLIC_LISTEN" ]; then
  echo "WARNING: assisthub-agy is listening on public interfaces:"
  echo "$PUBLIC_LISTEN"
else
  echo "OK: No public (0.0.0.0 / ::) listeners owned by $U"
fi

# Core DB read denial
echo -n "Check $U cannot read Core DB: "
if runuser -u "$U" -- ls /var/lib/assisthub-core >/dev/null 2>&1; then
  echo "FAIL: $U can access /var/lib/assisthub-core"
else
  echo "OK (access denied)"
fi

# Production release write denial
echo -n "Check $U cannot write to production release: "
if [ -d /opt/assisthub-lean/current ]; then
  if runuser -u "$U" -- test -w /opt/assisthub-lean/current; then
    echo "FAIL: $U can write to /opt/assisthub-lean/current"
  else
    echo "OK (read-only)"
  fi
else
  echo "OK (/opt/assisthub-lean/current not present on this host)"
fi

# Workspace isolation check
echo "Workspace check:"
ls -ld "$W" 2>/dev/null || echo "Workspace $W not found"

sec "Verification Complete"
exit 0
