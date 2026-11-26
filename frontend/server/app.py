#!/usr/bin/env python3
"""UI26 loopback native UI host and explicit per-feature registration."""
import argparse
from dataclasses import dataclass, field
import importlib.util
import json
import mimetypes
from pathlib import Path
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

# Feature modules importing Response must see this executable's exact class.
if __name__ == '__main__':
    sys.modules['server.app'] = sys.modules[__name__]

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from server.auth.context import anonymous, normalize
from server.shared.transport import ApiError, Transport


@dataclass
class Request:
    method: str
    path: str
    query: dict
    headers: dict
    json: object = None
    auth: dict = field(default_factory=anonymous)
    fixture: bool = False
    params: dict = field(default_factory=dict)
    body: bytes = b''


@dataclass
class Response:
    body: object
    content_type: str = 'application/octet-stream'
    status: int = 200
    headers: dict = field(default_factory=dict)


class App:
    def __init__(self, root=ROOT, fixture=False, services=None, transport=None):
        self.root = Path(root).resolve()
        self.fixture = bool(fixture)
        self.services = dict(services or {})
        self.transport = transport or Transport()
        self.routes = []
        self.features = []
        self.auth_provider = None
        self.max_body_bytes = 32 * 1024 * 1024

    def route(self, method, path):
        method = method.upper()
        if not path.startswith('/api/features/'):
            raise ValueError('Feature routes must use /api/features/')
        def register(handler):
            if any(m == method and p == path for m, p, _, _ in self.routes):
                raise ValueError('Duplicate route: ' + method + ' ' + path)
            parts = re.split(r'(<[A-Za-z_]\w*>|\{[A-Za-z_]\w*\})', path)
            pattern = ''.join('(?P<' + part[1:-1] + '>[^/]+)' if part.startswith(('<', '{')) else re.escape(part) for part in parts)
            self.routes.append((method, path, re.compile('^' + pattern + '$'), handler))
            return handler
        return register

    def set_auth_provider(self, provider):
        if self.auth_provider is not None:
            raise ValueError('Auth provider already registered')
        self.auth_provider = provider

    def register_features(self):
        index = json.loads((self.root / 'docs/worklines/index.json').read_text())
        for line in index['lines']:
            name = line['feature_id']
            path = self.root / 'server/features' / name / 'feature.py'
            if not path.is_file():
                continue
            module_name = 'server.features.' + name + '.feature'
            module = sys.modules.get(module_name)
            # Composition may already have imported the concrete adapter class.
            # Re-executing its module here breaks isinstance and class identity.
            if module is None or Path(module.__file__).resolve() != path.resolve():
                spec = importlib.util.spec_from_file_location(module_name, path)
                module = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = module
                spec.loader.exec_module(module)
            module.register(self)
            self.features.append(name)

        if 'mimi_profiles' in self.services:
            from server.features.mimi_profiles.feature import register
            register(self)
            self.features.append('mimi_profiles')

        if 'plugin_gateway' in self.services:
            from server.features.plugins.feature import register as register_plugins
            register_plugins(self)
            self.features.append('plugins')

        if 'personal_migration' in self.services or 'plugin_gateway' in self.services:
            from server.features.personal_migration.feature import register as register_personal_migration
            register_personal_migration(self)
            self.features.append('personal_migration')

    def handle(self, request):
        request.fixture = self.fixture
        request.auth = normalize(self.auth_provider(request) if self.auth_provider else None)
        if request.path == '/api/local-login' and request.method == 'POST' and 'local_login' in self.services:
            origin = request.headers.get('Origin')
            host = request.headers.get('Host')
            if origin != 'http://' + (host or ''):
                raise ApiError(403, 'INVALID_ORIGIN', 'Same-origin login required')
            if not isinstance(request.json, dict) or set(request.json) != {'password'} or not self.services['local_login'](request.json['password']):
                raise ApiError(401, 'LOGIN_FAILED', 'Incorrect local password')
            from urllib.parse import quote
            password = request.json['password']
            if quote(password, safe='') != password:
                raise ApiError(400, 'LOGIN_PASSWORD_INVALID', 'Password must use URL-safe characters')
            return 200, Response(b'{"ok":true}', 'application/json', 200,
                {'Set-Cookie': 'ui26_session=' + password + '; Path=/; HttpOnly; SameSite=Strict'})
        if request.path == '/api/context' and request.method == 'GET':
            return 200, {'auth': request.auth, 'fixture': self.fixture, 'features': self.features,
                         'genui_flags': {key: self.services.get('genui_flags', {}).get(key) is True
                             for key in ('incremental_rendering', 'local_streaming_interaction', 'motion')}}
        if request.path == '/api/health' and request.method == 'GET':
            return 200, {'host': 'ready', 'fixture': self.fixture, 'features': self.features,
                         'backends': 'not_probed'}
        matching = [(m, regex, handler) for m, _, regex, handler in self.routes if regex.fullmatch(request.path)]
        if matching:
            if request.method not in [m for m, _, _ in matching]:
                raise ApiError(405, 'METHOD_NOT_ALLOWED', 'Method is not registered')
            if not self.fixture and not request.auth['authenticated']:
                raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is not connected')
            for method, regex, handler in matching:
                if method == request.method:
                    request.params = {k: unquote(v) for k, v in regex.fullmatch(request.path).groupdict().items()}
                    result = handler(request)
                    return result if isinstance(result, tuple) else (200, result)
        if request.path.startswith('/api/features/'):
            raise ApiError(503, 'FEATURE_UNAVAILABLE', 'Feature route is not mounted')
        raise ApiError(404, 'NOT_FOUND', 'API route not found')


