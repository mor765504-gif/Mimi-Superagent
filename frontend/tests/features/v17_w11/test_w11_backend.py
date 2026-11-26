"""W11 Seam-5 backend integration tests: real Runtime, NativeWorkshop, Progress, and HTTP routes."""
import asyncio
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from types import SimpleNamespace

from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_profiles import NativeReadback
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.runtime import Runtime
from deploy.mimi_cli.mimi_workshop import build as build_workshop
from deploy.mimi_cli.mimi_progress import install_managed_progress
from server.app import App, Request
from server.shared.profiles_host import ProfilesHost
from server.shared.transport import ApiError
from server.features.workshop_hold_stop.feature import register as register_hold_stop
from server.features.mimi_tasks.feature import register as register_mimi_tasks


class _ControlledExecutor:
    def __init__(self):
        self.started = []
        self.stopped = []

    async def ensure_started(self, attempt_id, basis, execution_binding):
        self.started.append(attempt_id)
        return {'status': 'BOUND', 'native_ref': {'delegation_id': 'mimi-' + attempt_id[:32].ljust(32, '0')}}

    async def request_stop(self, attempt_id, native_ref, stop_id):
        self.stopped.append(attempt_id)
        return {'status': 'STOP_REQUESTED', 'native_ref': native_ref}

    async def observe(self, attempt_id):
        return {'status': 'RUNNING'}

    async def recovery_snapshot(self, attempt_id):
        return {'events': []}

    async def deliver(self, delivery_id, native_ref, input, basis):
        return {'status': 'QUEUED'}


