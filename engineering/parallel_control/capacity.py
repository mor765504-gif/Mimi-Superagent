"""P5 deterministic capacity suggestions; never writes Store or changes provider."""
from dataclasses import replace

from .scheduler import CapacityPolicy


def adjust_capacity(policy: CapacityPolicy, *, completed_cycle: int | None,
                    integration_backlog: int, quota_headroom: bool | None,
                    resource_headroom: bool, critical_ready: bool) -> CapacityPolicy:
    """Observe full cycles, require two clear cycles to grow, change at most one.

    None means the current cycle has not completed. Replayed/older cycle samples
    cannot change capacity. Only explicitly observed quota headroom allows growth.
    Suggested worker limits never cancel existing attempts; the host applies the
    resulting workers via P1 set_capacity after its own epoch/grant check.
    """
    if completed_cycle is None or completed_cycle <= policy.last_completed_cycle:
        return policy
    workers = policy.workers
    clear = (integration_backlog == 0 and quota_headroom is True
             and resource_headroom and critical_ready)
    consecutive = completed_cycle == policy.last_completed_cycle + 1
    clear_cycles = min(2, policy.clear_cycles + 1) if clear and consecutive else int(clear)
    if integration_backlog > 2 or quota_headroom is False or not resource_headroom:
        workers = max(1, workers - 1)
    elif clear_cycles >= 2:
        workers = min(6, workers + 1)
    return replace(policy, workers=workers, last_completed_cycle=completed_cycle,
                   clear_cycles=clear_cycles)
