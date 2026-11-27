"""Pinned Hermes producer call sites; no scheduler, database or network on import.

I0 installs the three hash-checked patches before starting its existing ticker.
The same trusted factory is inherited by native detached workers. The factory
returns NativeRoutineHook over the existing Core owner socket, not another Store.
"""
import contextvars
import functools
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading

from assisthub_core.ui26_routines import RoutineError

PIN = 'c07501ec411b5364e5b12b7258c25a6a4c758545'
_CONTEXT = contextvars.ContextVar('ui26_native_execution', default=None)
_HOOK = None
_FACTORY_LOCK = threading.RLock()


class NativeServicePort:
    """Same-process port. Core owns the existing service, lock and connection."""
    def __init__(self, service, identity):
        self.service, self.identity = service, dict(identity)

    def observe(self, operation, payload):
        return self.service.native(operation, payload, self.identity)

    def record_terminal(self, provider, job_id, run_id, status, terminal_at, result_ref=None):
        if result_ref is not None:
            self.observe('native_evidence', dict(provider=provider, job_id=job_id,
                run_id=run_id, result_ref=result_ref))
        return self.observe('native_terminal', dict(provider=provider, job_id=job_id,
            run_id=run_id, status=status, terminal_at=terminal_at))['inserted']

    def poll(self, identity):
        return self.service.poll(identity)


class CoreNativePort:
    """Detached-worker port: existing owner-only CoreClient, no second writer."""
    def __init__(self, client, selector):
        self.client, self.selector = client, selector

    def _call(self, operation, payload):
        reply = self.client.call('ui26_routines', {
            'selector': self.selector, 'operation': operation, 'args': payload})
        if isinstance(reply, dict) and 'routine_error' in reply:
            error = reply['routine_error']
            raise RoutineError(error['code'], error['message'], error['status'])
        return reply

    observe = _call

    def record_terminal(self, provider, job_id, run_id, status, terminal_at, result_ref=None):
        if result_ref is not None:
            self.observe('native_evidence', dict(provider=provider, job_id=job_id,
                run_id=run_id, result_ref=result_ref))
        return self.observe('native_terminal', dict(provider=provider, job_id=job_id,
            run_id=run_id, status=status, terminal_at=terminal_at))['inserted']

    def poll(self, identity):
        # Selector is privileged host configuration, not identity from JSON.
        return self._call('list', {})


class NativeResults:
    """Read only actual native output files under this profile's cron/output.

    SHA-256 records the bytes saved for the execution. Native filenames have
    second precision and may be overwritten; an old ref must then fail honestly.
    Symlinks (including intermediate components) and cross-job refs are refused.
    """
    def __init__(self, output_root):
        self.root = Path(output_root).absolute()
        if self.root.is_symlink() or self.root.resolve() != self.root:
            raise ValueError('Native output root must be canonical, not a symlink')

    def _path(self, job_id, relative):
        parts = Path(relative).parts
        if (not re.fullmatch(r'[A-Za-z0-9_-]+', job_id) or len(parts) != 2
                or parts[0] != job_id or not self.filename_valid(parts[1])):
            raise RoutineError('RESULT_FORBIDDEN', 'Native artifact is outside this job', 403)
        path = self.root.joinpath(*parts)
        if any(p.is_symlink() for p in (self.root, path.parent, path)):
            raise RoutineError('RESULT_FORBIDDEN', 'Native artifact symlink refused', 403)
        if not path.resolve().is_relative_to(self.root):
            raise RoutineError('RESULT_FORBIDDEN', 'Native artifact escaped its root', 403)
        return path

    def filename_valid(self, name):
        return re.fullmatch(r'\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.md', name)

    def _read(self, job_id, relative):
        path = self._path(job_id, relative)
        # Directory-relative descriptors close the check/open symlink race for
        # both the job directory and the file. Root ancestors are trusted host
        # configuration; the root itself may not be replaced by a symlink.
        flags = os.O_RDONLY | os.O_NOFOLLOW
        root_fd = os.open(self.root, flags | os.O_DIRECTORY)
        try:
            job_fd = os.open(job_id, flags | os.O_DIRECTORY, dir_fd=root_fd)
            try:
                fd = os.open(path.name, flags, dir_fd=job_fd)
                with os.fdopen(fd, 'rb') as stream:
                    return stream.read()
            finally:
                os.close(job_fd)
        finally:
            os.close(root_fd)

    def reference(self, job_id, path):
        try:
            relative = Path(path).absolute().relative_to(self.root).as_posix()
        except ValueError as error:
            raise RoutineError('RESULT_FORBIDDEN', 'Unbound native artifact', 403) from error
        content = self._read(job_id, relative)
        return relative + '@sha256:' + hashlib.sha256(content).hexdigest()

    def __call__(self, job_id, ref):
        try:
            relative, digest = ref.rsplit('@sha256:', 1)
            if not re.fullmatch(r'[0-9a-f]{64}', digest):
                raise ValueError('digest')
            content = self._read(job_id, relative)
            if hashlib.sha256(content).hexdigest() != digest:
                raise RoutineError('RESULT_CHANGED', 'Native artifact was overwritten', 409)
            return {'text': content.decode('utf-8'), 'result_ref': ref}
        except (OSError, ValueError, UnicodeError) as error:
            raise RoutineError('RESULT_UNAVAILABLE', 'Native artifact is unavailable', 404) from error


