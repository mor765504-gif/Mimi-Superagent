# PR B: switch the public-research MCP (Hermes research_public) from codex/gpt-6-luna to agy
# (Google AI Pro, gemini-3.8-flash-medium) with the existing DeepSeek fallback.
# Order: backup -> new p34 release (intelligence/gateway plus notification dependencies) -> intelligence tests as the
# MCP user -> live agy call as the MCP user with the new env -> switch env + p34-code -> restart the
# Hermes gateway (group membership is read at process start). Nothing is switched before the live call
# passes; a failed restart restores env, pointer and gateway. Rollback later: agy-switch-rollback.sh.
set -eu -o pipefail
sec() { printf '\n===== %s =====\n' "$*"; }
LEAN=/opt/assisthub-lean; ENV=/etc/assisthub-mcp/luna.env; PY=$LEAN/p34-venv/bin/python
GW=hermes-gateway-7944f2ae; TS=$(date +%Y%m%d-%H%M%S)
OLD=$(readlink -f "$LEAN/p34-code"); NEW=$(dirname "$OLD")/$SRC_REV-p34-agy
HUSER=$(systemctl show -p User --value "$GW"); HUSER=${HUSER:-root}
BK=/root/runcaihub-backups/agy-public-research-$TS
echo "gateway user: $HUSER | p34-code: $OLD -> $NEW"

sec backup
install -d -m 0700 "$BK"; cp -p "$ENV" "$BK/luna.env"; echo "$OLD" > "$BK/p34-code.target"
echo "$BK"; grep -E '^LUNA_(PROVIDER|MODEL|REASONING_EFFORT|FALLBACK_MODEL)=' "$ENV"

sec release
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
tar -xzf "$SRC_TGZ" --no-same-owner -C "$T" adapters/intelligence adapters/agy_gateway \
  adapters/notify adapters/lark_status deploy/hermes/wecom_cards.py
for d in "$(dirname "$OLD")"/*-p34-agy; do   # unused releases from earlier aborted runs
  [ -d "$d" ] && [ "$d" != "$OLD" ] && [ "$d" != "$NEW" ] && { echo "remove unused $d"; rm -rf "$d"; }
done
rm -rf "$NEW.tmp"; cp -a "$OLD" "$NEW.tmp"
diff -rq "$OLD/adapters/intelligence" "$T/adapters/intelligence" | sed 's|'"$T"'|NEW|' | grep -v __pycache__ || true
echo "(differences above are the deployed intelligence change)"
rm -rf "$NEW.tmp/adapters/intelligence" "$NEW.tmp/adapters/agy_gateway"
cp -a "$T/adapters/intelligence" "$T/adapters/agy_gateway" "$NEW.tmp/adapters/"   # agy_gateway: test_agy fixtures
cp -a "$T/adapters/notify" "$T/adapters/lark_status" "$NEW.tmp/adapters/"
install -d -m 0755 "$NEW.tmp/deploy/hermes"
install -m 0644 "$T/deploy/hermes/wecom_cards.py" "$NEW.tmp/deploy/hermes/"
chown -R --reference="$OLD" "$NEW.tmp"; chmod -R a+rX,go-w "$NEW.tmp/adapters/intelligence" "$NEW.tmp/adapters/agy_gateway" "$NEW.tmp/adapters/notify" "$NEW.tmp/adapters/lark_status" "$NEW.tmp/deploy/hermes/wecom_cards.py"
rm -rf "$NEW"; mv -T "$NEW.tmp" "$NEW"

sec "intelligence tests as $HUSER (production interpreter)"
runuser -u "$HUSER" -- env -C "$NEW" PYTHONPATH="$NEW/core:$NEW" PYTHONDONTWRITEBYTECODE=1 "$PY" -c '
import sys, unittest
r = unittest.TextTestRunner(stream=open("/dev/null", "w"), verbosity=0).run(unittest.TestLoader().discover("adapters/intelligence/tests"))
print("ran", r.testsRun, "failures", len(r.failures), "errors", len(r.errors))
for case, trace in r.failures + r.errors:
    print("FAILED:", case.id()); print(trace[-1500:])
sys.exit(0 if r.wasSuccessful() else 1)'

sec "new env (validated with the new code)"
umask 077
"$PY" - "$ENV" "$NEW" > "$T/luna.env" <<'PY'
import sys
sys.path[:0] = [sys.argv[2] + '/core', sys.argv[2]]
from adapters.intelligence.stdio_env import _parse, _read, selected_luna_env
old = _parse(_read(sys.argv[1]))
# medium, not high: high exceeds the 30 s per-call budget and its thinking overruns the output cap
# (deploy/gha/agy-timing.sh, 2026-10-06).
new = {'LUNA_PROVIDER': 'agy', 'LUNA_MODEL': 'gemini-3.8-flash-medium', 'LUNA_REASONING_EFFORT': 'medium',
       'AGY_SOCKET': '/run/assisthub-agy/agy.sock'}
for key in ('LUNA_FALLBACK_MODEL', 'LUNA_FALLBACK_REASONING_EFFORT', 'OPENROUTER_API_KEY', 'OPENROUTER_BASE_URL',
            'LUNA_PROVIDER_ORDER', 'LUNA_REQUIRE_PARAMETERS'):
    if old.get(key):
        new[key] = old[key]
if not new.get('LUNA_FALLBACK_MODEL') or not new.get('OPENROUTER_API_KEY'):
    sys.exit('ABORT: no DS fallback in the current env')
selected_luna_env(new, strict=True)
print(''.join(k + "='" + v + "'\n" for k, v in new.items()), end='')
PY
chmod --reference="$ENV" "$T/luna.env"; chown --reference="$ENV" "$T/luna.env"
sed -E 's/^(OPENROUTER_API_KEY)=.*/\1=<kept>/' "$T/luna.env"

