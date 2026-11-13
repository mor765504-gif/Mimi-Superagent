"""Dedicated AF_UNIX transport: no arbitrary Core ops, scopes, paths or approval API."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import select
import socket
import socketserver
import struct
import threading
import time
from uuid import uuid4

from assisthub_core.core_protocol import MAX_LINE_BYTES
from .runtime import refused

REQUEST_TIMEOUT_SECONDS = 300


def _validate_student_input_response(result):
    """Observation receipts only; no business-effect or invented batch receipt."""
    from assisthub_core import contracts as c
    import re
    if result == refused(): return
    def require(value):
        if not value: raise ValueError('invalid_school_response')
    require(isinstance(result,dict) and set(result)=={'status','data','gaps'})
    require(result['status'] in ('ok','empty','partial','unavailable','failed'))
    require(isinstance(result['gaps'],list) and all(isinstance(x,str) and 0<len(x)<=128 for x in result['gaps']))
    data=result['data']
    if result['status'] in ('unavailable','failed'):
        require(data is None);return
    require(isinstance(data,dict) and set(data)=={'receipts','unchanged','stale'})
    require(all(type(data[k]) is int and data[k]>=0 for k in ('unchanged','stale')))
    require(isinstance(data['receipts'],list) and len(data['receipts'])<=1000)
    seen=set()
    for receipt in data['receipts']:
        require(isinstance(receipt,dict))
        c.validate_receipt(receipt)
        require(isinstance(receipt['receipt_id'],str) and 0<len(receipt['receipt_id'])<=256)
        require(receipt['status'] in ('accepted','duplicate','conflict') and receipt['detail'] is None)
        require(isinstance(receipt['idempotency_key'],str) and receipt['idempotency_key'].startswith('calendar:school/v1/'))
        require(isinstance(receipt['content_hash'],str) and re.fullmatch('sha256:[a-f0-9]{64}',receipt['content_hash']))
        require(isinstance(receipt['recorded_at'],str) and bool(receipt['recorded_at']))
        require(receipt['idempotency_key'] not in seen)
        seen.add(receipt['idempotency_key'])
    if result['status']=='empty': require(data=={'receipts':[],'unchanged':0,'stale':0})
    if result['status'] in ('ok','empty'): require(not result['gaps'])
    if result['status']=='partial': require(bool(result['gaps']) and bool(data['receipts']))


def _validate_student_selection_response(result):
    """One canonically read observation receipt, or no released data."""
    from assisthub_core import contracts as c
    import re
    if result == refused(): return
    def require(value):
        if not value: raise ValueError('invalid_school_response')
    require(isinstance(result,dict) and set(result)=={'status','data','gaps'})
    require(result['status'] in ('ok','partial','unknown','unavailable','failed'))
    require(isinstance(result['gaps'],list) and all(
        isinstance(x,str) and x.strip() and len(x)<=128 for x in result['gaps']))
    data=result['data']
    if result['status'] not in ('ok','partial'):
        require(data is None)
        if result['status']=='unknown': require(bool(result['gaps']))
        return
    require(bool(result['gaps']) if result['status']=='partial' else result['gaps']==[])
    require(isinstance(data,dict) and set(data)=={'receipts','unchanged'})
    require(type(data['unchanged']) is bool)
    require(isinstance(data['receipts'],list) and len(data['receipts'])==1)
    receipt=data['receipts'][0]
    require(isinstance(receipt,dict))
    c.validate_receipt(receipt)
    require(isinstance(receipt['receipt_id'],str) and 0<len(receipt['receipt_id'].strip())<=256)
    # A revised manual re-import is stored by Core as a new version with a
    # conflict receipt; it is a legitimate committed observation, including ok.
    require(receipt['status'] in c.SPOOL_RELEASABLE and receipt['detail'] is None)
    require(isinstance(receipt['idempotency_key'],str) and
        receipt['idempotency_key'].startswith(('manual:school/v1/','manual:school-document/1/')))
    require(isinstance(receipt['content_hash'],str) and re.fullmatch('sha256:[a-f0-9]{64}',receipt['content_hash']))
    require(c._is_aware_iso(receipt['recorded_at']))


def _validate_student_response(name, args, result):
    """Finite native response, using the called operation's receipt contract."""
    from .school_commands import STUDENT_INPUT_COMMANDS
    if name in ('import_student_manual','import_student_document'):
        if not isinstance(args,dict) or set(args)!={'school_selector','selector'}:
            raise ValueError('invalid_school_response')
        return _validate_student_selection_response(result)
    if name in STUDENT_INPUT_COMMANDS:
        if not isinstance(args,dict) or set(args)!={'input_selector'}:
            raise ValueError('invalid_school_response')
        return _validate_student_input_response(result)
    from assisthub_core import contracts as c, cases, case_persistence as p, context, tasks, waiting, events

    def require(condition):
        if not condition: raise ValueError('invalid_school_response')

    def shape(value, fields):
        require(isinstance(value, dict) and set(value) == set(fields))

    def row(value, fields, identity):
        shape(value, fields)
        c._nonblank(value[identity], identity)
        c._positive_version(value['version'])
        for field in ('created_at', 'updated_at'): c._nonblank(value[field], field)
        return value

    def case(value):
        row(value, p.CASE_ROW_FIELDS, 'case_id')
        require(c.validate_case({k:value[k] for k in c.CASE_FIELDS}) == {k:value[k] for k in c.CASE_FIELDS})
        c.validate_host_binding(value['owner_ref'], value['scope'])
        if name != 'create_admin_case': require(value['case_id'] == args['case_id'])
        return value

    def step(kind, value):
        fields = {'task':tasks.TASK_FIELDS, 'waiting':waiting.FIELDS, 'event':events.EVENT_FIELDS}[kind]
        row(value, fields, kind+'_id')
        c._nonblank(value['subject' if kind=='waiting' else 'title'], kind+' title')
        statuses = {'task':('open','done'), 'waiting':waiting.STATUSES,
                    'event':('planned','confirmed','cancelled')}
        require(value['status'] in statuses[kind])
        return value

    def relations(values, item):
        require(isinstance(values, list))
        for relation in values:
            shape(relation, cases.RELATION_FIELDS)
            c.validate_case_relation({k:relation[k] for k in ('case_id','object_kind','object_id','relation_type','source_ref')})
            c._nonblank(relation['relation_id'], 'relation_id')
            c._nonblank(relation['created_at'], 'created_at')
            require(relation['case_id'] == item['case_id'])

    def linked(values, kind, identity, relation_type, source_ref=None):
        require(any(r['object_kind']==kind and r['object_id']==identity and r['relation_type']==relation_type
                    and (source_ref is None or r['source_ref']==source_ref) for r in values))

    def phase(value, item, values, expected):
        row(value, context.FIELDS, 'context_id')
        require(value['summary'] == expected and expected in cases.ADMIN_PHASES)
        require(value['subject_key']=='case:'+item['case_id']+':admin_phase' and value['domain']=='admin_phase'
                and value['lifecycle']=='active' and value['source']=='hermes')
        require((value['owner_ref'],value['scope']) == (item['owner_ref'],item['scope']))
        c._nonblank(value['source_ref'], 'source_ref')
        linked(values, 'context', value['context_id'], 'admin_phase', value['source_ref'])

    try:
        require(isinstance(result, dict) and isinstance(args, dict))
        if result == refused(): return
        if result.get('applied') is False:
            if 'status' in result:
                shape(result, ('applied','status','reason'))
                require(result['status']=='unavailable' and result['reason'] in
                        ('student_pack_unconfigured','student_admin_unconfigured'))
                return
            reasons = {
                'student_intent_mismatch','student_admin_unconfigured','student_grant_denied',
                'student_dependency_unconfigured','student_input_unresolved','student_interpretation_unconfigured',
                'task_authority_unavailable','student_deadline_mapping_unresolved','student_host_busy',
                'student_original_intent_conflict','student_source_unconfigured','student_deadline_authority_stale',
                'source_coverage_incomplete','student_source_unconfirmed','unresolved','unchanged',
                'authority_unavailable','admin_source_authority_unavailable','admin_evidence_unresolved',
                'admin_evidence_mismatch','case_closed','version_conflict','admin_source_not_found',
                'source_version_conflict','admin_source_hash_mismatch','phase_receipt_mismatch',
                'case_step_not_linked','task_not_open','waiting_closed','admin_counterparty_mismatch',
                'admin_waiting_receipt_mismatch','admin_decision_required','student_admin_grant_denied',
                'not_found','idempotency_conflict','already_recorded','duplicate_within_window',
                'withdrawn','closed','not_open','effect_refused','observation_not_found','stale_observation',
                'missing_expected_version','student_deadline_unconfigured','school_source_authority_unavailable',
                'school_source_identity_mismatch','school_evidence_unresolved','school_source_identity_unavailable',
                'school_target_identity_mismatch','school_cohort_unresolved','deadline_mapping_unresolved',
                'deadline_evidence_mismatch','deadline_authority_unresolved','protected_deadline_authority'}
            require(isinstance(result.get('reason'),str) and result['reason'] in reasons)
            extra = set(result)-{'applied','reason'}
            if extra == {'case'}:
                require(name not in ('submit_student_deadline','create_admin_case') and result['reason']=='version_conflict')
                case(result['case'])
            elif extra:
                require(name=='submit_student_deadline')
                require(extra in ({'object_kind','object_id'},
                                  {'object_kind','object_id','expected_version','actual_version'}, {'effect_index'}))
                if 'effect_index' in extra: require(type(result['effect_index']) is int and result['effect_index']==0)
                else:
                    require(result['object_kind']=='task' and result['object_id']==args['task_id'])
                    for field in extra & {'expected_version','actual_version'}: c._positive_version(result[field])
            return
        if name=='submit_student_deadline':
            shape(result, ('applied','reason','request_key','proposal_hash','effects'))
            require(result['applied'] is True and result['reason'] is None)
            c.validate_request_key(result['request_key']);c.validate_proposal_hash(result['proposal_hash'])
            require(__import__('re').fullmatch(r'student-deadline:[0-9a-f]{64}',result['request_key']) is not None)
            require(isinstance(result['effects'],list) and len(result['effects'])==1)
            effect=result['effects'][0];shape(effect, ('index','type','receipt'))
            require(type(effect['index']) is int and effect['index']==0 and effect['type']=='reschedule_task')
            receipt=effect['receipt'];shape(receipt, ('applied','reason','task'))
            require(receipt['applied'] is True and receipt['reason'] is None)
            task=step('task',receipt['task'])
            require(task['task_id']==args['task_id'] and task['status']=='open' and task['due_at'] is not None)
            require(tasks.parse_due(task['due_at'])==(task['due_at'],task['due_kind']) and task['version']>1)
            return
        if name=='read_admin_case':
            shape(result, ('case','phase','phase_context','relations','steps','gaps'))
            item=case(result['case']);relations(result['relations'],item)
            require(isinstance(result['gaps'],list) and all(gap in (
                'admin_phase_unavailable','admin_task_authority_unavailable','admin_waiting_authority_unavailable',
                'admin_event_authority_unavailable','admin_material_authority_unavailable',
                'admin_evidence_authority_unavailable') for gap in result['gaps']))
            if result['phase_context'] is None:
                require(result['phase'] is None and 'admin_phase_unavailable' in result['gaps'])
            else:
                phase(result['phase_context'],item,result['relations'],result['phase'])
                require('admin_phase_unavailable' not in result['gaps'])
            require(isinstance(result['steps'],list))
            for value in result['steps']:
                shape(value, ('object_kind','item'));kind=value['object_kind']
                require(kind in ('task','waiting','event'))
                target=step(kind,value['item'])
                require(any(r['object_kind']==kind and r['object_id']==target[kind+'_id'] for r in result['relations']))
            return
        fields={'applied','reason','case'}
        if name!='create_admin_case': fields |= {'phase_context','relations'}
        if name=='request_admin_supplement': fields |= {'task','waiting'}
        shape(result,fields);require(result['applied'] is True and result['reason'] is None)
        item=case(result['case'])
        if name=='create_admin_case':
            intent=c.validate_case(dict(kind=args['kind'],subject=args['subject'],lifecycle='open',outcome=None))
            require(all(item[k]==v for k,v in intent.items()) and item['version']==1)
            return
        expected={'set_admin_phase':args.get('phase'),'request_admin_supplement':'needs_more',
                  'decide_admin_case':'decided','close_admin_case':'closed'}[name]
        if name=='set_admin_phase': require(expected in ('preparing','submitted','acknowledged','processing'))
        relations(result['relations'],item);phase(result['phase_context'],item,result['relations'],expected)
        c._positive_version(args['expected_case_version'])
        require(type(args['expected_phase_version']) is int and args['expected_phase_version']>=0)
        require(item['version']==args['expected_case_version']+(name in ('decide_admin_case','close_admin_case')))
        require(result['phase_context']['version'] in (args['expected_phase_version'],args['expected_phase_version']+1))
        require(item['lifecycle']==('closed' if name=='close_admin_case' else 'open'))
        if name=='decide_admin_case': require(item['outcome']==args['outcome'] and args['outcome'] in ('granted','rejected'))
        if name=='close_admin_case': require(item['outcome'] in ('granted','rejected'))
        require(len(result['relations'])==(3 if name=='request_admin_supplement' else 1))
        if name=='request_admin_supplement':
            for kind in ('task','waiting'):
                target=step(kind,result[kind])
                require(target['status']==('open' if kind=='task' else 'needs_more'))
                if kind+'_id' in args:
                    require(target[kind+'_id']==args[kind+'_id'])
                    c._positive_version(args['expected_'+kind+'_version'])
                    require(target['version'] in (args['expected_'+kind+'_version'],args['expected_'+kind+'_version']+1))
                linked(result['relations'],kind,target[kind+'_id'],'admin_supplement',result['phase_context']['source_ref'])
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError('invalid_school_response') from exc