class NativeRoutineHook:
    def __init__(self, consumer, port, home, job_ids, source_timer=None):
        self.consumer, self.port = consumer, port
        self.home = Path(home).resolve()
        self.job_ids = frozenset(job_ids)
        self.source_timer = source_timer
        self.results = NativeResults(self.home / 'cron/output')

    def in_profile(self):
        from hermes_constants import get_hermes_home
        return get_hermes_home().resolve() == self.home

    def bound(self, job_id):
        return self.in_profile() and job_id in self.job_ids

    def evidence(self, job_id, execution_id, **fields):
        if self.bound(job_id):
            return self.port.observe('native_evidence', dict(provider='hermes',
                job_id=job_id, run_id=execution_id, **fields))
        return {}

    def terminal(self, row):
        if not row or not self.bound(row['job_id']):
            return
        if row['status'] not in ('completed', 'failed'):
            # Native 'unknown' means side effects/terminal outcome are unknown.
            return
        evidence = self.evidence(row['job_id'], row['id'])
        return self.consumer.terminal(dict(provider='hermes', job_id=row['job_id'],
            run_id=row['id'], status={'completed': 'succeeded', 'failed': 'failed'}[row['status']],
            terminal_at=row['finished_at'], result_ref=evidence.get('result_ref')))

    @staticmethod
    def _is_auth_error(exc):
        if isinstance(exc, PermissionError):
            return True
        if isinstance(exc, RoutineError) and exc.code in ('AUTH_REQUIRED', 'ROUTINE_FORBIDDEN', 'PRODUCER_REQUIRED'):
            return True
        return False

    def tick(self):
        if not self.in_profile():
            return
        if self.source_timer is not None:
            self.source_timer.tick()
        from cron.jobs import get_job
        ledger = self.home / 'cron/executions.db'
        # Native list_executions has a 500 cap and timestamp-only pagination;
        # read a consistent full retained snapshot, including equal timestamps.
        rows = []
        if ledger.exists():
            with sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True) as conn:
                conn.row_factory = sqlite3.Row
                rows = [dict(r) for r in conn.execute('SELECT * FROM executions ORDER BY claimed_at,id')]
        for row in rows:
            try:
                self.terminal(row)
            except Exception as exc:
                if self._is_auth_error(exc):
                    raise
        for job_id in self.job_ids:
            try:
                job = get_job(job_id)
                mine = [r for r in rows if r['job_id'] == job_id]
                # repeat.completed is a terminal counter for infinite recurring jobs;
                # finite one-shots pre-claim their budget and cannot prove coverage.
                repeat = (job or {}).get('repeat') or {}
                eligible = bool(job and job.get('schedule', {}).get('kind') in ('cron', 'interval')
                    and repeat.get('times') is None
                    and all(r['status'] in ('completed', 'failed') for r in mine))
                self.port.observe('native_history', dict(provider='hermes', job_id=job_id,
                    completed=repeat.get('completed'), eligible=eligible,
                    terminal_ids=[r['id'] for r in mine if r['status'] in ('completed', 'failed')]))
            except Exception as exc:
                if self._is_auth_error(exc):
                    raise
        return self.consumer.tick()


def configure(hook):
    """Trusted host bootstrap only. No browser/config-dict identity selection."""
    global _HOOK
    with _FACTORY_LOCK:
        if _HOOK is not None and _HOOK is not hook:
            raise RuntimeError('Native routine hook already configured')
        _HOOK = hook
    return hook


