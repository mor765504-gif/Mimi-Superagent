# Roll back only the canonical Remote Control installation with known identity.
# The legacy installer has no ownership receipt. Unknown artifacts are preserved.
set -euo pipefail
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

UNIT=antigravity-cli-daemon.service
USER_DIR=$H/.config/systemd/user
DROPIN_DIR=$USER_DIR/$UNIT.d
# Do not follow operator redirects when inspecting or removing known entries.
for directory in "$H" "$H/.config" "$H/.config/systemd" "$USER_DIR" "$DROPIN_DIR"; do
  if [ -L "$directory" ]; then
    echo "UNVERIFIED: redirected configuration directory $directory; preserved" >&2
    exit 2
  fi
done
FRAGMENT=$(as_agy systemctl --user show "$UNIT" -p FragmentPath --value) || exit 2
if [ -z "$FRAGMENT" ] && [ ! -e "$USER_DIR/$UNIT" ] && [ ! -e "$DROPIN_DIR" ]; then
  echo "No canonical Remote Control installation found."
  exit 0
fi
EXEC_START=$(as_agy systemctl --user show "$UNIT" -p ExecStart --value) || exit 2
WORKDIR=$(as_agy systemctl --user show "$UNIT" -p WorkingDirectory --value) || exit 2
# Bind the stop to the effective command and workspace, including any overrides.
if [ "$FRAGMENT" != "$USER_DIR/$UNIT" ] || [ ! -f "$FRAGMENT" ] || [ -L "$FRAGMENT" ] || [ "$WORKDIR" != "$W" ]; then
  echo "UNVERIFIED: canonical unit identity incomplete; preserved" >&2
  exit 2
fi
case "$EXEC_START" in
  *"} {"*|*"} ; {"*) echo "UNVERIFIED: multiple daemon commands; preserved" >&2; exit 2 ;;
esac
case "$EXEC_START" in
  "{ path=$H/.local/bin/agy ; argv[]=$H/.local/bin/agy remote-control serve ; "*" }") ;;
  *) echo "UNVERIFIED: effective daemon command differs; preserved" >&2; exit 2 ;;
esac

as_agy systemctl --user stop "$UNIT"
as_agy systemctl --user disable "$UNIT"

# Match complete bytes from agy-remote-control-install.sh. Preserve modified files,
# symlinks and all other operator entries, even inside this same directory.
status=0
for name in 10-proxy.conf 20-workdir.conf; do
  file=$DROPIN_DIR/$name
  if [ ! -e "$file" ] && [ ! -L "$file" ]; then
    continue
  fi
  if [ "$name" = 10-proxy.conf ]; then
    expected='[Service]
Environment=HTTPS_PROXY=http://127.0.0.1:18083
Environment=https_proxy=http://127.0.0.1:18083
Environment=HTTP_PROXY=http://127.0.0.1:18083
Environment=http_proxy=http://127.0.0.1:18083
Environment=ALL_PROXY=http://127.0.0.1:18083
Environment=all_proxy=http://127.0.0.1:18083
Environment=NO_PROXY=localhost,127.0.0.1,::1
Environment=no_proxy=localhost,127.0.0.1,::1
Environment=AGY_CLI_DISABLE_AUTO_UPDATE=true'
  else
    expected="[Service]
WorkingDirectory=$W"
  fi
  if [ -f "$file" ] && [ ! -L "$file" ] && printf '%s\n' "$expected" | cmp -s - "$file"; then
    rm -- "$file"
  else
    echo "UNVERIFIED: modified or redirected $file; preserved" >&2
    status=2
  fi
done
as_agy systemctl --user daemon-reload
echo "Canonical Remote Control unit stopped and disabled; rollback status=$status."
exit "$status"
