"""Per-item mail reconciliation judgements; pure, no persistence, network or clock reads.

assess_mail(now, tasks, waiting, sent_threads, inbox, coverage) returns one entry per
open task / waiting item it considers:

    {item_kind: 'task'|'waiting', item_id, task_version|waiting_version, assessment,
     reason, evidence_refs: [{evidence, accounts}], coverage_ref: {account: watermark},
     proposed_status: 'done'|'received'|None}

assessment is a judgement for this run, never a business status:
  matched              exactly what reconcile() would act on for the same input
                       (task -> complete_task, waiting -> received; waiting is never done)
  suspected            mail worth a human look: reconcile()'s ``maybe`` or a reply from
                       the task's address after the task was created; never written back
  checked_no_evidence  the item is addressable and every mailbox in ``coverage`` is complete,
                       error-free and has a watermark; valid only for this item version and
                       these per-account watermarks (see still_valid)
  unresolved           could not be judged: no address, no reliable time, or a mailbox
                       missing, failed or incomplete

Mail rows carry their mailbox as ``account`` (row or payload), or sent_threads / inbox
may be given as {account: rows}. Rows without an account are attributed to ``None``,
which never has coverage. coverage is {account: {observed_at, watermark, complete,
error, last_success}}; one mailbox's watermark is never used for another, and this
module only reports coverage it was given -- it never advances a watermark.
"""
from __future__ import annotations

from .reconcile import _addresses, _instant, _keywords, _mail_time, _payload, _text, reconcile

ASSESSMENTS = ('matched', 'suspected', 'checked_no_evidence', 'unresolved')
WAITING_OPEN = ('waiting', 'quiet')


def _by_account(rows):
    """{account: [row]} from either a mapping or rows tagged with ``account``."""
    grouped = {}
    if isinstance(rows, dict):
        for account, items in rows.items():
            grouped.setdefault(account, []).extend(items or [])
        return grouped
    for row in rows or []:
        account = row.get('account')
        if account is None:
            account = _payload(row).get('account')
        grouped.setdefault(account, []).append(row)
    return grouped


def _sorted_accounts(accounts):
    return sorted(accounts, key=lambda a: (a is None, str(a)))


def coverage_gaps(coverage, mail_accounts=()):
    """Reasons the supplied coverage cannot support checked_no_evidence."""
    coverage = coverage or {}
    gaps = []
    if not coverage:
        gaps.append('没有任何邮箱的覆盖记录')
    for account in _sorted_accounts(coverage):
        entry = coverage[account] or {}
        if entry.get('error'):
            gaps.append('%s 读取失败：%s' % (account, entry['error']))
        elif entry.get('complete') is not True:
            gaps.append('%s 覆盖不完整' % account)
        elif not entry.get('watermark'):
            gaps.append('%s 没有来源水位' % account)
    for account in _sorted_accounts(set(mail_accounts) - set(coverage)):
        gaps.append('%s 有邮件但没有覆盖记录' % account)
    return gaps


def _coverage_ref(coverage):
    return {account: (entry or {}).get('watermark') for account, entry in (coverage or {}).items()}


def _task_replies(sent_threads, inbox, now):
    """Incoming mail per account: (account, address, stamp, keywords, evidence-like text)."""
    found = []
    for account, rows in sent_threads.items():
        for raw in rows:
            row = _payload(raw)
            if row.get('last_from_me') is False:
                stamp = _mail_time(row, 'last_at', 'occurred_at')
                for address in _addresses(row.get('to')):
                    found.append((account, address, stamp, row.get('subject')))
    for account, rows in inbox.items():
        for raw in rows:
            row = _payload(raw)
            stamp = _mail_time(row, 'occurred_at', 'date', 'received_at')
            for address in _addresses(row.get('from')):
                found.append((account, address, stamp, row.get('subject')))
    return [(account, address, stamp, frozenset(_keywords(subject)), subject)
            for account, address, stamp, subject in found if stamp is not None and stamp <= now]


