#!/usr/bin/env python3
"""UI26 loopback native UI host and explicit per-feature registration."""
import argparse
from dataclasses import dataclass, field
import hashlib
import hmac
import importlib.util
import ipaddress
import json
import mimetypes
from pathlib import Path
import re
import secrets
import ssl
import socket
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit

# Feature modules importing Response must see this executable's exact class.
if __name__ in ('__main__', 'frontend.server.app'):
    sys.modules.setdefault('server.app', sys.modules[__name__])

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
    remote_addr: str = '127.0.0.1'


@dataclass
class Response:
    body: object
    content_type: str = 'application/octet-stream'
    status: int = 200
    headers: dict = field(default_factory=dict)


@dataclass
class RemoteAccessConfig:
    enabled: bool = False
    bind_host: str = '127.0.0.1'
    allowed_hosts: tuple = ()
    tls_cert: str | None = None
    tls_key: str | None = None
    audit_log_path: str | None = None
    session_ttl_seconds: int = 86400 * 7
    allow_loopback: bool = True

    def validate(self):
        if not self.enabled:
            return
        if not self.tls_cert or not self.tls_key or not self.allowed_hosts:
            raise ValueError('Remote HTTPS mode requires tls_cert, tls_key, and non-empty allowed_hosts')
        if not self.bind_host or self.bind_host in ('*', '0.0.0.0', '::'):
            raise ValueError('Remote HTTPS mode requires an explicit narrow bind address')
        for host in self.allowed_hosts:
            parsed = urlsplit('https://' + host)
            if (not parsed.hostname or parsed.username or parsed.password or parsed.path
                    or parsed.query or parsed.fragment or '*' in host or any(c.isspace() for c in host)):
                raise ValueError('Remote HTTPS allowed_hosts must contain exact hostnames or authorities')
            parsed.port  # Validate an optional port before opening a socket.
        for result in socket.getaddrinfo(self.bind_host, None, type=socket.SOCK_STREAM):
            address = ipaddress.ip_address(result[4][0])
            address = getattr(address, 'ipv4_mapped', None) or address
            if address.is_unspecified or address.is_multicast or str(address) == '255.255.255.255':
                raise ValueError('Remote HTTPS mode requires an explicit narrow bind address')


