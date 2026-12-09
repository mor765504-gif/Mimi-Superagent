"""Real Core Store/temp SQLite + explicit job-provider fixture, never live evidence."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from assisthub_core.store import Store, MIGRATIONS
from assisthub_core.ui26_routines import RoutineService, RoutineError

spec = importlib.util.spec_from_file_location('ui26_adapters', Path(__file__).resolve().parents[2] / 'deploy/hermes/ui26_routines.py')
adapters = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapters)
AUTH = {'authenticated':True, 'principal':'alice', 'profile':'private', 'allowed_sessions':['session-1'], 'allowed_seats':['seat-1']}


class JobFixture:
    """Only third-party authority is substituted; real Core/adapters are exercised."""
    def __init__(self):
        self.job = {'id':'native-1', 'enabled':True, 'name':'Morning', 'schedule':'0 8 * * *'}
        self.calls = []
        self.fail_after_effect = False
        self.no_effect = False
        self.result_fails = False

    def request(self, path, method='GET', body=None):
        self.calls.append((path, method, body))
        if path == '/api/jobs?include_disabled=true':
            return {'jobs':[dict(self.job)]}
        if method == 'POST':
            if not self.no_effect:
                self.job['enabled'] = path.endswith('/resume')
            if self.fail_after_effect:
                self.fail_after_effect = False
                raise OSError('fixture lost reply after durable provider write')
        return {'job':dict(self.job)}

    def result(self, job_id, ref):
        if self.result_fails:
            raise OSError('fixture result unavailable')
        return {'text':'Readable result <script>not markup</script>', 'result_ref':ref}


class RoutineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.fixture = JobFixture()
        self.provider = adapters.HermesJobs(self.fixture.request, self.fixture.result)
        self.binding = {'provider':'hermes','job_id':'native-1','name':'Morning','owner':'seat-1',
            'principals':['alice'], 'profile':'private','session_id':'session-1','timezone':'Asia/Shanghai',
            'history_complete':True,'guard_after':1,'inactivity_seconds':0}
        self.open_store(True)

    def open_store(self, migrate=False):
        self.store = Store(Path(self.tmp.name)/'core.db', Path(self.tmp.name)/'blobs')
        if migrate:
            schema = (Path(__file__).resolve().parents[1]/'assisthub_core/ui26_schema_routines_guard.sql').read_text()
            # I0 may register this exact fragment under a versioned filename.
            # Let the real Store apply it; only the unregistered owner baseline
            # needs explicit pending SQL. Never infer migration from table presence.
            registered = [version for version, path in MIGRATIONS if path.read_text() == schema]
            if registered:
                applied = int(self.store.conn.execute(
                    "SELECT value FROM schema_meta WHERE key='schema_version'"
                ).fetchone()[0])
                self.assertGreaterEqual(applied, max(registered))
            else:
                self.store.conn.executescript(schema)
        self.service = RoutineService(self.store, {'hermes':self.provider}, [self.binding], lambda:self.now)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def restart(self):
        self.store.close()
        self.open_store()

    def get(self):
        return self.service.call('get', {'provider':'hermes','job_id':'native-1'}, AUTH)

    def command(self, op='set_guard', **extra):
        self.seq = getattr(self, 'seq', 0) + 1
        p = {'provider':'hermes','job_id':'native-1','expected_version':self.get()['version'],
             'request_key':str(self.seq), **extra}
        return self.service.call(op, p, AUTH)

    def run_event(self, n, status='succeeded'):
        return self.service.record_terminal('hermes','native-1',str(n),status,self.now,'result-'+str(n))

    def assert_error(self, code, fn):
        with self.assertRaises(RoutineError) as caught:
            fn()
        self.assertEqual(caught.exception.code,code)

    def test_terminal_subscriber_reads_committed_row_retries_and_unsubscribes(self):
        seen = []
        def receive(provider, job_id, run_id):
            with self.store._lock:
                row = self.store.conn.execute(
                    'SELECT status FROM ui26_routine_runs WHERE provider=? AND job_id=? AND run_id=?',
                    (provider, job_id, run_id)).fetchone()
            seen.append((provider, job_id, run_id, row[0]))
        unsubscribe = self.service.subscribe_terminal(receive)
        self.assertTrue(self.run_event(1))
        self.assertFalse(self.run_event(1))
        self.assertEqual(seen, [('hermes', 'native-1', '1', 'succeeded')] * 2)
        unsubscribe()
        unsubscribe()
        self.assertTrue(self.run_event(2))
        self.assertEqual(len(seen), 2)

    def test_process_kill_between_source_and_pending_rolls_back(self):
        import signal
        import subprocess
        import sys
        from assisthub_core.ui26_profiles import NativeReadback
        from deploy.mimi_cli.mimi_inbox_sources import install_routine_locked
        from server.shared.profiles_host import ProfilesHost
        port=object()
        host=ProfilesHost(SimpleNamespace(store=self.store),selectors={('alice','private'):'owner'},
            identity_for=lambda _: AUTH,scopes={('alice','private'):dict(bindings={'mimi':'default'},
            config_revision='1',native_port=port,clients={'default':object()})})
        routes=host.services[('alice','private')]
        reserved=routes.reserve('mimi','kill-route');attempt=routes.mark_native_attempt(port,reserved['route_id'],reserved['revision'])
        route=routes.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
        self.binding.update(session_id=route['native_sid'],seat_id='mimi')
        self.service.bindings[('hermes','native-1')].update(session_id=route['native_sid'],seat_id='mimi')
        with self.store._lock:
            install_routine_locked(self.store.conn)
            state=self.service._load(('hermes','native-1'))
            state['native_history']={'complete':True,'native_completed':0}
            self.service._save(('hermes','native-1'),state)
        db,blobs=self.store.db_path,self.store.blob_dir
        self.store.close()
        child = r"""
