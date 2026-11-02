"""Host-only selection of existing typed evidence, with no effects or cache.

This leaf neither loads originals nor derives evidence. The trusted producer
supplies capability/v1 objects and its actual status. A trusted host supplies
the authority port; neither input is a public MCP/model authorization surface.
Generic material read permission is insufficient for manual selection.
"""
from dataclasses import dataclass
import json
from typing import Protocol

from adapters.capability_contracts import (
    CAPABILITY_STATUSES, CapabilityResult, EvidenceItem, MaterialRef,
)


@dataclass(frozen=True)
class ManualSelection:
    """Exact host-owned selection; references and evidence confer no permission."""
    owner: str
    task: str
    selector: str
    epoch: str
    selection_revision: str
    operation: str
    material_ref: MaterialRef
    evidence_items: tuple[EvidenceItem, ...]
    evidence_status: str


class ManualAuthorityPort(Protocol):
    def check_manual(self, selection: ManualSelection) -> bool:
        """Return exactly True only for this complete, current manual selection.

        The host adapter must check the existing Core purpose-specific manual
        grant/ticket, full owner/task/selector/material/selection revision,
        evidence identity, operation and current epoch/connection/revocation.
        A stored receipt or a generic read grant cannot implement this port.
        No grant is issued, renewed or restored by this leaf. Real Core/host
        integration and atomic check-to-release semantics need separate proof.
        """
        ...


def _result(status, gap):
    return CapabilityResult(status, None, (), (gap,), (), None)


def _current(authority, selection):
    try:
        return authority.check_manual(selection) is True
    except Exception:
        # EOF, revocation, unconfigured transport and uncertain replies all deny.
        return False


def _canonical(material):
    # Dataclass equality would conflate source IDs such as integer 1 and True.
    return json.dumps(material.to_dict(), sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), allow_nan=False)


def select_manual_evidence(selection, *, authority=None):
    """Return typed selected evidence only; ok never means imported/published.

    There is no cache, I/O, provider call, Core write or external delivery.
    Non-ok producer results release no evidence and are never promoted to ok.
    Host callers must retain the real manual authority through consumption;
    this pure leaf checks it before inspection and immediately before return.
    """
    if type(selection) is not ManualSelection:
        return _result('failed', 'manual_typed_selection_required')
    if (selection.operation != 'select_manual' or any(
            type(value) is not str or not value.strip() or value != value.strip()
            for value in (selection.owner, selection.task, selection.selector,
                          selection.epoch, selection.selection_revision))):
        return _result('needs_authorization', 'exact_manual_selection_binding_required')
    if not _current(authority, selection):
        return _result('needs_authorization', 'current_manual_selection_required')

    if type(selection.evidence_status) is not str or selection.evidence_status not in CAPABILITY_STATUSES:
        return _result('failed', 'manual_producer_status_invalid')
    if selection.evidence_status != 'ok':
        # No producer job is owned here; do not invent a running job or claim
        # that a missing selected item is a covered, genuinely empty result.
        status = ('unavailable' if selection.evidence_status in ('empty', 'running')
                  else selection.evidence_status)
        return _result(status, 'manual_evidence_not_ready')

    material, items = selection.material_ref, selection.evidence_items
    if (type(material) is not MaterialRef or material.kind != 'original'
            or type(items) is not tuple or not items):
        return _result('unavailable', 'manual_typed_evidence_required')
    try:
        original = _canonical(material)
        ids = set()
        for item in items:
            if type(item) is not EvidenceItem:
                return _result('unavailable', 'manual_typed_evidence_required')
            item.validate()
            if (type(item.material_ref) is not MaterialRef
                    or _canonical(item.material_ref) != original
                    or item.evidence_kind in ('original', 'web_snapshot')
                    or not item.derivation_refs or item.evidence_id in ids):
                return _result('unavailable', 'manual_evidence_provenance_mismatch')
            ids.add(item.evidence_id)
        result = CapabilityResult('ok', dict(
            owner=selection.owner, task=selection.task, selector=selection.selector,
            epoch=selection.epoch, selection_revision=selection.selection_revision,
            operation=selection.operation, material_ref=material, evidence_items=items,
            official=False, official_compliance=False),
            tuple(item.evidence_id for item in items), (), (), None)
    except (ValueError, TypeError, KeyError, RecursionError):
        return _result('unavailable', 'manual_evidence_provenance_mismatch')
    # Constructing a result validates/freezes all data. Check again AFTER that
    # work, and never return the constructed payload if consent has ended.
    if not _current(authority, selection):
        return _result('needs_authorization', 'current_manual_selection_required')
    return result
