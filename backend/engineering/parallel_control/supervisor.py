"""Detached, per-attempt supervisor; crash-safe STARTING and terminal receipts.

Each guardian is an independent session, owns its child and privately persisted
receipt, and outlives the control caller. A durable STARTING is never respawned.
No TTL releases processes. This synthetic-tested mechanism is ADVISORY; it does
not certify native Codex lifecycle or prevent same-UID file/credential bypass.
Tree receipts cover the process group and observed descendants; a hostile child
which daemonizes before observation needs OS-level containment before ENFORCED.
macOS identity rechecks do not provide Linux pidfd's atomic signalling guarantee.
"""
from __future__ import annotations

# The detached guardian executes this file directly, without inherited PYTHONPATH.
import sys
from pathlib import Path
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engineering.parallel_control.contracts import Attempt, ProcessRef, ControlRequest, ControlResult, Transition, from_wire, to_wire
from engineering.parallel_control.runners import RunnerBinding, ProcessObservation, CancelReceipt
from contextlib import contextmanager
import ctypes
from dataclasses import asdict
import fcntl
import json
import os
import re
import signal
import subprocess
import time
import threading
import uuid

_LABEL = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z')


class StartUnknown(RuntimeError):
    """Spawn acknowledgement is uncertain; reconcile the token, never retry spawn."""
    def __init__(self, start_token: str):
        super().__init__('STARTING unresolved; reconcile by token, do not respawn')
        self.start_token = start_token


def _read(path: Path):
    try:
        with path.open() as stream:
            return json.load(stream)
    except FileNotFoundError:
        return None


