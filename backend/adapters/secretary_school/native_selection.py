"""Private native selection bridge. No model tool, grant cache or recovery ledger.

Hermes slash_confirm owns pending requests and one-shot removal. Selection
replies reattach the original under their own current event A. Explicit
PROCESSING alone may suspend that live invocation until distinct native B; its
private stack/connection is never serialized or reopened from an old grant.
"""
from copy import deepcopy
import hashlib
import json
import time
import queue
import threading
from uuid import uuid4

from .turn_auth import canonical


def evidence_signature(item):
    """Compare fresh parsing without confusing a new native revision with old IDs."""
    return hashlib.sha256(canonical({k:item[k] for k in
        ('locator', 'excerpt', 'evidence_kind')})).hexdigest()


def read_current(source, material, registry, broker):
    from adapters.multimodal.documents import parse_document
    from adapters.multimodal.production import MaterialReadGuard
    args=dict(material_ref=material.to_dict(),options={})
    payload=dict(binding=source.binding,material=material.to_dict(),action='read',
        tool='parse_document',arguments=args)
    envelope=dict(payload=payload,credential=source.signer.issue(source.event,'material_read',payload))
    guard=MaterialReadGuard(broker,envelope,tool='parse_document',arguments=args,
        owner=source.binding['owner'],chat=source.binding['chat'])
    try:
        # Registry/content resolution is actual B05, with OCR/providers disabled.
        result=parse_document(material,{},host_ctx=dict(blob_root=registry.root,
            material_registry=registry,resolve_blob=registry.resolve,
            material_authority_required=True,material_read_guard=guard,
            client=None,pdf_ocr_enabled=False,pdf_processing=None,
            owner_ref=source.binding['owner'],chat_id=source.binding['chat'],task_ref=source.binding['task']))
        guard.check(material)
        if result.status!='ok':raise PermissionError('native_local_evidence_required')
        return result.to_dict()['data']['items']
    finally:guard.release()


def request(*, event, material, items, operation, school_selector, native_binding, host, clock=time.time):
    if not items or len(items)>256:raise PermissionError('native_evidence_selection_required')
    return dict(request_nonce=uuid4().hex,expires=int(clock())+300,
        principal={k:event[k] for k in ('sender','chat','profile')},
        origin_event=event['event_id'],native_binding=list(native_binding),host=host,
        operation=operation,school_selector=school_selector,material=material.to_dict(),
        evidence=[dict(signature=evidence_signature(i),locator=i['locator']) for i in items])


def prompt(pending):
    lines=['选择要导入的证据（仅本地读取，不默认批准 OCR 或外部处理）。',
        '文件 SHA256: '+pending['material']['sha256'],
        '操作: '+pending['operation']+' / '+pending['school_selector']]
    lines.extend(str(i+1)+': '+json.dumps(e['locator'],ensure_ascii=False)
        for i,e in enumerate(pending['evidence']))
    lines += ['请重新附上同一原文件并回复 school select '+pending['request_nonce']+' 1,2（按实际选择填写序号）。',
        'PDF 可在选择后加 process=release，随后另行确认明确的 PROCESSING 请求；不授权 OCR/外部处理。',
        '取消请回复 school cancel '+pending['request_nonce']+'。五分钟内有效。']
    return '\n'.join(lines)


def reply(pending, *, event, material, items, native_binding, host, clock=time.time):
    """Called after actual admitted native capture, never from model arguments."""
    if (clock()>=pending['expires'] or event['event_id']==pending['origin_event'] or
            {k:event[k] for k in ('sender','chat','profile')}!=pending['principal'] or
            list(native_binding)!=pending['native_binding'] or host!=pending['host']):
        raise PermissionError('native_confirmation_binding_mismatch')
    parts=event['text'].split()
    if len(parts) not in (4,5) or parts[:3]!=['school','select',pending['request_nonce']]:
        raise PermissionError('native_exact_selection_reply_required')
    try:
        indices=[int(v)-1 for v in parts[3].split(',')]
        if (not indices or indices != sorted(indices) or len(set(indices))!=len(indices) or
                any(i<0 or i>=len(pending['evidence']) for i in indices)):
            raise ValueError()
    except ValueError:raise PermissionError('native_selection_indices_invalid') from None
    actions=[]
    if len(parts)==5:
        # This bounded product currently exposes local PDF result publication.
        # OCR/dispatch/resume need their own displayed processing request.
        if parts[4]!='process=release' or material.mime!='application/pdf':
            raise PermissionError('native_processing_actions_invalid')
        actions=['release']
    old=pending['material'];new=material.to_dict()
    if (any(new[k]!=old[k] for k in ('sha256','mime','kind')) or
            new['source_ref']!={'surface':'school-lark','event_id':event['event_id']} or
            new['revision']!=event['event_id'] or
            [evidence_signature(i) for i in items]!=[e['signature'] for e in pending['evidence']]):
        raise PermissionError('native_current_original_changed')
    chosen=[items[i] for i in indices]
    return dict(request=deepcopy(pending),raw_event=deepcopy(event),material=new,
        selected_signatures=[evidence_signature(i) for i in chosen],
        selection_revision=hashlib.sha256(canonical(chosen)).hexdigest(),
        processing_actions=actions,native_binding=list(native_binding),host=host)


