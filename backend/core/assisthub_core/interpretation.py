"""Finite semantic state application over I0's existing outer writer transaction.

No public registration, network/model calls, nested transactions or new storage.
Source events have no owner/scope columns: actual source authority is presently
legacy/shared ONLY. References, text labels and receipt IDs never mint a grant.
"""
import hashlib
import json
import re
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


def _mail_binding(row):
    """Identity from the persisted adapter envelope, never effect/model text."""
    if row['source']!='gmail' or row['kind']!='email_semantic': return None
    match=re.fullmatch(r'account:([0-9a-f]{64}):semantic:.+',row['source_event_id'])
    payload=json.loads(row['payload_json']);thread=payload.get('thread_id')
    if (match is None or not isinstance(thread,str) or not thread.strip() or
        row['idempotency_key']!=c.idempotency_key(row['source'],row['source_event_id']) or
        row['content_hash']!=c.content_hash(payload)): return None
    return match[1],thread


def _mail_provenance_binding(conn, ref):
    """An ingested exact origin AND its current confirmation must agree.

    An old source snapshot alone cannot authorize the current target. Content
    revisions may retain identity, but thread changes/removal revoke the proof.
    """
    old=conn.execute('''SELECT e.* FROM source_events e JOIN receipts r ON r.event_id=e.id
        AND r.idempotency_key=e.idempotency_key AND r.content_hash=e.content_hash
        WHERE e.source=? AND e.idempotency_key=? AND e.version=? AND e.content_hash=?''',
        (ref['source'],ref['idempotency_key'],ref['version'],ref['content_hash'])).fetchone()
    if old is None: return None
    current=conn.execute('SELECT * FROM source_event_latest WHERE source=? AND idempotency_key=?',
                         (ref['source'],ref['idempotency_key'])).fetchone()
    binding=_mail_binding(old)
    return binding if current is not None and binding==_mail_binding(current) else None


def _mail_context_binding(conn, item):
    if item is None or item['lifecycle']!='active' or not item['source_ref']: return None
    match=re.fullmatch(r'(.+)@([1-9][0-9]*)#(sha256:[0-9a-f]{64})',item['source_ref'])
    if match is None: return None
    ref=dict(source='gmail',idempotency_key=match[1],version=int(match[2]),content_hash=match[3])
    current=conn.execute('SELECT version,content_hash FROM source_event_latest WHERE source=? AND idempotency_key=?',
                         (ref['source'],ref['idempotency_key'])).fetchone()
    if current is None or tuple(current)!=(ref['version'],ref['content_hash']): return None
    return _mail_provenance_binding(conn,ref)


def _mail_phase_binding(conn, case_id, *, owner_ref, scope):
    """Use the existing current business Context API; relations alone grant nothing."""
    from .admin_cases import read_admin_case
    view=read_admin_case(conn,case_id,owner_ref=owner_ref,scope=scope)
    return _mail_context_binding(conn,view['phase_context'])


