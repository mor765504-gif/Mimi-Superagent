"""Volatile MM-PROCESS/1 delegate on the existing private material route.

The native signer attests host, attempt, canonical argument hash and MM epoch.
Core does not own/read the MM job store. Its held source registry establishes
actor, task and original material independently of that signed attestation.
Only a separately signed explicit processing event can open this gate; the
native signer must obtain actual processing consent before signing this purpose.
"""
from copy import deepcopy
import json
import re
from time import monotonic
from uuid import uuid4

from adapters.capability_contracts import MaterialRef
from .contracts import ContractError
from .material_authority import AuthorityUnavailable, canonical, fields


def identity(value):
    return type(value) is str and bool(value.strip()) and value == value.strip()


def binding_identity(binding):
    fields(binding, ('contract', 'principal', 'material_ref', 'operation',
                     'arguments_sha256', 'attempt_id', 'store_epoch'))
    fields(binding['principal'], ('owner', 'chat', 'profile', 'host', 'task'))
    if (binding['contract'] != 'MM-PROCESS/1' or
            binding['operation'] not in ('transcribe_audio', 'inspect_visual', 'parse_document') or
            any(not identity(v) for v in binding['principal'].values()) or
            not identity(binding['attempt_id']) or not identity(binding['store_epoch']) or
            type(binding['arguments_sha256']) is not str or
            not re.fullmatch('[0-9a-f]{64}', binding['arguments_sha256'])):
        raise PermissionError('exact_processing_binding_required')
    fields(binding['material_ref'], ('source_ref', 'revision', 'sha256', 'mime',
          'original_name', 'blob_ref', 'fetched_at', 'locators', 'kind'))
    try:
        ref = MaterialRef.from_dict(binding['material_ref'])
        ref.validate()
        if ref.kind != 'original':
            raise ValueError()
        return canonical(binding)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise ContractError('invalid_processing_material') from None


class ProcessingAuthority:
    """Parent owns the lock, verifier, source registry and revocation lifecycle."""

    def __init__(self, authority):
        self.authority = authority
        self.tickets = {}

    def disconnect(self, connection):
        for ticket, row in list(self.tickets.items()):
            if row['connection'] is connection:
                self.tickets.pop(ticket)

    def close(self):
        self.tickets.clear()

    def _source(self, binding):
        parent = self.authority
        principal = binding['principal']
        for source in parent.grants.values():
            native = source['binding']
            if (all(principal[k] == native[k] for k in ('owner', 'chat', 'profile', 'task')) and
                    canonical(binding['material_ref']) in source['refs']):
                parent._grant(native)
                if source['connection'] not in parent.sources:
                    break
                return source
        raise PermissionError('held_processing_source_required')

    def _current(self, row):
        parent = self.authority
        if (parent.closed or parent.verifier is None or
                monotonic() >= row['deadline'] or
                not row['issued_at'] <= parent.verifier.clock() < row['expires_at']):
            raise PermissionError('current_processing_authority_required')
        source = parent._grant(row['source_binding'])
        if 'ui26_native' in source:
            if row.get('ui26_read_approval') != source['ui26_native'].get('approval'):
                raise PermissionError('ui26_read_approval_changed')
            parent.ui26_native_source.processing_event(source, row['event'], json.loads(row['binding']))
        if row['connection'] not in parent.sources:
            raise PermissionError('held_processing_source_required')

    def _ticket(self, ticket, binding):
        if not identity(ticket):
            raise ContractError('invalid_processing_ticket')
        encoded = binding_identity(binding)
        row = self.tickets.get(ticket)
        if row is None or row['binding'] != encoded:
            return None
        try:
            self._current(row)
        except PermissionError:
            self.tickets.pop(ticket, None)
            return None
        return row

    def call(self, operation, args, connection):
        parent = self.authority
        if operation == 'processing_begin':
            fields(args, ('envelope', 'binding'))
            encoded = binding_identity(args['binding'])
            packet = args['envelope']
            event = parent._verify(packet, 'processing_issue')
            payload = packet['payload']
            fields(payload, ('binding', 'allowed_actions', 'consent'))
            if canonical(payload['binding']) != encoded:
                raise PermissionError('processing_binding_mismatch')
            actions = payload['allowed_actions']
            if (type(actions) is not list or not actions or
                    any(type(a) is not str or a not in ('dispatch', 'resume', 'release') for a in actions) or
                    len(actions) != len(set(actions))):
                raise PermissionError('explicit_processing_actions_required')
            consent = payload['consent']
            fields(consent, ('kind', 'event_id', 'action'))
            source = self._source(args['binding'])
            # A read/upload source event cannot be relabelled as a new approval.
            # Structured approval is attested by the separate signing purpose;
            # native event text alone is never parsed into authority here.
            if ('ui26_native' in source and event['event_id'] == source['ui26_native'].get('approval', {}).get('event_id')):
                raise PermissionError('distinct_ui26_processing_approval_required')
            if (consent['kind'] != 'explicit_processing_approval' or
                    consent['event_id'] != event['event_id'] or
                    consent['action'] != args['binding']['operation'] or
                    not identity(consent['event_id']) or
                    event['event_id'] == source['event']['event_id'] or
                    not event['text'].strip() or event['text'].lstrip().startswith('/') or
                    any(event[k] != source['event'][k] for k in ('sender', 'chat', 'profile'))):
                raise PermissionError('native_processing_consent_mismatch')
            if 'ui26_native' in source:
                parent.ui26_native_source.processing_event(source, event, args['binding'])
            claims = packet['credential']['claims']
            lifetime = claims['expires'] - parent.verifier.clock()
            if not 0 < lifetime <= 300:
                raise PermissionError('current_processing_consent_required')
            if len(self.tickets) >= 256:
                raise AuthorityUnavailable('processing_invocations_full')
            ticket = uuid4().hex
            self.tickets[ticket] = dict(binding=encoded, actions=tuple(actions),
                source_binding=deepcopy(source['binding']), connection=source['connection'],
                event=deepcopy(event), issued_at=claims['issued'], expires_at=claims['expires'],
                deadline=monotonic() + lifetime)
            if 'ui26_native' in source:
                self.tickets[ticket]['ui26_read_approval'] = deepcopy(source['ui26_native']['approval'])
            return dict(ticket=ticket, binding=deepcopy(args['binding']), allowed_actions=list(actions))
        if operation in ('processing_check', 'processing_release'):
            fields(args, ('ticket', 'binding', 'action'))
            row = self._ticket(args['ticket'], args['binding'])
            action = args['action']
            allowed = (row is not None and type(action) is str and action in row['actions'] and
                       (operation != 'processing_release' or action == 'release'))
            # MM-PROCESS/1 release is a repeatable CURRENT publication fence,
            # not lease disposal. No state/side effect is repeated here.
            return {'allowed': bool(allowed)}
        if operation == 'processing_revoke':
            event = parent._verify(args, 'processing_revoke')
            payload = args['payload']
            fields(payload, ('ticket', 'binding'))
            row = self._ticket(payload['ticket'], payload['binding'])
            if (row is None or event['text'].strip() != '/stop' or
                    any(event[k] != row['event'][k] for k in ('sender', 'chat', 'profile'))):
                raise PermissionError('native_processing_stop_required')
            self.tickets.pop(payload['ticket'])
            return {'revoked': True}
        raise ContractError('unknown_processing_authority_operation')
