# Read-only: Hermes gateway health after a restart. Shows each Traceback with context, whether the
# same tracebacks occurred before the restart, MCP child processes, and Lark connections.
set -u
GW=hermes-gateway-7944f2ae
systemctl show "$GW" -p ActiveState -p ActiveEnterTimestamp -p NRestarts
echo "--- tracebacks since restart"
since=$(systemctl show "$GW" -p ActiveEnterTimestamp --value)
journalctl -u "$GW" --since "$since" --no-pager -o cat | grep -n -A14 'Traceback' | cut -c1-300 | head -90
echo "--- traceback count: since restart $(journalctl -u "$GW" --since "$since" --no-pager -o cat | grep -c Traceback), previous 24h before restart $(journalctl -u "$GW" --since "-24h" --until "$since" --no-pager -o cat | grep -c Traceback)"
echo "--- last 25 lines"
journalctl -u "$GW" -n 25 --no-pager -o cat | cut -c1-250
echo "--- processes"
ps -o pid,user,etime,args -u hermes | grep -E 'p34_host|mcp|launcher' | grep -v grep | cut -c1-220