class RemoteSessionRegistry:
    """Server-validated remote HTTPS sessions with principal/profile/grant binding & device revocation."""

    def __init__(self, audit_log_path=None, ttl_seconds=86400 * 7):
        self._lock = threading.Lock()
        self._tokens = {}  # sha256(token) -> dict
        self._audit = []
        self._audit_log_path = Path(audit_log_path) if audit_log_path else None
        self._ttl_seconds = max(60, int(ttl_seconds))

    @staticmethod
    def _hash_token(token):
        return hashlib.sha256(token.encode('utf-8')).hexdigest()

    def _record_audit(self, event, **fields):
        entry = {'ts': round(time.time(), 3), 'event': event, **fields}
        self._audit.append(entry)
        if len(self._audit) > 500:
            self._audit = self._audit[-500:]
        if self._audit_log_path:
            self._audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._audit_log_path.open('a', encoding='utf-8') as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + '\n')

    def issue(self, *, principal, profile=None, allowed_sessions=(), allowed_seats=(),
              device_id='unknown-device', device_name='Mimi Client', remote_addr='127.0.0.1',
              follow_owner=False):
        if not principal:
            raise ApiError(401, 'AUTH_REQUIRED', 'Bound principal is required for remote session')
        clean_device_id = re.sub(r'[^A-Za-z0-9._:-]', '', str(device_id or ''))[:64]
        if not clean_device_id:
            raise ApiError(400, 'INVALID_DEVICE', 'Valid device_id is required')
        clean_name = str(device_name or 'Mimi Client').strip()[:64] or 'Mimi Client'
        token = 'mimi_rt_' + secrets.token_urlsafe(32)
        token_hash = self._hash_token(token)
        token_id = 'rsess_' + token_hash[:12]
        now = time.time()
        record = {
            'token_id': token_id,
            'device_id': clean_device_id,
            'device_name': clean_name,
            'principal': principal,
            'profile': profile,
            'allowed_sessions': tuple(allowed_sessions or ()),
            'allowed_seats': tuple(allowed_seats or ()),
            # Only explicit owner pairing follows newly provisioned grants.
            # Legacy/direct callers retain their issued authorization ceiling.
            'follow_owner': follow_owner is True,
            'issued_at': now,
            'expires_at': now + self._ttl_seconds,
            'revoked': False,
            'revoked_at': None,
            'revoked_reason': None,
        }
        with self._lock:
            self._tokens[token_hash] = record
            self._record_audit(
                'session_issued',
                token_id=token_id,
                device_id=clean_device_id,
                device_name=clean_name,
                principal=principal,
                profile=profile,
                remote_addr=remote_addr,
            )
        return token, dict(record)

    def authenticate(self, token):
        if not token or not isinstance(token, str):
            return None, None
        token_hash = self._hash_token(token)
        now = time.time()
        with self._lock:
            record = self._tokens.get(token_hash)
            if not record:
                return None, None
            if record['revoked']:
                return None, 'REVOKED'
            if record['expires_at'] <= now:
                return None, 'EXPIRED'
            return dict(record), None

    def revoke(self, *, principal, device_id=None, token_id=None, reason='user_revoked', remote_addr='127.0.0.1'):
        if not device_id and not token_id:
            raise ApiError(400, 'INVALID_TARGET', 'device_id or token_id is required')
        revoked_ids = []
        now = time.time()
        with self._lock:
            for record in self._tokens.values():
                if record['principal'] != principal:
                    continue
                if (device_id and record['device_id'] == device_id) or (token_id and record['token_id'] == token_id):
                    if not record['revoked']:
                        record['revoked'] = True
                        record['revoked_at'] = now
                        record['revoked_reason'] = str(reason or 'user_revoked')[:64]
                    revoked_ids.append(record['token_id'])
            if revoked_ids:
                self._record_audit(
                    'device_revoked',
                    principal=principal,
                    device_id=device_id,
                    token_ids=revoked_ids,
                    reason=str(reason or 'user_revoked')[:64],
                    remote_addr=remote_addr,
                )
        return revoked_ids

    def list_devices(self, *, principal):
        with self._lock:
            return [
                {
                    'token_id': r['token_id'],
                    'device_id': r['device_id'],
                    'device_name': r['device_name'],
                    'profile': r['profile'],
                    'issued_at': r['issued_at'],
                    'expires_at': r['expires_at'],
                    'revoked': r['revoked'],
                    'revoked_at': r['revoked_at'],
                }
                for r in self._tokens.values()
                if r['principal'] == principal
            ]

    def audit_entries(self, *, principal):
        with self._lock:
            return [dict(e) for e in self._audit if e.get('principal') == principal]


