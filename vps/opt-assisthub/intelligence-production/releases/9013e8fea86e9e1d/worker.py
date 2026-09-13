#!/usr/bin/env python3
"""Asynchronous polling worker. Only the intelligence database is writable."""
import argparse
import json
import os
import re
import signal
import time
import uuid
from datetime import datetime,timezone
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from contracts import PROMPT_VERSION,dumps,digest,validate_item
from provider import Provider,ProviderFailure
from compute_policy import BudgetExceeded,hard_limits,estimate_cost,reservation_estimate,route_enabled,route_for

STOP=False
def budget_enforced(): return os.environ.get('ASSISTHUB_COMPUTE_BUDGET_ENFORCED','false').lower()=='true'
def _usage_tokens(u):
    u=u or {}
    d=u.get('input_tokens_details') or u.get('input_token_details') or u.get('prompt_tokens_details') or {}
    vals=(u.get('input_tokens',u.get('prompt_tokens',0)),u.get('output_tokens',u.get('completion_tokens',0)),
          d.get('cached_tokens',u.get('cached_input_tokens',0)),d.get('cache_write_tokens',u.get('cache_write_tokens',0)))
    if any(type(v) is not int or v<0 for v in vals) or vals[2]+vals[3]>vals[0]:
        raise ValueError('invalid_usage_token_counts')
    return vals

def reserve_budget(conn,job,payload,route='canonical_extraction',*,explicit_complex=False,input_tokens_by_model=None):
    if not budget_enforced(): raise BudgetExceeded('budget_enforcement_required')
    try:
        spec=route_for(route,explicit_complex=explicit_complex)
        amount=reservation_estimate(spec['route'],payload,explicit_complex=explicit_complex,input_tokens_by_model=input_tokens_by_model)
        lim=hard_limits()
        if amount>lim['per_run']: raise BudgetExceeded('per_run_budget_exceeded')
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('assisthub-compute-budget',0))")
        if not owns_lease(conn,job): raise BudgetExceeded('budget_lease_lost')
        # Open reservations and uncertain settled charges survive calendar boundaries.
        # Known usage is charged to both request and settlement periods conservatively.
        t=conn.execute("""SELECT
          COALESCE(SUM(CASE WHEN status='reserved' THEN estimated_usd ELSE COALESCE(actual_usd,estimated_usd) END)
            FILTER (WHERE status='reserved' OR usage->>'budget_cost_uncertain'='true' OR period_day=CURRENT_DATE OR settled_at::date=CURRENT_DATE),0) day_total,
          COALESCE(SUM(CASE WHEN status='reserved' THEN estimated_usd ELSE COALESCE(actual_usd,estimated_usd) END)
            FILTER (WHERE status='reserved' OR usage->>'budget_cost_uncertain'='true' OR period_month=date_trunc('month',CURRENT_DATE)::date
              OR date_trunc('month',settled_at)::date=date_trunc('month',CURRENT_DATE)::date),0) month_total
          FROM ai_budget_reservations WHERE status IN ('reserved','settled','failed')""").fetchone()
        from decimal import Decimal
        if Decimal(str(t['day_total']))+amount>lim['daily']: raise BudgetExceeded('daily_budget_exceeded')
        if Decimal(str(t['month_total']))+amount>lim['monthly']: raise BudgetExceeded('monthly_budget_exceeded')
        key=f"job:{job['id']}:{spec['route']}:attempt:{job['attempts']}"
        row=conn.execute("""INSERT INTO ai_budget_reservations(request_key,job_id,route,model,estimated_input_tokens,estimated_output_tokens,estimated_usd)
          VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(request_key) DO NOTHING RETURNING *""",
          (key,job['id'],spec['route'],spec['model'],input_tokens_by_model[spec['model']],int(spec.get('max_output_tokens',4000)),amount)).fetchone()
        if row is None: raise BudgetExceeded('reservation_already_exists')
        return row
    except BudgetExceeded: raise
    except Exception as exc: raise BudgetExceeded('budget_ledger_unavailable') from exc