def assess_mail(now, tasks, waiting, sent_threads, inbox, coverage) -> list[dict]:
    """Judge every open task / waiting item against the supplied mail and coverage."""
    now = _instant(now)
    if now is None:
        raise ValueError('now must be a datetime with an explicit UTC offset')
    tasks, waiting = list(tasks), list(waiting)
    sent_by, inbox_by = _by_account(sent_threads), _by_account(inbox)
    accounts = set(sent_by) | set(inbox_by)
    all_sent = [row for account in _sorted_accounts(sent_by) for row in sent_by[account]]
    all_inbox = [row for account in _sorted_accounts(inbox_by) for row in inbox_by[account]]
    # The one matcher: matched/maybe mean exactly what reconcile() says for this input.
    legacy = reconcile(now, tasks, waiting, all_sent, all_inbox)
    per_account = {account: reconcile(now, tasks, waiting, sent_by.get(account, []), inbox_by.get(account, []))
                   for account in accounts}

    def refs(key, id_field, item_id, evidence):
        sources = [account for account, result in per_account.items()
                   if any(id_field in r and r[id_field] == item_id and r['evidence'] == evidence
                          for r in result[key])]
        return [{'evidence': evidence, 'accounts': _sorted_accounts(sources)}]

    completed = {r['task_id']: r['evidence'] for r in legacy['complete_tasks']}
    maybe = {r['task_id']: r for r in legacy['maybe'] if 'task_id' in r}
    waiting_maybe = {r['waiting_id']: r for r in legacy['maybe'] if 'waiting_id' in r}
    received = {r['waiting_id']: r['evidence'] for r in legacy['waiting_received']}
    gaps = coverage_gaps(coverage, accounts)
    cov_ref = _coverage_ref(coverage)
    replies = _task_replies(sent_by, inbox_by, now)
    out = []

    for task in sorted((t for t in tasks if t.get('status') == 'open' and _text(t.get('origin')) != 'moodle'),
                       key=lambda t: t['task_id']):
        task_id = task['task_id']
        entry = {'item_kind': 'task', 'item_id': task_id, 'task_version': task.get('version'),
                 'evidence_refs': [], 'coverage_ref': cov_ref, 'proposed_status': None}
        out.append(entry)
        text = '%s %s' % (task.get('title') or '', task.get('notes') or '')
        addresses, keywords = _addresses(text), _keywords(text)
        created = _instant(task.get('created_at'))
        if task_id in completed:
            entry.update(assessment='matched', proposed_status='done',
                         reason='发信证据满足现有对账规则（关闭仍以写回回执为准）',
                         evidence_refs=refs('complete_tasks', 'task_id', task_id, completed[task_id]))
            continue
        if created is None or created > now:
            entry.update(assessment='unresolved', reason='任务缺少可靠的创建时间，无法按时间判断邮件')
            continue
        if task_id in maybe:
            entry.update(assessment='suspected', reason=maybe[task_id]['reason'],
                         evidence_refs=refs('maybe', 'task_id', task_id, maybe[task_id]['evidence']))
            continue
        incoming = [r for r in replies if r[1] in addresses and r[2] > created]
        if incoming:
            # prefer a reply sharing a deliverable keyword, then the latest one
            account, address, stamp, words, subject = max(
                incoming, key=lambda r: (bool(keywords & r[3]), r[2], str(r[4]), str(r[0])))
            reason = ('对方来信提到相同事项，可能确认已交付；需人工确认' if keywords & words
                      else '对方在任务创建后来信，但未提到相同事项；需人工确认')
            sources = sorted({r[0] for r in incoming if r[2] == stamp and r[1] == address and r[4] == subject},
                             key=lambda a: (a is None, str(a)))
            entry.update(assessment='suspected', reason=reason,
                         evidence_refs=[{'evidence': '%s 收到 %s 来信《%s》' % (stamp.isoformat(), address,
                                                                            ' '.join(str(subject or '').split())),
                                         'accounts': sources}])
            continue
        if not addresses:
            entry.update(assessment='unresolved', reason='任务没有可对账的邮件地址')
        elif gaps:
            entry.update(assessment='unresolved', reason='邮箱覆盖不足：' + '；'.join(gaps))
        else:
            entry.update(assessment='checked_no_evidence', reason='已查覆盖范围内邮件，未见完成证据')

    for item in sorted((w for w in waiting if w.get('status') in WAITING_OPEN), key=lambda w: w['waiting_id']):
        waiting_id = item['waiting_id']
        entry = {'item_kind': 'waiting', 'item_id': waiting_id, 'waiting_version': item.get('version'),
                 'evidence_refs': [], 'coverage_ref': cov_ref, 'proposed_status': None}
        out.append(entry)
        if waiting_id in received:
            # A reply only ever means received; whether it settles the matter is the user's call.
            entry.update(assessment='matched', proposed_status='received',
                         reason='对方在最后事件后回信（只可标记为 received）',
                         evidence_refs=refs('waiting_received', 'waiting_id', waiting_id, received[waiting_id]))
        elif _instant(item.get('last_event_at')) is None:
            entry.update(assessment='unresolved', reason='等待项缺少可靠的最后事件时间')
        elif waiting_id in waiting_maybe:
            candidate = waiting_maybe[waiting_id]
            entry.update(assessment='suspected', reason=candidate['reason'],
                         evidence_refs=refs('maybe', 'waiting_id', waiting_id, candidate['evidence']))
        elif not _addresses(item.get('counterparty')):
            entry.update(assessment='unresolved', reason='对方没有可对账的邮件地址')
        elif gaps:
            entry.update(assessment='unresolved', reason='邮箱覆盖不足：' + '；'.join(gaps))
        else:
            entry.update(assessment='checked_no_evidence', reason='已查覆盖范围内邮件，未见回信')
    return out


def still_valid(prior_assessment, item_version, coverage) -> bool:
    """True when a prior checked_no_evidence still holds: same item version and, for every
    mailbox, the same complete, error-free coverage at the same watermark. New mail
    (watermark moved), an item change or any coverage change invalidates it."""
    if not prior_assessment or prior_assessment.get('assessment') != 'checked_no_evidence':
        return False
    key = 'waiting_version' if prior_assessment.get('item_kind') == 'waiting' else 'task_version'
    prior_version = prior_assessment.get(key)
    if item_version is None or prior_version is None or prior_version != item_version:
        return False
    if coverage_gaps(coverage):
        return False
    return _coverage_ref(coverage) == (prior_assessment.get('coverage_ref') or {})
