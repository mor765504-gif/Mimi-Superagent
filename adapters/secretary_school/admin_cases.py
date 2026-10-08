"""Finite U consumers of accepted S1; no new persistence or transaction API.

Host-only operations run INSIDE Core's existing single-writer transaction.
The host supplies actual owner/scope and generated request keys; these functions
are not model tools or exposed transports. I0 owns the still-missing integration.
Source refs resolve real current source_events and bind explicit admin facts to
the exact Case. Source is provenance, never authority. Context plus typed links
use the same host binding; Task/Waiting remain legacy/shared only (D06).

No D10 context-upsert effect. No separate Context/link commits or claimed atomic
client calls. CommandAbort on any later refusal lets Store roll back all effects.
Context's conservative replay remains unchanged (no invented composite ledger).
"""
import json
from assisthub_core import cases, context, tasks, waiting, events, contracts as c, case_persistence as p

_BASE={'case_id','expected_case_version','expected_phase_version','observation_ref','request_key'}


def _abort(reason): raise c.CommandAbort(c.CommandRefusal(reason))


def _shape(args, required, optional=()):
    if not isinstance(args,dict) or not required<=set(args)<=required|set(optional):
        raise ValueError('admin_arguments_mismatch')
    c.validate_request_key(args['request_key'])
    for name in ('expected_case_version','expected_task_version','expected_waiting_version'):
        if name in args: c._positive_version(args[name])
    if 'expected_phase_version' in args and (type(args['expected_phase_version']) is not int or args['expected_phase_version']<0):
        raise ValueError('admin_phase_version_required')


def _case(conn,args,owner_ref,scope):
    p._transaction(conn)
    p.require_object_authority(conn,'case',args['case_id'],owner_ref=owner_ref,scope=scope)
    item=p.load_case(conn,args['case_id'],owner_ref=owner_ref,scope=scope)
    if item['version']!=args['expected_case_version']: _abort('version_conflict')
    if item['lifecycle']!='open': _abort('case_closed')
    return item


def _evidence(conn,args,phase):
    ref=args['observation_ref']
    if not isinstance(ref,dict) or set(ref)!={'source','idempotency_key','version','content_hash'}:
        raise ValueError('admin_observation_ref_required')
    # Use shared D10 structure validation, without fabricating business effects.
    c._positive_version(ref['version'])
    if ref['source'] not in c.SOURCES: raise ValueError('admin_source_invalid')
    c._nonblank(ref['idempotency_key'],'idempotency_key')
    row=conn.execute('SELECT * FROM source_events WHERE source=? AND idempotency_key=? ORDER BY version DESC LIMIT 1',
                     (ref['source'],ref['idempotency_key'])).fetchone()
    if row is None: _abort('admin_source_not_found')
    if row['version']!=ref['version'] or row['content_hash']!=ref['content_hash']:
        _abort('source_version_conflict')
    payload=json.loads(row['payload_json'])
    if c.content_hash(payload)!=ref['content_hash']: _abort('admin_source_hash_mismatch')
    if payload.get('coverage_gaps') or payload.get('unresolved'):
        _abort('admin_evidence_unresolved')
    fact=payload.get('admin_observation')
    if (not isinstance(fact,dict) or fact.get('case_id')!=args['case_id'] or fact.get('phase')!=phase):
        _abort('admin_evidence_mismatch')
    if fact.get('unresolved'): _abort('admin_evidence_unresolved')
    source_ref=ref['idempotency_key']+'@'+str(ref['version'])+'#'+ref['content_hash']
    return fact,source_ref


def _child(args,index,owner_ref,scope):
    return c.derived_child_request_key(args['request_key'],index,owner_ref=owner_ref,scope=scope)


def _link(conn,case_id,kind,object_id,relation_type,source_ref,now,owner_ref,scope):
    return cases.link_case_object(conn,dict(case_id=case_id,object_kind=kind,object_id=object_id,
        relation_type=relation_type,source_ref=source_ref),now,owner_ref=owner_ref,scope=scope)['relation']