def _hook():
    global _HOOK
    with _FACTORY_LOCK:
        if _HOOK is None:
            target = os.environ.get('UI26_ROUTINES_HOOK_FACTORY', '')
            if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*', target):
                raise RuntimeError('Installed U22 hook requires trusted UI26_ROUTINES_HOOK_FACTORY')
            module, name = target.split(':')
            configure(getattr(importlib.import_module(module), name)())
        return _HOOK


def native_terminal(record):
    return _hook().terminal(record)


def observe_execution(function):
    @functools.wraps(function)
    def execute(job, *args, **kwargs):
        token = _CONTEXT.set((job['id'], job.get('execution_id')))
        try:
            return function(job, *args, **kwargs)
        finally:
            _CONTEXT.reset(token)
    return execute


def observe_output(function):
    @functools.wraps(function)
    def save(job_id, output):
        path = function(job_id, output)
        current = _CONTEXT.get()
        hook = _hook()
        if current and current[0] == job_id and current[1] and hook.bound(job_id):
            hook.evidence(job_id, current[1], result_ref=hook.results.reference(job_id, path))
        return path
    return save


def observe_usage(function):
    @functools.wraps(function)
    def audit(record):
        result = function(record)
        current = _CONTEXT.get()
        if current and current[1] and current[0] == record.get('job_id'):
            # Native fire_id is not Core attempt_id. Preserve absent/None token
            # fields and no fabricated price, billing mode, provider or attempt.
            usage = {k: record.get(k) for k in ('fire_id', 'ts', 'model',
                'prompt_tokens', 'completion_tokens', 'total_tokens', 'error')}
            _hook().evidence(current[0], current[1], usage=usage)
        return result
    return audit


def observe_tick(function):
    @functools.wraps(function)
    def tick(*args, **kwargs):
        # Policy deadline is evaluated before native due-job admission, including
        # idle ticks. Per-job deleted/404 or broken-job hook errors are isolated
        # so healthy native cron jobs still execute on schedule.
        hook = _hook()
        try:
            hook.tick()
        except Exception as exc:
            if NativeRoutineHook._is_auth_error(exc):
                raise
        result = function(*args, **kwargs)
        try:
            hook.tick()
        except Exception as exc:
            if NativeRoutineHook._is_auth_error(exc):
                raise
        return result
    return tick


# Deliberately exact pin, no fuzzy replacement or patch of a different checkout.
_PATCHES = {
    'cron/executions.py': ('03a93911ebeed5d3935bf79b758f9cdecdfbaaa26b9adcc9b8f4b7a67fac4584', [
        ('    try:\n        from agent.monitoring.cron_health import emit_execution_state',
         '    from deploy.hermes.ui26_routines_hook import native_terminal\n'
         '    native_terminal(record)\n    try:\n        from agent.monitoring.cron_health import emit_execution_state')]),
    'cron/scheduler.py': ('f59d641fcc5182a83275da4b45340dd6d7d96f3ab7af6cecf801376def6cc426', [
        ('def _run_one_job_body(\n', '@__import__("deploy.hermes.ui26_routines_hook", fromlist=["observe_execution"]).observe_execution\ndef _run_one_job_body(\n'),
        ('# Response marker that suppresses delivery',
         'from deploy.hermes.ui26_routines_hook import observe_output, observe_usage\n'
         'save_job_output = observe_output(save_job_output)\n\n# Response marker that suppresses delivery'),
        ('def _interpreter_shutting_down(', '_write_usage_audit = observe_usage(_write_usage_audit)\n\ndef _interpreter_shutting_down(')]),
    'cron/scheduler_tick.py': ('a1f908f141d6d3d14abd132d8f247ed76e87fb04b1a62059c129442099e620cd', [
        ('def tick(verbose=True', 'from deploy.hermes.ui26_routines_hook import observe_tick\n\n@observe_tick\ndef tick(verbose=True')]),
}