def _mail_target_binding(conn, kind, object_id, *, owner_ref, scope):
    """Recover existing durable origin, without a new ledger or inferred grant.

    Creation must be the actual successful mail child matching the target's
    stored creation key. Current admin phase/step provenance is the other
    existing business seam. Arbitrary link source_ref, title and origin labels
    cannot establish authority.
    """
    if kind=='case': return _mail_phase_binding(conn,object_id,owner_ref=owner_ref,scope=scope)
    if kind=='context':
        item=conn.execute('SELECT * FROM context_items WHERE context_id=? AND owner_ref=? AND scope=?',
                          (object_id,owner_ref,scope)).fetchone()
        return _mail_context_binding(conn,item)
    if kind not in ('task','waiting','event'): return None
    table,key=_TABLES[kind]
    target=conn.execute('SELECT request_key FROM '+table+' WHERE '+key+'=?',(object_id,)).fetchone()
    if target is None: return None
    command={'task':'record_task','waiting':'record_waiting','event':'record_event'}[kind]
    path='$.receipt.'+kind+'.'+key
    rows=conn.execute('''SELECT r.*,child.value FROM interpretation_receipts r,
        json_each(r.receipt_json,'$.effects') child WHERE r.owner_ref=? AND r.scope=?
        AND json_extract(child.value,?)=? AND json_extract(child.value,'$.type')=?''',
        (owner_ref,scope,path,object_id,command))
    proofs=[]
    for row in rows:
        child=json.loads(row['value']);saved=json.loads(row['receipt_json'])
        refs=json.loads(row['source_refs_json']);effects=json.loads(row['effects_json']);index=child.get('index')
        if (saved.get('applied') is not True or child['receipt'].get('applied') is not True or
            type(index) is not int or not 0<=index<len(effects) or len(refs)!=1 or
            effects[index]['type']!=command or child['receipt'][kind]['version']!=1): continue
        ref=refs[0]
        identity={'binding':[owner_ref,scope],'observation_ref':ref}
        parent='semantic-mail:'+hashlib.sha256(c.canonical_json(identity).encode()).hexdigest()
        if (row['request_key']!=parent or target['request_key']!=c.derived_child_request_key(
                parent,index,owner_ref=owner_ref,scope=scope)): continue
        proofs.append(_mail_provenance_binding(conn,ref))
    # An unavailable/conflicting creation proof cannot be replaced by a link.
    if len(proofs)>1 or (proofs and proofs[0] is None): return None
    relations=conn.execute('''SELECT DISTINCT r.case_id FROM case_relations r JOIN cases k USING(case_id)
        WHERE r.object_kind=? AND r.object_id=? AND r.relation_type='admin_supplement'
        AND k.owner_ref=? AND k.scope=?''',(kind,object_id,owner_ref,scope)).fetchall()
    for relation in relations:
        from .admin_cases import read_admin_case
        view=read_admin_case(conn,relation['case_id'],owner_ref=owner_ref,scope=scope)
        phase=view['phase_context']
        # A plain provenance link to a signed but not yet source-bound Case
        # neither grants nor replaces the step's existing creation authority.
        if proofs and not any(r['relation_type']=='admin_phase' for r in view['relations']): continue
        if phase is None: return None
        if not any(r['object_kind']==kind and r['object_id']==object_id and
                   r['relation_type']=='admin_supplement' and r['source_ref']==phase['source_ref']
                   for r in view['relations']): return None
        proofs.append(_mail_phase_binding(conn,relation['case_id'],owner_ref=owner_ref,scope=scope))
    return proofs[0] if proofs and proofs[0] is not None and all(p==proofs[0] for p in proofs) else None


def _require_mail_target(conn, kind, object_id, observation, *, owner_ref, scope):
    binding=_mail_binding(observation)
    if binding is None or binding!=_mail_target_binding(conn,kind,object_id,owner_ref=owner_ref,scope=scope):
        _abort('mail_target_authority_unresolved',object_kind=kind,object_id=object_id)


