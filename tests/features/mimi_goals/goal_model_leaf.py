"""Explicit model HTTP fixture only; real U01, native AIAgent/DB and Core run."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

MARKUP = '''```mimi-ui
<Card title="Synthetic goal discussion"><Slider name="hours" label="Hours" min="1" max="8" value="2"/><Actions><Button turn="Use {hours} hours">Continue</Button></Actions></Card>
```'''
PLAIN = ('Hours: 2 (choose a value from 1 to 8). Steps remain incomplete. '
         'Suggested reply: Use 2 hours. Copy text: Goal discussion only. '
         'Open the panel for interactive controls; no action has been performed.')


class GoalModelLeaf:
    def __init__(self):
        self.calls = 0
        leaf = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                assert self.path == '/v1/chat/completions'
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                assert not body.get('tools')
                leaf.calls += 1
                system = '\n'.join(str(m.get('content', '')) for m in body['messages'] if m['role'] == 'system')
                text = PLAIN if '"supports_ui":false' in system else MARKUP
                if body.get('stream'):
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream')
                    self.end_headers()
                    for delta, finish in [({'role': 'assistant', 'content': text}, None), ({}, 'stop')]:
                        data = dict(id='synthetic-goal-model', object='chat.completion.chunk', created=0,
                                    model=body['model'], choices=[dict(index=0, delta=delta, finish_reason=finish)])
                        self.wfile.write(('data: ' + json.dumps(data) + '\n\n').encode())
                        self.wfile.flush()
                    self.wfile.write(b'data: [DONE]\n\n')
                else:
                    data = dict(id='synthetic-goal-model', object='chat.completion', created=0,
                                model=body['model'], choices=[dict(index=0, message=dict(role='assistant', content=text), finish_reason='stop')],
                                usage=dict(prompt_tokens=10, completion_tokens=10, total_tokens=20))
                    raw = json.dumps(data).encode()
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = 'http://127.0.0.1:' + str(self.server.server_port) + '/v1'

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
