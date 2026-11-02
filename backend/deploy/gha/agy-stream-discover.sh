# Read-only discovery of agy 1.2.17's stream-json stdin format (assisthub#219 gateway input_line).
# Tries candidate input lines, each with one fixed test prompt, as assisthub-agy, in a throwaway dir.
# Installs and restarts nothing; prints only agy's events (no tokens or credentials).
set -u
sec() { printf '\n===== %s =====\n' "$*"; }
U=assisthub-agy; H=/var/lib/assisthub-agy; A=$H/.local/bin/agy
# Only through the Korea inbound: direct requests got the account judged ineligible.
P=http://127.0.0.1:18082
UID_AGY=$(id -u "$U")
as_agy() {
  runuser -u "$U" -- env -i HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
    XDG_RUNTIME_DIR=/run/user/"$UID_AGY" DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/"$UID_AGY"/bus \
    AGY_CLI_DISABLE_AUTO_UPDATE=true HTTPS_PROXY=$P https_proxy=$P HTTP_PROXY=$P http_proxy=$P ALL_PROXY=$P all_proxy=$P \
    NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1 "$@"
}

T=$(mktemp -d /var/tmp/agy-disc.XXXXXX); trap 'rm -rf "$T"' EXIT
chown "$U" "$T"
try() {
  sec "candidate: $1"
  printf '%s\n' "$1" > "$T/in.jsonl"; chmod 0644 "$T/in.jsonl"
  as_agy sh -c "cd '$T' && timeout 90 '$A' --model gemini-3.8-flash-medium --input-format stream-json --output-format stream-json < '$T/in.jsonl'" 2>&1 \
    | grep -v '"event":"init"' | cut -c1-400 | head -8
}
P='Reply with exactly: ok'
# Learned so far: event must be "user" and carry a "message" field.
try '{"event":"user","message":"'"$P"'"}'
try '{"event":"user","message":{"role":"user","content":"'"$P"'"}}'
try '{"event":"user","message":{"content":[{"type":"text","text":"'"$P"'"}]}}'
try '{"event":"user","message":{"text":"'"$P"'"}}'
exit 0