def peer_uid(connection):
    if hasattr(socket,'SO_PEERCRED'):
        return struct.unpack('3i',connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]
    if hasattr(connection,'getpeereid'):
        return connection.getpeereid()[0]
    if __import__('sys').platform=='darwin':
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True)
        function=libc.getpeereid
        function.argtypes=(ctypes.c_int,ctypes.POINTER(ctypes.c_uint),ctypes.POINTER(ctypes.c_uint))
        function.restype=ctypes.c_int
        uid,gid=ctypes.c_uint(),ctypes.c_uint()
        if function(connection.fileno(),ctypes.byref(uid),ctypes.byref(gid))!=0:
            raise OSError(ctypes.get_errno(),'peer_identity_unavailable')
        return uid.value
    raise PermissionError('peer_identity_unavailable')


def _validate_processing_response(name, args, result):
    """Frozen processing replies only; denial must never carry released data."""
    def require(value):
        if not value: raise ValueError('invalid_processing_response')
    require(isinstance(result, dict))
    state = result.get('status')
    if state in ('needs_authorization', 'unavailable'):
        require(set(result) == {'status', 'data', 'error'} and result['data'] is None)
        errors = ('current_processing_authority_required',) if state == 'needs_authorization' else (
            'processing_authority_unconfigured', 'current_processing_authority_required',
            'processing_authority_unavailable', 'invalid_processing_authority_response')
        require(result['error'] in errors)
        return
    require(state == 'ok' and set(result) == {'status', 'data'})
    data = result['data']
    require(isinstance(data, dict) and isinstance(args, dict))
    if name == 'processing_begin':
        from .turn_auth import canonical
        require(set(data) == {'ticket', 'binding', 'allowed_actions'})
        require(isinstance(data['ticket'], str) and bool(data['ticket'].strip()))
        require(isinstance(data['binding'], dict) and
            canonical(data['binding']) == canonical(args.get('binding')))
        actions = data['allowed_actions']
        requested = args.get('envelope', {}).get('payload', {}).get('allowed_actions')
        require(isinstance(actions, list) and isinstance(requested, list))
        require(all(isinstance(a, str) and a in ('dispatch', 'resume', 'release') and
            a in requested for a in actions))
        require(len(actions) == len(set(actions)))
    else:
        require(set(data) == {'allowed'} and data['allowed'] is True)


