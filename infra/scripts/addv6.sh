#!/bin/bash
# Give each user their own IPv6 entry address on eth0.
# Adds live with `ip addr` (no disruption) AND writes them into netplan so they
# survive a reboot. Never runs `netplan apply` - that would be the risky part.
set -uo pipefail

NETPLAN=/etc/netplan/99-virt-eth0.yaml
PRIMARY=2400:8d60:6::7174:98aa
GW=2400:8d60:6::1
ADDRS=("2400:8d60:6::a1" "2400:8d60:6::b2" "2400:8d60:6::c3")

cp -a "$NETPLAN" "$NETPLAN.before-v6entries-$(date +%Y%m%d-%H%M%S)"

echo "=== 1. 写入 netplan（持久化）==="
python3 - "$NETPLAN" "${ADDRS[@]}" <<'PY'
import sys
path, addrs = sys.argv[1], sys.argv[2:]
lines = open(path).read().split("\n")
out, done = [], False
for ln in lines:
    if "2400:8d60:0006:0000:0000:0000:7174:98aa/48" in ln and not done:
        out.append(ln)
        for a in addrs:
            out.append(f"        - {a}/48")
        done = True
    else:
        out.append(ln)
open(path, "w").write("\n".join(out))
print("  netplan updated" if done else "  ANCHOR NOT FOUND")
PY

echo "=== 2. 立即生效（不断线）==="
for a in "${ADDRS[@]}"; do
  if ip -6 addr show dev eth0 | grep -q " $a/"; then
    echo "  $a 已存在"
  else
    ip -6 addr add "$a/48" dev eth0 && echo "  + $a"
  fi
done

echo "=== 3. 当前 v6 地址 ==="
ip -6 addr show dev eth0 scope global | grep inet6

echo "=== 4. 出口源地址检查（关键）==="
exit_ip=$(curl -6 -s --max-time 10 https://ipv6.icanhazip.com)
echo "  默认出口: $exit_ip"
if [ "$exit_ip" != "$PRIMARY" ]; then
  echo "  ⚠ 漂移了，钉回 $PRIMARY"
  ip -6 route replace default via "$GW" dev eth0 src "$PRIMARY" 2>&1
  sleep 1
  echo "  修正后: $(curl -6 -s --max-time 10 https://ipv6.icanhazip.com)"
else
  echo "  ✓ 未漂移"
fi

echo "=== 5. 逐地址出网测试 ==="
for a in "${ADDRS[@]}" "$PRIMARY"; do
  printf "  %-28s " "$a"
  curl -6 -s --max-time 10 --interface "$a" https://ipv6.icanhazip.com || echo "FAILED"
  echo
done
