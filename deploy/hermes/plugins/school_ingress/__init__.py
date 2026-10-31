"""Narrow host-only ingress port, NOT an installed Hermes hook/plugin yet.

The integration host constructs GatewayEvent from verified gateway metadata and
the current upload registry, then wraps THIS request's tool execution in turn().
Neither this module nor its trusted methods are MCP tools. A cross-process host
must implement authenticated event propagation; do not serialize this context
into model arguments or fall back to a previous event on missing metadata.
"""
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class GatewayEvent:
    sender: str
    chat: str
    profile: str
    event_id: str
    text: str
    artifact_ref: str
    selection: object = None


class TrustedSchoolIngress:
    def __init__(self, core_host, *, owner, chat):
        if not owner or not chat: raise ValueError('school_identity_unconfigured')
        self.core_host,self.owner,self.chat=core_host,owner,chat
        self._turn=ContextVar('school_trusted_turn',default=None)

    @contextmanager
    def turn(self,event):
        if (not isinstance(event,GatewayEvent) or event.sender!=self.owner or event.chat!=self.chat
                or event.profile!='secretary-school' or not event.event_id):
            raise ValueError('untrusted_school_event')
        # A turn owns its capability; a child async task cannot keep using a copied
        # context after the enclosing turn closes because the cell is invalidated.
        cell={'active':True,'key':None}
        token=self._turn.set(cell)
        try:
            cell['key']=self.core_host.trusted_enrollment(sender=event.sender,profile=event.profile,
                event_id=event.event_id,text=event.text,artifact_ref=event.artifact_ref,selection=event.selection)
            yield
        finally:
            cell['active']=False
            self._turn.reset(token)

    def enrollment_key(self):
        cell=self._turn.get()
        return cell['key'] if cell and cell['active'] else None


class PrivilegedSchoolCore:
    """Construct only inside the authenticated, Core-user gateway host.

    Explicit host path only: no environment discovery and no worker fallback.
    Never pass this object or socket access to the MCP process.
    """
    def __init__(self, host_socket_path=None):
        from assisthub_core.core_protocol import CoreClient, CoreError
        if not host_socket_path:
            raise CoreError('SERVICE_UNAVAILABLE', 'school_host_socket_unconfigured')
        self._client = CoreClient(host_socket_path)

    def register_artifact(self, **args):
        return self._client.learning_host('register_artifact', args)

    def trusted_enrollment(self, **args):
        return self._client.learning_host('trusted_enrollment', args)

    def skills_release(self, operation, args):
        # Confirmation and release dependencies belong to this privileged host.
        # This method is deliberately absent from the public MCP dispatch table.
        return self._client.skills_release(operation, args)

# Native hooks consume ingress identity; authorization still runs in Hermes.
import base64
import json
import os
from pathlib import Path
import threading
import time

_events={}
_results={}
_events_lock=threading.Lock()
_material_tasks={}
_material_lock=threading.Lock()


def _material_projection():
    """Optional finite host composition; configuration is never a permission."""
    from hermes_cli.config import load_config_readonly
    entry=load_config_readonly().get('mcp_servers',{}).get('multimodal',{})
    if entry.get('enabled') is False or not entry.get('env',{}).get('ASSISTHUB_MULTIMODAL_HOST'):
        return None
    from adapters.multimodal.production import read_json
    projection=read_json(entry['env']['ASSISTHUB_MULTIMODAL_HOST'])
    if projection.get('material_authority_required') is not True:return None
    return projection


def _signed_material_event(record):
    return {k:record[k] for k in ('sender','chat','profile','event_id','text')}


def _media_input_binding(paths):
    import hashlib
    return hashlib.sha256(json.dumps(list(paths),separators=(',',':')).encode()).hexdigest()


class NativeMaterialLease:
    def __init__(self,key,source):self.key=key;self.source=source
    def close(self):
        with _material_lock:
            if _material_tasks.get(self.key) is self:_material_tasks.pop(self.key)
        self.source.close()


def native_material_begin(event,snapshot,*,stop_allowed=False,native_lifecycle=None):
    """Called ONLY by the audited post-admission native patch, not a model hook.

    Each admitted request's held source connection lives exactly through its
    native handler. Config/registration alone cannot construct this lease.
    """
    source=event.source
    if _native_profile(source)!='school':return None
    projection=_material_projection()
    if projection is None:return None
    config=binding()
    if (snapshot['source'] is not source or snapshot['event_id']!=event.message_id or
            snapshot['text']!=event.text or snapshot['internal'] or getattr(event,'internal',False) or
            snapshot['control'] is not True or event.allow_gateway_control is not True or
            source.user_id!=config['SCHOOL_OWNER_ID'] or source.chat_id!=config['SCHOOL_CHAT_ID'] or
            source.message_id!=event.message_id or _native_profile(source)!='school' or
            not _native_platform_allowed(source,config) or
            getattr(event,'_hermes_startup_restore_replay',False)):
        return None  # No native grant; protected MM still refuses this task.
    who=dict(sender=source.user_id,chat=source.chat_id,profile='secretary-school',
             event_id=event.message_id,text=event.text or '')
    if (event.text or '').strip()=='/stop':
        if stop_allowed:native_material_revoke(event)
        return None
    if (not snapshot['paths'] or not (event.text or '').strip() or event.text.lstrip().startswith('/') or
            event.text.startswith('student ')):
        return None
    if (projection.get('owner'),projection.get('chat'))!=(who['sender'],who['chat']):
        raise ValueError('material_projection_identity_mismatch')
    key=_event_key(who)
    with _events_lock:
        expiry,registered=_events.get(key,(0,None))
        if (expiry<=time.time() or registered is None or registered['text']!=snapshot['text'] or
                registered.get('material_input_binding')!=_media_input_binding(snapshot['paths']) or
                len(registered.get('materials',[]))!=len(snapshot['paths'])):
            raise ValueError('native_selected_materials_required')
        refs=registered['materials']
    from adapters.secretary_school.broker import MaterialSourceClient
    with _material_lock:
        if key in _material_tasks:raise ValueError('native_material_task_duplicate')
        current=MaterialSourceClient(config['SCHOOL_BROKER_SOCKET'],signer(),who,refs)
        lease=NativeMaterialLease(key,current)
        from gateway.session_identity import identity_of
        import socket
        identity = identity_of(source)
        if identity is None:
            current.close(); raise ValueError('canonical_identity_required')
        lease.native_binding=(source.user_id,source.chat_id,identity.runtime_profile,
            identity.transport_profile,source.platform.value)
        lease.native_host=socket.gethostname()
        lease.native_lifecycle=native_lifecycle
        _material_tasks[key]=lease
        return lease


