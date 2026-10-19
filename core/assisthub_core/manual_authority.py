"""Dedicated volatile manual consent, delegated ONLY by MaterialAuthority.

Existing private CoreClient/CoreSession.material_authority(operation, args):
  manual_issue: {payload: {challenge, binding, selection}, credential}
    credential = native signer.issue(consent_event, 'manual_issue', payload).
    challenge and read binding must belong to this held source connection.
    selection is the frozen B10 ManualSelection's nine fields as JSON; use
    MaterialRef.to_dict(), [EvidenceItem.to_dict(), ...] for its typed members.
    -> {ticket: str, expires_at: number}; a read grant alone never suffices.
  manual_check/manual_release: {ticket: str, selection: same complete JSON}
    -> {allowed: bool}; accept only result['allowed'] is True. Release consumes
    the exact ticket under the same current-authority fence, once only.
  manual_revoke: {payload: {ticket, selection}, credential}
    credential = native signer.issue(stop_event, 'manual_revoke', payload).
    -> {revoked: True}. Existing material revoke also invalidates this ticket.

No restore/import/renew path. A successful check is not a release fence for a
later effect: the consuming host must release at its final consumption boundary.
This module changes no public endpoint and implements no MM consumer or fixture.
"""
from copy import deepcopy
from time import monotonic
from uuid import uuid4

from adapters.capability_contracts import EvidenceItem, MaterialRef
from .contracts import ContractError
from .material_authority import canonical, fields, AuthorityUnavailable


SELECTION_FIELDS = ('owner', 'task', 'selector', 'epoch', 'selection_revision',
                    'operation', 'material_ref', 'evidence_items', 'evidence_status')


def identity(value):
    return type(value) is str and bool(value.strip()) and value == value.strip()


def selection_identity(selection):
    """Validate frozen B10 JSON, bind ALL evidence content as well as its IDs."""
    fields(selection, SELECTION_FIELDS)
    if (any(not identity(selection[k]) for k in
            ('owner', 'task', 'selector', 'epoch', 'selection_revision')) or
            selection['operation'] != 'select_manual' or
            selection['evidence_status'] != 'ok'):
        raise PermissionError('exact_manual_selection_required')
    try:
        material = MaterialRef.from_dict(selection['material_ref'])
        items = selection['evidence_items']
        if (material.kind != 'original' or not identity(material.revision) or
                type(items) is not list or not 1 <= len(items) <= 256):
            raise ValueError()
        original = canonical(material.to_dict())
        seen = set()
        for raw in items:
            item = EvidenceItem.from_dict(raw)
            if (not identity(item.evidence_id) or item.evidence_id in seen or
                    canonical(item.material_ref.to_dict()) != original or
                    item.evidence_kind in ('original', 'web_snapshot') or
                    not item.derivation_refs):
                raise ValueError()
            seen.add(item.evidence_id)
        return canonical(selection)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise ContractError('invalid_manual_evidence') from None


class ManualAuthority:
    """Private delegate; parent owns verifier, lock, epoch and connection life."""

    def __init__(self, authority):
        self.authority = authority
        self.tickets = {}

    def disconnect(self, connection):
        for ticket, row in list(self.tickets.items()):
            if row['connection'] is connection:
                self.tickets.pop(ticket)

    def close(self):
        self.tickets.clear()

    def _current(self, row):
        parent = self.authority
        # Signed native expiration and monotonic lifetime must both be current.
        if (parent.closed or parent.verifier is None or
                monotonic() >= row['deadline'] or
                not row['issued_at'] <= parent.verifier.clock() < row['expires_at']):
            raise PermissionError('current_manual_authority_required')
        parent._grant(row['binding'])

    def _ticket(self, args):
        fields(args, ('ticket', 'selection'))
        if not identity(args['ticket']):
            raise ContractError('invalid_manual_ticket')
        selected = selection_identity(args['selection'])
        row = self.tickets.get(args['ticket'])
        if row is None or row['selection'] != selected:
            return None
        try:
            self._current(row)
        except PermissionError:
            # Observed expiry/revocation/disconnection is terminal, even if a
            # wall clock subsequently moves back inside the signed interval.
            self.tickets.pop(args['ticket'], None)
            return None
        return row

    def call(self, operation, args, connection):
        parent = self.authority
        # The parent calls us inside its existing RLock, never via a new route.
        if operation == 'manual_issue':
            event = parent._verify(args, 'manual_issue')
            payload = args['payload']
            fields(payload, ('challenge', 'binding', 'selection'))
            if (connection not in parent.sources or
                    payload['challenge'] != parent.sources[connection]):
                raise PermissionError('manual_source_epoch_required')
            row = parent._grant(payload['binding'])
            if row['connection'] is not connection:
                raise PermissionError('held_manual_source_required')
            selected = selection_identity(payload['selection'])
            selection = payload['selection']
            if (not event['text'].strip() or event['text'].lstrip().startswith('/') or
                    any(event[k] != row['event'][k] for k in ('sender', 'chat', 'profile')) or
                    any(selection[k] != row['binding'][k] for k in ('owner', 'task', 'selector', 'epoch')) or
                    canonical(selection['material_ref']) not in row['refs']):
                raise PermissionError('native_manual_consent_mismatch')
            # Exact same native consent cannot mint a replacement after release,
            # expiry or restart; TurnVerifier consumes each signed nonce once.
            claims = args['credential']['claims']
            now = parent.verifier.clock()
            lifetime = claims['expires'] - now
            if not 0 < lifetime <= 300:
                raise PermissionError('current_manual_consent_required')
            if len(self.tickets) >= 256:
                raise AuthorityUnavailable('manual_invocations_full')
            ticket = uuid4().hex
            self.tickets[ticket] = dict(connection=connection,
                binding=deepcopy(row['binding']), selection=selected,
                event=deepcopy(event), issued_at=claims['issued'], expires_at=claims['expires'],
                deadline=monotonic() + lifetime)
            return dict(ticket=ticket, expires_at=claims['expires'])
        if operation in ('manual_check', 'manual_release'):
            row = self._ticket(args)
            if operation == 'manual_release' and row is not None:
                self.tickets.pop(args['ticket'])
            return {'allowed': row is not None}
        if operation == 'manual_revoke':
            event = parent._verify(args, 'manual_revoke')
            payload = args['payload']
            row = self._ticket(payload)
            if (row is None or event['text'].strip() != '/stop' or
                    any(event[k] != row['event'][k] for k in ('sender', 'chat', 'profile'))):
                raise PermissionError('native_manual_stop_required')
            self.tickets.pop(payload['ticket'])
            return {'revoked': True}
        raise ContractError('unknown_manual_authority_operation')
