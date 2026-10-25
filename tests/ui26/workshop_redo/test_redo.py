"""Real isolated SQLite/AF_UNIX/Supervisor tests, harmless local Python runners."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from engineering.parallel_control.authority import Authority, RepoBinding, PrincipalBinding, AcceptanceGate, Grant
from engineering.parallel_control.contracts import (ClaimTask, ControlRequest, RegisterTask,
    TaskSpec, Transition, from_wire, Attempt, RecordEvidence, EvidenceRecord)
from engineering.parallel_control.runners import RunnerBinding, ProcessObservation
from engineering.parallel_control.service import ControlService, ControlClient
from engineering.parallel_control.store import Store
from engineering.parallel_control.supervisor import Supervisor, StartUnknown
from engineering.parallel_control.ui26_workshop_redo import WorkshopRedo, RedoError


class RedoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='u18-', dir='/tmp')
        self.root = Path(self.tmp.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.auth = Authority(repos=(RepoBinding(repo_id='r', root=self.repo),),
                              principals=(PrincipalBinding(principal_ref='c0', role='C0', repo_id='r'),
                                          PrincipalBinding(principal_ref='runner', role='WORKER', repo_id='r'),
                                          PrincipalBinding(principal_ref='fixture-reviewer', role='LUNA', repo_id='r', grant_ref='review')),
                              grants=(Grant(grant_ref='review', principal_ref='fixture-reviewer', repo_id='r', actions=('record_evidence',)),),
                              acceptance_gates=(AcceptanceGate(acceptance_ref='gate', candidate_sha='fixed', target_sha='target',
                                  environment_ref='test', dependency_digest='dep', fixture_digest='fixture', assertion_digest='assert',
                                  command_ref='test', trusted_producers=('fixture-reviewer',)),))
        self.auth.bootstrap('c0', controller_epoch=1)
        self.store = Store(self.root / 'state', self.auth)
        self.service = ControlService(self.store, self.root / 'state' / 'c.sock', self.auth).start()
        self.client = ControlClient(self.service.socket_path, self.auth.bind_channel('c0'))
        self.binding = RunnerBinding(runner_ref='runner', argv=(sys.executable, '-c',
            "import os,time; from pathlib import Path; print('u18 harmless result',flush=True)\n"
            "while not Path(str(os.getpid())+'.exit').exists(): time.sleep(.02)"),
            cwd=self.repo, model_id='synthetic', effort='high', cancel_grants=('cancel',))
        self.supervisor = getattr(type(self), 'supervisor_type', Supervisor)(self.root / 'processes', bindings=(self.binding,))
        self.identity = {'authenticated': True, 'principal': 'operator'}
        self.host = self.make_host()

    def make_host(self):
        return WorkshopRedo(client=self.client, supervisor=self.supervisor, repo_id='r',
            journal_root=self.root / 'redo', cancel_grant='cancel', confirm_exit=self.auth.confirm_exit,
            authorize=lambda identity, op, task: identity.get('principal') == 'operator')

    def tearDown(self):
        try:
            for attempt in self.client.snapshot('r').attempts:
                observed = self.supervisor.reconcile(attempt.attempt_id)
                if observed.process_ref and not observed.confirmed_terminal:
                    (self.repo / (str(observed.process_ref.pid) + '.exit')).touch()
                    self.supervisor.cancel(observed.process_ref, 'cancel')
                    self.until(lambda: self.supervisor.reconcile(attempt.attempt_id).confirmed_terminal)
        finally:
            self.service.close()
            self.store.close()
            self.tmp.cleanup()

    def until(self, check):
        deadline = time.monotonic() + 15
        while not check():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.03)

    def dispatch(self, action, payload):
        reply = self.client.dispatch(ControlRequest(request_id=os.urandom(12).hex(),
            expected_revision=self.client.snapshot('r').revision, action=action, payload=payload))
        self.assertEqual(reply.status, 'ok', reply.reason)
        return reply

    def launch(self):
        self.dispatch('register_task', RegisterTask(task=TaskSpec(task_id='task', repo_id='r',
            goal='original goal', acceptance_refs=('gate',), base_sha='fixed', write_set=('src/owned',))))
        self.dispatch('transition', Transition(entity_kind='task', entity_id='task', state='READY'))
        reply = self.dispatch('claim', ClaimTask(task_id='task', runner_ref='runner'))
        attempt = from_wire(Attempt, dict(reply.data['attempt']))
        # Same-attempt continuation is part of the native acknowledgement
        # protocol; a busy host may outlast Supervisor's initial 3-second wait.
        process = None
        def launched():
            nonlocal process
            try:
                process = self.supervisor.start_controlled(attempt, self.binding, client=self.client, repo_id='r')
                return True
            except StartUnknown:
                return False
        self.until(launched)
        return attempt, process

    def payload(self, key='request'):
        view = self.client.snapshot('r')
        task = next(t for t in view.tasks if t.spec.task_id == 'task')
        return dict(task_id='task', attempt_id=task.current_attempt_id,
                    request_key=key, expected_version=view.revision)

    def call_until(self, operation, payload, expected):
        if operation == 'collect':
            attempt = next(a for a in self.client.snapshot('r').attempts if a.attempt_id == payload['attempt_id'])
            (self.repo / (str(attempt.process_ref.pid) + '.exit')).touch()
        result = None
        def check():
            nonlocal result
            result = self.host.call('workshop_redo.' + operation, payload, self.identity)
            return result['status'] == expected
        self.until(check)
        return result

    def test_running_redo_waits_then_starts_new_generation_and_keeps_evidence(self):
        old, process = self.launch()
        payload = self.payload()
        first = self.host.call('workshop_redo.redo', payload, self.identity)
        self.assertEqual(first['status'], 'pending')
        view = self.client.snapshot('r')
        self.assertEqual(len(view.attempts), 1)
        self.assertTrue(any(c.owner_ref == old.attempt_id for c in view.claims))
        result = self.call_until('redo', payload, 'started')
        self.assertNotEqual(old.attempt_id, result['attempt_id'])
        self.assertEqual(result['generation'], 2)
        self.assertFalse(result['linked'])
        view = self.client.snapshot('r')
        previous = next(a for a in view.attempts if a.attempt_id == old.attempt_id)
        self.assertTrue(previous.result_refs)
        terminal = next(ref for ref in previous.result_refs if ref.endswith('/terminal.json'))
        self.assertTrue(Path(terminal).is_file())
        self.assertEqual(json.loads(Path(terminal).read_text())['state'], previous.state)
        self.assertEqual(previous.process_ref, process)
        self.assertFalse(any(c.owner_ref == old.attempt_id for c in view.claims))
        self.assertEqual(self.make_host().call('workshop_redo.redo', payload, self.identity), result)
        self.assertEqual(len(self.client.snapshot('r').attempts), 2)
        projection = self.host.call('workshop_redo.tasks', {}, self.identity)
        self.assertTrue(projection['events'])
        self.assertTrue(all(e['seq'] and e['event_id'] for e in projection['events']))
        self.assertEqual(projection['links'][0]['old_attempt_id'], old.attempt_id)

    def test_unknown_old_attempt_retains_claim_and_does_not_start(self):
        old, _ = self.launch()
        with patch.object(self.supervisor, 'reconcile', return_value=ProcessObservation(process_ref=None, state='UNKNOWN')):
            result = self.host.call('workshop_redo.redo', self.payload(), self.identity)
        self.assertEqual(result['status'], 'pending')
        self.assertEqual(len(self.client.snapshot('r').attempts), 1)
        self.assertTrue(any(c.owner_ref == old.attempt_id for c in self.client.snapshot('r').claims))

    def test_cancel_identity_race_stays_pending_without_new_claim(self):
        from engineering.parallel_control.runners import CancelReceipt
        old, process = self.launch()
        with patch.object(self.supervisor, 'cancel_controlled', return_value=CancelReceipt(
                process_ref=process, state='UNKNOWN', confirmed=False, reason='process_identity_unverified')):
            result = self.host.call('workshop_redo.redo', self.payload(), self.identity)
        self.assertEqual(result['status'], 'pending')
        self.assertEqual(len(self.client.snapshot('r').attempts), 1)
        self.assertTrue(any(c.owner_ref == old.attempt_id for c in self.client.snapshot('r').claims))

    def test_collect_durable_terminal_then_review_ready_without_acceptance(self):
        old, _ = self.launch()
        payload = self.payload()
        self.assertEqual(self.host.call('workshop_redo.collect', payload, self.identity)['status'], 'pending')
        result = self.call_until('collect', payload, 'collected')
        self.assertEqual(result['task_state'], 'REVIEW_READY')
        self.assertTrue(result['result_refs'])
        self.assertEqual(self.client.snapshot('r').claims, ())
        self.assertTrue(self.auth.exit_receipt(old.attempt_id))
        self.assertEqual(self.make_host().call('workshop_redo.collect', payload, self.identity), result)

    def test_cancelled_task_creates_related_task_and_really_starts(self):
        old, _ = self.launch()
        self.dispatch('transition', Transition(entity_kind='task', entity_id='task', state='CANCEL_REQUESTED'))
        payload = self.payload('cancelled')
        # Finish the confirmed cancellation via redo's real controlled cancel path.
        self.host.call('workshop_redo.redo', payload, self.identity)
        self.until(lambda: self.supervisor.reconcile(old.attempt_id).confirmed_terminal)
        self.supervisor.publish_control(old.attempt_id, client=self.client, repo_id='r', confirm_exit=self.auth.confirm_exit)
        self.dispatch('transition', Transition(entity_kind='task', entity_id='task', state='CANCELLED'))
        result = self.call_until('redo', payload, 'started')
        self.assertTrue(result['linked'])
        self.assertNotEqual(result['task_id'], 'task')
        view = self.client.snapshot('r')
        target = next(t for t in view.tasks if t.spec.task_id == result['task_id'])
        self.assertNotIn('task', target.spec.dependencies)
        self.assertEqual(next(t for t in view.tasks if t.spec.task_id == 'task').state, 'CANCELLED')
        self.assertEqual(next(a for a in view.attempts if a.attempt_id == result['attempt_id']).state, 'RUNNING')

    def test_accepted_and_changed_spec_use_related_task(self):
        old, _ = self.launch()
        self.call_until('collect', self.payload('collect'), 'collected')
        self.dispatch('transition', Transition(entity_kind='task', entity_id='task', state='INTEGRATION_READY'))
        reviewer = ControlClient(self.service.socket_path, self.auth.bind_channel('fixture-reviewer'))
        evidence = EvidenceRecord(evidence_id='fixture-evidence', producer='fixture-reviewer', candidate_sha='fixed',
            target_sha='target', environment_ref='test', dependency_digest='dep', fixture_digest='fixture',
            assertion_digest='assert', command_ref='test', observed_at=time.time(), outcome='PASS',
            output_refs=('isolated-fixture-test',), valid_until=time.time()+60)
        reply = reviewer.dispatch(ControlRequest(request_id='fixture-review', expected_revision=self.client.snapshot('r').revision,
                                                 action='record_evidence', payload=RecordEvidence(evidence=evidence)))
        self.assertEqual(reply.status, 'ok', reply.reason)
        self.dispatch('transition', Transition(entity_kind='task', entity_id='task', state='ACCEPTED', evidence_refs=('fixture-evidence',)))
        payload = self.payload('accepted')
        result = self.call_until('redo', payload, 'started')
        self.assertTrue(result['linked'])
        self.assertEqual(next(t for t in self.client.snapshot('r').tasks if t.spec.task_id == 'task').state, 'ACCEPTED')

    def test_changed_spec_creates_new_task_and_preserves_source(self):
        old, _ = self.launch()
        from engineering.parallel_control.contracts import to_wire
        payload = self.payload()
        payload['task_spec'] = to_wire(self.client.snapshot('r').tasks[0].spec)
        payload['task_spec']['goal'] = 'changed goal'
        result = self.call_until('redo', payload, 'started')
        tasks = self.client.snapshot('r').tasks
        self.assertEqual(next(t for t in tasks if t.spec.task_id == 'task').spec.goal, 'original goal')
        self.assertEqual(next(t for t in tasks if t.spec.task_id == result['task_id']).spec.goal, 'changed goal')

    def test_lost_claim_ack_replays_exact_request_once(self):
        old, _ = self.launch()
        self.call_until('collect', self.payload('collect'), 'collected')
        payload = self.payload('claim-ack')
        dispatch = self.client.dispatch
        lost = False
        def drop(request):
            nonlocal lost
            result = dispatch(request)
            if isinstance(request.payload, ClaimTask) and not lost:
                lost = True
                raise ConnectionError('lost real claim acknowledgement')
            return result
        with patch.object(self.client, 'dispatch', side_effect=drop):
            with self.assertRaises(ConnectionError):
                self.host.call('workshop_redo.redo', payload, self.identity)
        self.host = self.make_host()
        result = self.call_until('redo', payload, 'started')
        self.assertEqual(len(self.client.snapshot('r').attempts), 2)
        self.assertEqual(result['generation'], 2)

    def test_start_unknown_never_creates_third_attempt(self):
        self.launch()
        self.call_until('collect', self.payload('collect'), 'collected')
        payload = self.payload('unknown-start')
        dispatch = self.client.dispatch
        def drop(request):
            result = dispatch(request)
            if getattr(request.payload, 'state', None) == 'STARTING':
                raise ConnectionError('lost starting ack')
            return result
        with patch.object(self.client, 'dispatch', side_effect=drop):
            with self.assertRaises(ConnectionError):
                self.host.call('workshop_redo.redo', payload, self.identity)
        result = self.host.call('workshop_redo.redo', payload, self.identity)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(len(self.client.snapshot('r').attempts), 2)
        self.assertEqual(len(list(self.supervisor.root.glob('*/running.json'))), 1)

    def test_revision_request_key_and_host_permission_fenced(self):
        self.launch()
        payload = self.payload()
        stale = dict(payload, expected_version=0)
        with self.assertRaises(RedoError) as raised:
            self.host.call('workshop_redo.redo', stale, self.identity)
        self.assertEqual(raised.exception.code, 'STALE_STATE')
        with self.assertRaises(RedoError):
            self.host.call('workshop_redo.redo', payload, dict(self.identity, principal='other'))
        self.host.call('workshop_redo.redo', payload, self.identity)
        with self.assertRaises(RedoError) as raised:
            self.host.call('workshop_redo.redo', dict(payload, runner_ref='runner'), self.identity)
        self.assertEqual(raised.exception.code, 'REQUEST_CONFLICT')


if __name__ == '__main__':
    unittest.main()
