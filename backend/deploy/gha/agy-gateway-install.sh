# Installs and starts the agy gateway (assisthub#219) as assisthub-agy's user service.
# Code: /opt/assisthub-agy/releases/<rev> (stdlib-only gateway; Core's Lean release is untouched).
# Config: /etc/assisthub-agy/gateway.json from deploy/agy/gateway.json.example (--agent, Korea proxy).
# No consumer is switched. Verifies with one fixed prompt over the socket; on any failure the
# service is disabled again. Rollback: deploy/gha/agy-gateway-stop.sh (or disable --now by hand).
set -eu
sec() { printf '\n===== %s =====\n' "$*"; }
U=assisthub-agy; H=/var/lib/assisthub-agy; UID_AGY=$(id -u "$U")
BASE=/opt/assisthub-agy; REL=$BASE/releases/$SRC_REV
as_user() { runuser -u "$U" -- env XDG_RUNTIME_DIR=/run/user/"$UID_AGY" \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus "$@"; }
fail() { echo "FAIL: $*"; as_user systemctl --user disable --now assisthub-agy 2>&1 || true
         journalctl _SYSTEMD_USER_UNIT=assisthub-agy.service --no-pager -n 30 2>&1 || true; exit 1; }

sec release
getent group assisthub-agy-clients >/dev/null || groupadd --system assisthub-agy-clients
install -d -m 0755 "$BASE" "$BASE/releases"
if [ ! -d "$REL" ]; then
  rm -rf "$REL.tmp"; install -d -m 0755 "$REL.tmp"
  tar -xzf "$SRC_TGZ" --no-same-owner -C "$REL.tmp" adapters/__init__.py adapters/agy_gateway \
    deploy/agy deploy/systemd/assisthub-agy.service deploy/tmpfiles.d/assisthub-agy.conf
  rm -rf "$REL.tmp/adapters/agy_gateway/tests"; chmod -R a+rX,go-w "$REL.tmp"; mv -T "$REL.tmp" "$REL"
fi
ln -sfn "$REL" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"
echo "current -> $(readlink -f "$BASE/current")"

sec config
install -d -m 0755 /etc/assisthub-agy
C=/etc/assisthub-agy/gateway.json
if [ -f "$C" ] && ! cmp -s "$C" "$REL/deploy/agy/gateway.json.example"; then cp -p "$C" "$C.bak-$SRC_REV"; fi
install -m 0644 -o root -g root "$REL/deploy/agy/gateway.json.example" "$C"
grep -E '"(--agent|region_proxy)"|assisthub-inference|18082' "$C"
install -d -m 0700 -o "$U" -g "$U" "$H/.gemini/config/agents/assisthub-inference"
install -m 0600 -o "$U" -g "$U" "$REL/deploy/agy/agent.md" "$H/.gemini/config/agents/assisthub-inference/agent.md"
grep '^tools:' "$H/.gemini/config/agents/assisthub-inference/agent.md"
install -m 0644 "$REL/deploy/tmpfiles.d/assisthub-agy.conf" /etc/tmpfiles.d/assisthub-agy.conf
systemd-tmpfiles --create assisthub-agy.conf
ls -ld /run/assisthub-agy
install -d -o "$U" -g "$U" "$H/.config" "$H/.config/systemd" "$H/.config/systemd/user"
install -m 0644 -o "$U" -g "$U" "$REL/deploy/systemd/assisthub-agy.service" "$H/.config/systemd/user/assisthub-agy.service"

sec "config check"
as_user sh -c "cd '$BASE/current' && PYTHONPATH='$BASE/current' python3 -c 'from adapters.agy_gateway.server import Config, check_version; c = Config.load(\"$C\"); check_version(c); print(\"config ok, proxy\", c.region_proxy)'" \
  || fail "config"

sec start
as_user systemctl --user daemon-reload
as_user systemctl --user stop assisthub-agy 2>/dev/null || true
rm -f /run/assisthub-agy/agy.sock   # a stale socket would pass the readiness wait below
as_user systemctl --user enable --now assisthub-agy || fail "enable"
for i in $(seq 1 20); do [ -S /run/assisthub-agy/agy.sock ] && break; sleep 1; done
as_user systemctl --user is-active assisthub-agy || fail "not active"
[ -S /run/assisthub-agy/agy.sock ] || fail "no socket"
ls -l /run/assisthub-agy/
[ "$(stat -c %G /run/assisthub-agy/agy.sock)" = assisthub-agy-clients ] || fail "socket group" 

sec "socket smoke test (fixed prompt)"
python3 - <<'PY' || fail "smoke"
import asyncio, json, sys
async def main():
    r, w = await asyncio.open_unix_connection('/run/assisthub-agy/agy.sock', limit=1 << 20)
    w.write((json.dumps({'op': 'infer_once', 'model': 'gemini-3.8-flash-medium', 'timeout': 150,
        'schema': {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok'],
                   'additionalProperties': False},
        'prompt': 'Return the JSON object {"ok": true}.'}) + '\n').encode())
    await w.drain()
    reply = json.loads(await asyncio.wait_for(r.readline(), 170))
    w.close()
    print('reply:', json.dumps(reply)[:400])
    sys.exit(0 if reply.get('ok') and reply.get('structured') == {'ok': True} else 1)
asyncio.run(main())
PY

sec "access control"
if runuser -u nobody -- python3 -c 'import socket; s = socket.socket(socket.AF_UNIX); s.connect("/run/assisthub-agy/agy.sock")' 2>/dev/null; then
  fail "non-member could connect"
else echo "non-member refused: ok"; fi
runuser -u nobody -- ls "$H" >/dev/null 2>&1 && fail "non-member can list $H" || echo "home closed to others: ok"
echo "members of assisthub-agy-clients: $(getent group assisthub-agy-clients | cut -d: -f4)"
