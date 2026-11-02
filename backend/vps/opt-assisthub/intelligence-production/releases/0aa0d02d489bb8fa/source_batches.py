"""Deterministic single-owner adapter over the existing authorized fact reader.

This does not supply multi-user ACLs. read_course_batches uses only read_facts;
no additional queries, identities or private context are discovered. Every fact
is focused exactly once; related context can recur but retains its own scope.
Large evidence remains intact: downstream exact counting must defer/split it,
never truncate evidence and report that the batch was completely processed.
"""
from copy import deepcopy
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

MAX_BATCH_BYTES = 150000

def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def stable_source_hash(payload):
    """Queue discovery identity, separate from the immutable full request hash."""
    snapshot = deepcopy(payload)
    snapshot.pop('as_of', None)
    snapshot.pop('as_of_date_utc', None)
    snapshot['facts'] = sorted(snapshot['facts'], key=lambda fact: fact['fact_id'])
    snapshot['focus_units'] = sorted(snapshot['focus_units'])
    if 'context_units' in snapshot:
        snapshot['context_units'] = sorted(snapshot['context_units'])
    if 'focus_fact_ids' in snapshot:
        snapshot['focus_fact_ids'] = sorted(snapshot['focus_fact_ids'])
    return sha256(_json(snapshot).encode()).hexdigest()


def course_batches(facts, *, as_of, timezone='Asia/Kuala_Lumpur', max_messages=30):
    if type(max_messages) is not int or max_messages <= 0:
        raise ValueError('invalid_message_batch_limit')
    if not isinstance(as_of, str) or not as_of.strip():
        raise ValueError('explicit_as_of_required')
    ZoneInfo(timezone)
    unique = {}
    for source in facts:
        fact = deepcopy(source)
        if (not isinstance(fact, dict) or fact.get('kind') not in ('assignment','message','announcement')
                or not isinstance(fact.get('fact_id'), str) or not fact['fact_id']
                or not isinstance(fact.get('text'), str)):
            raise ValueError('invalid_source_fact')
        if fact['fact_id'] in unique and _json(unique[fact['fact_id']]) != _json(fact):
            raise ValueError('conflicting_fact_versions')
        unique[fact['fact_id']] = fact
    ordered = sorted(unique.values(), key=lambda f: f['fact_id'])
    # Lazy import keeps module import itself free of worker configuration effects.
    from worker import build_scopes
    legacy = build_scopes(ordered, as_of=as_of)
    related = {}
    for scope, snapshot in legacy.items():
        related[scope] = {f['fact_id'] for f in snapshot['facts']}
    chats = {}
    for fact in ordered:
        if fact['kind'] == 'message':
            chats.setdefault(str(fact['chat_id']), []).append(fact)
    annotated = {}
    for fact in ordered:
        value = deepcopy(fact)
        value['scope_key'] = ('chat:' + str(fact['chat_id']) if fact['kind'] == 'message' else fact['fact_id'])
        if fact['kind'] == 'assignment':
            value['official_due_at'] = fact.get('due_at')
        annotated[fact['fact_id']] = value
    batches = []
    def append(key, scope, focus, context):
        ids = set(focus) | set(context)
        payload = {'scope_key': key, 'focus_units': [scope], 'focus_fact_ids': sorted(focus),
                   'context_units': sorted({annotated[i]['scope_key'] for i in ids} - {scope}),
                   'as_of': as_of, 'timezone': timezone, 'user_identity': 'unknown',
                   'facts': [deepcopy(annotated[i]) for i in sorted(ids)]}
        batch = {'scope_key': key, 'role': 'course', 'payload': payload, 'periodic': False}
        if len(_json(payload).encode()) > MAX_BATCH_BYTES:
            batch['deferred_reason'] = 'evidence_batch_too_large'
        batches.append(batch)
    for cid, rows in sorted(chats.items()):
        rows.sort(key=lambda f: (f['timestamp'], str(f['id'])))
        scope = 'chat:' + cid
        # Use legacy association only for assignments, never overlapping messages.
        context = set()
        for key, ids in related.items():
            if key == scope or key.startswith(scope + ':batch:'):
                context.update(i for i in ids if unique[i]['kind'] == 'assignment')
        for start in range(0, len(rows), max_messages):
            chunk = rows[start:start + max_messages]
            # First fact anchor avoids day-based keys. Content hash handles changes.
            anchor = sha256(chunk[0]['fact_id'].encode()).hexdigest()[:20]
            append(scope + ':batch:' + anchor, scope, [f['fact_id'] for f in chunk], context)
    for fact in ordered:
        if fact['kind'] != 'message':
            scope = fact['fact_id']
            context = related.get(scope, set()) - {scope}
            # Restore all course assignments for announcements: legacy [:40] is
            # not an evidence-preservation policy for the v2 adapter.
            if fact['kind'] == 'announcement':
                context = {f['fact_id'] for f in ordered if f['kind'] == 'assignment'
                           and f['course_id'] == fact['course_id']}
            append(scope, scope, [scope], context)
    return sorted(batches, key=lambda batch: batch['scope_key'])


def read_course_batches(conn, *, as_of, timezone='Asia/Kuala_Lumpur', max_messages=30):
    from worker import read_facts
    return course_batches(read_facts(conn), as_of=as_of, timezone=timezone, max_messages=max_messages)