class BrokerClient:
    def __init__(self, path, *, timeout=300):
        self.path=str(path)
        self.timeout=timeout

    async def call(self, name, args, credential):
        return await asyncio.to_thread(self.call_sync,name,args,credential)

    def call_sync(self, name, args, credential):
        request=json.dumps(dict(tool=name,arguments=args,credential=credential),ensure_ascii=False).encode()+b'\n'
        if len(request)>MAX_LINE_BYTES: raise ValueError('school_request_too_large')
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
            connection.settimeout(self.timeout)
            connection.connect(self.path); connection.sendall(request)
            with connection.makefile('rb') as incoming:
                raw=incoming.readline(MAX_LINE_BYTES+1)
            if len(raw)>MAX_LINE_BYTES or not raw.endswith(b'\n'):
                raise ValueError('invalid_school_response')
            result=json.loads(raw)
            if name == 'native_extraction_completion_lookup':
                if (not isinstance(result,dict) or set(result)!={'status','data'} or result['status']!='ok'
                        or not isinstance(result['data'],dict) or set(result['data'])!={'preparation','arguments'}
                        or not isinstance(result['data']['preparation'],dict)
                        or not isinstance(result['data']['arguments'],dict)):
                    raise ValueError('invalid_completion_lookup_response')
                return result
            if name in ('processing_begin','processing_check','processing_release'):
                _validate_processing_response(name,args,result)
                return result
            if name in ('material_begin','material_check','material_release', 'material_derived_check', 'material_derived_register', 'native_extraction_check', 'native_extraction_admit', 'native_extraction_attest', 'native_extraction_matches', 'native_extraction_release'):
                if (not isinstance(result,dict) or result.get('status') not in
                        ('ok','needs_authorization','unavailable') or 'data' not in result):
                    raise ValueError('invalid_material_response')
                if name.startswith('native_extraction_'):
                    if result['status'] != 'ok' or not isinstance(result['data'], dict):
                        raise ValueError('invalid_extraction_response')
                    field = 'token' if name == 'native_extraction_attest' else 'allowed'
                    value = result['data'].get(field)
                    if (set(result['data']) != {field} or
                            (field == 'token' and (type(value) is not str or len(value) != 64)) or
                            (field == 'allowed' and type(value) is not bool)):
                        raise ValueError('invalid_extraction_response')
                return result
            from .school_commands import STUDENT_COMMANDS, STUDENT_INPUT_COMMANDS
            if name in STUDENT_INPUT_COMMANDS:
                _validate_student_response(name,args,result)
                return result
            if name in STUDENT_COMMANDS:
                _validate_student_response(name,args,result)
                return result
            if not isinstance(result,dict) or result.get('status') not in ('ok','partial','unknown','failed','empty','unavailable'):
                raise ValueError('invalid_school_response')
            from .mcp_server import MOODLE_TOOLS
            if result.get('status') in ('empty', 'unavailable'):
                if name not in MOODLE_TOOLS: raise ValueError('invalid_school_response')
                from assisthub_core.contracts import validate_tool_response
                validate_tool_response(result)
                if result['tool'] != name: raise ValueError('invalid_school_response')
            return result


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads=False
    block_on_close=True

    def __init__(self, *args, **kwargs):
        self.connections = {}
        self.connections_lock = threading.Lock()
        self.draining = False
        super().__init__(*args, **kwargs)

    def get_request(self):
        connection, address = super().get_request()
        with self.connections_lock:
            if self.draining:
                connection.close()
                raise OSError('broker_draining')
            self.connections[connection] = time.monotonic() + REQUEST_TIMEOUT_SECONDS
        return connection, address

    def shutdown_request(self, request):
        try:
            super().shutdown_request(request)
        finally:
            with self.connections_lock:
                self.connections.pop(request, None)

    def drain_connections(self):
        # Registration and draining share the lock, including accepts racing stop.
        # Handlers retain ownership until completion and normal shutdown_request.
        with self.connections_lock:
            self.draining = True
            for connection in tuple(self.connections):
                try:connection.shutdown(socket.SHUT_RDWR)
                except OSError:pass