def create_server(app, port=18260):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'UI26/1'
        def send_bytes(self, status, body, content_type):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'same-origin')
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        def feature_response(self, response):
            if isinstance(response.body, bytes):
                data = response.body
                self.send_response(response.status)
                self.send_header('Content-Type', response.content_type)
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                for key, value in response.headers.items():
                    if key.lower() not in ('content-length', 'transfer-encoding', 'connection', 'content-type'):
                        self.send_header(key, value)
                self.end_headers()
                if self.command != 'HEAD':
                    self.wfile.write(data)
                return
            # Generic unbuffered byte stream, e.g. U01-owned SSE frames. Domain
            # event names/terminal handling are not interpreted by this host.
            self.send_response(response.status)
            self.send_header('Content-Type', response.content_type)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Accel-Buffering', 'no')
            self.send_header('Connection', 'close')
            for key, value in response.headers.items():
                if key.lower() not in ('content-length', 'transfer-encoding', 'connection', 'content-type'):
                    self.send_header(key, value)
            self.end_headers()
            self.close_connection = True
            try:
                if self.command != 'HEAD':
                    for chunk in response.body:
                        self.wfile.write(chunk)
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as error:
                print('Feature stream failed: ' + type(error).__name__, file=sys.stderr)
            finally:
                close = getattr(response.body, 'close', None)
                if close:
                    close()

        def json_response(self, status, body):
            self.send_bytes(status, json.dumps(body, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

        def serve(self):
            try:
                # Loopback host binding plus same-origin writes: no identity from request headers.
                if self.headers.get('Host') not in ('127.0.0.1:' + str(self.server.server_port), 'localhost:' + str(self.server.server_port)):
                    raise ApiError(403, 'INVALID_HOST', 'Use the loopback application origin')
                origin = self.headers.get('Origin')
                if origin and origin not in ('http://127.0.0.1:' + str(self.server.server_port), 'http://localhost:' + str(self.server.server_port)):
                    raise ApiError(403, 'INVALID_ORIGIN', 'Cross-origin requests are not supported')
                parsed = urlsplit(self.path)
                if parsed.path.startswith('/api/'):
                    length_header = self.headers.get('Content-Length', '0')
                    try:
                        length = int(length_header)
                    except ValueError:
                        raise ApiError(400, 'INVALID_BODY', 'Invalid content length')
                    if self.headers.get('Transfer-Encoding'):
                        raise ApiError(400, 'INVALID_BODY', 'Explicit content length is required')
                    if length < 0 or length > app.max_body_bytes:
                        raise ApiError(413, 'BODY_TOO_LARGE', 'Request body exceeds limit')
                    raw = self.rfile.read(length)
                    try:
                        is_json = 'application/json' in self.headers.get('Content-Type', '').lower()
                        body = json.loads(raw) if raw and (is_json or not self.headers.get('Content-Type')) else None
                    except (ValueError, UnicodeDecodeError):
                        raise ApiError(400, 'INVALID_JSON', 'Request body is not valid JSON')
                    request = Request(self.command, parsed.path, parse_qs(parsed.query), self.headers, body, body=raw)
                    status, result = app.handle(request)
                    if isinstance(result, Response):
                        self.feature_response(result)
                    else:
                        self.json_response(status, result)
                    return
                if self.command not in ('GET', 'HEAD'):
                    raise ApiError(405, 'METHOD_NOT_ALLOWED', 'Static files are read only')
                if parsed.path == '/login' and 'local_login' in app.services:
                    self.send_bytes(200, '''<!doctype html><html><head><meta charset="utf-8"><title>Mimi login</title></head><body><main><h1>Mimi</h1><form id="login"><label>本地密码 / Local password <input type="password" id="password" autocomplete="current-password" required></label><button>登录 / Sign in</button><p id="status" role="alert"></p></form></main><script>document.querySelector('#login').addEventListener('submit',async e=>{e.preventDefault();const r=await fetch('/api/local-login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:document.querySelector('#password').value})});if(r.ok)location.href='/';else document.querySelector('#status').textContent='登录失败 / Sign in failed';});</script></body></html>'''.encode('utf-8'), 'text/html; charset=utf-8')
                    return
                decoded = unquote(parsed.path)
                relative = 'index.html' if decoded == '/' else decoded.lstrip('/')
                if relative != 'index.html' and not relative.startswith('web/'):
                    raise ApiError(404, 'NOT_FOUND', 'Static asset not found')
                path = (app.root / relative).resolve()
                resolved = path.relative_to(app.root) if app.root in path.parents else Path('.')
                if (str(resolved) != 'index.html' and (not resolved.parts or resolved.parts[0] != 'web')) or any(part.startswith('.') for part in resolved.parts) or not path.is_file():
                    raise ApiError(404, 'NOT_FOUND', 'Static asset not found')
                self.send_bytes(200, path.read_bytes(), mimetypes.guess_type(str(path))[0] or 'application/octet-stream')
            except ApiError as error:
                self.json_response(error.status, error.payload())
            except Exception as error:
                # Log server exception type; do not expose backend credentials or raw errors.
                print('Request failed: ' + type(error).__name__, file=sys.stderr)
                self.json_response(500, {'error': {'code': 'INTERNAL_ERROR', 'message': 'Feature request failed'}})

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = serve

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18260)
    parser.add_argument('--upstream', action='append', default=[], metavar='NAME=URL', help='Explicit server-side JSON upstream; startup never probes it')
    parser.add_argument('--fixture', action='store_true', help='Explicit labelled sample UI; never live acceptance')
    args = parser.parse_args()
    if not 18260 <= args.port <= 18269:
        parser.error('I0 ports are reserved to 18260-18269')
    upstreams = {}
    for entry in args.upstream:
        name, separator, url = entry.partition('=')
        parsed = urlsplit(url)
        if not separator or not name or parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            parser.error('Upstream must be NAME=http(s)://host/base with no embedded credentials/query/fragment')
        upstreams[name] = url
    app = App(fixture=args.fixture, transport=Transport(upstreams))
    app.register_features()
    server = create_server(app, args.port)
    print('UI26 ' + ('FIXTURE' if app.fixture else 'NORMAL') + ' http://127.0.0.1:' + str(args.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
