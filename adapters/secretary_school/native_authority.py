"""Private native assembly over the existing Core source and B05/B10 ports.

The integration host supplies a CURRENT held CoreSession and its original
native event, not serialized authority in model arguments. The only accepted
import intent is the existing signed Student command. No generic chat text,
read grant, stored selection or processing envelope implies that intent.

No I/O on import; no new auth/job store, public tool, provider or config loader.
"""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import threading

from assisthub_core.core_protocol import CoreClient, CoreSession
from .turn_auth import TurnSigner, TurnVerifier, canonical


class NativeMaterialSource:
    """Host handle for an already issued source on its ACTUAL held connection.

    Construct at the trusted native source boundary. ``context`` is the existing
    B05 host context (blob resolver, optional MMJobStore/provider), never a tool
    argument. ``material`` must be one of that source's signed originals; Core
    revalidates this when the read/manual/processing issuers run.
    """
    def __init__(self, *, session, challenge, binding, event, signer, material,
                 context, broker_socket):
        from adapters.capability_contracts import MaterialRef
        if (type(session) is not CoreSession or session.connection is None or
                type(signer) is not TurnSigner or type(material) is not MaterialRef or
                type(context) is not dict):
            raise ValueError('native_source_context_required')
        signer.check_event(event)
        if any(binding[k] != event[v] for k, v in (
                ('owner','sender'), ('chat','chat'), ('profile','profile'), ('event_id','event_id'))):
            raise PermissionError('native_source_identity_mismatch')
        self.session, self.signer, self.material = session, signer, material
        self.challenge, self.binding, self.event = deepcopy(challenge), deepcopy(binding), deepcopy(event)
        self.context, self.broker_socket = dict(context), str(broker_socket)
        self.processing = None
        self.lock = threading.Lock()
        # One call-scoped native intent/ticket per held source. This is not a
        # recovery ledger; durable original intent remains in B11/B12 checkpoints.
        self.invocation = None
        self.hold_read = False
        self.held_read_guard = None
        self.held_read_arguments = None

    def read_document(self, *, invocation_ref, material_ref, options):
        """Execute the actual B05 parser under its real current read guard."""
        from adapters.multimodal.documents import parse_document
        from adapters.multimodal.production import MaterialReadGuard
        from .document_consumer import ReleasedDocument
        if invocation_ref is not self or canonical(material_ref.to_dict()) != canonical(self.material.to_dict()):
            raise PermissionError('native_document_invocation_mismatch')
        args = dict(material_ref=material_ref.to_dict(), options=dict(options))
        if self.held_read_guard is not None:
            if canonical(args)!=self.held_read_arguments:
                raise PermissionError('native_suspended_read_scope_changed')
            guard = self.held_read_guard
            guard.check(material_ref)
        else:
            payload = dict(binding=self.binding, material=material_ref.to_dict(),
                action='read', tool='parse_document', arguments=args)
            envelope = dict(payload=payload,
                credential=self.signer.issue(self.event, 'material_read', payload))
            guard = MaterialReadGuard(self.broker_socket, envelope, tool='parse_document',
                arguments=args, owner=self.signer.owner, chat=self.signer.chat)
            if self.hold_read:
                self.held_read_guard = guard
                self.held_read_arguments = canonical(args)
        # This leaf is native extraction. OCR/provider dispatch needs its own
        # actual B05 processing invocation; never inherit an ambient client or
        # pdf_processing callback from a generic source/read host context.
        context = dict(self.context, material_authority_required=True, material_read_guard=guard,
            client=None,pdf_ocr_enabled=False,pdf_processing=None,
            owner_ref=self.binding['owner'],chat_id=self.binding['chat'],task_ref=self.binding['task'])
        try:
            result = parse_document(material_ref, options, host_ctx=context)
            guard.check(material_ref)
        finally:
            if not self.hold_read:guard.release()
        # This opaque handle is THIS actual parser invocation, not a JSON grant.
        signatures = getattr(self, 'selected_signatures', None)
        if signatures is not None:
            from dataclasses import replace
            from .native_selection import evidence_signature
            data = result.to_dict()['data']
            chosen = [i for i in data['items'] if evidence_signature(i) in signatures]
            if (len(chosen) != len(signatures) or
                    [evidence_signature(i) for i in chosen] != list(signatures)):
                raise PermissionError('native_selected_evidence_changed')
            data['items'] = chosen
            data['text'] = '\n\n'.join(i['excerpt'] for i in chosen)
            result = replace(result, data=data, evidence_refs=tuple(i['evidence_id'] for i in chosen))
        return ReleasedDocument(result, self)


    def finish_read(self):
        """Dispose this invocation's pre-existing A read ticket, never renew it."""
        guard,self.held_read_guard=self.held_read_guard,None
        self.held_read_arguments=None
        if guard is not None:
            try:guard.release()
            except Exception:pass  # Source EOF/revoke already invalidated its ticket.


