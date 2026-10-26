"""Actual paired GU dependencies, with synthetic native history/send leaves only.

This does not replace or patch the original U13/U14 suites. It isolates dependency
setup from their older unbound-message fixtures; no external request is made.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert Path(module.__file__).resolve() == path.resolve()
    return module


lab = Path(os.environ['UI26_LAB_ROOT']).resolve()
u13 = Path(os.environ['UI26_U13_ROOT']).resolve()
i0 = Path(os.environ['UI26_I0_ROOT']).resolve()
backend = Path(os.environ['A18_BACKEND']).resolve()
assert (u13/'.local/backend').resolve() == backend
sys.path[:0] = [str(backend/'core'), str(i0)]
from assisthub_core.store import Store
from assisthub_core import contracts
from assisthub_core.chat_feedback import HermesMessageAuthorizer
from server.app import App, Request
from server.shared.transport import ApiError
blocks = load('paired_blocks', u13/'.local/backend/deploy/hermes/ui26_blocks.py')
actions = load('paired_actions', backend/'deploy/hermes/ui26_actions.py')
mount = load('paired_actions_mount', lab/'server/features/gu_actions/feature.py')
renderer = blocks.NativeRenderer(u13/'web/shared/genui/validate.mjs')
assert renderer.call({'operation': 'catalog'})['catalog_version']
identity = dict(authenticated=True, principal='fixture-owner', profile='private', allowed_sessions=['s'])
history_calls, send_calls = [], []


class NativeHistoryFixture:
    def request(self, service, path):
        assert service == 'hermes' and path == '/api/sessions/s/messages?limit=500&offset=0&order=oldest'
        history_calls.append(path)
        return dict(session_id='s', data=[dict(id='native-1', session_id='s', role='assistant')])


def native_send_fixture(method, path, body, *, identity):
    assert method == 'POST' and path == '/api/sessions/s/chat'
    assert set(body) == {'message'} and 'Use 4' in body['message']
    assert identity['principal'] == 'fixture-owner'
    send_calls.append(body)
    return dict(object='hermes.session.chat.completion', session_id='s', message=dict(role='assistant', content='fixture reply'))


with tempfile.TemporaryDirectory(prefix='a18-pair-') as directory:
    root = Path(directory)
    with Store(root/'core.db', root/'blobs') as store:
        assert store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0] == str(contracts.SCHEMA_VERSION)
        repo = blocks.CoreBlockRepository(store, renderer, HermesMessageAuthorizer(NativeHistoryFixture()))
        content = '```mimi-ui\n<Card><Slider name="h" value="2"/><Button turn="Use {h}">Go</Button></Card>\n```'
        for seq, (name, extra) in enumerate([('assistant.completed', {'content': content}), ('run.completed', {})], 1):
            pending = repo.observe(dict(name=name, payload=dict(session_id='s', message_id='wire', run_id='r', seq=seq, **extra)), identity)
        assert pending['message_id'] is None and not pending['blocks'][0]['actions_enabled']
        assert repo.get('s', 'wire', identity) is None
        bound = repo.observe(dict(name='chat:identity', payload=dict(session_id='s', origin_session_id='s', run_id='r', stream_message_id='wire', message_id='native-1', native_identity='verified')), identity)
        assert bound['blocks'][0]['actions_enabled'] is True
        updated = repo.control(dict(session_id='s', message_id='native-1', block_id='ui_0', name='h', value=4, expected_version=0), identity)
        assert updated['blocks'][0]['state']['h'] == 4
        key = next(k for k, value in updated['blocks'][0]['actions'].items() if value.get('turn') is not None)
        service = actions.CoreActionService(store, repo, actions.NativeSessionSender(native_send_fixture))
        app = App(root=i0, services={'gu_actions': service})
        app.set_auth_provider(lambda request: identity)
        mount.register(app)
        payload = dict(kind='turn', session_id='s', message_id='native-1', block_id='ui_0', action_key=key, request_key='fixture-request', state_revision=1)
        for _ in range(2):
            status, result = app.handle(Request('POST', '/api/features/gu_actions/turns', {}, {}, json=payload))
            assert status == 200 and result['status'] == 'accepted'
        assert len(send_calls) == 1
        try:
            app.handle(Request('POST', '/api/features/gu_actions/turns', {}, {}, json={**payload, 'principal': 'forged'}))
        except ApiError as error:
            assert error.code == 'INVALID_ACTION'
        else:
            raise AssertionError('client identity accepted')
        assert store.conn.execute('SELECT count(*) FROM ui26_gu_actions').fetchone()[0] == 1
        assert store.conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
print(json.dumps(dict(status='PASS', boundary='actual current Store, validator, repository, authorizer and mount; synthetic native history and send leaves; no outbound', node=subprocess.check_output([renderer.node, '--version'], text=True).strip(), lab=str(lab), backend=str(backend), validator=str(renderer.script), history_calls=len(history_calls), send_calls=len(send_calls))))
