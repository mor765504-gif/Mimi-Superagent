"""P9 fixed 24-trial manifest, synthetic replay and dry-run only.

No runner/model invocation or worktree creation lives here. A BudgetGrant is a
host-provided budget record, not authentication for a live execution entrypoint.
P8 must bind that entrypoint independently before any later paid pilot.
"""
from dataclasses import dataclass
import math
import random

from .contracts import Contract


@dataclass(frozen=True, kw_only=True)
class TrialTask(Contract):
    task_id: str
    kind: str
    snapshot_sha: str
    assertion_digest: str


@dataclass(frozen=True, kw_only=True)
class TrialRecord(Contract):
    run_id: str
    outcome: str
    cost: float = 0
    tokens: int = 0
    elapsed_seconds: float | None = None
    human_seconds: float | None = None


@dataclass(frozen=True, kw_only=True)
class ExperimentManifest(Contract):
    rc_sha: str
    platform: str
    tasks: tuple[TrialTask, ...]
    strategies: tuple[str, ...] = ('A', 'B')
    repeats: int = 2
    seed: int = 9
    dry_run: bool = True
    replay_records: tuple[TrialRecord, ...] = ()


@dataclass(frozen=True, kw_only=True)
class BudgetGrant(Contract):
    grant_ref: str
    max_cost: float
    max_tokens: int


@dataclass(frozen=True, kw_only=True)
class PlannedRun(Contract):
    run_id: str
    task_id: str
    strategy: str
    repeat: int
    snapshot_sha: str
    snapshot_ref: str
    assertion_digest: str
    answer_refs: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class ExperimentReport(Contract):
    status: str
    rc_sha: str
    platform: str
    planned_runs: tuple[PlannedRun, ...]
    replay_records: tuple[TrialRecord, ...]
    new_tasks_allowed: bool
    replayed_cost: float
    replayed_tokens: int
    failure_count: int
    reason: str
    limits: tuple[str, ...] = ('PILOT_NOT_RUN', 'SYNTHETIC_REPLAY_ONLY',
                              'SNAPSHOTS_PLANNED_NOT_MATERIALIZED',
                              'NO_FRONTIER_OR_STATISTICAL_SUPERIORITY_CLAIM')
    executed_runs: tuple[str, ...] = ()
    accepted_work: tuple[str, ...] = ()
    elapsed_seconds: float | None = None
    actual_cost: float | None = None
    human_seconds: float | None = None
    speedup: float | None = None
    frontier_rank: str | None = None


TASK_KINDS = frozenset(('independent', 'shared_contract', 'cross_module',
                        'external_variant', 'integration_conflict', 'deployment_handoff'))


def run_experiment(manifest: ExperimentManifest,
                   authorization: BudgetGrant | None = None) -> ExperimentReport:
    """Predeclare isolated runs and retain every supplied synthetic replay record.

    Replayed usage is labelled separately from measured expense. Reaching either
    budget cap stops proposed new work without deleting failures or timeouts.
    Even a supplied grant cannot activate a live path in this P9 delivery.
    """
    if not isinstance(manifest, ExperimentManifest):
        raise TypeError('ExperimentManifest required')
    tasks = manifest.tasks
    if (len(tasks) != 6 or len({t.task_id for t in tasks}) != 6
            or {t.kind for t in tasks} != TASK_KINDS
            or set(manifest.strategies) != {'A', 'B'} or len(manifest.strategies) != 2
            or manifest.repeats != 2 or not manifest.rc_sha or not manifest.platform
            or any(not t.task_id or not t.snapshot_sha or not t.assertion_digest for t in tasks)):
        raise ValueError('fixed six-task, two-strategy, two-repeat manifest required')
    planned = [PlannedRun(run_id=f'{t.task_id}:{strategy}:{repeat}', task_id=t.task_id,
                          strategy=strategy, repeat=repeat, snapshot_sha=t.snapshot_sha,
                          snapshot_ref=f'isolated/{i}/{strategy}/{repeat}',
                          assertion_digest=t.assertion_digest)
               for i, t in enumerate(tasks) for strategy in manifest.strategies
               for repeat in range(1, 3)]
    random.Random(manifest.seed).shuffle(planned)
    ids = {r.run_id for r in planned}
    records = manifest.replay_records
    if (len({r.run_id for r in records}) != len(records)
            or any(r.run_id not in ids or r.outcome not in
                   ('PASS', 'FAIL', 'TIMEOUT', 'BLOCKED', 'UNKNOWN')
                   or not math.isfinite(r.cost) or r.cost < 0
                   or type(r.tokens) is not int or r.tokens < 0 for r in records)):
        raise ValueError('retain one valid replay record per predeclared run')
    cost, tokens = sum(r.cost for r in records), sum(r.tokens for r in records)
    status, reason = 'DRY_RUN', 'plan only; no snapshots or trials executed'
    if authorization is not None:
        if (not isinstance(authorization, BudgetGrant) or not authorization.grant_ref
                or not math.isfinite(authorization.max_cost) or authorization.max_cost < 0
                or type(authorization.max_tokens) is not int or authorization.max_tokens < 0):
            raise ValueError('host budget caps and grant reference required')
        if cost >= authorization.max_cost or tokens >= authorization.max_tokens:
            status, reason = 'BUDGET_BLOCKED', 'replayed budget exhausted; stop new work'
    if not manifest.dry_run:
        status = 'DENIED' if authorization is None else 'BLOCKED'
        reason = ('BudgetGrant required; only dry-run allowed' if authorization is None
                  else 'live pilot entrypoint not implemented or authorized in P9')
    return ExperimentReport(status=status, rc_sha=manifest.rc_sha, platform=manifest.platform,
                            planned_runs=tuple(planned), replay_records=records,
                            new_tasks_allowed=status == 'DRY_RUN', replayed_cost=cost,
                            replayed_tokens=tokens,
                            failure_count=sum(r.outcome != 'PASS' for r in records), reason=reason)
