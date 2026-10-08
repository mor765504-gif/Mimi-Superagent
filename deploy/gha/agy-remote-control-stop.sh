# Stops and unregisters AGY Remote Control without touching 18082 inference gateway.
# Actions:
# 1. Stops remote-control via CLI (`agy remote-control stop`).
# 2. Stops and disables any remote-control systemd user unit.
# 3. Removes the systemd proxy drop-in directory if present.
# 4. Cleans up user systemd state.
# (Sing-box inbound removal can be done separately or by restoring config backup).
set -u
sec() { printf '\n===== %s =====\n' "$*"; }
U=assisthub-agy
H=/var/lib/assisthub-agy
P=http://127.0.0.1:18083
UID_AGY=$(id -u "$U")

as_agy() {
  runuser -u "$U" -- env -i USER="$U" LOGNAME="$U" HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
    XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
    AGY_CLI_DISABLE_AUTO_UPDATE=true HTTPS_PROXY="$P" https_proxy="$P" HTTP_PROXY="$P" http_proxy="$P" \
    ALL_PROXY="$P" all_proxy="$P" NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 "$@"
}

sec "1. Stop Remote Control via CLI"
as_agy agy remote-control stop || true

sec "2. Find and disable user units"
UNIT="antigravity-cli-daemon.service"
if as_agy systemctl --user cat "$UNIT" >/dev/null 2>&1; then
  echo "Stopping and disabling $UNIT"
  as_agy systemctl --user stop "$UNIT" || true
  as_agy systemctl --user disable "$UNIT" || true
fi
for candidate in $(as_agy systemctl --user list-units --all --no-legend 2>/dev/null | awk '{print $1}' | grep -iE 'antigravity|remote|agy'); do
  if [ "$candidate" != "assisthub-agy.service" ] && [ "$candidate" != "$UNIT" ]; then
    echo "Stopping and disabling $candidate"
    as_agy systemctl --user stop "$candidate" || true
    as_agy systemctl --user disable "$candidate" || true
  fi
done

sec "3. Remove proxy drop-in configuration"
if [ -d "$H/.config/systemd/user/$UNIT.d" ]; then
  echo "Removing $H/.config/systemd/user/$UNIT.d"
  rm -rf "$H/.config/systemd/user/$UNIT.d"
fi
# Also clean up any lingering drop-ins matching antigravity or remote
for d in "$H"/.config/systemd/user/*antigravity*.service.d "$H"/.config/systemd/user/*remote*.service.d; do
  if [ -d "$d" ]; then
    echo "Removing $d"
    rm -rf "$d"
  fi
done

as_agy systemctl --user daemon-reload || true

sec "4. Verify Remote Control stopped"
as_agy agy remote-control status || true
pgrep -u "$U" -a -f "remote-control" || echo "No remote-control process running"

echo ""
echo "Remote Control stopped."
echo "Inference gateway on 18082 (/run/assisthub-agy/agy.sock) is UNTOUCHED."
echo "To revert sing-box 18083 inbound, restore /etc/sing-box/config.json from backup:"
ls -lt /etc/sing-box/config.json.bak-agy-remote-* 2>/dev/null | head -3 || echo "  (no backup file found)"