class App:
    def __init__(self, root=ROOT, fixture=False, services=None, transport=None, remote_config=None):
        self.root = Path(root).resolve()
        self.fixture = bool(fixture)
        self.services = dict(services or {})
        self.transport = transport or Transport()
        self.remote_config = remote_config if isinstance(remote_config, RemoteAccessConfig) else RemoteAccessConfig()
        self.remote_sessions = RemoteSessionRegistry(
            audit_log_path=self.remote_config.audit_log_path,
            ttl_seconds=self.remote_config.session_ttl_seconds,
        )
        self.routes = []
        self.features = []
        self.auth_provider = None
        self.max_body_bytes = 32 * 1024 * 1024

    def _register_route(self, method, path):
        method = method.upper()
        def register(handler):
            if any(m == method and p == path for m, p, _, _ in self.routes):
                raise ValueError('Duplicate route: ' + method + ' ' + path)
            parts = re.split(r'(<[A-Za-z_]\w*>|\{[A-Za-z_]\w*\})', path)
            pattern = ''.join('(?P<' + part[1:-1] + '>[^/]+)' if part.startswith(('<', '{')) else re.escape(part) for part in parts)
            self.routes.append((method, path, re.compile('^' + pattern + '$'), handler))
            return handler
        return register

    def route(self, method, path):
        if not path.startswith('/api/features/'):
            raise ValueError('Feature routes must use /api/features/')
        return self._register_route(method, path)

    def cache_route(self, method, path):
        if not path.startswith('/cache/site-icons/'):
            raise ValueError('Cache routes must use /cache/site-icons/')
        return self._register_route(method, path)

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

        _commercial_keys = (
            'v18_state_root', 'official_services', 'billing_ledger',
            'commercial_payments', 'cloud_onboarding', 'first_run_flow', 'mimi_pure',
        )
        if any(key in self.services for key in _commercial_keys):
            from server.features.commercial.feature import register as register_commercial
            register_commercial(self)
            self.features.append('commercial')

        if 'account_auth' in self.services or 'v18_state_root' in self.services:
            from server.features.account_auth.feature import register as register_account_auth
            register_account_auth(self)
            self.features.append('account_auth')

        if 'ota_client' in self.services or 'v18_state_root' in self.services:
            from server.features.ota.feature import register as register_ota
            register_ota(self)
            self.features.append('ota')

        _providers_env_keys = (
            'providers_env', 'v18_state_root', 'official_services',
            'cloud_onboarding', 'mimi_pure', 'account_auth',
        )
        if any(key in self.services for key in _providers_env_keys):
            from server.features.providers_env.feature import register as register_providers_env
            register_providers_env(self)
            self.features.append('providers_env')

        if 'site_icons' in self.services or 'v18_state_root' in self.services:
            from server.features.site_icons.feature import register as register_site_icons
            register_site_icons(self)
            self.features.append('site_icons')

        if 'maps_router' in self.services or 'v18_state_root' in self.services:
            from server.features.maps.feature import register as register_maps
            register_maps(self)
            self.features.append('maps')

        if 'payment_sandbox' in self.services or 'v18_state_root' in self.services:
            from server.features.payment_sandbox.feature import register as register_payment_sandbox
            register_payment_sandbox(self)
            self.features.append('payment_sandbox')

        if 'mimi_life' in self.services or 'v18_state_root' in self.services:
            from server.features.mimi_life.feature import register as register_mimi_life
            register_mimi_life(self)
            self.features.append('mimi_life')

        if 'payment_handoff' in self.services or 'v18_state_root' in self.services:
            from server.features.payment_handoff.feature import register as register_payment_handoff
            register_payment_handoff(self)
            self.features.append('payment_handoff')

        if 'apple_services' in self.services or 'v18_state_root' in self.services:
            from server.features.apple_services.feature import register as register_apple_services
            register_apple_services(self)
            self.features.append('apple_services')

        if 'affiliate' in self.services or 'v18_state_root' in self.services:
            from server.features.affiliate.feature import register as register_affiliate
            register_affiliate(self)
            self.features.append('affiliate')

        if 'early_access' in self.services or 'v18_state_root' in self.services:
            from server.features.early_access.feature import register as register_early_access
            register_early_access(self)
            self.features.append('early_access')

    @staticmethod
    def _extract_remote_token(headers):
        auth_header = headers.get('Authorization') or headers.get('authorization') or ''
        if auth_header.startswith('Bearer '):
            return auth_header[7:].strip()
        cookie_header = headers.get('Cookie') or headers.get('cookie') or ''
        if cookie_header:
            cookie = SimpleCookie()
            try:
                cookie.load(cookie_header)
                if 'ui26_remote_session' in cookie:
                    return cookie['ui26_remote_session'].value
            except Exception:
                return None
        return None

    def _current_remote_identity(self, record):
        resolver = self.services.get('remote_identity_for')
        if resolver is not None:
            facts = resolver(record['principal'], record['profile'])
        else:
            # Compatibility for trusted host resolvers that do not need the
            # credential after pairing. Never retain/replay the password.
            legacy = self.services.get('remote_principal')
            facts = legacy(None) if legacy is not None else None
        facts = normalize(facts)
        if (not facts['authenticated'] or
                (facts['principal'], facts['profile']) != (record['principal'], record['profile'])):
            raise ApiError(401, 'AUTH_REQUIRED', 'Bound remote identity is no longer valid')
        if record.get('follow_owner') is not True:
            for key in ('allowed_sessions', 'allowed_seats'):
                facts[key] = [value for value in facts[key] if value in (record.get(key) or ())]
        return facts

    def handle(self, request):
        request.fixture = self.fixture
        remote_token = self._extract_remote_token(request.headers) if self.remote_config.enabled else None
        remote_record, remote_err = (self.remote_sessions.authenticate(remote_token) if remote_token else (None, None))
        if remote_record is not None:
            request.auth = self._current_remote_identity(remote_record)
        elif remote_token is not None:
            if remote_err == 'REVOKED':
                raise ApiError(401, 'AUTH_RETIRED', 'Remote device session has been revoked')
            raise ApiError(401, 'AUTH_REQUIRED', 'Valid remote session required')
        else:
            request.auth = normalize(self.auth_provider(request) if self.auth_provider else None)

        if request.path == '/api/remote/session' and request.method == 'POST' and self.remote_config.enabled:
            verifier = self.services.get('local_login') or self.services.get('remote_pairing')
            if verifier is None:
                raise ApiError(503, 'FEATURE_UNAVAILABLE', 'Remote sign-in is not configured')
            if not isinstance(request.json, dict):
                raise ApiError(400, 'INVALID_JSON', 'JSON object required')
            password = request.json.get('password')
            if not isinstance(password, str) or not verifier(password):
                raise ApiError(401, 'LOGIN_FAILED', 'Incorrect remote credential')
            resolver = self.services.get('remote_principal')
            bound_auth = normalize(resolver(password) if resolver else
                                   (self.auth_provider(request) if self.auth_provider else None))
            if not bound_auth['authenticated'] or not bound_auth['profile']:
                raise ApiError(503, 'AUTH_UNAVAILABLE', 'Trusted owner identity is not connected')
            bound_auth = self._current_remote_identity(bound_auth)
            if not bound_auth['authenticated'] or not bound_auth['profile']:
                raise ApiError(503, 'AUTH_UNAVAILABLE', 'Current trusted owner identity is not connected')
            principal = bound_auth['principal']
            token, record = self.remote_sessions.issue(
                principal=principal,
                profile=bound_auth.get('profile'),
                allowed_sessions=bound_auth.get('allowed_sessions', ()),
                allowed_seats=bound_auth.get('allowed_seats', ()),
                device_id=request.json.get('device_id', 'ios-device'),
                device_name=request.json.get('device_name', 'Mimi iOS'),
                remote_addr=getattr(request, 'remote_addr', 'remote'),
                follow_owner=True,
            )
            secure_attr = '; Secure' if self.remote_config.tls_cert else ''
            return 200, Response(
                json.dumps({
                    'ok': True,
                    'token': token,
                    'token_id': record['token_id'],
                    'device_id': record['device_id'],
                    'device_name': record['device_name'],
                    'principal': record['principal'],
                    'profile': record['profile'],
                    'expires_at': record['expires_at'],
                }).encode('utf-8'),
                'application/json',
                200,
                {'Set-Cookie': f'ui26_remote_session={token}; Path=/; HttpOnly; SameSite=Strict{secure_attr}'},
            )

        if request.path == '/api/remote/devices' and request.method == 'GET' and self.remote_config.enabled:
            if not request.auth['authenticated']:
                raise ApiError(401, 'AUTH_REQUIRED', 'Authentication required')
            return 200, {'devices': self.remote_sessions.list_devices(principal=request.auth['principal'])}

        if request.path == '/api/remote/devices/revoke' and request.method == 'POST' and self.remote_config.enabled:
            if not request.auth['authenticated']:
                raise ApiError(401, 'AUTH_REQUIRED', 'Authentication required')
            body = request.json if isinstance(request.json, dict) else {}
            revoked = self.remote_sessions.revoke(
                principal=request.auth['principal'],
                device_id=body.get('device_id'),
                token_id=body.get('token_id'),
                reason=body.get('reason', 'user_revoked'),
            )
            return 200, {'revoked_token_ids': revoked}

        if request.path == '/api/remote/audit' and request.method == 'GET' and self.remote_config.enabled:
            if not request.auth['authenticated']:
                raise ApiError(401, 'AUTH_REQUIRED', 'Authentication required')
            return 200, {'entries': self.remote_sessions.audit_entries(principal=request.auth['principal'])}

        if request.path == '/api/local-login' and request.method == 'POST' and 'local_login' in self.services:
            origin = request.headers.get('Origin')
            host = request.headers.get('Host')
            scheme = 'https://' if (self.remote_config.enabled and self.remote_config.tls_cert) else 'http://'
            if origin != scheme + (host or ''):
                raise ApiError(403, 'INVALID_ORIGIN', 'Same-origin login required')
            if not isinstance(request.json, dict) or set(request.json) != {'password'} or not self.services['local_login'](request.json['password']):
                raise ApiError(401, 'LOGIN_FAILED', 'Incorrect local password')
            password = request.json['password']
            if quote(password, safe='') != password:
                raise ApiError(400, 'LOGIN_PASSWORD_INVALID', 'Password must use URL-safe characters')
            secure_attr = '; Secure' if (self.remote_config.enabled and self.remote_config.tls_cert) else ''
            return 200, Response(b'{"ok":true}', 'application/json', 200,
                {'Set-Cookie': 'ui26_session=' + password + '; Path=/; HttpOnly; SameSite=Strict' + secure_attr})
        if request.path == '/api/context' and request.method == 'GET':
            return 200, {'auth': request.auth, 'fixture': self.fixture, 'features': self.features,
                         'remote_enabled': self.remote_config.enabled,
                         'genui_flags': {key: self.services.get('genui_flags', {}).get(key) is True
                             for key in ('incremental_rendering', 'local_streaming_interaction', 'motion')}}
        if request.path == '/api/health' and request.method == 'GET':
            return 200, {'host': 'ready', 'fixture': self.fixture, 'features': self.features,
                         'backends': 'not_probed'}
        matching = [(m, regex, handler) for m, _, regex, handler in self.routes if regex.fullmatch(request.path)]
        if matching:
            if request.method not in [m for m, _, _ in matching]:
                raise ApiError(405, 'METHOD_NOT_ALLOWED', 'Method is not registered')
            _public_auth_routes = (
                '/api/features/auth/providers',
                '/api/features/auth/start',
                '/api/features/auth/callback',
            )
            if not self.fixture and not request.auth['authenticated'] and request.path not in _public_auth_routes:
                raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is not connected')
            for method, regex, handler in matching:
                if method == request.method:
                    request.params = {k: unquote(v) for k, v in regex.fullmatch(request.path).groupdict().items()}
                    result = handler(request)
                    return result if isinstance(result, tuple) else (200, result)
        if request.path.startswith('/api/features/'):
            raise ApiError(503, 'FEATURE_UNAVAILABLE', 'Feature route is not mounted')
        raise ApiError(404, 'NOT_FOUND', 'API route not found')


