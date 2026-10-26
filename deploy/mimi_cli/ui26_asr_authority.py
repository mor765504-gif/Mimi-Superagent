"""Trusted, in-process UI26 ASR host composition. No key loading or bootstrap.

The authenticated ASRService submit route is a distinct processing consent event.
Only this request scope can supply native envelopes; browser JSON cannot do so.
I0 owns wiring the existing route, current session resolver and native ports.
"""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
import socket
import threading
from uuid import uuid4

from adapters.multimodal.service import processing_binding
from assisthub_core.ui26_material_authority import ASRMaterialAuthority


class NativeASRAuthority:
    """One per Core MaterialAuthority, installed before serving ASR requests.

    selector_for(identity) selects an opaque HOST mapping, not a browser field.
    identity_for(selector) must re-read native user/profile/session membership.
    native_context(identity,row) supplies the already-open MMJobStore, provider,
    exact owner/root and native host identity. signer_for(identity) supplies the
    existing native signer matching MaterialAuthority.verifier (no new keys).
    """
    def __init__(self, core_host, materials, *, selector_for, identity_for, native_context, signer_for, material_broker):
        if (not Path(material_broker).is_absolute() or
                not all(callable(port) for port in (selector_for, identity_for, native_context, signer_for))):
            raise ValueError('trusted_native_asr_ports_required')
        self.authority = core_host.material_authority
        self.material_broker = str(material_broker)
        self.material_host_socket = None  # this composition admits sources ONLY on authenticated submit
        self.selector_for, self.signer_for = selector_for, signer_for
        self.delegate = ASRMaterialAuthority(self.authority, core_host.store, materials,
                                            identity_for=identity_for, native_context=native_context)
        self.authority.register_ui26_asr(self.delegate)
        self._scope = ContextVar('ui26_asr_request', default=None)
        self._sources = {}
        self._lock = threading.RLock()

    def _check_source(self, binding):
        with self.authority.lock:
            return self.authority._grant(binding)

    def _current(self, selector, row, identity):
        actual, stored, ctx, ref, epoch = self.delegate.snapshot(selector, row['session_id'], row['request_key'])
        if (any(identity.get(k) != actual.get(k) for k in ('principal', 'profile', 'authenticated')) or
                any(row.get(k) != stored[k] for k in stored if k not in ('state', 'dispatched'))):
            raise PermissionError('current_native_asr_binding_required')
        return stored, ctx, ref, epoch

    @contextmanager
    def request(self, operation, row, identity):
        """Pass as ASRService(request_authority=host.request), never a public op."""
        if operation not in ('submit', 'resume') or self._scope.get() is not None:
            raise PermissionError('authenticated_asr_request_required')
        selector = self.selector_for(deepcopy(identity))
        with self._lock:
            source = self._sources.get(row['attempt_id'])
            if source is None:
                if operation != 'submit':
                    raise PermissionError('explicit_asr_submit_required')
                source = dict(lock=threading.RLock())
                self._sources[row['attempt_id']] = source
        # Serialize only this held task/attempt, not unrelated provider work.
        with source['lock']:
            stored, ctx, ref, epoch = self._current(selector, row, identity)
            attempt = stored['attempt_id']
            if operation == 'submit':
                signer = self.signer_for(deepcopy(identity))
                if 'connection' not in source:
                    connection, peer = socket.socketpair()
                    source.update(connection=connection, peer=peer)
                connection = source['connection']
                challenge = self.authority.call('challenge', {}, connection)
                event = dict(sender=ctx['owner_ref'], chat=stored['session_id'], profile=stored['profile'],
                             event_id='ui26-asr-source:'+attempt, text='Enroll this exact browser original for ASR')
                selected = self.delegate.selection(selector, stored, ctx, ref, epoch)
                payload = dict(challenge=challenge, selection=selected)
                source['binding'] = self.authority.call('ui26_asr_issue', dict(payload=payload,
                    credential=signer.issue(event, 'ui26_asr_source_issue', payload)), connection)
                source['event'] = event
                # Different event and signing purpose from upload/read enrollment.
                source['consent'] = dict(sender=ctx['owner_ref'], chat=stored['session_id'], profile=stored['profile'],
                    event_id='ui26-asr-submit:'+uuid4().hex, text='Transcribe this exact prepared recording')
                # Existing native host admission, after current original/job validation.
                ctx['job_store'].guard.authorize_attempt(attempt)
            if 'consent' not in source:
                raise PermissionError('explicit_asr_submit_required')
            self._check_source(source['binding'])
            scope = dict(selector=selector, row=deepcopy(stored), identity=deepcopy(identity), source=source)
            token = self._scope.set(scope)
            try:
                yield
            finally:
                self._scope.reset(token)

    def context(self, identity, row):
        scope = self._scope.get()
        if scope is None:
            raise PermissionError('authenticated_asr_request_required')
        # ASRService may have committed dispatched/state after request admission.
        stored, ctx, ref, epoch = self.delegate.snapshot(scope['selector'], row['session_id'], row['request_key'])[1:]
        if (row != stored or any(row[k] != scope['row'][k] for k in
                ('principal', 'profile', 'session_id', 'request_key', 'upload_request_key',
                 'material_ref', 'options', 'task_ref', 'attempt_id')) or
                any(identity.get(k) != scope['identity'].get(k) for k in ('principal', 'profile', 'authenticated'))):
            raise PermissionError('current_native_asr_binding_required')
        source = scope['source']
        self._check_source(source['binding'])
        from adapters.multimodal.production import ProcessingBrokerAuthority
        return dict(ctx, processing_authority=ProcessingBrokerAuthority(self.material_broker),
                    material_authority_required=True, material_authority_broker=self.material_broker)

    def grants(self, ctx, arguments):
        scope = self._scope.get()
        if scope is None:
            raise PermissionError('authenticated_asr_request_required')
        source = scope['source']
        row = scope['row']
        actual = self.delegate.snapshot(scope['selector'], row['session_id'], row['request_key'])
        identity, stored, current, ref, epoch = actual
        if any(ctx.get(k) != current.get(k) for k in
               ('owner_ref', 'chat_id', 'profile_ref', 'host_ref', 'task_ref', 'attempt_id')):
            raise PermissionError('current_native_asr_binding_required')
        if arguments['material_ref'] != ref.to_dict():
            raise PermissionError('exact_browser_original_required')
        self._check_source(source['binding'])
        signer = self.signer_for(identity)
        binding = processing_binding(ctx, ref, 'transcribe_audio', arguments, stored['attempt_id'], epoch)
        consent = source['consent']
        # Durable claim decides dispatch vs resume; a repeated submit cannot reset it.
        actions = ['resume', 'release'] if 'job_ref' in arguments['options'] else ['dispatch', 'resume', 'release']
        payload = dict(binding=binding, allowed_actions=actions, consent=dict(kind='explicit_processing_approval',
                       event_id=consent['event_id'], action='transcribe_audio'))
        processing = dict(payload=payload, credential=signer.issue(consent, 'processing_issue', payload))
        read = dict(binding=source['binding'], material=ref.to_dict(), action='read',
                    tool='transcribe_audio', arguments=deepcopy(arguments))
        return dict(_processing_turn=processing,
                    _material_turn=dict(payload=read, credential=signer.issue(source['event'], 'material_read', read)))

    async def call(self, name, args, credential):
        """Existing BrokerServer port; forwards only existing native MM decisions.

        I0 starts its existing private AF_UNIX BrokerServer with this adapter.
        No source issuance/signing/selector operation is available on that socket.
        """
        read_ops = {'material_begin': 'begin', 'material_check': 'check', 'material_release': 'release'}
        process_ops = {'processing_begin', 'processing_check', 'processing_release'}
        if credential != {} or not isinstance(args, dict) or name not in set(read_ops) | process_ops:
            return dict(status='needs_authorization', data=None, error='current_material_authority_required')
        try:
            binding = args.get('payload', {}).get('binding') if name == 'material_begin' else args.get('binding')
            if name in process_ops:
                principal = binding['principal']
                attempt = binding['attempt_id']
                source = self._sources.get(attempt)
                if source is None or any(principal[k] != source['binding'][k] for k in ('owner', 'chat', 'profile', 'task')):
                    raise PermissionError('held_processing_source_required')
            else:
                source = next((s for s in list(self._sources.values()) if s.get('binding') == binding), None)
                if source is None:
                    raise PermissionError('held_asr_source_required')
            result = await asyncio.to_thread(self.authority.call, read_ops.get(name, name), args, source['connection'])
            if result.get('allowed') is False:
                raise PermissionError('current_native_authority_required')
            return dict(status='ok', data=result)
        except (PermissionError, ValueError, KeyError, TypeError):
            error = 'current_processing_authority_required' if name in process_ops else 'current_material_authority_required'
            return dict(status='needs_authorization', data=None, error=error)

    def cancel(self):
        self.close()

    def close(self):
        with self._lock:
            for source in self._sources.values():
                if 'connection' in source:
                    self.authority.disconnect(source['connection'])
                    source['connection'].close()
                    source['peer'].close()
            self._sources.clear()
