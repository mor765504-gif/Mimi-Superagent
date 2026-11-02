"""Real U21 -> U18 -> native ControlClient/Store/Supervisor, isolated local runner.

Producer source is read from the sibling workline, never copied or edited.
This is local composition evidence, not U17 wiring/live/independent acceptance.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import unittest

BACKEND = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BACKEND / 'core/tests'))
import test_ui26_workshop_flags as fixture
from engineering.parallel_control.runners import RunnerBinding
from engineering.parallel_control.service import ControlClient
from engineering.parallel_control.supervisor import Supervisor
from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsControlService, WorkshopFlagsClient, U18RedoPort


class U18IntegrationTests(fixture.IsolatedFlagsCase):
    def test_real_new_attempt_retains_decision_and_undo_never_rolls_it_back(self):
        self.exercise_redo(False)

    def test_unknown_correction_gates_new_redo_and_recovers_same_actual_u18_journal(self):
        self.exercise_redo(True)

    def exercise_redo(self, correction_while_unknown):
        source = Path(os.environ.get('UI26_U18_SOURCE', str(BACKEND.parents[2] / 'U18/.local/backend/engineering/parallel_control/ui26_workshop_redo.py')))
        self.assertTrue(source.is_file(), str(source))
        spec = importlib.util.spec_from_file_location('engineering.parallel_control.u21_test_u18', source)
        producer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(producer)
        print('U18 producer sha256=' + hashlib.sha256(source.read_bytes()).hexdigest())
        binding = RunnerBinding(runner_ref='runner', argv=(sys.executable, '-c',
            "import os,time; from pathlib import Path; print('U21 isolated redo', flush=True)\n"
            "while not Path(str(os.getpid())+'.exit').exists(): time.sleep(.02)"),
            cwd=self.root, model_id='isolated-local-runner', effort='high', cancel_grants=('cancel',))
        supervisor = Supervisor(self.root / 'processes', bindings=(binding,))
        service = WorkshopFlagsControlService(self.store, self.store.root / 'flags.sock', self.authority).start()
        native = ControlClient(service.socket_path, self.authority.bind_channel('c0'))
        try:
            redo = producer.WorkshopRedo(client=native, supervisor=supervisor, repo_id='r',
                journal_root=self.root / 'redo', cancel_grant='cancel', confirm_exit=self.authority.confirm_exit,
                authorize=lambda identity, operation, task: identity.get('principal') == 'c0')
            service.flags.redo = U18RedoPort(self.store, redo, runner_for=lambda task, ctx:'runner')
            real_call = redo.call
            lost = False
            def lose_ack(operation, payload, identity):
                nonlocal lost
                result = real_call(operation, payload, identity)
                if result.get('status') == 'started' and not lost:
                    lost = True
                    raise TimeoutError('isolated acknowledgement drop after actual start')
                return result
            redo.call = lose_ack
            client = WorkshopFlagsClient(native, 'c0')
            identity = {'authenticated':True, 'principal':'c0'}
            payload = dict(request_key='real-redo', incident_id='incident-1', action='redo', expected_version=0)
            first = client.call('record_ui_decision', payload, identity)
            ref = first['decision']['decision_ref']
            self.assertIn(first['effects'][ref]['status'], ('pending', 'dispatching', 'unknown'))
            # Native Supervisor can truthfully return STARTING/unknown before
            # its guardian acknowledges. Continue this same U18 journal intent
            # until the injected post-start acknowledgement loss is observed.
            deadline = time.monotonic() + 10
            while not lost and time.monotonic() < deadline:
                client.call('resume_ui_redo', {'decision_ref':ref}, identity)
                time.sleep(.05)
            self.assertTrue(lost, 'actual Supervisor start must precede acknowledgement-loss recovery')
            # Wait for the dropped acknowledgement to be durably unknown before
            # appending the correction; no synthetic effect status is injected.
            deadline = time.monotonic() + 3
            unknown = client.call('read_ui_decisions', {'incident_id':'incident-1'}, identity)
            while unknown['effects'][ref]['status'] != 'unknown' and time.monotonic() < deadline:
                time.sleep(.01)
                unknown = client.call('read_ui_decisions', {'incident_id':'incident-1'}, identity)
            self.assertEqual(unknown['effects'][ref]['status'], 'unknown')
            original_send = unknown['effects'][ref]['u18_payload']
            journals = list((self.root / 'redo').glob('*.json'))
            self.assertEqual(len(journals), 1)
            original_journal = json.loads(journals[0].read_text())
            view_before_correction = native.snapshot('r')
            if correction_while_unknown:
                corrected = client.call('correct_ui_decision', dict(request_key='unknown-undo', incident_id='incident-1',
                    supersedes=ref, expected_version=1, reason='更正未知重派'), identity)
                self.assertEqual(corrected['current']['supersedes'], ref)
                self.assertEqual(corrected['effects'][ref]['status'], 'unknown')
                revision = native.snapshot('r').revision
                self.assertError('REDO_UNRESOLVED', lambda: client.call('record_ui_decision',
                    dict(request_key='must-not-create', incident_id='incident-1', action='redo', expected_version=2), identity))
                self.assertEqual(native.snapshot('r').revision, revision)
                self.assertEqual(native.snapshot('r').attempts, view_before_correction.attempts)
                self.assertEqual(client.call('record_ui_decision', payload, identity)['decision'], first['decision'])
                self.assertError('VERSION_CONFLICT', lambda: client.call('record_ui_decision',
                    dict(request_key='stale', incident_id='incident-1', action='redo', expected_version=1), identity))
                self.assertError('NOT_FOUND', lambda: client.call('resume_ui_redo', {'decision_ref':'other-ref'}, identity))
                # These are real producer replays: changing scope or version
                # under its original key must conflict, never make another op.
                for change in ({'expected_version':original_send['expected_version']+1}, {'task_id':'another-task'}):
                    with self.assertRaises(producer.RedoError) as raised:
                        real_call('workshop_redo.redo', {**original_send, **change}, identity)
                    self.assertEqual(raised.exception.code, 'REQUEST_CONFLICT')
            # Rebuild BOTH consumers from durable journals, as on a host restart.
            restored = producer.WorkshopRedo(client=native, supervisor=supervisor, repo_id='r',
                journal_root=self.root / 'redo', cancel_grant='cancel', confirm_exit=self.authority.confirm_exit,
                authorize=lambda identity, operation, task: identity.get('principal') == 'c0')
            service.flags.redo = U18RedoPort(self.store, restored)
            deadline = time.monotonic() + 10
            effect = client.call('resume_ui_redo', {'decision_ref':ref}, identity)
            while effect['status'] != 'accepted' and time.monotonic() < deadline:
                time.sleep(.05)
                effect = client.call('resume_ui_redo', {'decision_ref':ref}, identity)
            self.assertEqual(effect['status'], 'accepted', effect)
            aid = effect['new_attempt_id']
            view = native.snapshot('r')
            attempt = next(a for a in view.attempts if a.attempt_id == aid)
            self.assertEqual(attempt.state, 'RUNNING')
            self.assertTrue(attempt.process_ref)
            target = next(t for t in view.tasks if t.spec.task_id == attempt.task_id)
            self.assertIn(ref, target.spec.decision_refs)
            original = next(t for t in view.tasks if t.spec.task_id == 'task-real')
            self.assertEqual(original.state, 'PLANNED')
            self.assertNotEqual(target.spec.task_id, original.spec.task_id)
            second = client.call('record_ui_decision', payload, identity)
            self.assertEqual(second['effects'][ref]['new_attempt_id'], aid)
            self.assertEqual(len(native.snapshot('r').attempts), 1)
            if not correction_while_unknown:
                corrected = client.call('correct_ui_decision', dict(request_key='real-undo', incident_id='incident-1',
                    supersedes=ref, expected_version=1, reason='用户撤销'), identity)
            self.assertEqual(corrected['current']['supersedes'], ref)
            after = native.snapshot('r')
            self.assertEqual(after.attempts, view.attempts)
            self.assertEqual(after.tasks, view.tasks)
            reread = client.call('read_ui_decisions', {'incident_id':'incident-1'}, identity)
            self.assertEqual(reread['history'][0]['decision_ref'], ref)
            self.assertEqual(reread['effects'][ref]['new_attempt_id'], aid)
            self.assertEqual(reread['effects'][ref]['u18_payload'], original_send)
            self.assertEqual(reread['version'], 2)
            self.assertEqual(reread['current']['action'], 'correct')
            self.assertEqual(list((self.root / 'redo').glob('*.json')), journals)
            self.assertEqual(json.loads(journals[0].read_text()), original_journal)
            for _ in range(2):
                self.assertEqual(client.call('resume_ui_redo', {'decision_ref':ref}, identity)['new_attempt_id'], aid)
            self.assertEqual(len(native.snapshot('r').attempts), 1)
            print('same journal, exact send payload/version, one attempt; correction_while_unknown=' + str(correction_while_unknown))
        finally:
            for attempt in native.snapshot('r').attempts:
                observed = supervisor.reconcile(attempt.attempt_id)
                if observed.process_ref and not observed.confirmed_terminal:
                    print('cleanup isolated process pid=' + str(observed.process_ref.pid))
                    (self.root / (str(observed.process_ref.pid) + '.exit')).touch()
                    deadline = time.monotonic() + 8
                    while not supervisor.reconcile(attempt.attempt_id).confirmed_terminal:
                        if time.monotonic() >= deadline:
                            print('cleanup observation=' + repr(supervisor.reconcile(attempt.attempt_id)))
                        self.assertLess(time.monotonic(), deadline, 'isolated process cleanup')
                        time.sleep(.03)
            service.close()

if __name__ == '__main__':
    unittest.main()
