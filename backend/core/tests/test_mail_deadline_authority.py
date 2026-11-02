"""Finite mail authority regressions: synthetic sources, real Store and host.

The retained XG1 call capture establishes manual v4 provenance. These isolated
fixtures reproduce that command/version boundary; model text never grants power.
"""
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

from assisthub_core import contracts as c, interpretation, tasks
from assisthub_core.service_host import ServiceRejected
from assisthub_core.store import Store
from core.tests.test_mail_interpretation_wiring import NOW, GRANT, envelope


class MailDeadlineAuthorityTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.store = Store(root/'db', root/'blobs')
        self.addCleanup(self.store.close)
        self.host = interpretation.MailInterpretationService(
            self.store, {'mail-reader': dict(GRANT)}, clock=lambda: NOW)

    def source(self, due='2026-10-15', mid='origin'):
        receipt = self.store.ingest(envelope('Reflection essay due '+due, mid=mid))
        self.assertIn(receipt['status'], ('accepted', 'conflict'))
        return receipt['receipt_id']

    def apply(self, receipt_id, effects, task=None, versions=None):
        args = {'receipt_id': receipt_id, 'effects': effects,
                'expected_versions': versions if versions is not None else (
                    [] if task is None else [dict(object_kind='task', object_id=task['task_id'], version=task['version'])])}
        return self.host.call('apply', args, 'mail-reader', privileged=True)

    def change(self, task, due='2026-10-17'):
        return {'type': 'reschedule_task', 'args': {'task_id': task['task_id'], 'due': due}}

    def new(self, receipt_id):
        receipt = self.apply(receipt_id, [dict(type='record_task', args=dict(title='Reflection essay', due='2026-10-15'))])
        self.assertTrue(receipt['applied'])
        return receipt['effects'][0]['receipt']['task']

    def unknown(self):
        return self.store.command('record_task', dict(title='Reflection essay', due='2026-10-10'), NOW)['task']

    def snapshot(self):
        return {table: [tuple(row) for row in self.store.conn.execute('SELECT * FROM '+table)]
                for table in ('tasks', 'task_events', 'waiting', 'waiting_events', 'interpretation_receipts')}

    def refused(self, receipt_id, task, effects=None, reason='mail_deadline_authority_unresolved'):
        before = self.snapshot()
        result = self.apply(receipt_id, effects or [self.change(task)], task)
        self.assertEqual((result['applied'], result['reason']), (False, reason))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.store.conn.in_transaction)
        return result

    def lms(self, task):
        # Actual finite Student command and trusted host mapping; no mail fake.
        school = dict(site_ref='fixture-site', account_ref='fixture-student', term_ref='T2',
                      course_ref=41, kind='course_module', object_id=71, cohort_ref='B')
        identity = {k: school[k] for k in ('site_ref', 'account_ref')}
        pack = dict(checkpoint_dir=str(Path(self.store.db_path).parent/'student'), admin_grants={},
                    school_grants={'school': dict(owner_ref='legacy', scope='shared',
                        operations=['submit_student_deadline'], **identity)},
                    deadline_bindings=[dict(school_selector='school', school_ref=school,
                        task_id=task['task_id'], deadline_authority='lms', authority_task_version=task['version'])])
        native = {**school, 'cohort_ref': None}
        obs = dict(ref=native, category='assignment', source_ref=dict(**identity, course_id=41,
                   kind='course_module', object_id=71), revision='1',
                   data=dict(due_at='2026-10-15', deadline_role='lms', deadline_audience='global'),
                   material_refs=[], evidence_items=[])
        env = c.make_envelope('moodle', 'school/v1/'+quote(c.canonical_json(native), safe=''),
                              'school_observation', {'school_observation': obs, 'coverage_gaps': []}, NOW.isoformat())
        self.store.ingest(env)
        ref = dict(source='moodle', idempotency_key=env['idempotency_key'], version=1, content_hash=env['content_hash'])
        proposal = dict(request_key='', proposal_hash='0'*64, observation_refs=[ref],
                        expected_versions=[dict(object_kind='task', object_id=task['task_id'], version=task['version'])],
                        effects=[self.change(task, '2026-10-15')])
        proposal['effects'][0]['args']['expected_version'] = task['version']
        proposal['request_key'] = interpretation.student_deadline_request_key(proposal, owner_ref='legacy', scope='shared')
        proposal['proposal_hash'] = c.interpretation_proposal_hash(proposal)
        result = self.store.command('apply_student_deadline', proposal, NOW, owner_ref='legacy', scope='shared',
                                   school_selector='school', student_pack=pack, moodle_identity=identity)
        self.assertTrue(result['applied'])
        return result['effects'][0]['receipt']['task'], pack

    def test_known_manual_v4_after_actual_student_v3_refuses_fresh_mail(self):
        task = self.unknown()
        task = self.store.command('update_task', dict(task_id=task['task_id'], notes='Earlier admin work'), NOW)['task']
        task, pack = self.lms(task)
        self.assertEqual(task['version'], 3)
        task = self.store.command('reschedule_task', dict(task_id=task['task_id'], due='2026-10-20', expected_version=3), NOW)['task']
        self.assertEqual((task['version'], pack['deadline_bindings'][0]['authority_task_version']), (4, 2))
        self.refused(self.source(mid='conflict'), task)
        self.assertEqual(tasks._row(self.store.conn, task['task_id'])['due_at'], '2026-10-20')

    def test_live_lms_success_at_current_version_is_not_mail_authority(self):
        task, pack = self.lms(self.unknown())
        pack['deadline_bindings'][0]['authority_task_version'] = task['version']
        self.refused(self.source(), task)

    def test_unknown_current_deadline_and_removal_are_review_only(self):
        for due in ('2026-10-17', None, '2026-10-10'):
            with self.subTest(due=due):
                task = self.store.command('record_task', dict(title='Unknown '+str(due), due='2026-10-10'), NOW)['task']
                self.refused(self.source(mid='unknown-'+str(due)), task, [self.change(task, due)])

    def test_new_record_task_due_and_non_deadline_effects_remain_real_successes(self):
        task = self.new(self.source())
        result = self.apply(self.source(mid='non-deadline'), [dict(type='record_waiting', args=dict(subject='Reply')),
                            dict(type='complete_task', args=dict(task_id=task['task_id']))], task)
        self.assertTrue(result['applied'])
        self.assertEqual(tasks._row(self.store.conn, task['task_id'])['status'], 'done')

    def test_current_same_source_receipt_event_and_version_allow_revision_chain(self):
        task = self.new(self.source())
        for due in ('2026-10-17', '2026-10-18', None):
            receipt = self.apply(self.source(str(due)), [self.change(task, due)], task)
            self.assertTrue(receipt['applied'])
            task = receipt['effects'][0]['receipt']['task']
            self.assertEqual(task['due_at'], due)
        self.assertEqual(task['version'], 4)

    def test_same_mailbox_and_title_do_not_authorize_another_source_object(self):
        task = self.new(self.source())
        self.refused(self.source(mid='different-object'), task)

    def test_manual_same_due_version_and_metadata_change_invalidate_stored_proof(self):
        task = self.new(self.source())
        task = self.store.command('reschedule_task', dict(task_id=task['task_id'], due=task['due_at'], expected_version=1), NOW)['task']
        self.refused(self.source('2026-10-17'), task)

    def test_non_deadline_intervening_version_is_conservatively_unprovable(self):
        task = self.new(self.source())
        task = self.store.command('update_task', dict(task_id=task['task_id'], notes='Edited'), NOW)['task']
        self.refused(self.source('2026-10-17'), task)

    def test_current_cas_and_source_freshness_precede_authority_and_any_writes(self):
        task = self.unknown()
        rid = self.source()
        self.store.command('reschedule_task', dict(task_id=task['task_id'], due='2026-10-20'), NOW)
        self.refused(rid, task, reason='version_conflict')
        self.source('2026-10-18')
        current = tasks._row(self.store.conn, task['task_id'])
        self.refused(rid, current, reason='stale_observation')
        self.assertEqual(self.apply(self.source(mid='missing-cas'), [self.change(current)], versions=[])['reason'], 'missing_expected_version')

    def test_saved_original_success_after_manual_edit_still_requires_current_grant(self):
        task = self.new(self.source())
        rid = self.source('2026-10-17')
        effects = [self.change(task)]
        original = self.apply(rid, effects, task)
        self.assertTrue(original['applied'])
        self.store.command('reschedule_task', dict(task_id=task['task_id'], due='2026-10-20', expected_version=2), NOW)
        self.source('2026-10-18')
        before = self.snapshot()
        self.assertEqual(self.apply(rid, effects, task), original)
        changed = copy.deepcopy(effects)
        changed[0]['args']['due'] = '2026-10-19'
        self.assertEqual(self.apply(rid, changed, task)['reason'], 'idempotency_conflict')
        self.host.bindings['mail-reader']['write'] = False
        with self.assertRaises(ServiceRejected):
            self.apply(rid, effects, task)
        self.assertEqual(self.snapshot(), before)

    def test_all_effects_preflight_before_any_child_not_just_rollback(self):
        task = self.unknown()
        effects = [dict(type='record_task', args=dict(title='Must never execute', due='2026-10-22')),
                   dict(type='record_waiting', args=dict(subject='Must never execute')), self.change(task)]
        with patch.object(tasks, 'record_task', wraps=tasks.record_task) as call:
            self.refused(self.source(), task, effects)
            call.assert_not_called()

    def test_missing_actual_ingest_receipt_cannot_support_continuity(self):
        old = self.source()
        task = self.new(old)
        self.store.conn.execute('DELETE FROM receipts WHERE receipt_id=?', (old,))
        self.refused(self.source('2026-10-17'), task)

    def test_event_child_key_alone_without_success_receipt_cannot_grant_authority(self):
        task = self.new(self.source())
        self.store.conn.execute('DELETE FROM interpretation_receipts')
        self.refused(self.source('2026-10-17'), task)


if __name__ == '__main__':
    unittest.main()