def _phase(conn,args,phase,source_ref,now,owner_ref,scope,*,retain_current=False):
    if retain_current:
        current=read_admin_case(conn,args['case_id'],owner_ref=owner_ref,scope=scope)
        item=current['phase_context']
        if current['phase']==phase and item is not None:
            if item['version']!=args['expected_phase_version']: _abort('version_conflict')
            # Existing Context does not rewrite provenance for an equal summary.
            # Keep the actual phase row and its original evidence; attach the
            # NEW supplement evidence as a separate typed link, never claim a
            # phase update or invent a Context success/replay receipt.
            relation=_link(conn,args['case_id'],'context',item['context_id'],
                           'admin_phase',source_ref,now,owner_ref,scope)
            return item,relation
    phase_args=cases.admin_phase_context_args(args['case_id'],phase,source_ref=source_ref,
        expected_version=args['expected_phase_version'],request_key=_child(args,0,owner_ref,scope))
    receipt=context.upsert_context(conn,phase_args,now,owner_ref=owner_ref,scope=scope)
    if not receipt['applied'] and receipt['reason']!='unchanged': _abort(receipt['reason'])
    item=receipt.get('context')
    expected={'subject_key':phase_args['subject_key'],'domain':'admin_phase','summary':phase,
              'lifecycle':'active','source':'hermes','source_ref':source_ref,'owner_ref':owner_ref,'scope':scope}
    if not isinstance(item,dict) or any(item.get(k)!=v for k,v in expected.items()):
        _abort('phase_receipt_mismatch')
    # unchanged omits provenance from Context's equality comparison. Accept it
    # only when the ACTUAL row has the requested provenance and exact CAS.
    version=args['expected_phase_version']+(1 if receipt['applied'] else 0)
    if item['version']!=version: _abort('phase_receipt_mismatch')
    relation=_link(conn,args['case_id'],'context',item['context_id'],'admin_phase',source_ref,now,owner_ref,scope)
    return item,relation


def create_admin_case(conn,args,now,*,owner_ref,scope):
    _shape(args,{'kind','subject','request_key'})
    return cases.record_case(conn,dict(args,lifecycle='open',outcome=None),now,owner_ref=owner_ref,scope=scope)


def set_admin_phase(conn,args,now,*,owner_ref,scope):
    _shape(args,_BASE|{'phase'})
    if args['phase'] not in cases.ADMIN_PHASES or args['phase'] in ('needs_more','decided','closed'):
        raise ValueError('admin_decision_closure_require_explicit_operations')
    item=_case(conn,args,owner_ref,scope)
    _,source_ref=_evidence(conn,args,args['phase'])
    phase,relation=_phase(conn,args,args['phase'],source_ref,now,owner_ref,scope)
    return {'applied':True,'reason':None,'case':item,'phase_context':phase,'relations':[relation]}


def _linked_step(conn,args,kind,owner_ref,scope):
    name=kind+'_id';version='expected_'+kind+'_version'
    if (name in args)!=(version in args): raise ValueError('admin_step_CAS_pair_required')
    if name not in args: return None
    c._nonblank(args[name],name)
    p.require_object_authority(conn,kind,args[name],owner_ref=owner_ref,scope=scope)
    relations=cases.get_case_relations(conn,args['case_id'],owner_ref=owner_ref,scope=scope)
    if not any(r['object_kind']==kind and r['object_id']==args[name] and
               r['relation_type']=='admin_supplement' for r in relations):
        _abort('case_step_not_linked')
    item={'task':tasks._row,'waiting':waiting._row}[kind](conn,args[name])
    if item['version']!=args[version]: _abort('version_conflict')
    if kind=='task' and item['status']!='open': _abort('task_not_open')
    if kind=='waiting' and item['status'] in waiting.CLOSED_STATUSES: _abort('waiting_closed')
    return item