def _require_mail_deadline_continuity(conn, task_id, observation, *, owner_ref, scope):
    """Prove the CURRENT deadline from stored effects, not a mailbox/key claim.

    Only an exact current-version task event linked to a saved successful child
    and its immutable same-source observation supports a fresh mail revision.
    Intervening task versions, mixed sources and incomplete lineage stay unknown.
    Historical observations need not be current: the incoming one already is.
    """
    task=tasks._row(conn,task_id)
    event_rows=conn.execute('SELECT command,args_json FROM task_events WHERE task_id=? AND version=?',
                            (task_id,task['version'])).fetchall()
    if len(event_rows)!=1: _abort('mail_deadline_authority_unresolved')
    command,event_json=event_rows[0]
    if command not in ('record_task','reschedule_task'): _abort('mail_deadline_authority_unresolved')
    event_args=json.loads(event_json)
    # Filter by the actual successful child snapshot; never guess by key prefix
    # or creation-time origin. No schema extension or adapter/business authority.
    rows=conn.execute('''SELECT r.request_key,r.source_refs_json,r.effects_json,r.receipt_json,child.value
        FROM interpretation_receipts r, json_each(r.receipt_json,'$.effects') child
        WHERE r.owner_ref=? AND r.scope=?
          AND json_extract(child.value,'$.receipt.applied')=1
          AND json_extract(child.value,'$.receipt.task.task_id')=?
          AND json_extract(child.value,'$.receipt.task.version')=?''',
        (owner_ref,scope,task_id,task['version']))
    for row in rows:
        child=json.loads(row['value']);saved=json.loads(row['receipt_json'])
        effects=json.loads(row['effects_json']);refs=json.loads(row['source_refs_json'])
        index=child.get('index')
        if type(index) is not int or not 0<=index<len(effects) or len(refs)!=1: continue
        effect=effects[index];snapshot=child['receipt']['task'];ref=refs[0]
        if (saved.get('applied') is not True or saved.get('request_key')!=row['request_key'] or
            child.get('type')!=command or effect.get('type')!=command or
            any(snapshot.get(k)!=task[k] for k in ('task_id','version','due_at','due_kind'))): continue
        business=effect['args']
        if command=='reschedule_task' and business.get('task_id')!=task_id: continue
        due=tasks.parse_due(business.get('due'))
        if due!=(task['due_at'],task['due_kind']) or tasks.parse_due(event_args.get('due'))!=due: continue
        if event_args.get('request_key')!=c.derived_child_request_key(
                row['request_key'],index,owner_ref=owner_ref,scope=scope): continue
        if command=='reschedule_task' and event_args.get('task_id')!=task_id: continue
        if (ref['source']!=observation['source'] or ref['idempotency_key']!=observation['idempotency_key'] or
            ref['version']>=observation['version']): continue
        old=conn.execute('''SELECT e.* FROM source_events e WHERE e.source=? AND e.idempotency_key=?
            AND e.version=? AND e.content_hash=? AND EXISTS
            (SELECT 1 FROM receipts r WHERE r.event_id=e.id AND r.idempotency_key=e.idempotency_key
             AND r.content_hash=e.content_hash)''',
            (ref['source'],ref['idempotency_key'],ref['version'],ref['content_hash'])).fetchone()
        if (old is not None and old['kind']=='email_semantic' and
            old['source_event_id']==observation['source_event_id'] and
            old['idempotency_key']==c.idempotency_key(old['source'],old['source_event_id']) and
            old['content_hash']==c.content_hash(json.loads(old['payload_json']))): return
    _abort('mail_deadline_authority_unresolved')


def apply_interpretation(conn, args, now, *, owner_ref, scope):
    """Generic/Student evaluator; mail alone supplies its finite private guard."""
    return _apply_interpretation(conn,args,now,owner_ref=owner_ref,scope=scope)


def _apply_interpretation(conn, args, now, *, owner_ref, scope, mail_observation=None):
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
    if mail_observation is not None:
        for effect,business in zip(proposal['effects'],prepared):
            if effect['type']=='reschedule_task':
                _require_mail_deadline_continuity(conn,business['task_id'],mail_observation,
                                                  owner_ref=owner_ref,scope=scope)
            targets=_required_targets(effect['type'],business)
            # Linking records provenance; it does not change the Case business
            # state or grant mail authority to the Case. Its step must be bound.
            if effect['type']=='link_case': targets=targets[1:]
            for kind,object_id in targets:
                _require_mail_target(conn,kind,object_id,mail_observation,owner_ref=owner_ref,scope=scope)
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
    candidates=[];scanned=0
    for kind,fields,table,key in (('task',tasks.TASK_FIELDS,'tasks','task_id'),('waiting',waiting.FIELDS,'waiting','waiting_id'),
                                 ('event',events.EVENT_FIELDS,'events','event_id'),('case',p.CASE_ROW_FIELDS,'cases','case_id')):
        where=' WHERE owner_ref=? AND scope=?' if kind=='case' else ''
        params=(owner_ref,scope) if kind=='case' else ()
        for item_row in conn.execute('SELECT '+','.join(fields)+' FROM '+table+where+' ORDER BY '+key+' LIMIT 129',params):
            scanned+=1
            if scanned>128: break
            item=dict(zip(fields,item_row))
            binding=_mail_binding(row)
            if binding is None or binding!=_mail_target_binding(conn,kind,item[key],owner_ref=owner_ref,scope=scope): continue
            candidates.append({'object_kind':kind,'object_id':item[key],'version':item['version'],'item':item})
        if scanned>128: break
    identity={'binding':[owner_ref,scope],'observation_ref':ref}
    key='semantic-mail:'+hashlib.sha256(c.canonical_json(identity).encode()).hexdigest()
    return {'observation_ref':ref,'request_key':key,'subject_candidates':candidates[:128],
            'coverage':{'complete':scanned<=128,'gaps':[] if scanned<=128 else ['candidate_limit']}}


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
    return _apply_interpretation(conn,proposal,now,owner_ref=owner_ref,scope=scope,mail_observation=row)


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

