#!/bin/bash
# RuncaiHub one-shot status check.
set -uo pipefail

DOMAIN=23-27-96-243.sslip.io
CERTDIR=/var/lib/caddy/.local/share/caddy/certificates/acme-v02.api.letsencrypt.org-directory/$DOMAIN

echo "=== 服务 ==="
for s in sing-box caddy runcaihub-traffic assisthub-api; do
  printf "  %-20s %s\n" "$s" "$(systemctl is-active "$s" 2>&1)"
done

echo "=== 监听端口 ==="
ss -tulnp 2>/dev/null | awk '/sing-box|caddy|sshd/ {print "  " $1, $5, $7}' | sed 's/users:.*"\([^"]*\)".*/\1/' | sort -u

echo "=== REALITY 伪装检查 (对陌生人返回什么证书) ==="
echo | timeout 10 openssl s_client -connect 127.0.0.1:8445 -servername www.microsoft.com -tls1_3 2>/dev/null \
  | grep -E "subject=|Verify return code" | sed 's/^/  /' || echo "  探测失败"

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
printf "  /assisthub/health  "; curl -s -o /dev/null -w "%{http_code}\n" -k --max-time 8 https://$DOMAIN/assisthub/health

echo "=== 最近 sing-box 异常 ==="
echo "  （注: 'REALITY: processed invalid connection' 是正常伪装行为——"
echo "    无密钥的探测者被转发到真微软，不计入异常）"
since=$(systemctl show sing-box -p ActiveEnterTimestamp --value 2>/dev/null)
[ -n "$since" ] || since="24 hours ago"
real=$(journalctl -u sing-box --since "$since" --no-pager 2>/dev/null \
  | grep -iE "error|fatal" | grep -v "processed invalid connection")
n=$(printf '%s' "$real" | grep -c . )
echo "  自本次启动（$since）起真实异常: $n 行"
printf '%s\n' "$real" | tail -3 | sed 's/^/    /'
