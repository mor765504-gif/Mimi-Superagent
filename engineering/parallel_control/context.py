"""Current-context policy; decisions never terminate a process."""
from dataclasses import dataclass
from .contracts import Contract

@dataclass(frozen=True, kw_only=True)
class ContextSample(Contract):
    current_tokens: int | None
    cumulative_tokens: int | None = None

@dataclass(frozen=True, kw_only=True)
class ContextPolicy(Contract):
    boundary_tokens: int = 350000
    prepare_tokens: int = 400000
    target_tokens: int = 450000
    stop_tokens: int = 500000

@dataclass(frozen=True, kw_only=True)
class ContextAction(Contract):
    action: str
    new_writes_allowed: bool = True
    kill_inflight: bool = False

def context_action(sample: ContextSample, policy: ContextPolicy = ContextPolicy()) -> ContextAction:
    current=sample.current_tokens
    if current is None: return ContextAction(action='stage_check')
    if current>=policy.stop_tokens: return ContextAction(action='no_new_writes',new_writes_allowed=False)
    if current>=policy.target_tokens: return ContextAction(action='target')
    if current>=policy.prepare_tokens: return ContextAction(action='prepare')
    if current>=policy.boundary_tokens: return ContextAction(action='find_boundary')
    return ContextAction(action='continue')
