#!/usr/bin/env python3
"""BR04 bounded real-engine local fixture. Overall cleanup remains unverified."""
import argparse
import asyncio
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import tempfile
import time
import traceback

from benchmark import LinuxCollector, run

ROOT = Path(__file__).resolve().parents[2]
FILES = ('evals/browser_runtime/linux_consumer_driver.py', 'evals/browser_runtime/benchmark.py',
         'adapters/__init__.py', 'adapters/browser_runtime/engine.py', 'work/d03/BR01/linux_smoke.py',
         'tests/browser_runtime/test_engine.py', 'core/assisthub_core/__init__.py',
         'core/assisthub_core/contracts.py', 'core/assisthub_core/enterprise_contracts.py')
DECLARED = {'BR04': '4597691306b619c0ce050b728458ca2dab82f148',
            'BR01': '605ab4415ece3fbb95734bdb58a10828b642ad0e',
            'I-D': 'd64f38d29340a8dc5d740ef75a786bbe09da117b'}


def socket_path_budget(owned):
    # Linux sockaddr_un.sun_path is 108 bytes including its terminating NUL.
    # Reserve eight further bytes for implementation variation and ten PID digits.
    projected = Path(owned) / '9999999999' / 't' / 'com.google.Chrome.XXXXXX' / 'SingletonSocket'
    size = len(os.fsencode(str(projected)))
    return {'projected_bytes': size, 'safe_max_bytes': 99, 'fits': size <= 99}


def require_socket_budget(owned):
    budget = socket_path_budget(owned)
    if not budget['fits']:
        raise ValueError(f"Chrome singleton socket path budget exceeded: {budget['projected_bytes']} bytes; maximum {budget['safe_max_bytes']} with reserve")
    return budget


def prepare_private_root():
    supplied = os.environ.get('TMPDIR')
    if not supplied or not Path(supplied).is_absolute():
        raise ValueError('an absolute private TMPDIR is required; no fallback is used')
    base = Path(supplied).resolve(strict=True)
    info = base.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('TMPDIR must be an owner-only directory owned by the executing user')
    owned = Path(tempfile.mkdtemp(prefix='b-', dir=str(base))).resolve()
    return owned


def record_failure(exc, path):
    trace = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    data = trace.encode('utf-8', errors='replace')
    limit = 262144
    truncated = len(data) > limit
    if truncated:
        # Retain head, tail and explicit fatal lines, without a silent cut.
        fatal_lines = []
        for line in trace.splitlines():
            positions = [line.find(token) for token in ('FATAL', 'Socket path too long') if token in line]
            if positions:
                start = max(0, min(positions) - 128)
                fatal_lines.append(line[start:start + 2048])
        fatal = '\n'.join(fatal_lines)
        fatal_bytes = fatal.encode('utf-8', errors='replace')[:32768]
        fatal_text = fatal_bytes.decode('utf-8', errors='ignore')
        marker = ('\n[trace truncated; fatal lines follow]\n' + fatal_text + '\n[trace tail]\n').encode()
        head = data[:100000].decode('utf-8', errors='replace').encode('utf-8')
        tail = data[-100000:].decode('utf-8', errors='replace').encode('utf-8')
        data = head + marker + tail
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream: stream.write(data)
    return {'error': type(exc).__name__ + ': ' + str(exc).split('\n', 1)[0][:300],
            'diagnostic_path': str(path), 'diagnostic_truncated': truncated}


def identities(root=ROOT):
    return {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in FILES}


def identity_matches(expected, actual):
    return expected == actual and bool(expected)


def read_record(pid, proc=Path('/proc')):
    text = (proc / str(pid) / 'stat').read_text()
    fields = text[text.rfind(')') + 2:].split()
    return {'pid': pid, 'parent': int(fields[1]), 'group': int(fields[2]), 'session': int(fields[3]), 'start': int(fields[19])}


def read_identity(pid, proc=Path('/proc')):
    record = read_record(pid, proc)
    return {k: record[k] for k in ('pid', 'group', 'session', 'start')}


