"""P5 proposal-only scheduling; P1 remains the atomic admission boundary.

The three local contracts await shared-contract ownership handoff. Ready timestamps
and authorized task IDs are host observations, not task-auth_refs self-assertions.
"""
from __future__ import annotations

from dataclasses import dataclass

from .contracts import Contract, ResourceClaim, StateView, TaskSpec


@dataclass(frozen=True, kw_only=True)
class ClockSample(Contract):
    monotonic: float


@dataclass(frozen=True, kw_only=True)
class CapacityPolicy(Contract):
    controller_epoch: int
    authorized_task_ids: tuple[str, ...] = ()
    ready_since: tuple[tuple[str, float], ...] = ()
    workers: int = 3
    integration_slots: int = 1
    aging_seconds: float = 1800
    last_completed_cycle: int = 0
    clear_cycles: int = 0

    def __post_init__(self):
        super().__post_init__()
        if not 1 <= self.workers <= 6 or self.integration_slots != 1:
            raise ValueError('capacity outside fixed P5 limits')


@dataclass(frozen=True, kw_only=True)
class DispatchProposal(Contract):
    repo_id: str
    task_id: str
    expected_revision: int
    controller_epoch: int
    lane: str


def choose_ready(view: StateView, capacity: CapacityPolicy,
                 now: ClockSample) -> list[DispatchProposal]:
    """Suggest a continuous ready batch without reserving or spawning anything.

    priority_class critical_repair/unlock precedes aging, then normal work.
    Backpressure leaves integration/repair/diagnostic/test lanes open. Each
    proposal is bound to the observed revision and epoch; after an admission the
    caller must refresh the view before submitting another claim. P1 rechecks
    host grants, canonical path aliases, resources and capacity atomically.
    """
    if capacity.controller_epoch != view.controller_epoch:
        return []
    tasks = {t.spec.task_id: t for t in view.tasks if t.spec.repo_id == view.repo_id}
    ready_since = dict(capacity.ready_since)
    authorized = set(capacity.authorized_task_ids)
    owners = {c.owner_ref for c in view.claims}
    active = {'ordinary': 0, 'integration': 0}
    active_tasks = set()
    for attempt in view.attempts:
        if attempt.state not in ('EXITED', 'FAILED', 'CANCELLED', 'SUPERSEDED') or attempt.attempt_id in owners:
            record = tasks[attempt.task_id]
            lane = 'integration' if record.spec.lane == 'integration' else 'ordinary'
            active[lane] += 1
            active_tasks.add(attempt.task_id)
    available = {
        'ordinary': max(0, min(capacity.workers, view.capacity) - active['ordinary']),
        'integration': max(0, min(capacity.integration_slots, view.integration_slots) - active['integration']),
    }
    backpressure = sum(t.state == 'INTEGRATION_READY' for t in tasks.values()) > 2
    candidates = []
    for tid, record in tasks.items():
        spec = record.spec
        if record.state != 'READY' or tid not in authorized or tid in active_tasks:
            continue
        since = ready_since.get(tid)
        if since is None or since > now.monotonic:
            continue
        if any(dep not in tasks or tasks[dep].state != 'ACCEPTED' for dep in spec.dependencies):
            continue
        if any(dep not in tasks or tasks[dep].state != 'ACCEPTED' or tasks[dep].spec.base_sha != version
               for dep, version in spec.dependency_versions):
            continue
        critical = spec.priority_class in ('critical_repair', 'unlock')
        if backpressure and not critical and spec.lane not in ('integration', 'repair', 'diagnostic', 'test'):
            continue
        priority = 0 if critical else 1 if now.monotonic - since >= capacity.aging_seconds else 2
        candidates.append((priority, since, tid, spec))

    reserved = [c.claim for c in view.claims]
    proposals = []
    for _, _, tid, spec in sorted(candidates, key=lambda item: item[:3]):
        lane = 'integration' if spec.lane == 'integration' else 'ordinary'
        if available[lane] == 0:
            continue
        claims = _claims(spec)
        if any(_conflicts(candidate, held) for candidate in claims for held in reserved):
            continue
        proposals.append(DispatchProposal(repo_id=view.repo_id, task_id=tid,
                                           expected_revision=view.revision,
                                           controller_epoch=capacity.controller_epoch, lane=spec.lane))
        available[lane] -= 1
        reserved.extend(claims)
    return proposals


def _claims(spec: TaskSpec) -> tuple[ResourceClaim, ...]:
    return spec.resource_claims + tuple(
        ResourceClaim(resource_id='path:' + path, mode=mode, scope=spec.repo_id)
        for mode, paths in (('shared', spec.read_set), ('exclusive', spec.write_set))
        for path in paths
    )


def _conflicts(candidate: ResourceClaim, held: ResourceClaim) -> bool:
    if candidate.scope != held.scope or 'exclusive' not in (candidate.mode, held.mode):
        return False
    path_a = candidate.resource_id.startswith('path:')
    path_b = held.resource_id.startswith('path:')
    if path_a and path_b:
        a, b = candidate.resource_id[5:], held.resource_id[5:]
        return a == b or a == '.' or b == '.' or a.startswith(b.rstrip('/') + '/') or b.startswith(a.rstrip('/') + '/')
    # P1 uses the host scope as the exclusivity domain, including distinct IDs.
    return not path_a and not path_b
