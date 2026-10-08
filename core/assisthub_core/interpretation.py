"""Finite semantic state application over I0's existing outer writer transaction.

No public registration, network/model calls, nested transactions or new storage.
Source events have no owner/scope columns: actual source authority is presently
legacy/shared ONLY. References, text labels and receipt IDs never mint a grant.
"""
import hashlib
from copy import deepcopy
from datetime import datetime

from . import contracts as c, case_persistence as p, cases, tasks, waiting, events

_TARGETS = {'complete_task': ('task','task_id'), 'reschedule_task': ('task','task_id'),
            'update_waiting': ('waiting','waiting_id'), 'update_case': ('case','case_id')}
_TABLES = {'task':('tasks','task_id'), 'waiting':('waiting','waiting_id'),
           'event':('events','event_id'), 'case':('cases','case_id'), 'context':('context_items','context_id')}
_SCHEMAS = {
    'record_task': ({'title'}, {'title','due','notes','origin'}),
    'complete_task': ({'task_id'}, {'task_id','evidence','expected_version'}),
    'reschedule_task': ({'task_id','due'}, {'task_id','due','expected_version'}),
    'record_waiting': ({'subject'}, {'subject','counterparty','channel','since','expect_by','notes','origin'}),
    'update_waiting': ({'waiting_id','status'}, {'waiting_id','status','note','expected_version'}),
    'record_event': ({'title','starts_at','ends_at'}, {'title','starts_at','ends_at','kind','source','notes'}),
    'update_case': ({'case_id'}, {'case_id','expected_version',*c.CASE_FIELDS}),
    'link_case': ({'case_id','object_kind','object_id','relation_type','source_ref'},
                  {'case_id','object_kind','object_id','relation_type','source_ref'}),
}


def _abort(reason, **details):
    raise c.CommandAbort(c.CommandRefusal(reason, details))


def validate_effect_args(effect):
    """Pure deterministic business validation, shared by the mail producer.

    Returns a copy without host keys. All effects are validated before writes.
    Existing-target CAS lives in expected_versions; optional effect CAS must
    agree with that original vector. The evaluator injects current sequential CAS.
    """
    c.validate_interpretation_effect(effect)
    name, args = effect['type'], deepcopy(effect['args'])
    required, allowed = _SCHEMAS[name]
    c._require(required <= set(args) <= allowed, name+' business fields mismatch')
    for field in ('title','subject','task_id','waiting_id','case_id'):
        if field in args: c._nonblank(args[field],field,500)
    for field in ('notes','note','evidence','counterparty','channel','origin','source'):
        if field in args and args[field] is not None:
            c._require(isinstance(args[field],str) and len(args[field])<=2000,field+' must be bounded text')
    if 'expected_version' in args: c._positive_version(args['expected_version'])
    for field in ('due','expect_by'):
        if field in args:
            c._require(args[field] is None or isinstance(args[field],str),field+' must be text or null')
            tasks.parse_due(args[field])
    if 'since' in args and args['since'] is not None:
        c._require(c._is_aware_iso(args['since']),'since needs an aware ISO datetime')
    if name=='update_waiting': c._require(args['status'] in waiting.STATUSES,'unsupported waiting status')
    if name=='record_event':
        c._require(c._is_aware_iso(args['starts_at']) and c._is_aware_iso(args['ends_at']), 'event times must be aware')
        start=datetime.fromisoformat(args['starts_at'].replace('Z','+00:00'))
        end=datetime.fromisoformat(args['ends_at'].replace('Z','+00:00'))
        c._require(end>start,'event end must follow start')
        c._require(args.get('kind','FIXED') in events.COMMITMENT_KINDS,'unsupported event kind')
    if name=='update_case':
        c._require(bool(set(args)&set(c.CASE_FIELDS)),'Case patch needs fields')
        for field in c.CASE_FIELDS:
            if field in args: args[field]=c._case_field(field,args[field])
    if name=='link_case': args=c.validate_case_relation(args)
    return args


