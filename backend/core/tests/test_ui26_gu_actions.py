"""U14 actual Core/U13 repository + ordinary session protocol adapter tests."""
import concurrent.futures
import copy
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
LAB = Path(os.environ['UI26_LAB_ROOT'])
U13 = Path(os.environ['UI26_U13_ROOT'])
sys.path.insert(0, str(ROOT / 'core'))
sys.path.insert(0,str(LAB))
from assisthub_core.store import Store
from assisthub_core.chat_feedback import HermesMessageAuthorizer

WIRE_MESSAGE = 'wire-m1'
NATIVE_MESSAGE = 'native-assistant-1'


class NativeHistoryFixture:
    """Independent native source rows, never derived from a claimed message ID."""
    def __init__(self):
        self.rows = [
            {'id': 'native-assistant-1', 'session_id': 's1', 'role': 'assistant'},
            {'id': 'native-user', 'session_id': 's1', 'role': 'user'},
            {'id': 'native-hidden', 'session_id': 's1', 'role': 'assistant', 'display_kind': 'hidden'},
            {'id': 'native-foreign', 'session_id': 's2', 'role': 'assistant'},
        ]
        self.calls = []

    def request(self, service, path):
        if (service, path) != ('hermes', '/api/sessions/s1/messages?limit=500&offset=0&order=oldest'):
            raise AssertionError(('Unexpected native history request', service, path))
        self.calls.append((service, path))
        return {'session_id': 's1', 'data': copy.deepcopy(self.rows)}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