class NativeSelectionProducer:
    """Core-host receiver on the SAME MaterialSourceClient held CoreSession.

    Input is signed by the audited native callback with raw reply identity. The
    source's authenticated material_issue event must be that reply, not an old
    upload. The receiver reopens the canonical registry and parses actual bytes.
    """
    def __init__(self, store, verifier, config):
        self.store,self.verifier,self.config=store,verifier,config

    def invoke(self, session, challenge, source_event, refs, packet, credential, broker, *, continuation=None):
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.production import MaterialRegistry
        from .native_authority import NativeMaterialSource, NativeAuthorityAssembly
        event=self.verifier.verify(credential,'native_selection_import',packet)
        if event!=source_event or set(packet)!=({'confirmation','registry_root','binding'} |
                ({'processing_host'} if 'processing_host' in packet else set())):
            raise PermissionError('native_current_reply_required')
        proof=packet['confirmation'];pending=proof['request']
        material=MaterialRef.from_dict(proof['material'])
        if refs!=[material.to_dict()] or proof['raw_event']!=event:
            raise PermissionError('native_selected_material_mismatch')
        from .turn_auth import TurnSigner
        signer=TurnSigner(self.verifier.key,owner=self.verifier.owner,chat=self.verifier.chat,
            clock=self.verifier.clock)
        jobs = None
        if 'processing_host' in packet:
            from adapters.multimodal.production import MMJobStore
            host = packet['processing_host']
            if type(host) is not dict or set(host)!={'mm_control_root'}:
                raise PermissionError('native_mm_host_required')
            jobs = MMJobStore(packet['registry_root'],control_root=host['mm_control_root'])
        registry=MaterialRegistry(packet['registry_root'],event['sender'],canonical_reads=True,
            recovery_guard=jobs.guard if jobs is not None else None)
        source=NativeMaterialSource(session=session,challenge=challenge,binding=packet['binding'],
            event=event,signer=signer,material=material,broker_socket=broker,
            context=dict(blob_root=registry.root,resolve_blob=registry.resolve,material_registry=registry))
        if continuation is not None:
            continuation.source = source
            source.hold_read = True
        # Readback under the actual current Core read ticket, not signed evidence JSON.
        released=source.read_document(invocation_ref=source,material_ref=material,options={})
        if released.result.status!='ok':raise PermissionError('native_local_evidence_required')
        items=released.result.to_dict()['data']['items']
        checked=reply(pending,event=event,material=material,items=items,
            native_binding=proof['native_binding'],host=proof['host'],clock=self.verifier.clock)
        if canonical(checked)!=canonical(proof):raise PermissionError('native_confirmation_changed')
        source.selected_signatures=tuple(proof['selected_signatures'])
        source.native_confirmation=deepcopy(proof)
        args=dict(school_selector=pending['school_selector'],selector=source.binding['selector'])
        name=pending['operation']
        if name not in ('import_student_manual','import_student_document'):
            raise PermissionError('native_import_operation_required')
        intent=dict(event,text='student input '+name.removeprefix('import_student_')+' '+
            args['school_selector']+' '+args['selector'])
        if proof['processing_actions']:
            if continuation is None or name != 'import_student_document':
                raise PermissionError('native_suspended_invocation_required')
            from adapters.multimodal.production import ProcessingHostContext
            from .native_authority import NativeProcessingOperation
            # Existing MM lifecycle only: never initialize or restore its epoch.
            context = ProcessingHostContext(event['sender'], event['chat'], event['profile'],
                proof['host'], source.binding['task'], 'native-attempt:'+uuid4().hex)
            source.context.update(context.to_dict())
            if jobs is None:raise PermissionError('native_mm_host_required')
            source.context['job_store'] = jobs
            NativeProcessingOperation(source, context=context, approval=continuation.approval)
        # Normalized intent preserves the actual raw reply ID in both the signed
        # intent and native_confirmation; never rewrite an arbitrary slash turn.
        return NativeAuthorityAssembly(self.store,self.verifier,self.config,
            source_loader=lambda *unused:source).invoke(name,args,signer.issue(intent,name,args),intent)



