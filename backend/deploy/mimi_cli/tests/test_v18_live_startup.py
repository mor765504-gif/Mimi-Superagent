"""Fresh configured CLI startup and real loopback authentication regression.

Requires the complete installed Mimi runtime interpreter, host Node.js, and
MIMI_KERNEL_ARCHIVE pointing to the pinned local archive. Without an archive this
check is SKIPPED (not runtime acceptance); it never downloads one in offline CI.
Run with the installed interpreter via runpy, or pytest in a complete runtime.
No model calls are made; this proves local startup/auth, not provider acceptance.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from unittest import SkipTest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[3]
# Paired releases place this test in backend/deploy and frontend beside backend.
PRODUCT_ROOT = ROOT.parent if ROOT.name == 'backend' else ROOT
FRONTEND = PRODUCT_ROOT / 'frontend'


def test_fresh_configured_cli_startup_and_authentication():
    archive = os.environ.get('MIMI_KERNEL_ARCHIVE')
    if not archive:
        raise SkipTest('NOT_RUN: set MIMI_KERNEL_ARCHIVE to the pinned local archive '
                       'and run under the complete installed Mimi runtime interpreter')
    archive = Path(archive).expanduser().resolve(strict=True)
    assert archive.is_file(), 'MIMI_KERNEL_ARCHIVE must be a local archive file'
    # Discover before replacing PATH; retain only Node's binary directory and
    # the system defaults, never the host's entire environment or search path.
    node = shutil.which('node')
    assert node is not None, 'full-runtime prerequisite missing: host Node.js'
    node_directory = str(Path(node).resolve(strict=True).parent)
    with tempfile.TemporaryDirectory(prefix='v18-live-') as directory:
        base = Path(directory).resolve()
        base.chmod(0o700)
        home = base / 'home'
        home.mkdir(mode=0o700)
        workspace = base / 'workspace'
        workspace.mkdir(mode=0o700)
        state, config = base / 'state', base / 'config.json'
        # Deliberately do not inherit host credentials, auth/config or proxy env.
        env = dict(PATH=os.pathsep.join((node_directory, os.defpath)),
                   HOME=str(home), TMPDIR=str(base),
                   PYTHONDONTWRITEBYTECODE='1', TIRITH_ENABLED='false',
                   PYTHONPATH=os.pathsep.join(map(str, (ROOT, ROOT / 'core', FRONTEND))),
                   HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1')
        env['MIMI_KERNEL_ARCHIVE'] = str(archive)
        args = ['--state-root', str(state), '--frontend-root', str(FRONTEND),
                '--config', str(config)]
        setup_code = (
            'import os,sys; from pathlib import Path; '
            'from deploy.mimi_cli import mimi_harness as h; '
            'h.ARCHIVE_URL=Path(os.environ["MIMI_KERNEL_ARCHIVE"]).as_uri(); '
            'sys.exit(h.main())'
        )
        setup = subprocess.run([sys.executable, '-c', setup_code, 'setup', *args],
                               env=env, cwd=base, capture_output=True, timeout=180)
        assert setup.returncode == 0, 'fresh setup failed (no runtime acceptance)'
        assert json.loads(setup.stdout)['setup'] == 'complete'
        # Configure with a synthetic, unusable provider value in the private home.
        # This value never leaves loopback and is not evidence of inference.
        configure = (
            'import sys; from deploy.mimi_cli.mimi_onboarding import Onboarding; '
            'Onboarding(sys.argv[1],sys.argv[2]).configure(dict('
            'provider="openai",model="startup-test",credential="test-only-not-a-key",'
            'workspace=sys.argv[3]))'
        )
        result = subprocess.run([sys.executable, '-c', configure, str(state),
                                 str(config), str(workspace)], env=env, cwd=base,
                                capture_output=True, timeout=30)
        assert result.returncode == 0, 'isolated onboarding failed'
        saved = json.loads(config.read_text())
        saved['ai_daily_feed'] = 'disabled'
        config.write_text(json.dumps(saved))
        # A startup child may bind loopback/Unix sockets only. Block every remote
        # connection before importing product code, including native subprocesses.
        guard = base / 'guard'
        guard.mkdir(mode=0o700)
        (guard / 'sitecustomize.py').write_text('''
import socket
def guard(event, args):
    if event in ('socket.connect', 'socket.bind'):
        sock, address = args[:2]
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            if address[0] not in ('127.0.0.1', '::1', 'localhost'):
                raise PermissionError('startup regression permits loopback only')
import sys
sys.addaudithook(guard)
''')
        env['PYTHONPATH'] = str(guard) + os.pathsep + env['PYTHONPATH']
        log_path = base / 'startup.log'
        with log_path.open('w+') as log:
            process = subprocess.Popen(
                [sys.executable, '-m', 'deploy.mimi_cli.mimi_harness', 'start',
                 *args, '--port', '0'], env=env, cwd=base, stdout=log,
                stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 120
                url = None
                while time.monotonic() < deadline:
                    content = log_path.read_text()
                    match = re.search(r'Mimi runtime: (http://127\.0\.0\.1:\d+)', content)
                    if match:
                        url = match.group(1)
                        break
                    if process.poll() is not None:
                        if 'ImportError' in content and 'ScopedFeed' in content:
                            raise AssertionError('configured startup ImportError: ScopedFeed')
                        raise AssertionError('configured startup exited before readiness')
                    time.sleep(0.1)
                assert url is not None, 'configured startup readiness timeout'
                opener = build_opener(ProxyHandler({}))

                def call(path, body=None, cookie=None, origin=None):
                    headers = {}
                    if body is not None:
                        headers['Content-Type'] = 'application/json'
                    if cookie is not None:
                        headers['Cookie'] = cookie
                    if origin is not None:
                        headers['Origin'] = origin
                    request = Request(url + path, headers=headers,
                                      data=json.dumps(body).encode() if body is not None else None)
                    try:
                        response = opener.open(request, timeout=10)
                    except HTTPError as error:
                        response = error
                    with response:
                        return response.code, json.load(response), response.headers

                code, context, _ = call('/api/context')
                assert code == 200 and context['auth']['authenticated'] is False
                assert context['fixture'] is False
                protected = '/api/features/mimi_profiles/bindings'
                assert call(protected)[0] == 401
                assert call('/api/context', cookie='ui26_session=forged')[1]['auth']['authenticated'] is False
                assert call(protected, cookie='ui26_session=forged')[0] == 401
                assert call('/api/local-login', {'password': 'wrong'}, origin=url)[0] == 401
                password = (state / 'authority' / 'local-password').read_text().strip()
                assert call('/api/local-login', {'password': password}, origin='https://invalid.example')[0] == 403
                code, body, headers = call('/api/local-login', {'password': password}, origin=url)
                assert code == 200 and body['ok'] is True
                cookie = headers['Set-Cookie'].split(';')[0]
                assert 'HttpOnly' in headers['Set-Cookie'] and 'SameSite=Strict' in headers['Set-Cookie']
                code, context, _ = call('/api/context', cookie=cookie)
                assert code == 200 and context['auth']['authenticated'] is True
                assert context['auth']['principal'] == 'owner'
                assert call(protected, cookie=cookie)[0] == 200
                assert call(protected)[0] == 401
                print('LIVE_STARTUP: setup=complete context=200 anonymous=false '
                      'forged=401 wrong_password=401 cross_origin=403 login=200 '
                      'authenticated=true principal=owner protected=200 removed_cookie=401')
            finally:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
            assert process.returncode == 0, 'configured runtime did not shut down cleanly'