def audit_identities(known):
    entries = []
    for item in known:
        try:
            current = read_identity(item['pid'])
            state = 'RESIDUAL' if current['start'] == item['start'] else 'PID_REUSED'
        except FileNotFoundError:
            state = 'ABSENT'
        except (OSError, ValueError, IndexError):
            state = 'UNVERIFIABLE'
        entry = {'identity': item, 'state': state}
        if state == 'RESIDUAL': entry['current_identity'] = current
        entries.append(entry)
    # A finite snapshot cannot prove that no previously unseen process escaped.
    return {'status': 'INCOMPLETE', 'entries': entries,
            'reason': 'unobserved or escaped descendants cannot be excluded'}


def overall_status(samples, audit):
    if (len(samples) == 2 and [s['phase'] for s in samples] == ['cold', 'warm']
            and all(s['action_outcome'].get('status') == 'PASS'
                    and all(s[k].get('complete') for k in ('launch', 'idle', 'action'))
                    and s['teardown']['status'] == 'SIGNALS_SENT' for s in samples)
            and audit.get('status') == 'PASS'):
        return 'PASS'
    return 'INCOMPLETE'


def write_json(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value))
    os.replace(tmp, path)


def descendant_snapshot(leader, profile, proc=Path('/proc'), executable=None):
    """Best-effort ancestry snapshot, including descendants in other sessions.

    Read argv only for descendants; never infer ownership from profile path alone.
    """
    records, errors, found, browsers = {}, [], [], []
    deadline = time.monotonic() + 2.0
    try:
        entries = list(proc.iterdir())
    except OSError as exc:
        return {'identities': [], 'errors': [type(exc).__name__], 'browser_processes': [], 'coverage':'INCOMPLETE'}
    for entry in entries:
        if time.monotonic() >= deadline or len(records) >= 32768:
            errors.append('SnapshotLimitExceeded')
            break
        if not entry.name.isdigit(): continue
        try:
            record = read_record(int(entry.name), proc)
            records[record['pid']] = record
        except (OSError, ValueError, IndexError) as exc:
            errors.append(type(exc).__name__)
    selected = {leader} if leader in records else set()
    if not selected: errors.append('LeaderNotVisible')
    while True:
        if time.monotonic() >= deadline:
            errors.append('SnapshotLimitExceeded')
            break
        added = {pid for pid, rec in records.items() if pid not in selected
                 and rec['parent'] in selected and records[rec['parent']]['start'] <= rec['start']}
        if not added: break
        selected.update(added)
    for pid in sorted(selected):
        if time.monotonic() >= deadline:
            errors.append('SnapshotLimitExceeded')
            break
        rec = records[pid]
        ident = {k: rec[k] for k in ('pid', 'group', 'session', 'start')}
        try:
            ancestor = pid
            while True:
                current = records[ancestor]
                if read_record(ancestor, proc) != current:
                    raise ValueError('ancestry changed')
                if ancestor == leader: break
                ancestor = current['parent']
            args = (proc / str(pid) / 'cmdline').read_bytes().split(b'\0')
            if read_record(pid, proc) != rec:
                errors.append('IdentityChanged')
                continue
            found.append(ident)
            for arg in args:
                if arg.startswith(b'--user-data-dir='):
                    value = os.fsdecode(arg.split(b'=', 1)[1])
                    path = Path(value)
                    within = path.is_absolute() and path.resolve().is_relative_to(profile.resolve())
                    matches = None
                    if executable is not None:
                        try:
                            matches = (proc / str(pid) / 'exe').resolve(strict=True) == Path(executable).resolve(strict=True)
                        except OSError as exc:
                            errors.append(type(exc).__name__)
                    browsers.append({'identity': ident, 'user_data_dir': value, 'within_owned_root': within,
                                     'executable_matches': matches,
                                     'role': 'subprocess' if any(a.startswith(b'--type=') for a in args) else 'browser_main_candidate'})
        except (OSError, ValueError, IndexError) as exc:
            # Keep the observed identity for subsequent independent audit.
            found.append(ident)
            errors.append(type(exc).__name__)
    observed = any(b['role'] == 'browser_main_candidate' and b['within_owned_root']
                   and b['executable_matches'] is True for b in browsers)
    return {'identities': found, 'errors': errors, 'browser_processes': browsers,
            'browser_profile_evidence': 'OBSERVED' if observed else 'INCOMPLETE',
            'coverage': 'INCOMPLETE', 'reason': 'ancestry snapshot can miss reparented or short-lived processes'}


