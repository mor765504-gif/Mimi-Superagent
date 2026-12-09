"""Exact browser-original ASR enrollment, delegated by MaterialAuthority.

Uses its existing verifier, held source table, lock, epoch and revoke/disconnect
fences. No new credential format, database, processing gate or recovery owner.
"""
import base64
from copy import deepcopy
import hashlib
import json
from time import monotonic
from uuid import uuid4

from adapters.capability_contracts import MaterialRef
from .material_authority import AuthorityUnavailable, canonical, fields


class ASRMaterialAuthority:
    def __init__(self, authority, store, materials, *, identity_for, native_context):
        if materials.store is not store:
            raise ValueError('asr_requires_same_core_store')
        self.authority, self.store, self.materials = authority, store, materials
        self.identity_for, self.native_context = identity_for, native_context

    def snapshot(self, selector, session_id, request_key):
        """Re-read current native session, durable job and server-owned bytes."""
        identity = self.identity_for(selector)
        if (not isinstance(identity, dict) or identity.get('authenticated') is not True or
                session_id not in identity.get('allowed_sessions', [])):
            raise PermissionError('current_asr_session_required')
        principal, profile = identity.get('principal'), identity.get('profile')
        if any(type(v) is not str or not v.strip() for v in (principal, profile)):
            raise PermissionError('current_asr_identity_required')
        with self.store._lock:
            found = self.store.conn.execute('SELECT * FROM ui26_asr_jobs WHERE '
                'principal=? AND profile=? AND session_id=? AND request_key=?',
                (principal, profile, session_id, request_key)).fetchone()
        if found is None:
            raise PermissionError('current_asr_job_required')
        row = dict(found)
        ref = MaterialRef.from_dict(json.loads(row['material_ref']))
        ref.validate()
        if (ref.kind != 'original' or ref.mime not in ('audio/wav', 'audio/x-wav', 'audio/mpeg', 'audio/flac', 'audio/ogg', 'audio/webm') or
                ref.source_ref != dict(surface='ui26-attachments', session_id=session_id,
                                       request_key=row['upload_request_key']) or
                ref.revision != row['upload_request_key']):
            raise PermissionError('exact_browser_original_required')
        query = dict(session_id=session_id, request_key=row['upload_request_key'])
        from adapters.multimodal.intake import _IntakeError
        try:
            registered = self.materials.call('lookup', query, identity)
            original = self.materials.call('original', query, identity)
        except (ValueError, PermissionError, OSError, _IntakeError) as error:
            raise PermissionError('current_registered_original_required') from error
        if (registered.get('status') not in ('registered', 'bound') or
                registered.get('material_ref') != ref.to_dict()):
            raise PermissionError('current_registered_original_required')
        raw = base64.b64decode(original['content_base64'], validate=True)
        if (original['material_ref'] != ref.to_dict() or original['bytes'] != len(raw) or
                hashlib.sha256(raw).hexdigest() != ref.sha256):
            raise PermissionError('exact_browser_bytes_required')
        ctx = self.native_context(deepcopy(identity), deepcopy(row))
        owner = canonical([principal, profile])
        expected = dict(owner_ref=owner, chat_id=session_id, profile_ref=profile,
                        task_ref=row['task_ref'], attempt_id=row['attempt_id'])
        if (not isinstance(ctx, dict) or any(ctx.get(k) != v for k, v in expected.items()) or
                type(ctx.get('host_ref')) is not str or not ctx['host_ref'].strip()):
            raise PermissionError('current_native_asr_binding_required')
        from adapters.multimodal.production import MMJobStore
        mm = ctx.get('job_store')
        registry = self.materials._registry(principal, profile, ref.mime)
        if (not isinstance(mm, MMJobStore) or ctx.get('blob_root') != registry.root or
                mm.guard.root != registry.root or registry.owner != owner or
                registry.state.guard is not mm.guard):
            raise PermissionError('same_asr_recovery_owner_required')
        supplied = ctx.get('material_registry')
        if supplied is not None and (supplied.root != registry.root or supplied.owner != owner or
                                     supplied.state.guard is not mm.guard):
            raise PermissionError('same_asr_recovery_owner_required')
        status = mm.guard.status()
        if status['state'] != 'READY':
            raise PermissionError('current_asr_recovery_required')
        mm.guard.assert_epoch(status['store_epoch'], ready=True)
        if registry.content(ref) != raw:
            raise PermissionError('exact_browser_bytes_required')
        ctx = dict(ctx, material_registry=registry, resolve_blob=registry.resolve)
        for name in ('audio_profile', 'audio_source', 'audio_upload'):
            ctx.setdefault(name, getattr(registry, name))
        return identity, row, ctx, ref, status['store_epoch']

    @staticmethod
    def selection(selector, row, ctx, ref, epoch):
        return dict(selector=selector, session_id=row['session_id'], request_key=row['request_key'],
                    task_ref=row['task_ref'], attempt_id=row['attempt_id'], host_ref=ctx['host_ref'],
                    store_id=ctx['job_store'].guard.status()['store_id'], store_epoch=epoch,
                    material_ref=ref.to_dict(), options=json.loads(row['options']))

    def current(self, source, *, allow_expired=False, allow_recovery_epoch=False):
        saved = source['ui26_asr']
        if not allow_expired and (saved['expired'] or monotonic() >= saved['deadline'] or
                not saved['issued'] <= self.authority.verifier.clock() < saved['expires']):
            saved['expired'] = True  # observed expiry is terminal until a new explicit submit
            raise PermissionError('current_asr_consent_required')
        selected = saved['selection']
        _, row, ctx, ref, epoch = self.snapshot(selected['selector'], selected['session_id'], selected['request_key'])
        actual = self.selection(selected['selector'], row, ctx, ref, epoch)
        if allow_recovery_epoch:
            actual['store_epoch'] = selected['store_epoch']
        if actual != selected:
            raise PermissionError('current_native_asr_binding_required')

    def issue(self, packet, connection):
        parent = self.authority
        event = parent._verify(packet, 'ui26_asr_source_issue')
        payload = packet['payload']
        fields(payload, ('challenge', 'selection'))
        selected = payload['selection']
        fields(selected, ('selector', 'session_id', 'request_key', 'task_ref', 'attempt_id',
                          'host_ref', 'store_id', 'store_epoch', 'material_ref', 'options'))
        if (connection not in parent.sources or payload['challenge'] != parent.sources[connection] or
                not parent._alive(connection)):
            raise PermissionError('held_asr_source_required')
        _, row, ctx, ref, epoch = self.snapshot(selected['selector'], selected['session_id'], selected['request_key'])
        if (selected != self.selection(selected['selector'], row, ctx, ref, epoch) or
                event.get('sender') != ctx['owner_ref'] or event.get('chat') != row['session_id'] or
                event.get('profile') != row['profile'] or
                event.get('event_id') != 'ui26-asr-source:'+row['attempt_id'] or
                not event.get('text', '').strip() or event['text'].lstrip().startswith('/')):
            raise PermissionError('exact_asr_source_binding_required')
        prior = next((s for s in parent.grants.values() if s['connection'] is connection), None)
        if prior is not None:
            same_origin = dict(selected, store_epoch=prior.get('ui26_asr', {}).get('selection', {}).get('store_epoch'))
            if (not prior['active'] or 'ui26_asr' not in prior or
                    prior['ui26_asr']['selection'] != same_origin or not parent._alive(connection)):
                raise PermissionError('material_task_conflict')
            # Explicit re-consent may cross a legitimate fence of the SAME MM
            # authority, never change original/job/host or resurrect revocation.
            self.current(prior, allow_expired=True, allow_recovery_epoch=True)
        elif len(parent.grants) >= 128:
            raise AuthorityUnavailable('material_sources_full')
        generation = prior['generation']+1 if prior else 1
        binding = dict(selector=prior['binding']['selector'] if prior else uuid4().hex,
                       owner=ctx['owner_ref'], chat=row['session_id'], profile=row['profile'],
                       event_id=event['event_id'], task=row['task_ref'], epoch=parent.epoch, generation=generation)
        claims = packet['credential']['claims']
        lifetime = claims['expires'] - parent.verifier.clock()
        if not 0 < lifetime <= 300:
            raise PermissionError('current_asr_consent_required')
        parent.grants[binding['selector']] = dict(binding=binding, connection=connection,
            event=deepcopy(event), refs=[canonical(ref.to_dict())], active=True, generation=generation,
            ui26_asr=dict(selection=deepcopy(selected), issued=claims['issued'], expires=claims['expires'],
                          deadline=monotonic()+lifetime, expired=False))
        return dict(binding)

    def begin(self, packet, connection):
        parent = self.authority
        event = parent._verify(packet, 'material_read')
        payload = packet['payload']
        fields(payload, ('binding', 'material', 'action', 'tool', 'arguments'))
        source = parent._grant(payload['binding'])
        if 'ui26_asr' not in source:
            raise PermissionError('exact_asr_source_binding_required')
        selected = source['ui26_asr']['selection']
        _, row, _, _, _ = self.snapshot(selected['selector'], selected['session_id'], selected['request_key'])
        arguments = payload['arguments']
        fields(arguments, ('material_ref', 'options'))
        options = deepcopy(arguments['options'])
        if not isinstance(options, dict):
            raise PermissionError('exact_asr_read_required')
        resume = options.pop('job_ref', None)
        if (event != source['event'] or payload['tool'] != 'transcribe_audio' or payload['action'] != 'read' or
                payload['material'] != selected['material_ref'] or arguments['material_ref'] != payload['material'] or
                options != json.loads(row['options']) or resume not in (None, row['attempt_id'])):
            raise PermissionError('exact_asr_read_required')
        if len(parent.tickets) >= 256:
            raise AuthorityUnavailable('material_invocations_full')
        ticket = uuid4().hex
        parent.tickets[ticket] = dict(connection=source['connection'], binding=dict(source['binding']),
                                     material=canonical(payload['material']), action='read')
        return dict(ticket=ticket, binding=dict(source['binding']))

    def validate_processing(self, args):
        """Browser sources keep the existing processing gate AND exact job binding.

        School sources continue through ProcessingAuthority unchanged. This hook
        only recognizes this delegate's held tasks; no new processing issuer.
        """
        binding = args.get('binding')
        if not isinstance(binding, dict) or not isinstance(binding.get('principal'), dict):
            return  # existing processing shape validator rejects malformed input
        task = binding['principal'].get('task')
        source = next((row for row in self.authority.grants.values() if
                       'ui26_asr' in row and row['binding']['task'] == task), None)
        if source is None:
            return  # existing held-source lookup remains authoritative
        self.authority._grant(source['binding'])
        selection = source['ui26_asr']['selection']
        _, row, ctx, ref, epoch = self.snapshot(selection['selector'], selection['session_id'], selection['request_key'])
        from adapters.multimodal.service import processing_binding
        options = json.loads(row['options'])
        exact = []
        for current in (options, dict(options, job_ref=row['attempt_id'])):
            arguments = dict(material_ref=ref.to_dict(), options=current)
            exact.append(processing_binding(ctx, ref, 'transcribe_audio', arguments, row['attempt_id'], epoch))
        if binding not in exact:
            raise PermissionError('exact_asr_processing_binding_required')

    def processing_revoked(self, args):
        """After successful native revoke, close this browser consent lifecycle.

        Otherwise an automatic resume could sign the remembered approval again.
        Reuse the parent's revocation fence; do not keep a second ticket registry.
        """
        binding = args['payload']['binding']
        for source in self.authority.grants.values():
            if ('ui26_asr' in source and
                    source['binding']['task'] == binding['principal']['task'] and
                    canonical(binding['material_ref']) in source['refs']):
                source['active'] = False
                source['generation'] += 1
