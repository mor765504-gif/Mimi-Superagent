"""Actual Store transactions on temporary data; redo producer is an explicit fixture."""
import concurrent.futures
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from engineering.parallel_control.authority import Authority, RepoBinding, PrincipalBinding
from engineering.parallel_control.contracts import (AppendObservation, ControlRequest, RecordEvidence,
    EvidenceRecord, RegisterTask, TaskSpec, HostClockSample)
from engineering.parallel_control.store import Store
from engineering.parallel_control.ui26_workshop_flags import WorkshopFlagsWriter, DecisionError, install_schema


class RedoFixture:
    def __init__(self):
        self.submissions = []
        self.receipts = {}
        self.timeout = False

    def submit(self, payload, ctx):
        self.submissions.append(payload)
        receipt = {'status': 'accepted', 'related_op_ref': 'fixture-op', 'new_attempt_id': 'fixture-attempt'}
        self.receipts[payload['request_key']] = receipt
        if self.timeout:
            raise TimeoutError('reply lost after accept')
        return receipt

    def lookup(self, key, ctx):
        return self.receipts.get(key, {'status': 'unknown'})


class IsolatedFlagsCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='u21-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.authority = Authority(
            repos=(RepoBinding(repo_id='r', root=self.root),),
            principals=(PrincipalBinding(principal_ref='c0', role='C0', repo_id='r'),
                        PrincipalBinding(principal_ref='reader', role='READ_ONLY', repo_id='r'),
                        PrincipalBinding(principal_ref='runner', role='WORKER', repo_id='r')),
            clock=lambda: HostClockSample(wall_time=time.time(), monotonic_time=time.monotonic(), boot_id='u21-isolated'))
        self.ctx = self.authority.bootstrap('c0')
        self.store = Store(self.root / 'state', self.authority)
        self.addCleanup(lambda: self.store.close())
        install_schema(self.store)
        self.redo = RedoFixture()
        self.writer = WorkshopFlagsWriter(self.store, self.redo)
        self.seed()

    def dispatch(self, action, payload):
        req = ControlRequest(request_id='source-' + str(self.store.snapshot('r').revision),
            expected_revision=self.store.snapshot('r').revision, action=action, payload=payload)
        result = self.store.dispatch(req, self.ctx)
        self.assertEqual(result.status, 'ok', result.reason)
        return result

    def seed(self):
        self.dispatch('register_task', RegisterTask(task=TaskSpec(task_id='task-real', repo_id='r', goal='goal',
            acceptance_refs=(), base_sha='candidate')))
        for ident in ('incident-1', 'incident-2'):
            self.dispatch('record_evidence', RecordEvidence(evidence=EvidenceRecord(
                evidence_id='e-' + ident, producer='c0', candidate_sha='candidate', target_sha='target',
                environment_ref='isolated', dependency_digest='d', fixture_digest='f', assertion_digest='a',
                command_ref='cmd', observed_at=time.time(), outcome='FAIL', output_refs=('actual-output-ref',))))
            self.dispatch('append_observation', AppendObservation(event_type='PRODUCT_DEFECT', task_id='task-real',
                incident_id=ident, payload_ref='e-' + ident))

    def decide(self, action='ok', key='one', version=0, incident='incident-1'):
        return self.writer.call('record_ui_decision', dict(request_key=key, incident_id=incident,
            action=action, expected_version=version), self.ctx)

    def correct(self, decision, key='undo'):
        return self.writer.call('correct_ui_decision', dict(request_key=key, incident_id='incident-1',
            supersedes=decision['decision_ref'], expected_version=decision['version'], reason='用户撤销'), self.ctx)

    def assertError(self, code, fn):
        with self.assertRaises(DecisionError) as raised:
            fn()
        self.assertEqual(raised.exception.code, code)


