"""Private Core transport for B10; issuance and installation belong to the host.

The host supplies a native-issued volatile manual ticket and keeps its issuing
CoreSession open through final release. No signing, issuance, restore or generic
read-to-manual conversion occurs here. This is not a public/model input API.
"""
from assisthub_core.core_protocol import CoreClient, CoreSession

from adapters.capability_contracts import CapabilityResult
from .manual_selection import (
    ManualAuthorityPort, ManualSelection, select_manual_evidence,
)


def manual_selection_payload(selection: ManualSelection) -> dict:
    """Serialize the frozen nine-field selection, including complete evidence."""
    if type(selection) is not ManualSelection:
        raise ValueError('manual_typed_selection_required')
    return dict(owner=selection.owner, task=selection.task,
        selector=selection.selector, epoch=selection.epoch,
        selection_revision=selection.selection_revision, operation=selection.operation,
        material_ref=selection.material_ref.to_dict(),
        evidence_items=[item.to_dict() for item in selection.evidence_items],
        evidence_status=selection.evidence_status)


class CoreManualAuthority:
    """Adapt a host-issued ticket to the unchanged non-consuming check port.

    ``source`` retains the actual issuing session, without closing or reconnecting
    it. The host owns its lifetime and native issuance. Core validates ticket,
    complete selection and current source authority on every call; possession of
    this object alone grants nothing. Release is a separate, consuming operation.
    """

    def __init__(self, *, client: CoreClient, source: CoreSession, ticket: str):
        self._client = client
        self._source = source
        self._ticket = ticket

    def _decision(self, operation, selection):
        try:
            if (not isinstance(self._client, CoreClient) or
                    not isinstance(self._source, CoreSession) or
                    getattr(self._source, 'connection', None) is None or
                    type(self._ticket) is not str or not self._ticket.strip()):
                return False
            reply = self._client.material_authority(operation, dict(
                ticket=self._ticket, selection=manual_selection_payload(selection)))
            return type(reply) is dict and reply.get('allowed') is True
        except Exception:
            # Uncertain/malformed responses, EOF and domain refusals all deny.
            return False

    def check_manual(self, selection: ManualSelection) -> bool:
        return self._decision('manual_check', selection)

    def release_manual(self, selection: ManualSelection) -> bool:
        """Consume the exact current native ticket once at the host boundary."""
        return self._decision('manual_release', selection)


class CoreManualConsumer:
    """Consume current dedicated authority without retaining selected results.

    Only a trusted host may supply ``authority``. Neither constructing this
    object nor a previous successful call proves consent. Each call passes the
    complete typed selection through B10's validation and both current checks.
    The pure select method does not consume a ticket. The explicit release
    composition below fences payload return, without implying a Core import or
    an atomic transaction with any later writer/external effect.
    """

    def __init__(self, *, authority: ManualAuthorityPort | None = None):
        self._authority = authority

    def select_manual(self, selection: ManualSelection) -> CapabilityResult:
        return select_manual_evidence(selection, authority=self._authority)

    def select_manual_and_release(self, selection: ManualSelection) -> CapabilityResult:
        """Select, then release in Core immediately before returning evidence.

        Installers must call this at final evidence consumption, while retaining
        the issuing source session. Writer assembly/idempotency remain separate.
        A previous pure selection result is never accepted as release authority.
        """
        result = self.select_manual(selection)
        if result.status != 'ok':
            return result
        try:
            allowed = self._authority.release_manual(selection) is True
        except Exception:
            allowed = False
        if not allowed:
            return CapabilityResult('needs_authorization', None, (),
                ('current_manual_selection_required',), (), None)
        return result
