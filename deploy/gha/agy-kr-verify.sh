# Read-only check of the agy Korea inbound after agy-kr-inbound.sh.
# Reports the restart unit result, sing-box state, egress country direct vs via 127.0.0.1:18082,
# then runs one fixed test prompt through agy as assisthub-agy with the proxy set.
# Changes nothing; no tokens or credentials are printed.
set -u
sec() { printf '\n===== %s =====\n' "$*"; }
U=assisthub-agy
H=/var/lib/assisthub-agy
P=http://127.0.0.1:18082

sec "restart unit"
for u in $(systemctl list-units --all --plain --no-legend 'agy-kr-singbox-restart-*' | awk '{print $1}'); do
  echo "$u"; journalctl -u "$u" --no-pager -o cat | tail -5
done
ls -1 /etc/sing-box/config.json.bak-agy-kr-* 2>/dev/null

sec sing-box
systemctl is-active sing-box; systemctl show sing-box -p ActiveEnterTimestamp
ss -ltnp 'sport = :18082'
python3 - <<'PY'
import json
cfg = json.load(open('/etc/sing-box/config.json'))
print('agy-kr-in inbound:', [i for i in cfg.get('inbounds', []) if i.get('tag') == 'agy-kr-in'])
print('route.rules[0]:', cfg.get('route', {}).get('rules', [None])[0])
PY

sec "egress country"
echo "direct: $(curl -s --max-time 15 https://ipinfo.io/country)"
echo "via agy-kr-in: $(curl -s --max-time 15 -x "$P" https://ipinfo.io/country)"

sec "agy via proxy (fixed test prompt)"
UID_AGY=$(id -u "$U")
T=$(mktemp -d /var/tmp/agy-kr.XXXXXX); trap 'rm -rf "$T"' EXIT
chown "$U" "$T"
runuser -u "$U" -- env -i HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
  XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
  AGY_CLI_DISABLE_AUTO_UPDATE=true HTTPS_PROXY="$P" https_proxy="$P" HTTP_PROXY="$P" http_proxy="$P" \
  ALL_PROXY="$P" all_proxy="$P" NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 \
  sh -c "cd '$T' && timeout 150 agy --model gemini-3.8-flash-medium --output-format json -p 'Reply with exactly: ok'" \
  < /dev/null 2>&1 | head -40
echo "agy exit: ${PIPESTATUS[0]}"

sec "control: agy with the proxy pointed at a closed port (127.0.0.1:18099)"
# A connection error here means agy honours the proxy variables; the same eligibility error means it ignores them.
D=http://127.0.0.1:18099
ss -ltn 'sport = :18099' | grep -q 18099 && { echo "18099 in use; skip"; exit 0; }
runuser -u "$U" -- env -i HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
  XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
  AGY_CLI_DISABLE_AUTO_UPDATE=true HTTPS_PROXY="$D" https_proxy="$D" HTTP_PROXY="$D" http_proxy="$D" \
  ALL_PROXY="$D" all_proxy="$D" NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 \
  sh -c "cd '$T' && timeout 60 agy --model gemini-3.8-flash-medium --output-format json -p 'Reply with exactly: ok'" \
  < /dev/null 2>&1 | head -20
echo "agy exit: ${PIPESTATUS[0]}"
exit 0
