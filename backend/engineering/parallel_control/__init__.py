"""Public development-side control interfaces; import never starts control loops."""
from dataclasses import dataclass, field
from typing import Callable

from .contracts import (
    PROTOCOL, Attempt, CapacityPolicy, CandidateRun, ChangeSet, CheckSpec,
    ClockSample, ControlRequest, ControlResult, DispatchProposal, EnvironmentRef,
    EvidenceRecord, HostClockSample, HostContext, ImpactSpec, IntegrationReceipt,
    Operation, ResourceClaim, ReuseDecision, StateView, TaskSpec,
)
from .service import ControlClient, ControlService
from .store import Store
from .effects import EffectPort
from .succession import Succession
from .context import ContextSample, ContextPolicy, context_action
from .scheduler import choose_ready
from .capacity import adjust_capacity
from .integration import Integration
from .evidence import can_reuse
from .monitor import classify_event, P1Monitor
from .metrics import summarize_metrics
from .evaluator import verify_receipt
from .t0_unified_controller import (
    T0UnifiedController, UNIFIED_CONTROLLER_MODEL, UNIFIED_CONTROLLER_EFFORT,
    ControllerUnavailableError, CodexAuthStatus, probe_codex_subscription,
)

FEATURES = ('auto_dispatch', 'auto_succession', 'auto_integration', 'controlled_effects')


@dataclass(kw_only=True)
class ControlHost:
    """Ports supplied by the approved local host, never decoded from a request."""
    repo_id: str
    client: object
    store: object | None = None
    authority: object | None = None
    effects: object | None = None
    features: dict[str, bool] = field(default_factory=dict)
    close: Callable[[], None] | None = None

    def __post_init__(self):
        if not self.repo_id or set(self.features) - set(FEATURES):
            raise ValueError('invalid host feature binding')
        if any(type(value) is not bool for value in self.features.values()):
            raise ValueError('explicit host feature booleans required')
        # P8 exposes deterministic calls, not autonomous control loops.
        if any(self.features.get(name, False) for name in FEATURES[:-1]):
            raise ValueError('autonomous capabilities are not connected in P8')


__all__ = (
    'PROTOCOL', 'Attempt', 'CapacityPolicy', 'CandidateRun', 'ChangeSet', 'CheckSpec',
    'ClockSample', 'ControlRequest', 'ControlResult', 'DispatchProposal', 'EnvironmentRef',
    'EvidenceRecord', 'HostClockSample', 'HostContext', 'ImpactSpec', 'IntegrationReceipt',
    'Operation', 'ResourceClaim', 'ReuseDecision', 'StateView', 'TaskSpec',
    'ControlHost', 'ControlClient', 'ControlService', 'Store', 'Supervisor', 'EffectPort', 'Succession',
    'ContextSample', 'ContextPolicy', 'context_action', 'choose_ready', 'adjust_capacity',
    'Integration', 'can_reuse', 'classify_event', 'P1Monitor', 'summarize_metrics', 'verify_receipt',
    'T0UnifiedController', 'UNIFIED_CONTROLLER_MODEL', 'UNIFIED_CONTROLLER_EFFORT',
    'ControllerUnavailableError', 'CodexAuthStatus', 'probe_codex_subscription',
)


def __getattr__(name):
    # The supervisor is also a -m process entrypoint; avoid pre-importing it.
    if name == 'Supervisor':
        from .supervisor import Supervisor
        return Supervisor
    raise AttributeError(name)