def resolve_observation(conn, ref, *, owner_ref, scope):
    """Resolve exact actual stored source/key/version/hash and current fenced row.

    No invented TTL or arrival-based cross-source priority. Confirmation view,
    not MAX(version), selects current content on the existing v19 schema.
    """
    c.validate_host_binding(owner_ref,scope)
    if (owner_ref,scope)!=('legacy','shared'): _abort('authority_unavailable')
    row=conn.execute('SELECT * FROM source_events WHERE source=? AND idempotency_key=? AND version=? AND content_hash=?',
        (ref['source'],ref['idempotency_key'],ref['version'],ref['content_hash'])).fetchone()
    if row is None: _abort('observation_not_found')
    if row['idempotency_key']!=c.idempotency_key(row['source'],row['source_event_id']): _abort('observation_not_found')
    latest=conn.execute('SELECT id FROM source_event_latest WHERE idempotency_key=? AND source=?',
                        (ref['idempotency_key'],ref['source'])).fetchone()
    if latest is None or latest['id']!=row['id']: _abort('stale_observation')
    return dict(row)


def _version(conn, kind, object_id):
    table,key=_TABLES[kind]
    row=conn.execute('SELECT version FROM '+table+' WHERE '+key+'=?',(object_id,)).fetchone()
    if row is None: _abort('not_found')
    return row[0]


def _required_targets(effect, args):
    if effect in _TARGETS:
        kind,field=_TARGETS[effect]
        return [(kind,args[field])]
    if effect=='link_case':
        return [('case',args['case_id']), (args['object_kind'],args['object_id'])]
    return []


def apply_interpretation(conn, args, now, *, owner_ref, scope):
    """D10 exact five-field proposal -> atomic receipt with ordered child receipts.

    Successful replay returns the saved original BEFORE mutable source/CAS checks.
    All structure/hash/business/authority/source/version preconditions run before
    the first effect. Any later non-applied child receipt typed-aborts everything,
    including child task/waiting/Case events and the parent success receipt.
    """
    p._transaction(conn)
    proposal=c.validate_interpretation_proposal(args)
    replay=p.replay_interpretation_receipt(conn,proposal,owner_ref=owner_ref,scope=scope)
    if replay is not None: return replay
    p._stamp(now)
    prepared=[validate_effect_args(effect) for effect in proposal['effects']]
    p.require_interpretation_authority(conn,proposal,owner_ref=owner_ref,scope=scope)
    for ref in proposal['observation_refs']: resolve_observation(conn,ref,owner_ref=owner_ref,scope=scope)
    versions={(v['object_kind'],v['object_id']):v['version'] for v in proposal['expected_versions']}
    for pair,expected in versions.items():
        actual=_version(conn,*pair)
        if actual!=expected: _abort('version_conflict',object_kind=pair[0],object_id=pair[1],expected_version=expected,actual_version=actual)
    for effect,business in zip(proposal['effects'],prepared):
        for pair in _required_targets(effect['type'],business):
            if pair not in versions: _abort('missing_expected_version',object_kind=pair[0],object_id=pair[1])
        if effect['type'] in _TARGETS and 'expected_version' in business:
            pair=_required_targets(effect['type'],business)[0]
            c._require(business['expected_version']==versions[pair],'effect CAS disagrees with original vector')
        if effect['type']=='link_case' and business['object_kind']=='context':
            life=conn.execute('SELECT lifecycle FROM context_items WHERE context_id=?',(business['object_id'],)).fetchone()[0]
            if life in ('historical','withdrawn'): _abort('authority_unavailable')
    results=[]
    for index,(effect,business) in enumerate(zip(proposal['effects'],prepared)):
        name=effect['type']
        key=c.derived_child_request_key(proposal['request_key'],index,owner_ref=owner_ref,scope=scope)
        if name in _TARGETS:
            business['expected_version']=_version(conn,*_required_targets(name,business)[0])
        if name=='update_case':
            result=cases.update_case(conn,{**business,'request_key':key},now,owner_ref=owner_ref,scope=scope)
        elif name=='link_case':
            result=cases.link_case_object(conn,business,now,owner_ref=owner_ref,scope=scope)
        else:
            command={'record_task':tasks.record_task,'complete_task':tasks.complete_task,'reschedule_task':tasks.reschedule_task,
                     'record_waiting':waiting.record_waiting,'update_waiting':waiting.update_waiting,'record_event':events.record_event}[name]
            result=command(conn,{**business,'request_key':key},now)
        if result.get('applied') is not True: _abort(result.get('reason') or 'effect_refused',effect_index=index)
        results.append({'index':index,'type':name,'receipt':result})
    receipt={'applied':True,'reason':None,'request_key':proposal['request_key'],'proposal_hash':proposal['proposal_hash'],'effects':results}
    p.save_interpretation_receipt(conn,proposal,receipt,now,owner_ref=owner_ref,scope=scope)
    return receipt


