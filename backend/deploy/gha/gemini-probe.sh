# Read-only probe of the Gemini API key in /etc/runcaihub/secrets/gemini.env.
# Lists gemini-3.8 models, then sends one fixed test prompt, both direct (HK) and via the
# Korea inbound 127.0.0.1:18082. Prints HTTP status and Google's error text only; the key is
# passed in a 0600 header file and never printed or placed in argv.
set -u
sec() { printf '\n===== %s =====\n' "$*"; }
E=/etc/runcaihub/secrets/gemini.env
API=https://generativelanguage.googleapis.com/v1beta
ls -l "$E" || exit 1
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
( umask 077; printf 'x-goog-api-key: %s\n' "$(sed -n 's/^GEMINI_API_KEY=//p' "$E" | head -1)" > "$T/h" )
grep -q '^x-goog-api-key: .' "$T/h" || { echo "ABORT: GEMINI_API_KEY empty"; exit 1; }
echo "key prefix: $(sed -n 's/^x-goog-api-key: \(....\).*/\1/p' "$T/h")…"

summarize() { python3 -c '
import json, sys
raw = sys.stdin.read()
try: d = json.loads(raw)
except Exception: print("non-JSON:", raw[:300]); sys.exit()
if "error" in d: print("error:", json.dumps(d["error"], ensure_ascii=False)[:600])
elif "models" in d: print("models:", [m["name"] for m in d["models"] if "3.8" in m["name"] or "flash" in m["name"]][:20])
elif "candidates" in d:
    c = d["candidates"][0]; print("reply:", json.dumps(c.get("content"), ensure_ascii=False)[:200], "| usage:", d.get("usageMetadata"))
else: print(raw[:300])'; }

for route in direct kr; do
  X=(); [ "$route" = kr ] && X=(-x http://127.0.0.1:18082)
  sec "$route: list models"
  curl -sS --max-time 30 "${X[@]}" -H @"$T/h" -o "$T/o" -w 'HTTP %{http_code}\n' "$API/models?pageSize=200"
  summarize < "$T/o"
  sec "$route: generateContent gemini-3.8-flash"
  curl -sS --max-time 60 "${X[@]}" -H @"$T/h" -H 'Content-Type: application/json' -o "$T/o" -w 'HTTP %{http_code}\n' \
    -d '{"contents":[{"parts":[{"text":"Reply with exactly: ok"}]}]}' "$API/models/gemini-3.8-flash:generateContent"
  summarize < "$T/o"
done
exit 0
