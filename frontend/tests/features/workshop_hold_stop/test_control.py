"""Actual U17 adapters with actual isolated P1 SQLite/socket/Supervisor.

I0 host source is read-only; use namespace search paths, no copied host logic.
"""
from pathlib import Path
import sys
import json
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / '.local/backend'
I0 = ROOT.parent / 'I0'
sys.path[:0] = [str(ROOT), str(BACKEND), str(I0)]
import server
server.__path__ = [str(ROOT / 'server'), str(I0 / 'server')]
import server.shared
server.shared.__path__ = [str(ROOT / 'server/shared'), str(I0 / 'server/shared')]
from engineering.parallel_control.authority import Authority, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import (TaskSpec, RegisterTask, Transition, ClaimTask,
    ControlRequest, Attempt, from_wire, to_wire)
from engineering.parallel_control.ui26_workshop_hold import (WorkshopStore, WorkshopControlService,
    WorkshopControlClient, RESUME_RULE)
from engineering.parallel_control.runners import RunnerBinding
from engineering.parallel_control.supervisor import Supervisor, StartUnknown
from server.shared.workshop_control import WorkshopControl, HostBinding, WorkshopError
from server.features.workshop_hold_stop.feature import register
from server.app import App, Request
from server.shared.transport import ApiError

