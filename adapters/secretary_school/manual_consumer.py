"""Thin host-only Share selection -> School observation consumer.

Calls B10's real select_manual_evidence with a host-supplied selection authority.
Successful selection never authorizes import. Missing, refused or incomplete
inputs remain unknown at this consumer; B10's refusal gaps are retained.

The phase-B host ObservationPort must implement (not yet a B07 public API):
  check_manual_import(selection, *, binding, event, credential) -> exactly True
  submit_manual(observation, *, binding, event, credential, observed_at) -> dict
The latter owns original-intent persistence/replay, current purpose-specific
consent at the effective commit/release boundary, Core IPC, and canonical
receipt readback. Its success is {status:'ok', data:{receipts:[receipt],
unchanged:bool}, gaps:[]}. A bare ingest response is NOT this port.

Binding is trusted host configuration, never model/material input. Required
fields are owner/chat/profile, task/selector/epoch/selection_revision,
operation='import_student_manual', school_selector, typed school_ref and exact
typed material_ref. It explicitly maps one selection to one full School ref.
The host gate must verify ALL fields, selected evidence, signed original intent
and current connection/generation. Local pre/post checks cannot by themselves
prove atomicity with revocation; real B10/B07/Core wiring remains a separate gate.

No database, checkpoint, grant, signature, model, network, or automatic retry.
An unknown result (including release failure after submit) may have committed;
only phase B's durable original-intent recovery may reconcile it. This object caches
no authority or receipts, including across calls or consumer reconstruction.
"""
from collections.abc import Mapping
from copy import deepcopy

from adapters.capability_contracts import CapabilityResult, EvidenceItem, MaterialRef
from adapters.share_intake.manual_selection import select_manual_evidence
from assisthub_core import contracts
from .identity import SchoolObjectRef
from .manual_provider import ManualProvider


_SELECTION_FIELDS = ('owner', 'task', 'selector', 'epoch', 'selection_revision')
_BINDING_FIELDS = frozenset((*_SELECTION_FIELDS, 'chat', 'profile', 'operation',
    'school_selector', 'school_ref', 'material_ref'))


def _result(status, gap):
    return {'status': status, 'data': None, 'gaps': [gap]}


def _canonical(value):
    return contracts.canonical_json(_json(value))


def _json(value):
    # Canonical JSON comparison retains int/string/bool distinctions in native
    # IDs and nested provenance; ordinary Python equality does not.
    if type(value) in (MaterialRef, EvidenceItem, SchoolObjectRef):
        return value.to_dict()
    if isinstance(value, Mapping):
        return {key: _json(child) for key, child in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json(child) for child in value]
    return value


def _field(selection, name):
    return selection[name] if isinstance(selection, Mapping) else getattr(selection, name)


def _selection_snapshot(selection):
    if type(_field(selection, 'evidence_items')) is not tuple:
        raise ValueError('manual_evidence_tuple_required')
    return _canonical({name: _field(selection, name) for name in
        (*_SELECTION_FIELDS, 'operation', 'material_ref', 'evidence_items', 'evidence_status')})


def _binding_snapshot(binding, event):
    if not isinstance(binding, Mapping) or set(binding) != _BINDING_FIELDS:
        raise ValueError('manual_binding_required')
    if binding['operation'] != 'import_student_manual':
        raise ValueError('manual_import_purpose_required')
    for name in (*_SELECTION_FIELDS, 'chat', 'profile', 'school_selector'):
        value = binding[name]
        if type(value) is not str or not value.strip() or value != value.strip():
            raise ValueError('manual_binding_required')
    ref = binding['school_ref']
    if (type(ref) is not SchoolObjectRef or ref.term_ref is None or ref.cohort_ref is None
            or type(binding['material_ref']) is not MaterialRef):
        raise ValueError('manual_complete_scope_required')
    # Re-run the frozen ref validators at the boundary, not a guessed source
    # identity inferred from an excerpt, filename or adjacent course.
    SchoolObjectRef.from_dict(ref.to_dict())
    if not isinstance(event, Mapping) or any(event.get(key) != binding[field]
            for key, field in (('sender', 'owner'), ('chat', 'chat'), ('profile', 'profile'))):
        raise ValueError('manual_principal_required')
    if type(event.get('event_id')) is not str or not event['event_id'].strip():
        raise ValueError('manual_event_required')
    text = 'student input manual ' + binding['school_selector'] + ' ' + binding['selector']
    if event.get('text') not in (text, '/' + text):
        raise ValueError('manual_original_intent_required')
    return _canonical({'binding': binding, 'event': event})


