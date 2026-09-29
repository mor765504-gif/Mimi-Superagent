#!/bin/sh
# Write the Binance API keys on the VPS. Run as root, interactively; nothing is echoed.
# Reader key: Enable Reading only. Executor key: Reading + Spot trading.
# Neither may have Withdrawals, Margin, Futures or transfers; restrict both to the VPS IP.
# One key for both roles also works (press Enter at the executor prompts); status then warns.
# Keeps BINANCE_LIVE_TRADING (default 0). Restarts binance-agent if it is installed.
set -eu
ENV=/etc/runcaihub/secrets/binance.env
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
ask() { printf '%s: ' "$1" >&2; stty -echo; IFS= read -r v; stty echo; printf '\n' >&2; printf '%s' "$v"; }
RK=$(ask "reader API key"); RS=$(ask "reader API secret")
TK=$(ask "executor API key (Enter = same as reader)"); TS=""
if [ -n "$TK" ]; then TS=$(ask "executor API secret"); else TK=$RK; TS=$RS; fi
[ -n "$RK" ] && [ -n "$RS" ] || { echo "reader key/secret empty; nothing written"; exit 1; }
LIVE=0
[ -f "$ENV" ] && LIVE=$(sed -n 's/^BINANCE_LIVE_TRADING=//p' "$ENV" | tail -1)
umask 077
TMP=$(mktemp "$ENV.XXXXXX")
printf 'BINANCE_READ_API_KEY=%s\nBINANCE_READ_API_SECRET=%s\nBINANCE_TRADE_API_KEY=%s\nBINANCE_TRADE_API_SECRET=%s\nBINANCE_LIVE_TRADING=%s\n' \
  "$RK" "$RS" "$TK" "$TS" "${LIVE:-0}" > "$TMP"
chmod 0600 "$TMP"; chown root:root "$TMP"; mv "$TMP" "$ENV"
echo "wrote $ENV (reader ${RK%"${RK#????}"}****, live trading ${LIVE:-0})"
if systemctl cat binance-agent.service >/dev/null 2>&1; then
  systemctl enable binance-agent.service >/dev/null; systemctl restart binance-agent.service
  sleep 2; echo "binance-agent: $(systemctl is-active binance-agent.service)"
fi
