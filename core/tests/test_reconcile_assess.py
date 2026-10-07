"""assess_mail / still_valid: per-item reconciliation judgements. Synthetic data only."""
import copy
import unittest
from datetime import datetime, timezone

from assisthub_core.reconcile import reconcile
from assisthub_core.reconcile_assess import ASSESSMENTS, assess_mail, still_valid
from assisthub_core.tools.brief import get_brief

NOW = datetime(2026, 9, 29, 15, 59, tzinfo=timezone.utc)
CREATED = '2026-09-23T04:24:37+00:00'
OFFICER = 'officer@partner.example.edu'
ABROAD = 'abroad@home.example.edu'
SUBJECT = 'Exchange Application Documents'
SENT = {'account': 'uni', 'last_at': '2026-09-29T10:19:28+00:00', 'last_from_me': True,
        'messages': 1, 'subject': SUBJECT, 'to': {'address': OFFICER}}
W1 = '2026-09-29T15:00:00+00:00'
W2 = '2026-09-29T15:30:00+00:00'


def cov(watermark=W1, complete=True, error=None):
    return {'observed_at': watermark, 'watermark': watermark, 'complete': complete,
            'error': error, 'last_success': watermark if complete and not error else None}


COVERAGE = {'uni': cov(), 'personal': cov()}


def task(task_id='docs', **changes):
    row = {'task_id': task_id, 'title': 'Send application documents', 'notes': 'to ' + OFFICER,
           'due_at': '2026-10-02T15:59:59+00:00', 'status': 'open', 'origin': 'email',
           'created_at': CREATED, 'version': 3}
    return dict(row, **changes)


def waiting(waiting_id='sig', **changes):
    row = {'waiting_id': waiting_id, 'subject': 'Record sheet endorsement',
           'counterparty': ABROAD + ' (Adviser)', 'status': 'waiting',
           'last_event_at': '2026-09-24T16:54:31+00:00', 'version': 2}
    return dict(row, **changes)


def by_id(entries):
    return {e['item_id']: e for e in entries}