def patch_native(root, *, apply=False):
    """I0 integration command; tests apply ONLY to a disposable copy of the pin.

    Validate every preimage before writing any file. Rerun accepts only the exact
    generated postimage. No edits to the lane's shared or upstream source paths.
    """
    changes = []
    for relative, (digest, replacements) in _PATCHES.items():
        path = Path(root) / relative
        data = path.read_bytes()
        text = data.decode()
        if hashlib.sha256(data).hexdigest() != digest:
            # Idempotent install: remove each exact replacement to check pin.
            preimage = text
            for old, new in reversed(replacements):
                if preimage.count(new) != 1:
                    raise ValueError('Native source pin mismatch: ' + relative)
                preimage = preimage.replace(new, old, 1)
            if hashlib.sha256(preimage.encode()).hexdigest() != digest:
                raise ValueError('Native source pin mismatch: ' + relative)
            continue
        for old, new in replacements:
            if text.count(old) != 1:
                raise ValueError('Native source seam mismatch: ' + relative)
            text = text.replace(old, new, 1)
        changes.append((path, text))
    if apply:
        for path, text in changes:
            path.write_text(text)
    return [str(p) for p, _ in changes]


class TimerResults(NativeResults):
    """Artifacts made by the dedicated source service, never Hermes output."""
    def filename_valid(self, name):
        return re.fullmatch(r'[0-9a-f]{32}\.md', name)


def capture_source_timer(root, job_id, command):
    """ExecStart wrapper for an explicitly bound source unit (not a scheduler).

    A real systemd INVOCATION_ID identifies this service attempt. C0 installs
    this only on its unique disposable unit; U08 owns any legacy Bili wrapper.
    The terminal artifact survives a Core outage, so tick replays without
    re-executing the command. The source command/identity are trusted host config.
    """
    from datetime import datetime, timezone
    import subprocess
    invocation = os.environ.get('INVOCATION_ID', '')
    if not re.fullmatch(r'[0-9a-f]{32}', invocation) or not re.fullmatch(r'[A-Za-z0-9_-]+', job_id):
        raise ValueError('Native systemd invocation and explicit source job required')
    root = Path(root).resolve()
    directory = root/job_id
    if directory.is_symlink():
        raise ValueError('Source artifact directory symlink refused')
    directory.mkdir(parents=True, exist_ok=True)
    receipt = directory/(invocation+'.json')
    output = directory/(invocation+'.md')
    temporary = directory/(invocation+'.pending')
    if receipt.exists() or output.exists() or temporary.exists():
        raise ValueError('Source invocation already captured; do not rerun its effect')
    with temporary.open('x') as stream:
        json.dump({'run_id': invocation, 'status': 'started_outcome_unknown'}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    reply = subprocess.run(command, capture_output=True, text=True, check=False)
    with output.open('x') as stream:
        stream.write(reply.stdout + '\n' + reply.stderr)
    result_ref = TimerResults(root).reference(job_id, output)
    event = dict(provider='systemd', job_id=job_id, run_id=invocation,
        status='succeeded' if reply.returncode == 0 else 'failed',
        terminal_at=datetime.now(timezone.utc).isoformat(), result_ref=result_ref,
        exit_code=reply.returncode)
    with temporary.open('w') as stream:
        json.dump(event, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, receipt)
    return reply.returncode


class SourceTimerHook:
    """Replay the dedicated source's real capture artifacts on host tick.

    Coverage stays lower-bound: no claim about historical legacy runs, crashes
    before a terminal artifact, or a Bili timer's deployment is inferred.
    """
    def __init__(self, consumer, root, job_ids):
        self.consumer, self.root, self.job_ids = consumer, Path(root).resolve(), frozenset(job_ids)
        self.results = TimerResults(self.root)

    def tick(self):
        for job_id in sorted(self.job_ids):
            directory = self.root/job_id
            if directory.is_symlink():
                raise RoutineError('RESULT_FORBIDDEN', 'Source artifact directory symlink refused', 403)
            for path in sorted(directory.glob('*.json')):
                if path.is_symlink() or not re.fullmatch(r'[0-9a-f]{32}\.json', path.name):
                    raise RoutineError('INVALID_TERMINAL', 'Invalid source terminal artifact', 400)
                event = json.loads(path.read_text())
                if event['provider'] != 'systemd' or event['job_id'] != job_id or event['run_id'] != path.stem:
                    raise RoutineError('INVALID_TERMINAL', 'Source invocation scope mismatch', 400)
                # Count the observed terminal even if later artifact retention
                # makes the result unavailable. Result reads validate its bytes.
                self.results._path(job_id, event['result_ref'].split('@sha256:')[0])
                self.consumer.terminal(event)
        return self.consumer.tick()
