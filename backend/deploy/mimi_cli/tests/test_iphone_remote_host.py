"""Remote transport regressions; native HTTP/model responses are labelled fixtures."""
import http.client
import errno
import importlib.util
import json
import os
from pathlib import Path
import socket
import ssl
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from deploy.mimi_cli import mimi_harness
from server.app import App, RemoteAccessConfig, Request, create_server
from server.features.target_role.feature import register
from server.shared.transport import ApiError

ROOT = Path(__file__).resolve().parents[3]
FRONTEND = ROOT / 'frontend'


def load_fixture(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    original = sys.path[:]
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = original
    return module


@pytest.fixture
def remote(tmp_path):
    tls = load_fixture('iphone_tls_fixture', FRONTEND / 'tests/test_v18_remote_https.py')
    cert, key = tls._make_self_signed_cert(tmp_path)
    adapter = load_fixture('iphone_native_fixture', FRONTEND / 'tests/features/target_role/test_adapter.py')
    helper = adapter.AdapterTests()
    try:
        helper.setUp()
        app = App(root=FRONTEND, services={'target_role': helper.config,
            'local_login': lambda password: password == 'isolated-password',
            'remote_principal': lambda password: helper.identity if password == 'isolated-password' else None,
            'remote_identity_for': lambda principal, profile: helper.identity})
        register(app)
        cfg = RemoteAccessConfig(enabled=True, bind_host='127.0.0.1', allowed_hosts=('localhost',),
            tls_cert=str(cert), tls_key=str(key), allow_loopback=False)
        server = create_server(app, 0, remote_config=cfg)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        context = ssl.create_default_context(cafile=str(cert))
        def call(method, path, body=None, headers=None):
            conn = http.client.HTTPSConnection('127.0.0.1', server.server_port, context=context, timeout=5)
            try:
                conn.request(method, path, None if body is None else json.dumps(body),
                    {'Host': 'localhost', 'Content-Type': 'application/json', **(headers or {})})
                response = conn.getresponse()
                raw = response.read()
                return response.status, raw, dict(response.getheaders())
            finally:
                conn.close()
        yield SimpleNamespace(app=app, cfg=cfg, helper=helper, call=call)
    except OSError as error:
        if error.errno == errno.EPERM:
            pytest.skip('sandbox denies local socket binding: ' + str(error))
        raise
    finally:
        if 'server' in locals():
            server.shutdown(); server.server_close(); thread.join()
        helper.doCleanups()


def pair(remote):
    status, raw, headers = remote.call('POST', '/api/remote/session',
        {'password': 'isolated-password', 'device_id': 'test-phone', 'principal': 'forged'},
        {'X-Mimi-CSRF': '1'})
    assert status == 200, raw
    data = json.loads(raw)
    assert (data['principal'], data['profile']) == ('web-user', 'test')
    assert 'Secure' in headers['Set-Cookie'] and 'HttpOnly' in headers['Set-Cookie']
    return data, headers['Set-Cookie'].split(';')[0]


def test_pair_provision_message_fresh_grants_and_revoke(remote):
    status, _, _ = remote.call('POST', '/api/remote/session', {'password': 'isolated-password'})
    assert status == 403
    status, _, _ = remote.call('POST', '/api/remote/session', {'password': 'wrong'}, {'X-Mimi-CSRF': '1'})
    assert status == 401
    data, cookie = pair(remote)
    bearer = {'Authorization': 'Bearer ' + data['token'], 'X-Mimi-CSRF': '1'}
    status, raw, _ = remote.call('GET', '/api/features/target_role/sessions', headers=bearer)
    assert status == 200 and [r['id'] for r in json.loads(raw)['data']] == ['s1']
    status, raw, _ = remote.call('POST', '/api/features/target_role/sessions', {'title': 'fixture'}, bearer)
    assert status == 201 and json.loads(raw)['session']['id'] == 'snew'
    # Session provisioned AFTER pairing is resolved from the same host grants.
    assert remote.call('GET', '/api/features/target_role/sessions/snew/messages', headers=bearer)[0] == 200
    status, raw, _ = remote.call('POST', '/api/features/target_role/sessions/s1/chat/stream',
        {'message': 'fixture hello'}, bearer)
    assert status == 200 and b'assistant.completed' in raw
    assert remote.helper.posts[-1][1]['message'] == 'fixture hello'
    # Both read and send must lose a removed grant immediately, even for an old token.
    remote.helper.identity['allowed_sessions'].remove('s1')
    assert remote.call('GET', '/api/features/target_role/sessions/s1/messages', headers={'Cookie': cookie})[0] == 403
    count = len(remote.helper.posts)
    assert remote.call('POST', '/api/features/target_role/sessions/s1/chat/stream', {'message': 'denied'}, bearer)[0] == 403
    assert len(remote.helper.posts) == count
    status, _, _ = remote.call('POST', '/api/remote/devices/revoke', {'token_id': data['token_id']}, bearer)
    assert status == 200
    for headers in (bearer, {'Cookie': cookie}):
        status, raw, _ = remote.call('GET', '/api/features/target_role/sessions', headers=headers)
        assert status == 401 and json.loads(raw)['error']['code'] == 'AUTH_RETIRED'


def test_host_origin_csrf_identity_and_seat_changes(remote):
    assert remote.call('GET', '/api/context', headers={'Host': 'evil.invalid'})[0] == 403
    assert remote.call('GET', '/api/context', headers={'Host': '127.0.0.1'})[0] == 403
    assert remote.call('POST', '/api/remote/session', {}, {'Origin': 'https://evil.invalid'})[0] == 403
    data, cookie = pair(remote)
    bearer = {'Authorization': 'Bearer ' + data['token']}
    assert remote.call('POST', '/api/features/target_role/sessions', {}, bearer)[0] == 403
    assert remote.call('POST', '/api/features/target_role/sessions', {}, {'Cookie': cookie, 'X-Mimi-CSRF': '1'})[0] == 403
    remote.helper.identity['allowed_seats'] = []
    status, raw, _ = remote.call('GET', '/api/context', headers=bearer)
    assert status == 200 and json.loads(raw)['auth']['allowed_seats'] == []
    remote.helper.identity['profile'] = 'other-profile'
    assert remote.call('GET', '/api/features/target_role/sessions', headers=bearer)[0] == 401


def test_password_alone_never_invents_owner():
    app = App(services={'local_login': lambda _: True}, remote_config=RemoteAccessConfig(enabled=True))
    with pytest.raises(ApiError) as caught:
        app.handle(Request('POST', '/api/remote/session', {}, {}, {'password': 'test'}))
    assert caught.value.status == 503
    assert app.remote_sessions.list_devices(principal='remote-owner') == []


@pytest.mark.parametrize('bind', ['0.0.0.0', '::', '*', ''])
def test_remote_wildcard_bind_rejected(bind):
    with pytest.raises(ValueError, match='narrow'):
        RemoteAccessConfig(enabled=True, bind_host=bind, allowed_hosts=('localhost',), tls_cert='cert', tls_key='key').validate()


def test_cli_remote_opt_in_and_default_unchanged():
    args = ['mimi', 'start', '--state-root', '/test/state', '--config', '/test/config', '--frontend-root', str(FRONTEND)]
    with patch.object(sys, 'argv', args), patch.object(mimi_harness, 'start', return_value=0) as start:
        assert mimi_harness.main() == 0
        start.assert_called_once_with('/test/state', str(FRONTEND), '/test/config', 18260)
    with patch.object(sys, 'argv', args + ['--bind', '127.0.0.1']), patch.object(mimi_harness, 'start') as start:
        assert mimi_harness.main() == 1
        start.assert_not_called()
    with patch.object(sys, 'argv', args + ['--bind', '127.0.0.1', '--remote-host', 'phone.example', '--tls-cert', 'cert', '--tls-key', 'key']), patch.object(mimi_harness, 'start', return_value=0) as start:
        assert mimi_harness.main() == 0
        cfg = start.call_args.kwargs['remote_config']
        assert cfg.enabled and cfg.allowed_hosts == ('phone.example',) and not cfg.allow_loopback


def test_start_composes_existing_remote_config_and_closes_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv('MIMI_HARNESS_BACKEND', 'hermes')
    from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
    from deploy.mimi_cli.mimi_onboarding import Onboarding
    cfg = RemoteAccessConfig(enabled=True, allowed_hosts=('localhost',), tls_cert='cert', tls_key='key')
    app = App(services={name: lambda *args: None for name in ('local_login', 'remote_principal', 'remote_identity_for')})
    runtime = Mock(); runtime.start.return_value = app
    server = Mock(server_port=12345)
    with patch.object(Onboarding, '__init__', return_value=None), patch.object(Onboarding, 'status', return_value={'configured': True}), patch.object(ProductRuntime, '__new__', return_value=runtime), patch('server.app.create_server', return_value=server) as create:
        assert mimi_harness.start(tmp_path, FRONTEND, tmp_path/'config', 0, remote_config=cfg) == 0
    create.assert_called_once_with(app, 0, remote_config=cfg)
    server.serve_forever.assert_called_once(); server.server_close.assert_called_once(); runtime.close.assert_called_once()


def test_current_identity_target_role_without_socket():
    """Unit seam only: Hermes is an in-process protocol fixture, not a model run."""
    from server.features.target_role.hermes import HermesClient
    identity = dict(authenticated=True, principal='isolated-owner', profile='default',
                    allowed_sessions=['owned'], allowed_seats=['mimi'])
    posts = []
    class NativeFixture(HermesClient):
        def open(self, method, path, body=None, stream=False):
            if method == 'POST':
                posts.append((path, body))
                if path == '/api/sessions':
                    return {'session': {'id': 'new-owned'}}
                return {'session_id': 'new-owned', 'output': 'fixture response'}
            if path == '/api/sessions':
                return {'data': [{'id': sid} for sid in ('owned', 'foreign', 'new-owned')]}
            return {'session_id': path.split('/')[3], 'data': []}
    native = NativeFixture('http://127.0.0.1:1')
    app = App(remote_config=RemoteAccessConfig(enabled=True), services={
        'local_login': lambda password: password == 'unit-password',
        'remote_principal': lambda password: identity if password == 'unit-password' else None,
        'remote_identity_for': lambda principal, profile: dict(identity),
        'target_role': {'hermes': native, 'grant_session': lambda auth, sid: identity['allowed_sessions'].append(sid)}})
    register(app)
    def call(method, path, body=None, headers=None):
        req = Request(method, path, {}, headers or {}, body)
        req.u01_stream = False
        return app.handle(req)
    _, response = call('POST', '/api/remote/session', {'password': 'unit-password'})
    data = json.loads(response.body)
    assert data['principal'] == identity['principal']
    assert app.remote_sessions.authenticate(data['token'])[0]['follow_owner'] is True
    bearer = {'Authorization': 'Bearer ' + data['token']}
    cookie = {'Cookie': response.headers['Set-Cookie'].split(';')[0]}
    assert [r['id'] for r in call('GET', '/api/features/target_role/sessions', headers=bearer)[1]['data']] == ['owned']
    assert call('POST', '/api/features/target_role/sessions', {'title': 'unit'}, bearer)[0] == 201
    assert call('POST', '/api/features/target_role/sessions/new-owned/chat/stream', {'message': 'unit message'}, bearer)[0] == 200
    assert posts[-1] == ('/api/sessions/new-owned/chat', {'message': 'unit message'})
    identity['allowed_sessions'].remove('owned'); identity['allowed_seats'] = []
    assert call('GET', '/api/context', headers=bearer)[1]['auth']['allowed_seats'] == []
    for headers in (bearer, cookie):
        with pytest.raises(ApiError) as caught:
            call('GET', '/api/features/target_role/sessions/owned/messages', headers=headers)
        assert caught.value.code == 'SESSION_FORBIDDEN'
    identity['profile'] = 'different'
    with pytest.raises(ApiError) as caught:
        call('GET', '/api/features/target_role/sessions', headers=bearer)
    assert caught.value.status == 401
    identity['profile'] = 'default'
    call('POST', '/api/remote/devices/revoke', {'token_id': data['token_id']}, bearer)
    # An invalid/revoked remote token must not fall back to an ambient local cookie.
    app.set_auth_provider(lambda _: identity)
    for headers in (bearer, cookie):
        with pytest.raises(ApiError) as caught:
            call('GET', '/api/features/target_role/sessions', headers=headers)
        assert caught.value.code == 'AUTH_RETIRED'
    with pytest.raises(ApiError) as caught:
        call('GET', '/api/features/target_role/sessions', headers={'Authorization': 'Bearer invalid'})
    assert caught.value.status == 401


def test_remote_tls_validation_precedes_listen(tmp_path):
    cfg = RemoteAccessConfig(enabled=True, allowed_hosts=('localhost',),
                             tls_cert=str(tmp_path/'missing-cert'), tls_key=str(tmp_path/'missing-key'))
    with patch('server.app.ThreadingHTTPServer.__init__') as listen:
        with pytest.raises(FileNotFoundError):
            create_server(App(), 0, cfg)
    listen.assert_not_called()


@pytest.mark.parametrize('legacy_resolver', [False, True])
@pytest.mark.parametrize('grant_mode', ['fixed', 'legacy', 'owner'])
@pytest.mark.parametrize('empty_scope', [False, True])
def test_remote_refresh_respects_issued_scope(grant_mode, legacy_resolver, empty_scope):
    """In-process authorization regression; no native/provider execution."""
    identity = dict(authenticated=True, principal='owner', profile='default',
                    allowed_sessions=['kept', 'removed'], allowed_seats=['mimi', 'removed-seat'])
    services = ({'remote_principal': lambda _: identity} if legacy_resolver else
                {'remote_identity_for': lambda principal, profile: identity})
    app = App(services=services, remote_config=RemoteAccessConfig(enabled=True))
    ambient = Mock(return_value=dict(identity, principal='ambient-owner'))
    app.set_auth_provider(ambient)
    token, _ = app.remote_sessions.issue(principal='owner', profile='default',
        allowed_sessions=[] if empty_scope else ['kept', 'removed'],
        allowed_seats=[] if empty_scope else ['mimi', 'removed-seat'],
        follow_owner=grant_mode == 'owner')
    if grant_mode == 'legacy':
        # Records issued before the explicit grant mode existed remain fixed.
        app.remote_sessions._tokens[app.remote_sessions._hash_token(token)].pop('follow_owner')
    identity.update(allowed_sessions=['kept', 'new'], allowed_seats=['mimi', 'new-seat'])
    headers = {'Authorization': 'Bearer ' + token}
    auth = app.handle(Request('GET', '/api/context', {}, headers))[1]['auth']
    assert auth['authenticated'] is True
    assert (auth['principal'], auth['profile']) == ('owner', 'default')
    assert auth['allowed_sessions'] == (['kept', 'new'] if grant_mode == 'owner' else
                                        [] if empty_scope else ['kept'])
    assert auth['allowed_seats'] == (['mimi', 'new-seat'] if grant_mode == 'owner' else
                                     [] if empty_scope else ['mimi'])
    # No surviving grants is still a bound remote identity, never anonymous.
    identity.update(allowed_sessions=[], allowed_seats=[])
    auth = app.handle(Request('GET', '/api/context', {}, headers))[1]['auth']
    assert (auth['authenticated'], auth['principal'], auth['profile']) == (True, 'owner', 'default')
    assert auth['allowed_sessions'] == auth['allowed_seats'] == []
    ambient.assert_not_called()


@pytest.mark.parametrize('cookie', [False, True])
@pytest.mark.parametrize('failure', ['unknown', 'empty', 'revoked', 'expired', 'missing-identity',
                                     'unauthenticated', 'principal', 'profile'])
def test_invalid_remote_auth_stops_before_ambient_fallback(cookie, failure):
    identity = dict(authenticated=True, principal='owner', profile='default',
                    allowed_sessions=['owned'], allowed_seats=['mimi'])
    current = dict(identity)
    app = App(services={'remote_identity_for': lambda principal, profile: current},
              remote_config=RemoteAccessConfig(enabled=True))
    ambient = Mock(return_value=identity)
    app.set_auth_provider(ambient)
    fallback = Mock(return_value={'ambient': True})
    app.route('GET', '/api/features/remote_probe/fallback')(fallback)
    token, record = app.remote_sessions.issue(principal='owner', profile='default',
        allowed_sessions=['owned'], allowed_seats=['mimi'], follow_owner=True)
    if failure == 'unknown':
        token = 'unknown-token'
    elif failure == 'empty':
        token = ''
    elif failure == 'revoked':
        app.remote_sessions.revoke(principal='owner', token_id=record['token_id'])
    elif failure == 'expired':
        app.remote_sessions._tokens[app.remote_sessions._hash_token(token)]['expires_at'] = 0
    elif failure == 'missing-identity':
        current = None
    elif failure == 'unauthenticated':
        current['authenticated'] = False
    elif failure in ('principal', 'profile'):
        current[failure] = 'other'
    headers = {'Cookie': 'ui26_session=ambient'}
    if cookie:
        headers['Cookie'] += '; ui26_remote_session=' + token
    else:
        headers['Authorization'] = 'Bearer ' + token
    for path in ('/api/context', '/api/features/remote_probe/fallback'):
        with pytest.raises(ApiError) as caught:
            app.handle(Request('GET', path, {}, headers))
        assert caught.value.status == 401
        assert caught.value.code == ('AUTH_RETIRED' if failure == 'revoked' else 'AUTH_REQUIRED')
    ambient.assert_not_called()
    fallback.assert_not_called()


def test_remote_setup_server_is_never_exposed(tmp_path, monkeypatch):
    monkeypatch.setenv('MIMI_HARNESS_BACKEND', 'hermes')
    from deploy.mimi_cli.mimi_onboarding import Onboarding
    cfg = RemoteAccessConfig(enabled=True, allowed_hosts=('localhost',), tls_cert='cert', tls_key='key')
    with patch.object(Onboarding, '__init__', return_value=None), patch.object(Onboarding, 'status', return_value={'configured': False}), patch('deploy.mimi_cli.mimi_setup_web.create_setup_server') as setup:
        with pytest.raises(ValueError, match='configured_product_runtime'):
            mimi_harness.start(tmp_path, FRONTEND, tmp_path/'config', 0, remote_config=cfg)
    setup.assert_not_called()


def test_http_handler_native_csrf_and_cookie_rules_without_listening():
    """Execute normal HTTP handler on memory IO; TLS/listener are mocked here."""
    import io
    app = App(services={'local_login': lambda p: p == 'unit-password',
        'remote_principal': lambda _: {'authenticated': True, 'principal': 'owner', 'profile': 'default'}})
    cfg = RemoteAccessConfig(enabled=True, allowed_hosts=('localhost',), tls_cert='unit-cert', tls_key='unit-key', allow_loopback=False)
    handlers = []
    def init(server, address, handler):
        handlers.append(handler)
        server.server_port = 9876
        server.socket = Mock()
    with patch('server.app.ThreadingHTTPServer.__init__', init), patch('server.app.ssl.SSLContext'):
        server = create_server(app, 9876, cfg)
    class Wire:
        def __init__(self, raw):
            self.input = io.BytesIO(raw)
            self.output = bytearray()
        def makefile(self, *args):
            return self.input
        def sendall(self, raw):
            self.output.extend(raw)
    def send(method, path, body=None, extra=None):
        body = json.dumps(body).encode() if body is not None else b''
        headers = {'Host': 'localhost', 'Content-Type': 'application/json', 'Content-Length': str(len(body)), **(extra or {})}
        wire = Wire((method+' '+path+' HTTP/1.0\r\n'+''.join(k+': '+v+'\r\n' for k,v in headers.items())+'\r\n').encode()+body)
        handlers[0](wire, ('127.0.0.1', 1), server)
        head, raw = bytes(wire.output).split(b'\r\n\r\n', 1)
        return int(head.split()[1]), json.loads(raw)
    assert send('POST', '/api/remote/session', {'password': 'unit-password'})[0] == 403
    status, session = send('POST', '/api/remote/session', {'password': 'unit-password'}, {'X-Mimi-CSRF': '1'})
    assert status == 200
    bearer = {'Authorization': 'Bearer '+session['token'], 'X-Mimi-CSRF': '1'}
    assert send('POST', '/api/remote/devices/revoke', {'token_id': session['token_id']}, {**bearer, 'Origin': 'https://evil.invalid'})[0] == 403
    assert send('POST', '/api/remote/devices/revoke', {'token_id': session['token_id']}, {'Cookie': 'ui26_remote_session='+session['token'], 'X-Mimi-CSRF': '1'})[0] == 403
    assert send('POST', '/api/remote/devices/revoke', {'token_id': session['token_id']}, bearer)[0] == 200
    assert send('GET', '/api/remote/devices', extra=bearer)[0] == 401


def test_live_factory_pairing_uses_current_host_scope_and_grants(tmp_path):
    """Factory wiring unit: bridge/host composition mocked; no native acceptance."""
    from server.live_factory import build
    for name in ('password', 'issuer', 'bearer'):
        path = tmp_path/name
        path.write_text('unit-only-' + 'x'*40)
        path.chmod(0o600)
    facts = dict(authenticated=True, principal='actual-owner', profile='actual-core-profile',
                 allowed_sessions=['existing-owned'], allowed_seats=['mimi'])
    seen = []
    app = App(services={'mimi_profiles': SimpleNamespace(services={}, ports={}),
        'ui26.identity_for': lambda selector: seen.append(selector) or dict(facts)})
    cfg = dict(principal=facts['principal'], core_profile=facts['profile'],
        browser_token_file=str(tmp_path/'password'), issuer_id='unit-issuer',
        issuer_key_file=str(tmp_path/'issuer'), config_revision='unit', bindings={'mimi': 'default'},
        profiles={name: {'origin': 'http://127.0.0.1:1', 'bearer_file': str(tmp_path/'bearer')}
                  for name in ('default', 'ai-daily')}, core_turn_socket=str(tmp_path/'turn'),
        native_lineage_socket=str(tmp_path/'lineage'), native_uid=os.getuid())
    class Bridge:
        async def close(self):
            pass
    async def bridge(*args, **kwargs):
        return Bridge()
    with patch('server.shared.ui26_host.create_application', return_value=app), patch('deploy.hermes.ui26_connections_bridge.socket_path'), patch('deploy.hermes.ui26_native_turn.LineageVerifierPort'), patch('deploy.mimi_cli.ui26_host.start_native_turn_bridge', bridge):
        result, cleanup = build(Mock(), FRONTEND, tmp_path, config=cfg)
        try:
            assert result is app
            resolve = app.services['remote_identity_for']
            pair_owner = app.services['remote_principal']
            assert pair_owner('wrong') is None
            assert pair_owner((tmp_path/'password').read_text()) == facts
            assert resolve('forged', facts['profile']) is None
            facts['allowed_sessions'] = ['new-owned']
            assert resolve(facts['principal'], facts['profile'])['allowed_sessions'] == ['new-owned']
            assert seen and set(seen) == {'live-owner'}
        finally:
            cleanup()
