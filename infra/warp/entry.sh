#!/bin/sh
# Official WARP client in tunnel mode (MASQUE): the container's own traffic goes through the
# CloudflareWARP interface on the kernel TCP stack. microsocks serves SOCKS5 on 40001, which the
# host publishes on 127.0.0.1:40001 only. Proxy mode's userspace stack was ~40% slower per request.
set -e
mkdir -p /run/dbus && rm -f /run/dbus/pid && dbus-daemon --system --fork
warp-svc >/var/log/warp-svc.log 2>&1 &
for i in $(seq 1 30); do warp-cli --accept-tos status >/dev/null 2>&1 && break; sleep 1; done
warp-cli --accept-tos registration show >/dev/null 2>&1 || warp-cli --accept-tos registration new
warp-cli --accept-tos tunnel protocol set MASQUE
warp-cli --accept-tos mode warp
warp-cli --accept-tos connect
exec microsocks -i 0.0.0.0 -p 40001
