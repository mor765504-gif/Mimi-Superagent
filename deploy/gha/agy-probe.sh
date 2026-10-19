# Read-only agy probe before installing the gateway (PR A, assisthub#219).
# Reports the agy account, version, CLI flags, login/keyring state and the sing-box KR inbound,
# then runs the gateway selftest from a throwaway directory. Installs, enables and restarts nothing.
# The selftest prompt is a fixed test string; no tokens or credentials are printed.
set -u
sec() { printf '\n===== %s =====\n' "$*"; }
U=assisthub-agy
H=/var/lib/assisthub-agy

sec account
if ! id "$U" >/dev/null 2>&1; then echo "ABORT: user $U missing"; exit 1; fi
UID_AGY=$(id -u "$U"); id "$U"
loginctl show-user "$U" -p Linger -p State 2>/dev/null || echo "no logind session/linger info"
ls -ld "$H" "$H/.gemini" "$H/.local/share/keyrings" 2>&1 | sed 's/^/  /'
ls -1 "$H/.gemini" 2>/dev/null | sed 's/^/  .gemini\//'
ls -1 /run/user/"$UID_AGY" 2>/dev/null | sed 's/^/  run\//'

as_agy() {
  runuser -u "$U" -- env -i HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
    XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
    AGY_CLI_DISABLE_AUTO_UPDATE=true "$@"
}

sec binary and version
AGY=$(as_agy sh -c 'command -v agy' 2>/dev/null)
echo "agy path: ${AGY:-NOT FOUND}"
[ -n "$AGY" ] || exit 1
ls -l "$AGY"; readlink -f "$AGY"
VERSION_OUT=$(as_agy "$AGY" --version 2>&1 < /dev/null); echo "$VERSION_OUT"

sec "cli help (flag names)"
as_agy timeout 30 "$AGY" --help < /dev/null 2>&1 | head -120

sec keyring
as_agy sh -c 'pgrep -u "$(id -u)" -a gnome-keyring || echo "gnome-keyring-daemon not running"'
as_agy sh -c 'command -v busctl >/dev/null && busctl --user list 2>/dev/null | grep -i -E "secrets|keyring" || echo "no Secret Service on user bus"'

sec "sing-box KR inbound"
C=/etc/sing-box/config.json
if [ -f "$C" ]; then
  python3 - "$C" <<'PY'
import json, sys
cfg = json.load(open(sys.argv[1]))
print('outbounds:', [o.get('tag') for o in cfg.get('outbounds', [])])
for i in cfg.get('inbounds', []):
    if i.get('listen') in ('127.0.0.1', '::1'):
        print('loopback inbound:', i.get('tag'), i.get('type'), i.get('listen_port'))
print('agy-kr-in rule:', [r for r in cfg.get('route', {}).get('rules', []) if 'agy-kr-in' in json.dumps(r)])
PY
else
  echo "no $C"
fi

sec "gateway selftest (throwaway dir, no --agent: agent file not installed yet)"
case "$VERSION_OUT" in *1.2.17*) ;; *) echo "SKIP: agy is not 1.2.17; gateway would refuse it"; exit 0;; esac
T=$(mktemp -d /var/tmp/agy-probe.XXXXXX)
trap 'rm -rf "$T"' EXIT
mkdir "$T/src" "$T/work" "$T/schemas"
tar -xzf "$SRC_TGZ" --no-same-owner -C "$T/src" adapters core deploy/hermes/wecom_cards.py
cat > "$T/gateway.json" <<JSON
{"binary": "$AGY", "expected_version": "1.2.17",
 "argv": ["--model", "{model}", "--input-format", "stream-json", "--output-format", "stream-json",
          "--json-schema", "{schema_file}"],
 "input_line": {"event": "user", "message": {"role": "user", "content": "{prompt}"}},
 "models": ["gemini-3.8-flash-medium", "gemini-3.8-flash-high"],
 "default_timeout": 120, "workdir": "$T/work", "schema_dir": "$T/schemas",
 "region_proxy": "http://127.0.0.1:18082"}
JSON
chown -R "$U" "$T/work" "$T/schemas"; chmod 0644 "$T/gateway.json"; chmod -R a+rX "$T/src"; chmod 0755 "$T"
# Never direct: requests from Hong Kong got the account judged ineligible (deploy/agy/README.md).
for mode in --via-proxy; do
  echo "--- selftest $mode"
  as_agy sh -c "cd '$T/src' && PYTHONPATH=core:. PYTHONDONTWRITEBYTECODE=1 timeout 200 python3 -m adapters.agy_gateway selftest --config '$T/gateway.json' --model gemini-3.8-flash-medium $mode" < /dev/null 2>&1 | grep -v '"event":"init"' | cut -c1-600 | head -40
  echo "selftest exit: ${PIPESTATUS[0]}"
done
exit 0
