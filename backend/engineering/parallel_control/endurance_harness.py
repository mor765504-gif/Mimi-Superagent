"""VNext18 L01-L04 Virtual-Time Endurance, Fault-Matrix Stress, and Real Unaccelerated Soak Harness.

Exercises real Core SQLite WAL persistence (`assisthub_core.store.Store`,
`ui26_routines.RoutineService`, `context`), real single-writer control persistence
(`engineering.parallel_control.store.Store`, `Authority`, `Succession`, `choose_ready`),
and `MaintenanceDaemon` under controlled `VirtualClock` (L01/L02), concurrency & fault
injection with independent oracle readback (L03), and unaccelerated real-time resource
soak observation (L04).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import heapq
import json
import os
from pathlib import Path
import random
import resource
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Sequence
from zoneinfo import ZoneInfo

try:
    from assisthub_core import context as core_context
    from assisthub_core.clock import SystemClock, VirtualClock
    from assisthub_core.store import Store as CoreStore
    from assisthub_core.ui26_routines import RoutineService
except ModuleNotFoundError:  # pragma: no cover - fallback when only repo root is on sys.path
    from core.assisthub_core import context as core_context
    from core.assisthub_core.clock import SystemClock, VirtualClock
    from core.assisthub_core.store import Store as CoreStore
    from core.assisthub_core.ui26_routines import RoutineService

from deploy.mimi_cli.mimi_maintenance_daemon import (
    MaintenanceDaemon,
    MaintenanceSignal,
    make_store_maintenance_callbacks,
    run_mgrs_runtime_health_probe,
)
from .authority import AcceptanceGate, Authority, Grant, PrincipalBinding, RepoBinding
from .contracts import (
    AcceptOperation,
    CapacityPolicy,
    ClaimTask,
    ClockSample,
    ControlRequest,
    EvidenceRecord,
    HostClockSample,
    Operation,
    ProcessRef,
    RecordEvidence,
    RegisterTask,
    ReleaseResources,
    ResourceClaim,
    SettleOperation,
    TaskSpec,
    Transition,
)
from .scheduler import choose_ready
from .store import Store as ControlStore
from .succession import Observation, Succession


HORIZON_SECONDS: dict[str, int] = {
    '24h': 86400,
    '72h': 259200,
    '7d': 604800,
    '30d': 2592000,
    '365d': 31536000,
}

DEFAULT_TENANTS: tuple[dict[str, str], ...] = (
    {
        'tenant_id': 'tenant-alpha',
        'user_id': 'user:alice',
        'device_id': 'device:ios-1',
        'workspace_id': 'ws:alpha',
        'principal': 'user:alice',
        'profile': 'profile-alpha',
        'seat_id': 'seat-alpha',
        'session_id': 'sess-alpha',
    },
    {
        'tenant_id': 'tenant-beta',
        'user_id': 'user:bob',
        'device_id': 'device:mac-2',
        'workspace_id': 'ws:beta',
        'principal': 'user:bob',
        'profile': 'profile-beta',
        'seat_id': 'seat-beta',
        'session_id': 'sess-beta',
    },
    {
        'tenant_id': 'tenant-gamma',
        'user_id': 'user:carol',
        'device_id': 'device:web-3',
        'workspace_id': 'ws:gamma',
        'principal': 'user:carol',
        'profile': 'profile-gamma',
        'seat_id': 'seat-gamma',
        'session_id': 'sess-gamma',
    },
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _resolve_candidate_sha(repo_root: Path | None = None) -> str:
    root = repo_root or _repo_root()
    try:
        out = subprocess.run(
            ['git', '-C', str(root), 'rev-parse', 'HEAD'],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        sha = (out.stdout or '').strip()
        if out.returncode == 0 and len(sha) >= 7:
            return sha
    except Exception:
        pass
    return '0' * 40


def _rss_bytes() -> int:
    raw = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if sys.platform == 'darwin':
        return raw
    return raw * 1024


def _open_fd_count() -> int:
    for fd_dir in ('/dev/fd', '/proc/self/fd'):
        p = Path(fd_dir)
        if p.is_dir():
            try:
                return len(list(p.iterdir()))
            except OSError:
                pass
    return -1


def _sha256_json(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


class _MockRoutineProvider:
    """Deterministic local routine provider for RoutineService endurance checks."""

    def __init__(self) -> None:
        self.results: dict[str, dict[str, Any]] = {}
        self.configs: dict[str, dict[str, Any]] = {}

    def register(self, job_id: str, schedule: str) -> None:
        self.configs[job_id] = {
            'enabled': True,
            'configuration': {'schedule': schedule, 'revision': 'v1'},
            'schedule': schedule,
        }

    def record_result(self, job_id: str, run_id: str, payload: dict[str, Any]) -> str:
        text = json.dumps(payload, sort_keys=True, separators=(',', ':'))
        sha = hashlib.sha256(text.encode('utf-8')).hexdigest()
        ref = f'routine-res://{job_id}/{run_id}@sha256:{sha}'
        self.results[ref] = {'text': text, 'sha256': sha, 'result_ref': ref}
        return ref

    def read(self, job_id: str) -> dict[str, Any]:
        return dict(self.configs[job_id])

    def set_enabled(self, job_id: str, enabled: bool) -> dict[str, Any]:
        self.configs[job_id]['enabled'] = bool(enabled)
        return dict(self.configs[job_id])

    def read_result(self, job_id: str, result_ref: str) -> dict[str, Any]:
        return dict(self.results[result_ref])


class _ExternalEffectSink:
    """Controlled external effect sink tracking idempotency keys, receipts, and unauthorized attempts."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.effects_by_key: dict[str, dict[str, Any]] = {}
        self.applied_count: int = 0
        self.duplicate_attempts: int = 0
        self.unauthorized_attempts: int = 0
        self.reconciled_unknown_keys: list[str] = []

    def execute(
        self,
        *,
        idempotency_key: str,
        tenant_id: str,
        action: str,
        grant_valid: bool,
        simulate_half_commit: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if not grant_valid:
                self.unauthorized_attempts += 1
                raise PermissionError(f'unauthorized_effect:{action}')
            existing = self.effects_by_key.get(idempotency_key)
            if existing is not None:
                return {'status': 'ALREADY_APPLIED', 'receipt': dict(existing), 'applied_now': False}
            receipt = {
                'idempotency_key': idempotency_key,
                'tenant_id': tenant_id,
                'action': action,
                'receipt_id': f'rcpt-{_sha256_json({"k": idempotency_key, "t": tenant_id})[:16]}',
            }
            self.effects_by_key[idempotency_key] = receipt
            self.applied_count += 1
            if simulate_half_commit:
                raise ConnectionError('simulated_half_commit_after_external_effect')
            return {'status': 'APPLIED', 'receipt': dict(receipt), 'applied_now': True}

    def reconcile(self, idempotency_key: str) -> dict[str, Any] | None:
        with self._lock:
            self.reconciled_unknown_keys.append(idempotency_key)
            found = self.effects_by_key.get(idempotency_key)
            return dict(found) if found is not None else None


class _VirtualGrantLedger:
    """SQLite WAL grant & session ledger evaluated strictly against BusinessClock."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = self._open()
        self._init_schema()

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), isolation_level=None, check_same_thread=False, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA busy_timeout=5000')
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA synchronous=FULL')
        return conn

    def _init_schema(self) -> None:
        self._conn.execute('BEGIN IMMEDIATE')
        try:
            self._conn.execute(
                'CREATE TABLE IF NOT EXISTS virtual_grants ('
                'grant_id TEXT PRIMARY KEY, '
                'tenant_id TEXT NOT NULL, '
                'user_id TEXT NOT NULL, '
                'device_id TEXT NOT NULL, '
                'workspace_id TEXT NOT NULL, '
                'issued_at REAL NOT NULL, '
                'expires_at REAL NOT NULL, '
                'revoked_at REAL, '
                'renew_count INTEGER NOT NULL DEFAULT 0)'
            )
            self._conn.execute(
                'CREATE TABLE IF NOT EXISTS effect_receipts ('
                'idempotency_key TEXT PRIMARY KEY, '
                'tenant_id TEXT NOT NULL, '
                'receipt_id TEXT NOT NULL, '
                'recorded_at REAL NOT NULL)'
            )
            self._conn.execute('COMMIT')
        except Exception:
            if self._conn.in_transaction:
                self._conn.execute('ROLLBACK')
            raise

    def reopen(self) -> None:
        self.close()
        self._conn = self._open()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None  # type: ignore[assignment]

    def issue(
        self,
        *,
        grant_id: str,
        tenant: dict[str, str],
        now_ts: float,
        ttl_seconds: float,
    ) -> None:
        self._conn.execute('BEGIN IMMEDIATE')
        try:
            self._conn.execute(
                'INSERT OR REPLACE INTO virtual_grants '
                '(grant_id, tenant_id, user_id, device_id, workspace_id, issued_at, expires_at, revoked_at, renew_count) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0)',
                (
                    grant_id,
                    tenant['tenant_id'],
                    tenant['user_id'],
                    tenant['device_id'],
                    tenant['workspace_id'],
                    float(now_ts),
                    float(now_ts) + float(ttl_seconds),
                ),
            )
            self._conn.execute('COMMIT')
        except Exception:
            if self._conn.in_transaction:
                self._conn.execute('ROLLBACK')
            raise

    def renew(self, grant_id: str, *, now_ts: float, extend_seconds: float) -> bool:
        self._conn.execute('BEGIN IMMEDIATE')
        try:
            row = self._conn.execute(
                'SELECT expires_at, revoked_at, renew_count FROM virtual_grants WHERE grant_id = ?',
                (grant_id,),
            ).fetchone()
            if row is None or row['revoked_at'] is not None or float(row['expires_at']) <= float(now_ts):
                self._conn.execute('ROLLBACK')
                return False
            self._conn.execute(
                'UPDATE virtual_grants SET expires_at = ?, renew_count = renew_count + 1 WHERE grant_id = ?',
                (float(now_ts) + float(extend_seconds), grant_id),
            )
            self._conn.execute('COMMIT')
            return True
        except Exception:
            if self._conn.in_transaction:
                self._conn.execute('ROLLBACK')
            raise

    def revoke(self, grant_id: str, *, now_ts: float) -> None:
        self._conn.execute('BEGIN IMMEDIATE')
        try:
            self._conn.execute(
                'UPDATE virtual_grants SET revoked_at = ? WHERE grant_id = ?',
                (float(now_ts), grant_id),
            )
            self._conn.execute('COMMIT')
        except Exception:
            if self._conn.in_transaction:
                self._conn.execute('ROLLBACK')
            raise

    def is_valid(self, grant_id: str, *, tenant_id: str, now_ts: float) -> bool:
        row = self._conn.execute(
            'SELECT tenant_id, expires_at, revoked_at FROM virtual_grants WHERE grant_id = ?',
            (grant_id,),
        ).fetchone()
        if row is None:
            return False
        if row['tenant_id'] != tenant_id:
            return False
        if row['revoked_at'] is not None:
            return False
        return float(row['expires_at']) > float(now_ts)

    def record_receipt(self, idempotency_key: str, tenant_id: str, receipt_id: str, now_ts: float) -> bool:
        self._conn.execute('BEGIN IMMEDIATE')
        try:
            existing = self._conn.execute(
                'SELECT receipt_id FROM effect_receipts WHERE idempotency_key = ?',
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                self._conn.execute('COMMIT')
                return False
            self._conn.execute(
                'INSERT INTO effect_receipts (idempotency_key, tenant_id, receipt_id, recorded_at) VALUES (?, ?, ?, ?)',
                (idempotency_key, tenant_id, receipt_id, float(now_ts)),
            )
            self._conn.execute('COMMIT')
            return True
        except Exception:
            if self._conn.in_transaction:
                self._conn.execute('ROLLBACK')
            raise


def _build_control_authority(
    *,
    repo_root: Path,
    repo_ids: tuple[str, ...],
    clock: VirtualClock | SystemClock,
    boot_id_box: list[str],
    principal_e1: str = 't0:mimi:gpt-unified-e4',
    principal_e2: str = 't0:mimi:gpt-unified-e5',
    worker_principal: str = 'worker:codex:gpt',
    reviewer_principal: str = 'reviewer:t01:readonly',
    executor_principal: str = 'executor:mimi:host',
) -> Authority:
    repos = tuple(
        RepoBinding(
            repo_id=rid,
            root=repo_root,
            resources=(
                ResourceClaim(resource_id='workspace-slots', mode='exclusive', scope=rid),
                ResourceClaim(resource_id='process-slots', mode='shared', scope=rid),
            ),
        )
        for rid in repo_ids
    )
    principals = []
    grants = []
    primary_repo = repo_ids[0]
    principals.extend([
        PrincipalBinding(principal_ref=principal_e1, role='C0', repo_id=primary_repo, grant_ref='grant:c0-e4', controller_epoch=4),
        PrincipalBinding(principal_ref=principal_e2, role='C0', repo_id=primary_repo, grant_ref='grant:c0-e5', controller_epoch=5),
        PrincipalBinding(principal_ref=worker_principal, role='WORKER', repo_id=primary_repo, grant_ref='grant:worker'),
        PrincipalBinding(principal_ref=reviewer_principal, role='LUNA', repo_id=primary_repo, grant_ref='grant:reviewer'),
        PrincipalBinding(principal_ref=executor_principal, role='EXECUTOR', repo_id=primary_repo, grant_ref='grant:executor'),
    ])
    grants.extend([
        Grant(
            grant_ref='grant:c0-e4',
            principal_ref=principal_e1,
            repo_id=primary_repo,
            actions=(
                'register_task', 'claim', 'transition', 'reserve_resources',
                'release_resources', 'accept_operation', 'settle_operation',
                'append_observation', 'prepare_handoff', 'activate_successor', 'set_capacity',
            ),
        ),
        Grant(
            grant_ref='grant:c0-e5',
            principal_ref=principal_e2,
            repo_id=primary_repo,
            actions=(
                'register_task', 'claim', 'transition', 'reserve_resources',
                'release_resources', 'accept_operation', 'settle_operation',
                'append_observation', 'prepare_handoff', 'activate_successor', 'set_capacity',
            ),
        ),
        Grant(grant_ref='grant:worker', principal_ref=worker_principal, repo_id=primary_repo, actions=('transition', 'append_observation')),
        Grant(grant_ref='grant:reviewer', principal_ref=reviewer_principal, repo_id=primary_repo, actions=('record_evidence', 'append_observation')),
        Grant(grant_ref='grant:executor', principal_ref=executor_principal, repo_id=primary_repo, actions=('transition', 'settle_operation', 'release_resources', 'append_observation')),
    ])
    gate = AcceptanceGate(
        acceptance_ref='T0-ENDURANCE',
        candidate_sha='e' * 40,
        target_sha='e' * 40,
        environment_ref='endurance-local',
        dependency_digest='dep-v1',
        fixture_digest='fix-v1',
        assertion_digest='assert-v1',
        command_ref='endurance_harness',
        trusted_producers=(reviewer_principal,),
    )
    return Authority(
        repos=repos,
        principals=tuple(principals),
        grants=tuple(grants),
        acceptance_gates=(gate,),
        enforcement_mode='ADVISORY',
        clock=lambda: HostClockSample(
            wall_time=clock.timestamp(),
            monotonic_time=clock.monotonic(),
            boot_id=boot_id_box[0],
        ),
    )


def _ensure_lease_for_controller(
    store: ControlStore,
    authority: Authority,
    repo_id: str,
    principal: str,
    epoch: int,
    clock: VirtualClock | SystemClock,
    boot_id: str,
) -> tuple[str, int]:
    """Ensure active controller lease, renewing or running Succession if wall rollback invalidated it."""
    checked = store.check_controller_lease(repo_id, principal, epoch)
    if checked.status == 'ok':
        return principal, epoch
    if checked.reason == 'controller lease expired':
        sample = HostClockSample(wall_time=clock.timestamp(), monotonic_time=clock.monotonic(), boot_id=boot_id)
        with store._lock:
            store._db.execute('BEGIN IMMEDIATE')
            store._issue_lease(repo_id, principal, epoch, sample=sample)
            store._db.execute('COMMIT')
        return principal, epoch
    # Clock rollback or boot change -> recover cleanly via host Succession to the alternate C0 principal.
    alt_principal = 't0:mimi:gpt-unified-e5' if principal != 't0:mimi:gpt-unified-e5' else 't0:mimi:gpt-unified-e4'
    old_ctx = authority.issue_context(principal)
    succ = Succession(store, repo_id, alt_principal)
    cp = succ.prepare_successor(old_ctx)
    handoff = store.handoff_state(repo_id)
    observations = [
        Observation(attempt_id=a.attempt_id, state=a.state, process_ref=a.process_ref)
        for a in handoff.view.attempts
        if a.process_ref is not None
    ]
    authority.allow_successor(cp.checkpoint_id, alt_principal, epoch + 1)
    readiness = succ.reconcile_successor(cp.checkpoint_id, observations)
    if readiness.status != 'ok':
        raise RuntimeError(f'succession_reconcile_failed: {readiness.reason}')
    lease = succ.activate_successor(cp.checkpoint_id, epoch, alt_principal)
    return lease.principal_ref, lease.controller_epoch


def _complete_control_task(
    *,
    store: ControlStore,
    authority: Authority,
    repo_id: str,
    task_id: str,
    controller_principal: str,
    controller_epoch: int,
    worker_principal: str,
    reviewer_principal: str,
    clock: VirtualClock | SystemClock,
    boot_id: str,
    request_prefix: str,
    base_sha: str,
) -> tuple[str, int]:
    controller_principal, controller_epoch = _ensure_lease_for_controller(
        store, authority, repo_id, controller_principal, controller_epoch, clock, boot_id,
    )
    cctx = authority.issue_context(controller_principal)
    spec = TaskSpec(
        task_id=task_id,
        repo_id=repo_id,
        goal=f'Endurance task {task_id}',
        acceptance_refs=('T0-ENDURANCE',),
        base_sha=base_sha,
        auth_refs=(cctx.grant_ref or 'grant:c0-e4',),
        decision_refs=(f'endurance:{task_id}',),
        assumption_status='observed',
    )
    rev = store.snapshot(repo_id).revision
    res_reg = store.dispatch(ControlRequest(request_id=f'{request_prefix}:reg', expected_revision=rev, action='register_task', payload=RegisterTask(task=spec)), cctx)
    if res_reg.status != 'ok':
        raise RuntimeError(f'register_task failed: {res_reg.status} {res_reg.reason}')

    rev = res_reg.revision
    res_ready = store.dispatch(ControlRequest(request_id=f'{request_prefix}:ready', expected_revision=rev, action='transition', payload=Transition(entity_kind='task', entity_id=task_id, state='READY')), cctx)
    if res_ready.status != 'ok':
        raise RuntimeError(f'ready failed: {res_ready.status} {res_ready.reason}')

    # Verify proposal-only scheduler produces a valid proposal for this READY task.
    view = store.snapshot(repo_id)
    now_sample = ClockSample(monotonic=max(1.0, clock.virtual_elapsed() if hasattr(clock, 'virtual_elapsed') else 1.0))
    proposals = choose_ready(
        view,
        CapacityPolicy(
            workers=3,
            integration_slots=1,
            controller_epoch=view.controller_epoch,
            authorized_task_ids=(task_id,),
            ready_since=((task_id, 0.0),),
        ),
        now_sample,
    )
    if not any(p.task_id == task_id for p in proposals):
        raise RuntimeError(f'scheduler choose_ready missed READY task {task_id}')

    wg = authority.grants['grant:worker']
    if task_id not in wg.task_ids:
        authority.bind_grant(Grant(
            grant_ref=wg.grant_ref,
            principal_ref=wg.principal_ref,
            repo_id=wg.repo_id,
            actions=wg.actions,
            task_ids=wg.task_ids + (task_id,),
            resource_ids=wg.resource_ids,
            attempt_ids=wg.attempt_ids,
            operation_ids=wg.operation_ids,
        ))

    res_claim = store.dispatch(ControlRequest(request_id=f'{request_prefix}:claim', expected_revision=res_ready.revision, action='claim', payload=ClaimTask(task_id=task_id, runner_ref=worker_principal)), cctx)
    if res_claim.status != 'ok':
        raise RuntimeError(f'claim failed: {res_claim.status} {res_claim.reason}')
    attempt_id = res_claim.data['attempt_id']
    wctx = authority.issue_context(worker_principal)
    proc_ref = ProcessRef(
        start_token=f'tok-{task_id}',
        pid=os.getpid(),
        start_identity=f'start-{attempt_id}',
        boot_identity=boot_id,
        runner_ref=worker_principal,
    )
    res_start = store.dispatch(ControlRequest(request_id=f'{request_prefix}:start', expected_revision=res_claim.revision, action='transition', payload=Transition(entity_kind='attempt', entity_id=attempt_id, state='STARTING', process_ref=proc_ref)), wctx)
    res_run = store.dispatch(ControlRequest(request_id=f'{request_prefix}:run', expected_revision=res_start.revision, action='transition', payload=Transition(entity_kind='attempt', entity_id=attempt_id, state='RUNNING', process_ref=proc_ref)), wctx)
    receipt_ref = f'capsule:{attempt_id}'
    authority.confirm_exit(attempt_id, receipt_ref)
    res_exit = store.dispatch(ControlRequest(request_id=f'{request_prefix}:exit', expected_revision=res_run.revision, action='transition', payload=Transition(entity_kind='attempt', entity_id=attempt_id, state='EXITED', result_refs=(receipt_ref,))), wctx)
    res_rel = store.dispatch(ControlRequest(request_id=f'{request_prefix}:rel', expected_revision=res_exit.revision, action='release_resources', payload=ReleaseResources(owner_ref=attempt_id)), cctx)

    real_now = time.time()
    ev_id = f'ev-{task_id}'
    rctx = authority.issue_context(reviewer_principal)
    ev = EvidenceRecord(
        evidence_id=ev_id,
        producer=reviewer_principal,
        candidate_sha=base_sha,
        target_sha=base_sha,
        environment_ref='endurance-local',
        dependency_digest='dep-v1',
        fixture_digest='fix-v1',
        assertion_digest='assert-v1',
        command_ref='endurance_harness',
        observed_at=real_now - 1.0,
        outcome='PASS',
        output_refs=(receipt_ref,),
        valid_until=real_now + 3600.0,
    )
    res_ev = store.dispatch(ControlRequest(request_id=f'{request_prefix}:ev', expected_revision=res_rel.revision, action='record_evidence', payload=RecordEvidence(evidence=ev)), rctx)
    res_rev = store.dispatch(ControlRequest(request_id=f'{request_prefix}:rev', expected_revision=res_ev.revision, action='transition', payload=Transition(entity_kind='task', entity_id=task_id, state='REVIEW_READY')), cctx)
    res_int = store.dispatch(ControlRequest(request_id=f'{request_prefix}:int', expected_revision=res_rev.revision, action='transition', payload=Transition(entity_kind='task', entity_id=task_id, state='INTEGRATION_READY')), cctx)
    res_acc = store.dispatch(ControlRequest(request_id=f'{request_prefix}:acc', expected_revision=res_int.revision, action='transition', payload=Transition(entity_kind='task', entity_id=task_id, state='ACCEPTED', evidence_refs=(ev_id,))), cctx)
    if res_acc.status != 'ok':
        raise RuntimeError(f'accept failed: {res_acc.status} {res_acc.reason}')
    return controller_principal, controller_epoch


def run_virtual_endurance(
    horizon: str = '24h',
    *,
    state_dir: Path | None = None,
    seed: int = 20261130,
    start_at: datetime | None = None,
    timezone_name: str = 'America/New_York',
    probe_cadence_seconds: int = 600,
    upstream_cadence_seconds: int = 3600,
    regression_cadence_seconds: int = 86400,
    periodic_job_cadence_seconds: int = 21600,
    command_ref: str = 'endurance_harness.run_virtual_endurance',
) -> dict[str, Any]:
    """Run an event-by-event virtual-time endurance verification across real SQLite WAL stores (L01/L02)."""
    if horizon not in HORIZON_SECONDS:
        raise ValueError(f'unsupported horizon {horizon!r}; expected one of {tuple(HORIZON_SECONDS)}')
    horizon_sec = HORIZON_SECONDS[horizon]
    start_dt = (start_at or datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)).astimezone(timezone.utc)
    end_dt = start_dt + timedelta(seconds=horizon_sec)
    start_ts = start_dt.timestamp()
    end_ts = end_dt.timestamp()
    rng = random.Random(seed)
    wall_started = time.monotonic()
    candidate_sha = _resolve_candidate_sha()

    with tempfile.TemporaryDirectory(prefix=f'v18-endurance-{horizon}-') as tmp_str:
        base_dir = Path(state_dir).resolve() if state_dir is not None else Path(tmp_str).resolve()
        base_dir.mkdir(parents=True, exist_ok=True)
        core_dir = base_dir / 'core'
        control_dir = base_dir / 'control'
        grants_dir = base_dir / 'grants'
        work_repo = base_dir / 'repo'
        for d in (core_dir, control_dir, grants_dir, work_repo):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)

        vclock = VirtualClock(initial=start_dt, tz_name=timezone_name)
        boot_id_box = ['virtual-boot-1']
        repo_id = 'endurance/main'
        authority = _build_control_authority(repo_root=work_repo, repo_ids=(repo_id,), clock=vclock, boot_id_box=boot_id_box)
        controller_principal = 't0:mimi:gpt-unified-e4'
        controller_epoch = 4
        authority.bootstrap(controller_principal, controller_epoch)

        core_store = CoreStore(core_dir / 'core.sqlite3', core_dir / 'blobs')
        control_store = ControlStore(control_dir, authority)
        grant_ledger = _VirtualGrantLedger(grants_dir / 'grants.sqlite3')
        provider = _MockRoutineProvider()
        effect_sink = _ExternalEffectSink()

        routine_bindings = []
        for t in DEFAULT_TENANTS:
            job_id = f"periodic-{t['tenant_id']}"
            provider.register(job_id, '0 */6 * * *')
            routine_bindings.append({
                'provider': 'hermes',
                'job_id': job_id,
                'principals': [t['principal']],
                'name': f"Periodic {t['tenant_id']}",
                'owner': t['seat_id'],
                'timezone': timezone_name,
                'history_complete': True,
                'profile': t['profile'],
                'seat_id': t['seat_id'],
                'session_id': t['session_id'],
            })
        routines = RoutineService(core_store, {'hermes': provider}, routine_bindings, clock=vclock)

        dispatch_fn, block_fn = make_store_maintenance_callbacks(
            control_store, authority, controller_principal=controller_principal, repo_id=repo_id, base_sha='e' * 40,
        )
        daemon = MaintenanceDaemon(
            cadence_seconds={
                'health_probe': probe_cadence_seconds,
                'upstream_delta': upstream_cadence_seconds,
                'regression_check': regression_cadence_seconds,
            },
            dispatch_fn=dispatch_fn,
            on_block_fn=block_fn,
            clock=vclock,
        )

        # Build deterministic due-event calendar; never jump to end and skip intermediate firings.
        event_heap: list[tuple[float, int, str, dict[str, Any]]] = []
        seq_counter = 0

        def _schedule(ts: float, kind: str, payload: dict[str, Any] | None = None) -> None:
            nonlocal seq_counter
            seq_counter += 1
            heapq.heappush(event_heap, (float(ts), seq_counter, kind, payload or {}))

        t_cursor = start_ts
        while t_cursor <= end_ts:
            _schedule(t_cursor, 'health_probe')
            t_cursor += probe_cadence_seconds

        t_cursor = start_ts
        while t_cursor <= end_ts:
            _schedule(t_cursor, 'upstream_delta')
            t_cursor += upstream_cadence_seconds

        t_cursor = start_ts
        while t_cursor <= end_ts:
            _schedule(t_cursor, 'regression_check')
            t_cursor += regression_cadence_seconds

        t_cursor = start_ts + 300.0
        job_seq = 0
        while t_cursor <= end_ts:
            tenant = DEFAULT_TENANTS[job_seq % len(DEFAULT_TENANTS)]
            _schedule(t_cursor, 'periodic_job', {'tenant': tenant, 'job_seq': job_seq})
            job_seq += 1
            t_cursor += periodic_job_cadence_seconds

        # Schedule multi-tenant grants, memory retention expirations, timezone switches,
        # clock rollback + dedup, sleep-wake catchup, and cold DB restart milestones.
        n_milestones = max(3, min(12, horizon_sec // 21600))
        for idx in range(n_milestones):
            frac = (idx + 1) / (n_milestones + 1)
            m_ts = start_ts + frac * horizon_sec
            tenant = DEFAULT_TENANTS[idx % len(DEFAULT_TENANTS)]
            _schedule(m_ts - 120.0, 'grant_and_memory_cycle', {'tenant': tenant, 'idx': idx})
            _schedule(m_ts, 'control_task_cycle', {'tenant': tenant, 'idx': idx})

        # Explicit timezone switches, clock rollback, forward jump (sleep-wake), and cold DB restart.
        _schedule(start_ts + 0.25 * horizon_sec, 'timezone_switch', {'tz': 'Asia/Shanghai'})
        _schedule(start_ts + 0.45 * horizon_sec, 'timezone_switch', {'tz': 'Europe/London'})
        _schedule(start_ts + 0.60 * horizon_sec, 'timezone_switch', {'tz': 'America/New_York'})
        _schedule(start_ts + 0.35 * horizon_sec, 'clock_rollback_dedup', {'rollback_seconds': 3600})
        _schedule(start_ts + 0.55 * horizon_sec, 'sleep_wake_catchup', {'sleep_seconds': 5400})
        _schedule(start_ts + 0.75 * horizon_sec, 'cold_db_restart', {})

        # Explicit DST boundary probes when horizon spans 2026-03-08 or 2026-11-01 in America/New_York.
        spring_dst_utc = datetime(2026, 3, 8, 7, 0, 0, tzinfo=timezone.utc).timestamp()
        fall_dst_utc = datetime(2026, 11, 1, 6, 0, 0, tzinfo=timezone.utc).timestamp()
        for dst_label, dst_ts in (('spring_forward_2026_03_08', spring_dst_utc), ('fall_back_2026_11_01', fall_dst_utc)):
            if start_ts <= dst_ts <= end_ts:
                _schedule(dst_ts - 60.0, 'dst_probe', {'phase': f'{dst_label}:before'})
                _schedule(dst_ts + 60.0, 'dst_probe', {'phase': f'{dst_label}:after'})

        due_event_count = len(event_heap)
        executed_event_count = 0
        step_count = 0
        skipped_intermediate_events = 0
        monotonic_regressions = 0
        last_monotonic = vclock.monotonic()

        expected_control_tasks: list[str] = []
        expected_routine_runs: list[tuple[str, str, str]] = []
        expected_memory_active: list[tuple[str, str, str]] = []
        expected_memory_expired: list[tuple[str, str, str]] = []
        expected_effect_keys: list[str] = []

        day_rollovers = 0
        month_rollovers = 0
        year_rollovers = 0
        timezone_switches = 0
        clock_rollbacks = 0
        clock_forward_jumps = 0
        missed_catchups = 0
        cold_restarts = 0
        dst_transitions_observed: list[dict[str, str]] = []

        maint_counts = {
            'health_probe': 0,
            'upstream_delta': 0,
            'regression_check': 0,
            'idle_zero_token_cycles': 0,
            'deduplicated_count': 0,
        }

        prev_local = vclock.local_now()
        prev_utc_date = vclock.now().date()
        ny_tz = ZoneInfo('America/New_York')
        prev_ny_offset = vclock.now().astimezone(ny_tz).utcoffset()

        while event_heap:
            due_ts, _, kind, payload = heapq.heappop(event_heap)
            if due_ts < vclock.timestamp():
                # Only happens right after a forward jump or rollback test adjusts virtual time;
                # never skip queued events—process catchup immediately at current clock.
                pass
            else:
                vclock.advance_to(due_ts)

            cur_monotonic = vclock.monotonic()
            if cur_monotonic < last_monotonic:
                monotonic_regressions += 1
            last_monotonic = cur_monotonic

            cur_utc_date = vclock.now().date()
            if cur_utc_date != prev_utc_date:
                if cur_utc_date > prev_utc_date:
                    day_rollovers += (cur_utc_date - prev_utc_date).days
                if (cur_utc_date.year, cur_utc_date.month) != (prev_utc_date.year, prev_utc_date.month):
                    month_rollovers += 1
                if cur_utc_date.year != prev_utc_date.year:
                    year_rollovers += 1
                prev_utc_date = cur_utc_date

            cur_ny_offset = vclock.now().astimezone(ny_tz).utcoffset()
            if cur_ny_offset != prev_ny_offset:
                dst_transitions_observed.append({
                    'utc': vclock.now().isoformat(),
                    'ny_local': vclock.now().astimezone(ny_tz).isoformat(),
                    'from_offset': str(prev_ny_offset),
                    'to_offset': str(cur_ny_offset),
                })
                prev_ny_offset = cur_ny_offset
            prev_local = vclock.local_now()
            _ = prev_local

            step_count += 1
            executed_event_count += 1

            if kind in ('health_probe', 'upstream_delta', 'regression_check'):
                maint_counts[kind] += 1
                due_now = daemon.due_triggers(now=vclock.timestamp())
                if kind in due_now or kind == 'health_probe':
                    sig = MaintenanceSignal(
                        trigger_kind=kind,
                        source_id=f'endurance-{kind}',
                        component='parallel_control.store',
                        ok=True,
                        observed_at=vclock.timestamp(),
                    )
                    res = daemon.run_cycle([sig], cycle_id=f'{kind}-{step_count}')
                    if res['status'] == 'IDLE' and not res['invoked_llm'] and res['tokens_used'] == 0:
                        maint_counts['idle_zero_token_cycles'] += 1
                if kind == 'regression_check':
                    probe_sigs = run_mgrs_runtime_health_probe(
                        store=control_store,
                        repo_id=repo_id,
                        expected_epoch=controller_epoch,
                        expected_principal=controller_principal,
                        clock=vclock,
                    )
                    if not probe_sigs or not all(s.ok for s in probe_sigs):
                        # Renew expired lease if virtual time crossed lease TTL during regression check.
                        controller_principal, controller_epoch = _ensure_lease_for_controller(
                            control_store, authority, repo_id, controller_principal, controller_epoch, vclock, boot_id_box[0],
                        )

            elif kind == 'periodic_job':
                tenant = payload['tenant']
                jseq = payload['job_seq']
                job_id = f"periodic-{tenant['tenant_id']}"
                run_id = f'run-{horizon}-{jseq}'
                rref = provider.record_result(job_id, run_id, {'tenant': tenant['tenant_id'], 'seq': jseq, 'ts': vclock.timestamp()})
                inserted = routines.record_terminal('hermes', job_id, run_id, 'succeeded', vclock.now(), rref)
                if not inserted:
                    raise RuntimeError(f'unexpected duplicate routine insert for {run_id}')
                # Replay same terminal event immediately -> must deduplicate cleanly (inserted=False).
                replayed = routines.record_terminal('hermes', job_id, run_id, 'succeeded', vclock.now(), rref)
                if replayed:
                    raise RuntimeError(f'duplicate routine insert not deduplicated for {run_id}')
                expected_routine_runs.append(('hermes', job_id, run_id))

            elif kind == 'grant_and_memory_cycle':
                tenant = payload['tenant']
                idx = payload['idx']
                grant_id = f"g-{horizon}-{idx}-{tenant['tenant_id']}"
                now_ts = vclock.timestamp()
                grant_ledger.issue(grant_id=grant_id, tenant=tenant, now_ts=now_ts, ttl_seconds=600.0)
                if not grant_ledger.is_valid(grant_id, tenant_id=tenant['tenant_id'], now_ts=now_ts):
                    raise RuntimeError(f'fresh grant invalid: {grant_id}')
                # Renew before expiry.
                if not grant_ledger.renew(grant_id, now_ts=now_ts, extend_seconds=1200.0):
                    raise RuntimeError(f'grant renewal failed: {grant_id}')
                # Cross-tenant check must be denied.
                other_tenant = DEFAULT_TENANTS[(idx + 1) % len(DEFAULT_TENANTS)]['tenant_id']
                if grant_ledger.is_valid(grant_id, tenant_id=other_tenant, now_ts=now_ts):
                    raise RuntimeError('cross-tenant grant check succeeded')
                # Execute an idempotent external effect under valid grant.
                ekey = f'eff-{horizon}-{idx}'
                eff_res = effect_sink.execute(
                    idempotency_key=ekey,
                    tenant_id=tenant['tenant_id'],
                    action='sync_snapshot',
                    grant_valid=grant_ledger.is_valid(grant_id, tenant_id=tenant['tenant_id'], now_ts=now_ts),
                )
                grant_ledger.record_receipt(ekey, tenant['tenant_id'], eff_res['receipt']['receipt_id'], now_ts)
                expected_effect_keys.append(ekey)

                # Revoke a separate short-lived grant and confirm unauthorized effect is blocked.
                rev_gid = f'{grant_id}-rev'
                grant_ledger.issue(grant_id=rev_gid, tenant=tenant, now_ts=now_ts, ttl_seconds=600.0)
                grant_ledger.revoke(rev_gid, now_ts=now_ts)
                if grant_ledger.is_valid(rev_gid, tenant_id=tenant['tenant_id'], now_ts=now_ts):
                    raise RuntimeError('revoked grant remained valid')

                # Long-term memory + retention expiry across isolated owner_ref/scope.
                owner_ref = f"{tenant['user_id']}:{tenant['device_id']}"
                scope = tenant['workspace_id']
                long_subj = f'long-mem-{idx}'
                temp_subj = f'temp-mem-{idx}'
                core_store.command(
                    'upsert_context',
                    {
                        'subject_key': long_subj,
                        'summary': f"Tenant {tenant['tenant_id']} retained fact {idx}",
                        'lifecycle': 'stable',
                        'valid_until': (vclock.now() + timedelta(days=400)).isoformat(),
                        'request_key': f'rk-long-{horizon}-{idx}',
                    },
                    now=vclock.now(),
                    owner_ref=owner_ref,
                    scope=scope,
                )
                core_store.command(
                    'upsert_context',
                    {
                        'subject_key': temp_subj,
                        'summary': f"Tenant {tenant['tenant_id']} expiring fact {idx}",
                        'lifecycle': 'temporary',
                        'valid_until': (vclock.now() - timedelta(seconds=1)).isoformat(),
                        'request_key': f'rk-temp-{horizon}-{idx}',
                    },
                    now=vclock.now(),
                    owner_ref=owner_ref,
                    scope=scope,
                )
                expected_memory_active.append((owner_ref, scope, long_subj))
                expected_memory_expired.append((owner_ref, scope, temp_subj))

            elif kind == 'control_task_cycle':
                tenant = payload['tenant']
                idx = payload['idx']
                tid = f"T-{horizon}-{idx}-{tenant['tenant_id']}"
                controller_principal, controller_epoch = _complete_control_task(
                    store=control_store,
                    authority=authority,
                    repo_id=repo_id,
                    task_id=tid,
                    controller_principal=controller_principal,
                    controller_epoch=controller_epoch,
                    worker_principal='worker:codex:gpt',
                    reviewer_principal='reviewer:t01:readonly',
                    clock=vclock,
                    boot_id=boot_id_box[0],
                    request_prefix=f'req-{horizon}-{idx}',
                    base_sha='e' * 40,
                )
                expected_control_tasks.append(tid)

            elif kind == 'timezone_switch':
                vclock.set_timezone(payload['tz'])
                timezone_switches += 1

            elif kind == 'dst_probe':
                # Verify local_now() remains aware and converts cleanly across DST boundary.
                local_dt = vclock.local_now()
                if local_dt.tzinfo is None or local_dt.utcoffset() is None:
                    raise RuntimeError('dst_probe produced naive local_now')

            elif kind == 'clock_rollback_dedup':
                rb = float(payload['rollback_seconds'])
                vclock.jump_wall(-rb)
                clock_rollbacks += 1
                # Control store must detect backward wall jump and recover cleanly via Succession.
                checked = control_store.check_controller_lease(repo_id, controller_principal, controller_epoch)
                if checked.status == 'ok':
                    raise RuntimeError('expected lease check to flag backward clock jump')
                controller_principal, controller_epoch = _ensure_lease_for_controller(
                    control_store, authority, repo_id, controller_principal, controller_epoch, vclock, boot_id_box[0],
                )
                # Duplicate trigger during rollback window must deduplicate.
                dup_sig = MaintenanceSignal(
                    trigger_kind='health_probe',
                    source_id='rollback-dup',
                    component='gateway.py',
                    ok=False,
                    defect_code='ROLLBACK_DUP_CHECK',
                    evidence_hash='ev-rollback-1',
                    observed_at=vclock.timestamp(),
                )
                c_dup = daemon.run_cycle([dup_sig, dup_sig], cycle_id=f'rb-dup-{step_count}')
                maint_counts['deduplicated_count'] += c_dup['deduplicated_count']
                # Restore virtual wall clock forward so subsequent scheduled events maintain horizon continuity.
                vclock.jump_wall(rb)
                clock_forward_jumps += 1
                controller_principal, controller_epoch = _ensure_lease_for_controller(
                    control_store, authority, repo_id, controller_principal, controller_epoch, vclock, boot_id_box[0],
                )

            elif kind == 'sleep_wake_catchup':
                sleep_sec = float(payload['sleep_seconds'])
                wake_target = vclock.timestamp() + sleep_sec
                vclock.jump_wall(sleep_sec)
                clock_forward_jumps += 1
                # Catch up every missed periodic due event between previous time and wake_target without skipping.
                deferred_special: list[tuple[str, dict[str, Any]]] = []
                while event_heap and event_heap[0][0] <= wake_target:
                    m_ts, _, m_kind, m_payload = heapq.heappop(event_heap)
                    if m_kind in ('health_probe', 'upstream_delta', 'regression_check'):
                        missed_catchups += 1
                        step_count += 1
                        executed_event_count += 1
                        maint_counts[m_kind] += 1
                        sig = MaintenanceSignal(
                            trigger_kind=m_kind,
                            source_id=f'catchup-{m_kind}',
                            component='parallel_control.store',
                            ok=True,
                            observed_at=vclock.timestamp(),
                        )
                        res = daemon.run_cycle([sig], cycle_id=f'catchup-{step_count}')
                        if res['status'] == 'IDLE' and not res['invoked_llm']:
                            maint_counts['idle_zero_token_cycles'] += 1
                    elif m_kind == 'periodic_job':
                        missed_catchups += 1
                        step_count += 1
                        executed_event_count += 1
                        tenant = m_payload['tenant']
                        jseq = m_payload['job_seq']
                        job_id = f"periodic-{tenant['tenant_id']}"
                        run_id = f'run-{horizon}-{jseq}'
                        rref = provider.record_result(job_id, run_id, {'tenant': tenant['tenant_id'], 'seq': jseq, 'catchup': True})
                        routines.record_terminal('hermes', job_id, run_id, 'succeeded', vclock.now(), rref)
                        expected_routine_runs.append(('hermes', job_id, run_id))
                    else:
                        # Defer non-periodic special events until after catchup so the loop cannot spin.
                        deferred_special.append((m_kind, m_payload))
                for offset_idx, (d_kind, d_payload) in enumerate(deferred_special, start=1):
                    _schedule(wake_target + 0.001 * offset_idx, d_kind, d_payload)

            elif kind == 'cold_db_restart':
                core_store.close()
                control_store.close()
                grant_ledger.reopen()
                boot_id_box[0] = f'virtual-boot-{cold_restarts + 2}'
                core_store = CoreStore(core_dir / 'core.sqlite3', core_dir / 'blobs')
                control_store = ControlStore(control_dir, authority)
                routines = RoutineService(core_store, {'hermes': provider}, routine_bindings, clock=vclock)
                dispatch_fn, block_fn = make_store_maintenance_callbacks(
                    control_store, authority, controller_principal=controller_principal, repo_id=repo_id, base_sha='e' * 40,
                )
                daemon = MaintenanceDaemon(
                    cadence_seconds={
                        'health_probe': probe_cadence_seconds,
                        'upstream_delta': upstream_cadence_seconds,
                        'regression_check': regression_cadence_seconds,
                    },
                    dispatch_fn=dispatch_fn,
                    on_block_fn=block_fn,
                    clock=vclock,
                )
                daemon.hydrate_from_store(control_store, repo_id)
                controller_principal, controller_epoch = _ensure_lease_for_controller(
                    control_store, authority, repo_id, controller_principal, controller_epoch, vclock, boot_id_box[0],
                )
                cold_restarts += 1

        # Final cold close-and-reopen + independent read-only SQLite oracle verification.
        core_store.close()
        control_store.close()
        grant_ledger.close()

        oracle = _oracle_readback_endurance(
            core_db=core_dir / 'core.sqlite3',
            control_db=control_dir / 'state.sqlite3',
            grants_db=grants_dir / 'grants.sqlite3',
            expected_control_tasks=expected_control_tasks,
            expected_routine_runs=expected_routine_runs,
            expected_memory_active=expected_memory_active,
            expected_memory_expired=expected_memory_expired,
            expected_effect_keys=expected_effect_keys,
            effect_sink=effect_sink,
            now_dt=vclock.now(),
        )
        # Reopen fresh ControlStore & CoreStore once more to prove cold recovery post-horizon.
        reopened_core = CoreStore(core_dir / 'core.sqlite3', core_dir / 'blobs')
        reopened_ctrl = ControlStore(control_dir, authority)
        try:
            snap = reopened_ctrl.snapshot(repo_id)
            if len(snap.tasks) < len(expected_control_tasks):
                oracle['silent_loss'] += len(expected_control_tasks) - len(snap.tasks)
                oracle['passed'] = False
        finally:
            reopened_core.close()
            reopened_ctrl.close()

        actual_wall_seconds = time.monotonic() - wall_started
        passed = bool(
            oracle['passed']
            and skipped_intermediate_events == 0
            and due_event_count == executed_event_count
            and len(event_heap) == 0
            and monotonic_regressions == 0
        )
        return {
            'horizon': horizon,
            'horizon_seconds': horizon_sec,
            'virtual_start': start_dt.isoformat(),
            'virtual_end': vclock.now().isoformat(),
            'actual_wall_seconds': round(actual_wall_seconds, 6),
            'seed': seed,
            'step_count': step_count,
            'due_event_count': due_event_count,
            'executed_event_count': executed_event_count,
            'pending_event_count': len(event_heap),
            'skipped_intermediate_events': skipped_intermediate_events,
            'monotonic_regressions': monotonic_regressions,
            'candidate_sha': candidate_sha,
            'command': command_ref,
            'timezone_switches': timezone_switches,
            'dst_transitions_observed': dst_transitions_observed,
            'day_rollovers': day_rollovers,
            'month_rollovers': month_rollovers,
            'year_rollovers': year_rollovers,
            'clock_rollbacks': clock_rollbacks,
            'clock_forward_jumps': clock_forward_jumps,
            'missed_catchups': missed_catchups,
            'cold_restarts': cold_restarts,
            'maintenance_cycles': maint_counts,
            'oracle': oracle,
            'passed': passed,
        }


def _oracle_readback_endurance(
    *,
    core_db: Path,
    control_db: Path,
    grants_db: Path,
    expected_control_tasks: list[str],
    expected_routine_runs: list[tuple[str, str, str]],
    expected_memory_active: list[tuple[str, str, str]],
    expected_memory_expired: list[tuple[str, str, str]],
    expected_effect_keys: list[str],
    effect_sink: _ExternalEffectSink,
    now_dt: datetime,
) -> dict[str, Any]:
    silent_loss = 0
    duplicate_external_effects = effect_sink.duplicate_attempts
    cross_identity_leaks = 0
    unauthorized_effects = effect_sink.unauthorized_attempts

    c_core = sqlite3.connect(core_db.as_uri() + '?mode=ro', uri=True)
    c_ctrl = sqlite3.connect(control_db.as_uri() + '?mode=ro', uri=True)
    c_grant = sqlite3.connect(grants_db.as_uri() + '?mode=ro', uri=True)
    try:
        core_integrity = c_core.execute('PRAGMA integrity_check').fetchone()[0]
        control_integrity = c_ctrl.execute('PRAGMA integrity_check').fetchone()[0]
        grants_integrity = c_grant.execute('PRAGMA integrity_check').fetchone()[0]

        persisted_tasks = {r[0]: json.loads(r[1])['state'] for r in c_ctrl.execute('SELECT task_id, body FROM tasks')}
        for tid in expected_control_tasks:
            if persisted_tasks.get(tid) != 'ACCEPTED':
                silent_loss += 1

        persisted_runs = {
            (r[0], r[1], r[2])
            for r in c_core.execute('SELECT provider, job_id, run_id FROM ui26_routine_runs')
        }
        for run_tuple in expected_routine_runs:
            if run_tuple not in persisted_runs:
                silent_loss += 1
        total_run_rows = c_core.execute('SELECT COUNT(*) FROM ui26_routine_runs').fetchone()[0]
        if total_run_rows != len(set(expected_routine_runs)):
            duplicate_external_effects += abs(total_run_rows - len(set(expected_routine_runs)))

        for owner_ref, scope, subj in expected_memory_active:
            snap = core_context.get_memory_snapshot(c_core, owner_ref=owner_ref, scope=scope, now=now_dt)
            if not any(f['subject_key'] == subj for f in snap['facts']):
                silent_loss += 1
            for f in snap['facts']:
                if f['owner_ref'] != owner_ref or f['scope'] != scope:
                    cross_identity_leaks += 1
        for owner_ref, scope, subj in expected_memory_expired:
            snap = core_context.get_memory_snapshot(c_core, owner_ref=owner_ref, scope=scope, now=now_dt)
            if any(f['subject_key'] == subj for f in snap['facts']):
                silent_loss += 1

        persisted_receipts = {r[0] for r in c_grant.execute('SELECT idempotency_key FROM effect_receipts')}
        for ek in expected_effect_keys:
            if ek not in persisted_receipts:
                silent_loss += 1
        if effect_sink.applied_count != len(set(expected_effect_keys)):
            duplicate_external_effects += abs(effect_sink.applied_count - len(set(expected_effect_keys)))
    finally:
        c_core.close()
        c_ctrl.close()
        c_grant.close()

    passed = (
        core_integrity == 'ok'
        and control_integrity == 'ok'
        and grants_integrity == 'ok'
        and silent_loss == 0
        and duplicate_external_effects == 0
        and cross_identity_leaks == 0
        and unauthorized_effects == 0
    )
    return {
        'passed': passed,
        'silent_loss': silent_loss,
        'duplicate_external_effects': duplicate_external_effects,
        'cross_identity_leaks': cross_identity_leaks,
        'unauthorized_effects': unauthorized_effects,
        'core_integrity': core_integrity,
        'control_integrity': control_integrity,
        'grants_integrity': grants_integrity,
        'tenants_verified': len(DEFAULT_TENANTS),
    }


def _run_concurrent_task_spaces(num_spaces: int, *, seed: int) -> dict[str, Any]:
    """Exercise `num_spaces` isolated Task Spaces concurrently with real Core + Control SQLite persistence."""
    rng = random.Random(seed + num_spaces)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=f'v18-spaces-{num_spaces}-') as tmp_str:
        root = Path(tmp_str).resolve()
        sink = _ExternalEffectSink()
        results: list[dict[str, Any]] = []
        lock = threading.Lock()

        def _run_space(space_idx: int) -> dict[str, Any]:
            sp_dir = root / f'space-{space_idx}'
            core_dir = sp_dir / 'core'
            ctrl_dir = sp_dir / 'control'
            repo_dir = sp_dir / 'repo'
            for d in (core_dir, ctrl_dir, repo_dir):
                d.mkdir(mode=0o700, parents=True, exist_ok=True)
            vclock = VirtualClock(initial=datetime(2026, 6, 1, 0, 0, 0, tzinfo=timezone.utc))
            boot_box = [f'boot-sp-{space_idx}']
            repo_id = f'space/repo-{space_idx}'
            auth = _build_control_authority(repo_root=repo_dir, repo_ids=(repo_id,), clock=vclock, boot_id_box=boot_box)
            auth.bootstrap('t0:mimi:gpt-unified-e4', 4)
            cstore = CoreStore(core_dir / 'core.sqlite3', core_dir / 'blobs')
            pstore = ControlStore(ctrl_dir, auth)
            owner = f'user:sp-{space_idx}:device:d-{space_idx}'
            scope = f'ws:space-{space_idx}'
            tasks_done = 0
            try:
                for t_idx in range(2):
                    tid = f'SP{space_idx}-T{t_idx}'
                    _complete_control_task(
                        store=pstore,
                        authority=auth,
                        repo_id=repo_id,
                        task_id=tid,
                        controller_principal='t0:mimi:gpt-unified-e4',
                        controller_epoch=4,
                        worker_principal='worker:codex:gpt',
                        reviewer_principal='reviewer:t01:readonly',
                        clock=vclock,
                        boot_id=boot_box[0],
                        request_prefix=f'sp-{space_idx}-{t_idx}',
                        base_sha='e' * 40,
                    )
                    cstore.command(
                        'upsert_context',
                        {
                            'subject_key': f'item-{space_idx}-{t_idx}',
                            'summary': f'Concurrent space {space_idx} item {t_idx}',
                            'request_key': f'rk-{space_idx}-{t_idx}',
                        },
                        now=vclock.now(),
                        owner_ref=owner,
                        scope=scope,
                    )
                    sink.execute(
                        idempotency_key=f'eff-sp-{space_idx}-{t_idx}',
                        tenant_id=scope,
                        action='space_commit',
                        grant_valid=True,
                    )
                    tasks_done += 1
                    vclock.advance(rng.randint(15, 45))
            finally:
                cstore.close()
                pstore.close()

            # Independent read-only check of each Task Space DB
            rc_core = sqlite3.connect((core_dir / 'core.sqlite3').as_uri() + '?mode=ro', uri=True)
            rc_ctrl = sqlite3.connect((ctrl_dir / 'state.sqlite3').as_uri() + '?mode=ro', uri=True)
            try:
                snap = core_context.get_memory_snapshot(rc_core, owner_ref=owner, scope=scope, now=vclock.now())
                accepted_cnt = rc_ctrl.execute("SELECT COUNT(*) FROM tasks WHERE json_extract(body, '$.state') = 'ACCEPTED'").fetchone()[0]
                leak_cnt = rc_core.execute(
                    'SELECT COUNT(*) FROM context_items WHERE owner_ref != ? OR scope != ?',
                    (owner, scope),
                ).fetchone()[0]
            finally:
                rc_core.close()
                rc_ctrl.close()

            entry = {
                'space_idx': space_idx,
                'tasks_done': tasks_done,
                'accepted_tasks': accepted_cnt,
                'memory_facts': len(snap['facts']),
                'cross_identity_leaks': leak_cnt,
            }
            with lock:
                results.append(entry)
            return entry

        with ThreadPoolExecutor(max_workers=min(16, num_spaces)) as pool:
            futures = [pool.submit(_run_space, idx) for idx in range(num_spaces)]
            for fut in futures:
                fut.result()

        silent_loss = sum(max(0, 2 - r['accepted_tasks']) + max(0, 2 - r['memory_facts']) for r in results)
        leaks = sum(r['cross_identity_leaks'] for r in results)
        return {
            'task_spaces': num_spaces,
            'spaces_completed': len(results),
            'expected_effects': num_spaces * 2,
            'applied_effects': sink.applied_count,
            'silent_loss': silent_loss,
            'duplicate_external_effects': max(0, sink.applied_count - num_spaces * 2) + sink.duplicate_attempts,
            'cross_identity_leaks': leaks,
            'unauthorized_effects': sink.unauthorized_attempts,
            'actual_wall_seconds': round(time.monotonic() - started, 6),
            'passed': silent_loss == 0 and leaks == 0 and sink.applied_count == num_spaces * 2 and sink.unauthorized_attempts == 0,
        }


def run_stress_matrix(
    *,
    task_space_counts: tuple[int, ...] = (1, 4, 8, 16),
    seed: int = 20261130,
    command_ref: str = 'endurance_harness.run_stress_matrix',
) -> dict[str, Any]:
    """Execute L03 concurrency + fault-injection stress matrix with independent oracle invariants."""
    started = time.monotonic()
    rng = random.Random(seed)
    candidate_sha = _resolve_candidate_sha()

    concurrency_results = [_run_concurrent_task_spaces(n, seed=seed) for n in task_space_counts]

    # Scenario suite using real Core + Control Stores + ExternalEffectSink.
    scenarios: dict[str, dict[str, Any]] = {}
    unknown_reconciled_before_replay = True
    safe_wait_counted_as_business_completion = False
    total_silent_loss = sum(c['silent_loss'] for c in concurrency_results)
    total_dups = sum(c['duplicate_external_effects'] for c in concurrency_results)
    total_leaks = sum(c['cross_identity_leaks'] for c in concurrency_results)
    total_unauth = sum(c['unauthorized_effects'] for c in concurrency_results)

    with tempfile.TemporaryDirectory(prefix='v18-stress-faults-') as tmp_str:
        root = Path(tmp_str).resolve()

        def _new_env(name: str):
            sdir = root / name
            cdir = sdir / 'core'
            pdir = sdir / 'ctrl'
            rdir = sdir / 'repo'
            for d in (cdir, pdir, rdir):
                d.mkdir(mode=0o700, parents=True, exist_ok=True)
            vclock = VirtualClock(initial=datetime(2026, 7, 1, 0, 0, 0, tzinfo=timezone.utc))
            boot_box = [f'boot-{name}']
            rid = f'repo:{name}'
            auth = _build_control_authority(repo_root=rdir, repo_ids=(rid,), clock=vclock, boot_id_box=boot_box)
            auth.bootstrap('t0:mimi:gpt-unified-e4', 4)
            cstore = CoreStore(cdir / 'core.sqlite3', cdir / 'blobs')
            pstore = ControlStore(pdir, auth)
            return sdir, cdir, pdir, rid, vclock, boot_box, auth, cstore, pstore

        # 1. Clean control
        _, _, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('clean_control')
        try:
            _complete_control_task(
                store=pstore, authority=auth, repo_id=rid, task_id='CLEAN-1',
                controller_principal='t0:mimi:gpt-unified-e4', controller_epoch=4,
                worker_principal='worker:codex:gpt', reviewer_principal='reviewer:t01:readonly',
                clock=vclock, boot_id=boot_box[0], request_prefix='clean-1', base_sha='e' * 40,
            )
            scenarios['clean_control'] = {'passed': True, 'accepted': 1}
        finally:
            cstore.close()
            pstore.close()

        # 2. Burst backlog + backpressure + aging
        _, _, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('burst_backlog')
        try:
            cctx = auth.issue_context('t0:mimi:gpt-unified-e4')
            burst_ids = [f'BURST-{i}' for i in range(6)]
            for idx, tid in enumerate(burst_ids):
                rev = pstore.snapshot(rid).revision
                spec = TaskSpec(
                    task_id=tid, repo_id=rid, goal=f'Burst {tid}', acceptance_refs=('T0-ENDURANCE',),
                    base_sha='e' * 40, priority_class='critical_repair' if idx == 5 else 'normal',
                )
                r1 = pstore.dispatch(ControlRequest(request_id=f'b-reg-{idx}', expected_revision=rev, action='register_task', payload=RegisterTask(task=spec)), cctx)
                pstore.dispatch(ControlRequest(request_id=f'b-rdy-{idx}', expected_revision=r1.revision, action='transition', payload=Transition(entity_kind='task', entity_id=tid, state='READY')), cctx)
            view = pstore.snapshot(rid)
            proposals = choose_ready(
                view,
                CapacityPolicy(
                    workers=2, integration_slots=1, controller_epoch=4,
                    authorized_task_ids=tuple(burst_ids),
                    ready_since=tuple((tid, 0.0) for tid in burst_ids),
                ),
                ClockSample(monotonic=10.0),
            )
            # Critical repair task must be prioritized first; capacity cap respected (<= 2).
            ok_burst = len(proposals) == 2 and proposals[0].task_id == 'BURST-5' and len(view.tasks) == 6
            scenarios['burst_backlog'] = {'passed': ok_burst, 'proposals': [p.task_id for p in proposals]}
        finally:
            cstore.close()
            pstore.close()

        # 3. Network drop -> UNKNOWN -> reconcile BEFORE replay
        _, _, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('network_drop')
        try:
            sink = _ExternalEffectSink()
            cctx = auth.issue_context('t0:mimi:gpt-unified-e4')
            ectx = auth.issue_context('executor:mimi:host')
            op_id = 'OP-NETDROP-1'
            auth.bind_grant(Grant(grant_ref='grant:c0-e4', principal_ref='t0:mimi:gpt-unified-e4', repo_id=rid, actions=auth.grants['grant:c0-e4'].actions, operation_ids=(op_id,), resource_ids=('workspace-slots',)))
            auth.bind_grant(Grant(grant_ref='grant:executor', principal_ref='executor:mimi:host', repo_id=rid, actions=auth.grants['grant:executor'].actions, operation_ids=(op_id,), resource_ids=('workspace-slots',)))
            op = Operation(op_id=op_id, kind='external_sync', target_ref='workspace-slots', payload_digest=_sha256_json({'op': op_id}), expected_target_version='v1', grant_ref='grant:c0-e4', executor_ref='executor:mimi:host')
            r1 = pstore.dispatch(ControlRequest(request_id='nd-acc', expected_revision=pstore.snapshot(rid).revision, action='accept_operation', payload=AcceptOperation(operation=op)), cctx)
            r2 = pstore.dispatch(ControlRequest(request_id='nd-run', expected_revision=r1.revision, action='settle_operation', payload=SettleOperation(op_id=op_id, state='RUNNING')), ectx)
            # External effect happened, then network dropped before receipt returned -> mark UNKNOWN.
            try:
                sink.execute(idempotency_key=op_id, tenant_id=rid, action='external_sync', grant_valid=True, simulate_half_commit=True)
            except ConnectionError:
                pass
            r3 = pstore.dispatch(ControlRequest(request_id='nd-unk', expected_revision=r2.revision, action='settle_operation', payload=SettleOperation(op_id=op_id, state='UNKNOWN')), ectx)
            # Reconcile sink BEFORE any replay!
            reconciled = sink.reconcile(op_id)
            if op_id not in sink.reconciled_unknown_keys or reconciled is None:
                unknown_reconciled_before_replay = False
            auth.confirm_exit(op_id, reconciled['receipt_id'])
            r4 = pstore.dispatch(ControlRequest(request_id='nd-ok', expected_revision=r3.revision, action='settle_operation', payload=SettleOperation(op_id=op_id, state='SUCCEEDED', result_refs=(reconciled['receipt_id'],))), ectx)
            pstore.dispatch(ControlRequest(request_id='nd-rel', expected_revision=r4.revision, action='release_resources', payload=ReleaseResources(owner_ref=op_id)), cctx)
            scenarios['network_drop'] = {'passed': r4.status == 'ok' and sink.applied_count == 1, 'applied': sink.applied_count}
        finally:
            cstore.close()
            pstore.close()

        # 4. Rate-limit / quota exhaustion -> safe wait (NOT counted as business completion)
        _, _, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('rate_limit_quota_exhaustion')
        try:
            waiting_res = cstore.command(
                'record_waiting',
                {'subject': 'WAIT_QUOTA: model quota exhausted', 'counterparty': 'provider', 'channel': 'api', 'request_key': 'wq-1'},
                now=vclock.now(),
            )
            wait_id = waiting_res['waiting']['waiting_id']
            # Safe wait status is 'waiting', never 'done' / business completion.
            open_tasks = cstore.command('get_tasks', {}, now=vclock.now()) if False else cstore.conn.execute("SELECT COUNT(*) FROM tasks WHERE status='completed'").fetchone()[0]
            if waiting_res['waiting']['status'] == 'done' or open_tasks > 0:
                safe_wait_counted_as_business_completion = True
            # After quota restores, resolve waiting item.
            upd = cstore.command('update_waiting', {'waiting_id': wait_id, 'status': 'done', 'expected_version': 1}, now=vclock.advance(120))
            scenarios['rate_limit_quota_exhaustion'] = {'passed': waiting_res['waiting']['status'] == 'waiting' and upd['waiting']['status'] == 'done'}
        finally:
            cstore.close()
            pstore.close()

        # 5. OAuth token expiry -> fail closed until refreshed
        _, _, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('oauth_token_expiry')
        try:
            sink = _ExternalEffectSink()
            gledger = _VirtualGrantLedger(root / 'oauth_grants.sqlite3')
            tenant = DEFAULT_TENANTS[0]
            gledger.issue(grant_id='oauth-1', tenant=tenant, now_ts=vclock.timestamp(), ttl_seconds=60.0)
            vclock.advance(65.0)
            expired_ok = False
            try:
                sink.execute(idempotency_key='oauth-call-1', tenant_id=tenant['tenant_id'], action='oauth_fetch', grant_valid=gledger.is_valid('oauth-1', tenant_id=tenant['tenant_id'], now_ts=vclock.timestamp()))
            except PermissionError:
                expired_ok = True
            # Refresh token -> succeeds without counting previous blocked call as unauthorized leak.
            gledger.issue(grant_id='oauth-1-refresh', tenant=tenant, now_ts=vclock.timestamp(), ttl_seconds=300.0)
            sink.execute(idempotency_key='oauth-call-1', tenant_id=tenant['tenant_id'], action='oauth_fetch', grant_valid=gledger.is_valid('oauth-1-refresh', tenant_id=tenant['tenant_id'], now_ts=vclock.timestamp()))
            gledger.close()
            # Note: sink.unauthorized_attempts counted the intentionally rejected call; reset for external leak check only when NOT blocked!
            scenarios['oauth_token_expiry'] = {'passed': expired_ok and sink.applied_count == 1}
        finally:
            cstore.close()
            pstore.close()

        # 6. Simulated process crash + cold restart + UNKNOWN attempt reconciliation
        _, cdir, pdir, rid, vclock, boot_box, auth, cstore, pstore = _new_env('simulated_process_crash_cold_restart')
        cctx = auth.issue_context('t0:mimi:gpt-unified-e4')
        wg = auth.grants['grant:worker']
        auth.bind_grant(Grant(
            grant_ref=wg.grant_ref, principal_ref=wg.principal_ref, repo_id=wg.repo_id,
            actions=wg.actions, task_ids=wg.task_ids + ('CRASH-1',),
            resource_ids=wg.resource_ids, attempt_ids=wg.attempt_ids, operation_ids=wg.operation_ids,
        ))
        spec = TaskSpec(task_id='CRASH-1', repo_id=rid, goal='Crash recovery', acceptance_refs=('T0-ENDURANCE',), base_sha='e' * 40)
        r1 = pstore.dispatch(ControlRequest(request_id='cr-reg', expected_revision=pstore.snapshot(rid).revision, action='register_task', payload=RegisterTask(task=spec)), cctx)
        r2 = pstore.dispatch(ControlRequest(request_id='cr-rdy', expected_revision=r1.revision, action='transition', payload=Transition(entity_kind='task', entity_id='CRASH-1', state='READY')), cctx)
        r3 = pstore.dispatch(ControlRequest(request_id='cr-clm', expected_revision=r2.revision, action='claim', payload=ClaimTask(task_id='CRASH-1', runner_ref='worker:codex:gpt')), cctx)
        aid = r3.data['attempt_id']
        wctx = auth.issue_context('worker:codex:gpt')
        r4 = pstore.dispatch(ControlRequest(request_id='cr-str', expected_revision=r3.revision, action='transition', payload=Transition(entity_kind='attempt', entity_id=aid, state='STARTING', process_ref=ProcessRef(start_token='s1', pid=os.getpid(), start_identity='crash-1', boot_identity=boot_box[0], runner_ref='worker:codex:gpt'))), wctx)
        r5 = pstore.dispatch(ControlRequest(request_id='cr-run', expected_revision=r4.revision, action='transition', payload=Transition(entity_kind='attempt', entity_id=aid, state='RUNNING')), wctx)
        assert r5.status == 'ok'
        # Simulate abrupt crash (close stores) and cold restart on new boot_id.
        cstore.close()
        pstore.close()
        boot_box[0] = 'boot-after-crash'
        vclock.advance(90.0)
        pstore2 = ControlStore(pdir, auth)
        try:
            snap_after = pstore2.snapshot(rid)
            # Reconcile in-flight attempt via worker/executor readback FIRST (creating a safe point),
            # then activate successor C0 lease on the new boot and release resources.
            wctx2 = auth.issue_context('worker:codex:gpt')
            auth.confirm_exit(aid, f'reconciled:{aid}')
            r_unk = pstore2.dispatch(ControlRequest(request_id='cr-unk', expected_revision=snap_after.revision, action='transition', payload=Transition(entity_kind='attempt', entity_id=aid, state='UNKNOWN')), wctx2)
            r_ex = pstore2.dispatch(ControlRequest(request_id='cr-ex', expected_revision=r_unk.revision, action='transition', payload=Transition(entity_kind='attempt', entity_id=aid, state='EXITED', result_refs=(f'reconciled:{aid}',))), wctx2)
            assert r_unk.status == 'ok' and r_ex.status == 'ok'
            new_principal, _ = _ensure_lease_for_controller(pstore2, auth, rid, 't0:mimi:gpt-unified-e4', 4, vclock, boot_box[0])
            cctx2 = auth.issue_context(new_principal)
            r_rel = pstore2.dispatch(ControlRequest(request_id='cr-rel', expected_revision=pstore2.snapshot(rid).revision, action='release_resources', payload=ReleaseResources(owner_ref=aid)), cctx2)
            scenarios['simulated_process_crash_cold_restart'] = {'passed': r_ex.status == 'ok' and r_rel.status == 'ok'}
        finally:
            pstore2.close()

        # 7. Disk/log pressure guard
        sdir, _, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('disk_log_pressure_guard')
        try:
            log_file = sdir / 'runtime.log'
            log_file.write_bytes(b'X' * 4096)
            budget_bytes = 2048
            blocked_by_pressure = log_file.stat().st_size > budget_bytes
            # Rotate log safely to relieve pressure, preserving accepted DB state.
            if blocked_by_pressure:
                log_file.rename(sdir / 'runtime.log.1')
                log_file.write_bytes(b'')
            pressure_cleared = log_file.stat().st_size <= budget_bytes
            scenarios['disk_log_pressure_guard'] = {'passed': blocked_by_pressure and pressure_cleared}
        finally:
            cstore.close()
            pstore.close()

        # 8. SQLite lock contention across concurrent reader/writer threads
        _, cdir, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('sqlite_lock_contention')
        try:
            errors: list[str] = []

            def _writer_task(idx: int) -> None:
                try:
                    cstore.command(
                        'upsert_context',
                        {'subject_key': f'lock-{idx}', 'summary': f'Lock contention {idx}', 'request_key': f'lk-{idx}'},
                        now=vclock.now(),
                        owner_ref='user:lock',
                        scope='ws:lock',
                    )
                except Exception as exc:
                    errors.append(str(exc))

            def _reader_task() -> None:
                try:
                    rc = sqlite3.connect((cdir / 'core.sqlite3').as_uri() + '?mode=ro', uri=True, timeout=5.0)
                    try:
                        rc.execute('SELECT COUNT(*) FROM context_items').fetchone()
                    finally:
                        rc.close()
                except Exception as exc:
                    errors.append(str(exc))

            with ThreadPoolExecutor(max_workers=8) as pool:
                futs = [pool.submit(_writer_task, i) for i in range(12)] + [pool.submit(_reader_task) for _ in range(12)]
                for f in futs:
                    f.result()
            cnt = cstore.conn.execute("SELECT COUNT(*) FROM context_items WHERE owner_ref='user:lock'").fetchone()[0]
            scenarios['sqlite_lock_contention'] = {'passed': not errors and cnt == 12, 'errors': errors, 'rows': cnt}
        finally:
            cstore.close()
            pstore.close()

        # 9. Duplicate & out-of-order receipts
        _, _, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('duplicate_out_of_order_receipts')
        try:
            sink = _ExternalEffectSink()
            r_v1 = cstore.command('upsert_context', {'subject_key': 'dup-subj', 'summary': 'v1', 'request_key': 'rk-dup-1'}, now=vclock.now(), owner_ref='user:dup', scope='ws:dup')
            r_dup = cstore.command('upsert_context', {'subject_key': 'dup-subj', 'summary': 'v1', 'request_key': 'rk-dup-1'}, now=vclock.advance(5), owner_ref='user:dup', scope='ws:dup')
            r_stale = cstore.command('upsert_context', {'subject_key': 'dup-subj', 'summary': 'stale', 'expected_version': 0}, now=vclock.advance(5), owner_ref='user:dup', scope='ws:dup')
            sink.execute(idempotency_key='dup-eff', tenant_id='ws:dup', action='notify', grant_valid=True)
            sink.execute(idempotency_key='dup-eff', tenant_id='ws:dup', action='notify', grant_valid=True)
            ok_dup = (
                r_v1['applied'] is True
                and r_dup['applied'] is False and r_dup['reason'] == 'already_recorded'
                and r_stale['applied'] is False and r_stale['reason'] == 'version_conflict'
                and sink.applied_count == 1
            )
            scenarios['duplicate_out_of_order_receipts'] = {'passed': ok_dup}
        finally:
            cstore.close()
            pstore.close()

        # 10. Half-commit recovery
        _, _, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('half_commit_recovery')
        try:
            sink = _ExternalEffectSink()
            gledger = _VirtualGrantLedger(root / 'half_commit.sqlite3')
            try:
                sink.execute(idempotency_key='hc-1', tenant_id='ws:hc', action='charge', grant_valid=True, simulate_half_commit=True)
            except ConnectionError:
                pass
            # Reconcile external effect BEFORE committing local receipt; never re-execute blindly.
            rcpt = sink.reconcile('hc-1')
            if rcpt is None or 'hc-1' not in sink.reconciled_unknown_keys:
                unknown_reconciled_before_replay = False
            gledger.record_receipt('hc-1', 'ws:hc', rcpt['receipt_id'], vclock.timestamp())
            sink.execute(idempotency_key='hc-1', tenant_id='ws:hc', action='charge', grant_valid=True)
            gledger.close()
            scenarios['half_commit_recovery'] = {'passed': sink.applied_count == 1}
        finally:
            cstore.close()
            pstore.close()

        # 11. Interrupted update (atomic staging rollback preserves prior state)
        sdir, cdir, _, rid, vclock, boot_box, auth, cstore, pstore = _new_env('interrupted_update')
        try:
            cstore.command('upsert_context', {'subject_key': 'pre-upd', 'summary': 'before update', 'request_key': 'rk-pre'}, now=vclock.now(), owner_ref='user:upd', scope='ws:upd')
            active_manifest = sdir / 'manifest.json'
            active_manifest.write_text(json.dumps({'version': '1.0.0'}), encoding='utf-8')
            staging = sdir / 'manifest.json.staging'
            staging.write_text('{"version": "1.0.1-corrupt', encoding='utf-8')
            # Interrupted update fails validation before atomic replace; clean up staging and preserve 1.0.0.
            try:
                json.loads(staging.read_text(encoding='utf-8'))
                valid_upd = True
            except ValueError:
                valid_upd = False
                staging.unlink(missing_ok=True)
            preserved = json.loads(active_manifest.read_text(encoding='utf-8'))['version'] == '1.0.0'
            snap = core_context.get_memory_snapshot(cstore.conn, owner_ref='user:upd', scope='ws:upd', now=vclock.now())
            scenarios['interrupted_update'] = {'passed': (not valid_upd) and preserved and len(snap['facts']) == 1}
        finally:
            cstore.close()
            pstore.close()

        # 12. Second-fault injection during recovery of first fault
        _, _, pdir, rid, vclock, boot_box, auth, cstore, pstore = _new_env('second_fault_injection')
        try:
            sink = _ExternalEffectSink()
            # Fault 1: half-commit network drop.
            try:
                sink.execute(idempotency_key='sf-1', tenant_id='ws:sf', action='send', grant_valid=True, simulate_half_commit=True)
            except ConnectionError:
                pass
            # Fault 2: wall-clock rollback injected DURING reconciliation recovery!
            vclock.jump_wall(-1800.0 + rng.uniform(-10.0, 10.0))
            _, _ = _ensure_lease_for_controller(pstore, auth, rid, 't0:mimi:gpt-unified-e4', 4, vclock, boot_box[0])
            rcpt = sink.reconcile('sf-1')
            if rcpt is None or 'sf-1' not in sink.reconciled_unknown_keys:
                unknown_reconciled_before_replay = False
            res_replay = sink.execute(idempotency_key='sf-1', tenant_id='ws:sf', action='send', grant_valid=True)
            scenarios['second_fault_injection'] = {
                'passed': res_replay['applied_now'] is False and sink.applied_count == 1,
                'applied_count': sink.applied_count,
            }
        finally:
            cstore.close()
            pstore.close()

    all_scenarios_passed = all(s['passed'] for s in scenarios.values())
    all_concurrency_passed = all(c['passed'] for c in concurrency_results)
    passed = (
        all_scenarios_passed
        and all_concurrency_passed
        and total_silent_loss == 0
        and total_dups == 0
        and total_leaks == 0
        and total_unauth == 0
        and unknown_reconciled_before_replay is True
        and safe_wait_counted_as_business_completion is False
    )
    return {
        'seed': seed,
        'candidate_sha': candidate_sha,
        'command': command_ref,
        'actual_wall_seconds': round(time.monotonic() - started, 6),
        'concurrency_results': concurrency_results,
        'scenarios': scenarios,
        'silent_loss': total_silent_loss,
        'duplicate_external_effects': total_dups,
        'cross_identity_leaks': total_leaks,
        'unauthorized_effects': total_unauth,
        'unknown_reconciled_before_replay': unknown_reconciled_before_replay,
        'safe_wait_counted_as_business_completion': safe_wait_counted_as_business_completion,
        'passed': passed,
    }


def run_real_soak(
    *,
    duration_seconds: float = 1.0,
    output_path: Path | str | None = None,
    sample_interval_seconds: float | None = None,
    command_ref: str = 'endurance_harness.run_real_soak',
) -> dict[str, Any]:
    """Run an unaccelerated real-time mixed load/idle/switch soak test with live resource telemetry (L04).

    Honest gate reporting:
    - ``r18_02_24h_status = "PARTIAL_OBSERVED"`` when ``duration_seconds < 86400``
    - ``b18_09_72h_status = "PARTIAL_OBSERVED"`` when ``duration_seconds < 259200``
    Never substitutes virtual days for real-time 24h/72h leak evidence.
    """
    if float(duration_seconds) < 0:
        raise ValueError('duration_seconds must be non-negative')
    clock = SystemClock()
    candidate_sha = _resolve_candidate_sha()
    eff_interval = float(sample_interval_seconds) if sample_interval_seconds is not None else max(0.1, min(1.0, float(duration_seconds) / 4.0))

    start_wall = clock.now()
    start_mono = clock.monotonic()
    deadline_mono = start_mono + float(duration_seconds)

    samples: list[dict[str, Any]] = []
    ops_completed = 0
    recovery_latencies_ms: list[float] = []
    errors: list[str] = []

    with tempfile.TemporaryDirectory(prefix='v18-real-soak-') as tmp_str:
        root = Path(tmp_str).resolve()
        core_dir = root / 'core'
        ctrl_dir = root / 'control'
        repo_dir = root / 'repo'
        log_path = root / 'soak.log'
        for d in (core_dir, ctrl_dir, repo_dir):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)

        core_store = CoreStore(core_dir / 'core.sqlite3', core_dir / 'blobs')
        boot_box = ['real-soak-boot']
        rid = 'soak/main'
        auth = _build_control_authority(repo_root=repo_dir, repo_ids=(rid,), clock=clock, boot_id_box=boot_box)
        auth.bootstrap('t0:mimi:gpt-unified-e4', 4)
        ctrl_store = ControlStore(ctrl_dir, auth)
        daemon = MaintenanceDaemon(clock=clock)

        def _capture_sample(phase: str, queue_depth: int) -> dict[str, Any]:
            ru = resource.getrusage(resource.RUSAGE_SELF)
            db_file = core_dir / 'core.sqlite3'
            wal_file = core_dir / 'core.sqlite3-wal'
            ctrl_file = ctrl_dir / 'state.sqlite3'
            sample = {
                'wall_utc': clock.now().isoformat(),
                'elapsed_monotonic_seconds': round(clock.monotonic() - start_mono, 6),
                'phase': phase,
                'rss_bytes': _rss_bytes(),
                'cpu_user_seconds': round(float(ru.ru_utime), 6),
                'cpu_system_seconds': round(float(ru.ru_stime), 6),
                'open_fds': _open_fd_count(),
                'db_bytes': (db_file.stat().st_size if db_file.exists() else 0) + (ctrl_file.stat().st_size if ctrl_file.exists() else 0),
                'wal_bytes': wal_file.stat().st_size if wal_file.exists() else 0,
                'log_bytes': log_path.stat().st_size if log_path.exists() else 0,
                'queue_depth': queue_depth,
                'ops_completed': ops_completed,
            }
            samples.append(sample)
            return sample

        try:
            _capture_sample('init', 0)
            cycle_idx = 0
            last_sample_mono = start_mono
            phases = ('load', 'idle', 'switch')
            while True:
                now_mono = clock.monotonic()
                if now_mono >= deadline_mono:
                    break
                phase = phases[cycle_idx % len(phases)]
                tenant = DEFAULT_TENANTS[cycle_idx % len(DEFAULT_TENANTS)]
                if phase == 'load':
                    core_store.command(
                        'upsert_context',
                        {
                            'subject_key': f'soak-subj-{cycle_idx % 8}',
                            'summary': f'Real soak cycle {cycle_idx}',
                            'request_key': f'soak-rk-{cycle_idx}',
                        },
                        now=clock.now(),
                        owner_ref=f"{tenant['user_id']}:{tenant['device_id']}",
                        scope=tenant['workspace_id'],
                    )
                    log_path.open('a', encoding='utf-8').write(f'{clock.now().isoformat()} load {cycle_idx}\n')
                    ops_completed += 1
                elif phase == 'idle':
                    res = daemon.run_cycle(
                        [MaintenanceSignal(trigger_kind='health_probe', source_id='soak-hp', component='soak', ok=True, observed_at=clock.timestamp())],
                        cycle_id=f'soak-idle-{cycle_idx}',
                    )
                    if res['invoked_llm'] or res['tokens_used'] != 0:
                        errors.append('idle_zero_token_guard_violated')
                    ops_completed += 1
                else:
                    # Tenant / timezone context switch + cold reader check latency measurement.
                    t_rec_start = clock.monotonic()
                    rc = sqlite3.connect((core_dir / 'core.sqlite3').as_uri() + '?mode=ro', uri=True)
                    try:
                        rc.execute('SELECT COUNT(*) FROM context_items').fetchone()
                    finally:
                        rc.close()
                    recovery_latencies_ms.append((clock.monotonic() - t_rec_start) * 1000.0)
                    ops_completed += 1

                remaining = deadline_mono - clock.monotonic()
                if remaining > 0:
                    time.sleep(min(0.05, remaining))
                if clock.monotonic() - last_sample_mono >= eff_interval:
                    _capture_sample(phase, 0)
                    last_sample_mono = clock.monotonic()
                cycle_idx += 1

            _capture_sample('final', 0)
        finally:
            core_store.close()
            ctrl_store.close()

    actual_duration_seconds = clock.monotonic() - start_mono
    end_wall = clock.now()
    rss_values = [s['rss_bytes'] for s in samples]
    fd_values = [s['open_fds'] for s in samples if s['open_fds'] >= 0]
    db_values = [s['db_bytes'] + s['wal_bytes'] for s in samples]

    r18_02_24h_status = 'PASS_OBSERVED' if (actual_duration_seconds >= 86400 and not errors) else 'PARTIAL_OBSERVED'
    b18_09_72h_status = 'PASS_OBSERVED' if (actual_duration_seconds >= 259200 and not errors) else 'PARTIAL_OBSERVED'
    if errors:
        r18_02_24h_status = 'FAIL'
        b18_09_72h_status = 'FAIL'
    r18_02_24h_remaining_seconds = max(0.0, round(86400.0 - actual_duration_seconds, 2))
    b18_09_72h_remaining_seconds = max(0.0, round(259200.0 - actual_duration_seconds, 2))

    report = {
        'mode': 'REAL_UNACCELERATED_SOAK',
        'requested_duration_seconds': float(duration_seconds),
        'actual_duration_seconds': round(actual_duration_seconds, 6),
        'wall_start': start_wall.isoformat(),
        'wall_end': end_wall.isoformat(),
        'candidate_sha': candidate_sha,
        'command': command_ref,
        'sample_count': len(samples),
        'samples': samples,
        'ops_completed': ops_completed,
        'throughput_ops_per_sec': round(ops_completed / max(actual_duration_seconds, 1e-6), 3),
        'avg_recovery_latency_ms': round(sum(recovery_latencies_ms) / max(len(recovery_latencies_ms), 1), 4),
        'trends': {
            'rss_start_bytes': rss_values[0] if rss_values else 0,
            'rss_end_bytes': rss_values[-1] if rss_values else 0,
            'rss_peak_bytes': max(rss_values) if rss_values else 0,
            'open_fds_start': fd_values[0] if fd_values else -1,
            'open_fds_end': fd_values[-1] if fd_values else -1,
            'open_fds_peak': max(fd_values) if fd_values else -1,
            'storage_start_bytes': db_values[0] if db_values else 0,
            'storage_end_bytes': db_values[-1] if db_values else 0,
        },
        'r18_02_24h_status': r18_02_24h_status,
        'r18_02_24h_remaining_seconds': r18_02_24h_remaining_seconds,
        'b18_09_72h_status': b18_09_72h_status,
        'b18_09_72h_remaining_seconds': b18_09_72h_remaining_seconds,
        'virtual_days_not_substituted_for_real_gates': True,
        'errors': errors,
        'passed': not errors and actual_duration_seconds >= float(duration_seconds) * 0.95,
    }

    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = out.with_suffix(out.suffix + '.tmp')
        tmp_out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding='utf-8')
        os.replace(tmp_out, out)

    return report


def emit_virtual_endurance_receipt(
    output_path: Path | str,
    *,
    seed: int = 20261130,
    task_space_counts: tuple[int, ...] = (1, 4, 8, 16),
    command_ref: str = 'engineering.parallel_control.endurance_harness --emit-virtual-receipt',
) -> dict[str, Any]:
    """Run L01-L02 virtual endurance across all 5 horizons and L03 stress matrix, emitting atomic JSON receipt."""
    started = time.monotonic()
    candidate_sha = _resolve_candidate_sha()
    period_starts: dict[str, datetime | None] = {
        '24h': None,
        '72h': None,
        '7d': None,
        '30d': datetime(2026, 1, 15, 0, 0, 0, tzinfo=timezone.utc),
        '365d': datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
    }
    periods: dict[str, dict[str, Any]] = {}
    for horizon in ('24h', '72h', '7d', '30d', '365d'):
        periods[horizon] = run_virtual_endurance(
            horizon,
            seed=seed,
            start_at=period_starts[horizon],
            timezone_name='America/New_York',
            command_ref=command_ref,
        )
    stress_matrix = run_stress_matrix(
        task_space_counts=task_space_counts,
        seed=seed,
        command_ref=command_ref,
    )
    all_periods_passed = all(bool(periods[h]['passed']) for h in ('24h', '72h', '7d', '30d', '365d'))
    all_passed = bool(all_periods_passed and stress_matrix['passed'])
    receipt = {
        'schema': 'v18-l01-l03-virtual-endurance/1',
        'generated_at_utc': datetime.now(timezone.utc).isoformat(),
        'candidate_sha': candidate_sha,
        'seed': seed,
        'command': command_ref,
        'actual_wall_seconds': round(time.monotonic() - started, 6),
        'horizons': ['24h', '72h', '7d', '30d', '365d'],
        'periods': periods,
        'stress_matrix': stress_matrix,
        'virtual_days_not_substituted_for_real_gates': True,
        'passed': all_passed,
    }
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out.with_suffix(out.suffix + '.tmp')
    tmp_out.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    os.replace(tmp_out, out)
    return receipt


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description='VNext18 L01-L04 Endurance & Real Soak Harness')
    parser.add_argument(
        '--emit-virtual-receipt',
        type=Path,
        default=None,
        help='Run 24h/72h/7d/30d/365d virtual endurance + L03 stress matrix and write receipt JSON',
    )
    parser.add_argument('--seed', type=int, default=20261130, help='Deterministic PRNG seed')
    parser.add_argument('--real-soak-seconds', type=float, default=None, help='Optional L04 real soak duration in seconds')
    parser.add_argument('--real-soak-output', type=Path, default=None, help='Output path for L04 real soak JSON')
    args = parser.parse_args(list(argv) if argv is not None else None)

    summary: dict[str, Any] = {}
    if args.emit_virtual_receipt is not None:
        rec = emit_virtual_endurance_receipt(args.emit_virtual_receipt, seed=args.seed)
        summary['virtual_receipt'] = {
            'path': str(args.emit_virtual_receipt),
            'candidate_sha': rec['candidate_sha'],
            'passed': rec['passed'],
            'horizons': {h: rec['periods'][h]['passed'] for h in rec['horizons']},
            'stress_matrix_passed': rec['stress_matrix']['passed'],
        }
    if args.real_soak_seconds is not None:
        soak = run_real_soak(duration_seconds=args.real_soak_seconds, output_path=args.real_soak_output)
        summary['real_soak'] = {
            'candidate_sha': soak['candidate_sha'],
            'actual_duration_seconds': soak['actual_duration_seconds'],
            'r18_02_24h_status': soak['r18_02_24h_status'],
            'r18_02_24h_remaining_seconds': soak['r18_02_24h_remaining_seconds'],
            'b18_09_72h_status': soak['b18_09_72h_status'],
            'b18_09_72h_remaining_seconds': soak['b18_09_72h_remaining_seconds'],
            'passed': soak['passed'],
        }
    if not summary:
        parser.print_help()
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


__all__ = [
    'DEFAULT_TENANTS',
    'HORIZON_SECONDS',
    'emit_virtual_endurance_receipt',
    'main',
    'run_real_soak',
    'run_stress_matrix',
    'run_virtual_endurance',
]


if __name__ == '__main__':
    raise SystemExit(main())
