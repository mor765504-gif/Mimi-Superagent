#!/usr/bin/python3
"""sshd forced command, executed as mimi-sandbox. Never runs host user code."""
import base64
from contextlib import closing, contextmanager
import fcntl
import os
from pathlib import Path
import re
import signal
import select
import subprocess
import sys
import time

ROOT = Path('/srv/mimi-sandbox')
STATE = ROOT / 'state'

def kill(pid):
    try: os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError: pass

# Retain single-use tokens beyond the 180s run/10s SSH control bounds. Prune
# lazily on subsequent operations; no daemon and no per-token lock accumulation.
STATE_TTL = 3600
POLL_SECONDS = .02


@contextmanager
def state_lock(*, prune=False):
    with (STATE / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            if prune:
                now = time.time()
                for marker in STATE.glob('*.pid'):
                    if (re.fullmatch('[a-f0-9]{32}', marker.stem) and
                            now - marker.stat().st_mtime > STATE_TTL):
                        marker.unlink(missing_ok=True)
                for suffix in ('.done', '.cancel'):
                    for marker in STATE.glob('*' + suffix):
                        if (re.fullmatch('[a-f0-9]{32}', marker.stem) and
                                now - marker.stat().st_mtime > STATE_TTL and
                                not marker.with_suffix('.pid').exists()):
                            marker.unlink(missing_ok=True)
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def finish(token):
    # Called under the state lock, only after the process group is killed and
    # its leader reaped (or no child was ever spawned).
    (STATE / (token + '.done')).touch()
    (STATE / (token + '.pid')).unlink(missing_ok=True)
    (STATE / (token + '.cancel')).unlink(missing_ok=True)


def cancel_command(token, timeout=8):
    marker = STATE / (token + '.pid')
    done = STATE / (token + '.done')
    with state_lock(prune=True):
        if done.exists(): return 0
        (STATE / (token + '.cancel')).touch()
        # Before registration: the durable request prevents any future spawn.
        if not marker.exists(): return 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with state_lock():
            if done.exists(): return 0
        time.sleep(POLL_SECONDS)
    print('MTS_CANCEL_UNCONFIRMED', file=sys.stderr)
    return 75


@contextmanager
def exit_watcher(child):
    # Observe exit without reaping. The group leader's PID stays reserved until
    # group cleanup, so a late cancel cannot signal a reused, unrelated PGID.
    if hasattr(os, 'waitid'):
        yield lambda: os.waitid(os.P_PID, child.pid,
                                os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    else:  # macOS local lifecycle fixtures; production launcher is Linux.
        with closing(select.kqueue()) as queue:
            try:
                queue.control([select.kevent(child.pid, filter=select.KQ_FILTER_PROC,
                              flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                              fflags=select.KQ_NOTE_EXIT)], 0, 0)
            except ProcessLookupError:
                yield lambda: True
            else:
                yield lambda: bool(queue.control(None, 1, 0))


def run_command(token, cmd, seconds):
    marker = STATE / (token + '.pid')
    requested = STATE / (token + '.cancel')
    with state_lock(prune=True):
        if marker.exists() or (STATE / (token + '.done')).exists(): return 64
        if requested.exists():
            finish(token)
            return 130
        # Register BEFORE spawn. Cancel never interprets this as a host PID.
        marker.write_text('starting')
    child = None
    deadline = time.monotonic() + min(180, max(1, int(seconds)))
    try:
        child = subprocess.Popen(cmd, start_new_session=True)
        with state_lock(): marker.write_text(str(child.pid))
        with exit_watcher(child) as exited:
            while True:
                with state_lock(): cancelled = requested.exists()
                if cancelled: return 130
                if exited(): break
                if time.monotonic() >= deadline:
                    print('MTS_SANDBOX_TIMEOUT', file=sys.stderr)
                    return 124
                time.sleep(POLL_SECONDS)
        # Cleanup/reap in finally also handles descendants of a natural exit.
    finally:
        if child is not None:
            kill(child.pid)
            child.wait()
        with state_lock(): finish(token)
    return child.returncode


def main():
    args = os.environ.get('SSH_ORIGINAL_COMMAND', '').split()
    if len(args) < 2 or not re.fullmatch('[a-f0-9]{32}', args[1]): return 64
    if args[0] == 'cancel' and len(args) == 2:
        return cancel_command(args[1])
    if args[0] != 'run' or len(args) != 4: return 64
    seconds = min(180, max(1, int(args[2])))
    script = base64.b64decode(args[3], validate=True).decode()
    cmd = ['/usr/local/lib/mimi-terminal-sandbox/bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--unshare-user',
           '--cap-drop', 'ALL', '--clearenv', '--ro-bind', '/usr', '/usr',
           '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/sbin', '/sbin',
           '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
           '--proc', '/proc', '--dev', '/dev',
           '--dir', '/etc', '--ro-bind', '/etc/ssl/certs', '/etc/ssl/certs',
           '--ro-bind', '/etc/resolv.conf', '/etc/resolv.conf',
           '--ro-bind', '/etc/hosts', '/etc/hosts',
           '--bind', str(ROOT / 'home'), '/workspace',
           '--bind', str(ROOT / 'tmp'), '/tmp',
           '--ro-bind', str(ROOT / 'inbox'), '/inbox',
           '--bind', str(ROOT / 'handoff'), '/outbox',
           '--setenv', 'HOME', '/workspace', '--setenv', 'PATH', '/usr/bin:/bin',
           '--setenv', 'LANG', 'C.UTF-8', '--setenv', 'TMPDIR', '/tmp',
           '--remount-ro', '/', '--disable-userns', '--chdir', '/workspace', '/bin/bash', '--noprofile', '--norc', '-c', script]
    # Host-side launcher has only OS login env. Child has a fixed four-key env.
    cmd = ['/usr/bin/prlimit', '--as=1073741824', '--nproc=96', '--fsize=134217728', '--cpu=120', '--'] + cmd
    return run_command(args[1], cmd, seconds)

if __name__ == '__main__': sys.exit(main())