async def native_selection_dispatch(event, snapshot, *, native_lifecycle=None):
    """Post-admission native capture + existing slash_confirm one-shot lifecycle.

    No model/tool arguments enter here. Pending confirmation retains no source
    lease/signature, except an explicitly suspended PROCESSING invocation. A
    selection reply must carry one selected original again.
    """
    from adapters.secretary_school.school_commands import parse_command
    parsed=parse_command(event.text)
    initial=parsed is not None and parsed[0] in ('import_student_manual','import_student_document')
    answering=(event.text or '').startswith(('school select ','school cancel ','school process '))
    if not initial and not answering:return None
    if _material_projection() is None:return None
    import asyncio
    import socket
    from gateway.session_identity import identity_of
    from tools import slash_confirm
    _native_pending_cleanup(slash_confirm)
    from adapters.capability_contracts import MaterialRef
    from adapters.secretary_school.broker import MaterialSourceClient
    from adapters.secretary_school import native_selection as bridge
    config=binding();source=event.source;identity=identity_of(source)
    if (snapshot['source'] is not source or snapshot['event_id']!=event.message_id or
            snapshot['text']!=event.text or snapshot['internal'] or getattr(event,'internal',False) or
            snapshot['control'] is not True or event.allow_gateway_control is not True or
            identity is None or identity.runtime_profile!='school' or source.profile!='school' or
            source.user_id!=config['SCHOOL_OWNER_ID'] or source.chat_id!=config['SCHOOL_CHAT_ID'] or
            source.message_id!=event.message_id or not _native_platform_allowed(source,config) or
            getattr(event,'_hermes_startup_restore_replay',False)):
        return 'Student refused; current native selection required.'
    native_binding=(source.user_id,source.chat_id,identity.runtime_profile,
        identity.transport_profile,source.platform.value)
    # Single canonical native identity owns pending requests, including transport.
    key='school-selection:'+json.dumps(native_binding,separators=(',',':'))
    host=socket.gethostname()
    who=dict(sender=source.user_id,chat=source.chat_id,profile='secretary-school',
        event_id=event.message_id,text=event.text)
    with _material_lock:
        active=any(getattr(lease,'native_only',False) and
            getattr(lease,'native_binding',None)==native_binding and
            not getattr(lease,'suspended',False) for lease in _material_tasks.values())
    if active:
        native_selection_invalidate(event)
        return 'Student refused; native invocation is busy or requires reconciliation.'
    if answering:
        pending=slash_confirm.get_pending(key)
        if pending is None:return 'Student refused; no current selection request.'
        nonce=pending['confirm_id']
        if event.text=='school cancel '+nonce:
            slash_confirm.clear(key)
            if isinstance(pending['handler'],NativeProcessingPending):pending['handler'].close()
            return 'Student selection cancelled.'
        prefix='school process ' if pending['command']=='school-processing' else 'school select '
        if not event.text.startswith(prefix+nonce+' '):
            return 'Student refused; selection request mismatch.'
        # Resolve supplies the exact raw event ONLY through this admitted capture.
        # Generic /approve, chat yes, model booleans and direct card callbacks do
        # not carry this capture and cannot authorize the handler.
        token=_native_selection_capture.set((event,snapshot,native_binding,host,who))
        try:
            result=await slash_confirm.resolve(key,nonce,
                'native-processing' if pending['command']=='school-processing' else 'native-selected-original')
            return result or 'Student refused; expired or already answered.'
        finally:_native_selection_capture.reset(token)
    native_selection_invalidate(event)
    if len(snapshot['paths'])!=1:
        return 'Student needs_authorization; attach exactly one original and request selection.'
    if event.text.startswith('/'):
        return 'Student refused; explicit native Student intent required.'
    try:
        registry=_material_registry(config)
        with _events_lock:
            registered=_events.get(_event_key(who),(0,{}))[1]
            fetched_at=registered.get('media_fetched_at')
        fetched_at=fetched_at or __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()
        refs=_register_media(snapshot['paths'],who,config,fetched_at)
        if len(refs)!=1:raise PermissionError('one_original_required')
        material=MaterialRef.from_dict(refs[0])
        current=MaterialSourceClient(config['SCHOOL_BROKER_SOCKET'],signer(),who,refs)
        lease=NativeMaterialLease(_event_key(who),current)
        lease.native_only=True
        lease.native_binding=native_binding
        with _material_lock:
            if lease.key in _material_tasks:
                current.close()
                raise PermissionError('duplicate_native_selection')
            _material_tasks[lease.key]=lease
        try:items=await asyncio.to_thread(bridge.read_current,current,material,registry,config['SCHOOL_BROKER_SOCKET'])
        finally:lease.close()
        pending=bridge.request(event=who,material=material,items=items,operation=parsed[0],
            school_selector=parsed[1]['school_selector'],native_binding=native_binding,host=host)
    except Exception:
        return 'Student needs_authorization; current locally readable original required.'
    async def confirmed(choice):
        capture=_native_selection_capture.get()
        if choice!='native-selected-original' or capture is None:
            return 'Student refused; authenticated native selection reply required.'
        reply_event,reply_snapshot,reply_binding,reply_host,reply_who=capture
        if len(reply_snapshot['paths'])!=1:
            return 'Student needs_authorization; reattach the selected original.'
        lease=None
        transferred=False
        try:
            # Current native attachment registration, NEVER a prior turn/lease.
            with _events_lock:
                expires,registered=_events.get(_event_key(reply_who),(0,None))
                if (expires<=time.time() or registered is None or
                        registered.get('material_input_binding')!=_media_input_binding(reply_snapshot['paths'])):
                    raise PermissionError('current_native_attachment_required')
                fetched_at=registered['media_fetched_at']
            refs=_register_media(reply_snapshot['paths'],reply_who,config,fetched_at)
            if len(refs)!=1:raise PermissionError('one_original_required')
            material=MaterialRef.from_dict(refs[0])
            current=MaterialSourceClient(config['SCHOOL_BROKER_SOCKET'],signer(),reply_who,refs)
            lease=NativeMaterialLease(_event_key(reply_who),current)
            lease.native_only=True
            lease.native_binding=reply_binding
            with _material_lock:
                if lease.key in _material_tasks:raise PermissionError('duplicate_native_selection')
                _material_tasks[lease.key]=lease
            items=await asyncio.to_thread(bridge.read_current,current,material,registry,config['SCHOOL_BROKER_SOCKET'])
            proof=bridge.reply(pending,event=reply_who,material=material,items=items,
                native_binding=reply_binding,host=reply_host)
            # Claim is already removed by native resolve before any effect. A
            # timeout/cancel/EOF after this point is UNKNOWN, never auto-retried.
            lease.in_import=True
            try:
                if proof['processing_actions']:
                    projection=_material_projection()
                    if not projection.get('mm_control_root'):
                        raise PermissionError('native_processing_lifecycle_unconfigured')
                    prepared=await asyncio.to_thread(current.import_selection,proof,registry.root,
                        processing_host={'mm_control_root':projection['mm_control_root']})
                    approval=prepared['native_processing_pending']
                    owned=NativeProcessingPending(key,lease,approval,reply_who,native_lifecycle)
                    lease.suspended=True
                    slash_confirm.register(key,approval['nonce'],'school-processing',owned)
                    owned.arm()
                    transferred=True
                    return owned.prompt()
                projection=_material_projection()
                if projection.get('mm_control_root'):
                    receipt=await asyncio.to_thread(current.import_selection,proof,registry.root,
                        processing_host={'mm_control_root':projection['mm_control_root']})
                else:receipt=await asyncio.to_thread(current.import_selection,proof,registry.root)
            except Exception:return 'Student unknown; reconcile original intent; no automatic retry.'
            return json.dumps(dict(native_reply=reply_who,request_nonce=pending['request_nonce'],
                receipt=receipt),ensure_ascii=False)
        except Exception:
            return 'Student refused; selected source or confirmation changed.'
        finally:
            if lease is not None and not transferred:lease.close()
    slash_confirm.register(key,pending['request_nonce'],'school-selection',confirmed)
    return bridge.prompt(pending)


