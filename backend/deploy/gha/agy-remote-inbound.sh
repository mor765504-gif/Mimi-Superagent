# Adds the agy-only Remote Control Korea inbound to sing-box:
#   inbound  {"type":"http","tag":"agy-remote-in","listen":"127.0.0.1","listen_port":18083}
#   rule     agy-remote-in -> KR_TEST, top priority in route.rules
# Backs up the config, validates with `sing-box check`, and aborts with no change on any failure.
# The restart runs detached a few seconds after this script exits, because the deploy SSH session
# may itself travel through sing-box. If sing-box is not active with 18083 listening after the
# restart, the backup is restored and sing-box restarted again.
set -eu
C=/etc/sing-box/config.json
TS=$(date +%Y%m%d-%H%M%S)
B=$C.bak-agy-remote-$TS
N=$(mktemp /etc/sing-box/.config.agy-remote.XXXXXX)
trap 'rm -f "$N"' EXIT

sing-box version | head -1
if ss -ltn 'sport = :18083' | grep -q 18083; then echo "port 18083 already in use"; ss -ltnp 'sport = :18083'; exit 1; fi

python3 - "$C" "$N" <<'PY'
import json, sys
src, dst = sys.argv[1], sys.argv[2]
cfg = json.load(open(src))
tags = [o.get('tag') for o in cfg.get('outbounds', [])]
if 'KR_TEST' not in tags:
    sys.exit('ABORT: no KR_TEST outbound: %s' % tags)
if any(i.get('tag') == 'agy-remote-in' for i in cfg.get('inbounds', [])):
    sys.exit('ABORT: agy-remote-in already present')
cfg.setdefault('inbounds', []).append(
    {'type': 'http', 'tag': 'agy-remote-in', 'listen': '127.0.0.1', 'listen_port': 18083})
rules = cfg.setdefault('route', {}).setdefault('rules', [])
rule = {'inbound': ['agy-remote-in'], 'outbound': 'KR_TEST'}
if any('action' in r for r in rules):
    rule = {'inbound': ['agy-remote-in'], 'action': 'route', 'outbound': 'KR_TEST'}
rules.insert(0, rule)
json.dump(cfg, open(dst, 'w'), indent=2, ensure_ascii=False)
print('new rule:', rule)
print('route.rules[0:3]:', json.dumps(rules[:3], ensure_ascii=False))
PY

sing-box check -c "$N"
echo "sing-box check: OK"
cp -p "$C" "$B"
chmod --reference="$C" "$N"; chown --reference="$C" "$N"
mv "$N" "$C"
echo "installed; backup $B"

systemd-run --quiet --unit "agy-remote-singbox-restart-$TS" --on-active=5 /bin/sh -c "
  systemctl restart sing-box; sleep 4
  if systemctl is-active --quiet sing-box && ss -ltn 'sport = :18083' | grep -q 18083; then
    echo 'agy-remote: sing-box active, 18083 listening'
  else
    echo 'agy-remote: restart check failed, restoring $B'; cp -p '$B' '$C'; systemctl restart sing-box
  fi"
echo "restart scheduled in 5s as agy-remote-singbox-restart-$TS (journalctl -u agy-remote-singbox-restart-$TS)"