class W11BackendIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        (self.repo / 'README.md').write_text('fixture\n')
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'add', 'README.md'], check=True)
        subprocess.run(
            ['git', '-C', str(self.repo), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
             'commit', '-qm', 'init'],
            check=True,
        )
        self.core = CoreStore(self.root / 'core.db', self.root / 'blobs')
        self.addCleanup(self.core.close)
        self.conn = sqlite3.connect(self.root / 'native.db', check_same_thread=False)
        self.addCleanup(self.conn.close)
        migrate(self.conn)
        self.conn.commit()
        self.store = Store(self.conn, lock=threading.RLock())
        self.epoch = self.store.acquire_writer('w11-backend-test')
        self.scope = ('owner', 'default')
        self.port = object()
        self.identity = dict(authenticated=True, principal='owner', profile='default')
        self.profiles = ProfilesHost(
            SimpleNamespace(store=self.core),
            selectors={self.scope: 'sel'},
            identity_for=lambda _: self.identity,
            scopes={
                self.scope: dict(
                    bindings={'mimi': 'default'},
                    config_revision='1',
                    native_port=self.port,
                    clients={'default': object()},
                    issuer_id='test',
                    issuer_key=b'x' * 32,
                )
            },
        )
        self.c1 = self.profiles.services[self.scope]
        r = self.c1.reserve('mimi', 'create-sess')
        a = self.c1.mark_native_attempt(self.port, r['route_id'], r['revision'])
        self.route = self.c1.complete_native(
            self.port,
            NativeReadback(a['route_id'], a['attempt_id'], a['native_sid'], 'default', 'created'),
            a['revision'],
        )
        sid = self.route['native_sid']
        path = '/api/sessions/' + sid + '/chat'
        env = self.c1.issue_turn(self.port, 'turn-1', sid, 'POST', path, b'{}')
        self.admitted = self.c1.admit_turn(self.port, env, native_sid=sid, hermes_profile='default', method='POST', path=path, body=b'{}')
        self.turn_ref = {'scope': list(self.scope), 'operation_id': self.admitted['operation_id']}

        self.executor = _ControlledExecutor()

        class _C1Client:
            def __init__(self, c1, port, scope):
                self._c1, self._port, self._scope = c1, port, scope

            def call(self, requested_scope, operation, **values):
                if requested_scope != list(self._scope) or operation != 'validate':
                    raise PermissionError('scope')
                return self._c1.validate_operation(self._port, values['operation_id'])

        class _Resolver:
            def __init__(self, c1, port, scope):
                self.runner = SimpleNamespace(_ui26_native_client=_C1Client(c1, port, scope))

            def resolve(self, task):
                return {
                    'resource_capacities': {'cpu': 3},
                    **({k: task[k] for k in ('environment_id', 'node_id', 'window_id') if task.get(k)}),
                }

        self.runtime = Runtime(
            self.store, self.executor, writer_epoch=self.epoch,
            resolve_binding=_Resolver(self.c1, self.port, self.scope).resolve,
            interval=0.05,
        )
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.runtime._loop = self.loop
        self.addCleanup(self._stop_loop)

        options, _ = build_workshop(
            core_host=SimpleNamespace(store=self.core),
            profile_host=self.profiles,
            native=self.runtime,
            scope=self.scope,
            workspace=self.repo,
            repo_id='w11-repo',
            state_dir=self.root,
            execution_profiles={'seat-a': {'source_profile': 'default'}, 'seat-b': {'source_profile': 'default'}},
        )
        self.app = App(services={
            **options['services'],
            'mimi_profiles': self.profiles,
            'workshop_setup': {'configured': True, 'repo_id': 'w11-repo'},
        })
        self.app.set_auth_provider(lambda _: self.identity)
        register_hold_stop(self.app)
        register_mimi_tasks(self.app)
        self.progress_cleanup = install_managed_progress(
            self.app,
            core_host=SimpleNamespace(store=self.core),
            profile_host=self.profiles,
            kernel=SimpleNamespace(runner=SimpleNamespace(_mimi_orchestration=SimpleNamespace(runtime=self.runtime))),
            loop=self.loop,
            principal='owner',
            core_profile='default',
        )

    def _stop_loop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
        self.loop.close()

    def _pump(self, count=4):
        async def run():
            for _ in range(count):
                await self.runtime.pump()
        asyncio.run_coroutine_threadsafe(run(), self.loop).result(10)

    def _req(self, method, path, body=None, query=None):
        return self.app.handle(Request(method, path, query or {}, {}, json=body))[1]

    def test_runtime_console_projections_targeted_controls_and_disconnect_safety(self):
        ctx = dict(
            principal_ref='p', scope_ref='s', origin_event_id='ev-plan',
            writer_epoch=self.epoch, ui26_turn_ref=self.turn_ref,
        )
        nodes = [
            dict(
                node_key='root', goal='Coordinate VM task', context_refs=[],
                result_rule={'kind': 'native_check', 'name': 'check'},
                execution_profile_ref='seat-a', environment_ref='work',
                environment_id='env:vm:worker-1', node_id='node:mini-a', window_id='win:cua:10',
                resource_claims={'cpu': 1},
            ),
            dict(
                node_key='sibling', goal='Independent background worker', context_refs=[],
                result_rule={'kind': 'native_check', 'name': 'check'},
                execution_profile_ref='seat-b', environment_ref='work',
                resource_claims={'cpu': 1},
            ),
            dict(
                node_key='child', goal='Dependent child step', context_refs=[],
                parent_task_id='root',
                result_rule={'kind': 'native_check', 'name': 'check'},
                execution_profile_ref='seat-a', environment_ref='work',
                resource_claims={'cpu': 1},
            ),
        ]
        edges = [dict(upstream='root', downstream='child', required_revision=1)]
        sub = self.runtime.submit_plan(ctx, 'plan-w11', 1, nodes, edges)
        self.assertEqual(sub['outcome'], 'ACCEPTED')
        tid_root, tid_sib, tid_child = sub['refs']['root'], sub['refs']['sibling'], sub['refs']['child']
        self._pump(5)

        att_root = self.store.get('attempts', self.store.get('tasks', tid_root)['current_attempt'])
        att_sib = self.store.get('attempts', self.store.get('tasks', tid_sib)['current_attempt'])
        self.runtime.record_native_event(dict(
            event_id='ev-r1', attempt_id=att_root['attempt_id'], native_ref=att_root['native_ref'],
            native_seq=1, kind='execution_started', evidence_ref='log:root-1',
            summary='Running VM automation',
        ))
        self.runtime.record_native_event(dict(
            event_id='ev-r2', attempt_id=att_root['attempt_id'], native_ref=att_root['native_ref'],
            native_seq=2, kind='waiting_takeover', evidence_ref='log:root-takeover',
            reason='Captcha or login takeover needed', prompt='Please sign in',
            window_id='win:cua:10',
        ))
        self.runtime.record_native_event(dict(
            event_id='ev-s1', attempt_id=att_sib['attempt_id'], native_ref=att_sib['native_ref'],
            native_seq=1, kind='execution_started', evidence_ref='log:sib-1',
            summary='Processing sibling job',
        ))

        # 1. Verify workshop_hold_stop/console and mimi_tasks/runtime-console parity
        wh_console = self._req('GET', '/api/features/workshop_hold_stop/console')
        mt_console = self._req('GET', '/api/features/mimi_tasks/runtime-console')
        self.assertTrue(mt_console['configured'])
        self.assertEqual(wh_console['repo_id'], 'w11-repo')
        self.assertEqual(mt_console['repo_id'], 'w11-repo')
        console = mt_console['console']

        self.assertEqual(console['seat_occupancy']['occupied'], 2)
        self.assertEqual(console['seat_occupancy']['capacity'], 3)
        self.assertEqual(len(console['locks']), 2)
        self.assertEqual(len(console['waiting_takeover']), 1)
        self.assertEqual(console['waiting_takeover'][0]['task_id'], tid_root)
        self.assertEqual(len(console['queues']), 1)
        self.assertEqual(console['queues'][0]['task_id'], tid_child)
        self.assertEqual(console['queues'][0]['waiting_reason'], 'WAIT_DEPENDENCY')
        self.assertEqual(console['disconnect_policy'], 'client_disconnect_preserves_workers')

        by_id = {n['task_id']: n for n in console['task_tree']}
        self.assertEqual(by_id[tid_root]['child_task_ids'], [tid_child])
        self.assertEqual(by_id[tid_child]['parent_task_id'], tid_root)
        self.assertEqual(by_id[tid_root]['environment_id'], 'env:vm:worker-1')
        self.assertEqual(by_id[tid_root]['node_id'], 'node:mini-a')
        self.assertEqual(by_id[tid_root]['window_id'], 'win:cua:10')
        # Sibling omitted node_id/window_id -> stays None
        self.assertIsNone(by_id[tid_sib]['node_id'])
        self.assertIsNone(by_id[tid_sib]['window_id'])
        self.assertIn('log:root-1', by_id[tid_root]['log_refs'])

        # 2. Verify mimi_progress projection includes takeover/env/node/window without path leaks
        prog = self._req('GET', '/api/features/mimi_progress/sessions/' + self.route['native_sid'])
        prog_by_id = {t['task_id']: t for t in prog['tasks']}
        self.assertEqual(prog_by_id[tid_root]['waiting_reason'], 'waiting_takeover')
        self.assertEqual(prog_by_id[tid_root]['environment_id'], 'env:vm:worker-1')
        self.assertEqual(prog_by_id[tid_root]['node_id'], 'node:mini-a')
        self.assertEqual(prog_by_id[tid_root]['window_id'], 'win:cua:10')
        self.assertTrue(prog_by_id[tid_root]['takeover']['pending'])
        self.assertIsNone(prog_by_id[tid_sib]['node_id'])

        # 3. Verify wildcard/missing target intervention is rejected
        for bad_op, bad_body in (
            ('stop', {'repo_id': 'w11-repo', 'task_id': '*', 'attempt_id': att_root['attempt_id']}),
            ('stop', {'repo_id': 'w11-repo', 'task_id': tid_root, 'attempt_id': ''}),
            ('hold', {'repo_id': 'w11-repo', 'task_id': 'all'}),
        ):
            with self.assertRaises(ApiError) as err:
                self._req('POST', '/api/features/workshop_hold_stop/' + bad_op, bad_body)
            self.assertEqual(err.exception.code, 'INVALID_TARGET')

        # 4. P0 Live intervention: hold + stop ONLY tid_root; sibling MUST remain running & unheld
        rev = self._req('GET', '/api/features/workshop_hold_stop/snapshot', query={'repo_id': ['w11-repo']})['revision']
        held = self._req('POST', '/api/features/workshop_hold_stop/hold', {
            'repo_id': 'w11-repo', 'task_id': tid_root, 'expected_revision': rev,
            'request_key': 'hold-root', 'reason': 'P0 console hold',
            'resume_rule': 'manual_after_terminal_and_claims_released',
        })
        self.assertTrue(held['admission_held'])

        rev = self._req('GET', '/api/features/workshop_hold_stop/snapshot', query={'repo_id': ['w11-repo']})['revision']
        stopped = self._req('POST', '/api/features/workshop_hold_stop/stop', {
            'repo_id': 'w11-repo', 'task_id': tid_root, 'attempt_id': att_root['attempt_id'],
            'expected_revision': rev, 'request_key': 'stop-root',
        })
        self.assertEqual(stopped['state'], 'STOP_REQUESTED')
        self._pump(3)

        self.assertEqual(self.executor.stopped, [att_root['attempt_id']])
        after = self._req('GET', '/api/features/workshop_hold_stop/console')['console']
        after_by_id = {n['task_id']: n for n in after['task_tree']}
        self.assertTrue(after_by_id[tid_root]['stop_requested'])
        self.assertFalse(after_by_id[tid_sib]['stop_requested'])
        self.assertFalse(after_by_id[tid_sib]['admission_held'])
        self.assertEqual(after_by_id[tid_sib]['phase'], 'RUNNING')

        # 5. Closing client progress route NEVER cancels sibling worker
        self.progress_cleanup()
        self.assertEqual(self.executor.stopped, [att_root['attempt_id']])
        self.assertFalse(self.store.get('tasks', tid_sib)['stop_requested'])
        self.assertEqual(self.store.get('attempts', att_sib['attempt_id'])['phase'], 'RUNNING')

    def test_unconfigured_and_unauthenticated_console_are_truthful(self):
        app = App()
        app.set_auth_provider(lambda _: self.identity)
        register_mimi_tasks(app)
        res = app.handle(Request('GET', '/api/features/mimi_tasks/runtime-console', {}, {}))[1]
        self.assertFalse(res['configured'])
        self.assertIsNone(res['console'])
        self.assertEqual(res['reason'], 'WORKSHOP_UNCONFIGURED')

        app.auth_provider = lambda _: None
        with self.assertRaises(ApiError) as unauth:
            app.handle(Request('GET', '/api/features/mimi_tasks/runtime-console', {}, {}))
        self.assertEqual(unauth.exception.status, 401)


if __name__ == '__main__':
    unittest.main()
