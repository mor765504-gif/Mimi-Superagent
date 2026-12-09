"""Offline reconciliation: synthetic mail/tasks only, never private replay data."""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from assisthub_core.reconcile import reconcile

NOW = datetime(2026, 9, 29, 15, 59, tzinfo=timezone.utc)
CREATED = '2026-09-23T04:24:37+00:00'
ADDRESS = 'admissions@example.edu'
ABROAD = 'abroad@example.edu'
SUBJECT = 'Exchange Application Documents – Example Student, Example University (Spring 2027)'
SENT = {'observed_at': '2026-09-29T10:28:46+00:00',
        'last_at': '2026-09-29T10:19:28+00:00', 'last_from_me': True,
        'messages': 1, 'subject': SUBJECT, 'to': {'address': ADDRESS, 'name': None}}
REPLY = {'observed_at': '2026-09-28T01:48:06+00:00',
         'last_at': '2026-09-28T01:42:52+00:00', 'last_from_me': False,
         'messages': 4, 'subject': 'CUHK Application Record Sheet for Endorsement – Example Student',
         'to': {'address': ABROAD, 'name': None}}


def task(task_id='package', **changes):
    row = {'task_id': task_id, 'title': 'Submit complete CUHK application package',
           'notes': 'Send application documents to ' + ADDRESS,
           'due_at': '2026-10-02T15:59:59+00:00', 'status': 'open',
           'origin': 'email', 'created_at': CREATED, 'completed_at': None}
    return dict(row, **changes)


def waiting(waiting_id='signature', **changes):
    row = {'waiting_id': waiting_id, 'subject': '等 University Abroad 回签 CUHK Application Record Sheet',
           'counterparty': ABROAD + ' (Example Adviser)', 'status': 'waiting',
           'last_event_at': '2026-09-24T16:54:31+00:00'}
    return dict(row, **changes)


