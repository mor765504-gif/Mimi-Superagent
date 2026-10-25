import tempfile
import unittest
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from assisthub_core.store import Store
from assisthub_core.groups import GroupsService, GroupError

AUTH = dict(authenticated=True, principal='alice', profile='work', allowed_sessions=['main'], allowed_seats=['seat.a', 'seat.b'])

class GroupsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        self.store.conn.executescript((Path(__file__).parents[1] / 'assisthub_core/ui26_schema_groups.sql').read_text())
        self.service = GroupsService(self.store)
    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()
    def call(self, op, **args):
        return self.service.call(op, args, AUTH)
    def create(self, key='new', kind='group'):
        item = self.call('reserve', kind=kind, name='Research', members=['seat.a', 'seat.b'] if kind=='group' else [], request_key=key)
        return self.call('activate', resource_id=item['resource_id'])
    def test_persistence_conflict_replay_and_removed_member_dispatch(self):
        group = self.create()
        replay = self.call('reserve', kind='group', name='Research', members=['seat.a','seat.b'], request_key='new')
        self.assertEqual(group['session_id'], replay['session_id'])
        changed = self.call('update', resource_id=group['resource_id'], members=['seat.b'], expected_version=1, request_key='remove')
        self.assertEqual(changed['version'], 2)
        self.assertEqual(changed, self.call('update', resource_id=group['resource_id'], members=['seat.b'], expected_version=1, request_key='remove'))
        with self.assertRaises(GroupError) as conflict:
            self.call('update', resource_id=group['resource_id'], name='Stale', expected_version=1, request_key='stale')
        self.assertEqual(conflict.exception.code, 'VERSION_CONFLICT')
        self.assertEqual(conflict.exception.details['current']['version'], 2)
        sent=[]
        with self.assertRaises(GroupError) as denied:
            self.service.dispatch(dict(group_id=group['resource_id'], session_id=group['session_id'], seat_id='seat.a', expected_version=2), AUTH, lambda route: sent.append(route))
        self.assertEqual(denied.exception.code, 'MEMBER_REMOVED')
        self.assertEqual(sent, [])
        self.service.dispatch(dict(group_id=group['resource_id'], session_id=group['session_id'], seat_id='seat.b', expected_version=2), AUTH, lambda route: sent.append(route))
        self.assertEqual(sent[0]['member_version'], 2)
        self.store.close()
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        self.service = GroupsService(self.store)
        self.assertEqual(self.call('list')[0]['members'], ['seat.b'])
    def test_delete_is_scoped_and_identity_is_host_only(self):
        group, side = self.create(), self.create('side', 'side')
        deleted = self.call('delete', resource_id=group['resource_id'], expected_version=1, request_key='delete')
        self.assertEqual(deleted['state'], 'deleted')
        self.assertEqual(self.call('session_binding',session_id=group['session_id'])['state'],'deleted')
        self.assertIsNone(self.service.call('session_binding',{'session_id':side['session_id']},{**AUTH,'principal':'mallory'}))
        self.assertEqual([x['resource_id'] for x in self.call('list')], [side['resource_id']])
        for identity in ({**AUTH, 'principal':'mallory'}, {**AUTH, 'profile':'private'}):
            with self.assertRaises(GroupError):
                self.service.call('get', {'resource_id':side['resource_id']}, identity)
        with self.assertRaises(GroupError):
            self.call('reserve', kind='group', name='bad', members=['seat.other'], request_key='bad')
    def test_dispatch_admission_orders_before_member_removal(self):
        group=self.create()
        admitted=threading.Event()
        release=threading.Event()
        removal_started=threading.Event()
        def admit(route):
            admitted.set()
            self.assertTrue(release.wait(5))
            return route
        def remove():
            removal_started.set()
            return self.call('update', resource_id=group['resource_id'], members=['seat.b'], expected_version=1, request_key='ordered-remove')
        with ThreadPoolExecutor(max_workers=2) as pool:
            turn=pool.submit(self.service.dispatch, dict(group_id=group['group_id'],session_id=group['session_id'],seat_id='seat.a',expected_version=1), AUTH, admit)
            self.assertTrue(admitted.wait(5))
            mutation=pool.submit(remove)
            self.assertTrue(removal_started.wait(5))
            try:
                self.assertFalse(mutation.done(), 'membership cannot commit during an earlier admission')
            finally:
                release.set()
            self.assertEqual(turn.result(5)['member_version'],1)
            self.assertEqual(mutation.result(5)['version'],2)
        with self.assertRaises(GroupError):
            self.service.dispatch(dict(group_id=group['group_id'],session_id=group['session_id'],seat_id='seat.a',expected_version=2),AUTH,lambda route:self.fail('removed member must not dispatch'))

    def test_request_key_payload_mismatch_and_wrong_session(self):
        group=self.create()
        with self.assertRaises(GroupError) as mismatch:
            self.call('reserve', kind='group', name='Different', members=['seat.a','seat.b'], request_key='new')
        self.assertEqual(mismatch.exception.code, 'REQUEST_KEY_REUSED')
        with self.assertRaises(GroupError):
            self.service.dispatch(dict(group_id=group['resource_id'], session_id='main', seat_id='seat.a', expected_version=1), AUTH, lambda r: self.fail('must not dispatch'))

if __name__ == '__main__': unittest.main()
