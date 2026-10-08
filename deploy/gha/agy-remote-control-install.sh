# Installs and starts AGY Remote Control (mimi-vps) as assisthub-agy's user service.
# Uses the existing Google login in assisthub-agy keyring and isolates traffic through 18083.
#
# Process:
# 1. Read-only discovery: agy --version, remote-control help & status.
# 2. Workspace boundary: enforces workspace in ~assisthub-agy/workspaces/assisthub.
# 3. Start remote-control: launches background daemon with 18083 proxy variables.
# 4. Proxy persistence: inspects generated user service; if proxy env is missing,
#    installs a systemd drop-in and restarts the unit.
set -eu
sec() { printf '\n===== %s =====\n' "$*"; }
U=assisthub-agy
H=/var/lib/assisthub-agy
P=http://127.0.0.1:18083
W=$H/workspaces/assisthub
UID_AGY=$(id -u "$U")

as_agy() {
  runuser -u "$U" -- env -i USER="$U" LOGNAME="$U" HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
    XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
    AGY_CLI_DISABLE_AUTO_UPDATE=true HTTPS_PROXY="$P" https_proxy="$P" HTTP_PROXY="$P" http_proxy="$P" \
    ALL_PROXY="$P" all_proxy="$P" NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 "$@"
}

sec "1. Read-only discovery (agy 1.2.17 CLI & remote-control options)"
as_agy agy --version < /dev/null || true
as_agy agy remote-control --help < /dev/null || true
as_agy agy remote-control start --help < /dev/null || true
as_agy agy remote-control status < /dev/null || true

sec "2. Workspace boundary setup"
install -d -m 0750 -o "$U" -g "$U" "$H/workspaces" "$W"
ls -ld "$H/workspaces" "$W"

sec "3. Start Remote Control as $U"
if as_agy sh -c "cd '$W' && timeout 60 agy remote-control start --name mimi-vps" < /dev/null 2>&1; then
  echo "agy remote-control start --name mimi-vps: OK"
else
  echo "Fallback: trying agy remote-control start without --name"
  as_agy sh -c "cd '$W' && timeout 60 agy remote-control start" < /dev/null 2>&1 || true
fi
as_agy agy remote-control status < /dev/null || true

sec "4. Locate Remote Control systemd user unit and verify proxy environment"
UNIT="antigravity-cli-daemon.service"
if ! as_agy systemctl --user cat "$UNIT" >/dev/null 2>&1; then
  UNIT=""
  # Search user unit files and active units (excluding existing inference gateway assisthub-agy.service)
  for candidate in $(as_agy systemctl --user list-unit-files --no-legend 2>/dev/null | awk '{print $1}' | grep -iE 'antigravity|remote|agy'); do
    if [ "$candidate" != "assisthub-agy.service" ]; then
      UNIT="$candidate"
      break
    fi
  done
  if [ -z "$UNIT" ]; then
    for candidate in $(as_agy systemctl --user list-units --all --no-legend 2>/dev/null | awk '{print $1}' | grep -iE 'antigravity|remote|agy'); do
      if [ "$candidate" != "assisthub-agy.service" ]; then
        UNIT="$candidate"
        break
      fi
    done
  fi
  if [ -z "$UNIT" ]; then
    for f in "$H"/.config/systemd/user/*antigravity*.service "$H"/.config/systemd/user/*remote*.service; do
      if [ -f "$f" ]; then
        UNIT=$(basename "$f")
        break
      fi
    done
  fi
fi

if [ -n "$UNIT" ]; then
  echo "Found Remote Control unit: $UNIT"
  as_agy systemctl --user cat "$UNIT" || true
  ENV_CURRENT=$(as_agy systemctl --user show "$UNIT" -p Environment --value || true)
  echo "Current Unit Environment: $ENV_CURRENT"

  if echo "$ENV_CURRENT" | grep -q "18083"; then
    echo "Unit $UNIT already contains 18083 proxy configuration."
  else
    echo "Unit $UNIT missing proxy variables; installing systemd drop-in..."
    DROPIN_DIR="$H/.config/systemd/user/$UNIT.d"
    install -d -o "$U" -g "$U" "$DROPIN_DIR"
    cat > "$DROPIN_DIR/10-proxy.conf" <<'EOF'
[Service]
Environment=HTTPS_PROXY=http://127.0.0.1:18083
Environment=https_proxy=http://127.0.0.1:18083
Environment=HTTP_PROXY=http://127.0.0.1:18083
Environment=http_proxy=http://127.0.0.1:18083
Environment=ALL_PROXY=http://127.0.0.1:18083
Environment=all_proxy=http://127.0.0.1:18083
Environment=NO_PROXY=localhost,127.0.0.1,::1
Environment=no_proxy=localhost,127.0.0.1,::1
Environment=AGY_CLI_DISABLE_AUTO_UPDATE=true
EOF
    chown -R "$U:$U" "$DROPIN_DIR"
    chmod 0644 "$DROPIN_DIR/10-proxy.conf"

    as_agy systemctl --user daemon-reload
    as_agy systemctl --user restart "$UNIT"
    echo "Restarted $UNIT with proxy drop-in."
  fi

  sec "5. Verify unit state and environment"
  as_agy systemctl --user is-active "$UNIT"
  as_agy systemctl --user show "$UNIT" -p Environment
else
  echo "NOTICE: No dedicated systemd user unit found for remote-control."
  echo "Checking background daemon processes directly:"
  pgrep -u "$U" -a -f "remote-control" || true
fi

sec "6. Final Remote Control Status"
as_agy agy remote-control status || true