def settle_budget(conn,reservation,meta,status='succeeded'):
    if not reservation: return
    # A persistence failure after a successful settlement must not charge twice.
    current=conn.execute("SELECT status FROM ai_budget_reservations WHERE id=%s FOR UPDATE",(reservation['id'],)).fetchone()
    if not current or current['status']!='reserved': return
    from decimal import Decimal
    meta=meta or {}; u=meta.get('usage') or {}; actual=Decimal(str(reservation['estimated_usd']))
    i=o=c=w=0
    uncertain=True
    try:
        i,o,c,w=_usage_tokens(u)
        if (status=='succeeded' and len(meta.get('attempts',[]))==1 and i>0
                and 'input_tokens' in u and 'output_tokens' in u):
            actual=estimate_cost(meta.get('model',reservation['model']),i,o,c,w)
            uncertain=False
    except (ValueError,TypeError,AttributeError):
        # Missing/malformed usage and ambiguous failures keep the full reservation.
        pass
    # This flag is application-owned; provider metadata cannot clear an unknown cost.
    # Reported valid usage is not independent invoice verification. Reconciliation
    # must explicitly clear uncertain charges; calendar changes must not do so.
    u=dict(u) if isinstance(u,dict) else {}
    u['budget_cost_uncertain']=uncertain
    conn.execute("UPDATE ai_budget_reservations SET status=%s,actual_input_tokens=%s,actual_output_tokens=%s,actual_usd=%s,usage=%s,settled_at=now() WHERE id=%s",
      ('settled' if status=='succeeded' else 'failed',i,o,actual,Jsonb(u),reservation['id']))
    conn.execute("""INSERT INTO ai_model_usage(reservation_id,job_id,route,model,provider_model,provider_response_id,attempts,usage,estimated_usd,actual_usd,status)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
      (reservation['id'],reservation['job_id'],reservation['route'],meta.get('model',reservation['model']),meta.get('provider_model'),meta.get('response_id'),
       Jsonb(meta.get('attempts',[])),Jsonb(u),reservation['estimated_usd'],actual,'succeeded' if status=='succeeded' else 'failed'))

def defer_budget(conn,job,exc):
    if not owns_lease(conn,job): return
    code=str(exc)
    # Budget denial occurs before generation; it must not exhaust provider retries.
    # A duplicate reservation is exceptional and requires inspection, not replay.
    if code=='reservation_already_exists':
        fail(conn,job,exc); return
    delay="now()+interval '1 hour'"
    if code=='daily_budget_exceeded': delay="date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'+interval '1 day'"
    if code=='monthly_budget_exceeded': delay="(date_trunc('month',now() AT TIME ZONE 'UTC')+interval '1 month') AT TIME ZONE 'UTC'"
    conn.execute("UPDATE ai_processing_jobs SET status='pending',attempts=GREATEST(attempts-1,0),last_error=%s,lease_until=NULL,lease_token=NULL,finished_at=NULL,available_at="+delay+" WHERE id=%s",
                 (code,job['id']))

def connect(url=None):
    conn=psycopg.connect(url or os.environ['DATABASE_URL'],row_factory=dict_row,connect_timeout=15)
    if conn.execute('SELECT current_user AS role').fetchone()['role']!='assisthub_intelligence':
        conn.close();raise RuntimeError('dedicated_runtime_role_required')
    return conn

def log(event,**fields):
    print(dumps({'event':event,'at':datetime.now(timezone.utc).isoformat(),**fields}),flush=True)

def read_facts(conn,lock=False):
    if lock:
        conn.execute('SELECT intelligence_lock_sources()')
    suffix=''
    assignments=conn.execute('''SELECT a.id,a.source_id,a.course_id,a.external_assignment_id,
      a.title,a.due_at,a.submission_status,a.instructions,a.content_hash,a.created_at,
      c.name course_name FROM assignments a JOIN sources s ON s.id=a.source_id
      JOIN courses c ON c.id=a.course_id WHERE s.enabled AND s.kind='moodle' ORDER BY a.id'''+suffix).fetchall()
    suffix=''
    messages=conn.execute('''SELECT m.id,m.source_id,m.chat_id,m.external_message_id,m.sender_name,
      m.sender_external_id,m.sent_at,m.text_body,m.content_hash,c.name chat_name
      FROM wa_messages m JOIN wa_chats c ON c.id=m.chat_id JOIN sources s ON s.id=m.source_id
      WHERE s.enabled AND c.allowlisted AND s.account_label<>'integration-test'
      AND COALESCE(m.raw_json->>'test','false')<>'true'
      ORDER BY m.sent_at,m.id'''+suffix).fetchall()
    suffix=''
    announcements=conn.execute('''SELECT a.id,a.source_id,a.course_id,a.external_announcement_id,
      a.title,a.body,a.published_at,a.created_at,a.content_hash FROM announcements a
      JOIN sources s ON s.id=a.source_id WHERE s.enabled AND s.kind='moodle' ORDER BY a.id'''+suffix).fetchall()
    facts=[]
    for kind,rows in [('assignment',assignments),('message',messages),('announcement',announcements)]:
        for row in rows:
            f=json.loads(dumps(row))
            f['kind']=kind; f['fact_id']=kind+':'+f['id']
            if kind=='assignment':
                f['text']=f['title']+'\n'+(f['instructions'] or '')
                # Render authoritative input fields verbatim for exact-substring evidence.
                # These labels never replace the separately typed source values.
                f['text']+='\nOfficial due_at: '+(f['due_at'] or 'unknown')
                f['text']+='\nSubmission status: '+(f['submission_status'] or 'unknown')
                f['timestamp']=f.pop('created_at')
            elif kind=='message':
                f['text']=f.pop('text_body') or ''; f['timestamp']=f['sent_at']
            else:
                f['text']=f['title']+'\n'+(f.pop('body') or '')
                f['timestamp']=f['published_at'] or f.pop('created_at')
            facts.append(f)
    return facts

def course_code(text):
    match=re.search(r'\b[A-Z]{3}\d{4}\b',text.upper())
    return match.group() if match else None

def build_scopes(facts,as_of=None):
    as_of=as_of or datetime.now(timezone.utc).date().isoformat()
    chats={}
    for f in facts:
        if f['kind']=='message': chats.setdefault(f['chat_id'],[]).append(f)
    scopes={}
    for cid,rows in chats.items():
        rows=sorted(rows,key=lambda f:(f['timestamp'],f['id']))
        code=course_code(rows[-1]['chat_name'])
        related=[f for f in facts if f['kind']=='assignment' and code and course_code(f['course_name'])==code]
        for start in range(0,len(rows),30):
            key='chat:'+cid+((':batch:'+str(start//30)) if start else '')
            scopes[key]=rows[max(0,start-10):start+40]+related
    for f in facts:
        if f['kind']=='assignment':
            code=course_code(f['course_name'])
            related=[m for rows in chats.values() for m in rows[-40:] if code and course_code(m['chat_name'])==code]
            scopes[f['fact_id']]=[f]+related[-40:]
        elif f['kind']=='announcement':
            related=[a for a in facts if a['kind']=='assignment' and a['course_id']==f['course_id']]
            scopes[f['fact_id']]=[f]+related[:40]
    return {key:{'scope_key':key,'as_of_date_utc':as_of,'timezone':'Asia/Kuala_Lumpur',
             'user_identity':'unknown','facts':sorted(rows,key=lambda f:f['fact_id'])}
            for key,rows in scopes.items() if any(f['text'].strip() for f in rows)}

def read_scopes(conn,as_of=None,lock=False):
    scopes=build_scopes(read_facts(conn,lock),as_of)
    known=conn.execute('''SELECT i.scope_key,i.canonical_key,t.title,i.evidence_fact_ids
       FROM task_intelligence i JOIN tasks t ON t.id=i.task_id ORDER BY i.canonical_key''').fetchall()
    for key,payload in scopes.items():
        payload['canonical_tasks']=[dict(t) for t in known if t['scope_key'].split(':batch:')[0]==key.split(':batch:')[0]][:100]
    return scopes

def source_revision(payload):
    """Exclude clock-only refreshes and our own canonical output from discovery identity.

    The separate input_hash still hashes the EXACT input actually sent to the model.
    Source IDs, timestamps, content hashes and authoritative fields remain included.
    """
    return digest({k:v for k,v in payload.items() if k not in ('as_of_date_utc','canonical_tasks')})

def enqueue(conn):
    scopes=read_scopes(conn)
    count=0
    conn.execute("UPDATE ai_processing_jobs SET status='obsolete',finished_at=now(),last_error='prompt_version_replaced' WHERE status='pending' AND prompt_version<>%s",(PROMPT_VERSION,))
    for key,payload in sorted(scopes.items()):
        # Fail closed instead of silently truncating an evidence document.
        if len(dumps(payload).encode())>150000:
            log('scope_too_large',scope=key); continue
        latest=conn.execute('SELECT input_payload,prompt_version,status FROM ai_processing_jobs WHERE scope_key=%s ORDER BY created_at DESC,id DESC LIMIT 1',(key,)).fetchone()
        if latest and latest['prompt_version']==PROMPT_VERSION and latest['status']!='obsolete' and source_revision(latest['input_payload'])==source_revision(payload):
            continue
        conn.execute("UPDATE ai_processing_jobs SET status='obsolete',finished_at=now(),last_error='newer_scope_snapshot' WHERE scope_key=%s AND status='pending' AND input_hash<>%s",(key,digest(payload)))
        row=conn.execute('''INSERT INTO ai_processing_jobs(scope_key,input_hash,prompt_version,input_payload)
            VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
            (key,digest(payload),PROMPT_VERSION,Jsonb(payload))).fetchone()
        count+=bool(row)
    return count

def claim(conn):
    # Expired final attempts must not stay running forever.
    conn.execute("""UPDATE ai_processing_jobs SET status='failed',lease_until=NULL,lease_token=NULL,
      finished_at=now(),last_error='lease_exhausted' WHERE status='running' AND lease_until<now() AND attempts>=4""")
    return conn.execute('''WITH picked AS (
      SELECT id FROM ai_processing_jobs WHERE attempts<4 AND
       ((status='pending' AND available_at<=now()) OR (status='running' AND lease_until<now()))
      ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1)
      UPDATE ai_processing_jobs j SET status='running',attempts=j.attempts+1,
       lease_token=gen_random_uuid(),lease_until=now()+interval '240 seconds'
      FROM picked WHERE j.id=picked.id RETURNING j.*''').fetchone()

def owns_lease(conn,job):
    return conn.execute("""SELECT id FROM ai_processing_jobs WHERE id=%s AND lease_token=%s
       AND status='running' AND lease_until>now() FOR UPDATE""",(job['id'],job['lease_token'])).fetchone()

def fail(conn,job,exc):
    if not owns_lease(conn,job): return
    retry=getattr(exc,'retryable',False) and job['attempts']<4
    # Never persist exception text: provider errors can contain echoed private data.
    code=str(exc) if isinstance(exc,ProviderFailure) else type(exc).__name__
    detail=dumps({'code':code,'model_attempts':getattr(exc,'attempts',[])})
    conn.execute('''UPDATE ai_processing_jobs SET status=%s,last_error=%s,lease_until=NULL,
      lease_token=NULL,available_at=now()+(%s * interval '1 second'),finished_at=CASE WHEN %s THEN NULL ELSE now() END
      WHERE id=%s''',('pending' if retry else 'failed',detail,min(900,30*2**job['attempts']),retry,job['id']))

def persist(conn,job,result,meta,promote=False):
    if not owns_lease(conn,job): return 'lease_lost'
    newer=conn.execute("SELECT 1 FROM ai_processing_jobs WHERE scope_key=%s AND created_at>%s AND status IN ('pending','running','succeeded') LIMIT 1",(job['scope_key'],job['created_at'])).fetchone()
    if newer:
        conn.execute("UPDATE ai_processing_jobs SET status='obsolete',finished_at=now(),lease_until=NULL,lease_token=NULL,last_error='newer_scope_job' WHERE id=%s",(job['id'],))
        return 'obsolete'
    # Lock authoritative rows against concurrent collector changes until our commit.
    live=read_scopes(conn,job['input_payload']['as_of_date_utc'],lock=True).get(job['scope_key'])
    if live is None or source_revision(live)!=source_revision(job['input_payload']) or digest(job['input_payload'])!=job['input_hash']:
        conn.execute("""UPDATE ai_processing_jobs SET status='obsolete',finished_at=now(),lease_until=NULL,
            lease_token=NULL,last_error='source_changed_during_extraction' WHERE id=%s""",(job['id'],))
        return 'obsolete'
    source_ids=sorted({f['source_id'] for f in live['facts']})
    confidence=min((i['confidence'] for i in result['items']),default=1.0)
    ext=conn.execute('''INSERT INTO ai_extractions(job_id,evidence_source_ids,confidence,model,prompt_version,
      input_hash,result,provider_response_id,provider_model,model_attempts,usage)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,processed_at''',
      (job['id'],source_ids,confidence,meta['model'],job['prompt_version'],job['input_hash'],Jsonb(result),
       meta['response_id'],meta['provider_model'],Jsonb(meta['attempts']),Jsonb(meta['usage']))).fetchone()
    seen=set()
    for index,item in enumerate(result['items']):
        v=validate_item(item,job['input_payload'])
        if v['key'] and v['key'] in seen:
            v['status']='review';v['reasons'].append('duplicate_key_within_extraction')
        seen.add(v['key'])
        # Preserve invalid output in extraction, but candidates cannot claim invalid evidence.
        if not v['fact_ids']:
            continue
        values=(v['source_ids'],v['fact_ids'],item['confidence'],meta['model'],job['prompt_version'],ext['processed_at'],job['input_hash'])
        candidate=conn.execute('''INSERT INTO task_candidates(extraction_id,item_index,kind,payload,
          validation_status,validation_reasons,canonical_key,evidence_source_ids,evidence_fact_ids,confidence,
          model,prompt_version,processed_at,input_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
          (ext['id'],index,item['kind'],Jsonb(item),v['status'],Jsonb(v['reasons']),v['key'],*values)).fetchone()['id']
        if promote and v['status']=='accepted':
            if item['kind']=='task': promote_task(conn,job,item,v,candidate,values)
            elif item['kind']=='event': promote_event(conn,job,item,v,candidate,values)
    conn.execute("""UPDATE ai_processing_jobs SET status='succeeded',finished_at=now(),lease_until=NULL,
       lease_token=NULL,last_error=NULL WHERE id=%s""",(job['id'],))
    return 'succeeded'

def promote_task(conn,job,item,v,candidate,values):
    # Database-wide key lock also protects first insertion by concurrent scope workers.
    conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(v['key'],))
    existing=conn.execute('SELECT task_id FROM task_intelligence WHERE canonical_key=%s FOR UPDATE',(v['key'],)).fetchone()
    a=v['assignment']
    state='completed' if a and a['submission_status'] in ('Submitted for grading','Graded') else 'active'
    due=a['due_at'] if a else item['inferred_due_at']
    title=a['title'] if a else item['title']
    task_values=(title,item['owner'],state,due,item['confidence'],'moodle' if a else 'ai')
    if existing:
        tid=existing['task_id']
        conn.execute('''UPDATE tasks SET title=%s,owner=%s,status=%s,due_at=%s,confidence=%s,
          source_kind=%s,updated_at=now() WHERE id=%s''',(*task_values,tid))
    else:
        tid=conn.execute('''INSERT INTO tasks(title,owner,status,due_at,confidence,source_kind)
          VALUES(%s,%s,%s,%s,%s,%s) RETURNING id''',task_values).fetchone()['id']
    conn.execute('''INSERT INTO task_intelligence(task_id,canonical_key,candidate_id,scope_key,assignment_id,
       inferred_due_at,owner_kind,urgency,importance,reply_needed,waiting_on,
       evidence_source_ids,evidence_fact_ids,confidence,model,prompt_version,processed_at,input_hash)
       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
       ON CONFLICT(task_id) DO UPDATE SET candidate_id=EXCLUDED.candidate_id,assignment_id=EXCLUDED.assignment_id,
       inferred_due_at=EXCLUDED.inferred_due_at,owner_kind=EXCLUDED.owner_kind,urgency=EXCLUDED.urgency,
       importance=EXCLUDED.importance,reply_needed=EXCLUDED.reply_needed,waiting_on=EXCLUDED.waiting_on,
       evidence_source_ids=EXCLUDED.evidence_source_ids,evidence_fact_ids=EXCLUDED.evidence_fact_ids,
       confidence=EXCLUDED.confidence,model=EXCLUDED.model,prompt_version=EXCLUDED.prompt_version,
       processed_at=EXCLUDED.processed_at,input_hash=EXCLUDED.input_hash''',
       (tid,v['key'],candidate,job['scope_key'],a['id'] if a else None,item['inferred_due_at'],item['owner_kind'],
        item['urgency'],item['importance'],item['reply_needed'],item['waiting_on'],*values))
    # Historical evidence stays attached; no delete privilege needed.
    facts={f['fact_id']:f for f in job['input_payload']['facts']}
    for ev in item['evidence']:
        f=facts[ev['fact_id']]
        field={'message':'wa_message_id','assignment':'assignment_id','announcement':'announcement_id'}[f['kind']]
        # field is selected from a constant map; all user data is parameterized.
        conn.execute(f'''INSERT INTO task_evidence(task_id,source_id,{field},excerpt)
           SELECT %s,%s,%s,%s WHERE NOT EXISTS(SELECT 1 FROM task_evidence WHERE task_id=%s AND {field}=%s AND excerpt=%s)''',
           (tid,f['source_id'],f['id'],ev['quote'],tid,f['id'],ev['quote']))

def promote_event(conn,job,item,v,candidate,values):
    conn.execute('''INSERT INTO intelligence_events(canonical_key,candidate_id,scope_key,title,starts_at,ends_at,payload,
      evidence_source_ids,evidence_fact_ids,confidence,model,prompt_version,processed_at,input_hash)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT(canonical_key) DO UPDATE SET candidate_id=EXCLUDED.candidate_id,title=EXCLUDED.title,
      starts_at=EXCLUDED.starts_at,ends_at=EXCLUDED.ends_at,payload=EXCLUDED.payload,
      evidence_source_ids=EXCLUDED.evidence_source_ids,evidence_fact_ids=EXCLUDED.evidence_fact_ids,
      confidence=EXCLUDED.confidence,model=EXCLUDED.model,prompt_version=EXCLUDED.prompt_version,
      processed_at=EXCLUDED.processed_at,input_hash=EXCLUDED.input_hash''',
      (v['key'],candidate,job['scope_key'],item['title'],item['starts_at'],item['ends_at'],Jsonb(item),*values))

def promote_validated(conn):
    latest=conn.execute('''SELECT DISTINCT ON (j.scope_key) j.*,e.id extraction_id FROM ai_processing_jobs j
       JOIN ai_extractions e ON e.job_id=j.id WHERE j.status='succeeded' AND j.prompt_version=%s
       ORDER BY j.scope_key,e.processed_at DESC''',(PROMPT_VERSION,)).fetchall()
    count=0
    for job in latest:
        live=read_scopes(conn,job['input_payload']['as_of_date_utc'],lock=True).get(job['scope_key'])
        if live is None: continue
        # Already promoted own tasks change retrieval context but not the underlying source evidence.
        old=dict(job['input_payload']);old.pop('canonical_tasks',None)
        current=dict(live);current.pop('canonical_tasks',None)
        if digest(old)!=digest(current): continue
        candidates=conn.execute("SELECT * FROM task_candidates WHERE extraction_id=%s AND validation_status='accepted' ORDER BY item_index",(job['extraction_id'],)).fetchall()
        for candidate in candidates:
            item=candidate['payload'];v=validate_item(item,job['input_payload'])
            if v['status']!='accepted' or item['kind'] not in ('task','event'): continue
            values=tuple(candidate[k] for k in ('evidence_source_ids','evidence_fact_ids','confidence','model','prompt_version','processed_at','input_hash'))
            if item['kind']=='task': promote_task(conn,job,item,v,candidate['id'],values)
            else: promote_event(conn,job,item,v,candidate['id'],values)
            count+=1
    return count

def run_one(provider=None,promote=False):
    with connect() as conn: job=claim(conn)
    if not job: return False
    if job['prompt_version']!=PROMPT_VERSION:
        with connect() as c:
            if owns_lease(c,job):
                c.execute("UPDATE ai_processing_jobs SET status='obsolete',lease_token=NULL,lease_until=NULL,finished_at=now(),last_error='prompt_version_replaced' WHERE id=%s",(job['id'],))
        return True
    reservation=None
    try:
        if not budget_enforced(): raise BudgetExceeded('budget_enforcement_required')
        hard_limits()
        provider=provider or Provider()
        counts=provider.count_extraction_input(job['input_payload'])
        with connect() as c: reservation=reserve_budget(c,job,job['input_payload'],input_tokens_by_model=counts)
        result,meta=provider.extract(job['input_payload'])
        with connect() as c: settle_budget(c,reservation,meta,'succeeded')
        meta=dict(meta); meta['budget_reservation_id']=str(reservation['id']) if reservation else None
        with connect() as conn: status=persist(conn,job,result,meta,promote)
        log('job_finished',job_id=str(job['id']),status=status,model=meta['model'])
    except BudgetExceeded as exc:
        with connect() as conn: defer_budget(conn,job,exc)
        log('job_budget_blocked',job_id=str(job['id']),error=str(exc))
    except Exception as exc:
        if reservation:
            try:
                with connect() as c: settle_budget(c,reservation,{'model':reservation['model'],'usage':{}},'failed')
            except Exception: pass
        with connect() as conn: fail(conn,job,exc)
        log('job_failed',job_id=str(job['id']),error=type(exc).__name__)
    return True

def main():
    p=argparse.ArgumentParser()
    p.add_argument('command',choices=['enqueue','once','drain','serve','status','promote-validated'])
    p.add_argument('--promote',action='store_true',help='Persist accepted internal canonical objects; requires INTELLIGENCE_PROMOTION_ENABLED=true')
    args=p.parse_args()
    if args.promote and os.environ.get('INTELLIGENCE_PROMOTION_ENABLED')!='true':
        p.error('promotion is disabled by environment')
    if args.command=='promote-validated':
        if not args.promote: p.error('promote-validated requires --promote')
        with connect() as c: log('canonical_promoted',count=promote_validated(c))
        return
    if args.command=='status':
        with connect() as c:
            print(dumps(c.execute('SELECT status,count(*) FROM ai_processing_jobs GROUP BY status').fetchall()))
        return
    if args.command in ('enqueue','serve','drain'):
        with connect() as c: log('enqueued',count=enqueue(c))
    if args.command=='enqueue': return
    if args.command=='once': run_one(promote=args.promote); return
    if args.command=='drain':
        while not STOP and run_one(promote=args.promote): pass
        return
    while not STOP:
        try:
            with connect() as c: enqueue(c)
            # At most 10 jobs before another scan; do not hold DB transactions over LLM calls.
            for _ in range(10):
                if STOP or not run_one(promote=args.promote): break
        except Exception as exc: log('worker_error',error=type(exc).__name__)
        for _ in range(30):
            if STOP: break
            time.sleep(1)

def stop(*_):
    global STOP
    STOP=True

if __name__=='__main__':
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    main()