def _native_pending_cleanup(manager):
    """Attach disposal to the existing manager's actual removal lifecycle."""
    if getattr(manager,'_school_processing_cleanup',False):return
    register,clear,stale,resolve=manager.register,manager.clear,manager.clear_if_stale,manager.resolve
    def owned(entry):
        handler=entry and entry['handler']
        return handler if isinstance(handler,NativeProcessingPending) else None
    def register_owned(key,*args,**kwargs):
        with manager._lock:
            previous=owned(manager.get_pending(key))
            result=register(key,*args,**kwargs)
        if previous is not None:previous.close()
        return result
    def clear_owned(key):
        with manager._lock:
            previous=owned(manager.get_pending(key))
            result=clear(key)
        if previous is not None:previous.close()
        return result
    def stale_owned(key,*args,**kwargs):
        with manager._lock:
            previous=owned(manager.get_pending(key))
            result=stale(key,*args,**kwargs)
        if result and previous is not None:previous.close()
        return result
    async def resolve_owned(key,*args,**kwargs):
        previous=owned(manager.get_pending(key))
        try:return await resolve(key,*args,**kwargs)
        finally:
            if previous is not None and owned(manager.get_pending(key)) is not previous:previous.close()
    manager.register,manager.clear=register_owned,clear_owned
    manager.clear_if_stale,manager.resolve=stale_owned,resolve_owned
    manager._school_processing_cleanup=True


class NativeProcessingPending:
    """Existing native pending manager owns this one private live continuation.

    No state serializer, model schema, snapshot restoration or alternate ledger.
    Dropping/replacing the native handler closes its source, including stale
    resolve and framework clear paths which never call the handler.
    """
    def __init__(self,key,lease,approval,source_event,lifecycle):
        self.key,self.lease,self.approval,self.source_event=key,lease,approval,source_event
        self.timer=None
        self.closed=False
        self.ended=threading.Event()
        self.lifecycle=lifecycle
        if not callable(lifecycle):raise PermissionError('native_invocation_lifecycle_required')
        self.deadline=time.monotonic()+max(0,min(approval['expires'],lease.source.expires_at)-time.time())

    def close(self):
        if not self.closed:
            self.closed=True
            self.ended.set()
            self.lease.close()

    def __del__(self):
        self.close()

    def arm(self):
        import weakref
        ref=weakref.ref(self)
        def observe_lifetime():
            # Finite observer of THIS owned pending invocation, not a service or
            # a model monitor. It exits on manager removal, completion or TTL.
            from tools import slash_confirm
            while True:
                owned=ref()
                if owned is None:return
                if owned.ended.is_set():return
                remaining=owned.deadline-time.monotonic()
                try:
                    import select
                    connection=owned.lease.source.connection
                    current=(not owned.closed and remaining>0 and time.time()<owned.approval['expires'] and
                        connection is not None and not select.select([connection],[],[],0)[0] and
                        owned.lifecycle() is True)
                except Exception:current=False
                if not current:
                    if owned.ended.is_set():return
                    pending=slash_confirm.get_pending(owned.key)
                    if pending is not None and pending['handler'] is owned:slash_confirm.clear(owned.key)
                    owned.close()
                    return
                ended=owned.ended
                del owned
                if ended.wait(min(.05,remaining)):return
        self.timer=threading.Thread(target=observe_lifetime,name='native-pending-lifetime',daemon=True)
        self.timer.start()

    def prompt(self):
        return ('PROCESSING pending: 同一次原生调用已暂停，尚未导入。\n'+
            json.dumps(self.approval,ensure_ascii=False,sort_keys=True)+'\n'+
            '只批准以上来源、已选证据、操作、options 与 actions；不批准 OCR 或外部发送。\n'+
            '回复 school process '+self.approval['nonce']+' '+','.join(self.approval['allowed_actions'])+
            '；取消 school cancel '+self.approval['nonce']+'。到期自动关闭，不延长原来源/票据。')

    async def __call__(self,choice):
        import asyncio
        try:
            capture=_native_selection_capture.get()
            if choice!='native-processing' or capture is None:
                return 'Student refused; authenticated native processing reply required.'
            event,snapshot,native_binding,host,who=capture
            approval=self.approval
            if (self.closed or time.time()>=min(approval['expires'],self.lease.source.expires_at) or
                    time.monotonic()>=self.deadline or snapshot['paths'] or
                    list(native_binding)!=approval['native_binding'] or host!=approval['host'] or
                    who['event_id']==self.source_event['event_id'] or
                    any(who[k]!=self.source_event[k] for k in ('sender','chat','profile')) or
                    who['text']!='school process '+approval['nonce']+' '+','.join(approval['allowed_actions'])):
                return 'Student refused; processing approval changed or expired.'
            with _events_lock:
                expires,registered=_events.get(_event_key(who),(0,None))
                if expires<=time.time() or registered is None or registered['text']!=who['text']:
                    return 'Student refused; current native processing capture required.'
            self.lease.suspended=False
            self.lease.in_import=True
            try:receipt=await asyncio.to_thread(self.lease.source.resume_processing,approval,who)
            except Exception:return 'Student unknown; reconcile original intent; no automatic retry.'
            if receipt.get('status')=='unknown':
                return 'Student unknown; reconcile original intent; no automatic retry.'
            return json.dumps(dict(native_reply=who,source_reply=self.source_event,
                request_nonce=approval['nonce'],receipt=receipt),ensure_ascii=False)
        finally:self.close()


