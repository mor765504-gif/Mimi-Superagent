#!/bin/sh
# Official WARP client in proxy mode (MASQUE), exposed to the host on 127.0.0.1:40001 only.
set -e
mkdir -p /run/dbus && rm -f /run/dbus/pid && dbus-daemon --system --fork
warp-svc >/var/log/warp-svc.log 2>&1 &
for i in $(seq 1 30); do warp-cli --accept-tos status >/dev/null 2>&1 && break; sleep 1; done
warp-cli --accept-tos registration show >/dev/null 2>&1 || warp-cli --accept-tos registration new
warp-cli --accept-tos tunnel protocol set MASQUE
warp-cli --accept-tos mode proxy
warp-cli --accept-tos proxy port 40000
warp-cli --accept-tos connect
exec socat TCP-LISTEN:40001,fork,reuseaddr TCP:127.0.0.1:40000
