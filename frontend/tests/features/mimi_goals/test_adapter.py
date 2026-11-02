"""Actual mount-v1 App + U23 HTTP adapter + Core Store (no production data)."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
sys.path[:0] = [str(ROOT), str(I0), str(ROOT / '.local/backend/core')]
from server.app import App, Request
from server.shared.transport import ApiError
from server.features.mimi_goals.feature import register, BASE
from assisthub_core.store import Store
from assisthub_core.goals import GoalsService

IDENTITY = {'authenticated': True, 'principal': 'alice', 'profile': 'private',
            'allowed_sessions': ['native-session'], 'allowed_seats': []}


class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        self.store.conn.executescript((ROOT / '.local/backend/core/assisthub_core/ui26_schema_mimi_goals.sql').read_text())
        self.app = App(services={'mimi_goals': GoalsService(self.store)})
        self.identity = dict(IDENTITY)
        self.app.set_auth_provider(lambda request: self.identity)
        register(self.app)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def request(self, method, path, body=None, query=None):
        return self.app.handle(Request(method, BASE + path, query or {}, {}, body))

    def command(self, op, **args):
        return self.request('POST', '/command', {'operation': op, 'args': args})

    def test_crud_through_actual_handlers_and_summary_consumer(self):
        status, receipt = self.command('create_goal', title='Native UI', first_step='A', request_key='new')
        self.assertEqual(status, 200)
        goal = receipt['goal']
        status, result = self.request('GET', '/items')
        self.assertEqual(result['goals'], [goal])
        _, receipt = self.command('append_step', goal_id=goal['goal_id'], title='B', expected_version=1, request_key='append')
        self.assertEqual(receipt['goal']['steps'][1]['position'], 1)
        _, conflict = self.command('delete_goal', goal_id=goal['goal_id'], expected_version=1, request_key='stale')
        self.assertEqual(conflict['reason'], 'version_conflict')
        self.assertEqual(conflict['goal']['version'], 2)
        _, receipt = self.command('delete_goal', goal_id=goal['goal_id'], expected_version=2, request_key='delete')
        _, result = self.request('GET', '/items')
        self.assertEqual(result['goals'], [])
        _, result = self.request('GET', '/items', query={'include_deleted': ['1']})
        self.assertEqual(result['goals'][0]['goal_id'], goal['goal_id'])
        self.command('restore_goal', goal_id=goal['goal_id'], expected_version=3, request_key='restore')
        _, result = self.request('GET', '/summary')
        self.assertEqual((result['goal_count'], result['step_count'], result['completed_step_count']), (1, 2, 0))

    def test_host_binding_and_browser_spoof_rejected(self):
        with self.assertRaises(ApiError) as raised:
            self.command('create_goal', title='X', owner='bob', request_key='spoof')
        self.assertEqual(raised.exception.status, 400)
        self.identity = {**IDENTITY, 'authenticated': False}
        with self.assertRaises(ApiError) as raised:
            self.request('GET', '/items')
        self.assertEqual(raised.exception.status, 401)
        self.app.fixture = True
        with self.assertRaises(ApiError) as raised:
            self.request('GET', '/items')
        self.assertEqual(raised.exception.status, 401)

    def test_foreign_goal_is_not_disclosed(self):
        _, receipt = self.command('create_goal', title='X', request_key='a')
        self.identity = {**IDENTITY, 'principal': 'bob'}
        status, result = self.request('GET', '/goal', query={'goal_id': [receipt['goal']['goal_id']]})
        self.assertEqual(status, 404)
        self.assertIsNone(result['goal'])

    def test_existing_core_host_concrete_adapter(self):
        from types import SimpleNamespace
        self.app.services = {'core_host': SimpleNamespace(store=self.store)}
        _, result = self.command('create_goal', title='host-backed', request_key='host')
        self.assertEqual(result['goal']['owner'], 'alice')

    def test_invalid_commands_and_unavailable_never_sample_success(self):
        for body in ({'operation': [], 'args': {}}, {'operation': 'bad', 'args': {}}, {'owner': 'x'}, None):
            with self.assertRaises(ApiError) as raised:
                self.request('POST', '/command', body)
            self.assertEqual(raised.exception.status, 400)
        with self.assertRaises(ApiError):
            self.request('GET', '/items', query={'owner': ['bob']})
        self.app.services.clear()
        with self.assertRaises(ApiError) as raised:
            self.request('GET', '/items')
        self.assertEqual((raised.exception.status, raised.exception.code), (503, 'GOALS_CORE_UNAVAILABLE'))


if __name__ == '__main__':
    unittest.main()
