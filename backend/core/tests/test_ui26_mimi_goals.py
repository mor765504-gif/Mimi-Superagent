"""Real Core Store, pending feature migration, disposable data only."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from assisthub_core.store import Store
from assisthub_core.goals import GoalsService, GoalInputError

IDENTITY = {'authenticated': True, 'principal': 'alice', 'profile': 'private'}


class GoalsTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.open()
        self.store.conn.executescript((Path(__file__).parents[1] / 'assisthub_core/ui26_schema_mimi_goals.sql').read_text())

    def open(self):
        self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.service = GoalsService(self.store)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def call(self, op, **args):
        return self.service.call(op, args, IDENTITY)

    def create(self, key='new', **args):
        return self.call('create_goal', title='论文', request_key=key, **args)['goal']

    def test_persistent_steps_explicit_completion_and_restore(self):
        goal = self.create()
        self.assertEqual(goal['steps'][0]['title'], '想清楚第一步')
        goal = self.call('append_step', goal_id=goal['goal_id'], title='读文献', expected_version=1, request_key='add')['goal']
        step = goal['steps'][1]
        goal = self.call('set_step_done', goal_id=goal['goal_id'], step_id=step['step_id'], done=True,
                         expected_version=2, request_key='done')['goal']
        self.assertEqual(goal['progress'], {'completed': 1, 'total': 2, 'ratio': .5})
        deleted = self.call('delete_goal', goal_id=goal['goal_id'], expected_version=3, request_key='delete')['goal']
        self.assertIsNotNone(deleted['deleted_at'])
        self.store.close()
        self.open()
        self.assertEqual(self.call('list_goals')['goals'], [])
        self.assertEqual(self.call('list_goals', include_deleted=True)['goals'][0], deleted)
        restored = self.call('restore_goal', goal_id=goal['goal_id'], expected_version=4, request_key='restore')['goal']
        self.assertEqual(restored['goal_id'], goal['goal_id'])
        self.assertEqual(restored['steps'], goal['steps'])
        undone = self.call('set_step_done', goal_id=goal['goal_id'], step_id=step['step_id'], done=False,
                           expected_version=5, request_key='undone')['goal']
        self.assertEqual(undone['progress']['completed'], 0)

    def test_request_replay_is_owner_scoped_and_payload_bound(self):
        goal = self.create()
        replay = self.call('create_goal', title='论文', request_key='new')
        self.assertTrue(replay['replayed'])
        self.assertEqual(replay['goal']['goal_id'], goal['goal_id'])
        changed = self.call('create_goal', title='另一个', request_key='new')
        self.assertFalse(changed['applied'])
        self.assertEqual(changed['reason'], 'request_key_conflict')
        payload = dict(goal_id=goal['goal_id'], title='步骤', request_key='append', expected_version=1)
        first = self.call('append_step', **payload)
        self.assertEqual(self.call('append_step', **payload)['goal'], first['goal'])
        self.assertEqual(len(self.call('get_goal', goal_id=goal['goal_id'])['goal']['steps']), 2)
        bob = {**IDENTITY, 'principal': 'bob'}
        other = self.service.call('create_goal', {'title': '论文', 'request_key': 'new'}, bob)
        self.assertNotEqual(other['goal']['goal_id'], goal['goal_id'])

    def test_conflict_returns_current_and_does_not_overwrite(self):
        goal = self.create()
        args = dict(goal_id=goal['goal_id'], expected_version=1)
        first = self.call('append_step', **args, request_key='a', title='A')
        stale = self.call('append_step', **args, request_key='b', title='B')
        self.assertEqual(stale['reason'], 'version_conflict')
        self.assertEqual(stale['goal'], first['goal'])
        retry = self.call('append_step', **{**args, 'expected_version': 2}, request_key='c', title='B')
        self.assertEqual([s['title'] for s in retry['goal']['steps']], ['想清楚第一步', 'A', 'B'])

    def test_owner_and_profile_boundaries(self):
        goal = self.create()
        for identity in ({**IDENTITY, 'principal': 'bob'}, {**IDENTITY, 'profile': 'group'}):
            self.assertEqual(self.service.call('list_goals', {}, identity)['goals'], [])
            for op, args in [('get_goal', {}), ('delete_goal', {'request_key': 'x', 'expected_version': 1})]:
                receipt = self.service.call(op, {'goal_id': goal['goal_id'], **args}, identity)
                self.assertIsNone(receipt['goal'])
                self.assertEqual(receipt['reason'], 'not_found')
        with self.assertRaises(PermissionError):
            self.service.call('list_goals', {}, {'authenticated': False, 'principal': 'alice'})
        with self.assertRaises(GoalInputError):
            self.call('create_goal', title='X', owner='bob', request_key='spoof')

    def test_validation_and_deleted_mutations(self):
        for args in ({'title': ' ', 'request_key': 'x'}, {'title': 'X'}, {'title': ['X'], 'request_key': 'x'}):
            with self.assertRaises(GoalInputError):
                self.call('create_goal', **args)
        goal = self.create()
        base = dict(goal_id=goal['goal_id'], expected_version=1, request_key='invalid')
        for op, extra in [('append_step', {'title': ' '}), ('set_step_done', {'step_id': goal['steps'][0]['step_id'], 'done': 1})]:
            with self.assertRaises(GoalInputError):
                self.call(op, **base, **extra)
        self.call('delete_goal', **base)
        denied = self.call('append_step', goal_id=goal['goal_id'], expected_version=2, request_key='after', title='X')
        self.assertEqual(denied['reason'], 'deleted')
        self.assertEqual(self.call('summary')['goal_count'], 0)

    def test_concurrent_writes_and_summary(self):
        goal = self.create()
        def update(key):
            return self.call('append_step', goal_id=goal['goal_id'], expected_version=1, title=key, request_key=key)
        with ThreadPoolExecutor(max_workers=2) as workers:
            receipts = list(workers.map(update, ['thread-a', 'thread-b']))
        self.assertEqual(sum(r['applied'] for r in receipts), 1)
        self.assertEqual(sorted(str(r['reason']) for r in receipts), ['None', 'version_conflict'])
        summary = self.call('summary')
        self.assertEqual((summary['goal_count'], summary['step_count'], summary['completed_step_count']), (1, 2, 0))

    def test_zero_step_projection(self):
        goal = self.create()
        # Exercise an existing/imported goal with zero steps; normal create keeps prototype default.
        self.store.conn.execute('DELETE FROM mimi_goal_steps WHERE goal_id=?', (goal['goal_id'],))
        current = self.call('get_goal', goal_id=goal['goal_id'])['goal']
        self.assertEqual(current['progress'], {'completed': 0, 'total': 0, 'ratio': 0})


if __name__ == '__main__':
    unittest.main()