def mail_interpretation_basis(conn, receipt_id, *, owner_ref, scope):
    """Host-bound read seam requested from I0; resolves a real Gmail ingest receipt.

    Returns actual source identity and actual candidate rows/versions in one caller
    read snapshot. No model-supplied source version or task-ID provenance inference.
    Source events currently have legacy/shared authority only. A bound of 128
    candidates is explicit; partial candidate sets must remain review-only.
    """
    c.validate_host_binding(owner_ref,scope)
    c._nonblank(receipt_id,'receipt_id')
    if (owner_ref,scope)!=('legacy','shared'): _abort('authority_unavailable')
    row=conn.execute('SELECT e.* FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=? AND e.source=?',
                     (receipt_id,'gmail')).fetchone()
    if row is None: _abort('observation_not_found')
    ref={k:row[k] for k in ('source','idempotency_key','version','content_hash')}
    resolve_observation(conn,ref,owner_ref=owner_ref,scope=scope)
    candidates=[]
    for kind,fields,table,key in (('task',tasks.TASK_FIELDS,'tasks','task_id'),('waiting',waiting.FIELDS,'waiting','waiting_id'),
                                 ('event',events.EVENT_FIELDS,'events','event_id'),('case',p.CASE_ROW_FIELDS,'cases','case_id')):
        where=' WHERE owner_ref=? AND scope=?' if kind=='case' else ''
        params=(owner_ref,scope) if kind=='case' else ()
        for item_row in conn.execute('SELECT '+','.join(fields)+' FROM '+table+where+' ORDER BY '+key+' LIMIT 129',params):
            item=dict(zip(fields,item_row))
            candidates.append({'object_kind':kind,'object_id':item[key],'version':item['version'],'item':item})
            if len(candidates)>128: break
        if len(candidates)>128: break
    identity={'binding':[owner_ref,scope],'observation_ref':ref}
    key='semantic-mail:'+hashlib.sha256(c.canonical_json(identity).encode()).hexdigest()
    return {'observation_ref':ref,'request_key':key,'subject_candidates':candidates[:128],
            'coverage':{'complete':len(candidates)<=128,'gaps':[] if len(candidates)<=128 else ['candidate_limit']}}


COMMANDS={'apply_interpretation':apply_interpretation}


def _receipt_observation(conn, receipt_id):
    c._nonblank(receipt_id,'receipt_id')
    row=conn.execute('SELECT e.* FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=? AND e.source=?',
                     (receipt_id,'gmail')).fetchone()
    if row is None: _abort('observation_not_found')
    return dict(row)


def apply_mail_interpretation(conn, args, now, *, owner_ref, scope):
    """Finite trusted producer bridge; caller cannot choose authority/source/key.

    Only receipt_id, expected_versions and the finite effects are accepted. The
    actual immutable Gmail receipt supplies source identity; Core derives parent
    identity/hash and invokes apply_interpretation in the SAME outer transaction.
    No public tool or generic command-list executor. I0 must wire the host route.
    """
    p._transaction(conn)
    c.validate_host_binding(owner_ref,scope)
    c._require(isinstance(args,dict) and set(args)=={'receipt_id','expected_versions','effects'},'invalid_mail_apply_arguments')
    row=_receipt_observation(conn,args['receipt_id'])
    c._require(row['kind']=='email_semantic','semantic_mail_observation_required')
    ref={k:row[k] for k in ('source','idempotency_key','version','content_hash')}
    identity={'binding':[owner_ref,scope],'observation_ref':ref}
    key='semantic-mail:'+hashlib.sha256(c.canonical_json(identity).encode()).hexdigest()
    proposal={'request_key':key,'proposal_hash':'0'*64,'observation_refs':[ref],
              'expected_versions':args['expected_versions'],'effects':args['effects']}
    proposal['proposal_hash']=c.interpretation_proposal_hash(proposal)
    return apply_interpretation(conn,proposal,now,owner_ref=owner_ref,scope=scope)


