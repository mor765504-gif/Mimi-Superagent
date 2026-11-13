import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_profiles import NativeReadback
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.runtime import Runtime
from server.app import App, Request
from server.shared.profiles_host import ProfilesHost
from server.shared.transport import ApiError
from deploy.mimi_cli.mimi_progress import install_managed_progress


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.core = NS(store=CoreStore(root/'core.db', root/'blobs'))
        self.addCleanup(self.core.store.close)
        self.identity = dict(authenticated=True, principal='owner', profile='default')
        self.port = object()
        scope = ('owner', 'default')
        self.host = ProfilesHost(self.core, selectors={scope:'owner'}, identity_for=lambda _: self.identity,
            scopes={scope:dict(clients={'default':object()}, native_port=self.port,
                bindings={'mimi':'default'}, config_revision='1', issuer_id='test',
                issuer_key=b'synthetic-key-12345678901234567890')})
        self.service = self.host.services[scope]
        self.native_path = root/'native.db'
        self.conn = sqlite3.connect(self.native_path, check_same_thread=False)
        self.addCleanup(self.conn.close)
        migrate(self.conn); self.conn.commit()
        self.native_store = Store(self.conn, lock=threading.Lock())
        self.epoch = self.native_store.acquire_writer('fixture')
        self.runtime = Runtime(self.native_store, object(), writer_epoch=self.epoch, resolve_binding=lambda _:None)
        kernel = NS(runner=NS(_mimi_orchestration=NS(runtime=self.runtime)))
        self.app = App()
        self.app.auth_provider = lambda _: self.identity
        self.cleanup = install_managed_progress(self.app, core_host=self.core, profile_host=self.host,
            kernel=kernel, loop=None, principal='owner', core_profile='default')
        self.route1 = self.create('one'); self.route2 = self.create('two')

    def create(self, key):
        r = self.service.reserve('mimi', key)
        a = self.service.mark_native_attempt(self.port, r['route_id'], r['revision'])
        return self.service.complete_native(self.port, NativeReadback(a['route_id'], a['attempt_id'], a['native_sid'], a['hermes_profile'], 'created'), a['revision'])

    def submit(self, route, key):
        sid = route['native_sid']; path = '/api/sessions/'+sid+'/chat'; body=b'{}'
        env = self.service.issue_turn(self.port, key, sid, 'POST', path, body)
        self.service.admit_turn(self.port, env, sid, 'default', 'POST', path, body)
        ref = {'scope':['owner','default'], 'operation_id':env['claims']['operation_id']}
        ctx = dict(principal_ref='native-user', scope_ref='native-chat', origin_event_id=key, writer_epoch=self.epoch, ui26_turn_ref=ref)
        node = dict(node_key='a', goal='private goal', context_refs=[], result_rule={'kind':'native_check','name':'fixture'}, execution_profile_ref='inherit', environment_ref='work', resource_claims={'cpu':1})
        out = self.runtime.submit_plan(ctx,key,1,[node],[])
        self.assertEqual(out['outcome'],'ACCEPTED')
        return out['refs']['a']

    def read(self, sid):
        return self.app.handle(Request('GET','/api/features/mimi_progress/sessions/'+sid,{},{}))[1]

    def test_rotation_during_read_rejects_snapshot(self):
        self.submit(self.route1, 'race')
        original = self.service.validate_operation
        def rotate(port, oid):
            result = original(port, oid)
            self.service.reconcile_lineage(self.port, self.route1['route_id'],
                self.route1['native_sid'], 'new-head', self.route1['revision'], lambda *_:True)
            return result
        self.service.validate_operation = rotate
        try:
            with self.assertRaises(ApiError) as raised:
                self.read(self.route1['native_sid'])
            self.assertEqual(raised.exception.code, 'SESSION_CHANGED')
        finally:
            self.service.validate_operation = original
        self.assertEqual(len(self.read('new-head')['tasks']), 1)

    def test_native_event_verification_and_unverified_are_distinct(self):
        tid = self.submit(self.route1, 'verification')
        task = self.native_store.get('tasks', tid)
        attempt_id = 'attempt1'
        basis = self.runtime._basis(task)
        native_ref = {'delegation_id': 'fixture'}
        with self.native_store.atomic(self.epoch):
            task['current_attempt'] = attempt_id
            self.native_store.put('tasks', tid, task)
            self.native_store.put('attempts', attempt_id, dict(attempt_id=attempt_id, task_id=tid,
                native_ref=native_ref, basis=basis, phase='RUNNING', quiet=False))
        self.runtime.record_native_event(dict(event_id='finish', attempt_id=attempt_id,
            native_ref=native_ref, native_seq=1, kind='execution_finished', evidence_ref='fixture',
            receipt_id='receipt', result_ref='mimi-' + 'a'*32 + ':result', basis=basis,
            receipt={'results':[{'summary':'Real result <text>', 'live_transcript':'/private/path'}]}))
        result = self.read(self.route1['native_sid'])['tasks'][0]
        self.assertEqual(result['state'], 'OPEN')
        self.assertEqual(result['results'][0]['verification'], 'unverified')
        self.assertEqual(result['goal'], 'private goal')
        self.assertEqual(result['results'][0]['summaries'], ['Real result <text>'])
        self.assertTrue(result['results'][0]['current'])
        self.assertNotIn('/private/path', str(result))
        self.assertEqual(result['results'][0]['result_ref'], 'mimi-' + 'a'*32 + ':result')
        self.assertEqual(result['approval'], 'unknown')
        # Exercise the runtime verifier itself; browser claims never set success.
        self.runtime.verifiers['fixture'] = lambda task, event: True
        self.runtime.record_native_event(dict(event_id='finish2', attempt_id=attempt_id,
            native_ref=native_ref, native_seq=2, kind='execution_finished', evidence_ref='fixture',
            receipt_id='receipt', result_ref='mimi-' + 'a'*32 + ':result', basis=basis,
            receipt={'results':[{'summary':'Real result <text>', 'live_transcript':'/private/path'}]}))
        result = self.read(self.route1['native_sid'])['tasks'][0]
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(result['results'][0]['verification'], 'verified')
        # Completed chat admission remains a valid route authority for durable work.
        task = self.native_store.get('tasks', tid)
        self.service.record_outcome(self.port, task['ui26_turn_ref']['operation_id'], state='completed')
        self.assertEqual(self.read(self.route1['native_sid'])['tasks'][0]['results'][0]['summaries'], ['Real result <text>'])
        # A later attempt makes the prior receipt historical; an event for another
        # attempt cannot supply the missing new result summary even with matching IDs.
        historical_id = task['result_id']
        with self.native_store.atomic(self.epoch):
            task['current_attempt'] = 'attempt2'; task['result_id'] = 'newresult'; task['disposition'] = 'OPEN'
            self.native_store.put('tasks', tid, task)
            self.native_store.put('attempts', 'attempt2', dict(attempt_id='attempt2', task_id=tid, native_ref={'delegation_id':'new'}, basis=basis, phase='RUNNING', quiet=False))
            self.native_store.put('results', 'newresult', dict(result_id='newresult', task_id=tid, attempt_id='attempt2', receipt_id='newreceipt', result_ref='newref', basis=basis, valid=True, verified=False))
            self.native_store.put('events', 'foreign', dict(event_id='foreign', kind='execution_finished', attempt_id='attempt1', native_ref=native_ref, receipt_id='newreceipt', result_ref='newref', result_id='newresult', basis=basis, receipt={'results':[{'summary':'FOREIGN'}]}))
        results = {r['result_id']:r for r in self.read(self.route1['native_sid'])['tasks'][0]['results']}
        self.assertFalse(results[historical_id]['current']); self.assertTrue(results['newresult']['current'])
        self.assertEqual(results['newresult']['receipt_state'], 'missing'); self.assertIsNone(results['newresult']['summaries'])
        self.assertNotIn('FOREIGN', str(results))

    def test_isolation_negative_result_rotation_reentry_and_cleanup(self):
        first = self.submit(self.route1,'first'); second = self.submit(self.route2,'second')
        with self.native_store.atomic(self.epoch):
            task = self.native_store.get('tasks', first)
            task['waiting_reason']='WAIT_INPUT'; self.native_store.put('tasks',first,task)
            self.native_store.put('results','invalid1',dict(result_id='invalid1',task_id=first,valid=False,verified=False,result_ref='/private/path'))
            self.native_store.put('results','unknown1',dict(result_id='unknown1',task_id=first,result_ref='/private/path'))
        projection = self.read(self.route1['native_sid'])
        self.assertEqual([r['task_id'] for r in projection['tasks']], [first])
        self.assertEqual([r['verification'] for r in projection['tasks'][0]['results']], ['invalid','unknown'])
        self.assertNotIn('/private/path', str(projection)); self.assertNotIn(second,str(projection))
        version = self.native_store.version
        self.assertEqual(self.read(self.route1['native_sid']),projection)
        self.assertEqual(self.native_store.version, version)  # GET did not write or replay
        reopened_conn = sqlite3.connect(self.native_path, check_same_thread=False)
        try:
            self.runtime.store = Store(reopened_conn, lock=threading.Lock())
            self.assertEqual(self.read(self.route1['native_sid']), projection)
        finally:
            self.runtime.store = self.native_store
            reopened_conn.close()
        rotated = self.service.reconcile_lineage(self.port,self.route1['route_id'],self.route1['native_sid'], 'rotated-sid',self.route1['revision'],lambda *_:True)
        self.assertEqual(self.read('rotated-sid')['tasks'][0]['task_id'], first)
        self.assertEqual(self.read(self.route1['native_sid'])['session_id'], 'rotated-sid')
        with self.assertRaises(ApiError): self.read('other-conversation')
        self.identity = dict(authenticated=True, principal='other', profile='default')
        with self.assertRaises(ApiError): self.read('rotated-sid')
        self.identity = dict(authenticated=True, principal='owner', profile='default')
        self.service.revoke(self.port,rotated['route_id'],rotated['revision'])
        with self.assertRaises(ApiError): self.read('rotated-sid')
        self.cleanup()
        with self.assertRaises(ApiError): self.read(self.route2['native_sid'])
        self.assertIsNotNone(self.native_store.get('tasks',second))

if __name__ == '__main__': unittest.main()