class AssessMailTest(unittest.TestCase):
    def test_mixed_candidates_keep_kind_and_exact_evidence_account_provenance(self):
        tasks, waits = [task('shared')], [waiting('shared')]
        reply = {'account': 'uni', 'from': {'address': ABROAD},
                 'subject': 'Re: endorsement', 'occurred_at': '2026-09-28T01:42:52+00:00'}
        sent = [SENT, dict(SENT, account='work', subject='Hello',
                           last_at='2026-09-28T01:00:00+00:00')]
        inbox = [reply, dict(reply, account='personal'),
                 dict(reply, account='work', subject='Another matter',
                      occurred_at='2026-09-29T01:00:00+00:00')]
        coverage = dict(COVERAGE, work=cov())
        before = copy.deepcopy((tasks, waits, sent, inbox, coverage))
        out = assess_mail(NOW, tasks, waits, sent, inbox, coverage)
        self.assertEqual((tasks, waits, sent, inbox, coverage), before)
        entries = {(e['item_kind'], e['item_id']): e for e in out}
        candidates = reconcile(NOW, tasks, waits, sent, inbox)['maybe']
        for kind, id_field, accounts in (('task', 'task_id', ['uni']),
                                        ('waiting', 'waiting_id', ['personal', 'uni'])):
            with self.subTest(kind=kind):
                entry = entries[(kind, 'shared')]
                candidate = next(r for r in candidates if id_field in r)
                self.assertEqual(entry['assessment'], 'suspected')
                self.assertIsNone(entry['proposed_status'])
                self.assertEqual(entry['reason'], candidate['reason'])
                self.assertEqual(entry['evidence_refs'],
                                 [{'evidence': candidate['evidence'], 'accounts': accounts}])

    def test_entry_shape_and_matched_equals_reconcile(self):
        tasks = [task(), task('other', title='Pay hall fees', notes='bursar@example.edu', version=1)]
        waits = [waiting()]
        reply = {'account': 'personal', 'from': {'address': ABROAD}, 'subject': 'Re: endorsement',
                 'occurred_at': '2026-09-28T01:42:52+00:00'}
        before = copy.deepcopy((tasks, waits, [SENT], [reply]))
        out = assess_mail(NOW, tasks, waits, [SENT], [reply], COVERAGE)
        self.assertEqual(before, (tasks, waits, [SENT], [reply]))  # inputs untouched
        legacy = reconcile(NOW, tasks, waits, [SENT], [reply])
        matched_tasks = {e['item_id'] for e in out if e['item_kind'] == 'task' and e['assessment'] == 'matched'}
        matched_wait = {e['item_id'] for e in out if e['item_kind'] == 'waiting' and e['assessment'] == 'matched'}
        self.assertEqual(matched_tasks, {r['task_id'] for r in legacy['complete_tasks']})
        self.assertEqual(matched_wait, {r['waiting_id'] for r in legacy['waiting_received']})
        for entry in out:
            self.assertIn(entry['assessment'], ASSESSMENTS)
            for key in ('item_kind', 'item_id', 'assessment', 'reason', 'evidence_refs', 'coverage_ref'):
                self.assertIn(key, entry)
        entries = by_id(out)
        self.assertEqual(entries['docs']['task_version'], 3)
        self.assertEqual(entries['sig']['waiting_version'], 2)
        self.assertEqual(entries['docs']['evidence_refs'][0]['accounts'], ['uni'])
        self.assertEqual(entries['sig']['evidence_refs'][0]['accounts'], ['personal'])
        self.assertEqual(entries['sig']['assessment'], 'suspected')
        self.assertEqual(entries['docs']['assessment'], 'suspected')
        self.assertEqual(matched_tasks, set())
        self.assertEqual(matched_wait, set())
        self.assertEqual(entries['other']['assessment'], 'checked_no_evidence')
        # assessment is a judgement, never a business status
        self.assertTrue(all(t['status'] == 'open' for t in tasks))

    def test_two_mailboxes_one_failing_never_checked_no_evidence(self):
        coverage = {'uni': cov(), 'personal': cov(complete=False, error='imap timeout')}
        out = by_id(assess_mail(NOW, [task(notes='to ' + OFFICER)], [waiting()], [], [], coverage))
        for item_id in ('docs', 'sig'):
            self.assertEqual(out[item_id]['assessment'], 'unresolved')
            self.assertIn('personal', out[item_id]['reason'])
        # incomplete without an error string is also not coverage
        coverage = {'uni': cov(), 'personal': cov(complete=False)}
        self.assertEqual(by_id(assess_mail(NOW, [task()], [], [], [], coverage))['docs']['assessment'],
                         'unresolved')
        # an account seen in mail but absent from coverage is not covered either
        stray = {'account': 'work', 'from': {'address': 'x@example.org'}, 'subject': 'hi',
                 'occurred_at': '2026-09-28T01:00:00+00:00'}
        self.assertEqual(by_id(assess_mail(NOW, [task()], [], [], [stray], COVERAGE))['docs']['assessment'],
                         'unresolved')
        # A send candidate from the healthy mailbox remains visible for review.
        coverage = {'uni': cov(), 'personal': cov(complete=False, error='imap timeout')}
        self.assertEqual(by_id(assess_mail(NOW, [task()], [], [SENT], [], coverage))['docs']['assessment'],
                         'suspected')

    def test_no_coverage_at_all_is_unresolved(self):
        out = by_id(assess_mail(NOW, [task()], [waiting()], [], [], {}))
        self.assertEqual(out['docs']['assessment'], 'unresolved')
        self.assertEqual(out['sig']['assessment'], 'unresolved')

    def test_no_address_is_unresolved_not_checked(self):
        out = by_id(assess_mail(NOW, [task(notes='bring printed copy')],
                                [waiting(counterparty='Ewan (in person)')], [SENT], [], COVERAGE))
        self.assertEqual(out['docs']['assessment'], 'unresolved')
        self.assertEqual(out['sig']['assessment'], 'unresolved')

    def test_semantic_delivery_reply_is_suspected_not_matched(self):
        # the other side confirms receipt; the user's send is not in the snapshot
        reply = {'account': 'uni', 'from': {'address': OFFICER},
                 'subject': 'Re: application documents received, thank you',
                 'occurred_at': '2026-09-29T11:00:00+00:00'}
        out = by_id(assess_mail(NOW, [task()], [], [], [reply], COVERAGE))
        self.assertEqual(out['docs']['assessment'], 'suspected')
        self.assertEqual(out['docs']['evidence_refs'][0]['accounts'], ['uni'])
        self.assertEqual(reconcile(NOW, [task()], [], [], [reply])['complete_tasks'], [])

    def test_non_delivery_reply_is_never_matched(self):
        reply = {'account': 'uni', 'from': {'address': OFFICER},
                 'subject': 'Office closed for the holiday',
                 'occurred_at': '2026-09-29T11:00:00+00:00'}
        out = by_id(assess_mail(NOW, [task()], [], [], [reply], COVERAGE))
        self.assertEqual(out['docs']['assessment'], 'suspected')
        self.assertNotEqual(out['docs']['reason'],
                            by_id(assess_mail(NOW, [task()], [], [], [dict(
                                reply, subject='Re: application documents received')], COVERAGE))['docs']['reason'])
        # a reply sent before the task existed is not about it
        old = dict(reply, occurred_at='2026-09-20T00:00:00+00:00')
        self.assertEqual(by_id(assess_mail(NOW, [task()], [], [], [old], COVERAGE))['docs']['assessment'],
                         'checked_no_evidence')

    def test_weak_send_from_reconcile_maybe_is_suspected(self):
        sent = dict(SENT, subject='Hello')  # address matches, no shared keyword
        out = by_id(assess_mail(NOW, [task()], [], [sent], [], COVERAGE))
        legacy = reconcile(NOW, [task()], [], [sent], [])
        self.assertEqual([m['task_id'] for m in legacy['maybe']], ['docs'])
        self.assertEqual(out['docs']['assessment'], 'suspected')

    def test_unbound_waiting_reply_never_proposes_received_or_done(self):
        reply = {'account': 'uni', 'from': {'address': ABROAD},
                 'subject': 'Re: signed and done, all complete', 'occurred_at': '2026-09-28T01:42:52+00:00'}
        out = assess_mail(NOW, [], [waiting(), waiting('q', status='quiet')], [], [reply], COVERAGE)
        self.assertEqual({e['assessment'] for e in out}, {'suspected'})
        legacy = reconcile(NOW, [], [waiting(), waiting('q', status='quiet')], [], [reply])
        self.assertEqual(legacy['waiting_received'], [])
        self.assertEqual([r['waiting_id'] for r in legacy['maybe']], ['q', 'sig'])
        for entry in out:
            self.assertIsNone(entry['proposed_status'])
            self.assertNotIn('done', repr({k: v for k, v in entry.items() if k != 'evidence_refs'}))
        # non-open waiting items are not considered at all
        self.assertEqual(assess_mail(NOW, [], [waiting(status='received'), waiting('d', status='done')],
                                     [], [reply], COVERAGE), [])
        tasks = by_id(assess_mail(NOW, [task()], [], [SENT], [], COVERAGE))
        self.assertIsNone(tasks['docs']['proposed_status'])
        self.assertEqual(tasks['docs']['assessment'], 'suspected')

    def test_new_message_after_watermark_invalidates_and_surfaces_candidate(self):
        prior = by_id(assess_mail(NOW, [task()], [], [], [], {'uni': cov(W1)}))['docs']
        self.assertEqual(prior['assessment'], 'checked_no_evidence')
        self.assertTrue(still_valid(prior, 3, {'uni': cov(W1)}))
        self.assertFalse(still_valid(prior, 3, {'uni': cov(W2)}))  # new mail
        fresh = by_id(assess_mail(NOW, [task()], [], [SENT], [], {'uni': cov(W2)}))['docs']
        self.assertEqual(fresh['assessment'], 'suspected')
        self.assertIsNone(fresh['proposed_status'])

    def test_task_version_change_invalidates(self):
        prior = by_id(assess_mail(NOW, [task()], [], [], [], COVERAGE))['docs']
        self.assertTrue(still_valid(prior, 3, COVERAGE))
        self.assertFalse(still_valid(prior, 4, COVERAGE))
        self.assertFalse(still_valid(prior, None, COVERAGE))

    def test_coverage_change_invalidates_per_account(self):
        prior = by_id(assess_mail(NOW, [task()], [], [], [], COVERAGE))['docs']
        self.assertFalse(still_valid(prior, 3, {'uni': cov()}))  # account removed
        self.assertFalse(still_valid(prior, 3, dict(COVERAGE, work=cov())))  # account added
        self.assertFalse(still_valid(prior, 3, dict(COVERAGE, personal=cov(error='auth'))))
        self.assertFalse(still_valid(prior, 3, dict(COVERAGE, personal=cov(W2))))  # other mailbox moved
        # the uni watermark is not inferred from the personal one
        self.assertFalse(still_valid(prior, 3, {'uni': dict(cov(), watermark=None), 'personal': cov(W2)}))

    def test_only_checked_no_evidence_is_reusable(self):
        for prior in by_id(assess_mail(NOW, [task(), task('x', notes='nothing')], [], [SENT], [], COVERAGE)).values():
            self.assertNotEqual(prior['assessment'], 'checked_no_evidence')
            self.assertFalse(still_valid(prior, prior['task_version'], COVERAGE))

    def test_still_valid_items_are_not_re_searched(self):
        prior = by_id(assess_mail(NOW, [task(), task('b', version=1)], [], [], [], COVERAGE))
        # caller pattern: only items whose prior judgement no longer holds are re-assessed
        rows = [task(), task('b', version=2)]
        to_search = [t for t in rows if not still_valid(prior.get(t['task_id']), t['version'], COVERAGE)]
        self.assertEqual([t['task_id'] for t in to_search], ['b'])
        self.assertFalse(still_valid(None, 1, COVERAGE))

    def test_now_must_be_aware(self):
        with self.assertRaises(ValueError):
            assess_mail(datetime(2026, 9, 29), [], [], [], [], COVERAGE)


