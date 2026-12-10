import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from deploy.mimi_cli.mimi_onboarding import Onboarding

BACKEND = Path(__file__).resolve().parents[3]
PRODUCT = BACKEND.parent if BACKEND.name == 'backend' else BACKEND
FRONTEND = Path(os.environ.get('MIMI_TEST_FRONTEND_ROOT', str(PRODUCT/'frontend')))


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
    headers = dict(headers or {})
    if body is not None:
        body = json.dumps(body).encode()
        headers['Content-Type'] = 'application/json'
    conn.request(method, path, body, headers)
    r = conn.getresponse(); result = (r.status, dict(r.getheaders()), r.read())
    conn.close()
    return result


def test_actual_cli_setup_http_and_persistence(tmp_path):
    tmp_path.chmod(0o700)
    authority = tmp_path / 'authority'; authority.mkdir(mode=0o700)
    password = authority / 'local-password'; password.write_text('local-password-test'); password.chmod(0o600)
    (tmp_path / 'mimi-setup.json').write_text('{}')
    cfg = tmp_path / 'config.json'; cfg.write_text(json.dumps(dict(version=1, model='', provider='', provider_key_file='', workspace=''))); cfg.chmod(0o600)
    workspace = tmp_path / 'workspace'; workspace.mkdir()
    env = dict(os.environ, PYTHONPATH=str(BACKEND) + os.pathsep + str(BACKEND / 'core'), MIMI_HARNESS_BACKEND='hermes')
    process = subprocess.Popen([sys.executable, '-m', 'deploy.mimi_cli.mimi_harness', 'start', '--state-root', str(tmp_path), '--frontend-root', str(FRONTEND), '--config', str(cfg), '--port', '18264'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:
                pytest.fail('CLI exited before serving: ' + process.stderr.read())
            try:
                status, _, page = request(18264, 'GET', '/')
                break
            except OSError:
                time.sleep(.05)
        else:
            pytest.fail('CLI did not bind')
        assert status == 200 and b'First-time setup' in page
        origin = {'Origin': 'http://127.0.0.1:18264'}
        value = dict(model='m', provider='p', credential='super-secret-test', workspace=str(workspace))
        assert request(18264, 'GET', '/', headers={'Host': 'attacker.example'})[0] == 403
        assert request(18264, 'POST', '/api/setup/login', {'password': 'local-password-test'}, {'Origin': 'http://evil.example'})[0] == 403
        assert request(18264, 'POST', '/api/setup/login', {'password': 'local-password-test'}, {'Origin': 'http://localhost:18264'})[0] == 403
        assert request(18264, 'POST', '/api/setup/configure', value, origin)[0] == 401
        assert request(18264, 'POST', '/api/setup/login', {'password': 'wrong'}, origin)[0] == 401
        status, headers, body = request(18264, 'POST', '/api/setup/login', {'password': 'local-password-test'}, origin)
        assert status == 200 and 'HttpOnly' in headers['Set-Cookie'] and 'SameSite=Strict' in headers['Set-Cookie']
        auth = dict(origin, Cookie=headers['Set-Cookie'].split(';')[0])
        assert request(18264, 'POST', '/api/setup/configure', dict(value, workspace='/missing/path'), auth)[0] == 400
        status, _, body = request(18264, 'POST', '/api/setup/configure', value, auth)
        assert status == 200 and b'super-secret-test' not in body
        assert json.loads(body) == {'configured': True, 'runtime_ready': False, 'next': 'relaunch'}
        assert Onboarding(tmp_path, cfg).status()['configured']
        assert b'super-secret-test' not in cfg.read_bytes()
    finally:
        process.send_signal(signal.SIGTERM)
        out, err = process.communicate(timeout=10)
    assert process.returncode == 0
    assert 'super-secret-test' not in out + err and 'local-password-test' not in out + err


def test_configured_runtime_seam_and_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv('MIMI_HARNESS_BACKEND', 'hermes')
    import types
    from deploy.mimi_cli import mimi_harness
    from server import app as server_app
    tmp_path.chmod(0o700); (tmp_path / 'authority').mkdir(); (tmp_path / 'mimi-setup.json').write_text('{}')
    cfg = tmp_path / 'config.json'; cfg.write_text('{"version":1,"model":"","provider":"","provider_key_file":"","workspace":""}'); cfg.chmod(0o600)
    Onboarding(tmp_path, cfg).configure(dict(model='m', provider='p', credential='secret', workspace=str(tmp_path)))
    calls = []
    class Runtime:
        def __init__(self, **kwargs): calls.append(('init', kwargs))
        def start(self): calls.append('start'); return object()
        def close(self): calls.append('close')
    class Server:
        server_port = 18264
        def serve_forever(self): calls.append('serve'); raise KeyboardInterrupt
        def server_close(self): calls.append('server_close')
    monkeypatch.setitem(sys.modules, 'deploy.mimi_cli.mimi_product_runtime', types.SimpleNamespace(ProductRuntime=Runtime))
    monkeypatch.setattr(server_app, 'create_server', lambda app, port: Server())
    assert mimi_harness.start(tmp_path, FRONTEND, cfg, 18264) == 0
    assert calls[0][0] == 'init' and calls[1:] == ['start', 'serve', 'server_close', 'close']
