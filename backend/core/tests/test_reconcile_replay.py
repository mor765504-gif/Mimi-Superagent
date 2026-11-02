"""Paired read-only replay: candidate vs production on one pre-write snapshot. Synthetic only."""
import copy
import unittest
from unittest import mock

from assisthub_core import reconcile_replay
from assisthub_core.reconcile_replay import (ReadOnlySnapshotClient, WriteRefused, actions_from_reconcile_result,
                                             replay)

OFFICER = 'officer@partner.example.edu'
ABROAD = 'abroad@home.example.edu'
W = '2026-09-29T15:00:00+00:00'


def cov(complete=True, error=None):
    return {'observed_at': W, 'watermark': W, 'complete': complete, 'error': error, 'last_success': W}


def snapshot(**changes):
    snap = {
        'now': '2026-09-29T15:59:00+00:00',
        'tasks': [
            {'task_id': 'docs', 'title': 'Send application documents', 'notes': 'to ' + OFFICER,
             'status': 'open', 'origin': 'email', 'created_at': '2026-09-23T04:24:37+00:00', 'version': 3},
            {'task_id': 'fees', 'title': 'Pay hall fees', 'notes': 'bursar@example.edu',
             'status': 'open', 'origin': 'email', 'created_at': '2026-09-23T04:24:37+00:00', 'version': 1}],
        'waiting': [{'waiting_id': 'sig', 'subject': 'Endorsement', 'counterparty': ABROAD, 'status': 'waiting',
                     'last_event_at': '2026-09-24T16:54:31+00:00', 'version': 2}],
        'sent_threads': {'uni': [{'last_at': '2026-09-29T10:19:28+00:00', 'last_from_me': True, 'messages': 1,
                                  'subject': 'Exchange Application Documents', 'to': {'address': OFFICER}}],
                         'personal': []},
        'inbox': {'uni': [], 'personal': [{'from': {'address': ABROAD}, 'subject': 'Re: endorsement',
                                           'occurred_at': '2026-09-28T01:42:52+00:00'}]},
        'coverage': {'uni': cov(), 'personal': cov()},
    }
    snap.update(changes)
    return snap


class ReplayTest(unittest.TestCase):
    def test_agreement_extra_missing_never_recall(self):
        production = [{'action': 'complete_task', 'item_id': 'docs'},
                      {'action': 'complete_task', 'item_id': 'fees'}]
        snap = snapshot()
        before = copy.deepcopy(snap)
        result = replay(snap, production)
        self.assertEqual(snap, before)
        self.assertEqual(result['status'], 'comparable')
        self.assertEqual(result['agreement'], [])
        self.assertEqual(result['candidate_extra'], [])
        self.assertEqual(result['candidate_missing'], production)
        self.assertNotIn('recall', repr(result).lower())
        self.assertEqual({a['item_id']: a['assessment'] for a in result['assessments']},
                         {'docs': 'suspected', 'fees': 'checked_no_evidence', 'sig': 'suspected'})
        self.assertTrue(all(a['proposed_status'] is None for a in result['assessments']))

    def test_production_result_shape_converts(self):
        result = {'completed': [{'task_id': 'docs', 'evidence': 'e'}],
                  'received': [{'waiting_id': 'sig', 'evidence': 'e'}],
                  'skipped': [{'task_id': 'x', 'evidence': 'e', 'reason': 'version_conflict'}]}
        actions = actions_from_reconcile_result(result)
        self.assertEqual(actions, [{'action': 'complete_task', 'item_id': 'docs'},
                                   {'action': 'mark_received', 'item_id': 'sig'}])
        compared = replay(snapshot(), actions)
        self.assertEqual(compared['candidate_extra'], [])
        self.assertEqual(compared['candidate_missing'], actions)

    def test_incomplete_snapshot_is_non_comparable(self):
        cases = {
            'missing coverage for a mailbox': snapshot(coverage={'uni': cov()}),
            'missing inbox for a mailbox': snapshot(inbox={'uni': []}),
            'missing inbox entirely': {k: v for k, v in snapshot().items() if k != 'inbox'},
            'missing now': snapshot(now=None),
            'failed mailbox': snapshot(coverage={'uni': cov(), 'personal': cov(complete=False, error='auth')}),
            'no coverage': snapshot(coverage={}),
            'missing tasks': {k: v for k, v in snapshot().items() if k != 'tasks'},
        }
        for name, snap in cases.items():
            with self.subTest(name):
                result = replay(snap, [])
                self.assertEqual(result['status'], 'non_comparable')
                self.assertTrue(result['reasons'])
                self.assertNotIn('agreement', result)

    def test_candidate_write_or_send_attempt_fails(self):
        def sneaky(client):
            client.command('complete_task', {'task_id': 'docs'})

        def sender(client):
            client.send_message({'to': OFFICER})

        for candidate in (sneaky, sender):
            with self.subTest(candidate.__name__), self.assertRaises(WriteRefused):
                replay(snapshot(), [], candidate=candidate)

    def test_client_reads_are_copies(self):
        snap = snapshot()
        client = ReadOnlySnapshotClient(snap)
        client.tasks()[0]['status'] = 'done'
        client.inbox()[0]['subject'] = 'tampered'
        self.assertEqual(snap['tasks'][0]['status'], 'open')
        self.assertEqual(snap['inbox']['personal'][0]['subject'], 'Re: endorsement')
        for name in ('write', 'update_waiting', 'complete_task', 'send', 'execute'):
            with self.subTest(name), self.assertRaises(WriteRefused):
                getattr(client, name)

    def test_default_candidate_never_reaches_core_writers(self):
        boom = mock.Mock(side_effect=AssertionError('candidate wrote to Core'))
        with mock.patch('assisthub_core.tasks.complete_task', boom), \
                mock.patch('assisthub_core.waiting.update_waiting', boom):
            result = replay(snapshot(), [])
        self.assertEqual(result['status'], 'comparable')
        boom.assert_not_called()
        self.assertFalse(hasattr(reconcile_replay, 'reconcile_mail'))


if __name__ == '__main__':
    unittest.main()
