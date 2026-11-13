"""Pure, conservative reuse decisions; original EvidenceRecord is never relabelled.

ChangeSet dependency coverage and sensitive-change flags come from the host's
impact analysis, not a worker summary. The wall-clock sample remains local
until the P5/P6 same-name clock contract conflict is resolved.
"""
from dataclasses import dataclass
from pathlib import PurePosixPath
from .contracts import (
    ChangeSet, EnvironmentRef, ReuseDecision, Contract, EvidenceRecord,
)


@dataclass(frozen=True, kw_only=True)
class ClockSample(Contract):
    wall_time: float


def _overlap(left: str, right: str) -> bool:
    left, right = left.rstrip('/'), right.rstrip('/')
    return left == '.' or right == '.' or left == right or left.startswith(right + '/') or right.startswith(left + '/')


LOCKFILES = frozenset(('package-lock.json', 'yarn.lock', 'pnpm-lock.yaml',
                      'poetry.lock', 'uv.lock', 'Pipfile.lock', 'Cargo.lock',
                      'go.sum', 'go.mod', 'requirements.txt'))


def can_reuse(evidence: EvidenceRecord, change: ChangeSet, env: EnvironmentRef,
             now: ClockSample) -> ReuseDecision:
    reason = None
    if evidence.outcome != 'PASS':
        reason = 'evidence did not pass'
    elif evidence.observed_at > now.wall_time:
        reason = 'evidence observation is in the future'
    elif (evidence.valid_until is not None and now.wall_time >= evidence.valid_until
          or env.live and evidence.valid_until is None):
        reason = 'evidence expired or live validity unknown'
    elif evidence.environment_ref != env.environment_ref:
        reason = 'environment changed'
    elif not change.dependencies_known:
        reason = 'dependency coverage unknown'
    elif any(PurePosixPath(p).name in LOCKFILES for p in change.changed_paths):
        reason = 'shared dependency file changed'
    elif change.permissions_changed or change.migrations_changed or change.shared_config_changed:
        reason = 'permissions, migration or shared configuration changed'
    elif any(getattr(evidence, key) != getattr(change, key) for key in
             ('dependency_digest', 'fixture_digest', 'assertion_digest')):
        reason = 'dependency, fixture or assertion changed'
    elif any(_overlap(path, dependency) for path in change.changed_paths for dependency in change.dependency_paths):
        reason = 'assertion dependency affected'
    return ReuseDecision(reusable=reason is None, required_validation=reason is not None,
                         evidence_refs=(evidence.evidence_id,) if reason is None else (),
                         reason=reason or 'unaffected valid evidence; retain original baseline')