class NativeProcessingOperation:
    """Bind processing proof to an actual CURRENT MMJobStore operation.

    ``approval`` is an existing trusted native approval loader. It receives the
    binding from the actual operation and returns signed processing_issue INPUT.
    This code never signs processing approval or interprets chat text as one.
    Missing approval/context refuses before any provider dispatch.
    """
    def __init__(self, source, *, context, approval):
        from adapters.multimodal.production import MMJobStore, ProcessingHostContext
        if (type(source) is not NativeMaterialSource or type(context) is not ProcessingHostContext or
                not isinstance(source.context.get('job_store'), MMJobStore) or not callable(approval)):
            raise ValueError('native_processing_context_required')
        if any(context.to_dict()[k] != source.binding[v] for k,v in (
                ('owner_ref','owner'), ('chat_id','chat'), ('profile_ref','profile'), ('task_ref','task'))):
            raise PermissionError('native_processing_source_mismatch')
        if any(source.context.get(k) != value for k,value in context.to_dict().items()):
            raise PermissionError('native_processing_host_context_mismatch')
        self.source, self.context, self.approval = source, context, approval
        self.operation = None
        source.processing = self

    def require_current(self):
        if self.operation is None:
            raise PermissionError('native_processing_operation_required')
        if (self.operation.attempt_id != self.context.attempt_id or
                any(self.source.context.get(k) != value for k,value in self.context.to_dict().items())):
            raise PermissionError('native_processing_host_context_changed')
        self.source.context['job_store'].guard.assert_epoch(self.operation.store_epoch, ready=True)

    @contextmanager
    def publication(self, options):
        from adapters.multimodal.production import ProcessingBrokerAuthority
        from adapters.multimodal.service import processing_binding
        from .document_consumer import DocumentProcessingInvocation
        store = self.source.context['job_store']
        with store.operation(attempt_id=self.context.attempt_id, kind='start') as operation:
            binding = processing_binding(self.context.to_dict(), self.source.material,
                'parse_document', dict(material_ref=self.source.material.to_dict(), options=dict(options)),
                operation.attempt_id, operation.store_epoch)
            # Never obtain epoch/attempt/host from the returned signed envelope.
            if self.operation is not None:
                raise PermissionError('native_processing_nested_operation')
            self.operation = operation
            try:
                envelope = self.approval(deepcopy(binding))
                store.guard.assert_epoch(operation.store_epoch, ready=True)
                self.require_current()
                yield DocumentProcessingInvocation(ProcessingBrokerAuthority(self.source.broker_socket),
                    envelope, self.context, operation.store_epoch)
                self.require_current()
            finally:
                self.operation = None


