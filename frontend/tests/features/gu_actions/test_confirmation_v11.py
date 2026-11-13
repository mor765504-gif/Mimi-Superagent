"""Actual A repository/B validator/C HTTP and action service, native history fixture."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get('GENUI_C_ROOT', Path(__file__).resolve().parents[4])).resolve()
# Same canonical/paired Core marker contract as the existing candidate fixtures.
BACKEND = ROOT if (ROOT / 'core/assisthub_core/server.py').is_file() else ROOT / 'backend'
for required in ('core/assisthub_core/server.py', 'deploy/hermes/ui26_blocks.py', 'deploy/hermes/ui26_actions.py'):
    if not (BACKEND / required).is_file():
        raise ValueError('Missing paired fixture source: ' + str(BACKEND / required))
FRONTEND = ROOT / 'frontend'
sys.path[:0] = [str(BACKEND / 'core'), str(FRONTEND)]
from assisthub_core.store import Store
from assisthub_core.chat_feedback import HermesMessageAuthorizer
from server.app import App, Request
from server.shared.transport import ApiError


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


blocks = load('c_blocks', BACKEND / 'deploy/hermes/ui26_blocks.py')
actions = load('c_actions', BACKEND / 'deploy/hermes/ui26_actions.py')
feature = load('c_http', FRONTEND / 'server/features/gu_renderer/feature.py')


class NativeHistory:
    def request(self, service, path):
        return {'session_id': 's', 'data': [{'id': 'native', 'session_id': 's', 'role': 'assistant'}]}


class ConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for path in [Path(blocks.__file__), Path(actions.__file__), Path(sys.modules[Store.__module__].__file__)]:
            assert path.resolve().is_relative_to(ROOT.resolve()), path
        print(json.dumps({'scope': 'actual paired modules, native history fixture', 'root': str(ROOT),
                          'blocks': blocks.__file__, 'actions': actions.__file__,
                          'store': sys.modules[Store.__module__].__file__}))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'db', Path(self.tmp.name) / 'blobs')
        self.validator = FRONTEND / 'web/shared/genui/validate.mjs'
        self.repo = blocks.CoreBlockRepository(self.store, blocks.NativeRenderer(self.validator), HermesMessageAuthorizer(NativeHistory()))
        self.identity = {'authenticated': True, 'principal': 'c-test', 'profile': 'private', 'allowed_sessions': ['s']}
        self.content = 'first😀\n```mimi-ui\n<Card><Checklist name="todo"><Item>one</Item><Item>two</Item></Checklist><Button turn="go">go</Button></Card>\n```\nlast'
        self.event('assistant.completed', {'content': self.content}, 1)
        self.event('run.completed', {}, 2)
        self.repo.observe({'name': 'chat:identity', 'payload': {'session_id': 's', 'origin_session_id': 's', 'run_id': 'r', 'stream_message_id': 'wire', 'message_id': 'native', 'role': 'assistant', 'native_identity': 'verified'}}, self.identity)
        self.app = App(root=FRONTEND, services={'gu_renderer': self.repo})
        self.app.set_auth_provider(lambda _: self.identity)
        feature.register(self.app)
        self.record = self.repo.get('s', 'native', self.identity)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def event(self, name, payload, seq):
        self.repo.observe({'name': name, 'payload': {'session_id': 's', 'run_id': 'r', 'message_id': 'wire', 'seq': seq, **payload}}, self.identity)

    def request(self, method, body=None):
        return self.app.handle(Request(method, '/api/features/gu_renderer/' + ('state' if method == 'PUT' else 'blocks'), {'session_id': ['s'], 'message_id': ['native']}, {}, body))[1]

    def control(self, value, revision):
        return self.request('PUT', {'session_id': 's', 'message_id': 'native', 'block_id': 'ui_0', 'name': 'todo', 'value': value, 'expected_version': revision})

    def test_capability_from_paired_catalog_and_default_false(self):
        self.assertEqual(self.request('GET')['capabilities'], {'absoluteChecklist': False})
        catalog = json.loads(subprocess.check_output(['node', str(self.validator)], input=b'{"operation":"catalog"}'))
        self.app.services['genui_control_capabilities'] = catalog['capabilities']
        self.assertEqual(self.request('GET')['capabilities'], {'absoluteChecklist': True})

    def test_absolute_and_old_toggle_and_negative_inputs(self):
        first = self.control({'index': 0, 'checked': True}, 0)['record']
        self.assertEqual(first['blocks'][0]['state']['__cl']['todo'], [True, False])
        second = self.control({'index': 0, 'checked': True}, 1)['record']
        self.assertEqual(second['blocks'][0]['state_revision'], 2)
        third = self.control(0, 2)['record']
        self.assertEqual(third['blocks'][0]['state']['__cl']['todo'], [False, False])
        for value in [{'index': 0, 'checked': 1}, {'index': -1, 'checked': True}, {'index': 0.5, 'checked': False}]:
            with self.assertRaises(ApiError):
                self.control(value, 3)
        self.assertEqual(self.request('GET')['record']['blocks'][0]['state_revision'], 3)

    def test_plain_utf16_order(self):
        service = actions.CoreActionService(self.store, self.repo, None)
        text = service.channel_text('s', 'native', self.identity)
        self.assertTrue(text.startswith('first😀\n'))
        self.assertTrue(text.endswith('\nlast'))
        self.assertLess(text.index('one'), text.index('last'))

    def test_pending_failure_revokes_materialized_action(self):
        action_key = next(iter(self.record['blocks'][0]['actions']))
        self.event('run.failed', {}, 3)
        service = actions.CoreActionService(self.store, self.repo, None)
        with self.assertRaises(actions.ActionError) as rejected:
            service.submit({'kind': 'turn', 'session_id': 's', 'message_id': 'native', 'block_id': 'ui_0', 'action_key': action_key, 'request_key': 'c-test', 'state_revision': 0}, self.identity)
        self.assertEqual(rejected.exception.code, 'BLOCK_INERT')


if __name__ == '__main__':
    unittest.main()