def _observation(selected, selection, binding):
    if _field(selection, 'evidence_status') != 'ok':
        raise ValueError('manual_selection_changed')
    data = selected.data
    if not isinstance(data, Mapping) or data.get('official') is not False or data.get('official_compliance') is not False:
        raise ValueError('manual_observation_authority_invalid')
    for field in (*_SELECTION_FIELDS, 'operation', 'material_ref', 'evidence_items'):
        if _canonical(data[field]) != _canonical(_field(selection, field)):
            raise ValueError('manual_selection_changed')
    if data['operation'] != 'select_manual' or any(data[k] != binding[k] for k in _SELECTION_FIELDS):
        raise ValueError('manual_selection_binding_mismatch')
    material, items = data['material_ref'], data['evidence_items']
    if (type(material) is not MaterialRef or material.kind != 'original'
            or _canonical(material) != _canonical(binding['material_ref'])
            or type(items) is not tuple or not items):
        raise ValueError('manual_typed_evidence_required')
    ids = set()
    for item in items:
        if (type(item) is not EvidenceItem or type(item.material_ref) is not MaterialRef
                or _canonical(item.material_ref) != _canonical(material)
                or item.evidence_kind in ('original', 'web_snapshot')
                or not item.derivation_refs or item.evidence_id in ids):
            raise ValueError('manual_evidence_provenance_mismatch')
        item.validate()
        ids.add(item.evidence_id)
    return ManualProvider(binding['school_ref'], material, items,
                          category='document').read_material().observations[0]


class ManualSchoolConsumer:
    def __init__(self, observation_port, *, selection_authority=None):
        self.selection_authority = selection_authority
        self.observation_port = observation_port

    def _current(self, selection, binding, event, credential):
        try:
            return self.observation_port.check_manual_import(selection,
                binding=binding, event=event, credential=credential) is True
        except Exception:
            return False

    def consume(self, selection, *, binding, event, credential, observed_at):
        try:
            snapshot = _binding_snapshot(binding, event)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return _result('unknown', 'manual_import_binding_required')
        try:
            selected = select_manual_evidence(selection, authority=self.selection_authority)
        except Exception:
            return _result('unknown', 'current_manual_selection_required')
        if type(selected) is not CapabilityResult:
            return _result('unknown', 'manual_typed_selection_result_required')
        if selected.status != 'ok':
            result = _result('unknown', 'manual_selection_not_ready')
            result['gaps'].extend(selected.gaps)
            return result
        try:
            selection_snapshot = _selection_snapshot(selection)
            observation = _observation(selected, selection, binding)
            envelope = observation.to_envelope('manual', observed_at)
            if _binding_snapshot(binding, event) != snapshot:
                raise ValueError('manual_binding_changed')
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return _result('unknown', 'manual_selection_or_scope_invalid')
        if not self._current(selection, binding, event, credential):
            return _result('unknown', 'current_manual_import_required')
        try:
            if (_binding_snapshot(binding, event) != snapshot
                    or _selection_snapshot(selection) != selection_snapshot):
                raise ValueError('manual_binding_changed')
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return _result('unknown', 'manual_import_binding_changed')
        try:
            response = self.observation_port.submit_manual(observation,
                binding=binding, event=event, credential=credential, observed_at=observed_at)
            if not isinstance(response, dict) or response.get('status') != 'ok':
                return _result('unknown', 'manual_import_unconfirmed')
            data = response['data']
            if (response.get('gaps') != [] or not isinstance(data, dict)
                    or set(data) != {'receipts', 'unchanged'}
                    or type(data['unchanged']) is not bool
                    or type(data['receipts']) is not list or len(data['receipts']) != 1):
                raise ValueError('manual_receipt_required')
            receipt = contracts.validate_receipt(data['receipts'][0])
            if (receipt['status'] not in contracts.SPOOL_RELEASABLE
                    or receipt['idempotency_key'] != envelope['idempotency_key']
                    or receipt['content_hash'] != envelope['content_hash']):
                raise ValueError('manual_receipt_mismatch')
            result = deepcopy(response)
            if (not self._current(selection, binding, event, credential)
                    or _binding_snapshot(binding, event) != snapshot
                    or _selection_snapshot(selection) != selection_snapshot):
                return _result('unknown', 'manual_import_release_unconfirmed')
            return result
        except Exception:
            # No retry, even if the host committed before losing its response.
            # Never leak exception text or a receipt lacking canonical readback.
            return _result('unknown', 'manual_import_unconfirmed')
