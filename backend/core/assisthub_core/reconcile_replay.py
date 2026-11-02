"""Paired, read-only replay of the mail reconciliation candidate against production.

Input is a private pre-write snapshot captured before production ran:

    {now, tasks, waiting, sent_threads: {account: rows}, inbox: {account: rows},
     coverage: {account: {observed_at, watermark, complete, error, last_success}}}

The candidate only reads through ReadOnlySnapshotClient; any write or send attempt
raises WriteRefused, so a candidate that tries one fails the replay loudly. The
comparison is agreement / candidate_extra / candidate_missing against the supplied
production actions. Production is not ground truth, so nothing here is a recall
figure. A snapshot without every mailbox's inbox, sent threads and complete coverage,
or without a fixed now, is ``non_comparable``; no missing history is filled in.
"""
from __future__ import annotations

import copy

from .reconcile import _instant
from .reconcile_assess import assess_mail, coverage_gaps

READS = frozenset({'now', 'tasks', 'waiting', 'sent_threads', 'inbox', 'coverage'})


class WriteRefused(RuntimeError):
    """The candidate path attempted a write or send."""


class ReadOnlySnapshotClient:
    """Reads deep copies of a snapshot; every other attribute is a refused write/send."""

    def __init__(self, snapshot):
        object.__setattr__(self, '_snapshot', snapshot)

    def __getattr__(self, name):
        raise WriteRefused('candidate path may not call %r: replay is read-only' % name)

    def __setattr__(self, name, value):
        raise WriteRefused('candidate path may not set %r: replay is read-only' % name)

    def _read(self, key):
        return copy.deepcopy(self._snapshot.get(key))

    @property
    def now(self):
        return _instant(self._snapshot.get('now'))

    def tasks(self):
        return self._read('tasks')

    def waiting(self):
        return self._read('waiting')

    def coverage(self):
        return self._read('coverage')

    def sent_threads(self):
        return [dict(row, account=account) for account, rows in sorted(self._read('sent_threads').items())
                for row in rows]

    def inbox(self):
        return [dict(row, account=account) for account, rows in sorted(self._read('inbox').items())
                for row in rows]


def default_candidate(client):
    return assess_mail(client.now, client.tasks(), client.waiting(), client.sent_threads(),
                       client.inbox(), client.coverage())


def snapshot_gaps(snapshot):
    """Why a snapshot cannot support a paired comparison (empty list: comparable)."""
    gaps = []
    if _instant(snapshot.get('now')) is None:
        gaps.append('snapshot has no fixed now with an explicit offset')
    for key in ('tasks', 'waiting'):
        if not isinstance(snapshot.get(key), list):
            gaps.append('snapshot is missing %s' % key)
    coverage = snapshot.get('coverage')
    if not isinstance(coverage, dict):
        gaps.append('snapshot is missing coverage')
        coverage = {}
    mail_accounts = set()
    for key in ('sent_threads', 'inbox'):
        rows = snapshot.get(key)
        if not isinstance(rows, dict):
            gaps.append('snapshot is missing %s per account' % key)
            continue
        mail_accounts |= set(rows)
        for account in sorted(set(coverage) - set(rows), key=str):
            gaps.append('%s has coverage but no %s' % (account, key))
    gaps += coverage_gaps(coverage, mail_accounts)
    return gaps


def actions_from_assessments(assessments):
    names = {'task': 'complete_task', 'waiting': 'mark_received'}
    return [{'action': names[a['item_kind']], 'item_id': a['item_id']}
            for a in assessments if a['assessment'] == 'matched']


def actions_from_reconcile_result(result):
    """Applied actions from a reconcile_mail result (skipped entries were not applied)."""
    return ([{'action': 'complete_task', 'item_id': r['task_id']} for r in result.get('completed') or []]
            + [{'action': 'mark_received', 'item_id': r['waiting_id']} for r in result.get('received') or []])


def replay(snapshot, production_actions, candidate=default_candidate):
    gaps = snapshot_gaps(snapshot)
    if gaps:
        return {'status': 'non_comparable', 'reasons': gaps}
    assessments = candidate(ReadOnlySnapshotClient(snapshot))
    key = lambda a: (a['action'], str(a['item_id']))
    cand = {key(a): a for a in actions_from_assessments(assessments)}
    prod = {key(a): {'action': a['action'], 'item_id': a['item_id']} for a in production_actions}
    pick = lambda source, keys: [source[k] for k in sorted(keys)]
    return {'status': 'comparable',
            'agreement': pick(cand, cand.keys() & prod.keys()),
            'candidate_extra': pick(cand, cand.keys() - prod.keys()),
            'candidate_missing': pick(prod, prod.keys() - cand.keys()),
            'assessments': assessments,
            'note': 'agreement with production on the same pre-write snapshot; production is not ground truth'}
