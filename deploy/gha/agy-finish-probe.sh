# Read-only for the real agent: tests a throwaway agent copy whose only tool is `finish`, to see
# whether agy then returns structured_output under --json-schema while other tools stay unavailable.
# The throwaway agent dir is removed on exit. Korea inbound only.
set -u
sec() { printf '\n===== %s =====\n' "$*"; }
U=assisthub-agy; H=/var/lib/assisthub-agy; A=$H/.local/bin/agy; P=http://127.0.0.1:18082
UID_AGY=$(id -u "$U"); AG=$H/.gemini/config/agents
T=$(mktemp -d /var/tmp/agy-finish.XXXXXX); chown "$U" "$T"
trap 'rm -rf "$T" "$AG/assisthub-probe-finish"' EXIT
install -d -m 0700 -o "$U" -g "$U" "$AG/assisthub-probe-finish"
sed -e 's/^name: assisthub-inference$/name: assisthub-probe-finish/' -e 's/^tools: \[\]$/tools: [finish]/' \
  "$AG/assisthub-inference/agent.md" > "$AG/assisthub-probe-finish/agent.md"
chown "$U:$U" "$AG/assisthub-probe-finish/agent.md"; chmod 0600 "$AG/assisthub-probe-finish/agent.md"
head -5 "$AG/assisthub-probe-finish/agent.md"
printf '%s' '{"type":"object","properties":{"ok":{"type":"boolean"}},"required":["ok"],"additionalProperties":false}' > "$T/schema.json"
chmod 0644 "$T/schema.json"
run() {
  sec "$1 | $2"
  printf '{"event":"user","message":{"role":"user","content":"%s"}}\n' "$2" | runuser -u "$U" -- env -i HOME="$H" \
    PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" XDG_RUNTIME_DIR=/run/user/"$UID_AGY" \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus AGY_CLI_DISABLE_AUTO_UPDATE=true \
    HTTPS_PROXY=$P https_proxy=$P HTTP_PROXY=$P http_proxy=$P ALL_PROXY=$P all_proxy=$P NO_PROXY=localhost,127.0.0.1,::1 \
    sh -c "cd '$T' && timeout 150 '$A' --agent $1 --model gemini-3.8-flash-medium --input-format stream-json --output-format stream-json --json-schema '$T/schema.json'" 2>&1 \
    | python3 -c '
import json, sys
for line in sys.stdin:
    try: e = json.loads(line)
    except ValueError: print("raw:", line.rstrip()[:200]); continue
    if e.get("event") == "step_update":
        s = e["step_update"]
        if s.get("state") == "DONE" or s.get("tool_name"): print("step:", s.get("step_type"), s.get("tool_name") or "")
    elif e.get("event") == "result":
        r = e["result"]; print("result:", r.get("status"), "structured:", r.get("structured_output"), "| response:", repr(r.get("response"))[:120], "| usage:", r.get("usage"))'
}
run assisthub-probe-finish 'Return the JSON object {\"ok\": true}.'
run assisthub-probe-finish 'Use your list_dir tool on the current directory, then answer ok=true.'
exit 0
