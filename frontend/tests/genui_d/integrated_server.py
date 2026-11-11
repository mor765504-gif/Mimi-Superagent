"""Isolated real A repository/B validator/C HTTP. Native history is a fixed fixture."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from http.server import SimpleHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit, parse_qs
from source_manifest import source_hashes, final_html, backend_root, source_mapping

parser = argparse.ArgumentParser()
parser.add_argument('--root', type=Path, required=True)
parser.add_argument('--port', type=int, required=True)
args = parser.parse_args()
root = args.root.resolve()
backend = backend_root(root)
sys.path[:0] = [str(backend / 'core'), str(root / 'frontend')]
from assisthub_core.store import Store
from assisthub_core.chat_feedback import HermesMessageAuthorizer
from server.app import App, Request

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

blocks = load('d_blocks', backend / 'deploy/hermes/ui26_blocks.py')
feature = load('d_http', root / 'frontend/server/features/gu_renderer/feature.py')
class NativeHistory:
    def request(self, service, path):
        return {'session_id': 's', 'data': [{'id': name, 'session_id': 's', 'role': 'assistant'} for name in ('native','app-native')]}

identity = {'authenticated': True, 'principal': 'd-isolated', 'profile': 'private', 'allowed_sessions': ['s']}
state = {}

def reset():
    if state:
        state['store'].close()
        state['tmp'].cleanup()
    tmp = tempfile.TemporaryDirectory(prefix='genui-d-')
    store = Store(Path(tmp.name) / 'db', Path(tmp.name) / 'blobs')
    repo = blocks.CoreBlockRepository(store, blocks.NativeRenderer(root / 'frontend/web/shared/genui/validate.mjs'), HermesMessageAuthorizer(NativeHistory()))
    app = App(root=root / 'frontend', services={'gu_renderer': repo, 'genui_control_capabilities': {'absoluteChecklist': True}})
    app.set_auth_provider(lambda _: identity)
    feature.register(app)
    state.update(tmp=tmp, store=store, repo=repo, app=app, calls={'GET': 0, 'PUT': 0, 'turn': 0})
reset()

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(root), **kw)
    def reply(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.path == '/d/source':
            self.reply({'sha256': source_hashes(root), 'source_mapping': source_mapping(root),
                        'origins': {name: Path(module.__file__).resolve().relative_to(root).as_posix()
                                    for name, module in [('blocks', blocks), ('store', sys.modules[Store.__module__]),
                                                         ('app', sys.modules[App.__module__])]}, 'scope': 'fixture source only; refresh after selection repair'})
        elif self.path == '/d/final':
            body = final_html(root).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith('/web/'):
            self.path = '/frontend' + self.path
            super().do_GET()
        elif self.path.startswith('/api/'):
            self.api('GET')
        elif self.path == '/d/counts':
            self.reply(state['calls'])
        else:
            super().do_GET()
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
        if self.path == '/d/reset':
            reset()
            self.reply({'ok': True})
        elif self.path == '/d/event':
            state['repo'].observe(body, identity)
            self.reply({'ok': True})
        else:
            state['calls']['turn'] += 1
            self.reply({'error': 'external turn forbidden in isolated fixture'}, 409)
    def do_PUT(self):
        self.api('PUT')
    def api(self, method):
        try:
            path = urlsplit(self.path)
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}') if method == 'PUT' else None
            state['calls'][method] += 1
            status, data = state['app'].handle(Request(method, path.path, parse_qs(path.query), {}, body))
            self.reply(data, status)
        except Exception as error:
            self.reply({'error': str(error)}, getattr(error, 'status', 500))

HTTPServer(('127.0.0.1', args.port), Handler).serve_forever()
