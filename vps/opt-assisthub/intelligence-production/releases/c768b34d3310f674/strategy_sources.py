"""Read-only daily strategy retrieval on the existing single-owner authorization path.

Use an authorization-filtered mapping-row connection; this does not add multi-user
ACLs. Caller owns the transaction (use a consistent snapshot for all reads).
Courses become explicitly source-derived groupings, never confirmed personal goals.
"""
from datetime import datetime, timezone
import re
from contracts_v2 import validate_result
from source_batches import read_course_batches, stable_source_hash
from shadow_summary import _QUERY as _REVIEW_QUERY, _digest
from strategy_batches import daily_strategy_batch

_COURSE_QUERY = '''SELECT c.id,c.source_id,c.name FROM courses c
 JOIN sources s ON s.id=c.source_id
 WHERE s.enabled AND s.kind='moodle' ORDER BY c.id'''


def read_daily_strategy_batch(conn, as_of=None, *, course_batches=None):
    """Return a daily_strategy_batch using current sources and bound review rows.

    conn needs SELECT on courses/sources, assignments/announcements,
    wa_messages/wa_chats, ai_shadow_queue/ai_shadow_results/ai_budget_reservations.
    No writes, model calls, truncation, identity inference or canonical promotion.
    as_of defaults to the current UTC ISO timestamp; historical reviews preserve
    their original analysis clock. Discovery/query failures propagate to caller.
    """
    as_of = datetime.now(timezone.utc).isoformat() if as_of is None else as_of
    # Explicit batches are trusted fresh ACL-filtered input, never request JSON.
    batches = read_course_batches(conn, as_of=as_of) if course_batches is None else course_batches
    current = {b['scope_key']: b['payload'] for b in batches}
    projects = []
    for row in conn.execute(_COURSE_QUERY).fetchall():
        cid, sid, name = str(row['id']), str(row['source_id']), row['name']
        if not cid or not sid or not isinstance(name, str):
            raise ValueError('invalid_authorized_course')
        scopes = set()
        for batch in batches:
            facts = batch['payload']['facts']
            linked = [f for f in facts if str(f.get('course_id', '')) == cid]
            scopes.update(f['scope_key'] for f in linked)
            # Only reuse existing batch association; never infer from chat names.
            if linked:
                scopes.update(f['scope_key'] for f in facts if f.get('kind') == 'message')
        pid = 'course:' + cid
        projects.append({'project_id': pid, 'source_scope_keys': sorted(scopes), 'facts': [{
            'fact_id': 'course-registry:' + cid, 'scope_key': 'project:' + pid,
            'kind': 'course_registry', 'source_id': sid, 'course_id': cid,
            'course_name': name, 'grouping_origin': 'source-derived',
            'user_confirmed': False,
            'text': 'Source course id: ' + cid + '\nSource course name: ' + name
                    + '\nSource-derived course grouping; not user-confirmed. '
                    + 'This record does not establish a personal goal or commitment.'}]})
    reviews, excluded = [], 0
    for row in conn.execute(_REVIEW_QUERY).fetchall():
        try:
            authorized = current.get(row['scope_key'])
            valid_binding = (
                authorized is not None and row['role'] == 'course'
                and row['queue_status'] == 'review' and row['result_status'] == 'review'
                and row['ledger_status'] == 'settled' and row['shadow_only'] is True
                and row['result_role'] == 'course'
                and bool(row['reservation_id'])
                and row['result_reservation_id'] == row['reservation_id']
                and isinstance(row['request_hash'], str)
                and re.fullmatch(r'[a-f0-9]{64}', row['request_hash'])
                and row['request_hash'] == row['ledger_hash'] == row['result_hash']
                and _digest(row['input_payload']) == row['payload_hash']
                and _digest(row['payload']) == row['payload_hash']
                and stable_source_hash(row['input_payload']) == stable_source_hash(authorized)
                and row.get('generation_terminal') in ('true', True))
            if not valid_binding:
                excluded += 1
                continue
            checked = validate_result('course', row['result'], row['input_payload'])
            if not checked['valid'] or row['validation'] != checked:
                excluded += 1
                continue
            reviews.append({'role': 'course', 'status': 'review',
                            'input_payload': row['input_payload'], 'result': row['result']})
        except (KeyError, TypeError, ValueError):
            excluded += 1
    batch = daily_strategy_batch(batches, projects=projects, review_records=reviews, as_of=as_of)
    batch['excluded_review_count'] += excluded
    return batch
