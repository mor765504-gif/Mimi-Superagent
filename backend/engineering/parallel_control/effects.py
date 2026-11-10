"""P3 host-bound effect execution; P1 alone owns operations, claims and events.

Only trusted host code constructs bindings/adapters. Driver files contain immutable
request/launch/readback observations, not a second task ledger. Unknown/accepted
operations never acquire a new ID or relaunch after a crash. All local surfaces
remain ADVISORY: copied authorities/other UIDs need a real fenced sink transport.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import uuid
from typing import Callable

from .authority import Authority
from .contracts import (
    AcceptOperation, AppendObservation, ControlRequest, HostContext, Operation,
    ReleaseResources, SettleOperation, from_wire, to_wire,
)
from .service import ControlClient
from .target_guard import TargetBusy, TargetGuard, private_root


class EffectRejected(RuntimeError):
    """No new physical action was admitted."""


@dataclass(frozen=True, kw_only=True)
class ActionBinding:
    name: str
    target_ref: str
    argv: tuple[str, ...]
    cwd: Path
    target_version: Callable[[], str]
    # Host driver verifies identity and authoritative target outcome. None means
    # unknown, not failure. Called only under the physical lock after child exit.
    readback: Callable[[Operation], tuple[str, tuple[str, ...]] | None]
    preflight: Callable[[], None] | None = None
    binding_revision: str = 'v1'

    def __post_init__(self):
        if (not self.name or not self.target_ref or not self.binding_revision
                or not isinstance(self.argv, tuple) or not self.argv
                or any(not isinstance(a, str) or not a or '\0' in a for a in self.argv)
                or not Path(self.argv[0]).is_absolute()
                or not isinstance(self.cwd, Path) or not self.cwd.is_absolute()
                or not self.cwd.is_dir() or not callable(self.target_version)
                or not callable(self.readback)
                or (self.preflight is not None and not callable(self.preflight))):
            raise ValueError('host-bound named action, fixed argv and driver required')

    @property
    def payload_digest(self) -> str:
        payload = [self.name, self.target_ref, self.argv, str(self.cwd), self.binding_revision]
        return hashlib.sha256(json.dumps(payload, separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True)
class PreparedEffect:
    prepared_ref: str
    op_id: str


@dataclass(frozen=True)
class EffectReceipt:
    op_id: str
    state: str
    result_refs: tuple[str, ...] = ()
    reason: str | None = None


def _same_operation(left: Operation, right: Operation) -> bool:
    return all(getattr(left, key) == getattr(right, key) for key in (
        'op_id', 'kind', 'target_ref', 'payload_digest', 'expected_target_version',
        'grant_ref', 'executor_ref'))


class P1EffectAdapter:
    """Actual P1 socket adapter plus host-only sink authorization/readback hooks.

    Authority must be the SAME host object used by ControlService. Final fence +
    Popen run under its lock, preventing in-process revoke/activation TOCTOU.
    Do not copy this object into another process and claim cross-process fencing.
    """
    def __init__(self, authority: Authority, client: ControlClient, repo_id: str, executor_ref: str):
        if not isinstance(authority, Authority) or not isinstance(client, ControlClient):
            raise ValueError('real P1 authority and socket client required')
        self.authority, self.client = authority, client
        self.repo_id, self.executor_ref = repo_id, executor_ref
        ctx = authority.resolve_channel(client._token)
        if (ctx.principal_ref != executor_ref or ctx.repo_id != repo_id or ctx.role != 'EXECUTOR'
                or repo_id not in authority.repos):
            raise ValueError('executor-scoped P1 client required')

    def operation(self, op_id: str) -> Operation | None:
        return next((op for op in self.client.snapshot(self.repo_id).operations if op.op_id == op_id), None)

    def _dispatch(self, client, action, payload):
        for _ in range(3):
            request = ControlRequest(request_id=uuid.uuid4().hex,
                                     expected_revision=client.snapshot(self.repo_id).revision,
                                     action=action, payload=payload)
            result = client.dispatch(request)
            if result.status == 'ok':
                return result
            if result.status != 'stale' or result.reason != 'state revision changed':
                raise EffectRejected(f'P1 {result.status}: {result.reason}')
        raise EffectRejected('P1 revision contention; no physical action admitted')

    def fence(self, op: Operation, ctx: HostContext):
        """Host lock must span this call and the actual sink Popen."""
        auth = self.authority
        if not auth.authentic(ctx) or ctx.repo_id != self.repo_id:
            raise EffectRejected('unissued or cross-repository host identity')
        principal, epoch = auth._bootstrap
        request = ControlRequest(request_id='host-sink-check', expected_revision=0,
                                 action='accept_operation', payload=AcceptOperation(operation=op))
        denied = auth.authorize(request, ctx, epoch, principal)
        if denied:
            raise EffectRejected(f'sink {denied[0]}: {denied[1]}')
        try:
            grant = auth.grant(op.grant_ref, ctx.principal_ref, ctx.repo_id, 'accept_operation')
            if op.op_id not in grant.operation_ids or op.target_ref not in grant.resource_ids:
                raise PermissionError('operation/target outside host effect grant')
            auth.check_scope(ctx, 'accept_operation', op_id=op.op_id, resource_ids=(op.target_ref,))
            executor_ctx = auth.resolve_channel(self.client._token)
            auth.check_scope(executor_ctx, 'settle_operation', op_id=op.op_id)
        except PermissionError as exc:
            raise EffectRejected(str(exc)) from exc
        if op.executor_ref != self.executor_ref:
            raise EffectRejected('operation executor is not this host sink')

    def launch_fence(self, op: Operation, ctx: HostContext):
        self.fence(op, ctx)
        try:
            self.authority.check_launch_authority(ctx)
        except PermissionError as exc:
            raise EffectRejected(str(exc)) from exc

    def accept(self, op: Operation, ctx: HostContext):
        with self.authority._lock:
            self.fence(op, ctx)
            token = self.authority.bind_channel(ctx.principal_ref)
            if self.authority.resolve_channel(token) != ctx:
                raise EffectRejected('original controller binding is stale; cannot upgrade it')
        # Never hold the host lock across a socket RPC (service also needs it).
        result = self._dispatch(ControlClient(self.client.socket_path, token),
                                'accept_operation', AcceptOperation(operation=op))
        return from_wire(Operation, dict(result.data['operation'])), bool(result.data.get('replayed'))

    def settle(self, op_id: str, state: str, refs: tuple[str, ...] = ()):
        return self._dispatch(self.client, 'settle_operation',
                              SettleOperation(op_id=op_id, state=state, result_refs=refs))

    def readback_complete(self, op_id: str, state: str, refs: tuple[str, ...]):
        # P1 checks this verified host receipt; model result_refs alone cannot free claims.
        self.authority.confirm_exit(op_id, refs[0])
        self.settle(op_id, state, refs)
        self._dispatch(self.client, 'release_resources', ReleaseResources(owner_ref=op_id))

    def observation(self, op_id: str, state: str):
        # P1 stores the event and payload. Driver result refs are already in settlement.
        self._dispatch(self.client, 'append_observation',
                       AppendObservation(event_type='effect.readback.' + state, op_id=op_id))


@dataclass
class _Prepared:
    op: Operation
    ctx: HostContext
    guard: TargetGuard | None
    launchable: bool
    mutex: threading.RLock
    process: subprocess.Popen | None = None


class EffectPort:
    enforcement_mode = 'ADVISORY'

    def __init__(self, adapter: P1EffectAdapter, actions: tuple[ActionBinding, ...],
                 state_root: Path, lock_root: Path):
        self.adapter = adapter
        actions = tuple(actions)
        self.actions = {a.name: a for a in actions}
        if not actions or len(self.actions) != len(actions):
            raise ValueError('unique host action names required')
        for action in actions:
            resources = adapter.authority.repos[adapter.repo_id].resources
            if not any(r.resource_id == action.target_ref for r in resources):
                raise ValueError('target must be a canonical P1 host resource')
        self.state_root = private_root(state_root)
        self.lock_root = private_root(lock_root)
        self._prepared: dict[str, _Prepared] = {}
        self._index_lock = threading.RLock()

    def _ref(self, op_id: str) -> str:
        return hashlib.sha256((self.adapter.repo_id + '\0' + op_id).encode()).hexdigest()

    def _path(self, op_id, suffix):
        return self.state_root / (self._ref(op_id) + '.' + suffix + '.json')

    def _write_once(self, path: Path, data):
        encoded = json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != encoded:
                raise EffectRejected('immutable driver observation binding changed')
            return
        with os.fdopen(fd, 'wb') as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        directory = os.open(self.state_root, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def _action(self, op: Operation) -> ActionBinding:
        action = self.actions.get(op.kind)
        if (action is None or op.target_ref != action.target_ref
                or op.payload_digest != action.payload_digest
                or op.expected_target_version is None
                or op.executor_ref != self.adapter.executor_ref):
            raise EffectRejected('named action/digest/target/version/executor binding mismatch')
        return action

    def _version(self, op, action):
        if action.target_version() != op.expected_target_version:
            raise EffectRejected('target version changed before effect acceptance/execution')

    def prepare(self, op: Operation, ctx: HostContext) -> PreparedEffect:
        if not isinstance(op, Operation) or not isinstance(ctx, HostContext) or op.state != 'PREPARED':
            raise EffectRejected('typed PREPARED operation and issued host context required')
        action = self._action(op)
        ref = self._ref(op.op_id)
        with self._index_lock:
            existing = self._prepared.get(ref)
            if existing:
                if not _same_operation(existing.op, op) or existing.ctx != ctx:
                    raise EffectRejected('operation ID binding changed')
                return PreparedEffect(ref, op.op_id)
            guard = TargetGuard(self.lock_root, action.target_ref).acquire()
            try:
                prior = self.adapter.operation(op.op_id)
                if prior is not None:
                    if not _same_operation(prior, op):
                        raise EffectRejected('canonical operation ID binding changed')
                    # Replay is recovery-only. Never adopt a crashed accepted op as
                    # a fresh request, even when no launch marker was written.
                    launchable = False
                else:
                    if action.preflight:
                        action.preflight()
                    self._version(op, action)
                    with self.adapter.authority._lock:
                        self.adapter.fence(op, ctx)
                    descriptor = {'operation': to_wire(op), 'context': to_wire(ctx)}
                    self._write_once(self._path(op.op_id, 'prepared'), descriptor)
                    prior, replayed = self.adapter.accept(op, ctx)
                    launchable = not replayed and prior.state == 'ACCEPTED'
                self._prepared[ref] = _Prepared(op, ctx, guard, launchable, threading.RLock())
                return PreparedEffect(ref, op.op_id)
            except BaseException:
                guard.close()
                raise

    def _finish(self, op: Operation, action: ActionBinding) -> EffectReceipt:
        observed = action.readback(op)
        if observed is None:
            current = self.adapter.operation(op.op_id)
            if current is not None and current.state in ('ACCEPTED', 'RUNNING'):
                self.adapter.settle(op.op_id, 'UNKNOWN')
            return EffectReceipt(op.op_id, 'UNKNOWN', reason='no authoritative driver readback; claims retained')
        state, refs = observed
        if (state not in ('SUCCEEDED', 'FAILED') or not isinstance(refs, tuple)
                or not refs or any(not isinstance(r, str) or not r for r in refs)):
            raise EffectRejected('invalid host driver readback')
        self._write_once(self._path(op.op_id, 'readback'),
                         {'op_id': op.op_id, 'payload_digest': op.payload_digest,
                          'observed_state': state, 'result_refs': list(refs)})
        self.adapter.readback_complete(op.op_id, state, refs)
        self.adapter.observation(op.op_id, state)
        return EffectReceipt(op.op_id, state, refs)

    def execute(self, prepared_ref: str) -> EffectReceipt:
        item = self._prepared.get(prepared_ref)
        if item is None:
            raise EffectRejected('unissued prepared reference; reconcile same op after restart')
        with item.mutex:
            current = self.adapter.operation(item.op.op_id)
            if current is None or not _same_operation(current, item.op):
                raise EffectRejected('canonical accepted operation missing/changed')
            if current.state in ('SUCCEEDED', 'FAILED'):
                return self.reconcile(item.op.op_id)
            if (not item.launchable or current.state != 'ACCEPTED'
                    or self._path(item.op.op_id, 'launch-intent').exists()):
                raise EffectRejected('accepted/unknown operation is recovery-only; never relaunch')
            action = self._action(item.op)
            if item.guard is None:
                raise EffectRejected('physical target lock is not held')
            if action.preflight:
                action.preflight()
            self._version(item.op, action)
            with self.adapter.authority._lock:
                self.adapter.launch_fence(item.op, item.ctx)
            self.adapter.settle(item.op.op_id, 'RUNNING')
            try:
                with self.adapter.authority._lock:
                    self.adapter.launch_fence(item.op, item.ctx)
                    self._version(item.op, action)
                    self._write_once(self._path(item.op.op_id, 'launch-intent'),
                                     {'op_id': item.op.op_id, 'payload_digest': item.op.payload_digest})
                    item.launchable = False
                    # Fixed host argv, no model shell and no inherited credentials.
                    output_fd = os.open(self._path(item.op.op_id, 'output'),
                                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                    try:
                        self.adapter.launch_fence(item.op, item.ctx)
                        process = subprocess.Popen(
                            action.argv, cwd=action.cwd, env={
                                'P3_OP_ID': item.op.op_id, 'P3_PAYLOAD_DIGEST': item.op.payload_digest,
                                'P3_LOCK_FD': str(item.guard.fd)},
                            stdin=subprocess.DEVNULL, stdout=output_fd, stderr=output_fd,
                            close_fds=True, pass_fds=(item.guard.fd,), start_new_session=True)
                        item.process = process
                    finally:
                        os.close(output_fd)
                process.wait()  # No C0 TTL timeout/kill; child retains physical lock.
                receipt = self._finish(item.op, action)
                item.guard.close()
                item.guard = None
                return receipt
            except (OSError, ValueError, EffectRejected):
                # Launch/readback/settlement reply can be lost. Preserve launch
                # intent and canonical claims; reconcile, never retry/new ID.
                try:
                    current = self.adapter.operation(item.op.op_id)
                    if current is not None and current.state in ('ACCEPTED', 'RUNNING'):
                        self.adapter.settle(item.op.op_id, 'UNKNOWN')
                except (OSError, ValueError, EffectRejected):
                    pass  # P1 may be unavailable; its durable claim still remains.
                return EffectReceipt(item.op.op_id, 'UNKNOWN', reason='driver/control reply uncertain; reconcile same op')

    def reconcile(self, op_id: str) -> EffectReceipt:
        op = self.adapter.operation(op_id)
        if op is None:
            raise EffectRejected('unknown canonical operation ID')
        action = self._action(op)
        item = self._prepared.get(self._ref(op_id))
        mutex = item.mutex if item else threading.RLock()
        if not mutex.acquire(blocking=False):
            return EffectReceipt(op_id, 'UNKNOWN', reason='executor still owns target; claims retained')
        try:
            if item and item.process is not None and item.process.poll() is None:
                return EffectReceipt(op_id, 'UNKNOWN', reason='driver process still active; claims retained')
            guard = item.guard if item else None
            if guard is None:
                try:
                    guard = TargetGuard(self.lock_root, action.target_ref).acquire()
                except TargetBusy:
                    return EffectReceipt(op_id, 'UNKNOWN', reason='physical target still active; claims retained')
            try:
                return self._finish(op, action)
            finally:
                guard.close()
                if item:
                    item.guard = None
                    item.launchable = False
        finally:
            mutex.release()

    def close(self):
        # Close only host handles. Inherited process handles keep target exclusion;
        # canonical ACCEPTED/RUNNING/UNKNOWN claims remain in P1 across crashes.
        for item in tuple(self._prepared.values()):
            if not item.mutex.acquire(blocking=False):
                continue  # Active execute owns readback lock through completion.
            try:
                if item.guard is not None:
                    item.guard.close()
                    item.guard = None
                item.launchable = False
            finally:
                item.mutex.release()
