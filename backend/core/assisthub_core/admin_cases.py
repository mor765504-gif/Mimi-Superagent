"""Core-owned finite admin evaluators extracted from accepted U2.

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
import sqlite3
from . import cases, context, tasks, waiting, events, contracts as c, case_persistence as p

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
    row=conn.execute('SELECT e.* FROM source_event_latest e WHERE source=? AND idempotency_key=?',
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
            # This composite deliberately retains the phase's original evidence.
            # Keep the actual phase row; attach the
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
    # Both applied and unchanged receipts must match exact CAS and the actual
    # persisted identity/evidence before a typed link can acknowledge the phase.
    version=args['expected_phase_version']+(1 if receipt['applied'] else 0)
    if item['version']!=version: _abort('phase_receipt_mismatch')
    current=context._by_subject(conn,phase_args['subject_key'],owner_ref,scope)
    if current!=item: _abort('phase_receipt_mismatch')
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


def read_admin_case(conn,case_id,*,owner_ref,scope,authority=None,host_map=None):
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
            p.require_object_authority(conn,kind,target,owner_ref=owner_ref,scope=scope,
                                       authority=authority,host_map=host_map)
        except c.CommandAbort:
            gaps.append('admin_'+kind+'_authority_unavailable');continue
        if kind in ('task','waiting','event'):
            value={'task':tasks._row,'waiting':waiting._row,'event':events._row}[kind](conn,target)
            steps.append({'object_kind':kind,'item':value})
    return {'case':item,'phase':phase['summary'] if phase else None,'phase_context':phase,
            'relations':relations,'steps':steps,'gaps':gaps}

# Finite privileged wire bridge. Existing trusted-service IPC supplies producer
# admission; source labels/hashes/coverage are identity checks, never a grant.
import hashlib
import os
import re
from .interpretation import validate_student_pack, resolve_observation

OPERATIONS = frozenset({'read_admin_case','create_admin_case','set_admin_phase',
    'request_admin_supplement','decide_admin_case','close_admin_case'})
_WIRE_BASE = {'case_id','expected_case_version','expected_phase_version','receipt_id'}
_COVERAGE = {'complete','thread_complete','attachments_complete','scope_resolved'}


def validate_student_config(value):
    """Validate the single optional runtime section before allocating a Store."""
    if value is None:
        return None
    config = validate_student_pack(value)
    path = config['checkpoint_dir']
    c._require(os.path.isabs(path) and os.path.realpath(path) == path,
               'student_checkpoint_canonical_path_required')
    return config


def _grant(student_pack, selector, operation):
    config = validate_student_config(student_pack)
    grant = config['admin_grants'].get(selector) if config is not None and isinstance(selector,str) else None
    if grant is None: _abort('student_admin_unconfigured')
    if operation not in grant['operations']: _abort('student_admin_grant_denied')
    return grant


def _wire_shape(operation, args):
    c._require(operation in OPERATIONS,'unknown_student_admin_operation')
    shapes = {'read_admin_case':({'case_id'},set()),
        'create_admin_case':({'kind','subject','credential'},set()),
        'set_admin_phase':(_WIRE_BASE|{'phase'},set()),
        'request_admin_supplement':(_WIRE_BASE,{'task_id','expected_task_version','waiting_id','expected_waiting_version'}),
        'decide_admin_case':(_WIRE_BASE|{'outcome'},set()), 'close_admin_case':(_WIRE_BASE,set())}
    required, optional = shapes[operation]
    c._require(isinstance(args,dict) and required <= set(args) <= required|optional,'admin_arguments_mismatch')
    for field in ('case_id','receipt_id','kind','subject'):
        if field in args: c._nonblank(args[field],field,500)
    for field in ('expected_case_version','expected_task_version','expected_waiting_version'):
        if field in args: c._positive_version(args[field])
    if 'expected_phase_version' in args:
        c._require(type(args['expected_phase_version']) is int and args['expected_phase_version'] >= 0,
                   'admin_phase_version_required')
    for kind in ('task','waiting'):
        c._require((kind+'_id' in args)==('expected_'+kind+'_version' in args),'admin_step_CAS_pair_required')
        if kind+'_id' in args: c._nonblank(args[kind+'_id'],kind+'_id')
    if operation=='set_admin_phase':
        c._require(args['phase'] in ('preparing','submitted','acknowledged','processing'),'admin_phase_invalid')
    if operation=='decide_admin_case':
        c._require(args['outcome'] in ('granted','rejected'),'explicit_admin_outcome_required')


def _verified_event_shape(event):
    c._require(isinstance(event,dict),'verified_student_event_required')
    for field in ('sender','chat','profile','event_id'):
        c._nonblank(event.get(field),field,256)
    c._require(event['profile']=='secretary-school','verified_student_profile_required')


def _verified_principal(event, grant):
    _verified_event_shape(event)
    # Explicit legacy/shared is the accepted compatibility authority. Other
    # bindings must match the actual signed owner, never a wire owner or selector.
    if (grant['owner_ref'],grant['scope'])!=('legacy','shared') and event['sender']!=grant['owner_ref']:
        _abort('authority_unavailable')


def _key(identity):
    return 'student-admin:'+hashlib.sha256(c.canonical_json(identity).encode()).hexdigest()


def _source(conn, args, operation, grant):
    if (grant['owner_ref'],grant['scope'])!=('legacy','shared'): _abort('authority_unavailable')
    row = conn.execute('SELECT e.* FROM receipts r JOIN source_events e ON e.id=r.event_id '
                       'WHERE r.receipt_id=? AND r.status IN (\'accepted\',\'duplicate\',\'conflict\')',
                       (args['receipt_id'],)).fetchone()
    if row is None: _abort('admin_source_not_found')
    prefix = 'account:'+hashlib.sha256(grant['mail_account_ref'].encode()).hexdigest()+':semantic:'
    if (row['source']!='gmail' or row['kind']!='email_semantic' or not row['source_event_id'].startswith(prefix)
            or not row['source_event_id'][len(prefix):]):
        _abort('admin_source_authority_unavailable')
    ref = {k:row[k] for k in ('source','idempotency_key','version','content_hash')}
    resolve_observation(conn,ref,owner_ref=grant['owner_ref'],scope=grant['scope'])
    payload = json.loads(row['payload_json'])
    if c.content_hash(payload)!=ref['content_hash']: _abort('admin_source_hash_mismatch')
    coverage = payload.get('coverage')
    if (not isinstance(coverage,dict) or set(coverage)!=_COVERAGE or
            not all(v is True for v in coverage.values()) or payload.get('coverage_gaps') or payload.get('unresolved') or
            not all(isinstance(payload.get(k),str) and re.fullmatch(r'sha256:[0-9a-f]{64}',payload[k])
                    for k in ('body_hash','thread_hash'))):
        _abort('admin_evidence_unresolved')
    phase = {'request_admin_supplement':'needs_more','decide_admin_case':'decided','close_admin_case':'closed'}.get(operation,args.get('phase'))
    fact = payload.get('admin_observation')
    fields = {'case_id','phase'} | ({'supplement_title','counterparty'} if phase=='needs_more' else {'outcome'} if phase=='decided' else set())
    if not isinstance(fact,dict) or set(fact)!=fields or fact.get('case_id')!=args['case_id'] or fact.get('phase')!=phase:
        _abort('admin_evidence_mismatch')
    if phase=='decided' and fact['outcome']!=args['outcome']: _abort('admin_evidence_mismatch')
    if phase=='needs_more':
        for field in ('supplement_title','counterparty'): c._nonblank(fact[field],field,500)
    return ref


def execute_admin_operation(conn, operation, args, now, *, admin_selector, student_pack, verified_event=None):
    """Exactly one finite operation inside Store's existing writer lock/txn."""
    p._transaction(conn)
    _wire_shape(operation,args)
    grant = _grant(student_pack,admin_selector,operation)
    binding = {k:grant[k] for k in ('owner_ref','scope')}
    if operation=='create_admin_case':
        _verified_principal(verified_event,grant)
        identity = dict(binding=[grant['owner_ref'],grant['scope']],operation=operation,
            principal=[verified_event[k] for k in ('sender','chat','profile')],event_id=verified_event['event_id'],
            intent={k:args[k] for k in ('kind','subject')})
        key = _key(identity)
        prior = conn.execute('SELECT case_id FROM case_events WHERE owner_ref=? AND scope=? AND request_key=?',
            (grant['owner_ref'],grant['scope'],key)).fetchone()
        if prior is not None:
            p.require_object_authority(conn,'case',prior['case_id'],**binding)
        return create_admin_case(conn,{**identity['intent'],'request_key':key},now,**binding)
    # Current authority before all replay or source resolution. Relations never
    # convey permission, and phase CAS is pinned to the actual current read.
    view = read_admin_case(conn,args['case_id'],**binding)
    if operation=='read_admin_case': return view
    if view['case']['version']!=args['expected_case_version']: _abort('version_conflict')
    phase_version = view['phase_context']['version'] if view['phase_context'] else 0
    if phase_version!=args['expected_phase_version']: _abort('version_conflict')
    ref = _source(conn,args,operation,grant)
    key = _key(dict(binding=[grant['owner_ref'],grant['scope']],operation=operation,
                    case_id=view['case']['case_id'],observation_ref=ref))
    business = {k:v for k,v in args.items() if k!='receipt_id'}
    business.update(observation_ref=ref,request_key=key)
    evaluator = {'set_admin_phase':set_admin_phase,'request_admin_supplement':request_admin_supplement,
                 'decide_admin_case':decide_admin_case,'close_admin_case':close_admin_case}[operation]
    return evaluator(conn,business,now,**binding)