import os, signal, sys
from assisthub_core.store import Store
from assisthub_core.ui26_routines import RoutineService
store=Store(sys.argv[1],sys.argv[2])
binding=dict(provider='hermes',job_id='native-1',principals=['alice'],profile='private',session_id=sys.argv[3],seat_id='mimi',timezone='UTC')
service=RoutineService(store,{},[binding])
def die(*args): os.kill(os.getpid(),signal.SIGKILL)
service._enqueue_terminal_locked=die
service.record_terminal('hermes','native-1','kill-run','succeeded','2026-01-01T00:00:00+00:00','result')
"""
        try:
            result=subprocess.run([sys.executable,'-c',child,db,blobs,route['native_sid']],capture_output=True,timeout=10)
        finally:
            self.open_store()
        self.assertEqual(result.returncode,-signal.SIGKILL,result.stderr.decode(errors='replace'))
        with self.store._lock:
            self.assertIsNone(self.store.conn.execute("SELECT 1 FROM ui26_routine_runs WHERE run_id='kill-run'").fetchone())
            self.assertIsNone(self.store.conn.execute("SELECT 1 FROM mimi_inbox_routine_pending WHERE run_id='kill-run'").fetchone())
            self.assertTrue(self.service._load(('hermes','native-1'))['native_history']['complete'])
        from unittest.mock import patch
        observed=[]
        remove=self.service.subscribe_terminal(lambda *event: observed.append(event))
        with patch.object(self.service,'_save_locked',side_effect=RuntimeError('state write failed')):
            with self.assertRaisesRegex(RuntimeError,'state write failed'):
                self.service.record_terminal('hermes','native-1','kill-run','succeeded',self.now,'result')
        with self.store._lock:
            self.assertFalse(self.store.conn.in_transaction)
            self.assertIsNone(self.store.conn.execute("SELECT 1 FROM ui26_routine_runs WHERE run_id='kill-run'").fetchone())
            self.assertIsNone(self.store.conn.execute("SELECT 1 FROM mimi_inbox_routine_pending WHERE run_id='kill-run'").fetchone())
            self.assertTrue(self.service._load(('hermes','native-1'))['native_history']['complete'])
        self.assertEqual(observed,[])
        self.assertTrue(self.service.record_terminal('hermes','native-1','kill-run','succeeded',self.now,'result'))
        self.assertEqual(observed,[('hermes','native-1','kill-run')]);remove()
        with self.store._lock:
            self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM mimi_inbox_routine_pending WHERE run_id='kill-run'").fetchone()[0],1)
            self.assertFalse(self.service._load(('hermes','native-1'))['native_history']['complete'])

    def test_pause_readback_restart_undo(self):
        paused = self.command(mode='pause')
        self.assertFalse(paused['enabled'])
        self.assertIn(('/api/jobs/native-1/pause','POST',{}), self.fixture.calls)
        self.restart()
        self.assertFalse(self.get()['enabled'])
        self.command('undo_guard', decision_ref=paused['guard']['decision_ref'])
        self.assertTrue(self.fixture.job['enabled'])

    def test_undo_never_resumes_prepaused(self):
        self.fixture.job['enabled'] = False
        paused = self.command(mode='pause')
        self.assertFalse(paused['guard']['changed_enabled'])
        self.command('undo_guard', decision_ref=paused['guard']['decision_ref'])
        self.assertFalse(self.get()['enabled'])
        self.assertFalse(any(c[1] == 'POST' for c in self.fixture.calls))

    def test_undo_conflicts_with_current_provider_configuration(self):
        paused = self.command(mode='pause')
        self.fixture.job['schedule'] = 'changed by other session'
        self.assert_error('CONFIGURATION_CONFLICT', lambda:self.command('undo_guard', decision_ref=paused['guard']['decision_ref']))
        self.assertFalse(self.fixture.job['enabled'])

    def test_manual_switch_invalidates_old_decision(self):
        paused = self.command(mode='pause')
        self.command('set_enabled', enabled=True)
        self.assert_error('DECISION_CONFLICT', lambda:self.command('undo_guard',decision_ref=paused['guard']['decision_ref']))

    def test_30_days_exact_boundary_restart(self):
        self.run_event(1)
        chosen = self.command(mode='snooze')
        self.now += timedelta(days=30, microseconds=-1)
        self.restart()
        self.assertFalse(self.get()['should_prompt'])
        self.now += timedelta(microseconds=1)
        actual = self.get()
        self.assertTrue(actual['should_prompt'])
        self.assertEqual(actual['guard']['suppress_until'],chosen['guard']['suppress_until'])
        self.assertIsNotNone(actual['prompt'])

    def test_20th_terminal_reprompts_duplicates_and_failures_count(self):
        self.run_event(0)
        chosen = self.command(mode='keep')
        for n in range(1,20):
            self.run_event(n, 'failed' if n%2 else 'succeeded')
            self.assertFalse(self.run_event(n, 'failed' if n%2 else 'succeeded'))
        self.restart()
        self.assertFalse(self.get()['should_prompt'])
        self.run_event(20, 'failed')
        self.assertTrue(self.get()['should_prompt'])
        self.assertEqual(self.get()['run_count'],chosen['guard']['remind_at_count'])
        for _ in range(3):
            self.assertEqual(self.get()['run_count'],21)

    def default_guard_policy(self):
        # Omit overrides so these regressions exercise product defaults (20 / 3 days).
        self.binding.pop('guard_after')
        self.binding.pop('inactivity_seconds')
        self.restart()

    def view_result(self, run_id):
        payload = {'provider':'hermes','job_id':'native-1','run_id':str(run_id)}
        loaded = self.service.call('result', payload, AUTH)
        return self.service.call('mark_result_viewed',
                                 {**payload, 'view_token':loaded['view_token']}, AUTH)

    def test_default_initial_trigger_keeps_count_and_inactivity_requirements(self):
        self.default_guard_policy()
        for n in range(19):
            self.run_event(n)
        self.now += timedelta(days=3)
        self.assertFalse(self.get()['should_prompt'])  # Old enough, fewer than 20.
        viewed = self.view_result(18)
        self.run_event(19)
        self.assertEqual(self.get()['run_count'],20)
        self.assertFalse(self.get()['should_prompt'])  # 20, but just viewed.
        self.now += timedelta(days=3, microseconds=-1)
        self.restart()
        self.assertFalse(self.get()['should_prompt'])
        self.now += timedelta(microseconds=1)
        initial = self.get()
        self.assertTrue(initial['should_prompt'])
        self.assertEqual(initial['last_viewed_at'],viewed['last_viewed_at'])
        self.assertIsNotNone(initial['prompt'])
        self.assertFalse(self.view_result(19)['should_prompt'])
        self.assertIsNone(self.get()['prompt'])

    def test_default_keep_20th_unique_terminal_recent_view_and_restart(self):
        self.default_guard_policy()
        for n in range(20):
            self.run_event(n)
        self.now += timedelta(days=3)
        self.assertTrue(self.get()['should_prompt'])
        chosen = self.command(mode='keep')
        self.assertEqual(chosen['guard']['remind_at_count'],40)
        consumer = adapters.RoutineConsumer(self.service,[AUTH])
        for n in range(20,39):
            self.now += timedelta(seconds=1)
            event = {'provider':'hermes','job_id':'native-1','run_id':str(n),
                     'status':'failed' if n%2 else 'succeeded',
                     'terminal_at':self.now,'result_ref':'result-'+str(n)}
            self.assertTrue(consumer.terminal(event)['inserted'])
            self.assertFalse(consumer.terminal(event)['inserted'])
        viewed = self.view_result(38)
        self.assertEqual(viewed['run_count'],39)
        self.assertFalse(viewed['should_prompt'])
        self.assertIsNone(viewed['prompt'])
        self.restart()
        consumer = adapters.RoutineConsumer(self.service,[AUTH])
        self.assertFalse(consumer.tick()[0]['items'][0]['should_prompt'])
        self.now += timedelta(seconds=1)
        event = {'provider':'hermes','job_id':'native-1','run_id':'39',
                 'status':'cancelled','terminal_at':self.now,'result_ref':'result-39'}
        terminal = consumer.terminal(event)
        self.assertTrue(terminal['inserted'])
        actual = terminal['projections'][0]['items'][0]
        self.assertEqual(actual['run_count'],40)
        self.assertEqual((actual['provider'],actual['job_id']),('hermes','native-1'))
        self.assertEqual(actual['last_viewed_at'],viewed['last_viewed_at'])
        self.assertTrue(actual['should_prompt'])  # One second since viewing, +20 reached.
        self.assertIsNotNone(actual['prompt'])
        self.assertFalse(consumer.terminal(event)['inserted'])
        self.restart()
        reloaded = self.get()
        self.assertEqual(reloaded['guard'],chosen['guard'])
        self.assertEqual(reloaded['run_count'],40)
        self.assertEqual(reloaded['prompt'],actual['prompt'])
        self.assertTrue(reloaded['should_prompt'])

    def test_default_snooze_exact_30x24h_recent_view_and_restart(self):
        self.default_guard_policy()
        for n in range(20):
            self.run_event(n)
        self.now += timedelta(days=3)
        self.assertTrue(self.get()['should_prompt'])
        chosen = self.command(mode='snooze')
        self.now += timedelta(hours=30*24, microseconds=-1)
        viewed = self.view_result(19)
        self.restart()
        self.assertFalse(self.get()['should_prompt'])
        self.now += timedelta(microseconds=1)
        actual = adapters.RoutineConsumer(self.service,[AUTH]).tick()[0]['items'][0]
        self.assertEqual(actual['observed_at'],chosen['guard']['suppress_until'])
        self.assertEqual(actual['last_viewed_at'],viewed['last_viewed_at'])
        self.assertTrue(actual['should_prompt'])
        self.assertIsNotNone(actual['prompt'])
        self.restart()
        self.assertEqual(self.get()['prompt'],actual['prompt'])

    def test_timeout_consumer_pauses_after_one_day_and_restart(self):
        self.run_event(1)
        initial = self.get()
        self.assertTrue(initial['should_prompt'])
        self.now += timedelta(days=1, microseconds=-1)
        self.assertTrue(self.get()['enabled'])
        self.restart()
        self.now += timedelta(microseconds=1)
        result = adapters.RoutineConsumer(self.service,[AUTH]).tick()[0]['items'][0]
        self.assertFalse(result['enabled'])
        self.assertEqual(result['guard']['mode'],'pause')
        self.assertFalse(self.get()['should_prompt'])

    def test_result_read_success_only_updates_viewed_time(self):
        self.run_event(1)
        self.fixture.result_fails = True
        with self.assertRaises(OSError):
            self.service.call('result', {'provider':'hermes','job_id':'native-1','run_id':'1'},AUTH)
        self.assertIsNone(self.get()['last_viewed_at'])
        self.fixture.result_fails = False
        loaded = self.service.call('result', {'provider':'hermes','job_id':'native-1','run_id':'1'},AUTH)
        self.assertIsNone(self.get()['last_viewed_at'])
        self.assert_error('VIEW_CONFLICT',lambda:self.service.call('mark_result_viewed', {'provider':'hermes','job_id':'native-1','run_id':'1','view_token':'wrong'},AUTH))
        self.service.call('mark_result_viewed', {'provider':'hermes','job_id':'native-1','run_id':'1','view_token':loaded['view_token']},AUTH)
        self.restart()
        self.assertIsNotNone(self.get()['last_viewed_at'])

    def test_lost_provider_reply_recovered_with_same_request_after_restart(self):
        p = {'provider':'hermes','job_id':'native-1','request_key':'lost-reply','expected_version':0,'mode':'pause'}
        self.fixture.fail_after_effect = True
        with self.assertRaises(OSError):
            self.service.call('set_guard',p,AUTH)
        self.assertFalse(self.fixture.job['enabled'])
        self.restart()
        result = self.service.call('set_guard',p,AUTH)
        self.assertTrue(result['guard']['previous_enabled'])
        self.assertTrue(result['guard']['changed_enabled'])
        self.assertEqual(len([c for c in self.fixture.calls if c[1]=='POST']),1)
        duplicate = self.service.call('set_guard',p,AUTH)
        self.assertEqual(duplicate['version'],result['version'])
        self.assert_error('REQUEST_CONFLICT', lambda:self.service.call('set_guard',{**p,'mode':'keep'},AUTH))

    def test_pending_guard_recovery_preserves_independent_result_view(self):
        self.run_event(1)
        p={'provider':'hermes','job_id':'native-1','request_key':'pending-view','expected_version':0,'mode':'pause'}
        self.fixture.fail_after_effect=True
        with self.assertRaises(OSError):
            self.service.call('set_guard',p,AUTH)
        result=self.service.call('result',{'provider':'hermes','job_id':'native-1','run_id':'1'},AUTH)
        viewed=self.service.call('mark_result_viewed',{'provider':'hermes','job_id':'native-1','run_id':'1','view_token':result['view_token']},AUTH)
        self.restart()
        recovered=self.service.call('set_guard',p,AUTH)
        self.assertEqual(recovered['last_viewed_at'],viewed['last_viewed_at'])
        self.assertIsNotNone(recovered['last_viewed_at'])

    def test_provider_readback_mismatch_never_succeeds(self):
        self.fixture.no_effect = True
        self.assert_error('READBACK_MISMATCH',lambda:self.command(mode='pause'))
        self.assertEqual(self.get()['version'],0)
        self.assertIsNone(self.get()['guard'])

    def test_auth_version_and_unknown_count(self):
        self.assert_error('ROUTINE_FORBIDDEN',lambda:self.service.call('get',{'provider':'hermes','job_id':'native-1'},{**AUTH,'principal':'mallory'}))
        self.assert_error('AUTH_REQUIRED',lambda:self.service.call('list',{},{}))
        self.assert_error('ROUTINE_FORBIDDEN',lambda:self.service.call('get',{'provider':'hermes','job_id':'native-1'},{**AUTH,'allowed_sessions':[]}))
        self.command(mode='snooze')
        self.assert_error('VERSION_CONFLICT',lambda:self.service.call('set_guard',{'provider':'hermes','job_id':'native-1','expected_version':0,'request_key':'old','mode':'keep'},AUTH))
        self.service.bindings[('hermes','native-1')]['history_complete']=False
        self.assertIsNone(self.get()['run_count'])
        self.assert_error('COUNT_UNKNOWN',lambda:self.command(mode='keep'))

    def test_timezone_naive_terminal_and_conflicting_replay_rejected(self):
        self.assert_error('INVALID_TIME',lambda:self.service.record_terminal('hermes','native-1','r','failed','2026-01-01T00:00:00'))
        self.run_event(1)
        self.assert_error('TERMINAL_CONFLICT',lambda:self.run_event(1,'failed'))
        self.service.bindings[('hermes','other-job')]={**self.binding,'job_id':'other-job'}
        self.assert_error('TERMINAL_CONFLICT',lambda:self.service.record_terminal('hermes','other-job','1','succeeded',self.now,'result-1'))

    def test_auto_pause_lost_reply_resumes_pending_journal(self):
        self.run_event(1)
        self.get()
        self.now+=timedelta(days=1)
        self.fixture.fail_after_effect=True
        with self.assertRaises(OSError):
            self.get()
        self.restart()
        value=self.get()
        self.assertFalse(value['enabled'])
        self.assertEqual(value['guard']['mode'],'pause')
        self.assertTrue(value['guard']['previous_enabled'])
        self.assertEqual(value['version'],1)

    def test_timer_binding_and_commands_preserve_source(self):
        calls=[]
        enabled=[True]
        def run(cmd, **options):
            calls.append(cmd)
            if 'show' in cmd:
                return SimpleNamespace(stdout='Id=bili.timer\nLoadState=loaded\nActiveState='+('active' if enabled[0] else 'inactive')+'\nUnitFileState='+('enabled' if enabled[0] else 'disabled')+'\nFragmentPath=/etc/systemd/system/bili.timer\nTimersCalendar=daily\n')
            enabled[0] = 'enable' in cmd
            return SimpleNamespace(stdout='')
        timer = adapters.SystemdTimers({'bili':'bili.timer'},run=run)
        binding = {**self.binding,'provider':'systemd','job_id':'bili'}
        service=RoutineService(self.store,{'systemd':timer},[binding],lambda:self.now)
        p={'provider':'systemd','job_id':'bili','request_key':'timer','expected_version':0,'mode':'pause'}
        value=service.call('set_guard',p,AUTH)
        self.assertEqual(value['provider'],'systemd')
        self.assertFalse(value['enabled'])
        self.assertIn(['systemctl','disable','--now','bili.timer'],calls)
        service.call('undo_guard',{**p,'request_key':'undo','expected_version':1,'decision_ref':value['guard']['decision_ref']},AUTH)
        self.assertTrue(enabled[0])
        self.assert_error('TIMER_FORBIDDEN',lambda:timer.read('ui-label'))

if __name__ == '__main__':
    unittest.main()
