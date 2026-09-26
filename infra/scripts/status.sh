#!/bin/bash
# RuncaiHub one-shot status check.
set -uo pipefail
umask 077
scratch=$(mktemp -d) || exit 1
trap 'rm -rf "$scratch"' EXIT

DOMAIN=103-69-128-18.sslip.io
CERTDIR=/var/lib/caddy/.local/share/caddy/certificates/acme-v02.api.letsencrypt.org-directory/$DOMAIN

echo "=== 服务 ==="
for s in sing-box caddy runcaihub-traffic assisthub-api; do
  printf "  %-20s %s\n" "$s" "$(systemctl is-active "$s" 2>/dev/null || true)"
done

echo "=== 监听端口 ==="
ss -tulnp 2>/dev/null | awk '/sing-box|caddy|sshd/ {print "  " $1, $5, $7}' | sed 's/users:.*"\([^"]*\)".*/\1/' | sort -u

# This is deliberately unauthenticated: it cannot validate a user's proxy.
if timeout 10 openssl s_client -connect 127.0.0.1:8445 \
  -servername www.microsoft.com -tls1_3 -verify_return_error \
  -verify_hostname www.microsoft.com </dev/null >/dev/null 2>&1; then
  echo "REALITY handshake-target check: PASS (unauthenticated TLS only)"
else
  echo "REALITY handshake-target check: UNKNOWN (unauthenticated probe failed)"
fi
echo "REALITY user proxy: NOT TESTED (requires authenticated end-to-end test)"

echo "=== 证书到期 ==="
if [ -f "$CERTDIR/$DOMAIN.crt" ]; then
  openssl x509 -enddate -noout -in "$CERTDIR/$DOMAIN.crt" | sed 's/^/  /'
  expire=$(openssl x509 -enddate -noout -in "$CERTDIR/$DOMAIN.crt" | cut -d= -f2)
  days=$(( ( $(date -d "$expire" +%s) - $(date +%s) ) / 86400 ))
  echo "  剩余 $days 天"
else
  echo "  ✗ 证书文件不存在！"
fi

echo "=== UFW ==="
ufw status 2>/dev/null | awk 'NR>3 && NF>3 {printf "  %-12s %s\n", $1, $2}' | sort -u

echo "=== 磁盘 ==="
df -h / | awk 'NR==2 {print "  /  已用 " $3 " / " $2 "  (" $5 ")"}'

echo "=== 流量 ==="
/usr/local/bin/runcaihub-traffic report 2>/dev/null | sed 's/^/  /'

echo "=== AssistHub ==="
# Ignore curlrc and proxy environment: measure the direct HTTPS endpoint with
# the normal CA/hostname checks. Never retry using insecure TLS or follow redirects.
curl_rc=0
metrics=$(curl --disable --noproxy '*' --proto '=https' --silent --show-error \
  --connect-timeout 3 --max-time 8 --output "$scratch/health.json" \
  --write-out '%{http_code} %{time_namelookup} %{time_connect} %{time_appconnect} %{ssl_verify_result}' \
  "https://$DOMAIN/assisthub/health" 2>/dev/null) || curl_rc=$?
python3 - "$curl_rc" "$metrics" "$scratch/health.json" <<'PYHEALTH'
import json
import math
import sys

rc = int(sys.argv[1])
try:
    code, dns, tcp, tls, verify = sys.argv[2].split()
    dns, tcp, tls = map(float, (dns, tcp, tls))
    if not all(math.isfinite(t) and t >= 0 for t in (dns, tcp, tls)):
        raise ValueError("invalid timing")
    if len(code) != 3 or not code.isdigit():
        raise ValueError("invalid HTTP status")
    verify = int(verify)
except ValueError:
    code, dns, tcp, tls, verify = "000", 0, 0, 0, -1
print("  DNS: " + ("FAIL" if rc == 6 else "PASS" if dns > 0 else "UNKNOWN"))
print("  TCP connect: " + ("FAIL" if rc == 7 else "PASS" if tcp > 0 else "UNKNOWN"))
tls_ok = tls > 0 and verify == 0 and rc not in (35, 51, 58, 59, 60, 77, 80, 82, 83, 90, 91)
print("  TLS verify: " + ("PASS" if tls_ok else "FAIL" if rc in (35, 51, 58, 59, 60, 77, 80, 82, 83, 90, 91) or verify > 0 else "UNKNOWN"))
print("  HTTP status: " + (code if tls_ok and code != "000" else "UNKNOWN"))
health = "UNKNOWN"
if rc == 0 and tls_ok:
    health = "FAIL"
    if code == "200":
        try:
            with open(sys.argv[3]) as f:
                body = json.load(f)
            # Local source contract. Confirm the deployed schema before rollout.
            if isinstance(body, dict) and all(body.get(k) == "ok" for k in
                                              ("status", "database", "query_database")):
                health = "HEALTHY"
        except (OSError, ValueError):
            pass
print("  AssistHub application health: " + health)
PYHEALTH

echo "=== 最近 sing-box 日志（仅计数，原文脱敏） ==="
# Adjacent equal windows, sharing one boundary; no raw log text is displayed.
now=$(date +%s)
boundary=$((now - 300))
previous=$((now - 600))
recent_rc=0
previous_rc=0
journalctl -u sing-box --since "@$boundary" --no-pager -o cat \
  2>/dev/null >"$scratch/recent" || recent_rc=$?
journalctl -u sing-box --since "@$previous" --until "@$((boundary - 1))" --no-pager -o cat \
  2>/dev/null >"$scratch/previous" || previous_rc=$?
python3 - "$recent_rc" "$previous_rc" "$scratch/recent" "$scratch/previous" <<'PYLOG'
import re
import sys

if sys.argv[1:3] != ["0", "0"]:
    print("  sing-box logs: UNKNOWN (journal unavailable; details redacted)")
else:
    def counts(path):
        with open(path, errors="replace") as f:
            lines = list(f)
        invalid = sum("processed invalid connection" in line.lower() for line in lines)
        other = sum(bool(re.search(r"\b(error|fatal)\b", line, re.I)) for line in lines
                    if "processed invalid connection" not in line.lower())
        return invalid, other
    recent, errors = counts(sys.argv[3])
    previous, _ = counts(sys.argv[4])
    delta = recent - previous
    trend = "UP" if delta > 0 else "DOWN" if delta < 0 else "FLAT"
    print(f"  invalid connections: recent_5m={recent} previous_5m={previous} delta={delta:+d} trend={trend}")
    print(f"  other error/fatal: recent_5m={errors}")
    print("  Log details redacted; increases are an investigation signal, not proof of service failure.")
    print("  No automatic port/IP changes; invalid connections are not assumed universally benign.")
PYLOG