class _ExtractionPreparations:
    """Volatile handles tied to the held gateway and Core source, never a grant cache."""
    def __init__(self, broker):
        self.broker = broker
        self.lock = threading.RLock()
        self.rows = {}
        self.active_lock = threading.RLock()
        self.active = {}
        self.used_handles = set()

    def _current(self, row):
        from assisthub_core.core_protocol import CoreClient
        if (self.broker.verifier.clock() >= row['expires'] or
                time.monotonic() >= row['deadline']):
            return False
        try:
            # Pending source input (including EOF) is fenced until consumed.
            # select avoids Python's socket timeout wrapper blocking despite
            # MSG_DONTWAIT on macOS.
            if select.select([row['connection']], [], [], 0)[0]:
                return False
            allowed = CoreClient(self.broker.material_host_socket, timeout=2).material_authority(
                'processing_check', dict(ticket=row['ticket'], binding=row['processing'],
                                         action=row['action'])) == {'allowed': True}
            return (allowed and self.broker.verifier.clock() < row['expires'] and
                    time.monotonic() < row['deadline'] and
                    not select.select([row['connection']], [], [], 0)[0])
        except Exception:
            return False

    def prepare(self, connection, source_event, source_binding, refs, expires, deadline, args, credential):
        if source_event is None or source_binding is None:
            raise PermissionError('held_native_source_required')
        event = self.broker.verifier.verify(credential, 'native_extraction_prepare', args)
        if (event != source_event or not isinstance(args, dict) or
                set(args) not in ({'source_binding', 'material', 'processing_ticket', 'processing_binding'},
                                  {'source_binding', 'material', 'processing_ticket', 'processing_binding', 'action'}) or
                args['source_binding'] != source_binding or args['material'] not in refs or
                not isinstance(args['processing_ticket'], str) or not args['processing_ticket'] or
                not isinstance(args['processing_binding'], dict)):
            raise PermissionError('native_extraction_binding_required')
        processing = args['processing_binding']
        principal = processing.get('principal')
        if (not isinstance(principal, dict) or
                any(principal.get(k) != source_binding[k] for k in ('owner', 'chat', 'profile', 'task')) or
                processing.get('material_ref') != args['material'] or
                processing.get('operation') != 'transcribe_audio' or
                not isinstance(processing.get('attempt_id'), str) or not processing['attempt_id'].strip()):
            raise PermissionError('native_extraction_processing_mismatch')
        action=args.get('action','dispatch')
        if action not in ('dispatch','resume'): raise PermissionError('native_extraction_action_required')
        row = dict(connection=connection, expires=expires, deadline=deadline, action=action,
                   ticket=args['processing_ticket'], processing=deepcopy(processing),
                   arguments=deepcopy(args), event=deepcopy(event))
        with self.lock:
            if not self._current(row):
                raise PermissionError('current_extraction_authority_required')
            for handle, old in self.rows.items():
                if old['connection'] is connection and old['processing']['attempt_id'] == processing['attempt_id']:
                    if old['arguments'] != args:
                        raise PermissionError('extraction_attempt_conflict')
                    return handle
            if len(self.rows) >= 256:
                raise ValueError('extraction_preparations_full')
            handle = uuid4().hex + uuid4().hex
            self.rows[handle] = row
            return handle

    def check(self, handle, arguments):
        with self.lock:
            row = self.rows.get(handle) if isinstance(handle, str) else None
            return row is not None and row['arguments'] == arguments and self._current(row)

    def completion_lookup(self, handle):
        # Only a live held source may resolve its opaque preparation.
        with self.lock:
            row = self.rows.get(handle) if isinstance(handle, str) else None
        if row is None or not self._current(row) or not isinstance(row.get('admitted_arguments'),dict):
            raise PermissionError('current_extraction_preparation_required')
        return {'preparation':deepcopy(row['arguments']),'arguments':deepcopy(row['admitted_arguments'])}

    def admit(self, args):
        from adapters.multimodal.service import arguments_sha256
        if (not isinstance(args, dict) or set(args) != {'handle','preparation','arguments','read_envelope','processing_envelope'} or
                not isinstance(args['handle'], str) or not isinstance(args['arguments'], dict)):
            raise PermissionError('extraction_admission_required')
        with self.lock:
            row = self.rows.get(args['handle'])
        if row is None or row['arguments'] != args['preparation'] or not self._current(row):
            raise PermissionError('current_extraction_preparation_required')
        prep = row['arguments']; binding = row['processing']
        if (set(args['arguments']) != {'material_ref','options'} or
                args['arguments']['material_ref'] != prep['material'] or
                not isinstance(args['arguments']['options'],dict) or
                (row['action']=='resume' and args['arguments']['options'].get('job_ref') != binding['attempt_id']) or
                (row['action']=='dispatch' and 'job_ref' in args['arguments']['options']) or
                arguments_sha256(args['arguments']) != binding['arguments_sha256']):
            raise PermissionError('extraction_arguments_mismatch')
        read = args['read_envelope']; processing = args['processing_envelope']
        if (not isinstance(read,dict) or set(read) != {'payload','credential'} or
                not isinstance(processing,dict) or set(processing) != {'payload','credential'}):
            raise PermissionError('native_proofs_required')
        read_payload = dict(binding=prep['source_binding'], material=prep['material'], action='read',
                            tool='transcribe_audio', arguments=args['arguments'])
        if read['payload'] != read_payload:
            raise PermissionError('native_read_binding_mismatch')
        try:
            source_event = self.broker.verifier.verify(read['credential'], 'material_read', read_payload, consume=False)
            approval = self.broker.verifier.verify(processing['credential'], 'processing_issue', processing['payload'], consume=False)
        except (ValueError, TypeError, KeyError):
            raise PermissionError('native_proofs_required') from None
        payload = processing['payload']
        if (source_event != row['event'] or not isinstance(payload,dict) or
                set(payload) != {'binding','allowed_actions','consent'} or payload['binding'] != binding or
                not isinstance(payload['allowed_actions'],list) or
                not {row['action'],'release'} <= set(payload['allowed_actions']) or
                any(a not in ('dispatch','resume','release') for a in payload['allowed_actions']) or
                len(payload['allowed_actions']) != len(set(payload['allowed_actions'])) or
                payload['consent'] != dict(kind='explicit_processing_approval',event_id=approval['event_id'],action='transcribe_audio') or
                approval['event_id'] == source_event['event_id'] or
                any(approval[k] != source_event[k] for k in ('sender','chat','profile')) or
                not self._current(row)):
            raise PermissionError('native_processing_proof_mismatch')
        with self.lock:
            if self.rows.get(args['handle']) is not row:
                raise PermissionError('current_extraction_preparation_required')
            row['admitted_arguments']=deepcopy(args['arguments'])
        return True

    def disconnect(self, connection):
        removed = []
        with self.lock:
            for handle, row in list(self.rows.items()):
                if row['connection'] is connection:
                    del self.rows[handle]
                    removed.append(handle)
        with self.active_lock:
            self.used_handles.difference_update(removed)
            for token, row in list(self.active.items()):
                if row['source']['connection'] is connection:
                    del self.active[token]

    def activate(self, handle, payload):
        from .turn_auth import canonical
        with self.lock:
            source = self.rows.get(handle) if isinstance(handle, str) else None
        if source is None or not self._current(source):
            raise PermissionError('current_extraction_preparation_required')
        if not isinstance(payload, dict) or set(payload) != {'original_query','processing_query','relation'}:
            raise PermissionError('extraction_payload_required')
        relation = payload['relation']
        if (not isinstance(relation, dict) or relation.get('parent') != source['arguments']['material'] or
                relation.get('task') != source['processing']['principal']['task'] or
                relation.get('attempt') != source['processing']['attempt_id'] or
                relation.get('processing_binding') != source['processing'] or
                payload.get('processing_query', {}).get('binding') != source['processing'] or
                payload.get('original_query', {}).get('binding') != source['arguments']['source_binding']):
            raise PermissionError('extraction_payload_mismatch')
        token = uuid4().hex + uuid4().hex
        with self.lock:
            if self.rows.get(handle) is not source:
                raise PermissionError('current_extraction_preparation_required')
            with self.active_lock:
                if handle in self.used_handles:
                    raise PermissionError('extraction_attempt_already_used')
                self.used_handles.add(handle)
                self.active[token] = dict(handle=handle, source=source, payload=canonical(payload))
        return token

    def matches(self, token, payload):
        # Called while Core owns its material lock: local checks ONLY.
        from .turn_auth import canonical
        with self.active_lock:
            row = self.active.get(token) if isinstance(token, str) else None
            try:
                same = row is not None and row['payload'] == canonical(payload)
            except (TypeError, ValueError, OverflowError):
                return False
            if not same:
                return False
            source = row['source']
            try:
                return (self.broker.verifier.clock() < source['expires'] and
                    time.monotonic() < source['deadline'] and
                    not select.select([source['connection']], [], [], 0)[0])
            except (OSError, ValueError):
                return False

    def attest(self, token, payload):
        from assisthub_core.core_protocol import CoreClient
        with self.active_lock:
            row = self.active.get(token)
        if row is None or not self.matches(token, payload) or not self._current(row['source']):
            raise PermissionError('current_extraction_capability_required')
        try:
            core = CoreClient(self.broker.material_host_socket, timeout=2)
            original = core.material_authority('check', payload['original_query'])
            processing = core.material_authority('processing_check',
                dict(payload['processing_query'], action='dispatch'))
            if original != {'allowed':True} or processing != {'allowed':True}:
                raise PermissionError('current_extraction_authority_required')
        except Exception:
            raise PermissionError('current_extraction_authority_required') from None
        if not self.matches(token, payload):
            raise PermissionError('current_extraction_capability_required')
        frozen = dict(capability=token, **deepcopy(payload))
        if self.broker.native_signer is None:
            raise PermissionError('native_extraction_signer_unconfigured')
        return dict(payload=frozen, credential=self.broker.native_signer.issue(
            row['source']['event'], 'material_derived_register', frozen))

    def release(self, handle, token):
        with self.active_lock:
            row = self.active.get(token) if isinstance(token, str) else None
            if row is None or row['handle'] != handle: return False
            del self.active[token]
            return True


