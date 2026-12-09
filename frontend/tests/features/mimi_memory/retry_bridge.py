"""JSON-line test transport to the actual U05 routes and real isolated Core."""
import json
import sys
from test_adapter import AdapterTests, GRANT

case = AdapterTests()
case.setUp()
original = case.client.memory
lost = set()
mode = 'core'

def memory(operation, args, *, selector):
    value = original(operation, args, selector=selector)
    if mode == 'core' and operation in ('upsert_context', 'withdraw_context') and args['request_key'] not in lost:
        lost.add(args['request_key'])
        raise TimeoutError('committed Core response lost')
    return value

case.client.memory = memory
try:
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if request.get('inspect'):
                value = dict(snapshot=case.call('snapshot'), events=case.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0])
            elif 'mode' in request:
                mode = request['mode']
                value = {'mode': mode}
            else:
                path = request['path'].split('/')[-1]
                value = case.call('snapshot' if path.startswith('snapshot?') else path, request.get('body'))
            print(json.dumps({'value': value}), flush=True)
        except Exception as exc:
            print(json.dumps({'error': str(exc)}), flush=True)
finally:
    case.doCleanups()