class ReconcileTest(unittest.TestCase):
    def run_reconcile(self, tasks=(), waiting=(), sent_threads=(SENT,), inbox=()):
        return reconcile(NOW, tasks, waiting, sent_threads, inbox)

    def test_keyword_sent_mail_is_candidate_not_completion(self):
        mail = dict(SENT, subject='Application documents not submitted',
                    snippet='I have not sent the required documents yet.')
        result = self.run_reconcile([task()], sent_threads=[mail])
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual([r['task_id'] for r in result['maybe']], ['package'])
        self.assertIn(mail['subject'], result['maybe'][0]['evidence'])

    def test_same_counterparty_two_matters_need_binding_not_subject_similarity(self):
        rows = [waiting('signature'), waiting('visa', subject='Visa approval')]
        mail = {'from': {'address': ABROAD}, 'thread_id': 'signature-thread',
                'subject': rows[0]['subject'], 'date': REPLY['last_at']}
        result = self.run_reconcile(waiting=rows, sent_threads=[], inbox=[mail])
        self.assertEqual(result['waiting_received'], [])
        self.assertEqual([r['waiting_id'] for r in result['maybe']], ['signature', 'visa'])
        self.assertTrue(all(r['evidence'] and r['reason'] for r in result['maybe']))

    def test_four_submission_tasks_group_without_completion_propagation(self):
        rows = [task('package'),
                task('deadline', title='CUHK exchange application deadline',
                     notes='CUHK application instructions', due_at='2026-10-02T15:59:00+00:00'),
                task('documents', title='Exchange application documents submission deadline',
                     notes='Submit application documents before deadline'),
                task('prep', title='CUHK：备齐申请材料并打包', notes='发 ' + ADDRESS)]
        result = self.run_reconcile(rows)
        self.assertEqual(result['duplicate_groups'], [['deadline', 'documents', 'package', 'prep']])
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual({r['task_id'] for r in result['maybe']}, {'package', 'prep'})
        self.assertEqual({r['evidence'] for r in result['maybe']},
                         {'9/29 18:19 发给 ' + ADDRESS + '《' + SUBJECT + '》'})

    def test_private_shape_keeps_different_due_days_separate(self):
        rows = [task('package'), task('deadline', title='CUHK exchange application deadline',
                notes='CUHK application instructions', due_at='2026-10-02T15:59:00+00:00'),
                task('documents', title='Exchange application documents submission deadline',
                     notes='Submit application documents before deadline'),
                task('prep', title='CUHK：备齐材料和 Record Sheet', due_at='2026-09-26'),
                task('reminder', title='CUHK：截止前一天打包发邮件', due_at='2026-10-01')]
        result = self.run_reconcile(rows)
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual({r['task_id'] for r in result['maybe']}, {'package', 'prep', 'reminder'})
        self.assertEqual(result['duplicate_groups'], [['deadline', 'documents', 'package']])

    def test_waiting_reply_after_request_from_thread(self):
        result = self.run_reconcile(waiting=[waiting()], sent_threads=[REPLY])
        self.assertEqual(result['waiting_received'], [])
        self.assertEqual([r['waiting_id'] for r in result['maybe']], ['signature'])
        self.assertEqual(result['maybe'][0]['evidence'],
                         '9/28 09:42 收到 ' + ABROAD + ' 回复《' + REPLY['subject'] + '》')

    def test_waiting_inbox_rfc_date_and_core_envelope(self):
        mail = {'from': {'address': ABROAD.upper(), 'name': 'Example Adviser'},
                'subject': 'Signed record sheet', 'date': 'Mon, 28 Sep 2026 01:42:52 +0000'}
        for row in (mail, {'payload_json': json.dumps(mail),
                           'occurred_at': '2026-09-28T01:42:52Z'}):
            with self.subTest(row=row):
                result = self.run_reconcile(waiting=[waiting(status='quiet')], inbox=[row])
                self.assertEqual(result['waiting_received'], [])
                self.assertEqual([r['waiting_id'] for r in result['maybe']], ['signature'])
                self.assertIn('9/28 09:42', result['maybe'][0]['evidence'])

    def test_waiting_only_waiting_and_quiet_and_strictly_new_reply(self):
        rows = [waiting('eligible'), waiting('quiet', status='quiet'),
                *(waiting(s, status=s) for s in ('received', 'done', 'cancelled', 'needs_more')),
                waiting('equal', last_event_at=REPLY['last_at']),
                waiting('newer', last_event_at='2026-09-29T00:00:00Z'),
                waiting('noaddress', counterparty='Example Adviser'),
                waiting('other', counterparty='other@example.edu')]
        result = self.run_reconcile(waiting=rows, sent_threads=[REPLY])
        self.assertEqual(result['waiting_received'], [])
        self.assertEqual([r['waiting_id'] for r in result['maybe']], ['eligible', 'quiet'])
        self.assertEqual(self.run_reconcile(waiting=[waiting()],
                         sent_threads=[dict(REPLY, last_from_me=True)])['waiting_received'], [])

    def test_moodle_never_completed_or_grouped_even_with_strong_match(self):
        rows = [task(), task('a2', origin='moodle', title='Assessment 2 (A2): application documents')]
        result = self.run_reconcile(rows)
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual(result['duplicate_groups'], [])
        self.assertEqual([r['task_id'] for r in result['maybe']], ['package'])

    def test_address_only_and_stopwords_are_weak(self):
        for title, subject in [('Budget approval', 'Weekend photographs'),
                               ('Please send the email', 'The email for you')]:
            with self.subTest(title=title):
                result = self.run_reconcile([task(notes=ADDRESS, title=title)],
                                             sent_threads=[dict(SENT, subject=subject)])
                self.assertEqual(result['complete_tasks'], [])
                self.assertEqual(len(result['maybe']), 1)
                self.assertEqual(result['maybe'][0]['task_id'], 'package')
                self.assertIn('关键词', result['maybe'][0]['reason'])

    def test_keywords_without_address_never_complete(self):
        result = self.run_reconcile([task(notes='CUHK application documents')])
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual(result['maybe'], [])

    def test_case_width_plural_and_chinese_english_keyword_aliases(self):
        for title in ('提交申請資料', '提交申请材料', '香港中文大学交换申请', 'DOCUMENT', 'Record Sheet'):
            result = self.run_reconcile([task(title=title, notes='ＡＤＭＩＳＳＩＯＮＳ＠ＥＸＡＭＰＬＥ．ＥＤＵ')],
                sent_threads=[dict(SENT, subject='Application documents CUHK record sheet')])
            self.assertEqual(result['complete_tasks'], [], title)
            self.assertEqual([r['task_id'] for r in result['maybe']], ['package'], title)
            self.assertIn('人工确认', result['maybe'][0]['reason'])
        result = self.run_reconcile([task(title='application', notes=ADDRESS)],
                                   sent_threads=[dict(SENT, subject='Misapplication')])
        self.assertEqual(result['complete_tasks'], [])

    def test_sent_time_strictly_after_created_and_not_after_now(self):
        for created in (SENT['last_at'], '2026-09-29T11:00:00Z', None, 'not-a-time'):
            result = self.run_reconcile([task(created_at=created)])
            self.assertEqual(result['complete_tasks'], [])
            self.assertEqual(result['maybe'], [])
        for sent in ('2026-09-30T10:00:00Z', '2026-09-29T10:19:28', None, 'bad'):
            self.assertEqual(self.run_reconcile([task()], sent_threads=[dict(SENT, last_at=sent)])
                             ['complete_tasks'], [])
        with self.assertRaises(ValueError):
            reconcile(datetime(2026, 9, 29), [], [], [], [])

    def test_historical_user_message_has_its_own_time_and_recipient(self):
        thread = dict(REPLY, messages=[{'from_me': True, 'date': SENT['last_at'],
                                      'to': {'address': ADDRESS}, 'subject': SUBJECT},
                                     {'from_me': False, 'date': REPLY['last_at']}])
        result = self.run_reconcile([task()], sent_threads=[thread])
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual([r['task_id'] for r in result['maybe']], ['package'])
        self.assertIn('9/29 18:19 发给 ' + ADDRESS, result['maybe'][0]['evidence'])
        # A count proves there was an outgoing message, but not when it was sent.
        result = self.run_reconcile([task()], sent_threads=[dict(SENT, last_from_me=False, messages=4)])
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual(len(result['maybe']), 1)
        self.assertIn('发送时间', result['maybe'][0]['reason'])

    def test_no_guessing_inbox_time_from_observation(self):
        mail = {'from': {'address': ABROAD}, 'subject': 'Record sheet',
                'received_at': None, 'observed_at': '2026-09-28T01:48:06Z'}
        result = self.run_reconcile(waiting=[waiting()], inbox=[mail], sent_threads=[])
        self.assertEqual(result['waiting_received'], [])
        self.assertEqual(result['maybe'], [])

    def test_due_one_hour_inclusive_date_only_and_no_transitive_bridge(self):
        rows = [task('a', due_at='2026-10-02T14:00:00Z'),
                task('b', due_at='2026-10-02T15:00:00Z'),
                task('c', due_at='2026-10-02T16:00:00Z'),
                task('none1', due_at=None), task('none2', due_at=None)]
        self.assertEqual(self.run_reconcile(rows, sent_threads=[])['duplicate_groups'], [['a', 'b']])
        self.assertEqual(self.run_reconcile([task('date', due_at='2026-10-02'), task('instant')],
                                          sent_threads=[])['duplicate_groups'], [['date', 'instant']])

    def test_group_needs_two_keywords_or_shared_address(self):
        rows = [task('a', title='CUHK application', notes=None),
                task('b', title='CUHK application', notes=None),
                task('c', title='CUHK passport', notes=None)]
        self.assertEqual(self.run_reconcile(rows)['duplicate_groups'], [['a', 'b']])
        rows = [task('a', title='budget', notes=ADDRESS), task('b', title='photographs', notes=ADDRESS)]
        self.assertEqual(self.run_reconcile(rows, sent_threads=[])['duplicate_groups'], [['a', 'b']])

    def test_groups_do_not_propagate_review_candidates(self):
        rows = [task('a'), task('b', notes=None, created_at='2026-09-29T11:00:00Z')]
        result = self.run_reconcile(rows)
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual([r['task_id'] for r in result['maybe']], ['a'])

    def test_closed_tasks_and_duplicate_or_shuffled_events_and_purity(self):
        rows = [task('open'), task('done', status='done'), task('cancelled', status='cancelled')]
        inputs = [rows, [waiting()], [SENT, REPLY, SENT], []]
        before = copy.deepcopy(inputs)
        result = reconcile(NOW, *inputs)
        self.assertEqual(inputs, before)
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual([r['task_id'] for r in result['maybe'] if 'task_id' in r], ['open'])
        self.assertEqual([r['waiting_id'] for r in result['maybe'] if 'waiting_id' in r], ['signature'])
        self.assertEqual(result, reconcile(NOW, rows[::-1], inputs[1], inputs[2][::-1], []))
        self.assertEqual(self.run_reconcile([task()], sent_threads=[{'payload': SENT}]),
                         self.run_reconcile([task()]))

    def test_maybe_one_latest_reliable_question_per_task(self):
        mail = dict(SENT, subject='Weekend photographs')
        old = dict(mail, last_at='2026-09-28T01:00:00Z')
        unknown = dict(mail, last_from_me=False, messages=3)
        result = self.run_reconcile([task(title='Budget approval', notes=ADDRESS)],
                                   sent_threads=[unknown, old, mail, mail])
        self.assertEqual(len(result['maybe']), 1)
        self.assertIn('9/29 18:19', result['maybe'][0]['evidence'])
        self.assertEqual(result, self.run_reconcile([task(title='Budget approval', notes=ADDRESS)],
                                                  sent_threads=[mail, old, unknown]))

    def test_future_and_wrong_sender_inbox_cannot_receive_waiting(self):
        for mail in ({'from': {'address': ABROAD}, 'date': '2026-09-30T01:00:00Z'},
                     {'from': {'address': 'other@example.edu'}, 'date': REPLY['last_at']},
                     {'from': {'address': ABROAD}, 'date': waiting()['last_event_at']}):
            result = self.run_reconcile(waiting=[waiting()], sent_threads=[], inbox=[mail])
            self.assertEqual(result['waiting_received'], [])
            self.assertEqual(result['maybe'], [])

    def test_message_sent_label_and_subject_from_thread(self):
        thread = dict(SENT, last_from_me=False, messages=[{'labelIds': ['SENT'],
                      'occurred_at': SENT['last_at'], 'to': {'address': ADDRESS}}])
        result = self.run_reconcile([task()], sent_threads=[thread])
        self.assertEqual(result['complete_tasks'], [])
        self.assertEqual([r['task_id'] for r in result['maybe']], ['package'])
        self.assertIn(SUBJECT, result['maybe'][0]['evidence'])

    def test_no_two_keyword_votes_for_record_sheet_or_generic_words(self):
        rows = [task('a', title='Record  Sheet deadline', notes=None),
                task('b', title='record   sheet submission', notes=None)]
        self.assertEqual(self.run_reconcile(rows, sent_threads=[])['duplicate_groups'], [])


