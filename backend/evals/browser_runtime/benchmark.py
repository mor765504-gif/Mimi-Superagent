"""Local benchmark harness. No network, model, or browser automation is implied."""
from __future__ import annotations
import argparse
import json
import math
import os
from pathlib import Path
import platform
import resource
import signal
import subprocess
import sys
import tempfile
import time


class LinuxCollector:
    """Sample every process in the launched process group from Linux procfs.

    RSS is the sum of resident pages (shared pages may be counted repeatedly).
    CPU is cumulative user+system process time in seconds.
    """
    def __init__(self, proc=Path('/proc')):
        self.proc = proc
        self.page = os.sysconf('SC_PAGE_SIZE')
        self.hz = os.sysconf('SC_CLK_TCK')

    def sample(self, pgid):
        rss = ticks = count = 0
        errors = []
        leader_visible = False
        try:
            entries = list(self.proc.iterdir())
        except OSError as exc:
            entries = []
            errors.append({'entry': str(self.proc), 'error': type(exc).__name__, 'errno': exc.errno})
        for entry in entries:
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / 'stat').read_text()
                fields = stat[stat.rfind(')') + 2:].split()
                if int(fields[2]) != pgid:
                    continue
                if int(entry.name) == pgid and int(stat[:stat.find(' ')]) == pgid:
                    leader_visible = True
                ticks += int(fields[11]) + int(fields[12])
                rss += int(fields[21]) * self.page
                count += 1
            except (OSError, ValueError, IndexError) as exc:
                # Even an entry that disappeared may have belonged to this group.
                errors.append({'entry': entry.name, 'error': type(exc).__name__,
                               'errno': getattr(exc, 'errno', None)})
        if not leader_visible:
            errors.append({'entry': str(pgid), 'error': 'LeaderNotVisible', 'errno': None})
        complete = not errors
        return {'complete': complete, 'errors': errors,
                'rss_bytes': rss if complete else None,
                'cpu_seconds': ticks / self.hz if complete else None,
                'processes': count if complete else None}


def teardown_group(proc, grace_seconds=3, clock=time.monotonic, sleeper=time.sleep):
    """Terminate only the session/group created for this Popen, with bounded waits.

    Keep the leader unreaped until after the final group signal so its PID cannot
    be recycled into a different group while teardown is in progress.
    """
    result = {'status': 'INCOMPLETE', 'errors': [], 'sigkill_sent': False}
    if proc.returncode is not None:
        result['errors'].append('leader already reaped; group identity no longer pinned')
        return result
    def exists():
        try:
            os.killpg(proc.pid, 0)
            return True
        except ProcessLookupError:
            return False
    try:
        if exists():
            os.killpg(proc.pid, signal.SIGTERM)
            deadline = clock() + grace_seconds
            while clock() < deadline and exists():
                sleeper(min(0.05, max(0, deadline - clock())))
            if exists():
                os.killpg(proc.pid, signal.SIGKILL)
                result['sigkill_sent'] = True
        proc.wait(timeout=3)
        # killpg success is not proof that all descendants have disappeared.
        result['status'] = 'SIGNALS_SENT'
    except ProcessLookupError:
        try:
            proc.wait(timeout=3)
            result['status'] = 'SIGNALS_SENT'
        except subprocess.TimeoutExpired:
            result['errors'].append('leader wait timed out')
    except (OSError, subprocess.TimeoutExpired) as exc:
        result['errors'].append(type(exc).__name__)
    return result


def disk_bytes(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                p = Path(root) / name
                if not p.is_symlink():
                    total += p.stat().st_size
            except FileNotFoundError:
                pass
    return total


def run(command, collector, action, idle_seconds=1.0, clock=time.monotonic,
        sleeper=time.sleep, profile=None):
    """Run fixed argv twice with the same disposable profile; action is injected.

    Action receives (process, profile) and returns a JSON-serializable outcome.
    Sampling is at phase boundaries, not a continuous peak measurement.
    """
    results = []
    with tempfile.TemporaryDirectory() if profile is None else _existing(profile) as directory:
        for phase in ('cold', 'warm'):
            started = clock()
            proc = subprocess.Popen(command, start_new_session=True,
                                    env={**os.environ, 'BROWSER_PROFILE': str(directory)},
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            try:
                launch = clock() - started
                before = collector.sample(proc.pid)
                sleeper(idle_seconds)
                idle = collector.sample(proc.pid)
                action_start = clock()
                try:
                    outcome = action(proc, Path(directory))
                except Exception as exc:
                    outcome = {'status': 'FAIL', 'error': type(exc).__name__}
                elapsed = clock() - action_start
                after = collector.sample(proc.pid)
                results.append({'phase': phase, 'process_group_id': proc.pid, 'launch_seconds': launch,
                                'idle_seconds': idle_seconds, 'launch': before,
                                'idle': idle, 'action': after, 'action_latency_seconds': elapsed,
                                'action_outcome': outcome, 'profile_bytes': disk_bytes(directory)})
            finally:
                teardown = teardown_group(proc)
            results[-1]['teardown'] = teardown
            results[-1]['process_exit_code_after_teardown'] = proc.returncode
            if teardown['status'] != 'SIGNALS_SENT':
                break
    return results


class _existing:
    def __init__(self, path): self.path = path
    def __enter__(self): return self.path
    def __exit__(self, *args): pass


def main():
    parser = argparse.ArgumentParser(description='Measure a fixed local Linux browser command; no action driver is supplied.')
    parser.add_argument('--idle-seconds', type=float, default=1)
    parser.add_argument('--workload', default='UNKNOWN', help='controller-declared workload identifier')
    parser.add_argument('--browser-version', default='UNKNOWN', help='controller-declared browser version')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ['--']: command = command[1:]
    if not sys.platform.startswith('linux') or not command:
        print(json.dumps({'status': 'NOT_RUN', 'reason': 'Linux and a fixed browser command are required'}))
        return 0
    if not math.isfinite(args.idle_seconds) or args.idle_seconds < 0: parser.error('idle must be finite and nonnegative')
    samples = run(command, LinuxCollector(),
                  lambda p, d: {'status': 'NOT_RUN', 'reason': 'no action driver supplied'},
                  args.idle_seconds)
    print(json.dumps({'status': 'INCOMPLETE', 'command': command,
                      'environment': {'system': platform.system(), 'release': platform.release(),
                                      'machine': platform.machine(), 'processor': platform.processor() or 'UNKNOWN',
                                      'logical_cpus': os.cpu_count(), 'python': platform.python_version(),
                                      'rlimit_nofile': resource.getrlimit(resource.RLIMIT_NOFILE),
                                      'rlimit_as': resource.getrlimit(resource.RLIMIT_AS)},
                      'workload': {'id': args.workload, 'browser_version': args.browser_version,
                                   'idle_seconds': args.idle_seconds, 'planned_phases': ['cold', 'warm'],
                                   'observed_executed_phases': [sample['phase'] for sample in samples],
                                   'repetitions': 1, 'concurrency': 1, 'action_driver': 'NOT_RUN'},
                      'samples': samples,
                      'omissions': ['no isolation verification', 'no readiness detection', 'no continuous peak sampling', 'no action driver']}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