def request_admin_supplement(conn,args,now,*,owner_ref,scope):
    _shape(args,_BASE,{'task_id','expected_task_version','waiting_id','expected_waiting_version'})
    item=_case(conn,args,owner_ref,scope)
    if (owner_ref,scope)!=('legacy','shared'): _abort('authority_unavailable')
    fact,source_ref=_evidence(conn,args,'needs_more')
    title=c._nonblank(fact.get('supplement_title'),'supplement_title',500)
    counterparty=c._nonblank(fact.get('counterparty'),'counterparty',500)
    # Resolve step identity under current Case authority, not sender/contact.
    task=_linked_step(conn,args,'task',owner_ref,scope)
    old_waiting=_linked_step(conn,args,'waiting',owner_ref,scope)
    phase,phase_link=_phase(conn,args,'needs_more',source_ref,now,owner_ref,scope,retain_current=True)
    notes='Evidence: '+source_ref
    if task is None:
        receipt=tasks.record_task(conn,dict(title=title,notes=notes,origin='hermes',
            request_key=_child(args,1,owner_ref,scope)),now)
        if not receipt['applied']:
            # A conservative composite retry cannot claim exact replay. No new
            # persistence is introduced to upgrade Task's older replay policy.
            _abort(receipt['reason'])
    else:
        receipt=tasks.update_task(conn,dict(task_id=task['task_id'],expected_version=task['version'],
            title=title,notes=notes),now)
        if not receipt['applied']: _abort(receipt['reason'])
    task=receipt['task']
    task_link=_link(conn,item['case_id'],'task',task['task_id'],'admin_supplement',source_ref,now,owner_ref,scope)
    if old_waiting is None:
        receipt=waiting.record_waiting(conn,dict(subject=item['subject'],counterparty=counterparty,
            notes=notes,origin='hermes',request_key=_child(args,2,owner_ref,scope)),now)
        if not receipt['applied']: _abort(receipt['reason'])
        old_waiting=receipt['waiting']
    elif old_waiting['counterparty']!=counterparty:
        _abort('admin_counterparty_mismatch')
    receipt=waiting.update_waiting(conn,dict(waiting_id=old_waiting['waiting_id'],
        expected_version=old_waiting['version'],status='needs_more'),now)
    if not receipt['applied'] and receipt['reason']!='already_in_that_status': _abort(receipt['reason'])
    wait=receipt['waiting']
    if wait['status']!='needs_more': _abort('admin_waiting_receipt_mismatch')
    wait_link=_link(conn,item['case_id'],'waiting',wait['waiting_id'],'admin_supplement',source_ref,now,owner_ref,scope)
    return {'applied':True,'reason':None,'case':item,'phase_context':phase,'task':task,'waiting':wait,
            'relations':[phase_link,task_link,wait_link]}


def decide_admin_case(conn,args,now,*,owner_ref,scope):
    _shape(args,_BASE|{'outcome'})
    if args['outcome'] not in ('granted','rejected'): raise ValueError('explicit_admin_outcome_required')
    _case(conn,args,owner_ref,scope)
    fact,source_ref=_evidence(conn,args,'decided')
    if fact.get('outcome')!=args['outcome']: _abort('admin_evidence_mismatch')
    receipt=cases.update_case(conn,dict(case_id=args['case_id'],expected_version=args['expected_case_version'],
        request_key=_child(args,3,owner_ref,scope),outcome=args['outcome']),now,owner_ref=owner_ref,scope=scope)
    phase,relation=_phase(conn,args,'decided',source_ref,now,owner_ref,scope,retain_current=True)
    return {'applied':True,'reason':None,'case':receipt['case'],'phase_context':phase,'relations':[relation]}


def close_admin_case(conn,args,now,*,owner_ref,scope):
    _shape(args,_BASE)
    item=_case(conn,args,owner_ref,scope)
    current=read_admin_case(conn,args['case_id'],owner_ref=owner_ref,scope=scope)
    if item['outcome'] not in ('granted','rejected') or current['phase']!='decided':
        _abort('admin_decision_required')
    _,source_ref=_evidence(conn,args,'closed')
    receipt=cases.update_case(conn,dict(case_id=args['case_id'],expected_version=args['expected_case_version'],
        request_key=_child(args,4,owner_ref,scope),lifecycle='closed'),now,owner_ref=owner_ref,scope=scope)
    phase,relation=_phase(conn,args,'closed',source_ref,now,owner_ref,scope)
    return {'applied':True,'reason':None,'case':receipt['case'],'phase_context':phase,'relations':[relation]}


