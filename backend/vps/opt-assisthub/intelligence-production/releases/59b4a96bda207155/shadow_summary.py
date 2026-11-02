"""Read-only authorized shadow brief, never formal tasks or promotion.

Default discovery is the existing single-owner course reader, not a multi-user
ACL system. API caller must use its actual authorization-filtered connection or
supply freshly authorized_batches. Never reuse a cross-user cached inventory.
Only current scope revisions are counted; stale/revoked latest scopes contribute
to a content-free stale count. No paid API or production DB validation performed.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from contracts_v2 import validate_result
from source_batches import read_course_batches, stable_source_hash

_QUERY = '''WITH latest AS (
 SELECT DISTINCT ON(scope_key) * FROM ai_shadow_queue ORDER BY scope_key,revision DESC
) SELECT q.scope_key,q.role,q.periodic,q.payload,q.request_hash,q.status AS queue_status,
 r.id AS reservation_id,r.status AS ledger_status,r.usage->>'budget_request_hash' AS ledger_hash,
 s.request_hash AS result_hash,s.payload_hash,s.input_payload,s.result,s.validation,
 s.status AS result_status,s.shadow_only,s.role AS result_role,
 s.created_at AS analyzed_at,
 s.reservation_id AS result_reservation_id,
 to_jsonb(s)->>'generation_terminal' AS generation_terminal
 FROM latest q LEFT JOIN ai_budget_reservations r ON r.request_key=q.request_key
 LEFT JOIN ai_shadow_results s ON s.request_key=q.request_key
 ORDER BY CASE WHEN q.role='astra' THEN 0 ELSE 1 END,q.scope_key'''
_COUNTS = ('pending', 'review', 'rejected', 'uncertain', 'failed', 'stale')


def _digest(payload):
    return sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                             allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def _clip(text, length):
    return text[:length] if isinstance(text, str) else ''


def shadow_brief(conn, limit=5, *, authorized_batches=None):
    """Return counts of latest batches + <=limit candidate previews, not tasks.

    limit must be int 1..20. Discovery/query failure yields unavailable and None
    counts, never a misleading empty success. Supplied authorized_batches is a
    trusted caller input, not request JSON from an untrusted end user.
    """
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('invalid_shadow_brief_limit')
    output = {'status': 'available', 'shadow_only': True,
              'label': '待复核建议，尚非正式任务', 'counts': dict.fromkeys(_COUNTS, 0),
              'suggestions': [], 'coverage': '当前授权来源的最新批次；计数不是任务数量',
              'error_code': None}
    try:
        batches = (read_course_batches(conn, as_of=datetime.now(timezone.utc).date().isoformat())
                   if authorized_batches is None else authorized_batches)
        if authorized_batches is None:
            from strategy_sources import read_daily_strategy_batch
            strategy = read_daily_strategy_batch(conn, course_batches=batches)
            if not strategy.get('deferred_reason'):
                batches = [*batches, strategy]
        allowed = {}
        for batch in batches:
            scope = batch['scope_key']
            if not isinstance(scope, str) or scope in allowed:
                raise ValueError('ambiguous_authorized_scope')
            allowed[scope] = (batch['role'], stable_source_hash(batch['payload']))
        rows = conn.execute(_QUERY).fetchall()
    except Exception:
        return {**output, 'status': 'unavailable', 'counts': None,
                'coverage': '无法确认当前授权来源或处理状态', 'error_code': 'shadow_brief_unavailable'}
    ra_suggestions = 0
    for row in rows:
        try:
            current = allowed.get(row['scope_key'])
            if (current is None or current != (row['role'], stable_source_hash(row['payload']))
                    or row['queue_status'] == 'obsolete'):
                output['counts']['stale'] += 1
                continue
            result_status = row.get('result_status')
            if result_status in ('review', 'rejected'):
                if row.get('ledger_status') != 'settled':
                    output['counts']['uncertain'] += 1
                    continue
                if (row.get('shadow_only') is not True or row.get('result_role') != row['role']
                        or row.get('result_reservation_id') != row.get('reservation_id')
                        or not row.get('reservation_id')
                        or not isinstance(row.get('request_hash'), str)
                        or not re.fullmatch(r'[a-f0-9]{64}', row['request_hash'])
                        or row['request_hash'] != row.get('ledger_hash')
                        or row['request_hash'] != row.get('result_hash')
                        or _digest(row['input_payload']) != row.get('payload_hash')
                        or stable_source_hash(row['input_payload']) != current[1]):
                    output['counts']['stale'] += 1
                    continue
                checked = validate_result(row['role'], row['result'], row['input_payload'])
                stored = row.get('validation')
                if (not isinstance(stored, dict) or stored.get('status') != checked['status']
                        or stored.get('valid') != checked['valid']
                        or stored.get('shadow_only') is not True or result_status != checked['status']):
                    output['counts']['rejected'] += 1
                    continue
                output['counts'][result_status] += 1
                if result_status != 'review' or not checked['valid']:
                    continue
                result = row['result']
                items = result.get('candidates', result.get('personal_suggestions', result.get('priorities', [])))
                for item in items:
                    if row['role'] == 'course' and item.get('kind') not in ('task', 'event'):
                        continue
                    if len(output['suggestions']) >= limit:
                        break
                    if row['role'] == 'ra' and ra_suggestions >= 3:
                        continue
                    facts = {f['fact_id']: f for f in row['input_payload']['facts']}
                    primary = set(row['input_payload'].get('focus_fact_ids', []))
                    ordered = sorted(item['evidence'], key=lambda e: (
                        e['fact_id'] not in primary,
                        facts[e['fact_id']]['scope_key'] != item['scope_key']))
                    evidence, seen = [], set()
                    for e in ordered:
                        if e['fact_id'] in seen:
                            continue
                        seen.add(e['fact_id'])
                        evidence.append({'fact_id': e['fact_id'], 'quote': _clip(e['quote'], 160),
                                         'shortened': len(e['quote']) > 160})
                        if len(evidence) == 2:
                            break
                    if row['role'] == 'ra':
                        ra_suggestions += 1
                    output['suggestions'].append({
                        'kind': 'shadow_suggestion',
                        'candidate_kind': item.get('kind', 'priority' if row['role'] == 'astra' else 'opportunity'),
                        'next_step': _clip(item.get('next_step'), 400),
                        'official_due_at': facts.get(item.get('official_due_fact_id'), {}).get('official_due_at'),
                        'internal_due_at': item.get('internal_due_at'),
                        'as_of': row['input_payload'].get('as_of') or row['input_payload'].get('as_of_date_utc'),
                        'analyzed_at': (row['analyzed_at'].isoformat() if isinstance(row.get('analyzed_at'), datetime)
                                        else row.get('analyzed_at')),
                        'time_note': '历史分析时点；相对日期依据保存的as_of，不是本次查询时间',
                        'title': _clip(item['title'], 160),
                        'basis': _clip(item['basis'], 300), 'scope_key': item['scope_key'],
                        'ownership': ('本人责任候选，待复核' if item.get('owner_kind') == 'user'
                                      else '责任待确认' if item.get('owner_kind', 'unknown') == 'unknown'
                                      else '小组或他人责任候选'),
                        'evidence': evidence, 'requires_review': True})
            elif row.get('ledger_status') == 'reserved' or row['queue_status'] == 'uncertain':
                output['counts']['uncertain'] += 1
            elif row.get('ledger_status') in ('failed', 'settled'):
                output['counts']['failed' if result_status == 'failed' and row.get('generation_terminal') == 'true'
                                 else 'uncertain'] += 1
            elif row['queue_status'] == 'failed' or result_status == 'failed':
                output['counts']['failed'] += 1
            else:
                output['counts']['pending'] += 1
        except Exception:
            # A malformed row is not evidence of absence; do not emit its text.
            output['counts']['rejected'] += 1
    return output