class NativeASRProcessingPending(NativeProcessingPending):
    """One native original and one independently approved MM operation.

    Proofs are produced only within the native selection capture; this object
    does not itself install a model hook or persist the source/approval.
    """
    def __init__(self, key, lease, source_event, material, options, jobs, host_ref,
                 native_binding, host, lifecycle, transcript_choice=None):
        from copy import deepcopy
        from uuid import uuid4
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.production import MMJobStore
        from adapters.multimodal.asr import _options
        from adapters.multimodal.service import processing_binding
        if (not isinstance(jobs, MMJobStore) or lease.source.connection is None or
                source_event != lease.source.event or not isinstance(options,dict) or
                not _options(options) or not isinstance(host_ref,str) or not host_ref.strip()):
            raise PermissionError('native_asr_source_required')
        if '_transcript_target' in options:
            raise PermissionError('native_transcript_target_untrusted')
        choice=deepcopy(transcript_choice)
        if choice is not None:
            if (not isinstance(choice,dict) or choice.get('mode') not in ('new','existing') or
                    set(choice)!=({'mode'} if choice.get('mode')=='new' else {'mode','transcript_id'}) or
                    (choice['mode']=='existing' and (not isinstance(choice['transcript_id'],str) or not choice['transcript_id'].strip()))):
                raise PermissionError('native_transcript_choice_required')
        ref = MaterialRef.from_dict(material); ref.validate()
        status = jobs.guard.status()
        if status['state'] != 'READY' or status['authority_state'] != 'current':
            raise PermissionError('native_mm_host_required')
        attempt = options.get('job_ref') or 'native-asr:'+uuid4().hex
        if 'job_ref' in options:
            import re
            if not re.fullmatch(r'native-asr:[0-9a-f]{32}',attempt):
                raise PermissionError('native_asr_attempt_required')
        target=None; target_description=None
        if 'job_ref' in options:
            with jobs.operation(attempt_id=attempt,kind='resume'):
                saved=jobs.load(attempt)
            if saved is None: raise PermissionError('native_asr_attempt_required')
            origin=saved[1].get('processing_binding',{});principal=origin.get('principal',{})
            from adapters.multimodal.production import same_native_original_audio
            if (saved[0].attempt_id!=attempt or not same_native_original_audio(saved[1].get('material_ref'),ref) or
                    any(principal.get(k)!=v for k,v in (('owner',lease.source.binding['owner']),
                        ('chat',lease.source.binding['chat']),('profile',lease.source.binding['profile']),('host',host_ref)))):
                raise PermissionError('native_asr_attempt_mismatch')
            target=deepcopy(saved[1].get('approved_transcript_target'))
            if target is not None:
                if (not isinstance(target,dict) or set(target)!={'mode','transcript_id','expected_revision'} or
                        target['mode'] not in ('new','existing') or
                        (choice is not None and (choice['mode']!=target['mode'] or
                         (choice['mode']=='existing' and choice['transcript_id']!=target['transcript_id'])))):
                    raise PermissionError('native_transcript_target_mismatch')
                choice={'mode':target['mode']}
                if target['mode']=='existing':choice['transcript_id']=target['transcript_id']
                target_description='先前确认的会议转录'
            elif choice is not None:raise PermissionError('native_transcript_target_mismatch')
        elif choice is not None and choice['mode']=='existing':
            resolved=lease.source.resolve_transcript(choice['transcript_id'])
            target=dict(mode='existing',transcript_id=resolved['transcript_id'],expected_revision=resolved['expected_revision'])
            target_description='已有会议转录：'+(resolved['preview'] or '（空转录）')
        elif choice is not None:
            target_description='新建会议转录'
        native = lease.source.binding
        identity = dict(owner_ref=native['owner'],chat_id=native['chat'],profile_ref=native['profile'],
                        host_ref=host_ref,task_ref=native['task'],attempt_id=attempt)
        args = dict(material_ref=deepcopy(material), options=deepcopy(options))
        binding = processing_binding(identity, ref, 'transcribe_audio', args, attempt, status['store_epoch'])
        approval = dict(nonce=uuid4().hex, expires=min(int(time.time())+300, lease.source.expires_at),
            native_binding=list(native_binding),host=host,binding=binding,arguments=args,
            allowed_actions=(['resume','release'] if 'job_ref' in options else ['dispatch','resume','release']))
        super().__init__(key,lease,approval,deepcopy(source_event),lifecycle)
        self.jobs, self.claimed = jobs, False
        self.transcript_choice,self.transcript_target,self.target_description=choice,target,target_description
        self.host_ref,self.store_epoch=host_ref,status['store_epoch']

    def issue(self, choice):
        from copy import deepcopy
        from uuid import uuid4
        from adapters.multimodal.production import ProcessingBrokerAuthority
        capture = _native_selection_capture.get()
        if choice != 'native-processing' or capture is None or self.claimed:
            raise PermissionError('native_processing_approval_required')
        event,snapshot,native_binding,host,who = capture
        approval = self.approval
        if (self.closed or time.time() >= min(approval['expires'],self.lease.source.expires_at) or
                time.monotonic() >= self.deadline or self.lifecycle() is not True or
                snapshot.get('paths') or list(native_binding) != approval['native_binding'] or host != approval['host'] or
                who['event_id'] == self.source_event['event_id'] or
                any(who[k] != self.source_event[k] for k in ('sender','chat','profile')) or
                who['text'] != 'school process '+approval['nonce']+' '+','.join(approval['allowed_actions'])):
            raise PermissionError('native_processing_reply_mismatch')
        with _events_lock:
            expires,registered = _events.get(_event_key(who),(0,None))
            if expires <= time.time() or registered is None or registered.get('text') != who['text']:
                raise PermissionError('current_native_processing_required')
        self.claimed = True
        binding = deepcopy(approval['binding']); args = deepcopy(approval['arguments'])
        if self.transcript_choice is not None:
            target=deepcopy(self.transcript_target)
            if target is None:
                if self.transcript_choice['mode']!='new':raise PermissionError('native_transcript_target_required')
                target=dict(mode='new',transcript_id='meeting:'+uuid4().hex,expected_revision=0)
                self.transcript_target=deepcopy(target)
            args['options']['_transcript_target']=target
            from adapters.capability_contracts import MaterialRef
            from adapters.multimodal.service import processing_binding
            binding=processing_binding(dict(owner_ref=binding['principal']['owner'],chat_id=binding['principal']['chat'],
                profile_ref=binding['principal']['profile'],host_ref=binding['principal']['host'],task_ref=binding['principal']['task']),
                MaterialRef.from_dict(args['material_ref']),'transcribe_audio',args,binding['attempt_id'],binding['store_epoch'])
            approval['binding']=deepcopy(binding);approval['arguments']=deepcopy(args)
        self.jobs.guard.assert_epoch(binding['store_epoch'],ready=True)
        action='resume' if 'job_ref' in args['options'] else 'dispatch'
        if action == 'dispatch': self.jobs.guard.authorize_attempt(binding['attempt_id'])
        payload = dict(binding=binding,allowed_actions=deepcopy(approval['allowed_actions']),
            consent=dict(kind='explicit_processing_approval',event_id=who['event_id'],action='transcribe_audio'))
        signer = self.lease.source.signer
        envelope = dict(payload=payload,credential=signer.issue(who,'processing_issue',payload))
        grant = ProcessingBrokerAuthority(self.lease.source.path).begin(envelope,binding=binding)
        handle = self.lease.source.prepare_extraction(args['material_ref'],grant['ticket'],binding,action=action)
        read = dict(binding=self.lease.source.binding,material=args['material_ref'],action='read',
                    tool='transcribe_audio',arguments=args)
        preparation=dict(source_binding=self.lease.source.binding,material=args['material_ref'],
            processing_ticket=grant['ticket'],processing_binding=binding)
        if action == 'resume': preparation['action']='resume'
        return dict(handle=handle,preparation=preparation,
            read_envelope=dict(payload=read,credential=signer.issue(self.source_event,'material_read',read)),
            processing_envelope=dict(payload=payload,credential=signer.issue(who,'processing_issue',payload)))

    async def __call__(self, choice):
        import asyncio
        try:
            # Stop the idle EOF observer before this handler performs source
            # RPC; the broker and MM fences continue to check that source.
            self.ended.set()
            proof = self.issue(choice)
            result = await asyncio.to_thread(_native_asr_stdio, proof, self.approval['arguments'])
            if self.transcript_target is not None and isinstance(result,dict) and result.get('status')=='ok':
                receipt=result.get('data',{}).get('capability_result',{}).get('data',{}).get('transcript_receipt')
                if (not isinstance(receipt,dict) or set(receipt)!={'outcome','transcript_id','revision'}
                        or receipt['outcome'] not in ('saved','replayed')
                        or receipt['transcript_id']!=self.transcript_target['transcript_id']):
                    raise ValueError('native_transcript_receipt_invalid')
                return json.dumps(dict(status='ok',transcript_id=receipt['transcript_id'],
                    message='会议转录已保存，可在会议中打开。'),ensure_ascii=False)
            return json.dumps(result,ensure_ascii=False)
        except Exception:
            # The only exposed identifier is the host-generated durable attempt;
            # source tickets, proof envelopes and signer never leave the host.
            return json.dumps(dict(status='unknown',job_ref=self.approval['binding']['attempt_id'],
                message='Reconcile this original attempt; no automatic retry.'),ensure_ascii=False)
        finally:
            self.close()

    def prompt(self):
        action = ('重新核对原任务状态，不会重新发送音频。' if 'job_ref' in self.approval['arguments']['options']
                  else '转写将使用所选原件和以下选项，并向配置的处理服务发送音频。')
        return ('PROCESSING pending: '+action+'\n'+
            (('输出目标：'+self.target_description+'\n') if self.target_description else '')+
            json.dumps(dict(material=self.approval['arguments']['material_ref'],
                options=self.approval['arguments']['options']),ensure_ascii=False,sort_keys=True)+'\n'+
            '回复 school process '+self.approval['nonce']+' '+','.join(self.approval['allowed_actions'])+'；取消 school cancel '+self.approval['nonce']+'。')


