"""U14 actual Core/U13 repository + ordinary session protocol adapter tests."""
import concurrent.futures
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
LAB = Path(os.environ['UI26_LAB_ROOT'])
U13 = Path(os.environ['UI26_U13_ROOT'])
sys.path.insert(0, str(ROOT / 'core'))
from assisthub_core.store import Store


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


a = load('ui26_actions', ROOT / 'deploy/hermes/ui26_actions.py')
b = load('ui26_blocks', U13 / '.local/backend/deploy/hermes/ui26_blocks.py')


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.store = Store(self.path / 'core.sqlite', self.path / 'blobs')
        self.store.conn.executescript((U13 / '.local/backend/core/assisthub_core/ui26_schema_gu_renderer.sql').read_text())
        self.store.conn.executescript((ROOT / 'core/assisthub_core/ui26_schema_gu_actions.sql').read_text())
        self.blocks = b.CoreBlockRepository(self.store, b.NativeRenderer(U13 / 'web/shared/genui/validate.mjs'))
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
        self.payload = {'kind': 'turn', 'session_id': 's1', 'message_id': 'm1', 'block_id': 'ui_0', 'state_revision': 0, 'action_key': 'k:0:3:0', 'request_key': 'req1'}
        self.content = '正文\n```mimi-ui\n<Card title="阅读"><Slider name="h" value="2"/><Choice name="mode" options="A|B"/><Checklist name="todo"><Item>one</Item><Item>two</Item></Checklist><Actions><Button turn="读 {h} 小时 {mode} {todo.done}">开始</Button><Button copy="仅复制 {h}">复制</Button></Actions><App><button onclick="this.textContent=123">local</button></App></Card>\n```'
        self.observe('assistant.completed', {'content': self.content})
        self.observe('run.completed', {})
        self.payload['action_key'] = next(k for k, v in self.blocks.get('s1', 'm1', self.identity)['blocks'][0]['actions'].items() if v.get('turn') is not None)

    def observe(self, name, data):
        return self.blocks.observe({'name': name, 'payload': {'session_id': 's1', 'message_id': 'm1', 'run_id': 'r1', **data}}, self.identity)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_controls_then_current_state_one_ordinary_turn_and_reopen_dedup(self):
        for revision, (name, value) in enumerate([('h', 4), ('mode', 'B'), ('todo', 0)]):
            self.blocks.control({'session_id': 's1', 'message_id': 'm1', 'block_id': 'ui_0', 'name': name, 'value': value, 'expected_version': revision}, self.identity)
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
        reopened = a.CoreActionService(self.store, b.CoreBlockRepository(self.store, self.blocks.renderer), self.sender)
        receipt = reopened.submit({**p, 'request_key': 'different-client-click'}, self.identity)
        self.assertEqual(receipt['status'], 'accepted')
        self.assertEqual(len(self.calls), 1)

    def test_unknown_never_resends_even_after_revision_change_and_history_is_read(self):
        self.lose_reply = True
        self.assertEqual(self.service.submit(self.payload, self.identity)['status'], 'unknown')
        self.assertEqual(self.service.status(self.payload, self.identity)['status'], 'unknown')
        self.assertEqual(self.histories, 1)
        self.service.submit({**self.payload, 'request_key': 'another'}, self.identity)
        self.blocks.control({'session_id': 's1', 'message_id': 'm1', 'block_id': 'ui_0', 'name': 'h', 'value': 3, 'expected_version': 0}, self.identity)
        with self.assertRaisesRegex(a.ActionError, 'reconciled'):
            self.service.submit({**self.payload, 'request_key': 'newrev', 'state_revision': 1}, self.identity)
        self.assertEqual(len(self.calls), 1)

    def test_untrusted_fields_stale_revision_and_scope_rejected(self):
        for extra in [{'principal': 'forged'}, {'text': 'forged'}, {'state': {'h': 99}}, {'terminal': 'completed'}, {'state_revision': True}]:
            with self.assertRaises(a.ActionError):
                self.service.submit({**self.payload, **extra}, self.identity)
        for auth in [None, {**self.identity, 'principal': 'other'}, {**self.identity, 'profile': 'group'}, {**self.identity, 'allowed_sessions': []}]:
            with self.assertRaises(a.ActionError):
                self.service.submit(self.payload, auth)
        with self.assertRaisesRegex(a.ActionError, 'changed'):
            self.service.submit({**self.payload, 'state_revision': 1}, self.identity)
        self.assertEqual(self.calls, [])

    def test_failed_or_incomplete_generation_copy_and_conflict_never_send(self):
        copy_key = next(k for k, v in self.blocks.get('s1', 'm1', self.identity)['blocks'][0]['actions'].items() if v.get('copy') is not None)
        with self.assertRaisesRegex(a.ActionError, 'Copy'):
            self.service.submit({**self.payload, 'action_key': copy_key}, self.identity)
        self.observe('run.failed', {})
        with self.assertRaisesRegex(a.ActionError, 'terminal'):
            self.service.submit(self.payload, self.identity)
        self.assertEqual(self.calls, [])
        self.assertRaises(a.ActionError, a.action_kind, {'turn': 'x', 'copy': 'y'})

    def test_channel_projection_has_real_turn_copy_and_current_values_without_sending(self):
        text = self.service.channel_text('s1', 'm1', self.identity)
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
        i0 = Path(os.environ.get('UI26_I0_ROOT', U13.parent / 'I0'))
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
        service = a.CoreActionService(self.store, b.CoreBlockRepository(self.store, self.blocks.renderer), self.sender)
        self.assertEqual(service.submit(self.payload, self.identity)['status'], 'unknown')
        self.assertEqual(len(self.calls), 0)


if __name__ == '__main__':
    unittest.main()