class _NativeInvocation:
    def __init__(self, source, verifier, kind, args, event, credential, configured, config):
        from adapters.capability_contracts import EvidenceItem
        from adapters.share_intake.manual_selection import ManualSelection
        from adapters.share_intake.core_manual_consumer import CoreManualAuthority, manual_selection_payload
        from .identity import SchoolObjectRef
        self.source, self.verifier = source, verifier
        self.kind, self.args, self.event, self.credential = kind, deepcopy(args), deepcopy(event), deepcopy(credential)
        self.config, self.configured = config, canonical(configured)
        if (type(verifier) is not TurnVerifier or source.session.connection is None or
                args['selector'] != source.binding['selector']):
            raise PermissionError('current_native_selection_required')
        self._intent()
        self.options = {}  # Existing canonical command has no model processing options.
        released = source.read_document(invocation_ref=source, material_ref=source.material, options=self.options)
        if released.result.status != 'ok':
            raise PermissionError('native_document_evidence_not_ready')
        self.released = released
        items = tuple(EvidenceItem.from_dict(e) for e in released.result.to_dict()['data']['items'])
        revision = hashlib.sha256(canonical([item.to_dict() for item in items])).hexdigest()
        self.selection = ManualSelection(source.binding['owner'], source.binding['task'],
            source.binding['selector'], source.binding['epoch'], revision,
            'select_manual', source.material, items, released.result.status)
        self.binding = {k:getattr(self.selection,k) for k in
            ('owner','task','selector','epoch','selection_revision','material_ref')}
        self.binding.update(chat=event['chat'], profile=event['profile'], operation='import_student_'+kind,
            school_selector=args['school_selector'],
            school_ref=SchoolObjectRef(**configured['school'], kind=kind, object_id='binding'))
        self.binding_snapshot = self._binding(self.binding)
        payload = dict(challenge=source.challenge, binding=source.binding,
            selection=manual_selection_payload(self.selection))
        # This purpose is signed ONLY AFTER authenticating the exact existing
        # canonical import intent and resolving its current complete School scope.
        grant = source.session.material_authority('manual_issue', dict(payload=payload,
            credential=source.signer.issue(event, 'manual_issue', payload)))
        self.authority = CoreManualAuthority(client=CoreClient(source.session.socket_path),
            source=source.session, ticket=grant['ticket'])
        self.expires_at = grant['expires_at']
        self.finished = False
        self.processing = None

    @staticmethod
    def _binding(binding):
        from .manual_consumer import _json
        return canonical(_json(binding))

    def _intent(self):
        from .school_commands import parse_command
        name = 'import_student_'+self.kind
        proof = getattr(self.source, 'native_confirmation', None)
        if proof is not None and (self.source.signer.clock() >= proof['request']['expires'] or
                self.source.event != proof['raw_event'] or
                self.event['event_id'] != proof['raw_event']['event_id'] or
                proof['request']['operation'] != name):
            raise PermissionError('native_confirmation_not_current')
        # Do not normalize a slash event into a fabricated non-slash consent.
        if (parse_command(self.event['text']) != (name,self.args) or self.event['text'].startswith('/') or
                canonical(self.verifier.verify(self.credential,name,self.args,consume=False)) != canonical(self.event)):
            raise PermissionError('native_explicit_import_intent_required')

    def selection_loader(self, kind, args, event):
        if (kind != self.kind or canonical(args) != canonical(self.args) or canonical(event) != canonical(self.event)
                or not self.check_manual(self.selection)):
            raise PermissionError('native_selection_changed')
        return self.selection

    def check_manual(self, selection):
        from adapters.share_intake.core_manual_consumer import manual_selection_payload
        from .core_runtime import load_student_input_bindings
        try:
            self._intent()
            if self.processing is not None:
                self.source.processing.require_current()
            current = load_student_input_bindings(self.config).get(self.args['school_selector'])
            return (not self.finished and canonical(current) == self.configured and
                canonical(manual_selection_payload(selection)) == canonical(manual_selection_payload(self.selection)) and
                self.authority.check_manual(selection) is True)
        except Exception:
            return False

    def consent(self, selection, *, binding, event):
        return (self._binding(binding) == self.binding_snapshot and
            canonical(event) == canonical(self.event) and self.check_manual(selection))

    def document_context(self, selection, *, binding, event):
        if not self.consent(selection, binding=binding, event=event):
            raise PermissionError('native_document_import_required')
        return dict(mm_port=self, invocation_ref=self.source,
            coverage={'status':'complete','scope':None}, options=self.options, processing=self.processing)

    def read_document(self, *, invocation_ref, material_ref, options):
        # Re-execute the native parser/read guard; B10 compares its exact output
        # to the selected evidence. Never release the cached parse as authority.
        if canonical(options) != canonical(self.options) or not self.check_manual(self.selection):
            raise PermissionError('native_document_current_selection_required')
        return self.source.read_document(invocation_ref=invocation_ref, material_ref=material_ref, options=options)


