"""Release-entry configuration and real local startup; no provider inference."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

from deploy.mimi_cli import mimi_harness
from deploy.mimi_cli.mimi_onboarding import Onboarding
from deploy.mimi_cli.mimi_product_runtime import genui_flags
from deploy.mimi_cli.tests.native_source import required_source

BACKEND = Path(__file__).resolve().parents[3]
PRODUCT = BACKEND.parent if BACKEND.name == 'backend' else BACKEND
FRONTEND = Path(os.environ.get('MIMI_TEST_FRONTEND_ROOT', str(PRODUCT / 'frontend')))
KEYS = ('incremental_rendering', 'local_streaming_interaction', 'motion')
ENABLED = dict.fromkeys(KEYS, True)
DISABLED = dict.fromkeys(KEYS, False)


@pytest.fixture(scope='module')
def generated():
    # Use the existing exact pinned-source fixture and real archive digest gate.
    source = required_source()
    archive = os.environ.get('MIMI_KERNEL_ARCHIVE')
    with tempfile.TemporaryDirectory(prefix='mge-', dir='/tmp') as directory:
        root = Path(directory).resolve(); root.chmod(0o700)
        config = root / 'product.json'
        with pytest.MonkeyPatch.context() as patch:
            if archive:
                patch.setattr(mimi_harness, 'ARCHIVE_URL', Path(archive).resolve(strict=True).as_uri())
            result = mimi_harness.setup(root, FRONTEND, config, source)
        assert result['setup'] == 'complete'
        yield root, config


def test_fresh_setup_enables_adopted_release_and_refuses_overwrite(generated):
    root, config = generated
    saved = json.loads(config.read_text())
    assert saved['genui_flags'] == ENABLED
    assert genui_flags(saved) == ENABLED
    assert saved['provider'] == 'deepseek' and saved['model'] == 'deepseek-flash'
    assert saved['provider_key_file'] == ''
    assert saved['provider_route'] == {'kind': 'official', 'profiles': ['default', 'ai-daily']}
    assert config.stat().st_mode & 0o077 == 0
    before = config.read_bytes()
    with pytest.raises(ValueError, match='setup_destination_exists_use_status'):
        mimi_harness.setup(root, FRONTEND, config, None)
    assert config.read_bytes() == before


@pytest.mark.parametrize('flags,expected', [
    (None, DISABLED), ({}, DISABLED), (DISABLED, DISABLED),
    ({'motion': True, 'incremental_rendering': 1, 'local_streaming_interaction': 'true'},
     dict(DISABLED, motion=True)), (ENABLED, ENABLED),
])
def test_legacy_parser_semantics(flags, expected):
    config = {} if flags is None else {'genui_flags': flags}
    assert genui_flags(config) == expected


@pytest.mark.parametrize('flags', [None, [], False, 'true'])
def test_invalid_flag_envelope_still_refuses(flags):
    with pytest.raises(ValueError, match='genui_flags_must_be_object'):
        genui_flags({'genui_flags': flags})


_START = r'''
import json, os, pathlib, threading, urllib.request
import httpx
from deploy.mimi_cli import mimi_harness
from server import app as server_app
root = pathlib.Path(os.environ['GENUI_ENTRY_STATE'])
config = root/'product.json'
before = config.read_bytes()
expected = json.loads(os.environ['GENUI_ENTRY_EXPECTED'])
original = server_app.create_server
# No inference or external provider transport is part of this test.
httpx.Client.send = lambda *a, **k: (_ for _ in ()).throw(AssertionError('external provider forbidden'))
def create(app, port):
    assert app.services['genui_flags'] == expected
    server = original(app, port)
    serve = server.serve_forever
    def check():
        thread = threading.Thread(target=serve, daemon=True); thread.start()
        try:
            url = 'http://127.0.0.1:'+str(server.server_port)
            password = (root/'authority/local-password').read_text().strip()
            req = urllib.request.Request(url+'/api/local-login', data=json.dumps({'password':password}).encode(),
                headers={'Content-Type':'application/json', 'Origin':url})
            with urllib.request.urlopen(req, timeout=10) as response:
                cookie = response.headers['Set-Cookie'].split(';')[0]
            with urllib.request.urlopen(urllib.request.Request(url+'/api/context', headers={'Cookie':cookie}), timeout=10) as response:
                context = json.load(response)
            assert context['genui_flags'] == expected, context
            assert context['fixture'] is False
            assert context['auth']['authenticated'] is True
            assert config.read_bytes() == before
            print('REAL START CONTEXT '+json.dumps(context['genui_flags']), flush=True)
        finally:
            server.shutdown(); thread.join(timeout=10)
            assert not thread.is_alive()
        raise KeyboardInterrupt
    server.serve_forever = check
    return server
server_app.create_server = create
assert mimi_harness.start(root, os.environ['MIMI_TEST_FRONTEND_ROOT'], config, 0) == 0
assert config.read_bytes() == before
print('CONFIG UNCHANGED; RUNTIME CLOSED', flush=True)
'''


@pytest.mark.parametrize('mode', ['fresh', 'disabled', 'legacy', 'partial'])
def test_onboarding_and_ordinary_start_forward_flags(generated, mode):
    prepared, generated_config = generated
    with tempfile.TemporaryDirectory(prefix='mgs-', dir='/tmp') as directory:
        root = Path(directory).resolve(); root.chmod(0o700)
        for name in ('kernel', 'native-tools'):
            (root/name).symlink_to(prepared/name, target_is_directory=True)
        (root/'mimi-setup.json').write_bytes((prepared/'mimi-setup.json').read_bytes())
        (root/'mimi-setup.json').chmod(0o600)
        authority = root/'authority'; authority.mkdir(mode=0o700)
        for name in ('issuer.key', 'local-password', 'native-bearer'):
            path = authority/name; path.write_text('synthetic-'+name+'-'+'x'*40); path.chmod(0o600)
        saved = json.loads(generated_config.read_text())
        if mode == 'disabled': saved['genui_flags'] = DISABLED
        elif mode == 'legacy': saved.pop('genui_flags')
        elif mode == 'partial': saved['genui_flags'] = {'motion': True}
        config = root/'product.json'; config.write_text(json.dumps(saved)); config.chmod(0o600)
        service = Onboarding(root, config)
        service.configure(dict(model='test-model', provider='openai', credential='synthetic-test-only', workspace=str(root)))
        configured = json.loads(config.read_text())
        assert configured.get('genui_flags') == saved.get('genui_flags')
        service.update(dict(model='test-model', provider='openai', credential='', workspace=str(root)))
        assert json.loads(config.read_text()).get('genui_flags') == saved.get('genui_flags')
        expected = ENABLED if mode == 'fresh' else dict(DISABLED, motion=mode == 'partial')
        env = dict(os.environ, GENUI_ENTRY_STATE=str(root), GENUI_ENTRY_EXPECTED=json.dumps(expected),
                   PYTHONDONTWRITEBYTECODE='1', TIRITH_ENABLED='false',
                   MIMI_TEST_FRONTEND_ROOT=str(FRONTEND))
        result = subprocess.run([sys.executable, '-c', _START], env=env, text=True,
                                capture_output=True, timeout=120)
        assert result.returncode == 0, result.stdout+'\n'+result.stderr
        assert 'REAL START CONTEXT' in result.stdout
        assert 'CONFIG UNCHANGED; RUNTIME CLOSED' in result.stdout
        assert 'Task was destroyed but it is pending' not in result.stderr
