#!/bin/sh
# Install or update binance-agent on the VPS. Run as root from a copy of finance/binance/.
# Keys are not touched here: run set_keys.sh once first.
set -eu
SRC=$(cd "$(dirname "$0")" && pwd)
LIB=/usr/local/lib/binance-agent
ENV=/etc/runcaihub/secrets/binance.env

id binance-agent >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin --gid hermes binance-agent
install -d -m 0755 "$LIB"
install -m 0644 "$SRC"/agent/*.py "$LIB/"
install -m 0644 "$SRC/systemd/binance-agent.service" /etc/systemd/system/
for f in "$SRC"/agent/*.py; do cmp -s "$f" "$LIB/$(basename "$f")" || { echo "install mismatch: $f"; exit 1; }; done
systemctl daemon-reload
[ -f "$ENV" ] || { echo "installed code; no $ENV yet -- run set_keys.sh, then: systemctl enable --now binance-agent"; exit 0; }
systemctl enable binance-agent.service >/dev/null
systemctl restart binance-agent.service
sleep 2
echo "binance-agent: $(systemctl is-active binance-agent.service)"
journalctl -u binance-agent.service -n 5 --no-pager -o cat
