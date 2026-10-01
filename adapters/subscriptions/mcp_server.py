"""Subscription-only MCP facade; delegates to the existing Core socket transport."""
import json
import sys
from assisthub_core.tools import EXPOSED_TOOLS
from assisthub_core.tools import mcp_server as core
from assisthub_core.subscriptions.tools import NAMES as ALL_NAMES, TOOL_SPECS as ALL_SPECS

# Same reviewed surface as the Core MCP server: suspended write tools are neither listed nor callable.
NAMES = tuple(name for name in ALL_NAMES if name in EXPOSED_TOOLS)
TOOL_SPECS = [spec for spec in ALL_SPECS if spec['name'] in EXPOSED_TOOLS]


def handle_message(msg, dispatcher):
    method = msg.get('method')
    if method == 'tools/list':
        return core._result(msg.get('id'), {'tools': TOOL_SPECS})
    if method == 'tools/call' and (msg.get('params') or {}).get('name') not in NAMES:
        return core._error(msg.get('id'), -32602, 'unknown subscription tool')
    response = core.handle_message(msg, dispatcher)
    if method == 'initialize':
        response['result']['serverInfo']['name'] = 'assisthub-subscriptions'
    if method == 'tools/call' and response and 'result' in response and not response['result'].get('isError'):
        payload = json.loads(response['result']['content'][0]['text'])
        response['result']['isError'] = payload.get('status') == 'unavailable'
    return response


def main():
    dispatcher = core.build_dispatcher()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            response = core._error(None, -32700, 'parse error')
        else:
            response = handle_message(msg, dispatcher)
        if response is not None:
            print(json.dumps(response), flush=True)


if __name__ == '__main__':
    main()
