"""Offline HTTP admission + native Hermes API session binding + real travel turns."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from adapters.mimi_desk import ingress

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = Path.home() / 'Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017'
sys.path.insert(0, str(SNAPSHOT))
sys.path.insert(0, str(ROOT / 'core'))


class DelegatedIngressTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(patch.stopall)
        root = Path(self.tmp.name)
        patch.dict(os.environ, {'HERMES_HOME': str(root / 'hermes')}).start()
        from aiohttp import web
        from gateway.platforms.api_server import APIServerAdapter
        from assisthub_core.store import Store
        from assisthub_core.travel.service import TravelService
        store = Store(root/'db', root/'blobs')
        self.addCleanup(store.close)
        from core.tests.test_travel_contracts import NOW
        self.travel = TravelService(store, 'test-owner', 'test-dm', clock=lambda: NOW, allow_synthetic=True)
        self.client = SimpleNamespace(travel=self.travel.call)
        spec = importlib.util.spec_from_file_location('delegated_frugal',
            ROOT/'deploy/hermes/plugins/frugal_ingress/__init__.py')
        self.plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.plugin)
        self.plugin.client = lambda: self.client
        self.adapter = object.__new__(APIServerAdapter)
        fixture = 'default-prof' + 'ile-test-key'
        self.adapter._api_key = fixture
        self.app = web.Application()
        factories = []
        ctx = SimpleNamespace(register_hook=lambda *a: None,
            register_platform_handler=lambda platform, factory: factories.append((platform, factory)))
        ingress.register(ctx)
        self.assertEqual([p for p, _ in factories], ['api_server'],
                         'default ingress must install the HTTP trust bridge')
        factories[0][1](self.app, self.adapter)
        self.source = dict(platform='wecom', profile='default', chat_type='dm',
            user_id='test-owner', chat_id='test-dm', message_id='event-one', session_id='desk-session')
        self.body = {'stream': False, 'messages': [
            {'role': 'system', 'content': 'Desk delegation request: test-unique-id'},
            {'role': 'user', 'content': '/card button {"invalid":"action"}'}],
            'metadata': {'mimi_desk_source': self.source}}
        self.secrets = {'API_SERVER_KEY': 'frugal-profile-test-key',
                        'ASSISTHUB_WECOM_OWNER_USERID': 'test-owner'}
        patch('agent.secret_scope.get_secret', side_effect=lambda name, default=None: self.secrets.get(name, default)).start()
        patch('hermes_cli.auth.has_usable_secret', side_effect=lambda key, **kw: len(key) >= 16).start()
        self.called = []
        self.gates = []

    async def dispatch(self, key='frugal-profile-test-key', peer='127.0.0.1', body=None):
        from aiohttp import web
        from aiohttp.test_utils import make_mocked_request
        from gateway.platforms.api_server import _api_request_profile
        body = self.body if body is None else body
        transport = SimpleNamespace(get_extra_info=lambda name: (peer, 12345) if name == 'peername' else None)
        headers = {} if key is None else {'Authorization': 'Bearer ' + key}
        request = make_mocked_request('POST', '/p/frugal/v1/chat/completions',
            headers=headers, transport=transport)
        request.json = AsyncMock(return_value=body)
        def conversation(**kwargs):
            who = self.plugin.identity()
            receipt = self.plugin.pre_llm_call(user_message=kwargs['user_message'])
            self.called.append((who, receipt))
            turn = self.client.travel('read_turn', who)
            if turn.get('action') and turn['action'].get('tool'):
                action = turn['action']
                self.gates.append(self.plugin.pre_tool_call(tool_name=action['tool'], args=action['arguments']))
            return {'final_response': 'accepted', 'completed': True}
        async def idempotent(req, payload, compute, **kwargs):
            return await compute(), None
        import contextlib
        self.adapter._profile_scope = lambda profile: contextlib.nullcontext()
        self.adapter._create_agent = lambda **kw: SimpleNamespace(
            run_conversation=conversation, session_id=kw['session_id'])
        self.adapter._finish_turn_result = lambda agent, result, sid, **kw: (result, {})
        self.adapter._shutdown_interruptible_agents = {}
        self.adapter._inflight_agent_runs = 0
        self.adapter._run_idempotent = idempotent
        self.adapter._max_concurrent_runs = 0
        self.adapter._pending_agent_requests = 0
        self.adapter._model_name = 'test-profile-model'
        self.adapter._draining_response = lambda: None
        self.adapter._select_request_route = lambda *a, **kw: (None, {}, None)
        handler = self.adapter._handle_chat_completions
        token = _api_request_profile.set('frugal')
        try:
            return await self.app.middlewares[-1](request, handler)
        finally:
            _api_request_profile.reset(token)

    async def test_authenticated_loopback_card_reaches_real_core_turn(self):
        response = await self.dispatch()
        self.assertEqual(response.status, 200)
        who, _ = self.called[0]
        from gateway.platforms.api_server import _derive_chat_session_id
        sid = _derive_chat_session_id(self.body['messages'][0]['content'], self.body['messages'][1]['content'])
        self.assertEqual(who, dict(sender_id='test-owner', chat_id='test-dm', message_id='event-one:' + sid))
        turn = self.client.travel('read_turn', who)
        material = self.client.travel('resolve_material', {'material_ref': turn['material_ref']})
        self.assertEqual(material['content'], self.body['messages'][1]['content'])
        # This deliberately invalid button reaches Core and is blocked by its existing validation.
        self.assertTrue(turn['blocked'])
        from adapters.mimi_desk.api_ingress import current_identity
        with self.assertRaises(ValueError):
            current_identity()  # no ambient or post-request authority

    async def test_same_source_turn_accepts_distinct_delegations_and_same_content_new_nonce(self):
        from gateway.platforms.api_server import APIServerAdapter
        from gateway import session_context
        from adapters.mimi_desk.api_ingress import current_identity
        identities = []
        for index, text in enumerate(('first task\n\nContext:\nfirst context',
                                      'second task\n\nContext:\nsecond context',
                                      'second task\n\nContext:\nsecond context')):
            body = json.loads(json.dumps(self.body))
            body['messages'][0]['content'] = 'Desk delegation request: nonce-%s' % index
            body['messages'][1]['content'] = text
            self.assertEqual((await self.dispatch(body=body)).status, 200)
            who, receipt = self.called[-1]
            self.assertIsNone(receipt, 'Core registration must not become frugal unavailable')
            identities.append(who)
            turn = self.client.travel('read_turn', who)
            material = self.client.travel('resolve_material', {'material_ref': turn['material_ref']})
            self.assertEqual(material['content'], text)
        self.assertEqual(len({who['message_id'] for who in identities}), 3)
        self.assertTrue(all(who['sender_id'] == 'test-owner' and who['chat_id'] == 'test-dm'
                            for who in identities))
        # Replaying an expired native session never recreates its HTTP authority.
        for who in identities:
            tokens = APIServerAdapter._bind_api_server_session(
                profile='frugal', session_id=who['message_id'].removeprefix('event-one:'))
            try:
                with self.assertRaises(ValueError):
                    current_identity()
                self.assertIn('不可用', self.plugin.pre_llm_call(user_message='replayed')['context'])
            finally:
                session_context.clear_session_vars(tokens)

    async def test_wrong_default_missing_and_unconfigured_keys_refused(self):
        for key in ('wrong-key', 'default-profile-test-key', None):
            with self.subTest(key=key):
                self.assertEqual((await self.dispatch(key=key)).status, 401)
        self.secrets['API_SERVER_KEY'] = ''
        self.assertEqual((await self.dispatch()).status, 401)
        self.assertEqual(self.called, [])

    async def test_nonloopback_and_missing_peer_refused(self):
        for peer in ('192.0.2.10', '0.0.0.0', '', None):
            with self.subTest(peer=peer):
                self.assertEqual((await self.dispatch(peer=peer)).status, 403)
        self.assertEqual(self.called, [])

    async def test_forged_owner_group_profile_or_continuation_refused(self):
        for field, value in (('user_id', 'stranger'), ('chat_type', 'group'), ('profile', 'wecom-office')):
            body = json.loads(json.dumps(self.body))
            body['metadata']['mimi_desk_source'][field] = value
            self.assertEqual((await self.dispatch(body=body)).status, 403)
        body = dict(self.body, stream=True)
        self.assertEqual((await self.dispatch(body=body)).status, 403)
        self.secrets.pop('ASSISTHUB_WECOM_OWNER_USERID')
        with patch.dict(os.environ, {'ASSISTHUB_WECOM_OWNER_USERID': 'test-owner'}):
            # A default/process value cannot fill a missing frugal secret scope.
            self.assertEqual((await self.dispatch()).status, 403)
        self.assertEqual(self.called, [])

    async def test_valid_card_action_is_accepted_and_arguments_authorized_by_core(self):
        from core.tests.travel_fixture import travel_write
        from core.tests.test_travel_contracts import query, offer
        snap = travel_write(self.client.travel, 'start_comparison',
            {'query': query(), 'request_key': 'initial'}, owner='test-owner', chat='test-dm')
        lease = self.client.travel('lease_job', snap)
        receipt = self.client.travel('record_provider_result', dict(lease,
            provider_id='synthetic_ota_a', status='success', offers=[offer()]))
        self.client.travel('finish_job', dict(lease, expected_revision=receipt['revision']))
        snap = self.client.travel('read_comparison', snap)
        buttons = next(iter(self.client.travel('create_actions', snap).values()))
        ref = next(b['action_ref'] for b in buttons if b['action'] == 'verify')
        self.body['messages'][1]['content'] = '/card button ' + json.dumps({'frugal_action_ref': ref})
        self.assertEqual((await self.dispatch()).status, 200)
        who, receipt = self.called[0]
        self.assertIn('Core', receipt['context'])
        turn = self.client.travel('read_turn', who)
        self.assertFalse(turn.get('blocked'))
        self.assertEqual(turn['action']['tool'], 'verify_flight_offer')
        self.assertEqual(self.gates[0]['action'], 'modify')
        self.assertTrue(self.client.travel('authorize_tool', dict(
            tool='verify_flight_offer', arguments=self.gates[0]['args']))['authorized'])

    async def test_other_frugal_api_surfaces_cannot_borrow_active_session(self):
        from aiohttp import web
        from aiohttp.test_utils import make_mocked_request
        from gateway.platforms.api_server import _api_request_profile
        token = _api_request_profile.set('frugal')
        try:
            for path in ('/p/frugal/v1/responses', '/p/frugal/api/sessions/known/chat', '/p/frugal/v1/runs'):
                request = make_mocked_request('POST', path)
                handler = AsyncMock(return_value=web.Response(text='would run'))
                response = await self.app.middlewares[-1](request, handler)
                self.assertEqual(response.status, 403)
                handler.assert_not_awaited()
        finally:
            _api_request_profile.reset(token)

    async def test_valid_card_with_schema18_fixture_without_core_migration(self):
        from assisthub_core import store as store_module
        from assisthub_core import contracts
        from assisthub_core.travel.service import TravelService
        from core.tests.test_travel_contracts import NOW
        root = Path(self.tmp.name) / 'schema18'
        # Build only the frozen v1..v18 fixture; never run v19 and never alter Core files.
        migrations = [(v, path) for v, path in store_module.MIGRATIONS if v <= 18]
        with patch.object(store_module, 'MIGRATIONS', migrations), patch.object(contracts, 'SCHEMA_VERSION', 18):
            store = store_module.Store(root/'db', root/'blobs')
        self.addCleanup(store.close)
        self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '18')
        self.assertIsNone(store.conn.execute("SELECT name FROM sqlite_master WHERE name='cases'").fetchone())
        self.travel = TravelService(store, 'test-owner', 'test-dm', clock=lambda: NOW, allow_synthetic=True)
        self.client = SimpleNamespace(travel=self.travel.call)
        await self.test_valid_card_action_is_accepted_and_arguments_authorized_by_core()
        self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '18')

    async def test_desk_http_wire_to_native_handler_and_frugal_turn(self):
        import http.client
        from http.server import BaseHTTPRequestHandler
        import socket
        import threading
        from adapters.mimi_desk.mcp_server import Desk
        loop = asyncio.get_running_loop()
        test = self
        threads = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                response = asyncio.run_coroutine_threadsafe(test.dispatch(
                    key=self.headers['Authorization'][7:], body=body), loop).result(timeout=5)
                self.send_response(response.status)
                self.send_header('Content-Length', str(len(response.body)))
                self.end_headers()
                self.wfile.write(response.body)
        def connect(connection):
            client, peer = socket.socketpair()
            client.settimeout(connection.timeout)
            connection.sock = client
            def run():
                with peer:
                    Handler(peer, ('socketpair', 0), None)
            thread = threading.Thread(target=run, daemon=True)
            threads.append(thread)
            thread.start()
        key = Path(self.tmp.name) / 'frugal.key'
        key.write_text(self.secrets['API_SERVER_KEY'])
        key.chmod(0o600)
        desk = Desk({'timeout': 5, 'listener': {'host': '127.0.0.1', 'port': 8642},
                     'profiles': {'frugal': {'key_file': str(key)}}})
        with patch.object(http.client.HTTPConnection, 'connect', connect):
            result = await asyncio.to_thread(desk.call_tool, 'ask_frugal', {
                'task': self.body['messages'][1]['content'], '_desk_session': self.source})
        for thread in threads:
            await asyncio.to_thread(thread.join, 1)
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(self.called[0][0]['sender_id'], self.source['user_id'])
        turn = self.client.travel('read_turn', self.called[0][0])
        material = self.client.travel('resolve_material', {'material_ref': turn['material_ref']})
        self.assertEqual(material['content'], self.body['messages'][1]['content'])

    async def test_continuation_and_forwarded_peer_cannot_mint_identity(self):
        from aiohttp import web
        from aiohttp.test_utils import make_mocked_request
        from gateway.platforms.api_server import _api_request_profile
        token = _api_request_profile.set('frugal')
        try:
            for extra, peer in (({'X-Hermes-Session-Id': 'old-session'}, '127.0.0.1'),
                    ({'X-Hermes-Session-Key': 'old-key'}, '127.0.0.1'),
                    ({'X-Forwarded-For': '127.0.0.1', 'X-Real-IP': '127.0.0.1'}, '192.0.2.10')):
                request = make_mocked_request('POST', '/p/frugal/v1/chat/completions',
                    headers={'Authorization': 'Bearer ' + self.secrets['API_SERVER_KEY'], **extra},
                    transport=SimpleNamespace(get_extra_info=lambda name: (peer, 123)))
                request.json = AsyncMock(return_value=self.body)
                handler = AsyncMock(return_value=web.Response())
                self.assertEqual((await self.app.middlewares[-1](request, handler)).status, 403)
                handler.assert_not_awaited()
        finally:
            _api_request_profile.reset(token)

    async def test_binding_deleted_after_handler_exception_and_duplicate_rejected(self):
        from aiohttp import web
        from aiohttp.test_utils import make_mocked_request
        from gateway.platforms.api_server import APIServerAdapter, _api_request_profile, _derive_chat_session_id
        from gateway import session_context
        from adapters.mimi_desk.api_ingress import current_identity
        request = make_mocked_request('POST', '/p/frugal/v1/chat/completions',
            headers={'Authorization': 'Bearer ' + self.secrets['API_SERVER_KEY']},
            transport=SimpleNamespace(get_extra_info=lambda name: ('::1', 123)))
        request.json = AsyncMock(return_value=self.body)
        sid = _derive_chat_session_id(self.body['messages'][0]['content'], self.body['messages'][1]['content'])
        async def handler(req):
            duplicate = AsyncMock(return_value=web.Response())
            self.assertEqual((await self.app.middlewares[-1](request, duplicate)).status, 409)
            duplicate.assert_not_awaited()
            raise RuntimeError('test handler failure')
        token = _api_request_profile.set('frugal')
        try:
            with self.assertRaisesRegex(RuntimeError, 'test handler failure'):
                await self.app.middlewares[-1](request, handler)
            tokens = APIServerAdapter._bind_api_server_session(profile='frugal', session_id=sid)
            try:
                with self.assertRaises(ValueError):
                    current_identity()
            finally:
                session_context.clear_session_vars(tokens)
        finally:
            _api_request_profile.reset(token)

    async def test_platform_callbacks_keep_native_verification_path(self):
        from aiohttp import web
        from aiohttp.test_utils import make_mocked_request
        from gateway.platforms.api_server import _api_request_profile
        token = _api_request_profile.set('frugal')
        try:
            request = make_mocked_request('POST', '/p/frugal/api/platforms/wecom/events')
            handler = AsyncMock(return_value=web.Response(text='native platform verifier'))
            response = await self.app.middlewares[-1](request, handler)
            self.assertEqual(response.status, 200)
            handler.assert_awaited_once_with(request)
        finally:
            _api_request_profile.reset(token)