sec "clients group"
usermod -aG assisthub-agy-clients "$HUSER"; id "$HUSER"

sec "live call as $HUSER through the gateway (fixed prompt, required lookup tool)"
C=$(mktemp -d /var/tmp/agy-switch.XXXXXX); chown "$HUSER" "$C"; trap 'rm -rf "$T" "$C"' EXIT
install -m 0600 -o "$HUSER" "$T/luna.env" "$C/check.env"
runuser -u "$HUSER" -- env -C "$NEW" PYTHONPATH="$NEW/core:$NEW" PYTHONDONTWRITEBYTECODE=1 "$PY" - "$C/check.env" <<'PY'
import asyncio, json, sys
from adapters.intelligence import Budget, ExecutionContext, ReadTool, ReadToolRegistry, Status, execute
from adapters.intelligence.client import client_from_env
from adapters.intelligence.stdio_env import load_luna_env
from adapters.intelligence.tests.test_contracts import ARGS, req
from adapters.intelligence.tests.test_runner import MemorySink
env = load_luna_env(sys.argv[1])
tools = ReadToolRegistry([ReadTool('lookup', 'lookup', ARGS, lambda a, c: {'found': 'The capital of France is Paris.'})])
sink = MemorySink()
result = asyncio.run(execute(req(budget=Budget(model_calls=4, local_calls=2), tool_choice='required',
                                 input_payload={'text': 'Use lookup with query "France", then put the capital in answer.'}),
                             ExecutionContext('owner', 'profile', 'scope', frozenset({'lookup'})), tools, sink,
                             client=client_from_env(env)))
print('status:', result.status, '| errors:', result.errors, '| payload:', json.dumps(result.payload))
for r in sink.records:
    print('  attempt:', r['provider'], r['billing_mode'], r['raw_usage'].get('gateway'), r['raw_usage'].get('outcome'),
          'in', r['input_tokens'], 'out', r['output_tokens'])
ok = (result.status == Status.COMPLETED and 'paris' in json.dumps(result.payload).lower()
      and sink.records and all(r['raw_usage'].get('gateway') == 'agy' for r in sink.records))
sys.exit(0 if ok else 1)
PY

sec switch
restore() { echo "ROLLBACK"; cp -p "$BK/luna.env" "$ENV"; ln -sfn "$OLD" "$LEAN/p34-code.new" && mv -T "$LEAN/p34-code.new" "$LEAN/p34-code"
            systemctl restart "$GW"; sleep 5; systemctl is-active "$GW"; exit 1; }
install -m 0600 "$T/luna.env" "$ENV.new"; chmod --reference="$BK/luna.env" "$ENV.new"; chown --reference="$BK/luna.env" "$ENV.new"
mv -f "$ENV.new" "$ENV"
ln -sfn "$NEW" "$LEAN/p34-code.new" && mv -T "$LEAN/p34-code.new" "$LEAN/p34-code"
echo "p34-code -> $(readlink -f "$LEAN/p34-code")"
systemctl restart "$GW" || restore
for i in $(seq 1 30); do systemctl is-active --quiet "$GW" && break; sleep 1; done
systemctl is-active "$GW" || restore
sleep 15
journalctl -u "$GW" --since "-60s" --no-pager -o cat | grep -E 'Traceback|Error' | head -5 || true

sec "resident MCP processes"
for pid in $(pgrep -f 'adapters.p34_host.launcher' || true); do
  printf '%s %s groups:%s\n' "$pid" "$(tr '\0' ' ' < /proc/$pid/cmdline | grep -o -- '--server [a-z-]*')" \
    "$(awk '/^Groups/{$1=""; print}' /proc/$pid/status)"
done
echo "clients gid: $(getent group assisthub-agy-clients | cut -d: -f3)"
echo "backup: $BK"