def _native_asr_stdio(proof, arguments):
    """Execute the selected local MCP runtime once; never replay an uncertain call."""
    import subprocess,sys
    from hermes_cli.config import load_config_readonly
    entry = load_config_readonly().get('mcp_servers',{}).get('multimodal',{})
    environment = entry.get('env')
    if entry.get('enabled') is False or not isinstance(environment,dict):
        raise PermissionError('native_mcp_unconfigured')
    env = dict(os.environ)
    if any(not isinstance(k,str) or not isinstance(v,str) for k,v in environment.items()):
        raise ValueError('native_mcp_environment_invalid')
    env.update(environment)
    actual_arguments=dict(arguments,_native_extraction=proof)
    target=arguments.get('options',{}).get('_transcript_target')
    if target is not None:
        actual_arguments['_native_completion']={k:target[k] for k in ('transcript_id','expected_revision')}
    request = dict(jsonrpc='2.0',id='native-asr',method='tools/call',
        params=dict(name='transcribe_audio',arguments=actual_arguments))
    result = subprocess.run([sys.executable,'-B','-m','adapters.multimodal.mcp_server'],
        input=json.dumps(request,ensure_ascii=False)+'\n',text=True,capture_output=True,env=env,cwd='/',timeout=700)
    if result.returncode != 0: raise RuntimeError('native_mcp_outcome_unknown')
    response=json.loads(result.stdout)
    if response.get('id') != 'native-asr':raise ValueError('native_mcp_response_invalid')
    return json.loads(response['result']['content'][0]['text'])


def native_selection_invalidate(event):
    """Close only the matching native identity's suspended request on gates."""
    from gateway.session_identity import identity_of
    from tools import slash_confirm
    identity=identity_of(event.source)
    if identity is None:return
    source=event.source
    native_binding=(source.user_id,source.chat_id,identity.runtime_profile,identity.transport_profile,source.platform.value)
    key='school-selection:'+json.dumps(native_binding,separators=(',',':'))
    pending=slash_confirm.get_pending(key)
    if pending is not None:
        handler=pending['handler']
        slash_confirm.clear(key)
        if isinstance(handler,NativeProcessingPending):handler.close()
    with _material_lock:
        leases=[lease for lease in _material_tasks.values() if
            getattr(lease,'native_only',False) and getattr(lease,'native_binding',None)==native_binding]
    for lease in leases:lease.close()


_native_selection_capture=ContextVar('school_native_selection_capture',default=None)


def native_material_revoke(event):
    """Synchronous current revoke before the native stop observer can await."""
    source=event.source;config=binding()
    if (_native_profile(source)!='school' or not _native_platform_allowed(source,config) or
            source.user_id!=config['SCHOOL_OWNER_ID'] or source.chat_id!=config['SCHOOL_CHAT_ID'] or
            source.message_id!=event.message_id or getattr(event,'internal',False) or
            event.allow_gateway_control is not True or (event.text or '').strip()!='/stop'):
        raise ValueError('native_material_stop_required')
    stop=dict(sender=source.user_id,chat=source.chat_id,profile='secretary-school',event_id=event.message_id,text=event.text)
    try:
        from gateway.session_identity import identity_of
        from tools import slash_confirm
        identity=identity_of(source)
        pending_key='school-selection:'+json.dumps((source.user_id,source.chat_id,
            identity.runtime_profile,identity.transport_profile,source.platform.value),separators=(',',':'))
        slash_confirm.clear(pending_key)
    except ImportError:pass
    with _material_lock:
        leases=[v for k,v in _material_tasks.items() if k[:3]==_event_key(stop)[:3]]
        for lease in leases:_material_tasks.pop(lease.key,None)
    failure=None
    for lease in leases:
        try:
            if getattr(lease,'in_import',False):lease.source.close()
            else:lease.source.revoke(stop)
        except Exception as exc:
            # One lost control channel cannot leave the other task grants live.
            if failure is None:failure=exc
        finally:lease.source.close()
    if failure is not None:
        # Keep native /stop cancellation usable. No successful authority receipt
        # is invented: reachable tasks were revoked, every held source is closed,
        # and a lost host/control channel fails current checks or expires on EOF.
        import logging
        logging.getLogger(__name__).warning('material stop control unavailable; all source connections closed')


@dataclass(frozen=True)
class StudentTerminalOutcome:
    """Process-local terminal receipt; never admission or a durable replay ledger."""
    state: str
    operation: str
    args_json: str
    event_binding: tuple
    receipt: object = None


def _student_binding(event):
    source=event.source
    return (source.user_id,source.chat_id,'secretary-school',event.message_id,event.text,
            getattr(source.platform,'value',None),source.message_id,_native_profile(source))


def _register_student_event(event,record):
    # This pre-auth hook records identity ONLY, including attachments for refusal.
    # No file read/registration, signing, broker call or authority is inferred here.
    key=_event_key(record);now=time.time()
    record=dict(record,student_binding=_student_binding(event),
                student_media=bool(event.media_urls or getattr(event,'media_types',None)))
    from adapters.secretary_school.school_commands import parse_command
    parsed=parse_command(event.text)
    if parsed and parsed[0] in ('import_student_manual','import_student_document'):
        # c075 MessageEvent has paths/raw metadata, but no authenticated CURRENT
        # selected-source handle. These are diagnostics, never model authority.
        # A selector in the canonical text cannot recover a previous task lease.
        record['student_capability_gap']='native_current_selected_source_unavailable'
    with _events_lock:
        for old_key,(expiry,_) in list(_events.items()):
            if expiry<=now and not isinstance(_results.get(old_key),StudentTerminalOutcome):
                _events.pop(old_key,None);_results.pop(old_key,None)
        old=_events.get(key)
        if old is not None and old[1]!=record:raise ValueError('native_event_conflict')
        if key not in _events and len(_events)>=128:raise ValueError('turn_registry_full')
        _events[key]=(now+300,record)


