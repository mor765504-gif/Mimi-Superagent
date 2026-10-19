"""Host composition for B10's frozen Core manual-authority consumer port.

The trusted host injects Core's dedicated ManualAuthorityPort implementation.
This module does not issue grants or translate generic material read tickets.
Core manual wire placement is still pending: this composition alone establishes
neither a real issuer connection nor an atomic Core ticket release. Ingest owns
installation into the shared host; Core owns issuer semantics and wire contract.
"""
from adapters.capability_contracts import CapabilityResult
from .manual_selection import (
    ManualAuthorityPort, ManualSelection, select_manual_evidence,
)


class CoreManualConsumer:
    """Consume current dedicated authority without retaining selected results.

    Only a trusted host may supply ``authority``. Neither constructing this
    object nor a previous successful call proves consent. Each call passes the
    complete typed selection through B10's validation and both current checks.
    The final check guards the returned payload; downstream consumption still
    needs the real issuer's release fence, whose wire is not defined here.
    """

    def __init__(self, *, authority: ManualAuthorityPort | None = None):
        self._authority = authority

    def select_manual(self, selection: ManualSelection) -> CapabilityResult:
        return select_manual_evidence(selection, authority=self._authority)