IDENTITY = dict(authenticated=True, principal='operator', profile=None, allowed_sessions=[], allowed_seats=[])


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='u17-', dir='/tmp')
        self.preserve_state = False
        self.addCleanup(self.finish_temp)
        self.root = Path(self.tmp.name).resolve()
        repo = self.root / 'repo'; repo.mkdir()
        self.authority = Authority(repos=(RepoBinding(repo_id='r', root=repo),), principals=(
            PrincipalBinding(principal_ref='c0', role='C0', repo_id='r'),
            PrincipalBinding(principal_ref='worker', role='EXECUTOR', repo_id='r'),
            PrincipalBinding(principal_ref='reader', role='READ_ONLY', repo_id='r')))
        self.authority.bootstrap('c0', controller_epoch=1)
        self.store = WorkshopStore(self.root / 'state', self.authority)
        self.addCleanup(lambda: self.store.close())
        self.service = WorkshopControlService(self.store, self.store.root / 'control.sock', self.authority).start()
        self.addCleanup(lambda: self.service.close())
        self.client = WorkshopControlClient(self.service.socket_path, self.authority.bind_channel('c0'))
        self.binding = RunnerBinding(runner_ref='worker', argv=(sys.executable, '-c', 'import time; time.sleep(120)'),
            cwd=repo, model_id='harmless-local-test', effort='high', cancel_grants=('cancel-test',))
        self.supervisor = Supervisor(self.root / 'processes', bindings=(self.binding,))
        self.control = WorkshopControl({('operator', 'r'): HostBinding(self.client, self.supervisor,
                                                                     'cancel-test', self.authority.confirm_exit)})
        self.app = App(root=ROOT, services={'workshop_control': self.control})
        self.app.set_auth_provider(lambda request: IDENTITY)
        register(self.app)
        self.process = None
        self.addCleanup(self.cleanup_process)
        spec = TaskSpec(task_id='task', repo_id='r', goal='U17 actual harmless process',
                        acceptance_refs=('gate',), base_sha='test', write_set=('work',))
        self.assertEqual(self.request('register_task', RegisterTask(task=spec)).status, 'ok')
        self.assertEqual(self.request('transition', Transition(entity_kind='task', entity_id='task', state='READY')).status, 'ok')

    def cleanup_process(self):
        if self.process is None:
            for attempt in self.store.snapshot('r').attempts:
                if not (self.supervisor.root / attempt.attempt_id).exists():
                    continue
                observation = self.supervisor.reconcile(attempt.attempt_id)
                if observation.process_ref is not None:
                    self.process = observation.process_ref
                elif not observation.confirmed_terminal:
                    self.preserve_state = True
        if self.process is not None:
            self.supervisor.cancel(self.process, 'cancel-test')
            try:
                self.until(lambda: self.supervisor.inspect(self.process).confirmed_terminal)
            except AssertionError:
                self.preserve_state = True
                raise

    def finish_temp(self):
        if self.preserve_state:
            # Do not delete journals for an uncertain owned process. This is
            # still a failed cleanup assertion, never converted into a pass.
            self.tmp._finalizer.detach()
            record = dict(root=str(self.root), reason='unverified_test_process_cleanup',
                          process_ref=to_wire(self.process) if self.process is not None else None)
            out = ROOT / 'tests/features/workshop_hold_stop/evidence/cleanup-preserved.jsonl'
            with out.open('a') as stream:
                stream.write(json.dumps(record) + '\n')
        else:
            self.tmp.cleanup()

    def until(self, check):
        deadline = time.monotonic() + 20
        while not check():
            self.assertLess(time.monotonic(), deadline, 'no expected receipt before deadline')
            time.sleep(.02)

    def request(self, action, payload):
        return self.client.dispatch(ControlRequest(request_id=uuid.uuid4().hex,
            expected_revision=self.client.snapshot('r').revision, action=action, payload=payload))

    def target(self, **extra):
        view = self.client.snapshot('r')
        task = view.tasks[0]
        return dict(repo_id='r', task_id='task', attempt_id=task.current_attempt_id,
                    expected_revision=view.revision, request_key=uuid.uuid4().hex, **extra)

    def call(self, operation, payload=None):
        return self.control.call(operation, payload or self.target(), IDENTITY)

    def route(self, operation, body):
        return self.app.handle(Request(method='POST', path='/api/features/workshop_hold_stop/' + operation,
                                       query={}, headers={}, json=body))

    def launch(self):
        result = self.request('claim', ClaimTask(task_id='task', runner_ref='worker'))
        self.assertEqual(result.status, 'ok', result.reason)
        attempt = from_wire(Attempt, dict(result.data['attempt']))
        try:
            self.process = self.supervisor.start_controlled(attempt, self.binding, client=self.client, repo_id='r')
        except StartUnknown:
            # A loaded host may miss the native three-second start ack. Reconcile
            # the retained attempt/token; never call start again or respawn it.
            self.until(lambda: self.supervisor.reconcile(attempt.attempt_id).state != 'UNKNOWN')
            self.process = self.supervisor.reconcile(attempt.attempt_id).process_ref
            published = self.supervisor.publish_control(attempt.attempt_id, client=self.client,
                repo_id='r', confirm_exit=self.authority.confirm_exit)
            self.assertEqual(published.status, 'ok', published.reason)
        return attempt

    def test_ready_hold_atomic_persistent_replay_and_resume(self):
        p = self.target(reason='等待新证据', resume_rule=RESUME_RULE)
        p.pop('attempt_id')
        code, reply = self.route('hold', p)
        self.assertEqual(code, 200)
        self.assertEqual(reply['data']['hold']['reason'], '等待新证据')
        self.assertEqual(self.client.snapshot('r').tasks[0].state, 'BLOCKED')
        self.assertEqual(self.request('claim', ClaimTask(task_id='task', runner_ref='worker')).status, 'blocked')
        self.assertEqual(self.route('hold', p)[1], reply)
        with self.assertRaises(ApiError) as changed:
            self.route('hold', dict(p, reason='changed'))
        self.assertEqual(changed.exception.code, 'CONTROL_DENIED')
        # A generic READY cannot bypass the manual hold.
        self.assertEqual(self.request('transition', Transition(entity_kind='task', entity_id='task', state='READY')).status, 'blocked')
        self.service.close(); self.store.close()
        self.store = WorkshopStore(self.root / 'state', self.authority)
        self.service = WorkshopControlService(self.store, self.store.root / 'control.sock', self.authority).start()
        self.client = WorkshopControlClient(self.service.socket_path, self.authority.bind_channel('c0'))
        self.assertEqual(self.client.holds('r')[0]['reason'], '等待新证据')
        result = self.client.resume(repo_id='r', task_id='task', request_key='resume',
                                    expected_revision=self.client.snapshot('r').revision)
        self.assertEqual(result.status, 'ok', result.reason)
        self.assertFalse(self.client.holds('r')[0]['active'])
        self.assertEqual(self.client.snapshot('r').tasks[0].state, 'READY')
        self.assertEqual(self.request('claim', ClaimTask(task_id='task', runner_ref='worker')).status, 'ok')

    def test_real_running_hold_cancel_confirmation_release_resume(self):
        attempt = self.launch()
        self.route('hold', self.target(reason='暂停重试'))
        self.assertTrue(self.supervisor.process_alive(self.process.pid))
        self.assertEqual(self.client.snapshot('r').attempts[0].state, 'RUNNING')
        with self.assertRaises(ApiError) as active:
            self.route('resume', self.target())
        self.assertEqual(active.exception.code, 'CONTROL_BLOCKED')
        code, receipt = self.route('stop', self.target())
        self.assertEqual((code, receipt['state'], receipt['confirmed']), (200, 'CANCEL_REQUESTED', False))
        self.assertTrue(self.client.snapshot('r').claims)
        with self.assertRaises(ApiError):
            self.route('release', self.target())
        self.until(lambda: self.supervisor.inspect(self.process).state == 'CANCELLED')
        # A terminal file without host registration is insufficient for release.
        without_registrar = WorkshopControl({('operator', 'r'): HostBinding(self.client, self.supervisor, 'cancel-test')})
        with self.assertRaises(WorkshopError):
            without_registrar.call('inspect', self.target(), IDENTITY)
        self.assertTrue(self.client.snapshot('r').claims)
        code, observed = self.route('inspect', self.target())
        self.assertEqual(code, 200)
        self.assertEqual(observed['workers'][0]['state'], 'CANCELLED')
        self.assertIsNotNone(self.authority.exit_receipt(attempt.attempt_id))
        self.assertTrue(observed['claims'])
        self.route('release', self.target())
        self.assertFalse(self.client.snapshot('r').claims)
        self.route('resume', self.target())
        self.assertEqual(self.client.snapshot('r').tasks[0].state, 'READY')
        # Old observation/request cannot stop a successor.
        old = self.target()
        self.request('claim', ClaimTask(task_id='task', runner_ref='worker'))
        with self.assertRaises(ApiError) as stale:
            self.route('stop', old)
        self.assertEqual(stale.exception.code, 'STALE_ATTEMPT')

    def test_unknown_retains_claims_requery_no_unverified_signal(self):
        attempt = self.launch()
        self.request('transition', Transition(entity_kind='attempt', entity_id=attempt.attempt_id,
                                              state='UNKNOWN', process_ref=self.process))
        # Reproduce unresolved identity by a boot mismatch in the actual
        # supervisor's own observation (fixture fault, not a fake state machine).
        with patch('engineering.parallel_control.supervisor.boot_identity', return_value='another-boot'):
            receipt = self.call('stop')
            self.assertEqual(receipt['state'], 'UNKNOWN')
            self.assertFalse(receipt['confirmed'])
            self.assertFalse((self.supervisor.root / attempt.attempt_id / 'cancel.json').exists())
            for _ in range(2):
                observed = self.call('inspect')
                self.assertEqual(observed['workers'][0]['state'], 'UNKNOWN')
                self.assertTrue(observed['claims'])
            with self.assertRaises(WorkshopError):
                self.call('release')
        self.assertTrue(self.supervisor.process_alive(self.process.pid))

    def test_identity_scope_revision_and_read_models(self):
        self.launch()
        view = self.call('snapshot', {'repo_id': 'r'})
        self.assertEqual(view['workers'][0]['model'], 'harmless-local-test')
        self.assertEqual(view['source'], 'ControlClient.snapshot')
        self.assertGreater(view['observed_at'], 0)
        for identity in ({}, dict(IDENTITY, principal='other'), dict(IDENTITY, authenticated=False)):
            with self.assertRaises(WorkshopError):
                self.control.call('snapshot', {'repo_id': 'r'}, identity)
        for body in (dict(self.target(), pid=self.process.pid), dict(self.target(), repo_id='other')):
            with self.assertRaises(WorkshopError): self.call('stop', body)
        stale = self.target(); stale['expected_revision'] -= 1
        with self.assertRaises(WorkshopError) as error: self.call('stop', stale)
        self.assertEqual(error.exception.code, 'STALE_REVISION')
        self.assertEqual(self.supervisor.inspect(self.process).state, 'RUNNING')
        reader = WorkshopControlClient(self.service.socket_path, self.authority.bind_channel('reader'))
        denied = reader.hold(repo_id='r', task_id='task', reason='denied', request_key='reader',
                             expected_revision=self.client.snapshot('r').revision)
        self.assertEqual(denied.status, 'denied')
        self.assertEqual(self.client.holds('r'), [])
        # Typed generic consumer port preserves actual P1 authorization.
        request = ControlRequest(request_id='forged-lifecycle', expected_revision=view['revision'],
            action='transition', payload=Transition(entity_kind='attempt',
                entity_id=view['attempts'][0]['attempt_id'], state='CANCELLED'))
        with self.assertRaises(WorkshopError) as forged:
            self.call('dispatch', {'repo_id': 'r', 'request': to_wire(request)})
        self.assertEqual(forged.exception.code, 'HOST_LIFECYCLE_ONLY')
        self.assertTrue(self.call('events', {'repo_id': 'r'})['events'])

    def test_missing_identity_host_and_companion_never_return_sample_success(self):
        request = Request(method='GET', path='/api/features/workshop_hold_stop/snapshot',
                          query={'repo_id': ['r']}, headers={})
        self.app.auth_provider = lambda request: None
        with self.assertRaises(ApiError) as anonymous:
            self.app.handle(request)
        self.assertEqual(anonymous.exception.status, 401)
        unbound = App(root=ROOT)
        unbound.set_auth_provider(lambda request: IDENTITY)
        register(unbound)
        with self.assertRaises(ApiError) as missing:
            unbound.handle(request)
        self.assertEqual((missing.exception.status, missing.exception.code), (503, 'WORKSHOP_UNAVAILABLE'))
        from engineering.parallel_control.service import ControlClient
        base = ControlClient(self.service.socket_path, self.authority.bind_channel('c0'))
        ordinary = WorkshopControl({('operator', 'r'): HostBinding(base)})
        self.assertIsNone(ordinary.call('snapshot', {'repo_id': 'r'}, IDENTITY)['holds'])
        with self.assertRaises(WorkshopError) as companion:
            ordinary.call('hold', self.target(reason='test'), IDENTITY)
        self.assertEqual((companion.exception.status, companion.exception.code), (503, 'HOLD_COMPANION_UNAVAILABLE'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