async def _student_terminal(native_event):
    from adapters.secretary_school.school_commands import parse_command,STUDENT_NATIVE_COMMANDS,STUDENT_INPUT_COMMANDS
    from adapters.secretary_school.turn_auth import canonical
    import asyncio
    parsed=parse_command(getattr(native_event,'text',None))
    operation,args=parsed if parsed else ('',{})
    args_json=canonical(args).decode()
    event_binding=()
    try:
        config=binding();source=native_event.source
        event_binding=_student_binding(native_event)
        who=session_identity()
        if (parsed is None or operation not in STUDENT_NATIVE_COMMANDS or
                not native_event.text.startswith('student ') or getattr(native_event,'internal',False) or
                native_event.allow_gateway_control is not True or
                not _native_platform_allowed(source,config) or event_binding[7]!='school' or
                source.profile!='school' or source.user_id!=config['SCHOOL_OWNER_ID'] or
                source.chat_id!=config['SCHOOL_CHAT_ID'] or not isinstance(native_event.message_id,str) or
                not native_event.message_id or source.message_id!=native_event.message_id or
                _event_key(who)!=event_binding[:4]):
            raise ValueError('student_binding_invalid')
        key=_event_key(who)
        with _events_lock:
            expiry,registered=_events.get(key,(0,None))
            if (expiry<=time.time() or registered is None or
                    registered.get('student_binding')!=event_binding or registered.get('student_media') or
                    registered['text']!=native_event.text or native_event.media_urls or native_event.media_types):
                raise ValueError('current_native_student_required')
            previous=_results.get(key)
            if previous is not None:
                if (type(previous) is StudentTerminalOutcome and previous.event_binding==event_binding and
                        previous.operation==operation and previous.args_json==args_json):return previous
                raise ValueError('student_claim_conflict')
            if registered.get('student_capability_gap'):
                # No broker invocation has occurred: this is a definite refusal,
                # unlike transport loss after a claimed effect. No receipt/data.
                terminal=StudentTerminalOutcome('refused',operation,args_json,event_binding)
                _results[key]=terminal
                return terminal
            # Claim synchronously before signing/awaiting. Timeout/cancellation keeps it unknown.
            unknown=StudentTerminalOutcome('unknown',operation,args_json,event_binding)
            _results[key]=unknown
            signed_event={k:registered[k] for k in ('sender','chat','profile','event_id','text')}
    except Exception:
        return StudentTerminalOutcome('refused',operation,args_json,event_binding)
    try:
        from adapters.secretary_school.broker import BrokerClient,_validate_student_response
        credential=signer().issue(signed_event,operation,args)
        receipt=await asyncio.wait_for(BrokerClient(config['SCHOOL_BROKER_SOCKET'],timeout=2).call(
            operation,args,credential),timeout=2)
        _validate_student_response(operation,args,receipt)
        # A transport/unconfigured or generic failure response cannot prove that
        # a downstream send/write did not occur. Only typed business refusals
        # or actual success receipts establish a confirmed result after claim.
        if receipt.get('status') in ('failed','unavailable'):
            return unknown
        # Partial intake has verified durable observations but unresolved work.
        # Retain its receipts while preserving the native no-retry claim.
        state=('unknown' if operation in STUDENT_INPUT_COMMANDS and receipt.get('status') in ('partial','unknown') else
               'refused' if receipt.get('applied') is False else 'completed')
        terminal=StudentTerminalOutcome(state,operation,args_json,event_binding,receipt)
        with _events_lock:
            if _results.get(key) is unknown:_results[key]=terminal
            return _results[key]
    except asyncio.CancelledError:
        raise  # Claim remains unknown; cancellation does not undo a broker effect.
    except Exception:
        return unknown


def binding():
    from agent.secret_scope import get_secret, is_multiplex_active
    if is_multiplex_active() or os.environ.get('HERMES_GATEWAY_PROFILES') or os.environ.get('HERMES_PROFILES'):
        raise ValueError('multiplex_school_forbidden')
    return {key:get_secret(key) for key in ('SCHOOL_OWNER_ID','SCHOOL_CHAT_ID','SCHOOL_TURN_KEY_FILE','SCHOOL_BROKER_SOCKET')}


def _wecom_owner_dm(sender,chat,chat_type,config):
    from agent.secret_scope import get_secret
    owner=get_secret('ASSISTHUB_WECOM_OWNER_USERID')
    if (not owner or sender!=owner or config['SCHOOL_OWNER_ID']!=owner or
            not chat or chat!=config['SCHOOL_CHAT_ID'] or chat_type!='dm'):
        raise ValueError('wecom_school_owner_dm_required')


def _native_platform_allowed(source,config):
    platform=getattr(getattr(source,'platform',None),'value',None)
    if platform=='wecom':
        _wecom_owner_dm(source.user_id,source.chat_id,getattr(source,'chat_type',None),config)
    return platform in ('feishu','lark','wecom')


def session_identity():
    # get_session_env has ambient fallback: require an engaged session first.
    from gateway import session_context
    if not session_context.session_context_engaged():
        raise ValueError('actual_session_required')
    # Read only ContextVars: get_session_env itself falls back to os.environ.
    def get(name):
        value=session_context._VAR_MAP[name].get()
        if value is session_context._UNSET: raise ValueError('task_session_required')
        return value
    platform=get('HERMES_SESSION_PLATFORM')
    if platform not in ('feishu','lark','wecom') or get('HERMES_SESSION_PROFILE')!='school':
        raise ValueError('school_gateway_required')
    if platform=='wecom':
        _wecom_owner_dm(get('HERMES_SESSION_USER_ID'),get('HERMES_SESSION_CHAT_ID'),
                        get('HERMES_SESSION_CHAT_TYPE'),binding())
    return dict(sender=get('HERMES_SESSION_USER_ID'),chat=get('HERMES_SESSION_CHAT_ID'),
                profile='secretary-school',event_id=get('HERMES_SESSION_MESSAGE_ID'))


def signer():
    from adapters.secretary_school.turn_auth import TurnSigner, load_key
    config=binding()
    return TurnSigner(load_key(config['SCHOOL_TURN_KEY_FILE']), owner=config['SCHOOL_OWNER_ID'],chat=config['SCHOOL_CHAT_ID'])


def _event_key(identity):
    return tuple(identity[k] for k in ('sender','chat','profile','event_id'))


def _native_profile(source):
    from gateway.session_identity import identity_of
    native=identity_of(source)
    if native is None:raise ValueError('canonical_identity_required')
    return native.runtime_profile


def _material_registry(config):
    # The gateway does not inherit MCP child env. Read only its configured,
    # nonsecret host projection path, never the provider env/key.
    from hermes_cli.config import load_config_readonly
    from adapters.multimodal.production import load_ingress_registry
    entry = load_config_readonly().get('mcp_servers', {}).get('multimodal', {})
    if entry.get('enabled') is False: raise ValueError('multimodal_disabled')
    return load_ingress_registry(entry['env']['ASSISTHUB_MULTIMODAL_HOST'],
        owner=config['SCHOOL_OWNER_ID'],chat=config['SCHOOL_CHAT_ID'])


def _multimodal_outbound_active(config):
    # Optional media must never prevent the native gateway from handling a turn.
    try:
        from hermes_cli.config import load_config_readonly
        from adapters.multimodal.production import is_ingress_outbound_active
        entry = load_config_readonly().get('mcp_servers', {}).get('multimodal', {})
        if entry.get('enabled') is False: return False
        return is_ingress_outbound_active(entry['env']['ASSISTHUB_MULTIMODAL_HOST'],
            owner=config['SCHOOL_OWNER_ID'],chat=config['SCHOOL_CHAT_ID'])
    except Exception:
        return False


