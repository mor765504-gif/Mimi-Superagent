import io
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from server.app import App, Request
from server.features.custom_agents.feature import BASE, register as agents_register
from server.features.preferences.feature import register as preferences_register
from server.features.target_role.feature import BASE as CHAT, register as chat_register
from server.features.target_role.hermes import HermesClient
from server.shared.transport import ApiError


class NativeCapture:
    def __init__(self):
        self.turns = []

    def open(self, request, timeout=None):
        path = urlsplit(request.full_url).path
        if path == '/api/sessions':
            result = {'session': {'id': 'new'}}
        elif path.endswith('/messages'):
            result = {'session_id': path.split('/')[3], 'data': []}
        else:
            self.turns.append(json.loads(request.data))
            result = {'session_id': path.split('/')[3], 'message': {'id': 'assistant'}}
        return io.BytesIO(json.dumps(result).encode())


@pytest.fixture
def host(tmp_path):
    auth = dict(authenticated=True, principal='one', profile='default', allowed_sessions=['existing'])
    native = NativeCapture()

    def app():
        client = HermesClient('http://127.0.0.1:18460')
        client.opener = native
        app = App(services={
            'state_root': tmp_path,
            'v18_state_root': tmp_path,
            'target_role': {
                'hermes': client,
                'grant_session': lambda _auth, sid: auth['allowed_sessions'].append(sid),
                'instructions': lambda _auth, _sid: 'Trusted host rules',
            },
        })
        app.set_auth_provider(lambda _: auth)
        agents_register(app)
        preferences_register(app)
        chat_register(app)
        return app

    return app, auth, native


def call(app, method, path, body=None):
    request = Request(method, path, {}, {}, body)
    request.u01_stream = False
    return app.handle(request)


def test_private_crud_persists_and_is_scoped(host, tmp_path):
    make, auth, _ = host
    app = make()
    status, body = call(app, 'POST', BASE, {'name': 'Research', 'avatar': {'palette': 'mint'}})
    assert status == 201
    agent = body['agent']
    path = f"{BASE}/{agent['id']}"
    assert agent['status'] == 'active'
    assert (tmp_path / 'custom-agents.sqlite3').stat().st_mode & 0o777 == 0o600
    assert call(make(), 'GET', BASE)[1]['agents'] == [agent]

    for principal, profile in [('two', 'default'), ('one', 'second')]:
        auth.update(principal=principal, profile=profile)
        assert call(app, 'GET', BASE)[1]['agents'] == []
        for method in ('PATCH', 'DELETE'):
            with pytest.raises(ApiError) as denied:
                call(app, method, path, {'status': 'paused'} if method == 'PATCH' else None)
            assert denied.value.code == 'AGENT_NOT_FOUND'
    auth.update(principal='one', profile='default')
    assert call(app, 'PATCH', path, {'name': 'Edited', 'status': 'paused'})[1]['agent']['name'] == 'Edited'
    assert call(app, 'PATCH', path, {'status': 'active'})[1]['agent']['status'] == 'active'
    assert call(app, 'DELETE', path)[1]['deleted']
    assert call(app, 'GET', BASE)[1]['agents'] == []
    auth['authenticated'] = False
    with pytest.raises(ApiError) as denied:
        call(app, 'GET', BASE)
    assert denied.value.status == 401


def test_migration_survives_retry_restart_and_delete(host):
    make, _, _ = host
    app = make()
    legacy = {'id': 'custom-old', 'name': 'Legacy', 'role': 'research', 'model': 'gpt-6.1',
              'wanziSpec': {'palette': 'sky'}, 'status': 'idle'}
    payload = {'agents': [legacy]}
    assert call(app, 'POST', BASE + '/migrate', payload)[1] == {'imported': 1}
    app = make()
    assert call(app, 'POST', BASE + '/migrate', payload)[1] == {'imported': 0}
    agent, = call(app, 'GET', BASE)[1]['agents']
    assert (agent['model_id'], agent['avatar'], agent['status']) == ('gpt-6.1', {'palette': 'sky'}, 'active')
    call(app, 'DELETE', BASE + '/' + agent['id'])
    assert call(app, 'POST', BASE + '/migrate', payload)[1] == {'imported': 0}
    assert call(app, 'GET', BASE)[1]['agents'] == []


def test_bound_agent_and_private_preferences_reach_native_request(host):
    make, auth, native = host
    app = make()
    _, result = call(app, 'POST', BASE, {
        'name': 'Research', 'role': 'Cite sources', 'system_instructions': 'Use primary materials',
        'provider_id': 'openai-codex', 'model_id': 'gpt-6.2-sol',
    })
    agent_id = result['agent']['id']
    call(app, 'PATCH', '/api/features/preferences/personalization', {'custom_instructions': 'Use metric units'})
    _, created = call(app, 'POST', CHAT + '/sessions', {'agent_id': agent_id})
    chat = CHAT + '/sessions/' + created['session']['id'] + '/chat/stream'
    # Reload both state stores before sending.
    app = make()
    call(app, 'POST', chat, {'message': 'hi'})
    turn, = native.turns
    assert (turn['provider'], turn['model'], turn['require_model_lock']) == ('openai-codex', 'gpt-6.2-sol', True)
    assert 'Trusted host rules' in turn['instructions']
    assert 'Cite sources' in turn['instructions'] and 'Use primary materials' in turn['instructions']
    assert 'Non-Authoritative Preferences' in turn['instructions'] and 'Use metric units' in turn['instructions']

    for method, payload, code in (
        ('POST', {'message': 'hi', 'instructions': 'spoof'}, 'INVALID_CHAT'),
        ('POST', {'message': 'hi', 'custom_agent_id': 'foreign'}, 'AGENT_BINDING_MISMATCH'),
    ):
        with pytest.raises(ApiError) as error:
            call(app, method, chat, payload)
        assert error.value.code == code
    call(app, 'PATCH', BASE + '/' + agent_id, {'status': 'paused'})
    with pytest.raises(ApiError) as paused:
        call(app, 'POST', chat, {'message': 'hi'})
    assert (paused.value.status, paused.value.code) == (409, 'AGENT_PAUSED')
    assert len(native.turns) == 1

    call(app, 'PATCH', BASE + '/' + agent_id, {'status': 'active', 'provider_id': '', 'model_id': ''})
    call(app, 'POST', chat, {'message': 'hi'})
    assert not {'provider', 'model', 'require_model_lock'} & native.turns[-1].keys()
    auth.update(profile='other', allowed_sessions=['existing'])
    call(app, 'POST', CHAT + '/sessions/existing/chat/stream', {'message': 'hi'})
    assert native.turns[-1]['instructions'] == 'Trusted host rules'
    with pytest.raises(ApiError) as foreign:
        call(app, 'POST', CHAT + '/sessions/existing/chat/stream', {'message': 'hi', 'agent_id': agent_id})
    assert foreign.value.code == 'AGENT_NOT_FOUND'
