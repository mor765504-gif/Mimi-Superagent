"""Immutable parallel-control/v1 wire contracts. No host identity is decoded from JSON."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass
import math
from pathlib import Path, PurePosixPath
from types import MappingProxyType, UnionType
from typing import Any, get_args, get_origin, get_type_hints
from .probe import RuntimeCapabilities  # P0 owns this type, including provenance.

PROTOCOL = 'parallel-control/v1'
TASK_STATES = frozenset(('PLANNED','READY','RUNNING','REVIEW_READY','INTEGRATION_READY','ACCEPTED','BLOCKED','CANCEL_REQUESTED','CANCELLED'))
ATTEMPT_STATES = frozenset(('RESERVED','STARTING','RUNNING','EXITED','FAILED','UNKNOWN','CANCEL_REQUESTED','CANCELLED','SUPERSEDED'))
OPERATION_STATES = frozenset(('PREPARED','ACCEPTED','RUNNING','SUCCEEDED','FAILED','UNKNOWN'))


def freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({k: freeze(v) for k, v in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(freeze(v) for v in value)
    if value is None or type(value) in (str, int, float, bool) or is_dataclass(value):
        return value
    raise ValueError('unsupported contract value')


def relative_path(value: str) -> str:
    if (not isinstance(value, str) or not value or '\\' in value or '\x00' in value
            or value.startswith('/') or '..' in value.split('/') or ':' in value.split('/')[0]):
        raise ValueError('path must be repository-relative without traversal')
    return str(PurePosixPath(value))


class Contract:
    def __post_init__(self):
        hints = get_type_hints(type(self))
        for f in fields(self):
            value = freeze(getattr(self, f.name))
            object.__setattr__(self, f.name, value)
            _check(hints[f.name], value)


@dataclass(frozen=True, kw_only=True)
class ResourceClaim(Contract):
    resource_id: str
    mode: str
    scope: str
    generation: int = 1
    def __post_init__(self):
        super().__post_init__()
        if not self.resource_id or not self.scope or self.mode not in ('shared','exclusive') or self.generation < 1:
            raise ValueError('invalid resource claim')


@dataclass(frozen=True, kw_only=True)
class TaskSpec(Contract):
    task_id: str
    repo_id: str
    goal: str
    acceptance_refs: tuple[str, ...]
    base_sha: str
    dependency_versions: tuple[tuple[str, str], ...] = ()
    dependencies: tuple[str, ...] = ()
    read_set: tuple[str, ...] = ()
    write_set: tuple[str, ...] = ()
    resource_claims: tuple[ResourceClaim, ...] = ()
    auth_refs: tuple[str, ...] = ()
    budget_ref: str | None = None
    lane: str = 'ordinary'
    priority_class: str = 'normal'
    decision_refs: tuple[str, ...] = ()
    assumption_status: str = 'unverified'
    def __post_init__(self):
        super().__post_init__()
        if not self.task_id or not self.repo_id or not self.base_sha or self.assumption_status not in ('observed','documented','unverified'):
            raise ValueError('invalid task specification')
        for name in ('read_set','write_set'):
            object.__setattr__(self, name, tuple(relative_path(p) for p in getattr(self, name)))


@dataclass(frozen=True, kw_only=True)
class ProcessRef(Contract):
    start_token: str
    pid: int
    start_identity: str
    boot_identity: str
    runner_ref: str
    def __post_init__(self):
        super().__post_init__()
        if self.pid < 1 or not all((self.start_token,self.start_identity,self.boot_identity,self.runner_ref)):
            raise ValueError('invalid process identity')


@dataclass(frozen=True, kw_only=True)
class Attempt(Contract):
    attempt_id: str
    task_id: str
    generation: int
    state: str
    runner_ref: str | None = None
    process_ref: ProcessRef | None = None
    result_refs: tuple[str, ...] = ()
    def __post_init__(self):
        super().__post_init__()
        if self.generation < 1 or self.state not in ATTEMPT_STATES:
            raise ValueError('invalid attempt')


@dataclass(frozen=True, kw_only=True)
class HostContext(Contract):
    principal_ref: str
    role: str
    controller_epoch: int | None
    grant_ref: str | None
    repo_id: str


@dataclass(frozen=True, kw_only=True)
class Operation(Contract):
    op_id: str
    kind: str
    target_ref: str
    payload_digest: str
    expected_target_version: str | None
    grant_ref: str
    state: str = 'PREPARED'
    executor_ref: str | None = None
    result_refs: tuple[str, ...] = ()
    def __post_init__(self):
        super().__post_init__()
        if self.state not in OPERATION_STATES or not all((self.op_id,self.kind,self.target_ref,self.payload_digest,self.grant_ref)):
            raise ValueError('invalid operation')


@dataclass(frozen=True, kw_only=True)
class EvidenceRecord(Contract):
    evidence_id: str
    producer: str
    candidate_sha: str
    target_sha: str
    environment_ref: str
    dependency_digest: str
    fixture_digest: str
    assertion_digest: str
    command_ref: str
    observed_at: float
    outcome: str
    output_refs: tuple[str, ...] = ()
    valid_until: float | None = None


@dataclass(frozen=True, kw_only=True)
class Event(Contract):
    event_id: str
    seq: int
    event_type: str
    occurred_at: float | None
    observed_at: float
    task_id: str | None = None
    attempt_id: str | None = None
    controller_epoch: int | None = None
    op_id: str | None = None
    incident_id: str | None = None
    payload_ref: str | None = None


@dataclass(frozen=True, kw_only=True)
class ClaimRecord(Contract):
    repo_id: str
    owner_ref: str
    claim: ResourceClaim


@dataclass(frozen=True, kw_only=True)
class TaskRecord(Contract):
    spec: TaskSpec
    state: str
    current_attempt_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class Checkpoint(Contract):
    checkpoint_id: str
    through_seq: int
    state_revision: int
    git_refs: tuple[str, ...] = ()
    attempts: tuple[Attempt, ...] = ()
    operations: tuple[Operation, ...] = ()
    claims: tuple[ClaimRecord, ...] = ()
    decision_refs: tuple[str, ...] = ()
    auth_refs: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    ready_refs: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class StateView(Contract):
    repo_id: str
    revision: int
    controller_epoch: int
    tasks: tuple[TaskRecord, ...] = ()
    attempts: tuple[Attempt, ...] = ()
    operations: tuple[Operation, ...] = ()
    claims: tuple[ClaimRecord, ...] = ()
    evidence: tuple[EvidenceRecord, ...] = ()
    decision_refs: tuple[str, ...] = ()
    decisions: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    capacity: int = 3
    integration_slots: int = 1


@dataclass(frozen=True, kw_only=True)
class HostClockSample(Contract):
    wall_time: float
    monotonic_time: float
    boot_id: str
    def __post_init__(self):
        super().__post_init__()
        if not self.boot_id or self.monotonic_time<0: raise ValueError('invalid host clock sample')


@dataclass(frozen=True, kw_only=True)
class Lease(Contract):
    repo_id: str
    principal_ref: str
    controller_epoch: int
    issued_at: float
    expires_at: float
    issued_monotonic: float
    expires_monotonic: float
    boot_id: str
    ttl_seconds: float = 60.0
    renew_after_seconds: float = 20.0
    invalid_reason: str | None = None
    def __post_init__(self):
        super().__post_init__()
        if (not all((self.repo_id,self.principal_ref,self.boot_id)) or self.controller_epoch<1
                or self.ttl_seconds!=60 or self.renew_after_seconds!=20
                or not math.isclose(self.expires_at-self.issued_at,self.ttl_seconds,rel_tol=0.,abs_tol=1e-6)
                or not math.isclose(self.expires_monotonic-self.issued_monotonic,self.ttl_seconds,rel_tol=0.,abs_tol=1e-6)):
            raise ValueError('invalid controller lease')


@dataclass(frozen=True, kw_only=True)
class HandoffState(Contract):
    view: StateView
    through_seq: int
    principal_ref: str
    controller_state: str
    checkpoint: Checkpoint | None
    lease: Lease | None
    new_writes_allowed: bool


@dataclass(frozen=True, kw_only=True)
class RegisterTask(Contract):
    task: TaskSpec

@dataclass(frozen=True, kw_only=True)
class ClaimTask(Contract):
    task_id: str
    runner_ref: str

@dataclass(frozen=True, kw_only=True)
class Transition(Contract):
    entity_kind: str
    entity_id: str
    state: str
    result_refs: tuple[str, ...] = ()
    process_ref: ProcessRef | None = None
    evidence_refs: tuple[str, ...] = ()

@dataclass(frozen=True, kw_only=True)
class ReserveResources(Contract):
    owner_ref: str
    claims: tuple[ResourceClaim, ...]

@dataclass(frozen=True, kw_only=True)
class ReleaseResources(Contract):
    owner_ref: str

@dataclass(frozen=True, kw_only=True)
class AcceptOperation(Contract):
    operation: Operation
    claims: tuple[ResourceClaim, ...] = ()

@dataclass(frozen=True, kw_only=True)
class SettleOperation(Contract):
    op_id: str
    state: str
    result_refs: tuple[str, ...] = ()

@dataclass(frozen=True, kw_only=True)
class RecordEvidence(Contract):
    evidence: EvidenceRecord

@dataclass(frozen=True, kw_only=True)
class AppendObservation(Contract):
    event_type: str
    task_id: str | None = None
    attempt_id: str | None = None
    op_id: str | None = None
    incident_id: str | None = None
    occurred_at: float | None = None
    payload_ref: str | None = None

@dataclass(frozen=True, kw_only=True)
class PrepareHandoff(Contract):
    checkpoint_id: str
    new_principal: str

@dataclass(frozen=True, kw_only=True)
class ActivateSuccessor(Contract):
    checkpoint_id: str
    expected_epoch: int
    new_principal: str

@dataclass(frozen=True, kw_only=True)
class SetCapacity(Contract):
    workers: int
    integration_slots: int = 1

PAYLOADS = dict(register_task=RegisterTask, claim=ClaimTask, transition=Transition,
                reserve_resources=ReserveResources, release_resources=ReleaseResources,
                accept_operation=AcceptOperation, settle_operation=SettleOperation,
                record_evidence=RecordEvidence, append_observation=AppendObservation,
                prepare_handoff=PrepareHandoff, activate_successor=ActivateSuccessor,
                set_capacity=SetCapacity)

@dataclass(frozen=True, kw_only=True)
class ControlRequest(Contract):
    request_id: str
    expected_revision: int
    action: str
    payload: Any
    def __post_init__(self):
        super().__post_init__()
        if (not self.request_id or self.expected_revision < 0 or self.action not in PAYLOADS
                or not isinstance(self.payload, PAYLOADS[self.action])):
            raise ValueError('invalid control request')

@dataclass(frozen=True, kw_only=True)
class ControlResult(Contract):
    status: str
    revision: int
    data: Mapping[str, Any]
    evidence_refs: tuple[str, ...] = ()
    reason: str | None = None
    def __post_init__(self):
        super().__post_init__()
        if self.status not in ('ok','blocked','denied','stale','unknown','failed'):
            raise ValueError('invalid result status')


def _check(kind, value):
    if kind is Any:
        return
    origin, args = get_origin(kind), get_args(kind)
    if origin is UnionType:
        if not any(_matches(k,value) for k in args):
            raise ValueError('contract field type mismatch')
    elif origin is tuple:
        if not isinstance(value,tuple):
            raise ValueError('expected immutable tuple')
        if len(args)==2 and args[1] is Ellipsis:
            for v in value: _check(args[0],v)
        elif len(value)!=len(args):
            raise ValueError('tuple length mismatch')
        else:
            for k,v in zip(args,value): _check(k,v)
    elif origin is Mapping:
        if not isinstance(value,Mapping): raise ValueError('expected mapping')
        for k,v in value.items(): _check(args[0],k); _check(args[1],v)
    elif kind is float:
        import math
        if type(value) not in (float,int) or not math.isfinite(value): raise ValueError('expected finite number')
    elif kind in (str,int,bool,type(None)):
        if type(value) is not kind: raise ValueError('contract scalar type mismatch')
    elif not isinstance(value,kind):
        raise ValueError('contract field type mismatch')


def _matches(kind,value):
    try: _check(kind,value); return True
    except ValueError: return False


def to_wire(value):
    if is_dataclass(value): return {f.name:to_wire(getattr(value,f.name)) for f in fields(value)}
    if isinstance(value,Mapping): return {k:to_wire(v) for k,v in value.items()}
    if isinstance(value,(tuple,list)): return [to_wire(v) for v in value]
    return value


def from_wire(kind,value):
    if kind is Any: return freeze(value)
    origin,args=get_origin(kind),get_args(kind)
    if origin is UnionType:
        for k in args:
            try: return from_wire(k,value)
            except (ValueError,TypeError): pass
        raise ValueError('invalid union field')
    if origin is tuple:
        if not isinstance(value,(list,tuple)): raise ValueError('expected sequence')
        if len(args)==2 and args[1] is Ellipsis: return tuple(from_wire(args[0],v) for v in value)
        if len(value)!=len(args): raise ValueError('tuple length mismatch')
        return tuple(from_wire(k,v) for k,v in zip(args,value))
    if origin is Mapping:
        if not isinstance(value,Mapping): raise ValueError('expected mapping')
        return MappingProxyType({from_wire(args[0],k):from_wire(args[1],v) for k,v in value.items()})
    if is_dataclass(kind):
        if kind is HostContext: raise ValueError('host identity cannot come from wire')
        if not isinstance(value,dict) or set(value)-{f.name for f in fields(kind)}: raise ValueError('unknown contract fields')
        hints=get_type_hints(kind)
        values={k:from_wire(hints[k],v) for k,v in value.items()}
        if kind is ControlRequest:
            action=value.get('action')
            if action not in PAYLOADS: raise ValueError('unknown action')
            values['payload']=from_wire(PAYLOADS[action],value['payload'])
        try: return kind(**values)
        except TypeError as exc: raise ValueError('missing contract field') from exc
    _check(kind,value)
    return value


# P5/P6 contracts moved without changing their fields or validation.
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


@dataclass(frozen=True, kw_only=True)
class CheckSpec(Contract):
    command_ref: str
    argv: tuple[str, ...]
    assertion_digest: str
    kind: str = 'test'
    valid_until: float | None = None

    def __post_init__(self):
        super().__post_init__()
        if (not self.command_ref or not self.assertion_digest or not self.argv
                or self.kind not in ('test', 'smoke') or not Path(self.argv[0]).is_absolute()):
            raise ValueError('fixed host argv, assertion and check kind required')


@dataclass(frozen=True, kw_only=True)
class ImpactSpec(Contract):
    write_set: tuple[str, ...]
    checks: tuple[CheckSpec, ...]
    environment_ref: str
    dependency_digest: str
    fixture_digest: str
    shared_paths: tuple[str, ...] = ()
    registered_shared_paths: tuple[str, ...] = ()
    interface_paths: tuple[str, ...] = ()
    counterpart_smoke_refs: tuple[str, ...] = ()

    def __post_init__(self):
        super().__post_init__()
        for name in ('write_set', 'shared_paths', 'registered_shared_paths', 'interface_paths'):
            object.__setattr__(self, name, tuple(relative_path(p) for p in getattr(self, name)))


@dataclass(frozen=True, kw_only=True)
class CandidateRun:
    run_id: str
    base_sha: str
    candidate_sha: str
    target_sha: str
    combined_sha: str | None
    worktree: Path | None
    impact: ImpactSpec
    status: str
    reason: str | None = None
    output_refs: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class IntegrationReceipt:
    status: str
    run_id: str
    candidate_sha: str | None
    target_sha: str
    evidence_refs: tuple[str, ...] = ()
    reason: str | None = None
    result_refs: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class ChangeSet(Contract):
    changed_paths: tuple[str, ...]
    dependency_paths: tuple[str, ...]
    dependencies_known: bool
    dependency_digest: str
    fixture_digest: str
    assertion_digest: str
    permissions_changed: bool = False
    migrations_changed: bool = False
    shared_config_changed: bool = False

    def __post_init__(self):
        super().__post_init__()
        for name in ('changed_paths', 'dependency_paths'):
            object.__setattr__(self, name, tuple(relative_path(p) for p in getattr(self, name)))


@dataclass(frozen=True, kw_only=True)
class EnvironmentRef(Contract):
    environment_ref: str
    live: bool = False


@dataclass(frozen=True, kw_only=True)
class ReuseDecision(Contract):
    reusable: bool
    required_validation: bool
    evidence_refs: tuple[str, ...]
    reason: str