def create_server(app, port=18260, remote_config=None):
    remote = remote_config if isinstance(remote_config, RemoteAccessConfig) else app.remote_config
    remote.validate()
    ctx = None
    if remote.enabled:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=remote.tls_cert, keyfile=remote.tls_key)
    # Transport guards and application authentication must use the same config.
    if app.remote_config != remote:
        if app.remote_sessions._tokens:
            raise ValueError('Cannot change remote config after issuing sessions')
        app.remote_sessions = RemoteSessionRegistry(
            audit_log_path=remote.audit_log_path, ttl_seconds=remote.session_ttl_seconds)
    app.remote_config = remote

    class Handler(BaseHTTPRequestHandler):
        server_version = 'UI26/1'
        def send_bytes(self, status, body, content_type, cors_public=False):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'same-origin')
            if cors_public:
                self.send_header('Access-Control-Allow-Origin', '*')
            if remote.enabled and remote.tls_cert:
                self.send_header('Strict-Transport-Security', 'max-age=31536000')
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        def feature_response(self, response):
            if isinstance(response.body, bytes):
                data = response.body
                self.send_response(response.status)
                self.send_header('Content-Type', response.content_type)
                self.send_header('Content-Length', str(len(data)))
                header_keys = {k.lower() for k in response.headers}
                if 'cache-control' not in header_keys:
                    self.send_header('Cache-Control', 'no-store')
                if 'x-content-type-options' not in header_keys:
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

        def _allowed_hosts(self):
            actual_port = str(self.server.server_port)
            hosts = set()
            if not remote.enabled or remote.allow_loopback:
                hosts.update({'127.0.0.1:' + actual_port, 'localhost:' + actual_port})
            if remote.enabled:
                for h in remote.allowed_hosts:
                    hosts.add(h)
                    if ':' not in h:
                        hosts.add(h + ':' + actual_port)
            return hosts

        def _allowed_origins(self):
            actual_port = str(self.server.server_port)
            origins = set()
            if not remote.enabled or (remote.allow_loopback and not remote.tls_cert):
                origins.update({'http://127.0.0.1:' + actual_port, 'http://localhost:' + actual_port})
            if remote.enabled:
                scheme = 'https://' if remote.tls_cert else 'http://'
                for h in self._allowed_hosts():
                    origins.add(scheme + h)
            return origins

        def serve(self):
            try:
                parsed = urlsplit(self.path)
                # Host binding plus same-origin writes: no identity from request headers.
                host = self.headers.get('Host')
                if host not in self._allowed_hosts():
                    raise ApiError(403, 'INVALID_HOST', 'Use the authorized application origin')
                is_vendor_ext_sdk = self.command in ('GET', 'HEAD') and parsed.path.startswith('/web/vendor/ext-apps/')
                origin = self.headers.get('Origin')
                if origin and origin not in self._allowed_origins() and not (is_vendor_ext_sdk and origin == 'null'):
                    raise ApiError(403, 'INVALID_ORIGIN', 'Cross-origin requests are not supported')
                if remote.enabled and self.command in ('POST', 'PUT', 'PATCH', 'DELETE'):
                    # Remote writes require either valid same-origin Origin or explicit Bearer token + CSRF header
                    has_bearer = (self.headers.get('Authorization') or '').startswith('Bearer mimi_rt_')
                    pairing = parsed.path == '/api/remote/session' and self.command == 'POST'
                    if not origin and not ((has_bearer or pairing) and self.headers.get('X-Mimi-CSRF') == '1'):
                        raise ApiError(403, 'INVALID_ORIGIN', 'Same-origin or explicit CSRF header required')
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
                    remote_addr = str(self.client_address[0]) if self.client_address else '127.0.0.1'
                    request = Request(self.command, parsed.path, parse_qs(parsed.query), self.headers, body, body=raw, remote_addr=remote_addr)
                    status, result = app.handle(request)
                    if isinstance(result, Response):
                        self.feature_response(result)
                    else:
                        self.json_response(status, result)
                    return
                if self.command not in ('GET', 'HEAD'):
                    raise ApiError(405, 'METHOD_NOT_ALLOWED', 'Static files are read only')
                if parsed.path.startswith('/cache/site-icons/'):
                    remote_addr = str(self.client_address[0]) if self.client_address else '127.0.0.1'
                    request = Request(self.command, parsed.path, parse_qs(parsed.query), self.headers, remote_addr=remote_addr)
                    status, result = app.handle(request)
                    if isinstance(result, Response):
                        self.feature_response(result)
                    else:
                        self.json_response(status, result)
                    return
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
                self.send_bytes(200, path.read_bytes(), mimetypes.guess_type(str(path))[0] or 'application/octet-stream', cors_public=relative.startswith('web/vendor/ext-apps/'))
            except ApiError as error:
                self.json_response(error.status, error.payload())
            except Exception as error:
                # Log server exception type; do not expose backend credentials or raw errors.
                print('Request failed: ' + type(error).__name__, file=sys.stderr)
                self.json_response(500, {'error': {'code': 'INTERNAL_ERROR', 'message': 'Feature request failed'}})

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = serve

    bind_host = remote.bind_host if remote.enabled else '127.0.0.1'
    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ':' in bind_host else socket.AF_INET
    server = Server((bind_host, port), Handler)
    if ctx is not None:
        try:
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
        except BaseException:
            server.server_close()
            raise
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18260)
    parser.add_argument('--upstream', action='append', default=[], metavar='NAME=URL', help='Explicit server-side JSON upstream; startup never probes it')
    parser.add_argument('--fixture', action='store_true', help='Explicit labelled sample UI; never live acceptance')
    parser.add_argument('--remote-host', action='append', default=[], help='Opt-in remote HTTPS hostname(s); requires --tls-cert and --tls-key')
    parser.add_argument('--bind', default='127.0.0.1', help='Bind host (defaults to 127.0.0.1; non-loopback requires remote TLS)')
    parser.add_argument('--tls-cert', default=None, help='Path to TLS server certificate PEM for remote HTTPS mode')
    parser.add_argument('--tls-key', default=None, help='Path to TLS server private key PEM for remote HTTPS mode')
    parser.add_argument('--remote-audit-log', default=None, help='Append-only JSONL audit log for remote sessions')
    args = parser.parse_args()
    remote_enabled = bool(args.remote_host or args.tls_cert or args.tls_key or args.bind != '127.0.0.1')
    if remote_enabled:
        if not (args.remote_host and args.tls_cert and args.tls_key):
            parser.error('Remote HTTPS mode requires --remote-host, --tls-cert, and --tls-key')
    elif not 18260 <= args.port <= 18269:
        parser.error('I0 ports are reserved to 18260-18269')
    upstreams = {}
    for entry in args.upstream:
        name, separator, url = entry.partition('=')
        parsed = urlsplit(url)
        if not separator or not name or parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            parser.error('Upstream must be NAME=http(s)://host/base with no embedded credentials/query/fragment')
        upstreams[name] = url
    remote_cfg = RemoteAccessConfig(
        enabled=remote_enabled,
        bind_host=args.bind,
        allowed_hosts=tuple(args.remote_host),
        tls_cert=args.tls_cert,
        tls_key=args.tls_key,
        audit_log_path=args.remote_audit_log,
    )
    app = App(fixture=args.fixture, transport=Transport(upstreams), remote_config=remote_cfg)
    app.register_features()
    server = create_server(app, args.port, remote_config=remote_cfg)
    scheme = 'https' if remote_cfg.enabled else 'http'
    print('UI26 ' + ('FIXTURE' if app.fixture else 'NORMAL') + f' {scheme}://{remote_cfg.bind_host}:' + str(args.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
