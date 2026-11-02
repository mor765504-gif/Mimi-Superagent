"""Local-only visual harness: unchanged I0 shell + actual U05/Core adapter.

python3.11 tests/features/mimi_memory/serve_isolated.py --port 18350
All domain files are temporary; identity is a fixed TEST identity, not U07 proof.
"""
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import argparse
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent/'I0'
sys.path[:0] = [str(ROOT/'.local/backend/core'), str(ROOT/'.local/backend'), str(Path(__file__).parent)]
from assisthub_core.server import CoreServer
from test_adapter import AUTH, GRANT, feature, Host


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=18350)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir='/tmp', prefix='u05-browser-') as temp:
        data = Path(temp)
        core = CoreServer(data/'db', data/'blobs', data/'public', host_socket_path=data/'host',
            service_scopes={}, memory_bindings={GRANT['selector']:{k: GRANT[k] for k in ('owner_ref','scope','read','write')}})
        core.start()
        app = Host(feature.MemoryBackend.socket(str(data/'host'), [GRANT]))
        feature.register(app)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self): self.handle_request()
            def do_POST(self): self.handle_request()
            def log_message(self, pattern, *args): print(pattern % args, flush=True)
            def handle_request(self):
                from urllib.parse import urlsplit, parse_qs
                url = urlsplit(self.path)
                if url.path == '/api/context':
                    return self.send_json(200, {'auth':AUTH,'fixture':False,'test_identity':True})
                route = app.routes.get((self.command,url.path))
                if route:
                    content = self.rfile.read(int(self.headers.get('Content-Length',0)))
                    result = route(SimpleNamespace(auth=AUTH,query=parse_qs(url.query),
                        json=json.loads(content) if content else None,fixture=False))
                    status, value = result if isinstance(result,tuple) else (200,result)
                    return self.send_json(status,value)
                if url.path == '/':
                    content = (I0/'index.html').read_text().replace('/web/shell/main.js','/u05-tests/browser_harness.js')
                    return self.send_bytes(content.encode(),'text/html')
                if url.path.startswith('/u05-tests/'):
                    base, relative = Path(__file__).parent, url.path.removeprefix('/u05-tests/')
                elif url.path.startswith('/web/features/mimi_memory/'):
                    base, relative = ROOT/'web/features/mimi_memory', url.path.removeprefix('/web/features/mimi_memory/')
                elif url.path.startswith('/web/'):
                    base, relative = I0/'web', url.path.removeprefix('/web/')
                else:
                    return self.send_json(404,{'error':{'message':'Not found'}})
                path = (base/relative).resolve()
                if not path.is_relative_to(base.resolve()) or not path.is_file():
                    return self.send_json(404,{'error':{'message':'Not found'}})
                return self.send_bytes(path.read_bytes(),'text/css' if path.suffix=='.css' else 'text/javascript')
            def send_json(self,status,value): self.send_bytes(json.dumps(value).encode(),'application/json',status)
            def send_bytes(self,content,kind,status=200):
                self.send_response(status); self.send_header('Content-Type',kind+'; charset=utf-8')
                self.send_header('Content-Length',str(len(content))); self.end_headers(); self.wfile.write(content)

        try:
            with ThreadingHTTPServer(('127.0.0.1',args.port),Handler) as http:
                print(f'U05 isolated Core/socket/UI harness http://127.0.0.1:{args.port}',flush=True)
                http.serve_forever()
        finally: core.stop()


if __name__ == '__main__': main()
