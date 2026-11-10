"""Trusted, in-process UI26 ASR host composition. No key loading or bootstrap.

The authenticated ASRService submit route is a distinct processing consent event.
Only this request scope can supply native envelopes; browser JSON cannot do so.
I0 owns wiring the existing route, current session resolver and native ports.
"""
import asyncio
import json
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
import socket
import threading
import time
from uuid import uuid4

from adapters.multimodal.service import processing_binding
from assisthub_core.ui26_material_authority import ASRMaterialAuthority


class NativeASRScopeVerifier:
    """Route ONLY ASR purposes to current, explicitly configured native scopes.

    verifier_for(owner, chat, profile) must re-read trusted host registration and
    native session ownership; None/revocation denies. No credential is passed to
    either resolver. Returned verifiers are existing instances, retaining their
    nonce cache and the Core authority's shared clock. This adapter neither
    signs nor implements cryptography, nor exposes the school material issuer.
    """
    def __init__(self, *, identity_for, verifier_for, clock):
        if not all(callable(port) for port in (identity_for, verifier_for, clock)):
            raise ValueError('trusted_native_asr_verifier_ports_required')
        self.identity_for, self.verifier_for, self.clock = identity_for, verifier_for, clock

    def require_scope(self, owner, chat, profile):
        from adapters.secretary_school.turn_auth import TurnVerifier
        if any(type(v) is not str or not v.strip() or v != v.strip() for v in (owner, chat, profile)):
            raise ValueError('configured_native_asr_scope_required')
        verifier = self.verifier_for(owner, chat, profile)
        if (not isinstance(verifier, TurnVerifier) or
                (verifier.owner, verifier.chat, verifier.profile) != (owner, chat, profile) or
                verifier.clock is not self.clock):
            raise ValueError('configured_native_asr_scope_required')
        return verifier

    def verify(self, credential, tool, args, *, consume=True):
        try:
            if tool == 'ui26_asr_source_issue':
                selection = args['selection']
                identity = self.identity_for(selection['selector'])
                chat = selection['session_id']
                if (not isinstance(identity, dict) or identity.get('authenticated') is not True or
                        chat not in identity.get('allowed_sessions', [])):
                    raise ValueError('current_native_asr_scope_required')
                from assisthub_core.material_authority import canonical
                owner, profile = canonical([identity['principal'], identity['profile']]), identity['profile']
            elif tool == 'native_extraction_prepare':
                binding = args['source_binding']
                owner, chat, profile = (binding[k] for k in ('owner', 'chat', 'profile'))
            elif tool in ('material_read', 'material_revoke'):
                binding = args['binding']
                if tool == 'material_read' and args['tool'] != 'transcribe_audio':
                    raise ValueError('native_asr_purpose_required')
                owner, chat, profile = (binding[k] for k in ('owner', 'chat', 'profile'))
            elif tool in ('processing_issue', 'processing_revoke'):
                binding = args['binding']
                if binding['operation'] != 'transcribe_audio':
                    raise ValueError('native_asr_purpose_required')
                owner, chat, profile = (binding['principal'][k] for k in ('owner', 'chat', 'profile'))
            else:
                raise ValueError('native_asr_purpose_required')
            verifier = self.require_scope(owner, chat, profile)
            return verifier.verify(credential, tool, args, consume=consume)
        except (PermissionError, ValueError, TypeError, KeyError) as error:
            raise ValueError('invalid_native_asr_credential') from error