class StudentAdminService:
    def __init__(self, store, student_pack=None, verifier=None, clock=None, *, memory_guard=None):
        from datetime import datetime, timezone
        self.store, self.student_pack = store, validate_student_config(student_pack)
        self.memory_guard = memory_guard
        self.verifier = verifier
        self.clock = clock or (lambda:datetime.now(timezone.utc))

    def call(self, operation, args, selector):
        from .service_host import ServiceRejected, ServiceUnavailable
        _wire_shape(operation,args)
        try: grant = _grant(self.student_pack,selector,operation)
        except c.CommandAbort as exc:
            error = ServiceUnavailable if exc.refusal.reason=='student_admin_unconfigured' else ServiceRejected
            raise error(exc.refusal.reason) from exc
        event = None
        if operation=='create_admin_case':
            method = getattr(self.verifier,'verify_create_intent',None)
            if not callable(method): raise ServiceRejected('student_create_verifier_unconfigured')
            try:
                event = method(args['credential'],admin_selector=selector,kind=args['kind'],subject=args['subject'])
            except (ValueError,TypeError,KeyError,PermissionError) as exc:
                raise ServiceRejected('invalid_school_credential') from exc
            # Validate the returned event before any guard/control or data I/O.
            # Binding authority is still checked inside the guarded transaction.
            _verified_event_shape(event)
        guard = self.memory_guard
        if guard is None:
            raise ServiceUnavailable('memory_current_authority_unavailable')
        binding = {k:grant[k] for k in ('owner_ref','scope')}
        receipt = None
        try:
            with guard.scope_fence(store=self.store, **binding) as decision:
                if operation != 'read_admin_case' and guard.authority.store is not self.store:
                    raise ServiceUnavailable('memory_current_authority_unavailable')
                guard.assert_current(decision)
                # Preserve Store's single transaction, including all composite effects.
                receipt = self.store.student_admin(operation,args,self.clock(),admin_selector=selector,
                                                  student_pack=self.student_pack,verified_event=event)
                with guard.scope_fence(store=self.store, **binding) as current:
                    if (current.store_epoch, current.authority_epoch) != (decision.store_epoch, decision.authority_epoch):
                        raise ServiceUnavailable('memory_recovery_fence_changed')
                    item = receipt.get('phase_context')
                    if item:
                        guard.verify_records(current, [item])
                    guard.assert_current(current)
                return receipt
        except Exception as exc:
            if operation != 'read_admin_case' and receipt is not None:
                # Already committed; suppress unproved Context without falsifying effects.
                return dict(receipt, phase_context=None, phase=None, revision=None)
            if isinstance(exc, (c.ContractError, ServiceUnavailable, ServiceRejected)):
                raise
            if isinstance(exc, (ValueError, TypeError, LookupError, OSError, sqlite3.Error)):
                raise ServiceRejected(str(exc)) from exc
            raise
