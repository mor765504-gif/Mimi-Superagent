"""Isolated Core + native renderer + U25's real membership verifier, fixture native history."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

LAB = Path(__file__).resolve().parents[3]
BACKEND = LAB / '.local/backend'
sys.path.insert(0, str(BACKEND / 'core'))
from assisthub_core.store import Store


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load('u13_identity_backend', BACKEND / 'deploy/hermes/ui26_blocks.py')
u25 = Path(os.environ.get('UI26_U25_ROOT', str(LAB.parent / 'U25')))
verifier = load('u25_native_membership', u25 / '.local/backend/core/assisthub_core/chat_feedback.py')


class BoundaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assembly = tempfile.TemporaryDirectory(prefix='u13-identity-modules-')
        root = Path(cls.assembly.name)
        sources = list((LAB / 'web/shared/genui').glob('*')) + [LAB / 'web/shared/genui-state.js']
        for source in sources:
            target = root / source.relative_to(LAB)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            assert source.read_bytes() == target.read_bytes()
        source = Path(os.environ.get('UI26_U14_ROOT', str(LAB.parent / 'U14'))) / 'web/features/gu_actions/actions.js'
        target = root / 'web/features/gu_actions/actions.js'
        target.parent.mkdir(parents=True)
        shutil.copyfile(source, target)
        assert source.read_bytes() == target.read_bytes()
        cls.script = root / 'web/shared/genui/validate.mjs'
        print(json.dumps({'python':sys.version,'boundary_sources_sha256':{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in [Path(__file__),BACKEND/'deploy/hermes/ui26_blocks.py',u25/'.local/backend/core/assisthub_core/chat_feedback.py',LAB/'server/features/gu_renderer/feature.py',LAB.parent/'I0/server/app.py']},'assembled_sources_sha256': {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources + [source]}}))

    @classmethod
    def tearDownClass(cls):
        cls.assembly.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='u13-identity-core-')
        self.path = Path(self.tmp.name)
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        self.store.conn.executescript((BACKEND / 'core/assisthub_core/ui26_schema_gu_renderer.sql').read_text())
        self.identity = {'authenticated': True, 'principal': 'owner', 'profile': 'private', 'allowed_sessions': ['rotated']}
        self.rows = [{'id': 'native-42', 'session_id': 'rotated', 'role': 'assistant'}]
        outer = self

        class NativeHistoryTransport:
            def request(self, service, path):
                outer.assertEqual(service, 'hermes')
                outer.assertTrue(path.startswith('/api/sessions/rotated/messages?'))
                return {'session_id': 'rotated', 'data': outer.rows}

        self.authorizer = verifier.HermesMessageAuthorizer(NativeHistoryTransport())
        self.repo = mod.CoreBlockRepository(self.store, mod.NativeRenderer(self.script), self.authorizer)
        self.content = '```mimi-ui\n<Card><Slider name="h" value="2"/><Button turn="Use {h}">go</Button></Card>\n```'

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def event(self, name, seq, **payload):
        return self.repo.observe({'name': name, 'origin_session_id': 'origin', 'payload': {
            'session_id': 'rotated', 'message_id': 'wire', 'run_id': 'run', 'seq': seq, **payload}}, self.identity)

    def complete(self):
        self.event('assistant.completed', 1, content=self.content)
        return self.event('run.completed', 2)

    def bind(self):
        return self.repo.observe({'name': 'chat:identity', 'payload': {
            'origin_session_id': 'origin', 'session_id': 'rotated', 'run_id': 'run',
            'stream_message_id': 'wire', 'message_id': 'native-42', 'native_identity': 'verified'}}, self.identity)

    def control(self, mid='native-42', version=0):
        return self.repo.control({'session_id': 'rotated', 'message_id': mid, 'block_id': 'ui_0',
                                 'name': 'h', 'value': 4, 'expected_version': version}, self.identity)

    def test_pending_no_core_writes_then_canonical_completion_control_and_reopen(self):
        pending = self.complete()
        self.assertIsNone(pending['message_id'])
        self.assertFalse(pending['blocks'][0]['actions_enabled'])
        for table in ['ui26_gu_messages', 'ui26_gu_blocks', 'ui26_gu_events']:
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)
        with self.assertRaises(mod.BlockError):
            self.control('wire')
        bound = self.bind()
        self.assertTrue(bound['blocks'][0]['actions_enabled'])
        self.assertEqual(bound['presentation_key'], pending['presentation_key'])
        self.assertEqual(bound['blocks'][0]['raw_markup'], pending['blocks'][0]['raw_markup'])
        saved = self.control()
        self.assertEqual(saved['message_id'], 'native-42')
        self.assertEqual(saved['blocks'][0]['state_revision'], 1)
        self.assertEqual(saved['blocks'][0]['state']['h'], 4)
        with self.assertRaises(mod.BlockError):
            self.control()
        self.assertIsNone(self.repo.get('rotated', 'wire', self.identity))
        self.assertEqual(self.repo.history('rotated', self.identity), [saved])
        self.store.close()
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        reopened = mod.CoreBlockRepository(self.store, mod.NativeRenderer(self.script), self.authorizer)
        self.assertEqual(reopened.get('rotated', 'native-42', self.identity), saved)
        self.repo = reopened
        self.assertEqual(self.bind()['blocks'][0]['state_revision'], 1)

    def test_forged_native_flag_wrong_role_session_hidden_and_revoked_membership(self):
        self.complete()
        for rows in [[], [{'id': 'native-42', 'session_id': 'rotated', 'role': 'user'}],
                     [{'id': 'native-42', 'session_id': 'other', 'role': 'assistant'}],
                     [{'id': 'native-42', 'session_id': 'rotated', 'role': 'assistant', 'display_kind': 'hidden'}]]:
            self.rows = rows
            with self.assertRaises(mod.BlockError):
                self.bind()
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM ui26_gu_messages').fetchone()[0], 0)
        self.rows = [{'id': 'native-42', 'session_id': 'rotated', 'role': 'assistant'}]
        self.bind()
        self.rows = []
        for operation in [lambda: self.control(), lambda: self.repo.get('rotated', 'native-42', self.identity),
                          lambda: self.repo.history('rotated', self.identity)]:
            with self.assertRaises(mod.BlockError):
                operation()
        row = json.loads(self.store.conn.execute('SELECT record_json FROM ui26_gu_messages').fetchone()[0])
        self.assertEqual(row['blocks'][0]['state_revision'], 0)

    def test_additive_native_metadata_and_failure_preserve_gate(self):
        self.event('assistant.completed', 1, content=self.content)
        self.event('run.failed', 2)
        bound = self.bind()
        self.assertFalse(bound['blocks'][0]['actions_enabled'])
        with self.assertRaises(mod.BlockError):
            self.control()

    def test_additive_numeric_native_id_makes_controls_usable_through_actual_host_routes(self):
        self.rows = [{'id': 42, 'session_id': 'rotated', 'role': 'assistant'}]
        self.event('assistant.completed', 1, content=self.content, native_message_id=42, native_identity='verified')
        complete = self.event('run.completed', 2)
        self.assertEqual(complete['message_id'], '42')
        self.assertTrue(complete['blocks'][0]['actions_enabled'])
        host = Path(os.environ.get('UI26_HOST_ROOT', str(LAB.parent / 'I0')))
        sys.path.insert(0, str(host))
        from server.app import App, Request
        from server.shared.transport import ApiError
        feature = load('u13_routes_identity', LAB / 'server/features/gu_renderer/feature.py')
        app = App(root=LAB, services={'gu_renderer': self.repo})
        app.set_auth_provider(lambda _: self.identity)
        feature.register(app)
        status, result = app.handle(Request('PUT', '/api/features/gu_renderer/state', {}, {}, {
            'session_id': 'rotated', 'message_id': '42', 'block_id': 'ui_0',
            'name': 'h', 'value': 4, 'expected_version': 0}))
        self.assertEqual(status, 200)
        self.assertEqual(result['record']['blocks'][0]['state_revision'], 1)
        _, history = app.handle(Request('GET', '/api/features/gu_renderer/blocks', {'session_id': ['rotated']}, {}, None))
        self.assertEqual(history['records'], [result['record']])
        with self.assertRaises(ApiError):
            app.handle(Request('PUT', '/api/features/gu_renderer/state', {}, {}, {'native_identity': 'verified', 'record': complete}))

    def test_verifier_required_and_owner_scope_remains_enforced(self):
        self.complete()
        self.repo.message_authorizer = None
        with self.assertRaises(mod.BlockError) as caught:
            self.bind()
        self.assertEqual(caught.exception.code, 'NATIVE_VERIFIER_UNAVAILABLE')
        self.repo.message_authorizer = self.authorizer
        self.bind()
        for identity in [None, {**self.identity, 'allowed_sessions': []}]:
            with self.assertRaises(mod.BlockError):
                self.repo.get('rotated', 'native-42', identity)
        self.assertIsNone(self.repo.get('rotated', 'native-42', {**self.identity, 'principal': 'other'}))

    def test_canonical_membership_does_not_allow_reassigning_a_saved_message_to_another_run(self):
        self.complete()
        self.bind()
        with self.assertRaises(mod.BlockError) as caught:
            self.repo.observe({'name': 'assistant.completed', 'origin_session_id': 'origin', 'payload': {
                'session_id': 'rotated', 'run_id': 'other-run', 'message_id': 'other-wire',
                'content': self.content, 'native_message_id': 'native-42', 'native_identity': 'verified'}}, self.identity)
        self.assertEqual(caught.exception.code, 'RUN_ID_CONFLICT')
        self.assertEqual(self.repo.get('rotated', 'native-42', self.identity)['run_id'], 'run')


if __name__ == '__main__':
    unittest.main()
