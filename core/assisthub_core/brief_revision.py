"""Read-only Brief revision inputs; no mail evaluator or delivery persistence."""
from __future__ import annotations

import hashlib
import json
from .planner_state import _rows
from .tools.source_health import build_source_health


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
                                    separators=(',', ':')).encode()).hexdigest()


def build_brief_inputs(conn, now, *, owner_ref='legacy', scope='shared'):
    """Canonical observations not covered by exact scoped interpretation receipts.

    Uninterpreted observations are coverage gaps, not inferred tasks or closures.
    Confirmation age is not a freshness policy. Reuse canonical health colors;
    unconfirmed legacy observations or sources without health remain unknown.
    The shared host owns consistent read transactions and scope binding.
    """
    sources=_rows(conn,'SELECT source,idempotency_key,version,content_hash,last_confirmed_at '
                  'FROM source_event_latest ORDER BY source,idempotency_key')
    covered=set()
    for (raw,) in conn.execute('SELECT source_refs_json FROM interpretation_receipts '
                               'WHERE owner_ref=? AND scope=?',(owner_ref,scope)):
        for ref in json.loads(raw):
            covered.add(tuple(ref.get(k) for k in ('source','idempotency_key','version','content_hash')))
    pending=[]
    for row in sources:
        ref={k:row[k] for k in ('source','idempotency_key','version','content_hash')}
        if tuple(ref.values()) not in covered:
            pending.append(ref)
    health_rows=_rows(conn,'SELECT component_id,source,health,reason_code,summary,observed_at FROM component_health')
    health=build_source_health(lambda:health_rows,now)['data']['sources']
    freshness={}
    gaps=[]
    for name in sorted({s['source'] for s in sources}):
        color=health.get(name,{}).get('color','grey')
        confirmed=all(row['last_confirmed_at'] for row in sources if row['source']==name)
        status='current' if color=='green' and confirmed else 'unknown' if color=='grey' or not confirmed else 'stale'
        freshness[name]={'status':status,'color':color}
        if status!='current':
            gaps.append('source %s: %s coverage' % (name,status))
    if pending:
        gaps.append('%d latest observations pending interpretation' % len(pending))
    # Business objects are authoritative. Operational usage/context/probe clocks
    # never rewrite their revision; case metadata is scoped by the trusted host.
    objects={
        'tasks':_rows(conn,'SELECT task_id,title,notes,due_at,due_kind,status,kind,estimate_minutes,'
                      'earliest_start,snoozed_until,origin FROM tasks ORDER BY task_id'),
        'waiting':_rows(conn,'SELECT waiting_id,subject,notes,counterparty,channel,status,since,expect_by,'
                        'expect_kind,last_event_at FROM waiting ORDER BY waiting_id'),
        'events':_rows(conn,"SELECT event_id,title,starts_at,ends_at,kind,status,task_id,source,notes "
                       "FROM events WHERE status!='cancelled' ORDER BY event_id"),
        'day_plans':_rows(conn,"SELECT task_id,plan_date,minutes,status FROM day_plans "
                          "WHERE status!='moved' ORDER BY task_id,plan_date,plan_id"),
        'cases':_rows(conn,'SELECT case_id,kind,subject,lifecycle,outcome FROM cases WHERE owner_ref=? '
                      'AND scope=? ORDER BY case_id',(owner_ref,scope)),
    }
    semantic_sources=[{k:s[k] for k in ('source','idempotency_key','version','content_hash')} for s in sources]
    return {'business_revision':_digest(objects),'observations':semantic_sources,
            'source_freshness':freshness,'pending_interpretations':pending,'gaps':gaps}


def brief_revision(data, canonical_inputs=None):
    """Hash material business projection, excluding read clock and delivery state."""
    def stable(value):
        if isinstance(value,dict):
            return {k:stable(v) for k,v in value.items() if k not in
                    ('from','to','started_at','last_plan_run','as_of','freshness_s','last_verified',
                     'since','until','notification','revision')}
        if isinstance(value,list):
            return [stable(v) for v in value]
        return value
    material={k:v for k,v in data.items() if k not in ('ai_cost','system','revision','notification')}
    return _digest({'projection':stable(material),'canonical':canonical_inputs})


def notification_state(revision, last_notified_revision):
    return {'material_change':revision!=last_notified_revision,
            'last_notified_revision':last_notified_revision,
            'delivery_recorded':False}
