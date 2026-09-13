"""Personal owner-credential feedback; never source mutation or AI promotion.

Caller supplies a transaction connection using the dedicated feedback role.
Authorization precedes both reads and idempotency replay, so revoked data is not
returned through audit results. The actor is a credential identity, not a verified
WhatsApp identity. Official dates/status are returned separately from personal state.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
from uuid import UUID

ACTOR = 'owner_credential'
ACTIONS = {'complete': 'completed', 'pause': 'paused', 'not_mine': 'not_mine', 'restore': 'active', 'plan': None}


class FeedbackError(ValueError):
    status_code = 400


class TargetUnavailable(FeedbackError):
    status_code = 404


class FeedbackConflict(FeedbackError):
    status_code = 409


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise FeedbackError('invalid_uuid') from None


def _json(value):
    return json.loads(json.dumps(value, default=lambda x: x.isoformat() if isinstance(x, datetime) else str(x)))


def _target(cur, kind, target_id):
    if kind == 'assignment':
        cur.execute('''SELECT a.id,a.title,a.due_at AS official_due_at,a.submission_status AS official_status
          FROM assignments a JOIN courses c ON c.id=a.course_id AND c.source_id=a.source_id
          JOIN sources s ON s.id=a.source_id WHERE a.id=%s AND s.enabled''', (target_id,))
        result = cur.fetchone()
    else:
        cur.execute('''SELECT t.id,t.title,t.due_at AS official_due_at,t.status AS official_status,t.source_kind,
          i.task_id AS intelligence_id,i.assignment_id,i.evidence_source_ids,i.evidence_fact_ids
          FROM tasks t LEFT JOIN task_intelligence i ON i.task_id=t.id
          WHERE t.id=%s AND t.status IN ('confirmed','active')''', (target_id,))
        result = cur.fetchone()
        if result:
            if result['source_kind'] != 'manual' or result['intelligence_id'] is not None:
                source_ids = result.get('evidence_source_ids') or []
                fact_ids = result.get('evidence_fact_ids') or []
                if not source_ids or not fact_ids:
                    raise TargetUnavailable('target_unavailable')
                cur.execute('SELECT count(*) AS n FROM sources WHERE id=ANY(%s::uuid[]) AND enabled', (source_ids,))
                if cur.fetchone()['n'] != len(set(map(str, source_ids))):
                    raise TargetUnavailable('target_unavailable')
                for fact_id in fact_ids:
                    prefix, separator, ident = fact_id.partition(':')
                    try:
                        ident = _uuid(ident)
                    except FeedbackError:
                        raise TargetUnavailable('target_unavailable') from None
                    if prefix == 'assignment':
                        cur.execute('''SELECT a.source_id FROM assignments a JOIN courses c
                          ON c.id=a.course_id AND c.source_id=a.source_id JOIN sources s ON s.id=a.source_id
                          WHERE a.id=%s AND s.enabled''', (ident,))
                    elif prefix == 'message':
                        cur.execute('''SELECT m.source_id FROM wa_messages m JOIN wa_chats c
                          ON c.id=m.chat_id AND c.source_id=m.source_id JOIN sources s ON s.id=m.source_id
                          WHERE m.id=%s AND s.enabled AND c.allowlisted''', (ident,))
                    elif prefix == 'announcement':
                        cur.execute('''SELECT a.source_id FROM announcements a JOIN courses c
                          ON c.id=a.course_id AND c.source_id=a.source_id JOIN sources s ON s.id=a.source_id
                          WHERE a.id=%s AND s.enabled''', (ident,))
                    else:
                        raise TargetUnavailable('target_unavailable')
                    fact = cur.fetchone()
                    if not fact or str(fact['source_id']) not in set(map(str, source_ids)):
                        raise TargetUnavailable('target_unavailable')
                if result['assignment_id']:
                    assignment = _target(cur, 'assignment', result['assignment_id'])
                    result['official_due_at'] = assignment['official_due_at']
                    result['official_status'] = assignment['official_status']
            result = {key: result[key] for key in ('id','title','official_due_at','official_status')}
    if not result:
        raise TargetUnavailable('target_unavailable')
    return _json(result)


def _identity(kind, target_id):
    if kind not in ('assignment', 'task'):
        raise FeedbackError('invalid_target_kind')
    return _uuid(target_id)


def _state(cur, kind, target_id):
    cur.execute('SELECT personal_status,planned_at,revision,actor,updated_at FROM personal_item_states WHERE target_kind=%s AND target_id=%s', (kind, target_id))
    return _json(cur.fetchone() or {'personal_status':'active','planned_at':None,'revision':0,'actor':ACTOR,'updated_at':None})


def read_state(conn, kind, target_id):
    from psycopg.rows import dict_row
    target_id = _identity(kind, target_id)
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        official = _target(cur, kind, target_id)
        return {'target_kind':kind,'target_id':target_id,'official':official,'personal':_state(cur,kind,target_id)}


def apply_feedback(conn, kind, target_id, action, expected_revision, idempotency_key, planned_at=None):
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    target_id = _identity(kind, target_id)
    request_id = _uuid(idempotency_key)
    if action not in ACTIONS or type(expected_revision) is not int or expected_revision < 0:
        raise FeedbackError('invalid_feedback_request')
    if action == 'plan':
        try:
            dt = datetime.fromisoformat(planned_at.replace('Z','+00:00')) if isinstance(planned_at,str) else planned_at
            if not isinstance(dt,datetime) or dt.tzinfo is None or dt.utcoffset() is None:
                raise ValueError()
            planned_at = dt.astimezone(timezone.utc).isoformat()
        except (ValueError, TypeError, AttributeError, OverflowError):
            raise FeedbackError('invalid_planned_at') from None
    elif planned_at is not None:
        raise FeedbackError('unexpected_planned_at')
    request = [kind,target_id,action,expected_revision,planned_at,ACTOR]
    fingerprint = sha256(json.dumps(request,separators=(',',':')).encode()).hexdigest()
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        # Global fixed namespace lock serializes absent rows and repeated keys.
        cur.execute('SELECT pg_advisory_xact_lock(%s)', (71890345011,))
        official = _target(cur, kind, target_id)
        cur.execute('SELECT request_hash,result FROM feedback_events WHERE idempotency_key=%s', (request_id,))
        event = cur.fetchone()
        if event:
            if event['request_hash'] != fingerprint:
                raise FeedbackConflict('idempotency_conflict')
            return event['result']
        state = _state(cur,kind,target_id)
        if state['revision'] != expected_revision:
            raise FeedbackConflict('revision_conflict')
        status = ACTIONS[action] or state['personal_status']
        planned = planned_at if action == 'plan' else (None if action == 'restore' else state['planned_at'])
        cur.execute('''INSERT INTO personal_item_states(target_kind,target_id,personal_status,planned_at,revision,actor)
          VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(target_kind,target_id) DO UPDATE
          SET personal_status=EXCLUDED.personal_status,planned_at=EXCLUDED.planned_at,
          revision=EXCLUDED.revision,actor=EXCLUDED.actor,updated_at=now()''',
          (kind,target_id,status,planned,expected_revision+1,ACTOR))
        result = {'target_kind':kind,'target_id':target_id,'official':official,'personal':_state(cur,kind,target_id)}
        cur.execute('''INSERT INTO feedback_events(idempotency_key,target_kind,target_id,request_hash,action,expected_revision,actor,result)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''', (request_id,kind,target_id,fingerprint,action,expected_revision,ACTOR,Jsonb(result)))
        return result