def _write(path: Path, value):
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        # Darwin supports fsync on directory fds, as does Linux.
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _lock(path: Path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def boot_identity() -> str:
    if sys.platform.startswith('linux'):
        return Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    if sys.platform == 'darwin':
        return subprocess.check_output(['/usr/sbin/sysctl', '-n', 'kern.bootsessionuuid'],
            stdin=subprocess.DEVNULL, env={'PATH': os.defpath, 'LC_ALL': 'C'}, timeout=2).decode().strip()
    raise RuntimeError('unsupported process identity platform')


class _BSDInfo(ctypes.Structure):
    # proc_bsdinfo from Apple's libproc.h: start timeval has microsecond precision.
    _fields_ = [('flags',ctypes.c_uint32),('status',ctypes.c_uint32),
        ('xstatus',ctypes.c_uint32),('pid',ctypes.c_uint32),('ppid',ctypes.c_uint32),
        ('uid',ctypes.c_uint32),('gid',ctypes.c_uint32),('ruid',ctypes.c_uint32),
        ('rgid',ctypes.c_uint32),('svuid',ctypes.c_uint32),('svgid',ctypes.c_uint32),
        ('reserved',ctypes.c_uint32),('comm',ctypes.c_char*16),('name',ctypes.c_char*32),
        ('nfiles',ctypes.c_uint32),('pgid',ctypes.c_uint32),('jobc',ctypes.c_uint32),
        ('tdev',ctypes.c_uint32),('tpgid',ctypes.c_uint32),('nice',ctypes.c_int32),
        ('start_sec',ctypes.c_uint64),('start_usec',ctypes.c_uint64)]


def _identity(pid: int) -> str | None:
    if type(pid) is not int or pid < 1:
        return None
    if sys.platform == 'darwin':
        data = _BSDInfo()
        library = ctypes.CDLL('/usr/lib/libproc.dylib')
        result = library.proc_pidinfo(pid, 3, 0, ctypes.byref(data), ctypes.sizeof(data))
        if result != ctypes.sizeof(data) or data.status == 5:  # SZOMB
            return None
        return f'{data.start_sec}:{data.start_usec}'
    if sys.platform.startswith('linux'):
        try:
            fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
            return None if fields[0] == 'Z' else fields[19]
        except (FileNotFoundError, ProcessLookupError):
            return None
    raise RuntimeError('unsupported process identity platform')


def _table() -> dict[int, tuple[int, int]]:
    # Snapshot only PID/parent/group, never command lines or credential environment.
    raw = subprocess.check_output(['/bin/ps', '-axo', 'pid=,ppid=,pgid=,stat='],
        stdin=subprocess.DEVNULL, env={'PATH': os.defpath, 'LC_ALL': 'C'}, timeout=2)
    result = {}
    for line in raw.decode().splitlines():
        fields = line.split()
        if len(fields) == 4 and not fields[3].startswith('Z'):
            result[int(fields[0])] = (int(fields[1]), int(fields[2]))
    return result


def _signal_checked(pid: int, identity: str, sig: int):
    if hasattr(os, 'pidfd_open') and hasattr(signal, 'pidfd_send_signal'):
        try:
            fd = os.pidfd_open(pid)
        except ProcessLookupError:
            return
        try:
            if _identity(pid) == identity:
                signal.pidfd_send_signal(fd, sig)
        finally:
            os.close(fd)
    elif _identity(pid) == identity:
        # macOS lacks pidfd: recheck immediately, never use killpg. Same-UID
        # hostile races cannot be certified as ENFORCED on this platform.
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


def _manifest(binding: RunnerBinding):
    data = asdict(binding)
    # Preserve legacy synthetic receipts without weakening exact comparisons.
    # Codex choices are mandatory and must always remain in the manifest.
    if binding.kind == 'synthetic':
        for name in ('service_tier', 'sandbox'):
            if data[name] is None:
                data.pop(name)
    data['cwd'] = str(binding.cwd)
    return json.loads(json.dumps(data))


class Supervisor:
    """Host-owned RunnerPort. Restart this handle against the same private root.

    reserve() durably records STARTING for fault-injection/reconciliation. Calling
    start() after reserve() never launches; only the start() call that created the
    record may spawn its independent guardian. Host config must authorize binding
    and cancel grant; controller fencing remains P1/P4's responsibility.
    """
    def __init__(self, root: Path, *, bindings: tuple[RunnerBinding, ...]):
        if not isinstance(root, Path) or not root.is_absolute() or root.is_symlink():
            raise ValueError('root must be a host-bound absolute private directory')
        root = root.resolve()  # macOS /var and /tmp are standard host aliases.
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
            raise ValueError('root must be private, owned, and contain no symlink components')
        self.root = root
        self.bindings = {b.runner_ref: b for b in bindings}
        if len(self.bindings) != len(bindings):
            raise ValueError('duplicate runner binding')
        self.boot = boot_identity()

    @staticmethod
    def process_alive(pid: int) -> bool:
        return _identity(pid) is not None

    def _validate(self, attempt: Attempt, binding: RunnerBinding):
        if (not isinstance(attempt, Attempt) or not _LABEL.fullmatch(attempt.attempt_id)
                or attempt.state not in ('RESERVED', 'STARTING', 'RUNNING')
                or self.bindings.get(binding.runner_ref) != binding
                or attempt.runner_ref not in (None, binding.runner_ref)):
            raise ValueError('attempt or host binding mismatch')

    def _directory(self, attempt_id: str) -> Path:
        if not isinstance(attempt_id, str) or not _LABEL.fullmatch(attempt_id):
            raise ValueError('invalid attempt identifier')
        path = self.root / attempt_id
        if path.is_symlink():
            raise ValueError('attempt directory may not be a symlink')
        return path

    def _reserve(self, attempt: Attempt, binding: RunnerBinding):
        self._validate(attempt, binding)
        path = self._directory(attempt.attempt_id)
        with _lock(self.root / 'admission.lock'):
            existing = _read(path / 'starting.json')
            if existing is not None:
                if (existing['task_id'] != attempt.task_id or existing['generation'] != attempt.generation
                        or existing['binding'] != _manifest(binding)):
                    raise ValueError('attempt token is bound to different task or runner')
                return path, existing, False
            if path.exists():
                raise StartUnknown('UNKNOWN')  # Crash left a directory without a durable token.
            path.mkdir(mode=0o700, exist_ok=False)
            record = dict(attempt_id=attempt.attempt_id, task_id=attempt.task_id,
                generation=attempt.generation, start_token=uuid.uuid4().hex,
                boot_identity=self.boot, binding=_manifest(binding), state='STARTING')
            _write(path / 'starting.json', record)
            return path, record, True

    def reserve(self, attempt: Attempt, binding: RunnerBinding) -> str:
        return self._reserve(attempt, binding)[1]['start_token']

    def start(self, attempt: Attempt, binding: RunnerBinding) -> ProcessRef:
        self._validate(attempt, binding)
        # Serialize this attempt through acknowledgement, so a concurrent caller
        # cannot time out while its creator is still launching. Caller death
        # releases the lock; a retained STARTING still never permits respawn.
        with _lock(self.root / ('.start-' + attempt.attempt_id + '.lock')):
            path, record, created = self._reserve(attempt, binding)
            if created and attempt.state != 'RESERVED':
                raise StartUnknown(record['start_token'])
            return self._launch(attempt.attempt_id, path, record, created)

    def _launch(self, attempt_id, path, record, created):
        if created:
            with open(path / 'guardian.log', 'xb') as log:
                os.chmod(path / 'guardian.log', 0o600)
                guardian = subprocess.Popen(
                    [sys.executable, '-B', str(Path(__file__).resolve()), '--guard', str(path)],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    start_new_session=True, cwd=self.root,
                    env={'PATH': os.defpath, 'LC_ALL': 'C'})
            # Reap if possible without tying guardian lifetime to caller lifetime.
            # A Popen object may outlive its parent; no shutdown/atexit kill hooks.
            threading.Thread(target=guardian.wait, daemon=True).start()
        deadline = time.monotonic() + (3 if created else .2)
        while True:
            observed = self.reconcile(attempt_id)
            if observed.process_ref is not None and observed.state != 'UNKNOWN':
                return observed.process_ref
            if time.monotonic() >= deadline:
                raise StartUnknown(record['start_token'])
            time.sleep(.01)

    def reconcile(self, attempt_id: str) -> ProcessObservation:
        path = self._directory(attempt_id)
        starting = _read(path / 'starting.json')
        if starting is None:
            return ProcessObservation(process_ref=None, state='UNKNOWN', reason='start_token_missing')
        running = _read(path / 'running.json')
        if running is None:
            return ProcessObservation(process_ref=None, state='UNKNOWN', reason='STARTING_identity_unresolved')
        process = from_wire(ProcessRef, running['process_ref'])
        if process.start_token != starting['start_token']:
            return ProcessObservation(process_ref=None, state='UNKNOWN', reason='start_token_mismatch')
        return self.inspect(process)

    def _find(self, process: ProcessRef) -> Path | None:
        for path in self.root.iterdir():
            if path.is_dir() and not path.is_symlink():
                starting = _read(path / 'starting.json')
                if starting is not None and starting['start_token'] == process.start_token:
                    return path
        return None

    def inspect(self, process: ProcessRef) -> ProcessObservation:
        path = self._find(process)
        running = None if path is None else _read(path / 'running.json')
        unknown = ProcessObservation(process_ref=process, state='UNKNOWN', reason='process_identity_unverified')
        if (running is None or from_wire(ProcessRef, running['process_ref']) != process
                or process.boot_identity != boot_identity()):
            return unknown
        terminal = _read(path / 'terminal.json')
        if terminal is not None:
            if terminal['process_ref'] != to_wire(process):
                return unknown
            return ProcessObservation(process_ref=process, state=terminal['state'],
                exit_code=terminal['exit_code'], result_refs=tuple(terminal['result_refs']))
        guardian = running['guardian']
        if _identity(guardian['pid']) != guardian['start_identity']:
            return ProcessObservation(process_ref=process, state='UNKNOWN', reason='guardian_lost_no_terminal_receipt')
        if _identity(process.pid) != process.start_identity:
            # Root may have exited while still-live descendants retain the claim.
            tree = _read(path / 'tree.json') or {}
            if not any(_identity(int(pid)) == ident for pid, ident in tree.items()):
                return unknown
        state = 'CANCEL_REQUESTED' if (path / 'cancel.json').exists() else 'RUNNING'
        return ProcessObservation(process_ref=process, state=state)

    def cancel(self, process: ProcessRef, grant_ref: str) -> CancelReceipt:
        path = self._find(process)
        observed = self.inspect(process)
        if path is None or observed.state == 'UNKNOWN':
            return CancelReceipt(process_ref=process, state='UNKNOWN', confirmed=False, reason=observed.reason)
        binding = _read(path / 'starting.json')['binding']
        host_binding = self.bindings.get(process.runner_ref)
        if (host_binding is None or _manifest(host_binding) != binding
                or grant_ref not in host_binding.cancel_grants):
            return CancelReceipt(process_ref=process, state=observed.state, confirmed=False, reason='cancel_grant_denied')
        if observed.confirmed_terminal:
            return CancelReceipt(process_ref=process, state=observed.state, confirmed=True)
        _write(path / 'cancel.json', {'process_ref': to_wire(process), 'grant_ref': grant_ref})
        return CancelReceipt(process_ref=process, state='CANCEL_REQUESTED', confirmed=False)

    def _dispatch_once(self, path, name, request, client):
        # Retain the exact request across lost socket acknowledgements. P1 owns
        # authoritative state/events; these are only the executor's send receipts.
        with _lock(path / 'publication.lock'):
            previous = _read(path / (name + '.json'))
            if previous is None:
                _write(path / (name + '.json'), to_wire(request))
            else:
                retained = from_wire(ControlRequest, previous)
                if retained.payload != request.payload:
                    raise ValueError('publication payload changed for the same lifecycle receipt')
                request = retained
            return client.dispatch(request)

    def start_controlled(self, attempt: Attempt, binding: RunnerBinding, *, client, repo_id: str) -> ProcessRef:
        """P1 ControlClient admission before spawn, including stale-channel denial.

        Failure after local STARTING stays ambiguous. Neither lost P1 ack nor a
        fresh handle permits respawn. The supplied client is a host-bound channel;
        no HostContext is accepted from the worker or written into its environment.
        """
        self._validate(attempt, binding)
        # Share the same start lock with standalone callers, including the
        # controlled snapshot/admission and RUNNING publication acknowledgement.
        with _lock(self.root / ('.start-' + attempt.attempt_id + '.lock')):
            view = client.snapshot(repo_id)
            current = next((a for a in view.attempts if a.attempt_id == attempt.attempt_id), None)
            if (current is None or current.task_id != attempt.task_id or current.generation != attempt.generation
                    or current.runner_ref != binding.runner_ref):
                raise PermissionError('attempt was not claimed through the host control channel')
            path, record, created = self._reserve(current, binding)
            if current.state == 'RESERVED':
                request = ControlRequest(request_id='start-' + record['start_token'],
                    expected_revision=view.revision, action='transition',
                    payload=Transition(entity_kind='attempt', entity_id=current.attempt_id, state='STARTING'))
                result = self._dispatch_once(path, 'publish-starting', request, client)
                if result.status != 'ok':
                    raise PermissionError('control admission ' + result.status)
            elif created:
                # The database says STARTING/RUNNING, but local identity is missing.
                # It may have spawned before the local journal was lost. Never retry.
                raise StartUnknown(record['start_token'])
            process = self._launch(current.attempt_id, path, record, created)
            # Fast processes may already have exited. Publish RUNNING identity first;
            # the host separately calls publish_control with a verified exit callback.
            view = client.snapshot(repo_id)
            current = next(a for a in view.attempts if a.attempt_id == current.attempt_id)
            if current.state in ('STARTING', 'UNKNOWN'):
                request = ControlRequest(request_id='running-' + process.start_token,
                    expected_revision=view.revision, action='transition',
                    payload=Transition(entity_kind='attempt', entity_id=current.attempt_id,
                                       state='RUNNING', process_ref=process))
                result = self._dispatch_once(path, 'publish-running', request, client)
                if result.status != 'ok':
                    raise StartUnknown(process.start_token)
            elif current.process_ref != process:
                raise StartUnknown(process.start_token)
            return process

    def publish_control(self, attempt_id: str, *, client, repo_id: str, confirm_exit=None) -> ControlResult:
        """Publish observed lifecycle to P1, idempotently; never release claims here.

        confirm_exit is the trusted host's Authority.confirm_exit registrar. It is
        called only with a verified durable terminal receipt, never with a model
        claim. Actual release still requires P1's separate resource operation.
        """
        observed = self.reconcile(attempt_id)
        view = client.snapshot(repo_id)
        current = next((a for a in view.attempts if a.attempt_id == attempt_id), None)
        if current is None:
            raise PermissionError('unknown control attempt')
        path = self._directory(attempt_id)
        record = _read(path / 'starting.json')
        if (record is None or current.task_id != record['task_id'] or current.generation != record['generation']
                or current.runner_ref != record['binding']['runner_ref']
                or (current.process_ref is not None and observed.process_ref is not None
                    and current.process_ref != observed.process_ref)):
            raise PermissionError('control attempt does not match local process receipt')
        if observed.confirmed_terminal:
            if confirm_exit is None:
                raise PermissionError('terminal publication requires host exit verification registrar')
            confirm_exit(attempt_id, str(path / 'terminal.json'))
        if (current.state == observed.state and current.process_ref == observed.process_ref
                and current.result_refs == observed.result_refs):
            return ControlResult(status='ok', revision=view.revision,
                                 data={'state': current.state}, reason='already_current')
        request = ControlRequest(request_id='observe-' + record['start_token'] + '-' + observed.state,
            expected_revision=view.revision, action='transition',
            payload=Transition(entity_kind='attempt', entity_id=attempt_id,
                state=observed.state, process_ref=observed.process_ref, result_refs=observed.result_refs))
        return self._dispatch_once(path, 'publish-' + observed.state.lower(), request, client)

    def cancel_controlled(self, process: ProcessRef, grant_ref: str, *, client, repo_id: str) -> CancelReceipt:
        """Fence the cancel through P1 before requesting any process signals."""
        path = self._find(process)
        observed = self.inspect(process)
        if path is None or observed.state == 'UNKNOWN':
            return CancelReceipt(process_ref=process, state='UNKNOWN', confirmed=False, reason=observed.reason)
        binding = self.bindings.get(process.runner_ref)
        if binding is None or grant_ref not in binding.cancel_grants:
            return CancelReceipt(process_ref=process, state=observed.state, confirmed=False, reason='cancel_grant_denied')
        record = _read(path / 'starting.json')
        view = client.snapshot(repo_id)
        current = next((a for a in view.attempts if a.attempt_id == record['attempt_id']), None)
        if current is None or current.process_ref != process:
            return CancelReceipt(process_ref=process, state='UNKNOWN', confirmed=False, reason='control_identity_mismatch')
        request = ControlRequest(request_id='cancel-' + process.start_token,
            expected_revision=view.revision, action='transition',
            payload=Transition(entity_kind='attempt', entity_id=current.attempt_id,
                               state='CANCEL_REQUESTED', process_ref=process))
        result = self._dispatch_once(path, 'publish-cancel-requested', request, client)
        if result.status != 'ok':
            return CancelReceipt(process_ref=process, state=observed.state, confirmed=False,
                                 reason='control_cancel_' + result.status)
        return self.cancel(process, grant_ref)


def _guard(path: Path):
    os.umask(0o077)
    # A duplicate guardian for a token waits; after the first exits it sees a
    # running/terminal record and refuses to start another process.
    with _lock(path / 'guardian.lock'):
        if (path / 'running.json').exists() or (path / 'terminal.json').exists():
            return
        record = _read(path / 'starting.json')
        if record['boot_identity'] != boot_identity():
            return
        raw = record['binding']
        binding = RunnerBinding(**dict(raw, cwd=Path(raw['cwd']), argv=tuple(raw['argv']),
            cancel_grants=tuple(raw['cancel_grants']), environment=tuple(tuple(p) for p in raw['environment'])))
        with open(path / 'stdout.log', 'xb') as out, open(path / 'stderr.log', 'xb') as err:
            child = subprocess.Popen(
                [sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(path)],
                stdin=subprocess.DEVNULL, stdout=out,
                stderr=err, cwd=binding.cwd, env=binding.env(), start_new_session=True)
            identity = _identity(child.pid)
            if identity is None:
                # No verified identity means no terminal/release assertion.
                child.wait()
                return
            process = ProcessRef(start_token=record['start_token'], pid=child.pid,
                start_identity=identity, boot_identity=record['boot_identity'], runner_ref=binding.runner_ref)
            _write(path / 'running.json', {'process_ref': to_wire(process),
                'guardian': {'pid': os.getpid(), 'start_identity': _identity(os.getpid())}})
            tracked = {child.pid: identity}
            cancelling = None
            last_tree = None
            while True:
                try:
                    table = _table()
                except (OSError, subprocess.SubprocessError):
                    # A failed observation is not an empty process tree. Keep
                    # every known identity and receipt unchanged until a fresh
                    # sample succeeds; never infer exit or signal from failure.
                    time.sleep(.02)
                    continue
                # Reparented children in the worker's own group remain owned;
                # descendants which create a new session are tracked by ancestry.
                live = {pid: ident for pid, ident in tracked.items() if _identity(pid) == ident}
                owned = set(live)
                changed = True
                while changed:
                    changed = False
                    for pid, (ppid, pgid) in table.items():
                        if pid not in owned and (ppid in owned or pgid == child.pid):
                            ident = _identity(pid)
                            if ident is not None:
                                owned.add(pid)
                                tracked[pid] = live[pid] = ident
                                changed = True
                if live != last_tree:
                    _write(path / 'tree.json', {str(k): v for k, v in live.items()})
                    last_tree = dict(live)
                request = _read(path / 'cancel.json')
                if request is not None and request['process_ref'] == to_wire(process):
                    if cancelling is None:
                        cancelling = time.monotonic()
                    sig = signal.SIGTERM if time.monotonic() - cancelling < .3 else signal.SIGKILL
                    # Individual identities only; never killpg or unverified PID.
                    for pid, ident in reversed(tuple(live.items())):
                        _signal_checked(pid, ident, sig)
                code = child.poll()
                if code is not None and not live:
                    out.flush()
                    err.flush()
                    os.fsync(out.fileno())
                    os.fsync(err.fileno())
                    _write(path / 'terminal.json', dict(process_ref=to_wire(process),
                        state='CANCELLED' if cancelling is not None else 'EXITED', exit_code=code,
                        result_refs=[str(path / 'stdout.log'), str(path / 'stderr.log'), str(path / 'terminal.json')]))
                    return
                time.sleep(.02)


def _worker(path: Path):
    # Gate exec so even an immediately exiting target has a verified start identity.
    # PID/start identity survive exec. If guardian dies before opening the gate,
    # terminate without executing and leave the ambiguous STARTING intact.
    deadline = time.monotonic() + 5
    while not (path / 'running.json').exists():
        if time.monotonic() >= deadline:
            raise SystemExit(125)
        time.sleep(.01)
    raw = _read(path / 'starting.json')['binding']
    binding = RunnerBinding(**dict(raw, cwd=Path(raw['cwd']), argv=tuple(raw['argv']),
        cancel_grants=tuple(raw['cancel_grants']), environment=tuple(tuple(p) for p in raw['environment'])))
    os.chdir(binding.cwd)
    os.execve(binding.argv[0], binding.argv, binding.env())


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] not in ('--guard', '--worker'):
        raise SystemExit('host-bound guardian entry only')
    (_guard if sys.argv[1] == '--guard' else _worker)(Path(sys.argv[2]))