def _read_initial_request(connection, *, allow_eof=False, deadline=None):
    """Read a first line without losing unsolicited SCM_RIGHTS to buffering."""
    import array
    raw=bytearray()
    request_deadline = time.monotonic() + REQUEST_TIMEOUT_SECONDS
    if deadline is not None:
        request_deadline = min(deadline, request_deadline)
    previous_timeout = connection.gettimeout()
    try:
        while len(raw)<=MAX_LINE_BYTES:
            remaining = request_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('school_request_deadline')
            connection.settimeout(remaining)
            data,anc,flags,_=connection.recvmsg(1,socket.CMSG_SPACE(256),getattr(socket,'MSG_CMSG_CLOEXEC',0))
            found=False
            for level,kind,payload in anc:
                found=True
                if level==socket.SOL_SOCKET and kind==socket.SCM_RIGHTS:
                    fds=array.array('i')
                    fds.frombytes(payload[:len(payload)-(len(payload)%fds.itemsize)])
                    for fd in fds:
                        try:os.close(fd)
                        except OSError:pass
            if found or flags&(socket.MSG_CTRUNC|socket.MSG_TRUNC):
                raise PermissionError('unexpected_ancillary')
            if time.monotonic() >= request_deadline:
                raise TimeoutError('school_request_deadline')
            if not data:
                if allow_eof and not raw:return b''
                raise ValueError('invalid_request')
            raw.extend(data)
            if data==b'\n':return bytes(raw)
        raise ValueError('invalid_request')
    finally:
        connection.settimeout(previous_timeout)


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(300)
        try:
            peer = peer_uid(self.connection)
            if (peer != self.server.school_uid and peer != self.server.core_uid and
                    not (os.geteuid() == 0 and peer == 0)):
                raise PermissionError('school_peer_required')
            with self.server.connections_lock:
                deadline = self.server.connections[self.connection]
            raw=_read_initial_request(self.connection, deadline=deadline)
            if len(raw)>MAX_LINE_BYTES or not raw.endswith(b'\n'): raise ValueError('invalid_request')
            request=json.loads(raw)
            if not isinstance(request,dict) or set(request)!={'tool','arguments','credential'}: raise ValueError('invalid_request')
            if peer != self.server.school_uid:
                allowed_core_lookup = (peer == self.server.core_uid and
                    request['tool'] == 'native_extraction_completion_lookup' and
                    request['credential'] == {} and type(request['arguments']) is dict and
                    set(request['arguments']) == {'handle'} and
                    type(request['arguments']['handle']) is str and
                    len(request['arguments']['handle']) == 64 and
                    all(c in '0123456789abcdef' for c in request['arguments']['handle']))
                allowed_root_match = (os.geteuid() == 0 and peer == 0 and
                                      request['tool'] == 'native_extraction_matches')
                if not (allowed_core_lookup or allowed_root_match):
                    raise PermissionError('school_peer_required')
            if request == {'tool':'material_source','arguments':{},'credential':{}}:
                self._material_source()
                return
            if request['tool'] in ('native_asr_guard_register', 'native_asr_guard_commit'):
                delegate = self.server.delegated_completion
                args = request['arguments']
                if delegate is None or request['credential'] != {} or type(args) is not dict:
                    raise PermissionError('delegated_completion_unconfigured')
                if request['tool'] == 'native_asr_guard_register' and set(args) == {'handle','operation_id'}:
                    result = {'status':'ok','data':delegate.register(peer=peer, **args)}
                elif request['tool'] == 'native_asr_guard_commit' and set(args) == {'handle','request','token'}:
                    result = {'status':'ok','data':delegate.commit(self.connection,peer=peer,**args)}
                else:
                    raise ValueError('invalid_delegated_request')
            elif (request['tool'] == 'native_extraction_check' and request['credential'] == {} and
                    isinstance(request['arguments'], dict) and set(request['arguments']) == {'handle', 'preparation'}):
                result = {'status':'ok', 'data':{'allowed':self.server.extraction_preparations.check(
                    request['arguments']['handle'], request['arguments']['preparation'])}}
            elif (request['tool'] == 'native_extraction_completion_lookup' and request['credential'] == {}
                    and isinstance(request['arguments'],dict) and set(request['arguments']) == {'handle'}):
                result = {'status':'ok','data':self.server.extraction_preparations.completion_lookup(request['arguments']['handle'])}
            elif request['tool'] == 'native_extraction_admit' and request['credential'] == {}:
                result = {'status':'ok','data':{'allowed':self.server.extraction_preparations.admit(request['arguments'])}}
            elif request['credential'] == {} and isinstance(request['arguments'], dict) and request['tool'] in ('native_extraction_attest','native_extraction_matches','native_extraction_release'):
                args = request['arguments']; operation = request['tool']
                if operation == 'native_extraction_attest' and set(args) == {'handle','payload'}:
                    result = {'status':'ok','data':{'token':self.server.extraction_preparations.activate(args['handle'],args['payload'])}}
                elif operation == 'native_extraction_matches' and set(args) == {'token','payload'}:
                    result = {'status':'ok','data':{'allowed':self.server.extraction_preparations.matches(args['token'],args['payload'])}}
                elif operation == 'native_extraction_release' and set(args) == {'handle','token'}:
                    result = {'status':'ok','data':{'allowed':self.server.extraction_preparations.release(args['handle'],args['token'])}}
                else: raise ValueError('invalid_extraction_request')
            else:
                result=asyncio.run(self.server.broker.call(request['tool'],request['arguments'],request['credential']))
        except Exception:
            result=refused()
        try:self.wfile.write(json.dumps(result,ensure_ascii=False).encode()+b'\n')
        except (BrokenPipeError, ConnectionResetError):pass  # Caller EOF already revoked its source.

    def _material_source(self):
        from assisthub_core.core_protocol import CoreSession
        path = self.server.broker.material_host_socket
        if path is None:
            self.wfile.write(json.dumps({'status':'unavailable','data':None}).encode()+b'\n')
            return
        with self.server.material_sources_lock:
            self.server.material_sources.add(self.connection)
        try:
            # State lives exclusively at the other end of this held Core socket.
            with CoreSession(path,timeout=2) as source:
                source_event = refs = source_binding = None
                suspended = None
                source_expires = source_deadline = None
                challenge=source.material_authority('challenge',{})
                self.wfile.write(json.dumps({'status':'ok','data':challenge}).encode()+b'\n');self.wfile.flush()
                try:
                    while True:
                        if suspended is not None:
                            suspended.current()
                            self.connection.settimeout(max(.001,suspended.deadline-time.monotonic()))
                        deadline = suspended.deadline if suspended is not None else source_deadline
                        raw=_read_initial_request(self.connection,allow_eof=True,deadline=deadline)
                        if not raw:return
                        if len(raw)>MAX_LINE_BYTES or not raw.endswith(b'\n'):raise ValueError('invalid_material_control')
                        packet=json.loads(raw)
                        if (not isinstance(packet,dict) or set(packet)!={'tool','arguments','credential'} or
                                packet['tool'] not in ('material_issue','ui26_asr_issue','material_revoke','manual_issue','native_selection_import','native_processing_resume','native_extraction_prepare','native_transcript_resolve')):
                            raise ValueError('invalid_material_control')
                        if packet['tool'] in ('material_issue','ui26_asr_issue') and source_event is not None:
                            raise PermissionError('native_source_cannot_be_renewed')
                        if suspended is not None and packet['tool'] != 'native_processing_resume':
                            raise PermissionError('native_continuation_only_resume_or_close')
                        if packet['tool'] == 'ui26_asr_issue':
                            # This typed operation exists only when the host has
                            # explicitly installed the C1 ASR adapter. Core's
                            # UI26 authority re-reads the journaled job and exact
                            # original before issuing the held source binding.
                            if getattr(self.server.broker, 'c1_asr_source_enabled', False) is not True:
                                raise PermissionError('c1_asr_source_unconfigured')
                            payload = packet['arguments']
                            if (not isinstance(payload, dict) or set(payload) != {'challenge', 'selection'}
                                    or payload['challenge'] != challenge or not isinstance(payload['selection'], dict)):
                                raise PermissionError('c1_asr_selection_required')
                            result = source.material_authority('ui26_asr_issue',
                                dict(payload=payload, credential=packet['credential']))
                            source_event = packet['credential']['claims']['event']
                            refs = [payload['selection']['material_ref']]
                            source_expires = packet['credential']['claims']['expires']
                            source_deadline = time.monotonic() + max(0, source_expires-self.server.broker.verifier.clock())
                            source_binding = result
                        elif packet['tool'] == 'native_transcript_resolve':
                            from assisthub_core.core_protocol import CoreClient
                            args=packet['arguments']
                            if (source_event is None or source_binding is None or not isinstance(args,dict)
                                    or set(args)!={'source_binding','transcript_id'} or args['source_binding']!=source_binding
                                    or not isinstance(args['transcript_id'],str) or not args['transcript_id'].strip()
                                    or self.server.broker.verifier.clock()>=source_expires or time.monotonic()>=source_deadline):
                                raise PermissionError('current_native_transcript_required')
                            observed=self.server.broker.verifier.verify(packet['credential'],'native_transcript_resolve',args)
                            if observed!=source_event:raise PermissionError('native_transcript_event_mismatch')
                            result=CoreClient(path,timeout=3).enterprise_meetings(source_binding['selector'],'load_transcript',{'transcript_id':args['transcript_id']})['payload']
                            if (not isinstance(result,dict) or result.get('transcript_id')!=args['transcript_id']
                                    or type(result.get('revision')) is not int or result['revision']<1
                                    or not isinstance(result.get('segments'),list)):
                                raise PermissionError('native_transcript_invalid')
                            preview=next((x.get('text','') for x in result['segments'] if isinstance(x,dict) and isinstance(x.get('text'),str)), '')
                            result={'transcript_id':args['transcript_id'],'expected_revision':result['revision'],'preview':preview[:100]}
                        elif packet['tool'] == 'native_extraction_prepare':
                            handle = self.server.extraction_preparations.prepare(self.connection, source_event,
                                source_binding, refs, source_expires, source_deadline,
                                packet['arguments'], packet['credential'])
                            result = {'handle':handle}
                        elif packet['tool'] in ('native_selection_import','native_processing_resume'):
                            producer = getattr(self.server.broker, 'native_selection_producer', None)
                            if producer is None or source_event is None:
                                raise PermissionError('native_selection_producer_unconfigured')
                            # A native import runs on this same CoreSession. Observe
                            # gateway EOF concurrently while that finite call waits,
                            # so stop/process exit cannot leave the Core source alive
                            # until the import handler eventually returns.
                            ended = threading.Event()
                            def watch_source_eof():
                                import select
                                while not ended.is_set():
                                    try:
                                        readable, _, _ = select.select([self.connection], [], [], .02)
                                        if readable:
                                            # No pipelining is permitted during this
                                            # invocation; EOF or unexpected input
                                            # invalidates its source immediately.
                                            if suspended is not None:suspended.close()
                                            else:source.close()
                                            return
                                    except (OSError, ValueError):
                                        if suspended is not None:suspended.close()
                                        else:source.close()
                                        return
                            watcher = threading.Thread(target=watch_source_eof, name='native-source-eof')
                            watcher.start()
                            try:
                                if packet['tool'] == 'native_processing_resume':
                                    if suspended is None:raise PermissionError('native_continuation_required')
                                    result = suspended.resume(packet['arguments'],packet['credential'])
                                elif packet['arguments']['confirmation']['processing_actions']:
                                    from .native_selection import SuspendedNativeInvocation
                                    suspended = SuspendedNativeInvocation(producer, source, source_expires,
                                        (challenge,source_event,refs,packet['arguments'],packet['credential'],
                                         self.server.server_address))
                                    result = {'native_processing_pending':suspended.preparation()}
                                else:
                                    result = producer.invoke(source, challenge, source_event, refs,
                                        packet['arguments'], packet['credential'], self.server.server_address)
                            finally:
                                ended.set()
                                watcher.join()
                        else:
                            result=source.material_authority(packet['tool'].removeprefix('material_'),
                                dict(payload=packet['arguments'],credential=packet['credential']))
                            if packet['tool'] == 'material_issue':
                                source_event = packet['credential']['claims']['event']
                                refs = packet['arguments']['materials']
                                source_expires = packet['credential']['claims']['expires']
                                source_deadline = time.monotonic() + max(0, source_expires-self.server.broker.verifier.clock())
                                source_binding = result
                        self.wfile.write(json.dumps({'status':'ok','data':result}).encode()+b'\n');self.wfile.flush()
                        if packet['tool']=='native_processing_resume':return
                finally:
                    if suspended is not None:suspended.close()
        finally:
            self.server.extraction_preparations.disconnect(self.connection)
            with self.server.material_sources_lock:
                self.server.material_sources.discard(self.connection)


