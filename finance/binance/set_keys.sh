#!/bin/sh
# Write the Binance API keys on the VPS. Run as root, interactively; nothing is echoed.
# Reader key: Enable Reading only. Executor key: Reading + Spot trading.
# Neither may have Withdrawals, Margin, Futures or transfers; restrict both to the VPS IP.
# One key for both roles also works (press Enter at the executor prompts); status then warns.
# --stdin: no terminal needed; reads "key\nsecret\n" from stdin and uses that one key for both roles:
#   read -rs "K?API Key: "; echo; read -rs "S?Secret Key: "; echo; printf '%s\n%s\n' "$K" "$S" | ssh root@HOST sh set_keys.sh --stdin; unset K S
# Keeps BINANCE_LIVE_TRADING (default 0). Restarts binance-agent if it is installed.
set -eu
ENV=/etc/runcaihub/secrets/binance.env
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
# Hidden input, surrounding whitespace dropped (a stray space must not become a key).
ask() { printf '%s: ' "$1" >&2; stty -echo; IFS= read -r v; stty echo; printf '\n' >&2; printf '%s' "$v" | tr -d '[:space:]'; }
valid() { [ ${#1} -ge 32 ] && printf '%s' "$1" | grep -Eq '^[A-Za-z0-9]+$'; }
if [ "${1:-}" = "--stdin" ]; then
  IFS= read -r RK || true; IFS= read -r RS || true
  RK=$(printf '%s' "$RK" | tr -d '[:space:]'); RS=$(printf '%s' "$RS" | tr -d '[:space:]')
  valid "$RK" && valid "$RS" || { echo "key/secret missing or malformed; nothing written"; exit 1; }
  TK=$RK; TS=$RS
else
RK=$(ask "reader API key"); RS=$(ask "reader API secret")
valid "$RK" && valid "$RS" || { echo "reader key/secret missing or malformed; nothing written"; exit 1; }
TK=$(ask "executor API key (Enter = same as reader)"); TS=""
if [ -n "$TK" ]; then TS=$(ask "executor API secret"); else TK=$RK; TS=$RS; fi
valid "$TK" && valid "$TS" || { echo "executor key/secret missing or malformed; nothing written"; exit 1; }
fi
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