async def perform(executable, owned, result_file):
    # Reuse BR01's C-B test fixture and its contract validators directly.
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / 'core'))
    spec = importlib.util.spec_from_file_location('br01_test_engine', ROOT / 'tests/browser_runtime/test_engine.py')
    fixture_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture_module)
    from adapters.browser_runtime.engine import BrowserEngine, BoundBrowserSession
    result = {'status': 'FAIL', 'steps': {}, 'browser_readiness_seconds': None}
    engine = None
    start = time.monotonic()
    try:
        fixture = owned / 'fixture.html'
        fixture.write_text('''<!doctype html><h1 id="label">BR01 synthetic local fixture</h1><input id="target" style="position:absolute;left:40px;top:100px;width:240px;height:40px" onclick="this.dataset.clicked='yes'" onkeydown="this.dataset.key=event.key">''')
        engine = await BrowserEngine.launch(executable, args=['--disable-background-networking', '--proxy-server=http://127.0.0.1:9', '--host-resolver-rules=MAP * ~NOTFOUND'])
        fixture_case = fixture_module.BindingTest('test_c_b_transitions_and_stale_fence')
        await fixture_case.asyncSetUp()
        token, session = fixture_case.actor, fixture_case.session
        bound = BoundBrowserSession(engine, fixture_case.authority, session,
                                    fixture_case.cb.validate_cb_operational_request,
                                    fixture_case.cb.validate_cb_result)
        result['steps']['launch'] = 'PASS'
        verdict, _ = await bound.navigate(token, session, fixture.as_uri())
        if verdict['outcome'] != 'success': raise RuntimeError('navigation denied')
        if await engine._page.locator('#label').inner_text() != 'BR01 synthetic local fixture':
            raise AssertionError('fixture mismatch')
        result['browser_readiness_seconds'] = time.monotonic() - start
        result['steps']['navigate_readiness'] = 'PASS'
        result['process_snapshot'] = descendant_snapshot(os.getpid(), owned, executable=executable)
        write_json(result_file.with_suffix('.snapshot.json'), result['process_snapshot'])
        verdict, png = await bound.screenshot(token, session)
        if verdict['outcome'] != 'success': raise RuntimeError('screenshot denied')
        if not png.startswith(b'\x89PNG\r\n\x1a\n'): raise AssertionError('PNG signature')
        (owned / 'screenshot.png').write_bytes(png)
        result['steps']['screenshot'] = 'PASS'
        verdict, _ = await bound.click(token, session, 100, 120)
        if verdict['outcome'] != 'success': raise RuntimeError('click denied')
        if await engine._page.locator('#target').get_attribute('data-clicked') != 'yes': raise AssertionError('click')
        result['steps']['coordinate_input'] = 'PASS'
        verdict, _ = await bound.key(token, session, 'A')
        if verdict['outcome'] != 'success': raise RuntimeError('key denied')
        state = await engine._page.locator('#target').evaluate('(el) => ({value: el.value, key: el.dataset.key})')
        if state != {'value': 'A', 'key': 'A'}: raise AssertionError('keyboard')
        result['steps']['keyboard_input'] = 'PASS'
        verdict = await bound.close(token, session)
        if verdict['outcome'] != 'success': raise RuntimeError('close denied')
        engine = None
        result['steps']['close'] = 'PASS'
        result['status'] = 'PASS'
    except Exception as exc:
        result.update(record_failure(exc, owned / 'failure.log'))
    finally:
        if engine:
            try: await engine.close()
            except Exception as exc: result['cleanup_error'] = type(exc).__name__
        write_json(result_file, result)


def child(executable):
    owned = Path(os.environ['BROWSER_PROFILE']).resolve()
    pid = os.getpid()
    # Use one private subtree per phase; retain it for independent audit.
    phase = owned / str(pid)
    phase.mkdir(mode=0o700)
    for key, name in (('TMPDIR','t'), ('XDG_CONFIG_HOME','c'), ('XDG_CACHE_HOME','k'), ('XDG_DATA_HOME','d'), ('XDG_RUNTIME_DIR','r')):
        path = phase / name
        path.mkdir(mode=0o700)
        os.environ[key] = str(path)
    tempfile.tempdir = str(phase / 't')
    ready = owned / (str(pid) + '.ready')
    ready.write_text('ready')
    trigger = owned / (str(pid) + '.go')
    deadline = time.monotonic() + 20
    while not trigger.exists() and time.monotonic() < deadline: time.sleep(.02)
    if trigger.exists(): asyncio.run(perform(executable, phase, owned / (str(pid) + '.json')))
    while True: time.sleep(1)  # benchmark owns teardown; never reap the leader here


