"""Actual pinned native scheduler/storage/output + temporary real Core Store.

No live provider, systemd or external send. Native no_agent scripts run locally;
the scheduler, job store, execution ledger and host tick remain real.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

BACKEND = Path(__file__).resolve().parents[3]
LAB = BACKEND.parents[1]
NATIVE = LAB / 'tests/features/routines_guard/repair3/native'
sys.path[:0] = [str(BACKEND), str(BACKEND/'core')]
from assisthub_core.store import Store
from assisthub_core.ui26_routines import RoutineService, RoutineError, dispatch_host
from deploy.hermes.ui26_routines import HermesJobs, RoutineConsumer
from deploy.hermes import ui26_routines_hook as hooks

AUTH = {'authenticated': True, 'principal': 'native-owner', 'profile': 'isolated',
        'allowed_sessions': ['native-session'], 'allowed_seats': ['native-seat']}
PRODUCER = {**AUTH, 'routine_producer': True}


class NativeHooksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='u22-native-lifecycle-')
        cls.root = Path(cls.temp.name).resolve()
        cls.source = cls.root/'native'
        shutil.copytree(NATIVE, cls.source)
        hooks.patch_native(cls.source, apply=True)
        cls.home = cls.root/'profile'
        cls.home.mkdir()
        (cls.home/'scripts').mkdir()
        (cls.home/'scripts/success.py').write_text('print("native output")\n')
        (cls.home/'scripts/failure.py').write_text('print("native failure"); raise SystemExit(7)\n')
        cls.prior_home = os.environ.get('HERMES_HOME')
        os.environ['HERMES_HOME'] = str(cls.home)
        # Native runtime resolves all configuration inside this disposable home.
        os.environ.pop('INVOCATION_ID', None)
        sys.path.insert(0, str(cls.source))
        import cron.scheduler as scheduler
        import cron.jobs as jobs
        import cron.executions as executions
        cls.scheduler, cls.jobs, cls.executions = scheduler, jobs, executions

    @classmethod
    def tearDownClass(cls):
        hooks._HOOK = None
        if cls.prior_home is None:
            os.environ.pop('HERMES_HOME', None)
        else:
            os.environ['HERMES_HOME'] = cls.prior_home
        cls.temp.cleanup()

    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.sequence = 0
        self.scheduler._hermes_now = self.jobs._hermes_now = self.executions._hermes_now = lambda: self.now
        self.job = self.jobs.create_job(prompt='local routine test', schedule='every 1h',
            name='U22 disposable native job', deliver='local', repeat=None,
            script='success.py', no_agent=True)
        self.job_id = self.job['id']
        self.db = self.root/(self.job_id + '.db')
        self.binding = {'provider': 'hermes', 'job_id': self.job_id, 'name': 'Local native',
            'owner': 'native-seat', 'seat_id': 'native-seat', 'session_id': 'native-session',
            'principals': ['native-owner'], 'profile': 'isolated', 'timezone': 'Asia/Shanghai',
            'history_complete': False}
        self.open_store(migrate=True)

    def open_store(self, migrate=False):
        self.store = Store(self.db, self.root/(self.job_id+'-blobs'))
        if migrate:
            self.store.conn.executescript((BACKEND/'core/assisthub_core/ui26_schema_routines_guard.sql').read_text())
        results = hooks.NativeResults(self.home/'cron/output')
        self.provider = HermesJobs(self.request, results)
        self.service = RoutineService(self.store, {'hermes': self.provider}, [self.binding], lambda: self.now)
        self.port = hooks.NativeServicePort(self.service, PRODUCER)
        self.consumer = RoutineConsumer(self.port, [PRODUCER])
        self.hook = hooks.NativeRoutineHook(self.consumer, self.port, self.home, [self.job_id])
        hooks._HOOK = None
        hooks.configure(self.hook)

    def request(self, path, method='GET', body=None):
        # In-process host transport calls the actual pinned native jobs authority.
        if path.endswith('/pause'):
            self.jobs.pause_job(self.job_id)
        elif path.endswith('/resume'):
            self.jobs.resume_job(self.job_id)
        return {'job': self.jobs.get_job(self.job_id)}

    def tearDown(self):
        self.store.close()
        hooks._HOOK = None
        self.jobs.remove_job(self.job_id)

    def restart(self):
        self.store.close()
        self.open_store()

    def get(self):
        return self.service.call('get', {'provider': 'hermes', 'job_id': self.job_id}, AUTH)

    def decide(self, mode):
        self.sequence += 1
        return self.service.call('set_guard', {'provider': 'hermes', 'job_id': self.job_id,
            'mode': mode, 'expected_version': self.get()['version'],
            'request_key': 'native-'+str(self.sequence)}, AUTH)

    def execute(self, failed=False):
        self.jobs.update_job(self.job_id, {'script': 'failure.py' if failed else 'success.py'})
        job = self.jobs.get_job(self.job_id)
        execution = self.executions.create_execution(self.job_id, source='u22-isolated-worker')
        job['execution_id'] = execution['id']
        self.assertIsNotNone(self.executions.mark_execution_running(execution['id']))
        # Enter the native detached-worker body with a real ledger claim. The
        # OS/systemd launch transport is C0's separate Linux boundary; it is not
        # replaced by a fake successful launcher or invoked on this Mac.
        previous = os.environ.get('_HERMES_CRON_EXTERNAL_WORKER')
        os.environ['_HERMES_CRON_EXTERNAL_WORKER'] = execution['id']
        try:
            self.assertTrue(self.scheduler.run_one_job(job))
        finally:
            if previous is None:
                os.environ.pop('_HERMES_CRON_EXTERNAL_WORKER', None)
            else:
                os.environ['_HERMES_CRON_EXTERNAL_WORKER'] = previous
        row = self.executions.get_execution(job['execution_id'])
        self.assertEqual(row['status'], 'failed' if failed else 'completed', row)
        self.assertEqual(row['job_id'], self.job_id)
        return row

    def view_result(self, run_id):
        reply = self.service.call('result', {'provider': 'hermes', 'job_id': self.job_id,
            'run_id': run_id}, AUTH)
        self.service.call('mark_result_viewed', {'provider': 'hermes', 'job_id': self.job_id,
            'run_id': run_id, 'view_token': reply['view_token']}, AUTH)
        return reply

    def test_native_lifecycle_result_failure_replay_restart_tick(self):
        first = self.execute()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        view = self.get()
        self.assertEqual(view['run_count'], 1)
        self.assertEqual(view['runs'][0]['run_id'], first['id'])
        result = self.view_result(first['id'])
        self.assertIn('native output', result['result']['text'])
        second = self.execute(failed=True)
        self.restart()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        actual = self.get()
        self.assertEqual(actual['run_count'], 2)
        self.assertEqual({r['status'] for r in actual['runs']}, {'succeeded', 'failed'})
        self.hook.terminal(second)
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertEqual(self.get()['run_count'], 2)
        self.assertIn('native failure', self.view_result(second['id'])['result']['text'])
        # Native filenames may be overwritten in the same second. No stale body
        # may masquerade as this execution's result.
        if actual['runs'][0]['result_ref'].split('@')[0] == result['result']['result_ref'].split('@')[0]:
            with self.assertRaises(RoutineError) as caught:
                self.view_result(first['id'])
            self.assertEqual(caught.exception.code, 'RESULT_CHANGED')

    def test_default_keep_20_boundary_through_native_producer(self):
        for n in range(20):
            self.execute(failed=bool(n % 2))
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.now += timedelta(days=3)
        self.assertTrue(self.get()['should_prompt'])
        self.assertEqual(self.decide('keep')['guard']['remind_at_count'], 40)
        for n in range(19):
            last = self.execute(failed=bool(n % 2))
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertEqual(self.get()['run_count'], 39)
        self.view_result(last['id'])
        self.restart()
        self.assertFalse(self.get()['should_prompt'])
        last = self.execute()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        actual = self.get()
        self.assertEqual(actual['run_count'], 40)
        self.assertTrue(actual['should_prompt'])
        self.assertIsNotNone(actual['prompt'])
        self.restart()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertTrue(self.get()['should_prompt'])
        self.assertEqual(self.get()['run_count'], 40)

    def test_default_snooze_and_idle_tick_exact_boundary_restart(self):
        for _ in range(20):
            last = self.execute()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.now += timedelta(days=3)
        chosen = self.decide('snooze')
        self.now += timedelta(days=30, microseconds=-1)
        self.view_result(last['id'])
        self.restart()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertFalse(self.get()['should_prompt'])
        self.now += timedelta(microseconds=1)
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertTrue(self.get()['should_prompt'])
        self.assertEqual(self.get()['guard']['suppress_until'], chosen['guard']['suppress_until'])
        self.restart()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertTrue(self.get()['should_prompt'])

    def test_history_gap_and_unknown_remain_lower_bound(self):
        self.execute()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertEqual(self.get()['run_count'], 1)
        self.jobs.update_job(self.job_id, {'repeat': {'times': None, 'completed': 8}})
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertIsNone(self.get()['run_count'])
        self.assertEqual(self.get()['observed_run_count'], 1)
        self.assertEqual(self.get()['coverage'], 'lower_bound')

    def test_native_unknown_dead_owner_is_not_a_completed_run(self):
        self.execute()
        child = subprocess.run([sys.executable, '-c',
            'import sys; sys.path.insert(0,sys.argv[1]); from cron.executions import create_execution; '
            'print(create_execution(sys.argv[2],source="isolated-abandoned-owner")["id"])',
            str(NATIVE.resolve()), self.job_id], capture_output=True, text=True, check=True,
            env={'PATH': os.environ['PATH'], 'PYTHONDONTWRITEBYTECODE': '1',
                 'HERMES_HOME': str(self.home)}, timeout=15)
        execution_id = child.stdout.strip()
        self.assertGreaterEqual(self.executions.recover_interrupted_executions(), 1)
        self.assertEqual(self.executions.get_execution(execution_id)['status'], 'unknown')
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertIsNone(self.get()['run_count'])
        self.assertEqual(self.get()['observed_run_count'], 1)
        self.assertNotIn(execution_id, {r['run_id'] for r in self.get()['runs']})

    def test_new_native_terminal_preserves_open_prompt_deadline(self):
        for _ in range(20):
            self.execute()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.now += timedelta(days=3)
        opened = self.get()['prompt']
        self.assertIsNotNone(opened)
        self.now += timedelta(hours=12)
        self.execute()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertEqual(self.get()['prompt'], opened)
        self.restart()
        self.now += timedelta(hours=12)
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        self.assertFalse(self.get()['enabled'])
        self.assertEqual(self.get()['guard']['mode'], 'pause')

    def test_result_paths_symlink_overwrite_and_cross_job(self):
        row = self.execute()
        self.scheduler.tick(verbose=False, can_dispatch=lambda: False)
        ref = self.get()['last_result_ref']
        self.assertIsInstance(ref, str)
        for invalid in ('../secret@sha256:'+'0'*64, '/etc/passwd@sha256:'+'0'*64,
                        'other/2026-01-01_00-00-00.md@sha256:'+'0'*64):
            with self.assertRaises(RoutineError):
                self.hook.results(self.job_id, invalid)
        path = self.home/'cron/output'/ref.split('@')[0]
        outside = self.root/'outside.md'; outside.write_text('private outside')
        path.unlink(); path.symlink_to(outside)
        with self.assertRaises(RoutineError):
            self.hook.results(self.job_id, ref)
        path.unlink(); path.write_text('replacement')
        with self.assertRaises(RoutineError) as caught:
            self.hook.results(self.job_id, ref)
        self.assertEqual(caught.exception.code, 'RESULT_CHANGED')

    def test_producer_selector_denial_scope_and_ipc_port(self):
        import socketserver
        from threading import Thread
        from assisthub_core.core_protocol import CoreClient, encode, make_response
        args = {'provider': 'hermes', 'job_id': self.job_id, 'run_id': 'opaque-run'}
        denied = dispatch_host(self.service, {'browser': AUTH},
            {'selector': 'browser', 'operation': 'native_evidence', 'args': args}, privileged=True)
        self.assertEqual(denied['routine_error']['code'], 'PRODUCER_REQUIRED')
        service = self.service
        class Handler(socketserver.StreamRequestHandler):
            def handle(inner):
                request = json.loads(inner.rfile.readline())
                result = dispatch_host(service, {'producer': PRODUCER}, request['args'], privileged=True)
                inner.wfile.write(encode(make_response(request['id'], result)))
        socket_temp = tempfile.TemporaryDirectory(prefix='u22-ipc-', dir='/tmp')
        path = str(Path(socket_temp.name)/'owner.sock')
        server = socketserver.ThreadingUnixStreamServer(path, Handler)
        thread = Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            port = hooks.CoreNativePort(CoreClient(path), 'producer')
            self.assertEqual(port.observe('native_evidence', args), {})
            with self.assertRaises(RoutineError):
                port.observe('native_evidence', {**args, 'job_id': 'unbound'})
            row = self.execute()
            self.assertFalse(port.record_terminal('hermes', self.job_id, row['id'],
                'succeeded', row['finished_at'], self.get()['last_result_ref']))
        finally:
            server.shutdown(); server.server_close(); thread.join()
            socket_temp.cleanup()
        old_home = os.environ['HERMES_HOME']
        try:
            os.environ['HERMES_HOME'] = str(self.root/'other-profile')
            self.assertIsNone(self.hook.tick())
            self.assertIsNone(self.hook.terminal({'job_id': self.job_id}))
        finally:
            os.environ['HERMES_HOME'] = old_home

    def test_native_audit_exact_identity_and_unknown_attempt_cost(self):
        # Calls the actual pinned _FireAudit.write and native usage JSONL writer
        # under the same installed execution-context wrapper as run_one_job.
        row = self.execute()
        @hooks.observe_execution
        def emit(job):
            audit = self.scheduler._FireAudit(job, job['id'], 'external-model-fixture')
            audit.write({'prompt_tokens': 17, 'completion_tokens': None}, None)
            return audit.fire_id
        fire = emit({'id': self.job_id, 'execution_id': row['id']})
        self.restart()
        usage = self.service.usage(AUTH)
        item = usage['native_items'][0]
        self.assertEqual((item['execution_id'], item['fire_id']), (row['id'], fire))
        self.assertEqual(item['prompt_tokens'], 17)
        self.assertIsNone(item['completion_tokens'])
        self.assertIsNone(item['core_attempt_id'])
        self.assertIsNone(item['cost'])
        self.assertEqual(usage['native_coverage'], 'lower_bound')
        self.assertEqual(usage['items'], [])

    def test_patch_pin_idempotence_and_mismatch_refusal(self):
        self.assertEqual(hooks.patch_native(self.source, apply=True), [])
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)/'native'; shutil.copytree(NATIVE, source)
            target = source/'cron/executions.py'
            target.write_text(target.read_text()+'\n# different source\n')
            original = (source/'cron/scheduler.py').read_bytes()
            with self.assertRaises(ValueError):
                hooks.patch_native(source, apply=True)
            self.assertEqual((source/'cron/scheduler.py').read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