class FlagsTests(IsolatedFlagsCase):
    def test_ok_persists_reload_and_never_accepts_task_or_other_incident(self):
        before = self.store.snapshot('r')
        first = self.decide()
        decision = first['decision']
        self.assertTrue(decision['decision_ref'])
        self.assertEqual(decision['author_ref'], 'c0')
        self.assertEqual(self.store.snapshot('r').tasks, before.tasks)
        self.assertEqual(self.store.snapshot('r').attempts, before.attempts)
        self.store.close()
        self.store = Store(self.root / 'state', self.authority)
        self.writer = WorkshopFlagsWriter(self.store, self.redo)
        data = self.writer.call('read_ui_incidents', {}, self.ctx)['incidents']
        self.assertEqual(data[0]['current'], decision)
        self.assertIsNone(data[1]['current'])
        self.assertEqual(self.store.snapshot('r').tasks[0].state, 'PLANNED')
        self.assertEqual(json.loads(self.store._db.execute('SELECT payload FROM requests WHERE request_id=?',
            (decision['decision_ref'],)).fetchone()[0])['decision'], decision)

    def test_idempotency_cas_and_competing_clicks(self):
        first = self.decide()
        self.assertEqual(self.decide()['decision'], first['decision'])
        self.assertError('IDEMPOTENCY_CONFLICT', lambda: self.decide('redo'))
        self.assertError('VERSION_CONFLICT', lambda: self.decide(key='other'))
        def compete(key):
            try:
                return self.decide(key=key, incident='incident-2')['decision']
            except DecisionError as error:
                return error.code
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(compete, ('a', 'b')))
        self.assertEqual(sum(isinstance(x, dict) for x in outcomes), 1)
        self.assertIn('VERSION_CONFLICT', outcomes)
        self.assertEqual(self.store._db.execute('SELECT COUNT(*) FROM ui26_flag_decisions').fetchone()[0], 2)

    def test_correction_append_preserves_redo_and_evidence(self):
        result = self.decide('redo')
        before = self.store.snapshot('r')
        corrected = self.correct(result['decision'])
        self.assertEqual(corrected['decision']['supersedes'], result['decision']['decision_ref'])
        self.assertEqual(len(corrected['history']), 2)
        self.assertEqual(corrected['history'][0], result['decision'])
        effect = corrected['effects'][result['decision']['decision_ref']]
        self.assertEqual(effect['status'], 'accepted')
        self.assertEqual(len(self.redo.submissions), 1)
        self.assertEqual(self.store.snapshot('r').attempts, before.attempts)
        self.assertEqual(self.store.snapshot('r').evidence, before.evidence)
        self.assertEqual(self.correct(result['decision'])['decision'], corrected['decision'])

    def test_redo_unknown_recovery_queries_without_resubmit(self):
        self.redo.timeout = True
        first = self.decide('redo')
        ref = first['decision']['decision_ref']
        self.assertEqual(first['effects'][ref]['status'], 'unknown')
        self.assertEqual(self.decide('redo')['effects'][ref]['status'], 'unknown')
        self.store.close()
        self.store = Store(self.root / 'state', self.authority)
        self.writer = WorkshopFlagsWriter(self.store, self.redo)
        receipt = self.writer.call('resume_ui_redo', {'decision_ref': ref}, self.ctx)
        self.assertEqual(receipt['status'], 'accepted')
        self.assertEqual(len(self.redo.submissions), 1)
        self.assertEqual(self.redo.submissions[0]['decision_ref'], ref)
        self.assertEqual(self.redo.submissions[0]['evidence_refs'], ['e-incident-1'])

    def test_unbound_redo_and_corrected_pending_retains_original_intent(self):
        self.writer.redo = None
        first = self.decide('redo')
        ref = first['decision']['decision_ref']
        self.assertEqual(first['effects'][ref]['status'], 'pending')
        self.correct(first['decision'])
        pending = self.writer.call('resume_ui_redo', {'decision_ref': ref}, self.ctx)
        self.assertEqual(pending['status'], 'pending')
        self.assertEqual(self.redo.submissions, [])
        self.writer.redo = self.redo
        receipt = self.writer.call('resume_ui_redo', {'decision_ref': ref}, self.ctx)
        deadline = time.monotonic() + 5
        while receipt['status'] == 'dispatching' and time.monotonic() < deadline:
            time.sleep(.01)
            receipt = self.writer.call('read_ui_decisions', {'incident_id': 'incident-1'}, self.ctx)['effects'][ref]
        self.assertEqual(receipt['status'], 'accepted')
        self.assertEqual([d['decision_ref'] for d in self.redo.submissions], [ref])

    def test_transaction_failure_leaves_no_history_event_or_index(self):
        before = self.store.snapshot('r').revision
        with patch.object(self.store, '_append_event', side_effect=RuntimeError('injected event failure')):
            with self.assertRaises(RuntimeError):
                self.decide('redo')
        self.assertEqual(self.store.snapshot('r').revision, before)
        self.assertEqual(self.store._db.execute('SELECT COUNT(*) FROM ui26_flag_decisions').fetchone()[0], 0)
        self.assertEqual(self.store._db.execute('SELECT COUNT(*) FROM ui26_flag_effects').fetchone()[0], 0)
        self.assertEqual(self.redo.submissions, [])
        self.assertEqual(self.decide('redo')['version'], 1)

    def test_permissions_scope_and_untrusted_author(self):
        self.assertError('NOT_FOUND', lambda: self.decide(incident='invented'))
        for ref in ('', None, []):
            self.assertError('INVALID_REQUEST', lambda ref=ref: self.writer.call('resume_ui_redo', {'decision_ref':ref}, self.ctx))
        self.assertError('DENIED', lambda: self.writer.call('record_ui_decision', {}, self.authority.issue_context('reader')))
        self.assertError('DENIED', lambda: self.writer.call('read_ui_incidents', {}, object()))
        self.assertError('INVALID_REQUEST', lambda: self.writer.call('record_ui_decision',
            dict(request_key='x', incident_id='incident-1', action='ok', expected_version=0, author_ref='spoof'), self.ctx))

    def test_store_exclusive_writer_and_revoked_controller(self):
        with self.assertRaises(RuntimeError):
            Store(self.root / 'state', self.authority)
        self.store.stop_controller_writes('r', 'c0', self.ctx.controller_epoch, host_authority=self.authority)
        self.assertError('STALE', lambda: self.decide())

    def test_failed_and_invalid_redo_receipts_remain_truthful(self):
        with patch.object(self.redo, 'submit', return_value={'status': 'failed', 'reason': 'fixture failure'}):
            first = self.decide('redo')
        ref = first['decision']['decision_ref']
        self.assertEqual(first['effects'][ref]['status'], 'failed')
        second = self.decide('redo', key='second', incident='incident-2')
        self.assertEqual(second['effects'][second['decision']['decision_ref']]['status'], 'accepted')
        self.correct(first['decision'])
        with patch.object(self.redo, 'submit', return_value={'status': 'accepted'}):
            third = self.decide('redo', key='third', version=2)
        self.assertEqual(third['effects'][third['decision']['decision_ref']]['status'], 'unknown')

if __name__ == '__main__':
    unittest.main()