def action(proc, profile):
    prefix = profile / str(proc.pid)
    try:
        leader = read_identity(proc.pid)
    except (OSError, ValueError, IndexError):
        leader = None
    deadline = time.monotonic() + 45
    while not prefix.with_suffix('.ready').exists() and time.monotonic() < deadline: time.sleep(.02)
    if not prefix.with_suffix('.ready').exists(): return {'status':'INCOMPLETE', 'error':'child readiness timeout', 'leader_identity':leader}
    prefix.with_suffix('.go').write_text('go')
    while not prefix.with_suffix('.json').exists() and time.monotonic() < deadline: time.sleep(.05)
    if not prefix.with_suffix('.json').exists():
        result = {'status':'INCOMPLETE', 'error':'action timeout', 'leader_identity':leader}
        snapshot = prefix.with_suffix('.snapshot.json')
        if snapshot.exists(): result['process_snapshot'] = json.loads(snapshot.read_text())
        return result
    result = json.loads(prefix.with_suffix('.json').read_text())
    result['leader_identity'] = leader
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--executable', required=True)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--child', action='store_true')
    args = parser.parse_args()
    if args.child: child(args.executable); return 0
    report = {'status':'NOT_RUN', 'declared_candidates':DECLARED, 'isolation':'UNKNOWN',
              'environment':{'python':sys.version, 'os':platform.system(), 'kernel':platform.release(),
                             'browser_version':'UNKNOWN', 'playwright_version':'UNKNOWN'},
              'scope':'synthetic local HTML; BR01 fixture authority; not production C-B',
              'planned_phases':['cold','warm'], 'observed_executed_phases':[], 'warmup':0, 'idle_seconds':0,
              'resource_sampling_coverage':'benchmark process group snapshots only; not complete browser RSS/CPU; post-action sample follows browser close',
              'profile_semantics':'fresh Playwright browser profile each phase; warm label does not imply profile reuse'}
    try:
        actual = identities()
        expected = json.loads(Path(args.manifest).read_text())['sha256']
        report['source_sha256'] = actual
        if not identity_matches(expected, actual): raise ValueError('source manifest mismatch')
        if not sys.platform.startswith('linux'): raise RuntimeError('Linux required')
        owned = prepare_private_root()
        report['owned_profile_root'] = str(owned)
        report['singleton_socket_preflight'] = socket_path_budget(owned)
        require_socket_budget(owned)
        report['environment']['playwright_version'] = importlib.metadata.version('playwright')
        p = Path(args.executable)
        if not p.is_absolute() or not p.is_file() or not os.access(p, os.X_OK): raise ValueError('browser executable unavailable')
        version = subprocess.run([str(p), '--version'], capture_output=True, text=True, timeout=5, check=True)
        report['environment']['browser_version'] = version.stdout.strip()
    except Exception as exc:
        report['reason'] = type(exc).__name__ + ': ' + str(exc)[:200]
        print(json.dumps(report)); return 2
    try:
        samples = run([sys.executable, '-B', str(Path(__file__).resolve()), '--executable', str(p), '--manifest', str(Path(args.manifest).resolve()), '--child'], LinuxCollector(), action, idle_seconds=0, profile=owned)
        for sample in samples:
            sample['browser_resource_sampling'] = 'NOT_MEASURED: group-only samples do not cover escaped browser; action sample is after close'
        report['samples'] = samples
        report['observed_executed_phases'] = [s['phase'] for s in samples]
        known = []
        for s in samples:
            leader = s['action_outcome'].get('leader_identity')
            if leader: known.append(leader)
            known.extend(s['action_outcome'].get('process_snapshot', {}).get('identities', []))
        report['independent_cleanup_audit'] = audit_identities(known)
        report['status'] = overall_status(samples, report['independent_cleanup_audit'])
    except Exception as exc:
        report['status'] = 'INCOMPLETE'
        report['error'] = type(exc).__name__ + ': ' + str(exc)[:200]
    print(json.dumps(report))
    return 0 if report['status'] == 'PASS' else 1

if __name__ == '__main__': sys.exit(main())