# D18 finite Student deadline boundary. Configuration is passed by the host,
# never imported from adapters, loaded from a new grant file, or taken from args.
_STUDENT_FIELDS={'checkpoint_dir','school_grants','admin_grants','deadline_bindings'}
_SCHOOL_FIELDS={'site_ref','account_ref','term_ref','course_ref','kind','object_id','cohort_ref'}
_ADMIN_OPS={'read_admin_case','create_admin_case','set_admin_phase',
            'request_admin_supplement','decide_admin_case','close_admin_case'}


def _school_ref(value):
    c._require(isinstance(value,dict) and set(value)==_SCHOOL_FIELDS,'school_ref_fields_mismatch')
    for field in ('site_ref','account_ref','kind'):c._nonblank(value[field],field)
    for field in ('term_ref','cohort_ref'):
        if value[field] is not None:c._nonblank(value[field],field)
    for field in ('course_ref','object_id'):
        if type(value[field]) is int:c._require(value[field]>0,'school_native_id_invalid')
        else:c._nonblank(value[field],field)
    return deepcopy(value)


def validate_student_pack(config):
    """Validate the existing private runtime JSON's optional D18 section only.

    No installation, activation, guessed grants or extra persistence. Unknown
    mappings are representable but remain unresolved at apply. Native IDs retain
    int/string identity. Conflicting/duplicate mappings cannot activate.
    """
    if config is None:return {'checkpoint_dir':None,'school_grants':{},'admin_grants':{},'deadline_bindings':[]}
    c._require(isinstance(config,dict) and {'checkpoint_dir'}<=set(config)<=_STUDENT_FIELDS,'student_pack_fields_mismatch')
    c._nonblank(config['checkpoint_dir'],'student checkpoint_dir')
    result={'checkpoint_dir':config['checkpoint_dir'],'school_grants':{},'admin_grants':{},'deadline_bindings':[]}
    for kind,fields,operations in (
        ('school_grants',{'owner_ref','scope','operations','site_ref','account_ref'},{'submit_student_deadline'}),
        ('admin_grants',{'owner_ref','scope','operations','mail_account_ref'},_ADMIN_OPS)):
        grants=config.get(kind,{})
        c._require(isinstance(grants,dict) and len(grants)<=128,'invalid_student_grants')
        for selector,grant in grants.items():
            c._nonblank(selector,'student selector')
            c._require(isinstance(grant,dict) and set(grant)==fields,'student_grant_fields_mismatch')
            c.validate_host_binding(grant['owner_ref'],grant['scope'])
            ops=grant['operations']
            c._require(isinstance(ops,list) and all(isinstance(op,str) and op in operations for op in ops) and
                       len(set(ops))==len(ops),'invalid_student_operations')
            for field in fields-{'owner_ref','scope','operations'}:c._nonblank(grant[field],field)
            result[kind][selector]=deepcopy(grant)
            if kind=='admin_grants':result[kind][selector]['mail_account_ref']=grant['mail_account_ref'].strip().lower()
    bindings=config.get('deadline_bindings',[])
    c._require(isinstance(bindings,list) and len(bindings)<=1024,'invalid_deadline_bindings')
    seen_ref=set();seen_task=set()
    for mapping in bindings:
        c._require(isinstance(mapping,dict) and set(mapping)=={'school_selector','school_ref','task_id',
                   'deadline_authority','authority_task_version'},'deadline_binding_fields_mismatch')
        selector=mapping['school_selector'];c._require(isinstance(selector,str) and selector in result['school_grants'],'deadline_selector_unconfigured')
        school=_school_ref(mapping['school_ref']);grant=result['school_grants'][selector]
        c._require(all(school[k]==grant[k] for k in ('site_ref','account_ref')),'deadline_grant_identity_mismatch')
        c._nonblank(mapping['task_id'],'deadline task_id');c._positive_version(mapping['authority_task_version'])
        c._require(mapping['deadline_authority'] in ('unknown','lms','interpreted','manual'),'invalid_deadline_authority')
        ref_key=(selector,c.canonical_json(school));task_key=(selector,mapping['task_id'])
        c._require(ref_key not in seen_ref and task_key not in seen_task,'ambiguous_deadline_binding')
        seen_ref.add(ref_key);seen_task.add(task_key);result['deadline_bindings'].append(deepcopy(mapping))
    return result