class NativeASRAuthority:
    """One per Core MaterialAuthority, installed before serving ASR requests.

    selector_for(identity) selects an opaque HOST mapping, not a browser field.
    identity_for(selector) must re-read native user/profile/session membership.
    native_context(identity,row) supplies the already-open MMJobStore, provider,
    exact owner/root and native host identity. signer_for(identity) supplies the
    existing native signer matching MaterialAuthority.verifier (no new keys).
    """
    def __init__(self, core_host, materials, *, selector_for, identity_for, native_context,
                 material_broker, signer_for=None, signer_for_scope=None, action_journal=None, c1_asr_host_socket=None):
        if (not Path(material_broker).is_absolute() or
                not all(callable(port) for port in (selector_for, identity_for, native_context)) or
                (signer_for is None) == (signer_for_scope is None) or
                not callable(signer_for if signer_for_scope is None else signer_for_scope)):
            raise ValueError('trusted_native_asr_ports_required')
        self.authority = core_host.material_authority
        self.material_broker = str(material_broker)
        if c1_asr_host_socket is not None and not Path(c1_asr_host_socket).is_absolute():
            raise ValueError('absolute_core_host_socket_required')
        self.material_host_socket = str(c1_asr_host_socket) if c1_asr_host_socket is not None else None
        self.selector_for, self.signer_for = selector_for, signer_for
        self.signer_for_scope = signer_for_scope
        def current_context(identity, row):
            ctx = native_context(identity, row)
            # Also fence cached check/release: mapping revocation during provider
            # work must deny publication, even with a previously valid ticket.
            if isinstance(self.authority.verifier, NativeASRScopeVerifier):
                try:
                    self.authority.verifier.require_scope(ctx['owner_ref'], row['session_id'], row['profile'])
                except (ValueError, TypeError, KeyError) as error:
                    raise PermissionError('current_native_asr_scope_required') from error
            return ctx
        self.delegate = ASRMaterialAuthority(self.authority, core_host.store, materials,
                                            identity_for=identity_for, native_context=current_context)
        self.authority.register_ui26_asr(self.delegate)
        self.action_journal = action_journal
        self.meeting_bind = None
        self._action = ContextVar('ui26_asr_action', default=None)
        self._scope = ContextVar('ui26_asr_request', default=None)
        self._sources = {}
        self._lock = threading.RLock()

    def _check_source(self, binding):
        with self.authority.lock:
            return self.authority._grant(binding)

    def _signer(self, identity, ctx, row):
        signer = (self.signer_for_scope(ctx['owner_ref'], row['session_id'], row['profile'])
                  if self.signer_for_scope is not None else self.signer_for(deepcopy(identity)))
        if signer is None:
            raise PermissionError('configured_native_asr_signer_required')
        return signer

    def _current(self, selector, row, identity):
        actual, stored, ctx, ref, epoch = self.delegate.snapshot(selector, row['session_id'], row['request_key'])
        if (any(identity.get(k) != actual.get(k) for k in ('principal', 'profile', 'authenticated')) or
                any(row.get(k) != stored[k] for k in stored if k not in ('state', 'dispatched'))):
            raise PermissionError('current_native_asr_binding_required')
        return stored, ctx, ref, epoch

    @contextmanager
    def authenticated_action(self, action):
        if self.action_journal is None or self._action.get() is not None:
            raise PermissionError('current_asr_action_required')
        token = self._action.set(deepcopy(action))
        try:
            yield
        finally:
            self._action.reset(token)

    @contextmanager
    def request(self, operation, row, identity):
        """Pass as ASRService(request_authority=host.request), never a public op."""
        if operation not in ('submit', 'resume') or self._scope.get() is not None:
            raise PermissionError('authenticated_asr_request_required')
        action = self._action.get()
        if self.action_journal is not None:
            if operation == 'submit':
                if (not isinstance(action, dict) or action.get('action') != 'submit' or
                        action.get('attempt_id') != row['attempt_id']):
                    raise PermissionError('current_asr_action_required')
                self.action_journal.verify(identity, action)
            elif action is not None:
                raise PermissionError('unexpected_asr_action')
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
                signer = self._signer(identity, ctx, stored)
                event = dict(sender=ctx['owner_ref'], chat=stored['session_id'], profile=stored['profile'],
                             event_id='ui26-asr-source:'+attempt,
                             text='Authenticated user requested transcription' if action is not None else 'Enroll this exact browser original for ASR')
                selected = self.delegate.selection(selector, stored, ctx, ref, epoch)
                meeting = '_transcript_target' in json.loads(stored['options'])
                if meeting:
                    if action is None or self.material_host_socket is None:
                        raise PermissionError('current_meeting_source_required')
                    from adapters.secretary_school.broker import MaterialSourceClient
                    held = MaterialSourceClient.c1_asr(self.material_broker, signer, event, selected)
                    previous_held = source.get('held')
                    try:
                        with self.authority.lock:
                            core_source = self.authority._grant(held.binding)
                            connection = core_source['connection']
                        if not callable(self.meeting_bind):
                            raise PermissionError('current_meeting_authority_required')
                        self.meeting_bind(identity, stored, action, held.binding)
                        source.update(held=held, connection=connection, binding=held.binding,
                            approval_expires=held.expires_at,
                            approval_deadline=time.monotonic()+max(0, held.expires_at-self.authority.verifier.clock()))
                    except BaseException:
                        held.close()
                        raise
                    if previous_held is not None:
                        previous_held.close()
                else:
                    if 'connection' not in source:
                        connection, peer = socket.socketpair()
                        source.update(connection=connection, peer=peer)
                    connection = source['connection']
                    challenge = self.authority.call('challenge', {}, connection)
                    payload = dict(challenge=challenge, selection=selected)
                    source['binding'] = self.authority.call('ui26_asr_issue', dict(payload=payload,
                        credential=signer.issue(event, 'ui26_asr_source_issue', payload)), connection)
                source['event'] = event
                # Different event and signing purpose from upload/read enrollment.
                source['consent'] = dict(sender=ctx['owner_ref'], chat=stored['session_id'], profile=stored['profile'],
                    event_id='ui26-asr-submit:'+(action['action_id'] if action is not None else uuid4().hex),
                    text='Authenticated user requested transcription' if action is not None else 'Transcribe this exact prepared recording')
                if action is not None:
                    source['action'] = deepcopy(action)
                    source['identity'] = deepcopy(identity)
                # Existing native host admission, after current original/job validation.
                ctx['job_store'].guard.authorize_attempt(attempt)
            if operation == 'resume' and '_transcript_target' in json.loads(stored['options']):
                if 'held' not in source or not callable(self.meeting_bind):
                    raise PermissionError('explicit_asr_submit_required')
                # Resume may refresh a live held source, but it cannot renew an
                # expired or revoked approval without a new explicit submit.
                self._check_source(source['binding'])
                self.action_journal.verify(identity, source['action'])
                if (self.authority.verifier.clock() >= source['approval_expires'] or
                        time.monotonic() >= source['approval_deadline']):
                    raise PermissionError('current_asr_consent_required')
                from adapters.secretary_school.broker import MaterialSourceClient
                signer = self._signer(identity, ctx, stored)
                selected = self.delegate.selection(selector, stored, ctx, ref, epoch)
                held = MaterialSourceClient.c1_asr(self.material_broker, signer, source['event'], selected)
                old = source['held']
                try:
                    with self.authority.lock:
                        new_source = self.authority._grant(held.binding)
                        connection = new_source['connection']
                        saved = new_source['ui26_asr']
                        saved['expires'] = min(saved['expires'], source['approval_expires'])
                        saved['deadline'] = min(saved['deadline'], source['approval_deadline'])
                    self.meeting_bind(identity, stored, source['action'], held.binding)
                    source.update(held=held, connection=connection, binding=held.binding)
                except BaseException:
                    held.close()
                    raise
                old.close()
            if 'consent' not in source:
                raise PermissionError('explicit_asr_submit_required')
            self._check_source(source['binding'])
            if self.action_journal is not None:
                self.action_journal.verify(identity, source['action'])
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
        signer = self._signer(identity, current, stored)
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

    def prepare_meeting_completion(self, arguments, grants, processing, *, resume):
        """Admit the exact live source and processing ticket to the existing broker."""
        from adapters.secretary_school.broker import BrokerClient
        scope = self._scope.get()
        if scope is None or not isinstance(arguments.get('options', {}).get('_transcript_target'), dict):
            raise PermissionError('current_meeting_action_required')
        source = scope['source']
        held = source.get('held')
        if held is None or self.material_host_socket is None:
            raise PermissionError('current_meeting_source_required')
        self.action_journal.verify(scope['identity'], source['action'])
        ticket = processing._ticket
        binding = processing.binding
        material = arguments['material_ref']
        handle = held.prepare_extraction(material, ticket, binding, action='resume' if resume else 'dispatch')
        preparation = dict(source_binding=held.binding, material=material, processing_ticket=ticket,
                           processing_binding=binding)
        if resume:
            preparation['action'] = 'resume'
        response = BrokerClient(self.material_broker).call_sync('native_extraction_admit',
            dict(handle=handle, preparation=preparation, arguments=deepcopy(arguments),
                 read_envelope=grants['_material_turn'], processing_envelope=grants['_processing_turn']), {})
        if response.get('status') != 'ok' or response.get('data') != {'allowed': True}:
            raise PermissionError('current_meeting_preparation_required')
        return handle

    def commit_meeting_completion(self, handle, target):
        """Commit only after the MM publication scope exits, retaining live grants."""
        from assisthub_core.core_protocol import CoreClient
        if self._scope.get() is None or self.material_host_socket is None:
            raise PermissionError('current_meeting_action_required')
        request = dict(handle=handle, transcript_id=target['transcript_id'],
                       expected_revision=target['expected_revision'])
        receipt = CoreClient(self.material_host_socket).call('asr_archive_commit', request)
        if (not isinstance(receipt, dict) or receipt.get('outcome') not in ('saved', 'replayed')
                or receipt.get('transcript_id') != target['transcript_id']
                or type(receipt.get('revision')) is not int or receipt['revision'] < 1):
            raise PermissionError('meeting_transcript_completion_required')
        return receipt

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
            if self.action_journal is not None:
                self.action_journal.verify(source['identity'], source['action'])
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
                if 'held' in source:
                    source['held'].close()
                elif 'connection' in source:
                    self.authority.disconnect(source['connection'])
                    source['connection'].close()
                    source['peer'].close()
            self._sources.clear()
