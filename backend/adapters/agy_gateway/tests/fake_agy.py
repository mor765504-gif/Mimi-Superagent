"""Offline stand-in for `agy` 1.2.17 speaking its stream-json shapes (verified live):
stdin {"event": "user", "message": {"role": "user", "content": ...}}, stdout events with
"event" and a terminal {"event": "result", "result": {"status", "response", "error", "usage"}}.

Prompt markers select behaviour: QUOTA, AUTHFAIL, HANG, REGION (refused unless
HTTPS_PROXY is set); a prompt carrying the
client's `[tools]` / `[tool result` sections gets a tool_call / final envelope.
"""
import json
import os
import sys
import time

if sys.argv[1:] == ['--version']:
    print('agy ' + os.environ.get('FAKE_AGY_VERSION', '1.2.17'))
    raise SystemExit(0)

args = sys.argv[1:]
model = args[args.index('--model') + 1]
schema_path = args[args.index('--json-schema') + 1]
print(json.dumps({'event': 'init', 'init': {'model': model}}), flush=True)


def result(status='SUCCESS', response='', error=''):
    usage = {'input_tokens': 10, 'output_tokens': 5, 'cache_read_tokens': 3} if status == 'SUCCESS' else {}
    print(json.dumps({'event': 'result', 'result': {'status': status, 'response': response, 'error': error,
                                                    'usage': usage}}), flush=True)


turn = 0
for line in sys.stdin:
    message = json.loads(line)
    if message.get('event') != 'user':
        print('warning: ignoring unsupported stream input message event', file=sys.stderr, flush=True)
        continue
    prompt = message['message']['content']
    turn += 1
    print(json.dumps({'event': 'step_update', 'step_update': {'step_type': 'user_input'}}), flush=True)
    if 'AUTHFAIL' in prompt:
        print('AGY_ERROR: not signed in', file=sys.stderr, flush=True)
        raise SystemExit(3)
    if 'REGION' in prompt and not os.environ.get('HTTPS_PROXY'):
        result('ERROR', error='Your current account is not eligible for Gemini Code Assist for individuals '
                              'because it is not currently available in your location.')
        continue
    if 'QUOTA' in prompt:
        result('ERROR', error='RESOURCE_EXHAUSTED: quota')
        continue
    if 'HANG' in prompt:
        time.sleep(600)
    if '[tool result' in prompt:
        body = {'kind': 'final', 'tool_call': None, 'final': {'answer': 'from-tool:' + prompt.split('\n')[1]}}
    elif '[tools]' in prompt:
        body = {'kind': 'tool_call', 'tool_call': {'name': 'lookup', 'arguments_json': '{"query":"hi"}'},
                'final': None}
    else:
        body = {'turn': turn, 'pid': os.getpid(), 'model': model, 'argv': args, 'cwd': os.getcwd(),
                'env': sorted(os.environ), 'proxy': os.environ.get('HTTPS_PROXY'), 'auto_update': os.environ.get('AGY_CLI_DISABLE_AUTO_UPDATE'),
                'schema': json.load(open(schema_path)), 'prompt': prompt}
    result(response=json.dumps(body))