def student_deadline_request_key(proposal, *, owner_ref, scope):
    c.validate_host_binding(owner_ref,scope)
    body={'binding':[owner_ref,scope],'observation_refs':sorted(proposal['observation_refs'],key=c.canonical_json),
          'task_id':proposal['effects'][0]['args']['task_id']}
    return 'student-deadline:'+hashlib.sha256(c.canonical_json(body).encode()).hexdigest()


def _student_grant(config, selector, moodle_identity, owner_ref, scope):
    config=validate_student_pack(config)
    grant=config['school_grants'].get(selector) if isinstance(selector,str) else None
    if grant is None or 'submit_student_deadline' not in grant['operations']:_abort('student_deadline_unconfigured')
    if (grant['owner_ref'],grant['scope'])!=(owner_ref,scope):_abort('authority_unavailable')
    if (not isinstance(moodle_identity,dict) or set(moodle_identity)!={'site_ref','account_ref'} or
        any(moodle_identity[k]!=grant[k] for k in ('site_ref','account_ref'))):_abort('school_source_authority_unavailable')
    if (owner_ref,scope)!=('legacy','shared'):_abort('authority_unavailable')
    return config,grant


def _student_source(conn, ref, mapping, grant):
    """Actual immutable row + host map; freshness checked after saved replay."""
    import json
    from urllib.parse import quote
    if ref['source']!='moodle':_abort('school_source_authority_unavailable')
    row=conn.execute('SELECT * FROM source_events WHERE source=? AND idempotency_key=? AND version=? AND content_hash=?',
                    (ref['source'],ref['idempotency_key'],ref['version'],ref['content_hash'])).fetchone()
    if row is None:_abort('observation_not_found')
    payload=json.loads(row['payload_json'])
    if c.content_hash(payload)!=ref['content_hash'] or c.idempotency_key('moodle',row['source_event_id'])!=ref['idempotency_key']:
        _abort('school_source_identity_mismatch')
    if payload.get('coverage_gaps') or payload.get('unresolved'):_abort('school_evidence_unresolved')
    observation=payload.get('school_observation')
    if row['kind']=='school_observation' and isinstance(observation,dict):
        c._require(set(observation)=={'ref','category','source_ref','revision','data','material_refs','evidence_items'},'invalid_school_observation')
        school=_school_ref(observation['ref']);data=observation['data']
        if (observation['category']!='assignment' or not isinstance(data,dict) or
            row['source_event_id']!='school/v1/'+quote(c.canonical_json(school),safe='')):_abort('school_source_identity_mismatch')
        if observation['source_ref']!={'site_ref':school['site_ref'],'account_ref':school['account_ref'],
            'course_id':school['course_ref'],'kind':school['kind'],'object_id':school['object_id']}:
            _abort('school_source_identity_mismatch')
    elif row['kind']=='assignment' and isinstance(payload.get('school_object_ref'),dict):
        # Only U's explicitly bound CMID compatibility producer, not inferred IDs.
        school=_school_ref(payload['school_object_ref'])
        if (school['kind']!='course_module' or payload.get('course_external_id')!=school['course_ref'] or
            row['source_event_id'] not in (str(school['object_id']),'school/v1/'+quote(c.canonical_json(school),safe=''))):
            _abort('school_source_identity_mismatch')
        data={'due_at':row['occurred_at'],'deadline_role':'lms','deadline_audience':'global'}
    else:_abort('school_source_identity_unavailable')
    target=mapping['school_ref']
    if any(c.canonical_json(school[k])!=c.canonical_json(target[k]) for k in _SCHOOL_FIELDS-{'cohort_ref'}):
        _abort('school_target_identity_mismatch')
    if any(school[k]!=grant[k] for k in ('site_ref','account_ref')):_abort('school_source_authority_unavailable')
    if data.get('unresolved') or data.get('coverage_gaps'):_abort('school_evidence_unresolved')
    role=data.get('deadline_role');audience=data.get('deadline_audience')
    if role not in ('lms','extension'):_abort('school_source_authority_unavailable')
    if not ((audience=='global' and school['cohort_ref'] is None) or
            (audience=='cohort' and school['cohort_ref']==target['cohort_ref'])):_abort('school_cohort_unresolved')
    due,_=tasks.parse_due(data.get('due_at'))
    if due is None:_abort('school_evidence_unresolved')
    return due,role


