"""Persistent shadow-only revisions; no model calls, source collection or promotion.

Factories provide mapping-row transaction contexts and commit on normal exit.
Use lock_claim inside the ledger reservation transaction and again immediately
before generation. An uncertain job occupies capacity until explicit reconciliation.
"""
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo
from hashlib import sha256
import json
from psycopg.types.json import Jsonb
from prompt_bundle import get_prompts
from shadow_pipeline import prepare
from shadow_recovery import inspect_attempt, recover_outcome


def _without_clock(value):
    # Derived root clocks only: identically named source metadata is evidence.
    result = deepcopy(value)
    if not isinstance(result, dict):
        return result
    for key in ('as_of', 'as_of_date_utc', 'clock'):
        result.pop(key, None)
    for key in ('facts', 'focus', 'focus_units', 'focus_fact_ids'):
        if isinstance(result.get(key), list):
            result[key] = sorted(result[key], key=lambda item: (
                str(item.get('id', item.get('fact_id', ''))) if isinstance(item, dict) else str(item),
                json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(',', ':'))))
    return result


class ShadowQueue:
    def __init__(self, connection_factory, max_inflight=2, lease_seconds=300):
        if not callable(connection_factory) or any(type(x) is not int or x <= 0 for x in (max_inflight, lease_seconds)):
            raise ValueError('invalid_queue_configuration')
        self.factory, self.max_inflight, self.lease_seconds = connection_factory, max_inflight, lease_seconds

    def _lock(self, conn):
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('assisthub-shadow-queue',0))")

    def enqueue(self, scope_key, role, payload, periodic=False, deferred_reason=None, daily_timezone=None):
        if not isinstance(scope_key, str) or not scope_key.strip() or type(periodic) is not bool:
            raise ValueError('invalid_queue_scope')
        if deferred_reason not in (None, 'evidence_batch_too_large'):
            raise ValueError('invalid_queue_deferral_reason')
        daily_zone = ZoneInfo(daily_timezone) if daily_timezone is not None else None
        if daily_zone is not None and (role != 'astra' or periodic):
            raise ValueError('daily_gate_requires_daily_astra')
        prepared = prepare(role, payload, *get_prompts(role, periodic=periodic), periodic=periodic)
        revision_body = deepcopy(prepared['body'])
        revision_body['input'][1]['content'] = json.dumps(_without_clock(prepared['payload']),sort_keys=True,ensure_ascii=False,separators=(',',':'))
        revision = sha256(json.dumps(revision_body,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        with self.factory() as conn:
            self._lock(conn)
            prior = conn.execute('SELECT * FROM ai_shadow_queue WHERE scope_key=%s ORDER BY revision DESC LIMIT 1', (scope_key,)).fetchone()
            # Same lock as insertion: concurrent discovery cannot bypass the
            # daily gate when its authorized source snapshot changes meanwhile.
            if prior and daily_zone is not None:
                if prior['created_at'].astimezone(daily_zone).date() >= datetime.now(daily_zone).date():
                    return None
            if (prior and prior.get('status') != 'obsolete' and prior['source_revision'] == revision
                    and prior['role'] == role and prior['periodic'] == periodic):
                return None
            sequence = prior['revision'] + 1 if prior else 1
            key = 'shadow:' + sha256(json.dumps([scope_key,role,periodic,revision,sequence], separators=(',',':')).encode()).hexdigest()
            conn.execute("UPDATE ai_shadow_queue SET status='obsolete',updated_at=now() WHERE scope_key=%s AND status='pending'", (scope_key,))
            row = conn.execute('''INSERT INTO ai_shadow_queue(scope_key,request_key,role,periodic,payload,request_hash,source_revision,last_error,available_at,revision)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,now()+(%s * interval '1 second'),%s) RETURNING *''',
                (scope_key,key,role,periodic,Jsonb(prepared['payload']),prepared['request_hash'],revision,deferred_reason,3600 if deferred_reason else 0,sequence)).fetchone()
            result = dict(row)
        return result

    def claim(self):
        with self.factory() as conn:
            self._lock(conn)
            settings = conn.execute('SELECT max_inflight FROM ai_shadow_queue_settings WHERE singleton=true').fetchone()
            if not settings or settings['max_inflight'] != self.max_inflight:
                raise ValueError('queue_capacity_configuration_mismatch')
            conn.execute("""UPDATE ai_shadow_queue q SET status='obsolete',updated_at=now()
                WHERE q.status='pending' AND EXISTS(SELECT 1 FROM ai_shadow_queue newer
                  WHERE newer.scope_key=q.scope_key AND newer.revision>q.revision)""")
            count = conn.execute("SELECT count(*) n FROM ai_shadow_queue WHERE status IN ('running','uncertain')").fetchone()['n']
            if count >= self.max_inflight:
                return None
            row = conn.execute("""SELECT * FROM ai_shadow_queue q WHERE status='pending' AND available_at<=now()
                AND last_error IS DISTINCT FROM 'evidence_batch_too_large'
                AND NOT EXISTS(SELECT 1 FROM ai_shadow_queue newer WHERE newer.scope_key=q.scope_key AND newer.revision>q.revision)
                AND NOT EXISTS(SELECT 1 FROM ai_shadow_queue other WHERE other.scope_key=q.scope_key
                  AND other.status IN ('running','uncertain'))
                ORDER BY created_at,id FOR UPDATE OF q SKIP LOCKED LIMIT 1""").fetchone()
            if not row:
                return None
            row = conn.execute("""UPDATE ai_shadow_queue SET status='running',lease_token=gen_random_uuid(),
                lease_until=now()+(%s * interval '1 second'),updated_at=now() WHERE id=%s RETURNING *""",
                (self.lease_seconds,row['id'])).fetchone()
            result = dict(row)
        return result

    def lock_claim(self, conn, job):
        row = conn.execute("""SELECT * FROM ai_shadow_queue WHERE id=%s AND status='running'
            AND lease_token=%s AND lease_until>now() FOR UPDATE""",(job['id'],job['lease_token'])).fetchone()
        if not row:
            raise ValueError('shadow_lease_lost')
        if row['request_key'] != job['request_key'] or row['request_hash'] != job['request_hash']:
            raise ValueError('shadow_claim_changed')
        return dict(row)

    def finish(self, job, outcome):
        status = outcome.get('status') if isinstance(outcome,dict) else outcome
        if status not in ('review','rejected','failed','uncertain'):
            raise ValueError('invalid_shadow_outcome')
        with self.factory() as conn:
            try:
                self.lock_claim(conn,job)
            except ValueError:
                return False
            durable = recover_outcome(conn, job['request_key'])
            reservation = conn.execute('SELECT id FROM ai_budget_reservations WHERE request_key=%s',(job['request_key'],)).fetchone()
            if durable:
                status = durable['status']
            elif reservation:
                status = 'uncertain'
            elif status in ('review','rejected'):
                raise ValueError('durable_shadow_outcome_required')
            conn.execute("UPDATE ai_shadow_queue SET status=%s,lease_token=NULL,lease_until=NULL,updated_at=now() WHERE id=%s",(status,job['id']))
        return True

    def defer(self, job, code, seconds=60):
        if type(seconds) is not int or seconds < 0 or not isinstance(code,str):
            raise ValueError('invalid_queue_deferral')
        with self.factory() as conn:
            self._lock(conn)
            current = self.lock_claim(conn,job)
            if conn.execute('SELECT id FROM ai_budget_reservations WHERE request_key=%s',(job['request_key'],)).fetchone():
                raise ValueError('reserved_request_cannot_retry')
            newer = conn.execute('SELECT id FROM ai_shadow_queue WHERE scope_key=%s AND revision>%s LIMIT 1',(current['scope_key'],current['revision'])).fetchone()
            conn.execute("""UPDATE ai_shadow_queue SET status=%s,lease_token=NULL,lease_until=NULL,
                available_at=now()+(%s * interval '1 second'),last_error=%s,updated_at=now() WHERE id=%s""",
                ('obsolete' if newer else 'pending',seconds,code,job['id']))
        return True

    def recover_expired(self):
        counts = dict(pending=0,review=0,rejected=0,failed=0,uncertain=0,obsolete=0)
        with self.factory() as conn:
            self._lock(conn)
            rows = conn.execute("SELECT * FROM ai_shadow_queue WHERE (status='running' AND lease_until<=now()) OR status='uncertain' FOR UPDATE").fetchall()
            for row in rows:
                state = inspect_attempt(conn, row['request_key'])
                status = state['status'] if state['recoverable'] else ('pending' if state['safe_to_retry'] else 'uncertain')
                if status == 'pending' and conn.execute('SELECT id FROM ai_shadow_queue WHERE scope_key=%s AND revision>%s LIMIT 1', (row['scope_key'],row['revision'])).fetchone():
                    status = 'obsolete'
                if status not in counts:
                    raise ValueError('invalid_durable_shadow_status')
                conn.execute("UPDATE ai_shadow_queue SET status=%s,lease_token=NULL,lease_until=NULL,updated_at=now() WHERE id=%s",(status,row['id']))
                counts[status] += 1
        return counts

    def invalidate_missing_scopes(self, scopes):
        """Call ONLY after successful complete authorized course-scope discovery.

        Empty is meaningful (no authorized courses); discovery failures must not
        call this method. RA/Astra and already-running work remain untouched.
        """
        if not isinstance(scopes, (list, tuple, set, frozenset)) or any(not isinstance(s,str) or not s.strip() for s in scopes):
            raise ValueError('invalid_authorized_scope_inventory')
        with self.factory() as conn:
            self._lock(conn)
            cursor = conn.execute("""UPDATE ai_shadow_queue SET status='obsolete',
                last_error='scope_not_authorized',updated_at=now()
                WHERE role='course' AND status='pending' AND NOT(scope_key=ANY(%s::text[]))""",(list(scopes),))
            count = cursor.rowcount
        return count