class BriefProjectionTest(unittest.TestCase):
    def test_brief_unchanged_without_reconcile(self):
        data = get_brief(NOW, None, None, None, None)['data']
        self.assertNotIn('reconcile', data)

    def test_optional_projection_lists_judgements_and_coverage(self):
        coverage = {'uni': cov(), 'personal': cov(complete=False, error='imap timeout')}
        assessments = assess_mail(NOW, [task(), task('x', title='Pay hall fees', notes='to y@example.org')], [waiting()],
                                  [SENT], [], coverage)
        receipts = {'completed': [{'task_id': 'docs', 'evidence': 'e'}], 'received': [], 'skipped': []}
        r = get_brief(NOW, None, None, None, None,
                      reconcile={'assessments': assessments, 'coverage': coverage, 'receipts': receipts})
        section = r['data']['reconcile']
        self.assertEqual(section['status'], 'unknown')
        self.assertEqual(section['counts']['matched'], 0)
        self.assertEqual(section['counts']['suspected'], 1)
        self.assertEqual([c['task_id'] for c in section['closed_by_receipt']['completed']], ['docs'])
        self.assertEqual({a['account']: a['complete'] for a in section['coverage']},
                         {'personal': False, 'uni': True})
        self.assertTrue(any('personal' in g for g in r['coverage_gaps']))
        # without receipts nothing is reported as closed on the user's behalf
        section = get_brief(NOW, None, None, None, None,
                            reconcile={'assessments': assessments, 'coverage': coverage})['data']['reconcile']
        self.assertEqual(section['closed_by_receipt'], {'completed': [], 'received': []})


if __name__ == '__main__':
    unittest.main()