_MEDIA_TYPES = {'.png':('image/png','image'),'.jpg':('image/jpeg','image'),'.jpeg':('image/jpeg','image'),
    '.webp':('image/webp','image'),'.gif':('image/gif','image'),'.wav':('audio/wav','audio'),
    '.mp3':('audio/mpeg','audio'),'.m4a':('audio/mp4','audio'),'.ogg':('audio/ogg','audio'),
    '.opus':('audio/ogg','audio'),'.mp4':('video/mp4','video'),'.mov':('video/quicktime','video'),
    '.webm':('video/webm','video'),'.txt':('text/plain','image'),
    '.pdf':('application/pdf','image')}
_MAX_MEDIA = 100*1024*1024


def _register_media(paths, who, config, fetched_at):
    import hashlib
    import stat
    from adapters.capability_contracts import MaterialRef
    materials=[]; registry=None
    for index, raw_path in enumerate(paths):
        path=Path(raw_path)
        media=_MEDIA_TYPES.get(path.suffix.lower())
        if media is None: continue
        if registry is None: registry=_material_registry(config)
        # Native download only; no symlinks/FIFOs and bounded bytes even if resized.
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size>_MAX_MEDIA: raise ValueError('invalid_media_upload')
            content=stream.read(_MAX_MEDIA+1)
        if not content or len(content)>_MAX_MEDIA: raise ValueError('invalid_media_upload')
        digest=hashlib.sha256(content).hexdigest()
        identity=json.dumps([who['sender'],who['chat'],who['event_id'],index,digest],separators=(',',':'))
        ref=MaterialRef(source_ref={'surface':'school-lark','event_id':who['event_id']},
            revision=who['event_id'],sha256=digest,mime=media[0],original_name=None,
            blob_ref='blob:school-media/'+hashlib.sha256(identity.encode()).hexdigest(),
            fetched_at=fetched_at,locators=(),kind='original')
        materials.append(registry.register(ref,content,category=media[1]).to_dict())
    return materials


def pre_gateway_dispatch(event=None, **kwargs):
    source=getattr(event,'source',None)
    # Dedicated gateway, not a multiplexed window: reject everything else.
    try:
        config=binding()
        if _native_profile(source)!='school': raise ValueError('dedicated_school_profile_required')
        who=dict(sender=source.user_id,chat=source.chat_id,profile='secretary-school',event_id=event.message_id)
        if (not _native_platform_allowed(source,config) or
                who['sender']!=config['SCHOOL_OWNER_ID'] or who['chat']!=config['SCHOOL_CHAT_ID'] or
                who['profile']!='secretary-school' or not who['event_id'] or getattr(event,'internal',False)):
            raise ValueError('untrusted_gateway')
        record=dict(who,text=event.text or '')
        from adapters.secretary_school.school_commands import is_student_boundary
        if is_student_boundary(event.text):
            _register_student_event(event,record)
            return None
        paths=getattr(event,'media_urls',[]) or []
        with _events_lock:
            previous=_events.get(_event_key(who),(0,None))[1]
        from datetime import datetime, timezone
        fetched_at=(previous or {}).get('media_fetched_at') or datetime.now(timezone.utc).isoformat()
        materials=[]; media_registered=False
        try:
            if len(paths)>16: raise ValueError('too_many_media_uploads')
            materials=_register_media(paths,who,config,fetched_at)
            media_registered=bool(materials) and len(materials)==len(paths)
        except Exception:
            # Registration is an optional enhancement. Keep native paths/types
            # exactly as received; never retain exception text or file paths.
            record['media_error']='school_media_registration_failed'
        if not paths and previous and previous.get('materials'):
            materials=previous['materials']
        if materials:
            record['materials']=materials
            record['media_fetched_at']=fetched_at
            record['material_input_binding']=(_media_input_binding(paths) if paths else
                (previous or {}).get('material_input_binding'))
        if len(paths)==1:
            # Only this native event's downloaded file, never a model-chosen path.
            from adapters.secretary_school.turn_auth import MAX_UPLOAD
            path=Path(paths[0])
            if path.suffix.lower() in ('.pdf','.epub') and path.is_file() and not path.is_symlink():
                if path.stat().st_size>MAX_UPLOAD: raise ValueError('upload_too_large')
                raw=path.read_bytes()
                if len(raw)>MAX_UPLOAD: raise ValueError('upload_too_large')
                record['upload']={'suffix':path.suffix.lower(),'content_b64':base64.b64encode(raw).decode()}
        with _events_lock:
            now=time.time()
            for key, (expiry, _) in list(_events.items()):
                if expiry<=now and not isinstance(_results.get(key),StudentTerminalOutcome):
                    _events.pop(key,None);_results.pop(key,None)
            if len(_events)>=128: raise ValueError('turn_registry_full')
            key=_event_key(who)
            old=_events.get(key)
            if old is not None:
                # Optional registration availability can change on a duplicate
                # hook. Keep identity/text/upload and existing material binding
                # immutable, but permit failed registration to recover.
                media_fields={'materials','media_fetched_at','media_error','material_input_binding'}
                before={k:v for k,v in old[1].items() if k not in media_fields}
                after={k:v for k,v in record.items() if k not in media_fields}
                old_materials=old[1].get('materials')
                if (before!=after or old_materials and materials and old_materials!=materials):
                    raise ValueError('native_event_conflict')
                if old_materials and not materials:
                    record['materials']=old_materials
                    record['media_fetched_at']=old[1]['media_fetched_at']
            _events[key]=(now+300,record)
        if media_registered and _multimodal_outbound_active(config):
            # Hand off only when every attachment is registered and the host's
            # free-only guard is usable. Otherwise native vision/audio continues.
            event.media_urls=[]
            if hasattr(event,'media_types'): event.media_types=[]
        # Identity is bound; authorization has not run. Defer broker commands.
        return None
    except Exception:
        return {'action':'skip','reason':'school_binding_or_upload_invalid'}


def _current_event():
    who=session_identity(); config=binding()
    if who['sender']!=config['SCHOOL_OWNER_ID'] or who['chat']!=config['SCHOOL_CHAT_ID']:
        raise ValueError('school_session_binding_mismatch')
    with _events_lock:
        expiry,event=_events.get(_event_key(who),(0,None))
        if expiry<=time.time() or event is None: raise ValueError('current_native_event_required')
        return dict(event)


def _learning_context(**kwargs):
    try:
        event=_current_event()
        from adapters.secretary_school.school_commands import parse_command,STUDENT_NATIVE_COMMANDS
        command=parse_command(event['text'])
        if command is not None and command[0] in STUDENT_NATIVE_COMMANDS:
            return {'context':'Student commands require the admitted native terminal; no pre-LLM effect.'}
        key=_event_key(event)
        with _events_lock:
            result=_results.get(key)
            claimed=command is not None and key not in _results
            if claimed:
                # Claim before releasing the lock: duplicate hooks cannot send.
                result={'status':'unknown','data':None,'error':'school_command_outcome_unconfirmed'}
                _results[key]=result
        if claimed:
            try:
                from adapters.secretary_school.broker import BrokerClient
                name,args=command
                credential=signer().issue(event,name,args)
                result=BrokerClient(binding()['SCHOOL_BROKER_SOCKET']).call_sync(name,args,credential)
            except Exception:
                # A lost response may follow a successful write. Preserve unknown,
                # never retry automatically or expose the transport diagnostic.
                pass
            with _events_lock:_results[key]=result
        if result is not None:return {'context':'学习窗口可信宿主结果：'+json.dumps(result,ensure_ascii=False)}
        return None
    except Exception:
        return {'context':'学习窗口入口未绑定当前认证消息；不得执行学习工具。'}


