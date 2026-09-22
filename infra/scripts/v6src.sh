#!/bin/bash
# Pin the IPv6 default-route source address.
#
# Adding entry addresses made the kernel drift its outbound source to the
# newest address. Harmless (GFW only sees the inbound address) but
# non-deterministic, so pin it back and keep it pinned across reboots.
set -uo pipefail

PRIMARY=2400:8d60:6::7174:98aa
GW=2400:8d60:6::1

cat > /etc/systemd/system/runcaihub-v6src.service <<EOF
[Unit]
Description=Pin IPv6 default route source address
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/sbin/ip -6 route replace default via $GW dev eth0 src $PRIMARY
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now runcaihub-v6src.service 2>&1 | tail -1

sleep 1
echo "=== 出口源地址 ==="
echo "  $(curl -6 -s --max-time 10 https://ipv6.icanhazip.com)"

echo "=== 各入口地址仍可出网 ==="
for a in 2400:8d60:6::a1 2400:8d60:6::b2 2400:8d60:6::c3; do
  printf "  %-24s " "$a"
  timeout 10 curl -6 -s --interface "$a" https://ipv6.icanhazip.com || echo FAILED
  echo
done