class NativeAuthorityAssembly:
    """Enabled Core-host leaf. Missing trusted source loader grants nothing.

    The source loader resolves an already held native source by the authenticated
    command selector. It is not called for unauthenticated or generic text.
    Existing B11/B12 handlers own durable intent and UNKNOWN reconciliation.
    """
    def __init__(self, store, verifier, config, *, source_loader, client=None):
        if not callable(source_loader):
            raise ValueError('native_source_loader_required')
        self.store, self.verifier, self.config = store, verifier, config
        self.source_loader, self.client = source_loader, client

    def invoke(self, name, args, credential, event):
        from .core_runtime import build_student_selection_handlers, load_student_input_bindings
        from .school_commands import parse_command
        from .runtime import refused
        if (name not in ('import_student_manual','import_student_document') or
                parse_command(event['text']) != (name,args)):
            return refused()
        kind = name.removeprefix('import_student_')
        try:
            verified = self.verifier.verify(credential,name,args,consume=False)
            if canonical(verified) != canonical(event):return refused()
            configured = load_student_input_bindings(self.config).get(args['school_selector'])
            if configured is None or configured['kind'] != kind:return refused()
            source = self.source_loader(kind,deepcopy(args),deepcopy(event))
            if type(source) is not NativeMaterialSource:return refused()
            with source.lock:
                if source.invocation is None:
                    source.invocation = _NativeInvocation(source,self.verifier,kind,args,event,credential,configured,self.config)
                invocation = source.invocation
                if (invocation.kind != kind or canonical(invocation.args) != canonical(args) or
                        canonical(invocation.event) != canonical(event) or invocation.finished):
                    return refused()
                # Recovery may carry a fresh signature for EXACT original intent,
                # but never mint a replacement manual ticket or retry uncertain IPC.
                invocation.credential = deepcopy(credential)
                handlers = build_student_selection_handlers(self.store,self.verifier,self.config,
                    client=self.client, selection_loader=invocation.selection_loader,
                    selection_authority=invocation, manual_consent=invocation.consent,
                    document_consent=invocation.consent, document_context=invocation.document_context)
                from contextlib import ExitStack
                with ExitStack() as stack:
                    if kind == 'document' and source.processing is not None:
                        invocation.processing = stack.enter_context(source.processing.publication(invocation.options))
                    result = handlers[0 if kind=='manual' else 1](name,args,credential,event)
                    if result.get('status') in ('ok','partial') and source.processing is not None:
                        source.processing.require_current()
                    if result.get('status') in ('ok','partial'):
                        # Keep the actual MM operation held through the final
                        # complete School binding check and one-shot manual fence.
                        if (not invocation.consent(invocation.selection,binding=invocation.binding,event=event) or
                                not invocation.authority.release_manual(invocation.selection)):
                            return dict(status='unknown',data=None,gaps=[kind+'_release_unknown'])
                        invocation.finished = True
                return result
        except Exception:
            return dict(status='unknown',data=None,gaps=[kind+'_native_assembly_unknown'])