def pre_llm_call(user_message=None, **kwargs):
    learning=_learning_context(user_message=user_message, **kwargs)
    parts=[c for c in ((learning or {}).get('context'),) if c]
    try:
        materials=_current_event().get('materials',[])
        if materials: parts.append('本消息已登记素材 MaterialRef：'+json.dumps(materials,ensure_ascii=False))
    except Exception:
        pass
    return {'context':'\n'.join(parts)} if parts else None


async def pre_command(surface='', command='', native_stop_event=None, native_stop_admitted=False,
                      native_student_event=None,native_student_admitted=False,**kwargs):
    if surface=='gateway' and command=='student' and native_student_admitted is True:
        return await _student_terminal(native_student_event)
    # Only the narrow post-admission native patch supplies this event. The normal
    # idle observer supplies no event and must not cancel again or use ambient identity.
    if surface!='gateway' or command!='stop' or native_stop_admitted is not True:
        return None
    try:
        school_event=native_stop_event
        source=school_event.source; config=binding()
        if (_native_profile(source)!='school' or not _native_platform_allowed(source,config) or
                source.user_id!=config['SCHOOL_OWNER_ID'] or source.chat_id!=config['SCHOOL_CHAT_ID'] or
                not school_event.message_id or getattr(school_event,'internal',False) or
                not school_event.allow_gateway_control or (school_event.text or '').strip()!='/stop'):
            raise ValueError('untrusted_school_stop')
        # Native source revocation must occur before the broker cancellation await.
        native_material_revoke(school_event)
        who=dict(sender=source.user_id,chat=source.chat_id,profile='secretary-school',event_id=school_event.message_id)
        key=_event_key(who)
        with _events_lock:
            expiry,event=_events.get(key,(0,None))
            if expiry<=time.time() or event is None or event['text']!=(school_event.text or ''):
                raise ValueError('current_native_stop_required')
            if key in _results:return None
            event=dict(event)
            result={'status':'unknown','data':None,'error':'school_command_outcome_unconfirmed'}
            _results[key]=result
        # Claim before awaiting; timeout/lost response never automatically retries.
        from adapters.secretary_school.broker import BrokerClient
        credential=signer().issue(event,'cancel_school_turn',{})
        client=BrokerClient(config['SCHOOL_BROKER_SOCKET'],timeout=2)
        result=await client.call('cancel_school_turn',{},credential)
        with _events_lock:_results[key]=result
    except Exception:
        pass  # Native /stop must still run; no private diagnostics enter its reply.
    return None


# Research tools need no learning-turn credential: they read public sources and write nothing.
_RESEARCH_EXACT={'web_search','web_extract','tool_describe','tool_search','delegate_task'}
_RESEARCH_PREFIX=('mcp__scholar_raw__','mcp__research_export__')


def _research_tool(tool_name):
    return tool_name in _RESEARCH_EXACT or tool_name.startswith(_RESEARCH_PREFIX)


def pre_tool_call(tool_name='', args=None, **kwargs):
    from adapters.secretary_school.mcp_server import TOOLS
    name=tool_name if tool_name in TOOLS else None
    if name is None:
        try:
            from tools.mcp_tool_schema import mcp_prefixed_tool_name
            name=next((n for n in TOOLS if tool_name==mcp_prefixed_tool_name('secretary-school',n)),None)
        except ImportError:
            name=None
    if name is None:
        if tool_name.startswith(('mcp__multimodal__','mcp__moodle-core__')):
            try:
                event=_current_event()
                if tool_name.startswith('mcp__multimodal__'):
                    try:projection=_material_projection()
                    except ImportError:projection=None  # Historical isolated legacy fixtures.
                    if projection is not None:
                        from adapters.multimodal.mcp_server import tools_list
                        from adapters.grounding.mcp_server import validate_arguments
                        clean=dict(args or {})
                        for key in ('_material_turn','_processing_turn','_native_extraction','_native_completion'):clean.pop(key,None)
                        tool=tool_name.removeprefix('mcp__multimodal__')
                        specs={s['name']:s for s in tools_list()}
                        if tool not in ('inspect_media','parse_document','transcribe_audio'):raise ValueError('material_read_only')
                        clean=validate_arguments(clean,specs[tool]['inputSchema'])
                        with _material_lock:lease=_material_tasks.get(_event_key(event))
                        if lease is None or getattr(lease,'native_only',False):raise ValueError('admitted_material_task_required')
                        if clean['material_ref'] not in event.get('materials',[]):raise ValueError('selected_material_required')
                        if tool == 'transcribe_audio':
                            transcript_choice=clean.pop('transcript_target',None)
                            from tools import slash_confirm
                            from adapters.multimodal.production import MMJobStore
                            from adapters.multimodal.asr import _options
                            options=clean.get('options',{})
                            if not _options(options) or getattr(lease,'suspended',False):
                                raise PermissionError('native_asr_request_required')
                            if not callable(getattr(lease,'native_lifecycle',None)):
                                raise PermissionError('native_invocation_lifecycle_required')
                            key='school-selection:'+json.dumps(lease.native_binding,separators=(',',':'))
                            jobs=MMJobStore(projection['blob_root'],control_root=projection['mm_control_root'])
                            pending=NativeASRProcessingPending(key,lease,_signed_material_event(event),
                                clean['material_ref'],options,jobs,projection['host_ref'],lease.native_binding,
                                lease.native_host,lease.native_lifecycle,transcript_choice=transcript_choice)
                            _native_pending_cleanup(slash_confirm)
                            try:
                                slash_confirm.register(key,pending.approval['nonce'],'school-processing',pending)
                                lease.pending=pending;lease.suspended=True
                                pending.arm()
                            except BaseException:
                                slash_confirm.clear(key)
                                lease.suspended=False
                                pending.close()
                                raise
                            return {'action':'block','message':pending.prompt()}
                        payload=dict(binding=lease.source.binding,material=clean['material_ref'],action='read',tool=tool,arguments=clean)
                        credential=signer().issue(_signed_material_event(event),'material_read',payload)
                        return {'action':'modify','args':dict(clean,_material_turn=dict(payload=payload,credential=credential))}
                return None
            except Exception:
                return {'action':'block','message':'当前学习消息认证失败；未执行。'}
        if _research_tool(tool_name):
            return None
        return {'action':'block','message':'学习窗口仅允许学习与研究工具。'}
    try:
        from adapters.secretary_school.mcp_server import _validate
        clean=dict(args or {}); clean.pop('_school_turn',None)
        _validate(TOOLS[name],clean)
        credential=signer().issue(_current_event(),name,clean)
        return {'action':'modify','args':dict(clean,_school_turn=credential)}
    except Exception:
        return {'action':'block','message':'当前学习消息认证失败；未执行。'}


def register(ctx):
    ctx.register_hook('pre_gateway_dispatch',pre_gateway_dispatch)
    ctx.register_hook('pre_command',pre_command)
    ctx.register_hook('pre_llm_call',pre_llm_call)
    ctx.register_hook('pre_tool_call',pre_tool_call)