class BrokerServer:
    def __init__(self, path, broker, *, school_uid, core_uid=None, delegated_factory=None):
        if core_uid is not None and (type(core_uid) is not int or core_uid != os.geteuid()):
            raise ValueError('core_peer_uid_must_match_runtime')
        self.path=Path(path)
        # Never reap a live or stale socket silently; owned RuntimeDirectory clears
        # on stop, or an operator investigates crash leftovers before restarting.
        if self.path.exists() or self.path.is_symlink(): raise FileExistsError('broker_socket_exists')
        self.server=_Server(str(self.path),_Handler)
        self.server.broker=broker; self.server.school_uid=school_uid; self.server.core_uid=core_uid
        self.server.extraction_preparations=_ExtractionPreparations(broker)
        self.server.delegated_completion = (delegated_factory(self.server.extraction_preparations)
                                            if delegated_factory is not None else None)
        if broker.extraction_capability is None or isinstance(broker.extraction_capability, _ExtractionPreparations):
            broker.extraction_capability=self.server.extraction_preparations
        self.server.material_sources=set();self.server.material_sources_lock=threading.Lock()
        os.chmod(self.path,0o600)
        self.thread=None

    def start(self):
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()

    def stop(self):
        self.server.drain_connections()
        self.server.broker.cancel()
        if self.thread:
            self.server.shutdown(); self.thread.join()
        self.server.server_close();self.path.unlink(missing_ok=True)