class SuspendedNativeInvocation:
    """One live invocation stack on one source connection, never a replay cache.

    Only its owning broker handler can deliver a distinct signed native B. The
    existing MM operation is held while approval waits; verified A, grants and
    signing material never cross the source-control response or reach a model.
    """
    def __init__(self, producer, session, source_expires, args):
        self.producer, self.session = producer, session
        self.source = None
        self.expires = min(source_expires, args[4]['claims']['expires'],
            args[3]['confirmation']['request']['expires'])
        self.deadline = time.monotonic() + max(0, self.expires-producer.verifier.clock())
        self.ready = queue.Queue(maxsize=1)
        self.finished = queue.Queue(maxsize=1)
        self.wake = threading.Event()
        self.cancelled = threading.Event()
        self.close_lock = threading.Lock()
        self.claimed = False
        self.approved_event = None
        self.display = None
        self.thread = threading.Thread(target=self._run, args=(args,), name='native-suspended-invocation')
        self.thread.start()

    def _run(self, args):
        try:
            result = self.producer.invoke(self.session, *args, continuation=self)
            self.finished.put(result)
        except Exception:
            self.finished.put(dict(status='unknown',data=None,gaps=['document_native_assembly_unknown']))
        finally:
            if self.source is not None:self.source.finish_read()
            # If preparation failed before the suspension point, unblock its owner.
            if self.display is None:
                self.ready.put(None)

    def current(self):
        if (self.cancelled.is_set() or self.session.connection is None or
                self.producer.verifier.clock() >= self.expires or time.monotonic() >= self.deadline):
            raise PermissionError('native_continuation_expired')

    def preparation(self):
        result = self.ready.get(timeout=max(.001,self.deadline-time.monotonic()))
        self.current()
        if result is None:raise PermissionError('native_processing_preparation_failed')
        return result

    def approval(self, binding):
        source = self.source
        proof = source.native_confirmation
        self.expires = min(self.expires, source.invocation.expires_at,
            source.invocation.credential['claims']['expires'])
        self.deadline = min(self.deadline,
            time.monotonic()+max(0,self.expires-self.producer.verifier.clock()))
        self.current()
        self.display = dict(nonce=uuid4().hex,expires=self.expires,binding=deepcopy(binding),
            source_binding=deepcopy(source.binding),native_binding=proof['native_binding'],
            host=proof['host'],operation=proof['request']['operation'],options={},
            selected_signatures=proof['selected_signatures'],selection_revision=proof['selection_revision'],
            selected_evidence=[deepcopy(e) for e in proof['request']['evidence']
                if e['signature'] in proof['selected_signatures']],
            allowed_actions=proof['processing_actions'])
        self.ready.put(deepcopy(self.display))
        if not self.wake.wait(max(0,self.deadline-time.monotonic())):
            raise PermissionError('native_continuation_expired')
        self.current()
        if self.approved_event is None:raise PermissionError('native_processing_approval_required')
        # B supplies its genuine raw identity. Operation facts came from the
        # actual still-held MMOperation, never from that approval's envelope.
        source.processing.require_current()
        payload = dict(binding=deepcopy(binding),allowed_actions=self.display['allowed_actions'],
            consent=dict(kind='explicit_processing_approval',event_id=self.approved_event['event_id'],
                action=binding['operation']))
        return dict(payload=payload,credential=source.signer.issue(
            self.approved_event,'processing_issue',payload))

    def resume(self, packet, credential):
        self.current()
        event = self.producer.verifier.verify(credential,'native_processing_resume',packet)
        if (self.claimed or set(packet)!={'approval','raw_event'} or packet['raw_event']!=event or
                canonical(packet['approval'])!=canonical(self.display) or
                event['event_id']==self.source.event['event_id'] or
                any(event[k]!=self.source.event[k] for k in ('sender','chat','profile')) or
                event['text']!='school process '+self.display['nonce']+' '+','.join(self.display['allowed_actions'])):
            raise PermissionError('native_processing_reply_mismatch')
        self.claimed = True
        self.approved_event = deepcopy(event)
        self.wake.set()
        return self.finished.get(timeout=max(.001,self.deadline-time.monotonic()))

    def close(self):
        with self.close_lock:
            self.cancelled.set()
            self.session.close()
            self.wake.set()
        self.thread.join(timeout=3)
        if self.thread.is_alive():
            raise RuntimeError('native_continuation_did_not_close')