a = load('ui26_actions', ROOT / 'deploy/hermes/ui26_actions.py')
b = load('ui26_blocks', U13 / '.local/backend/deploy/hermes/ui26_blocks.py')


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual((U13 / '.local/backend').resolve(), ROOT.resolve())
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.store = Store(self.path / 'core.sqlite', self.path / 'blobs')
        # Store owns registered migrations in both source and installed payloads.
        self.store.conn.execute('SELECT record_json FROM ui26_gu_messages LIMIT 0')
        self.store.conn.execute('SELECT state_revision FROM ui26_gu_blocks LIMIT 0')
        self.store.conn.execute('SELECT status FROM ui26_gu_actions LIMIT 0')
        self.native_history = NativeHistoryFixture()
        self.authorizer = HermesMessageAuthorizer(self.native_history)
        self.blocks = b.CoreBlockRepository(self.store, b.NativeRenderer(U13 / 'web/shared/genui/validate.mjs'), self.authorizer)
        renderer_patch = patch.object(self.blocks.renderer, 'call', wraps=self.blocks.renderer.call)
        render = renderer_patch.start()
        self.addCleanup(renderer_patch.stop)
        self.seq = 0
        self.identity = {'authenticated': True, 'principal': 'owner', 'profile': 'private', 'allowed_sessions': ['s1']}
        self.calls = []
        self.histories = 0
        self.lose_reply = False
        def request(method, path, body, identity):
            if method == 'GET':
                self.histories += 1
                return {'messages': [{'role': 'user', 'content': 'diagnostic history'}]}
            self.calls.append((method, path, body, identity))
            if self.lose_reply:
                raise TimeoutError('response lost after user row persisted')
            return {'object': 'hermes.session.chat.completion', 'session_id': 's1', 'message': {'role': 'assistant', 'content': 'ordinary reply'}}
        self.sender = a.NativeSessionSender(request)
        self.service = a.CoreActionService(self.store, self.blocks, self.sender)
        self.payload = {'kind': 'turn', 'session_id': 's1', 'message_id': NATIVE_MESSAGE, 'block_id': 'ui_0', 'state_revision': 0, 'action_key': 'k:0:3:0', 'request_key': 'req1'}
        self.content = '正文\n```mimi-ui\n<Card title="阅读"><Slider name="h" value="2"/><Choice name="mode" options="A|B"/><Checklist name="todo"><Item>one</Item><Item>two</Item></Checklist><Actions><Button turn="读 {h} 小时 {mode} {todo.done}">开始</Button><Button copy="仅复制 {h}">复制</Button></Actions><App><button onclick="this.textContent=123">local</button></App></Card>\n```'
        self.observe('assistant.completed', {'content': self.content})
        pending = self.observe('run.completed', {})
        self.assertIsNone(pending['message_id'])
        self.assertEqual(pending['blocks'], [])
        self.assertEqual(pending['projection']['status'], 'pending')
        self.assertEqual(pending['content'], self.content)
        for message_id in (WIRE_MESSAGE, NATIVE_MESSAGE):
            self.assertIsNone(self.blocks.get('s1', message_id, self.identity))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0], 0)
        with self.assertRaises(a.ActionError) as raised:
            self.service.submit(self.payload, self.identity)
        self.assertEqual(raised.exception.code, 'BLOCK_NOT_FOUND')
        self.assertEqual(self.calls, [])
        self.observe('chat:identity', {'origin_session_id': 's1', 'stream_message_id': WIRE_MESSAGE,
                                     'message_id': NATIVE_MESSAGE, 'native_identity': 'verified'})
        render.assert_not_called()
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0], 0)
        # Materialization uses the real authenticated GET mount and canonical
        # renderer. Observing native SSE facts alone never compiles UI markup.
        from server.app import App, Request
        app = App(root=U13, services={'gu_renderer': self.blocks})
        app.set_auth_provider(lambda request: self.identity)
        load('u14_renderer_mount', U13 / 'server/features/gu_renderer/feature.py').register(app)
        code, result = app.handle(Request('GET', '/api/features/gu_renderer/blocks',
                                        {'session_id': ['s1'], 'message_id': [NATIVE_MESSAGE]}, {}))
        self.assertEqual(code, 200)
        record = result['record']
        render.assert_called_once()
        self.assertEqual(record['projection']['status'], 'ready')
        self.assertEqual(record['message_id'], NATIVE_MESSAGE)
        self.assertIn('<Button turn=', record['blocks'][0]['raw_markup'])
        self.assertTrue(record['blocks'][0]['actions_enabled'])
        self.assertIsNone(self.blocks.get('s1', WIRE_MESSAGE, self.identity))
        self.assertGreater(len(self.native_history.calls), 0)
        self.payload['action_key'] = next(k for k, v in record['blocks'][0]['actions'].items() if v.get('turn') is not None)

    def observe(self, name, data):
        self.seq += 1
        return self.blocks.observe({'name': name, 'payload': {'session_id': 's1', 'message_id': WIRE_MESSAGE, 'run_id': 'r1', 'seq': self.seq, **data}}, self.identity)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_controls_then_current_state_one_ordinary_turn_and_reopen_dedup(self):
        for revision, (name, value) in enumerate([('h', 4), ('mode', 'B'), ('todo', 0)]):
            self.blocks.control({'session_id': 's1', 'message_id': NATIVE_MESSAGE, 'block_id': 'ui_0', 'name': name, 'value': value, 'expected_version': revision}, self.identity)
        p = {**self.payload, 'state_revision': 3}
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.service.submit(p, self.identity), range(4)))
        self.assertEqual(len(self.calls), 1)
        method, path, body, identity = self.calls[0]
        self.assertEqual((method, path), ('POST', '/api/sessions/s1/chat'))
        self.assertEqual(set(body), {'message'})
        self.assertIn('读 4 小时 B 1', body['message'])
        self.assertIn('"todo":[true,false]', body['message'])
        self.assertEqual(identity, self.identity)
        self.assertTrue(all(r['status'] in ('sending', 'accepted') for r in results))
        # Actual connection close/open, not merely another object around one cache.
        self.store.close()
        self.store = Store(self.path / 'core.sqlite', self.path / 'blobs')
        reopened = a.CoreActionService(self.store, b.CoreBlockRepository(self.store, self.blocks.renderer, self.authorizer), self.sender)
        receipt = reopened.submit({**p, 'request_key': 'different-client-click'}, self.identity)
        self.assertEqual(receipt['status'], 'accepted')
        self.assertEqual(len(self.calls), 1)

    def test_unknown_never_resends_even_after_revision_change_and_history_is_read(self):
        self.lose_reply = True
        self.assertEqual(self.service.submit(self.payload, self.identity)['status'], 'unknown')
        self.assertEqual(self.service.status(self.payload, self.identity)['status'], 'unknown')
        self.assertEqual(self.histories, 1)
        self.service.submit({**self.payload, 'request_key': 'another'}, self.identity)
        self.blocks.control({'session_id': 's1', 'message_id': NATIVE_MESSAGE, 'block_id': 'ui_0', 'name': 'h', 'value': 3, 'expected_version': 0}, self.identity)
        with self.assertRaisesRegex(a.ActionError, 'reconciled'):
            self.service.submit({**self.payload, 'request_key': 'newrev', 'state_revision': 1}, self.identity)
        self.assertEqual(len(self.calls), 1)

    def test_untrusted_fields_stale_revision_and_scope_rejected(self):
        for claimed_id in (WIRE_MESSAGE, 'missing-native', 'native-user', 'native-hidden', 'native-foreign'):
            with self.subTest(claimed_native_id=claimed_id):
                with self.assertRaises(b.BlockError) as raised:
                    self.observe('chat:identity', {'run_id': 'spoof-run', 'origin_session_id': 's1',
                                                 'stream_message_id': 'spoof-wire', 'message_id': claimed_id,
                                                 'native_identity': 'verified'})
                self.assertEqual(raised.exception.code, 'NATIVE_MESSAGE_FORBIDDEN')
                self.assertIsNone(self.blocks.get('s1', claimed_id, self.identity))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0], 1)
        for extra in [{'principal': 'forged'}, {'text': 'forged'}, {'state': {'h': 99}}, {'terminal': 'completed'}, {'state_revision': True}]:
            with self.assertRaises(a.ActionError):
                self.service.submit({**self.payload, **extra}, self.identity)
        for auth in [None, {**self.identity, 'principal': 'other'}, {**self.identity, 'profile': 'group'}, {**self.identity, 'allowed_sessions': []}]:
            with self.assertRaises(a.ActionError):
                self.service.submit(self.payload, auth)
        with self.assertRaisesRegex(a.ActionError, 'changed'):
            self.service.submit({**self.payload, 'state_revision': 1}, self.identity)
        control = {'session_id': 's1', 'message_id': NATIVE_MESSAGE, 'block_id': 'ui_0',
                   'name': 'h', 'value': 4, 'expected_version': 1}
        with self.assertRaises(b.BlockError) as raised:
            self.blocks.control(control, self.identity)
        self.assertEqual(raised.exception.code, 'VERSION_CONFLICT')
        revoked = {**self.identity, 'allowed_sessions': []}
        with self.assertRaises(b.BlockError) as raised:
            self.blocks.get('s1', NATIVE_MESSAGE, revoked)
        self.assertEqual(raised.exception.code, 'SESSION_FORBIDDEN')
        # Revalidate native membership on reads/controls, rather than trusting
        # the successful bind or the earlier authorized record in Core.
        self.native_history.rows = [row for row in self.native_history.rows if row['id'] != NATIVE_MESSAGE]
        for operation in (lambda: self.blocks.get('s1', NATIVE_MESSAGE, self.identity),
                          lambda: self.blocks.control({**control, 'expected_version': 0}, self.identity),
                          lambda: self.service.channel_text('s1', NATIVE_MESSAGE, self.identity)):
            with self.assertRaises(b.BlockError) as raised:
                operation()
            self.assertEqual(raised.exception.code, 'NATIVE_MESSAGE_FORBIDDEN')
        self.assertEqual(self.calls, [])

    def test_failed_or_incomplete_generation_copy_and_conflict_never_send(self):
        copy_key = next(k for k, v in self.blocks.get('s1', NATIVE_MESSAGE, self.identity)['blocks'][0]['actions'].items() if v.get('copy') is not None)
        with self.assertRaisesRegex(a.ActionError, 'Copy'):
            self.service.submit({**self.payload, 'action_key': copy_key}, self.identity)
        self.observe('run.failed', {})
        with self.assertRaisesRegex(a.ActionError, 'terminal'):
            self.service.submit(self.payload, self.identity)
        self.assertEqual(self.calls, [])
        self.assertRaises(a.ActionError, a.action_kind, {'turn': 'x', 'copy': 'y'})

    def test_channel_projection_has_real_turn_copy_and_current_values_without_sending(self):
        text = self.service.channel_text('s1', NATIVE_MESSAGE, self.identity)
        self.assertIn('读 2 小时 A 0', text)
        self.assertIn('仅复制 2', text)
        self.assertIn('"h":2', text)
        self.assertNotIn('可以回我：「开始」', text)
        self.assertIn('小工具', text)
        self.assertEqual(self.calls, [])

    def test_request_key_collision_does_not_rebind_to_other_action(self):
        self.service.submit(self.payload, self.identity)
        with self.assertRaisesRegex(a.ActionError, 'different action'):
            self.service.submit({**self.payload, 'message_id': 'other'}, self.identity)

    def test_mount_routes_bind_host_auth_and_refuse_client_identity(self):
        i0 = Path(os.environ.get('UI26_I0_ROOT', U13))
        sys.path.insert(0, str(i0))
        from server.app import App, Request
        from server.shared.transport import ApiError
        app = App(root=i0, services={'gu_actions': self.service})
        app.set_auth_provider(lambda request: self.identity)
        load('u14_actual_mount', LAB / 'server/features/gu_actions/feature.py').register(app)
        code, result = app.handle(Request('POST', '/api/features/gu_actions/turns', {}, {}, json=self.payload))
        self.assertEqual(code, 200)
        self.assertEqual(result['status'], 'accepted')
        with self.assertRaises(ApiError) as raised:
            app.handle(Request('POST', '/api/features/gu_actions/turns', {}, {}, json={**self.payload, 'principal': 'forged'}))
        self.assertEqual(raised.exception.code, 'INVALID_ACTION')
        self.identity = {**self.identity, 'allowed_sessions': []}
        with self.assertRaises(ApiError) as raised:
            app.handle(Request('POST', '/api/features/gu_actions/status', {}, {}, json=self.payload))
        self.assertEqual(raised.exception.status, 403)
        self.assertEqual(len(self.calls), 1)

    def test_malformed_native_receipt_is_unknown_and_never_sample_success(self):
        sender = a.NativeSessionSender(lambda *args, **kwargs: {'session_id': 's1', 'object': 'error'})
        service = a.CoreActionService(self.store, self.blocks, sender)
        self.assertEqual(service.submit(self.payload, self.identity)['status'], 'unknown')
        self.store.close()
        self.store = Store(self.path / 'core.sqlite', self.path / 'blobs')
        service = a.CoreActionService(self.store, b.CoreBlockRepository(self.store, self.blocks.renderer, self.authorizer), self.sender)
        self.assertEqual(service.submit(self.payload, self.identity)['status'], 'unknown')
        self.assertEqual(len(self.calls), 0)


if __name__ == '__main__':
    unittest.main()
