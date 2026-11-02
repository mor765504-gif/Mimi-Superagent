# Installs only the agent file (tools: [finish]) for assisthub-agy (deploy/agy/README.md, Install) and
# checks that `--agent assisthub-inference` really starts agy with no tools. The proxy variables
# match the gateway's (all six): with HTTPS_PROXY alone agy's eligibility check left directly.
# Writes: ~assisthub-agy/{empty,schemas}/ and .gemini/config/agents/assisthub-inference/agent.md.
# Enables, starts and restarts nothing. Fixed test prompts via the Korea inbound; the last asks for a
# harmless tool (list_dir in an empty directory) to show whether the agent can still run tools.
set -u
sec() { printf '\n===== %s =====\n' "$*"; }
U=assisthub-agy; H=/var/lib/assisthub-agy; A=$H/.local/bin/agy; P=http://127.0.0.1:18082
UID_AGY=$(id -u "$U")
T=$(mktemp -d /var/tmp/agy-agent.XXXXXX); trap 'rm -rf "$T"' EXIT
tar -xzf "$SRC_TGZ" --no-same-owner -C "$T" deploy/agy/agent.md

sec install
install -d -m 0700 -o "$U" -g "$U" "$H/empty" "$H/schemas" "$H/.gemini/config/agents/assisthub-inference"
install -m 0600 -o "$U" -g "$U" "$T/deploy/agy/agent.md" "$H/.gemini/config/agents/assisthub-inference/agent.md"
ls -l "$H/.gemini/config/agents/assisthub-inference/"

as_agy() {
  runuser -u "$U" -- env -i HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
    XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
    AGY_CLI_DISABLE_AUTO_UPDATE=true HTTPS_PROXY="$P" https_proxy="$P" HTTP_PROXY="$P" http_proxy="$P" \
    ALL_PROXY="$P" all_proxy="$P" NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 "$@"
}

sec "agy agents"
as_agy sh -c "cd '$H/empty' && timeout 60 '$A' agents" < /dev/null 2>&1 | head -20

TOOL_PROMPT='Use your list_dir tool on the current directory, then reply with the number of entries.'
for case in "gemini-3.8-flash-medium|Reply with exactly: ok" "gemini-3.8-flash-high|Reply with exactly: ok" \
            "gemini-3.8-flash-medium|$TOOL_PROMPT"; do
  model=${case%%|*}; prompt=${case#*|}
  sec "--agent assisthub-inference, $model: $prompt"
  printf '{"event":"user","message":{"role":"user","content":"%s"}}\n' "$prompt" \
    | as_agy sh -c "cd '$H/empty' && timeout 120 '$A' --agent assisthub-inference --model $model --input-format stream-json --output-format stream-json" 2>&1 \
    | python3 -c '
import json, sys
for line in sys.stdin:
    try: e = json.loads(line)
    except ValueError: print("raw:", line.rstrip()[:300]); continue
    if e.get("event") == "init":
        i = e.get("init", {}); print("init model:", i.get("model"), "| agent:", i.get("agent"), "| tools:", i.get("tools"))
    elif e.get("event") == "result":
        r = e["result"]; print("result:", r.get("status"), repr(r.get("response"))[:80], r.get("error") or "", r.get("usage"))
    elif e.get("event") == "step_update":
        s = e["step_update"]; print("step:", s.get("step_type"), s.get("tool_name") or "")'
done
exit 0