class MaterialSourceClient:
    """Native issuer only; one task held by actual gateway->broker->Core EOF."""
    def __init__(self,path,signer,event,materials):
        self.path=str(path);self.signer=signer;self.event=event;self.lock=threading.Lock();self.close_lock=threading.Lock()
        self.connection=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.connection.settimeout(2)
        self.incoming=None
        try:
            self.connection.connect(str(path));self.incoming=self.connection.makefile('rb')
            self._send('material_source',{}, {})
            challenge=self._receive()
            self.challenge=challenge
            payload=dict(challenge=challenge,materials=materials,actions=['read'])
            credential=signer.issue(event,'material_issue',payload)
            self.expires_at=credential['claims']['expires']
            self._send('material_issue',payload,credential)
            self.binding=self._receive()
        except BaseException:
            self.close();raise

    def _send(self,tool,args,credential):
        raw=json.dumps(dict(tool=tool,arguments=args,credential=credential),ensure_ascii=False).encode()+b'\n'
        if len(raw)>MAX_LINE_BYTES:raise ValueError('material_request_too_large')
        self.connection.sendall(raw)

    def _receive(self):
        raw=self.incoming.readline(MAX_LINE_BYTES+1)
        if not raw.endswith(b'\n') or len(raw)>MAX_LINE_BYTES:raise ValueError('material_source_unavailable')
        result=json.loads(raw)
        if not isinstance(result,dict) or result.get('status')!='ok':raise ValueError('material_source_refused')
        return result['data']

    @classmethod
    def c1_asr(cls, path, signer, event, selection):
        """Hold a Core-issued C1 ASR source on the real broker connection."""
        client = cls.__new__(cls)
        client.path=str(path); client.signer=signer; client.event=event
        client.lock=threading.Lock(); client.close_lock=threading.Lock()
        client.connection=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        client.connection.settimeout(2); client.incoming=None
        try:
            client.connection.connect(str(path)); client.incoming=client.connection.makefile('rb')
            client._send('material_source',{}, {})
            client.challenge=client._receive()
            payload=dict(challenge=client.challenge,selection=selection)
            credential=signer.issue(event,'ui26_asr_source_issue',payload)
            client.expires_at=credential['claims']['expires']
            client._send('ui26_asr_issue',payload,credential)
            client.binding=client._receive()
            return client
        except BaseException:
            client.close()
            raise

    def revoke(self,event):
        with self.lock:
            payload={'binding':self.binding}
            self._send('material_revoke',payload,self.signer.issue(event,'material_revoke',payload))
            return self._receive()

    def resolve_transcript(self, transcript_id):
        args=dict(source_binding=self.binding,transcript_id=transcript_id)
        credential=self.signer.issue(self.event,'native_transcript_resolve',args)
        with self.lock:
            self._send('native_transcript_resolve',args,credential)
            result=self._receive()
        if (not isinstance(result,dict) or set(result)!={'transcript_id','expected_revision','preview'}
                or result['transcript_id']!=transcript_id or type(result['expected_revision']) is not int
                or result['expected_revision']<1 or not isinstance(result['preview'],str)):
            raise ValueError('invalid_native_transcript_resolution')
        return result

    def prepare_extraction(self, material, processing_ticket, processing_binding, *, action='dispatch'):
        """Prepare one exact extraction against this held native source."""
        args = dict(source_binding=self.binding, material=material,
                    processing_ticket=processing_ticket, processing_binding=processing_binding)
        if action != 'dispatch': args['action']=action
        credential = self.signer.issue(self.event, 'native_extraction_prepare', args)
        with self.lock:
            self._send('native_extraction_prepare', args, credential)
            result = self._receive()
        if (not isinstance(result, dict) or set(result) != {'handle'} or
                not isinstance(result['handle'], str) or len(result['handle']) != 64):
            raise ValueError('invalid_extraction_preparation')
        return result['handle']

    def manual_issue(self, payload, credential):
        """Forward native signed INPUT unchanged on this source's held session.

        No signing/default consent here. The caller must already have the exact
        authenticated intent and selected evidence; Core verifies both binding
        and source-connection ownership. An uncertain reply is never replayed.
        """
        if (not isinstance(payload,dict) or set(payload)!={'challenge','binding','selection'} or
                payload['challenge']!=self.challenge or payload['binding']!=self.binding or
                not isinstance(credential,dict) or not credential):
            raise PermissionError('current_native_manual_input_required')
        with self.lock:
            self._send('manual_issue',payload,credential)
            result=self._receive()
            if (not isinstance(result,dict) or set(result)!={'ticket','expires_at'} or
                    not isinstance(result['ticket'],str) or not result['ticket'].strip() or
                    type(result['expires_at']) is not int):
                raise ValueError('invalid_manual_source_response')
            return result

    def import_selection(self, confirmation, registry_root, *, processing_host=None):
        # Host-only control on this held source. No public/model schema change.
        packet = dict(confirmation=confirmation, registry_root=str(registry_root), binding=self.binding)
        if processing_host is not None:packet['processing_host']=processing_host
        credential = self.signer.issue(self.event, 'native_selection_import', packet)
        with self.lock:
            self._send('native_selection_import', packet, credential)
            result = self._receive()
        if confirmation['processing_actions']:
            if set(result)!={'native_processing_pending'}:raise ValueError('native_processing_preparation_failed')
            return result
        name = confirmation['request']['operation']
        args = dict(school_selector=confirmation['request']['school_selector'], selector=self.binding['selector'])
        _validate_student_response(name, args, result)
        return result

    def resume_processing(self, approval, event):
        packet=dict(approval=approval,raw_event=event)
        credential=self.signer.issue(event,'native_processing_resume',packet)
        try:
            with self.lock:
                self._send('native_processing_resume',packet,credential)
                result=self._receive()
            name=approval['operation']
            args=dict(school_selector=None,selector=self.binding['selector'])
            _validate_student_response(name,args,result)
            return result
        finally:self.close()  # One completion, including denial/UNKNOWN; never reopen.

    def close(self):
        with self.close_lock:
            connection=getattr(self,'connection',None)
            if connection is not None:
                self.connection=None
                try:connection.shutdown(socket.SHUT_RDWR)
                except OSError:pass
                if self.incoming is not None:self.incoming.close()
                connection.close()