def apply_student_deadline(conn, proposal, now, *, owner_ref, scope,
                           school_selector, student_pack, moodle_identity):
    """D18 EXACT D10 / ONE reschedule, in the existing outer Store transaction.

    Current grant/map/source identity gate precedes saved success replay. Mutable
    task authority version and source freshness follow replay, preserving exact
    retries after the apply itself increments the task version. No adapter import.
    """
    p._transaction(conn);proposal=c.validate_interpretation_proposal(proposal)
    c._require(len(proposal['effects'])==1 and proposal['effects'][0]['type']=='reschedule_task','student_single_reschedule_required')
    args=validate_effect_args(proposal['effects'][0])
    c._require(set(args)=={'task_id','due','expected_version'} and args['due'] is not None,'student_deadline_business_fields_mismatch')
    due,_=tasks.parse_due(args['due']);c._require(due is not None,'student_deadline_due_required')
    c._require(proposal['expected_versions']==[{'object_kind':'task','object_id':args['task_id'],'version':args['expected_version']}],
               'student_deadline_CAS_vector_mismatch')
    c._require(len({c.canonical_json(ref) for ref in proposal['observation_refs']})==len(proposal['observation_refs']),
               'student_duplicate_observation_refs')
    config,grant=_student_grant(student_pack,school_selector,moodle_identity,owner_ref,scope)
    c._require(proposal['request_key']==student_deadline_request_key(proposal,owner_ref=owner_ref,scope=scope),'student_deadline_host_key_mismatch')
    mappings=[item for item in config['deadline_bindings'] if item['school_selector']==school_selector and item['task_id']==args['task_id']]
    if len(mappings)!=1:_abort('deadline_mapping_unresolved')
    mapping=mappings[0];school=mapping['school_ref']
    if school['term_ref'] is None or school['cohort_ref'] is None or mapping['deadline_authority']=='unknown':
        _abort('deadline_mapping_unresolved')
    evidence=[_student_source(conn,ref,mapping,grant) for ref in proposal['observation_refs']]
    if any(item[0]!=due for item in evidence):_abort('deadline_evidence_mismatch')
    replay=p.replay_interpretation_receipt(conn,proposal,owner_ref=owner_ref,scope=scope)
    if replay is not None:return replay
    p.require_interpretation_authority(conn,proposal,owner_ref=owner_ref,scope=scope)
    task=tasks._row(conn,args['task_id'])
    if task['version']!=mapping['authority_task_version']:_abort('deadline_authority_unresolved')
    if task['status']!='open':_abort('task_not_open')
    if mapping['deadline_authority'] in ('manual','interpreted') and due!=task['due_at']:
        _abort('protected_deadline_authority')
    for ref in proposal['observation_refs']:resolve_observation(conn,ref,owner_ref=owner_ref,scope=scope)
    return apply_interpretation(conn,proposal,now,owner_ref=owner_ref,scope=scope)


COMMANDS['apply_student_deadline']=apply_student_deadline


class StudentDeadlineService:
    """Finite privileged service construction; I0 Store/config routing is absent."""
    def __init__(self,store,student_pack=None,moodle_identity=None,clock=None):
        from datetime import timezone
        self.store=store;self.student_pack=validate_student_pack(student_pack)
        self.moodle_identity=deepcopy(moodle_identity);self.clock=clock or (lambda:datetime.now(timezone.utc))

    def call(self,proposal,selector,*,privileged=False):
        from .service_host import ServiceRejected
        if not privileged:raise ServiceRejected('host_channel_required')
        config=self.student_pack
        grant=config['school_grants'].get(selector) if isinstance(selector,str) else None
        if grant is None:raise ServiceRejected('student_deadline_unconfigured')
        # Config and current grant are also rechecked in the writer transaction.
        return self.store.command('apply_student_deadline',proposal,self.clock(),
            owner_ref=grant['owner_ref'],scope=grant['scope'],student_pack=config,
            school_selector=selector,moodle_identity=self.moodle_identity)
