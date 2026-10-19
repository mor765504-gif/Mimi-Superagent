"""Host-injected current release authority and existing-receipt recovery.

Bindings are identity, never grants. No database, authority cache, sender or
automatic retry lives here. The real host must authenticate the principal,
check the current epoch/revocation, and consult its canonical receipt store.
"""
from copy import deepcopy
from dataclasses import dataclass
import json
import re

from adapters.capability_contracts.models import json_value
from .cache import ID_RE


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def _text(value):
    return (isinstance(value, str) and 0 < len(value) <= 4096
            and value.strip() == value and not any(ord(c) < 32 for c in value))


@dataclass(frozen=True, init=False)
class ReleaseBinding:
    """Construct only from trusted host context, never model/query/cache grants.

    content_sha256 identifies released bytes; material_ref identifies their
    exact source material (which can differ for a derivation). External intents
    also bind the fixed destination and original request's idempotency key.
    """
    _material_json: str
    principal: str
    operation: str
    epoch: str
    snapshot_id: str
    content_sha256: str
    destination: str | None
    idempotency_key: str | None

    def __init__(self, *, material_ref, principal, operation, epoch, snapshot_id,
                 content_sha256, destination=None, idempotency_key=None):
        if not isinstance(material_ref, dict) or not material_ref:
            raise ValueError('release_material_required')
        json_value(material_ref)
        material_json = _canonical(material_ref)
        if len(material_json.encode()) > 65536:
            raise ValueError('release_material_too_large')
        if not _text(principal) or not _text(epoch):
            raise ValueError('release_principal_epoch_required')
        if operation not in ('download', 'export', 'publish', 'deliver'):
            raise ValueError('release_operation_invalid')
        if not isinstance(snapshot_id, str) or not ID_RE.fullmatch(snapshot_id):
            raise ValueError('release_snapshot_invalid')
        if not isinstance(content_sha256, str) or not re.fullmatch('[0-9a-f]{64}', content_sha256):
            raise ValueError('release_digest_invalid')
        if operation in ('publish', 'deliver'):
            if not _text(destination) or not _text(idempotency_key):
                raise ValueError('external_intent_binding_required')
        elif destination is not None or idempotency_key is not None:
            raise ValueError('local_release_has_no_external_target')
        for key, value in dict(_material_json=material_json, principal=principal, operation=operation,
                epoch=epoch, snapshot_id=snapshot_id, content_sha256=content_sha256,
                destination=destination, idempotency_key=idempotency_key).items():
            object.__setattr__(self, key, value)

    @property
    def material_ref(self):
        return json.loads(self._material_json)

    def to_dict(self):
        return dict(material_ref=self.material_ref, principal=self.principal, operation=self.operation,
                    epoch=self.epoch, snapshot_id=self.snapshot_id, content_sha256=self.content_sha256,
                    destination=self.destination, idempotency_key=self.idempotency_key)

    def with_changes(self, **fields):
        return type(self)(**dict(self.to_dict(), **fields))


def require_current(authority, binding, *, operation, snapshot_id=None,
                    content_sha256=None, material_ref=None):
    """Fresh decision at the release boundary. Only literal True permits.

    authorize(binding) must verify live policy and epoch for this exact intent.
    This port deliberately cannot use Core's existing read-only material grant
    as export/publish/delivery permission. Exceptions fail closed.
    """
    if (not isinstance(binding, ReleaseBinding) or binding.operation != operation
            or snapshot_id is not None and binding.snapshot_id != snapshot_id
            or content_sha256 is not None and binding.content_sha256 != content_sha256):
        raise PermissionError('release_binding_mismatch')
    if material_ref is not None:
        try:
            if _canonical(material_ref) != binding._material_json:
                raise PermissionError('release_binding_mismatch')
        except (TypeError, ValueError) as exc:
            raise PermissionError('release_material_invalid') from exc
    try:
        allowed = authority.authorize(binding)
    except Exception as exc:
        raise PermissionError('current_release_authority_unavailable') from exc
    if allowed is not True:
        raise PermissionError('current_release_authority_required')


def snapshot_material(meta):
    """Identity only; legacy share snapshots can be authorized by their host.

    Derived snapshots keep source identity while content_sha256 pins output.
    A snapshot lacking a Core material reference does NOT acquire a Core grant.
    """
    for field in ('material_ref', 'derived_from'):
        if field in meta:
            value = meta[field]
            if not isinstance(value, dict) or not value:
                raise PermissionError('release_material_invalid')
            return value
    return dict(kind='snapshot', snapshot_id=meta['snapshot_id'], sha256=meta['content_sha256'])


def manual_provenance(*values):
    """B10/host must retain this marker; selected content is never official."""
    for value in values:
        if not isinstance(value, dict):
            continue
        source = value.get('source_ref')
        if (value.get('provenance') == 'manual_selected' or value.get('source_type') == 'manual_selected'
                or isinstance(source, dict) and source.get('provenance') == 'manual_selected'):
            return dict(provenance='manual_selected', official=False,
                        provenance_label='Manual selected content; not an official source.')
    return {}


def recovery_plan(binding, *, receipts=None, authority=None):
    """Inspect an existing canonical lookup, never perform or record a send.

    lookup(binding) returns status, exact serialized binding, and (when
    confirmed) a real receipt_id plus original transport fields. Only an exact
    `absent` observation for this epoch permits a current-authority ready
    decision. None/errors/unknown are NOT absence. ready is not a reservation;
    the host still owns atomic idempotent dispatch and its real receipt gate.
    """
    def result(action, reason=None, receipt=None):
        return dict(action=action, reason=reason, dispatched=False, receipt=receipt)

    if not isinstance(binding, ReleaseBinding) or binding.operation not in ('publish', 'deliver'):
        return result('refused', 'external_release_binding_required')
    try:
        row = deepcopy(receipts.lookup(binding))
        if not isinstance(row, dict):
            return result('reconcile', 'delivery_outcome_unknown')
        recorded = ReleaseBinding(**row['binding'])
    except Exception:
        return result('reconcile', 'delivery_outcome_unknown')
    # Epoch changes invalidate permission, not an already confirmed external
    # effect. Every other field must match; never adopt another intent's send.
    if recorded.with_changes(epoch=binding.epoch) != binding:
        return result('reconcile', 'delivery_receipt_binding_mismatch')
    if row.get('status') == 'confirmed' and _text(row.get('receipt_id')):
        return result('report_confirmed', receipt=row)
    if (row.get('status') != 'absent' or recorded != binding
            or set(row) != {'status', 'binding'}):
        return result('reconcile', 'delivery_outcome_unknown')
    try:
        require_current(authority, binding, operation=binding.operation)
    except PermissionError:
        return result('refused', 'current_release_authority_required')
    return result('ready')
