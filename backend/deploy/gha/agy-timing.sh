# Read-only timing check for the public-research switch: as the MCP user, through the agy gateway,
# runs the same required-lookup task with medium/high and 30 s/120 s per-call budgets.
# Uses the newest unused *-p34-agy release; changes no env, pointer or service.
set -u
LEAN=/opt/assisthub-lean; PY=$LEAN/p34-venv/bin/python; HUSER=hermes
NEW=$(ls -d "$(dirname "$(readlink -f $LEAN/p34-code)")"/*-p34-agy | sort | tail -1); echo "release: $NEW"
runuser -u "$HUSER" -- env -C "$NEW" PYTHONPATH="$NEW/core:$NEW" PYTHONDONTWRITEBYTECODE=1 timeout 900 "$PY" - <<'PY'
import asyncio, json, time
from adapters.intelligence import Budget, ExecutionContext, ReadTool, ReadToolRegistry, execute
from adapters.intelligence.agy_client import AgyClient, AgyClientConfig
from adapters.intelligence.tests.test_contracts import ARGS, req
from adapters.intelligence.tests.test_runner import MemorySink
tools = ReadToolRegistry([ReadTool('lookup', 'lookup', ARGS, lambda a, c: {'found': 'The capital of France is Paris.'})])
async def one(model, timeout):
    sink, t = MemorySink(), time.monotonic()
    result = await execute(req(budget=Budget(model_calls=4, local_calls=2, timeout_seconds=timeout), tool_choice='required',
                               input_payload={'text': 'Use lookup with query "France", then put the capital in answer.'}),
                           ExecutionContext('owner', 'profile', 'scope', frozenset({'lookup'})), tools, sink,
                           client=AgyClient(AgyClientConfig(model, '/run/assisthub-agy/agy.sock')))
    print(f'{model} budget {timeout}s: {time.monotonic() - t:.1f}s', result.status, result.errors, json.dumps(result.payload),
          [(r['raw_usage'].get('outcome'), r['input_tokens'], r['output_tokens']) for r in sink.records])
async def main():
    for model in ('gemini-3.8-flash-medium', 'gemini-3.8-flash-high'):
        for timeout in (30, 120):
            await one(model, timeout)
asyncio.run(main())
PY
