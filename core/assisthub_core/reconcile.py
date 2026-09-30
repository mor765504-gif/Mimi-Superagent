"""Pure, conservative mail reconciliation; no persistence, network or clock reads.

reconcile(now, tasks, waiting, sent_threads, inbox) takes mapping rows. Mail may
be a flattened payload, an envelope with ``payload``, or a source_events row
with ``payload_json`` and ``occurred_at``. Datetimes need explicit offsets;
date-only due_at means the end of that day at +08:00 (as in tasks.py).

Results: complete_tasks [{task_id, evidence}], duplicate_groups [[task_id, ...]],
waiting_received [{waiting_id, evidence}], maybe [{task_id|waiting_id, evidence,
reason}]. All lists have stable ordering. Only open, non-Moodle tasks participate.
Groups are conservative, disjoint pairwise matches: no transitive bridge can
relax the one-hour deadline or shared-deliverable rule. Propagation also requires
the same mail to postdate every member's creation; otherwise direct matches stand.

Gmail currently stores ``messages`` as a count. When last_from_me is false that
count cannot establish when the user sent anything, so it never completes a
task. An optional message list can establish older sends via from_me /
last_from_me / SENT labelIds and an explicit date/at/occurred_at. Observation
times never substitute for send/receive times. Inbox occurrence is taken from
occurred_at or date/received_at, including RFC email Date headers.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

LOCAL_TZ = timezone(timedelta(hours=8))
EMAIL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+")
WORDS = re.compile(r"[a-z]+(?:'[a-z]+)?|[\u3400-\u9fff]{2,}")
# Action verbs, deadline boilerplate, dates and generic mail/education words do
# not identify a deliverable. Addresses/URLs are removed before tokenization.
STOP = frozenset("""
the and for from with this that your you our are was were has have had will would
can could should must may not before after about into onto out its it's their
they them then than all any one two please send sent sending submit submitted
submission submissions complete completed completing completion deadline
deadlines due date dates today tomorrow early late last next day days time
request requested instructions instructed information reminder remind email
mail emails reply replies re fw fwd regarding received confirmation university
student semester spring autumn summer winter october september january
february march april june july august november december hong kong chinese
of to in on at by as is it be an a or no if so we me my i need needs required
谢谢 請 请 提交 发给 發給 截止 邮件 郵件 提醒 收到 完成
""".split())
# Small explicit bilingual glossary, not a language/model dependency. Known
# phrases map to one concept (record sheet is not two separate duplicate votes).
ALIASES = {
    'application': ('applications', '申请', '申請'),
    'document': ('documents', 'docs', '材料', '资料', '資料', '文件'),
    'cuhk': ('香港中文大学', '香港中文大學', '港中文', '中大'),
    'exchange': ('exchanges', '交换', '交換'),
    'record_sheet': ('record sheet', 'record_sheet', '记录表', '記錄表'),
    'passport': ('passports', '护照', '護照'),
    'transcript': ('transcripts', '成绩单', '成績單'),
    'endorsement': ('endorsements', '回签', '回簽', '签字', '簽字'),
    'visa': ('visas', '签证', '簽證'),
}


def _text(value):
    return unicodedata.normalize('NFKC', str(value or '')).casefold()


def _addresses(value):
    if isinstance(value, dict):
        value = value.get('address')
    if isinstance(value, (list, tuple)):
        return set().union(*(_addresses(v) for v in value)) if value else set()
    return set(EMAIL.findall(_text(value)))


def _keywords(value):
    text = EMAIL.sub(' ', _text(value))
    text = re.sub(r'https?://\S+', ' ', text)
    found = set()
    for concept, aliases in ALIASES.items():
        for alias in (concept, *aliases):
            # English matches whole words; Chinese concepts can be embedded in
            # a sentence. Underscores in filenames are word separators here.
            pattern = re.escape(alias).replace(r'\ ', r'[\s_]+')
            if alias.isascii():
                pattern = r'(?<![a-z])' + pattern + r'(?![a-z])'
            text, count = re.subn(pattern, ' ', text)
            if count:
                found.add(concept)
    found.update(word for word in WORDS.findall(text) if len(word) >= 3 and word not in STOP)
    return found


def _instant(value):
    if isinstance(value, datetime):
        dt = value
    elif value:
        try:
            dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except ValueError:
            try:
                dt = parsedate_to_datetime(str(value))
            except (TypeError, ValueError, OverflowError):
                return None
    else:
        return None
    return dt if dt.tzinfo is not None and dt.utcoffset() is not None else None


def _due(row):
    value = row.get('due_at')
    if value and len(str(value)) == 10:
        try:
            return datetime.combine(datetime.fromisoformat(value).date(), datetime.max.time(), LOCAL_TZ)
        except ValueError:
            return None
    return _instant(value)


def _payload(row):
    payload = row.get('payload')
    if payload is None and row.get('payload_json'):
        try:
            payload = json.loads(row['payload_json'])
        except (TypeError, ValueError):
            return {}
    if payload is not None:
        # Keep source occurrence metadata, but do not mutate either input map.
        return {**row, **payload} if isinstance(payload, dict) else {}
    return row


def _mail_time(row, *fields):
    return next((stamp for field in fields if (stamp := _instant(row.get(field))) is not None), None)


def _evidence(stamp, address, subject, incoming=False):
    subject = ' '.join(str(subject or '').split())
    if len(subject) > 100:
        subject = subject[:99] + '…'
    prefix = '时间未知' if stamp is None else '{0.month}/{0.day} {0:%H:%M}'.format(stamp.astimezone(LOCAL_TZ))
    action = '收到 %s 回复' % address if incoming else '发给 %s' % address
    return '%s %s《%s》' % (prefix, action, subject)


def _sends(rows, now):
    """Return (address, keywords, timestamp|None, evidence) candidates."""
    result = set()
    for raw in rows:
        thread = _payload(raw)
        messages = thread.get('messages')
        candidates = []
        if thread.get('last_from_me') is True:
            candidates.append((thread, _mail_time(thread, 'last_at', 'occurred_at')))
        if isinstance(messages, list):
            for msg in messages:
                if (msg.get('from_me') is True or msg.get('last_from_me') is True
                        or 'SENT' in (msg.get('labelIds') or [])):
                    candidates.append((msg, _mail_time(msg, 'at', 'date', 'occurred_at', 'last_at')))
        elif thread.get('last_from_me') is False and isinstance(messages, int) and messages > 0:
            candidates.append((thread, None))
        for msg, stamp in candidates:
            if stamp is not None and stamp > now:
                continue
            subject = msg.get('subject') or thread.get('subject') or ''
            keywords = frozenset(_keywords(subject))
            for address in _addresses(msg.get('to') or thread.get('to')):
                result.add((address, keywords, stamp, _evidence(stamp, address, subject)))
    return sorted(result, key=lambda m: (m[2] is None, m[2] or now, m[3]))


def _replies(sent_threads, inbox, now):
    result = set()
    for raw in sent_threads:
        row = _payload(raw)
        if row.get('last_from_me') is False:
            stamp = _mail_time(row, 'last_at', 'occurred_at')
            if stamp is not None and stamp <= now:
                for address in _addresses(row.get('to')):
                    result.add((address, stamp, _evidence(stamp, address, row.get('subject'), True)))
    for raw in inbox:
        row = _payload(raw)
        stamp = _mail_time(row, 'occurred_at', 'date', 'received_at')
        if stamp is not None and stamp <= now:
            for address in _addresses(row.get('from')):
                result.add((address, stamp, _evidence(stamp, address, row.get('subject'), True)))
    return sorted(result, key=lambda m: (m[1], m[2]))


def reconcile(now, tasks, waiting, sent_threads, inbox) -> dict:
    """Propose state changes from explicit mail evidence, leaving all inputs intact."""
    now = _instant(now)
    if now is None:
        raise ValueError('now must be a datetime with an explicit UTC offset')
    sent_threads = list(sent_threads)
    sends = _sends(sent_threads, now)
    rows = sorted((t for t in tasks if t.get('status') == 'open'
                   and _text(t.get('origin')) != 'moodle'
                   and (created := _instant(t.get('created_at'))) is not None and created <= now),
                  key=lambda t: t['task_id'])
    meta = {}
    matches = {}
    weak = {}
    for task in rows:
        task_id = task['task_id']
        text = '%s %s' % (task.get('title') or '', task.get('notes') or '')
        addresses, keywords = _addresses(text), _keywords(text)
        created = _instant(task['created_at'])
        meta[task_id] = (addresses, keywords, _due(task), created)
        for address, words, stamp, evidence in sends:
            if address not in addresses or (stamp is not None and stamp <= created):
                continue
            if stamp is not None and keywords & words:
                matches.setdefault(task_id, []).append((stamp, evidence))
            else:
                reason = '收件地址匹配，但没有共同的显著关键词' if not keywords & words else '线程缺少用户消息的可靠发送时间'
                # One question per task: prefer the latest dated mail over a
                # thread whose user-send time is unknown. Stable tie-breaking.
                rank = (stamp is not None, stamp or created, evidence, reason)
                if task_id not in weak or rank > weak[task_id][0]:
                    weak[task_id] = (rank, {'task_id': task_id, 'evidence': evidence, 'reason': reason})

    def duplicate(a, b):
        addresses, words, due, _ = meta[a]
        other_addresses, other_words, other_due, _ = meta[b]
        return (due is not None and other_due is not None
                and abs(due - other_due) <= timedelta(hours=1)
                and bool(addresses & other_addresses or len(words & other_words) >= 2))

    groups = []
    for task in rows:
        task_id = task['task_id']
        for group in groups:
            if all(duplicate(task_id, member) for member in group):
                group.append(task_id)
                break
        else:
            groups.append([task_id])
    groups = [g for g in groups if len(g) > 1]
    completed = {task_id: min(mail)[1] for task_id, mail in matches.items()}
    for group in groups:
        candidates = [mail for member in group for mail in matches.get(member, [])
                      if all(mail[0] > meta[other][3] for other in group)]
        if candidates:
            evidence = min(candidates)[1]
            completed.update((member, evidence) for member in group)

    replies = _replies(sent_threads, inbox, now)
    received = {}
    for item in waiting:
        if item.get('status') not in ('waiting', 'quiet'):
            continue
        since = _instant(item.get('last_event_at'))
        if since is None:
            continue
        addresses = _addresses(item.get('counterparty'))
        for address, stamp, evidence in replies:
            if address in addresses and stamp > since:
                received[item['waiting_id']] = evidence
                break
    # Completed group members no longer need a brief question about weaker mail.
    maybe = [weak[task_id][1] for task_id in sorted(weak) if task_id not in completed]
    return {
        'complete_tasks': [{'task_id': task_id, 'evidence': completed[task_id]} for task_id in sorted(completed)],
        'duplicate_groups': groups,
        'waiting_received': [{'waiting_id': item_id, 'evidence': received[item_id]} for item_id in sorted(received)],
        'maybe': maybe,
    }


# ---- Core command: load rows, reconcile, write back through the normal commands ----

def _rows(conn, sql, params=()):
    cur = conn.execute(sql, params)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def reconcile_mail(conn, args, now):
    """Close tasks the user already delivered by mail and mark answered waiting items
    received, with the mail as evidence. ``dry_run`` returns the proposal only.
    Writes go through tasks.complete_task / waiting.update_waiting with the version
    read here, so a concurrent user change wins (version_conflict, nothing written)."""
    from . import tasks as _tasks, waiting as _waiting
    tasks = _rows(conn, "SELECT * FROM tasks WHERE status = 'open'")
    waiting = _rows(conn, "SELECT * FROM waiting WHERE status = 'waiting'")
    # every stored version of a sent thread: a later user reply must not hide an
    # earlier answer from the other side
    sent = _rows(conn, "SELECT payload_json, occurred_at FROM source_events "
                       "WHERE source = 'gmail' AND kind = 'sent_thread'")
    inbox = _rows(conn, "SELECT e.payload_json, e.occurred_at FROM source_events e "
                        "JOIN (SELECT idempotency_key, MAX(version) AS v FROM source_events "
                        "      WHERE source = 'gmail' AND kind = 'email' GROUP BY idempotency_key) m "
                        "  ON e.idempotency_key = m.idempotency_key AND e.version = m.v")
    proposal = reconcile(now, tasks, waiting, sent, inbox)
    versions = {t['task_id']: t['version'] for t in tasks}
    waiting_versions = {w['waiting_id']: w['version'] for w in waiting}
    result = {'applied': not args.get('dry_run'), 'reason': None, 'completed': [], 'received': [],
              'skipped': [], 'maybe': proposal['maybe']}
    if args.get('dry_run'):
        result.update(completed=proposal['complete_tasks'], received=proposal['waiting_received'])
        return result
    for item in proposal['complete_tasks']:
        receipt = _tasks.complete_task(conn, {'task_id': item['task_id'], 'evidence': item['evidence'],
                                              'expected_version': versions.get(item['task_id']),
                                              'by': 'reconcile_mail'}, now)
        (result['completed'] if receipt.get('applied') else result['skipped']).append(
            dict(item, reason=receipt.get('reason')))
    for item in proposal['waiting_received']:
        receipt = _waiting.update_waiting(conn, {'waiting_id': item['waiting_id'], 'status': 'received',
                                                 'note': '已收到回信：' + item['evidence'],
                                                 'expected_version': waiting_versions.get(item['waiting_id'])}, now)
        (result['received'] if receipt.get('applied') else result['skipped']).append(
            dict(item, reason=receipt.get('reason')))
    return result


COMMANDS = {'reconcile_mail': reconcile_mail}
