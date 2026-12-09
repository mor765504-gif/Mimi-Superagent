"""ONLY the model HTTP leaf is synthetic; no Hermes/application code is replaced."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import threading

MARKUP='''```mimi-ui
<Card title="Native isolated generation"><Slider name="hours" label="Hours" min="1" max="8" value="2"/><Actions><Button turn="Use {hours} hours">Continue</Button></Actions><App height="90"><button onclick="this.textContent=Number(this.textContent)+1">0</button><script>window.ticks=0;const boot=Math.random().toString(36);setInterval(()=>parent.postMessage({ui26_native_app:boot,tick:++window.ticks},'*'),50)</script></App></Card>
```'''

class ModelLeaf:
    def __init__(self):
        self.calls=[];leaf=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                leaf.calls.append(body)
                assert self.path=='/v1/chat/completions',self.path
                assert not body.get('tools'),body.get('tools')
                assert body['model']=='gpt-4o-mini'
                if body.get('stream'):
                    self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
                    for delta,finish in [({'role':'assistant','content':MARKUP},None),({},'stop')]:
                        data=dict(id='isolated-model',object='chat.completion.chunk',created=0,model=body['model'],choices=[dict(index=0,delta=delta,finish_reason=finish)])
                        self.wfile.write(('data: '+json.dumps(data)+'\n\n').encode());self.wfile.flush()
                    self.wfile.write(b'data: [DONE]\n\n');return
                data=dict(id='isolated-model',object='chat.completion',created=0,model=body['model'],choices=[dict(index=0,message=dict(role='assistant',content=MARKUP),finish_reason='stop')],usage=dict(prompt_tokens=10,completion_tokens=10,total_tokens=20))
                raw=json.dumps(data).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url='http://127.0.0.1:'+str(self.server.server_port)+'/v1'
    def close(self):self.server.shutdown();self.server.server_close();self.thread.join(5)