class ApplicationTest(unittest.TestCase):
    """Exercise the recommended command boundary locally, without a server."""

    def test_user_confirmed_commands_preserve_evidence_versions_and_replay_is_idempotent(self):
        from assisthub_core.store import Store
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = Store(root / 'core.db', root / 'blobs')
            try:
                created = datetime.fromisoformat(CREATED)
                task_row = store.command('record_task', {'title': 'CUHK application documents',
                                         'notes': ADDRESS, 'due': '2026-10-02'}, created)['task']
                item = store.command('record_waiting', {'subject': 'CUHK record sheet',
                                     'counterparty': ABROAD}, created)['waiting']
                result = reconcile(NOW, [task_row], [item], [SENT, REPLY], [])
                self.assertEqual((result['complete_tasks'], result['waiting_received']), ([], []))
                done = next(r for r in result['maybe'] if 'task_id' in r)
                got = next(r for r in result['maybe'] if 'waiting_id' in r)
                # Explicit user confirmation uses the existing versioned commands.
                task_args = {'task_id': done['task_id'], 'evidence': done['evidence'],
                             'expected_version': task_row['version']}
                waiting_args = {'waiting_id': got['waiting_id'], 'status': 'received',
                                'note': got['evidence'], 'expected_version': item['version']}
                completed = store.command('complete_task', task_args, NOW)
                received = store.command('update_waiting', waiting_args, NOW)
                self.assertTrue(completed['applied'])
                self.assertTrue(received['applied'])
                self.assertEqual(received['waiting']['status'], 'received')
                self.assertIsNone(received['waiting']['closed_at'])
                self.assertIn(got['evidence'], received['waiting']['notes'])
                event_args = store.conn.execute('SELECT args_json FROM task_events '
                                                "WHERE command = 'complete_task'").fetchone()[0]
                self.assertEqual(json.loads(event_args)['evidence'], done['evidence'])
                self.assertEqual(store.command('complete_task', task_args, NOW)['reason'], 'version_conflict')
                self.assertEqual(store.command('update_waiting', waiting_args, NOW)['reason'], 'version_conflict')
                again = reconcile(NOW, [completed['task']], [received['waiting']], [SENT, REPLY], [])
                self.assertEqual(again, {'complete_tasks': [], 'duplicate_groups': [],
                                        'waiting_received': [], 'maybe': []})
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