def validate_mail_bindings(bindings):
    """Server-only selectors/grants, never environment/user/model payload claims."""
    c._require(bindings is None or isinstance(bindings,dict),'invalid_mail_bindings')
    result={}
    for selector,grant in (bindings or {}).items():
        c._nonblank(selector,'mail producer selector')
        c._require(isinstance(grant,dict) and set(grant)=={'owner_ref','scope','account_ref','read','write'},'invalid_mail_grant')
        c.validate_host_binding(grant['owner_ref'],grant['scope'])
        c._nonblank(grant['account_ref'],'mailbox account_ref')
        c._require(type(grant['read']) is bool and type(grant['write']) is bool,'invalid_mail_permission')
        result[selector]={**grant,'account_ref':grant['account_ref'].strip().lower()}
    return result


class MailInterpretationService:
    """Only basis/apply, on the separate privileged producer socket.

    Host selector fixes actual owner/scope/mailbox/read-write grants. Any regular
    socket caller is refused; no operation has caller-owned keys/binding/clock.
    I0 owns registration in service_host/server/protocol/Store, currently absent.
    """
    def __init__(self, store, bindings=None, clock=None):
        from datetime import timezone
        self.store=store
        self.bindings=validate_mail_bindings(bindings)
        self.clock=clock or (lambda:datetime.now(timezone.utc))

    def call(self, operation, args, selector, *, privileged=False):
        from .service_host import ServiceRejected,ServiceUnavailable
        from .store import open_reader
        if not privileged: raise ServiceRejected('host_channel_required')
        if operation not in ('basis','apply'): raise c.ContractError('unknown_state_interpretation_operation')
        if not isinstance(selector,str) or selector not in self.bindings:
            raise ServiceUnavailable('mail_producer_selector_unconfigured')
        grant=self.bindings[selector]
        if not grant['read' if operation=='basis' else 'write']: raise ServiceRejected('mail_producer_grant_denied')
        fields={'receipt_id'} if operation=='basis' else {'receipt_id','expected_versions','effects'}
        c._require(isinstance(args,dict) and set(args)==fields,'invalid_mail_producer_arguments')
        binding={k:grant[k] for k in ('owner_ref','scope')}
        reader=open_reader(self.store.db_path)
        try:
            reader.execute('BEGIN')
            row=_receipt_observation(reader,args['receipt_id'])
            prefix='account:'+hashlib.sha256(grant['account_ref'].encode()).hexdigest()+':semantic:'
            if row['kind']!='email_semantic' or not row['source_event_id'].startswith(prefix):
                raise ServiceRejected('mailbox_authority_unavailable')
            if operation=='basis':
                return mail_interpretation_basis(reader,args['receipt_id'],**binding)
        except c.CommandAbort as exc:
            raise ServiceRejected(exc.refusal.reason) from exc
        finally:
            reader.close()
        return self.store.command('apply_mail_interpretation',args,self.clock(),**binding)


# Internal writer routing only, never contracts.NAMED_TOOLS/MCP.
COMMANDS['apply_mail_interpretation']=apply_mail_interpretation


def load_mail_bindings(path):
    """Bounded owner/root-owned 0600 host config; absent config grants nothing.

    Construction API only. This function never creates or changes a grant file,
    permissions, credentials or the running server. I0 owns startup integration.
    """
    import json
    import os
    import stat
    if path is None: return {}
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        c._require(stat.S_ISREG(info.st_mode) and info.st_uid in (0,os.getuid()) and not (info.st_mode&0o077),
                   'mail_bindings_file_must_be_private_host_owned')
        data=os.read(fd,65537)
        c._require(len(data)<=65536,'mail_bindings_file_too_large')
        try: value=json.loads(data)
        except (ValueError,UnicodeError) as exc: raise c.ContractError('invalid_mail_bindings_json') from exc
        return validate_mail_bindings(value)
    finally:
        os.close(fd)