def read_admin_case(conn,case_id,*,owner_ref,scope):
    """Read actual Case/current Context, never cached phases or linked authority.

    Current phase must match linked context_id/domain/subject, finite enum,
    lifecycle active, actual binding and a matching provenance link. Historical
    or withdrawn rows never become an active phase. Relations are provenance;
    target reads refresh current authority independently.
    """
    p.require_object_authority(conn,'case',case_id,owner_ref=owner_ref,scope=scope)
    item=p.load_case(conn,case_id,owner_ref=owner_ref,scope=scope)
    relations=cases.get_case_relations(conn,case_id,owner_ref=owner_ref,scope=scope)
    contexts=context.get_context(conn,owner_ref=owner_ref,scope=scope)
    candidates=[];gaps=[];steps=[]
    for ctx in contexts:
        if (ctx['subject_key']=='case:'+case_id+':admin_phase' and ctx['domain']=='admin_phase' and
            ctx['lifecycle']=='active' and ctx['summary'] in cases.ADMIN_PHASES and ctx['source_ref'] and
            any(r['object_kind']=='context' and r['object_id']==ctx['context_id'] and
                r['relation_type']=='admin_phase' and r['source_ref']==ctx['source_ref'] for r in relations)):
            candidates.append(ctx)
    phase=candidates[0] if len(candidates)==1 else None
    if phase is None: gaps.append('admin_phase_unavailable')
    seen=set()
    for relation in relations:
        kind=relation['object_kind'];target=relation['object_id']
        if kind=='context': continue
        if (kind,target) in seen: continue
        seen.add((kind,target))
        try:
            p.require_object_authority(conn,kind,target,owner_ref=owner_ref,scope=scope)
        except c.CommandAbort:
            gaps.append('admin_'+kind+'_authority_unavailable');continue
        if kind in ('task','waiting','event'):
            value={'task':tasks._row,'waiting':waiting._row,'event':events._row}[kind](conn,target)
            steps.append({'object_kind':kind,'item':value})
    return {'case':item,'phase':phase['summary'] if phase else None,'phase_context':phase,
            'relations':relations,'steps':steps,'gaps':gaps}


class AdminCaseConsumer:
    """Actual callable consumer of an I0-configured host port, not a transport.

    The port must authenticate host owner/scope and generate the request_key
    outside model args, executing each finite operation in ONE Store transaction.
    Absence of this port is explicit unconfigured, never simulated success.
    """
    OPERATIONS=frozenset({'create_admin_case','set_admin_phase','request_admin_supplement',
                          'decide_admin_case','close_admin_case'})

    def __init__(self,host_port=None): self.port=host_port

    def call(self,operation,args):
        if operation not in self.OPERATIONS or not isinstance(args,dict): raise ValueError('admin_operation_invalid')
        c._json_structure(args,reject_authority=True)
        if self.port is None: return {'applied':False,'reason':'student_admin_unconfigured'}
        return self.port.command(operation,args)

    def read(self,case_id):
        c._nonblank(case_id,'case_id')
        if self.port is None: return {'status':'unavailable','reason':'student_admin_unconfigured'}
        return self.port.read_admin_case(case_id)

    def create_from_turn(self,kind,subject,credential):
        """Existing signed host entry only. Core derives its durable key.

        No source/phase is synthesized; the old conn evaluators above remain
        until I0's frozen Core extraction is available for a coordinated switch.
        """
        c._nonblank(kind,'kind',500); c._nonblank(subject,'subject',500)
        if self.port is None: return {'applied':False,'reason':'student_admin_unconfigured'}
        return self.port.command('create_admin_case',{'kind':kind,'subject':subject,'credential':credential})
