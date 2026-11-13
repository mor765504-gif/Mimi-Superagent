#!/usr/bin/env python3
"""Mandatory portable MCP checks for the existing paired-source check entry."""
import argparse
import json
import math
import os
import re
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
AUTHORITY_TESTS = (
    'core.tests.test_invocation_authority',
    'core.tests.test_finance_operation_authority',
    'core.tests.test_authority_closure.ClosureTests.test_four_school_tools_real_mcp_and_socket_current_account',
    'core.tests.test_authority_closure.ClosureTests.test_queued_direct_writer_revoke_zero_mutation',
    'core.tests.test_authority_closure.ClosureTests.test_queued_memory_revoke_preserves_existing_fence_and_zero_effect',
    'core.tests.test_authority_closure.ClosureTests.test_lease_maintenance_never_resurrects_revoke_or_subject_switch',
    'core.tests.test_authority_closure.ClosureTests.test_partial_brief_before_forbidden_sql_and_unguarded_write',
)


def stages(root, python, node):
    fixture = root / 'frontend/tests/features/mcp_lifecycle'
    tests = sorted(fixture.glob('*.test.mjs'))
    if not tests:
        raise ValueError('No mandatory lifecycle Node tests found')
    return [
        ('node', [node, '--test', '--test-timeout=10000', *map(str, tests)], 60),
        ('projection', [python, '-B', '-m', 'unittest', 'discover', '-s', str(fixture), '-p', 'test_projection_join.py', '-v'], 20),
        ('support', [python, '-B', '-m', 'unittest', 'discover', '-s', str(fixture), '-p', 'test_fixture_support.py', '-v'], 20),
        ('groups', [python, '-B', str(fixture / 'conversation_server_checks.py')], 30),
        ('authority', [python, '-B', '-m', 'unittest', '-v', *AUTHORITY_TESTS], 180),
        ('join', [python, '-B', str(fixture / 'join_fixture.py')], 180),
        ('conversation', [python, '-B', str(fixture / 'conversation_fixture.py')], 150),
        ('meetings', [python, '-B', str(root / 'frontend/tests/features/meeting_authority/check_join.py')], 175),
    ]


def tail(path):
    with path.open('rb') as stream:
        stream.seek(0, 2)
        stream.seek(max(0, stream.tell() - 4096))
        return stream.read().decode('utf-8', errors='replace').splitlines()[-20:]


def failure_context(path):
    # Do not forward fixture content, URLs, credentials, or arbitrary exception text.
    # The full log remains local; CI receives only known failure classes and test locations.
    markers = (('missing target', 'JavaScript: missing target'),
               ('target obscured', 'JavaScript: target obscured'),
               ('timeout ', 'timeout waiting for test condition'),
               ('AssertionError', 'assertion failure'),
               ('TypeError:', 'JavaScript or Python TypeError'),
               ('SyntaxError:', 'syntax error'),
               ('ReferenceError:', 'JavaScript ReferenceError'),
               ('BrokenPipeError', 'BrokenPipeError during cleanup or transport'),
               ('CalledProcessError', 'child process failed'),
               ('ModuleNotFoundError', 'Python module not found'),
               ('Traceback (most recent call last)', 'Python traceback'),
               ('Error:', 'error; inspect private local log'))
    first = None
    location = None
    recent = []
    with path.open('r', encoding='utf-8', errors='replace') as stream:
        for line in stream:
            found = next((safe for needle, safe in markers if needle in line), None)
            match = re.search(r'\b(join-browser\.mjs):(\d+):(\d+)', line)
            if match:
                location = f'test location: {match.group(1)}:{match.group(2)}:{match.group(3)}'
                if not found: found = location
            if found:
                if first is None and not found.startswith('test location:') and found not in ('Python traceback', 'BrokenPipeError during cleanup or transport', 'child process failed'):
                    first = found
                recent.append(found)
                recent = recent[-8:]
    return first or location, recent



def hit_diagnostic(path):
    """Forward only bounded, validated structural hit facts, never arbitrary DOM data."""
    tags = set('HTML BODY DIV SECTION DIALOG BUTTON INPUT TEXTAREA SPAN P FORM LABEL HEADER FOOTER NAV MAIN ASIDE ARTICLE A IMG UL LI H1 H2 H3 OTHER'.split())
    ids = set('app overview-enter overview-entry overview-close mimi-overview pbtn workspace-recovery input thread'.split())
    classes = set('app enterprise-nav overview-entry mimi-overview workspace-recovery toast on meeting-transcripts meeting-actions enterprise-panel enterprise-surface modal backdrop'.split())
    def number(value):
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1000000:
            raise ValueError('invalid number')
        return round(value, 2)
    def shape(value, keys):
        if not isinstance(value, dict) or set(value) != set(keys): raise ValueError('invalid shape')
        return {key: number(value[key]) for key in keys}
    def node(value):
        if value is None: return None
        if not isinstance(value, dict) or set(value) != {'tag','id','classes','path','rect'}: raise ValueError('invalid node')
        if value['tag'] not in tags or (value['id'] is not None and value['id'] not in ids): raise ValueError('invalid node label')
        cs=value['classes']
        if not isinstance(cs,list) or len(cs)>6 or any(type(c) is not str or c not in classes for c in cs): raise ValueError('invalid classes')
        parts=value['path'].split('/') if isinstance(value['path'],str) else []
        if not 1<=len(parts)<=8: raise ValueError('invalid path')
        for part in parts:
            match=re.fullmatch(r'([A-Z0-9]+):(\d{1,5})',part)
            if not match or match.group(1) not in tags or int(match.group(2))<1: raise ValueError('invalid path')
        return {'tag':value['tag'],'id':value['id'],'classes':cs,'path':'/'.join(parts),'rect':shape(value['rect'],('x','y','width','height'))}
    with path.open('r',encoding='utf-8',errors='replace') as stream:
        for line in stream:
            prefix='MCP_HIT_DIAGNOSTIC '
            if not line.startswith(prefix) or len(line)>2048: continue
            try:
                data=json.loads(line[len(prefix):])
                if not isinstance(data,dict) or set(data)!={'step','target','hit','point','viewport','dialogs'}: continue
                if type(data['step']) is not int or not 1<=data['step']<=1000: continue
                dialogs=shape(data['dialogs'],('total','open'))
                if any(type(data['dialogs'][k]) is not int or not 0<=data['dialogs'][k]<=1000 for k in dialogs) or dialogs['open']>dialogs['total']: continue
                safe={'step':data['step'],'target':node(data['target']),'hit':node(data['hit']),'point':shape(data['point'],('x','y')),'viewport':shape(data['viewport'],('width','height')),'dialogs':dialogs}
                if safe['target'] is None: continue
                return json.dumps(safe,ensure_ascii=True,separators=(',',':'))
            except (ValueError,TypeError,KeyError):
                continue
    return None


def join_diagnostic(path):
    """Accept only fixed join phases and codes; never forward exception contents."""
    phases = set('bootstrap home chat watch finance receipts chat_away export_away scope_switch revoke subject_switch narrow result'.split())
    codes = {f'ASSERT_{n:02d}' for n in range(1, 32)} | set('TARGET_MISSING TARGET_OBSCURED WAIT_TIMEOUT CDP_ERROR RUNTIME_ERROR TYPE_ERROR SYNTAX_ERROR REFERENCE_ERROR OTHER_ERROR UNCAUGHT_ERROR'.split())
    python_codes = {'CalledProcessError': 'PROCESS_EXIT', 'TimeoutExpired': 'PYTHON_TIMEOUT',
                    'ModuleNotFoundError': 'PYTHON_MODULE_MISSING', 'FileNotFoundError': 'PYTHON_FILE_MISSING',
                    'PermissionError': 'PYTHON_PERMISSION', 'AssertionError': 'PYTHON_ASSERTION'}
    fallback = None
    with path.open('r', encoding='utf-8', errors='replace') as stream:
        for line in stream:
            match = re.match(r'^(?:subprocess\.)?(CalledProcessError|TimeoutExpired|ModuleNotFoundError|FileNotFoundError|PermissionError|AssertionError)(?::|\s*$)', line)
            if match:
                fallback = {'phase': 'fixture', 'code': python_codes[match.group(1)], 'step': 0}
            prefix = 'MCP_JOIN_DIAGNOSTIC '
            if not line.startswith(prefix) or len(line) > 512:
                continue
            try:
                data = json.loads(line[len(prefix):])
                if not isinstance(data, dict) or set(data) != {'phase', 'code', 'step'}:
                    continue
                if type(data['phase']) is not str or data['phase'] not in phases or type(data['code']) is not str or data['code'] not in codes:
                    continue
                if type(data['step']) is not int or not 0 <= data['step'] <= 1000:
                    continue
                return json.dumps({k: data[k] for k in ('phase', 'code', 'step')}, separators=(',', ':'))
            except (ValueError, TypeError):
                continue
    return json.dumps(fallback, separators=(',', ':')) if fallback else None


def chrome_diagnostic(path):
    """Forward a bounded schema, never Chrome stderr or arbitrary fixture text."""
    keys = {'code', 'phase', 'pid', 'returncode', 'port_state', 'elapsed_ms', 'timeout_ms', 'stderr'}
    markers = {'sandbox', 'profile_lock', 'devtools_listening', 'crash', 'shared_memory', 'dbus'}
    def integer(value, low, high):
        return type(value) is int and low <= value <= high
    try:
        if path.is_symlink() or path.parent.is_symlink():
            return None
        with path.open('rb') as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 65536))
            lines = stream.read(65536).splitlines()
    except OSError:
        return None
    for line in lines:
        prefix = b'MCP_CHROME_DIAGNOSTIC '
        if not line.startswith(prefix) or len(line) > 2048:
            continue
        try:
            data = json.loads(line[len(prefix):])
            if type(data) is not dict or set(data) != keys:
                continue
            if data['code'] not in ('CHROME_STARTUP_TIMEOUT', 'CHROME_EXITED', 'CHROME_PORT_INVALID') or data['phase'] != 'wait_devtools':
                continue
            if data['port_state'] not in ('missing', 'empty', 'invalid', 'read_error'):
                continue
            if not (data['pid'] is None or integer(data['pid'], 1, 2**31-1)):
                continue
            if not (data['returncode'] is None or integer(data['returncode'], -255, 2**32-1)):
                continue
            if any(not integer(data[k], 0, 86400000) for k in ('elapsed_ms', 'timeout_ms')):
                continue
            err = data['stderr']
            if type(err) is not dict or set(err) != {'state', 'size_bytes', 'sampled_bytes', 'markers'}:
                continue
            if err['state'] not in ('unavailable', 'sampled'):
                continue
            if not integer(err['size_bytes'], 0, 2**63-1) or not integer(err['sampled_bytes'], 0, min(8192, err['size_bytes'])):
                continue
            if type(err['markers']) is not list or len(err['markers']) > len(markers) or any(type(m) is not str or m not in markers for m in err['markers']):
                continue
            return json.dumps(data, separators=(',', ':'))
        except (ValueError, TypeError, KeyError):
            continue
    return None


def chrome_phases(path):
    """Only fixed Linux launch-phase facts may reach hosted CI output."""
    def num(n, high=2**63-1):
        return type(n) is int and 0 <= n <= high
    def process(p, child=False):
        keys={'state','role','wait','cpu_ticks','threads','start_ticks','rss_pages','flags','profile_matches'}
        if type(p) is not dict or set(p) != keys | ({'pid'} if child else set()): return False
        return (p['state'] in ('R','S','D','Z','T','t','I','X','P','other')
                and p['role'] in ('browser','shell','zygote','gpu','renderer','utility','other')
                and p['wait'] in ('futex','poll','child','other')
                and all(num(p[k]) for k in ('cpu_ticks','threads','start_ticks','rss_pages'))
                and type(p['profile_matches']) is bool and num(p['flags'],31) and (not child or num(p['pid'],2**31-1)))
    try:
        if path.is_symlink() or path.parent.is_symlink(): return None
        with path.open('rb') as stream:
            stream.seek(0,2); stream.seek(max(0,stream.tell()-65536))
            lines=stream.read(65536).splitlines()
    except OSError:
        return None
    for line in lines:
        prefix=b'MCP_CHROME_PHASES '
        if not line.startswith(prefix) or len(line)>16384: continue
        try:
            d=json.loads(line[len(prefix):])
            if type(d) is not dict or set(d)!={'pid','outcome','samples','child_scope'}: continue
            if not num(d['pid'],2**31-1) or d['outcome'] not in ('ready','invalid','exited','timeout') or d['child_scope']!='main_thread_direct': continue
            if type(d['samples']) is not list or not 1<=len(d['samples'])<=4: continue
            valid=True
            for row in d['samples']:
                if type(row) is not dict or set(row)!={'elapsed_ms','observation','profile_bits','main','children','children_truncated'}:
                    valid=False; break
                if not num(row['elapsed_ms'],86400000) or not num(row['profile_bits'],31) or row['observation'] not in ('observed','unavailable','identity_changed'):
                    valid=False; break
                if row['main'] is not None and not process(row['main']): valid=False; break
                if type(row['children_truncated']) is not bool or type(row['children']) is not list or len(row['children'])>8 or any(not process(c,True) for c in row['children']):
                    valid=False; break
            if valid: return json.dumps(d,separators=(',',':'))
        except (ValueError,TypeError,KeyError):
            continue
    return None


def python_tracebacks(path):
    """Report fixed exception names and known stack locations, never log values."""
    files = (
        'frontend/tests/features/mcp_lifecycle/join_fixture.py',
        'frontend/tests/features/mcp_lifecycle/join_core_child.py',
        'frontend/tests/features/mcp_lifecycle/fixture_support.py',
        'frontend/tests/integration/fixtures/d03_native_watch_process_fixture.py',
        'frontend/tests/integration/ui26/isolated_host.py',
        'frontend/server/app.py',
        'backend/core/assisthub_core/server.py',
        'backend/core/assisthub_core/core_protocol.py',
        'backend/core/assisthub_core/store.py',
        'backend/deploy/mimi_cli/enterprise_service.py',
        'backend/deploy/mimi_cli/enterprise_native_context.py',
        'backend/deploy/hermes/patch_hermes_approval.py',
        'backend/adapters/notify/ui26_notifications.py',
        'socket.py', 'socketserver.py', 'subprocess.py', 'threading.py',
    )
    files += tuple(name.removeprefix('backend/') for name in files if name.startswith('backend/'))
    types = set(('AssertionError AttributeError BrokenPipeError CalledProcessError '
                 'ConnectionRefusedError ConnectionResetError EOFError FileNotFoundError '
                 'ImportError IndexError KeyError ModuleNotFoundError OSError PermissionError '
                 'RuntimeError TimeoutError TimeoutExpired TypeError ValueError').split())
    browser_codes = {
        'Chrome returned an invalid DevTools port': 'CHROME_PORT_INVALID',
        'Chrome exited before DevTools became ready; inspect local chrome.log': 'CHROME_EXITED',
        'Chrome DevTools startup timed out; inspect local chrome.log': 'CHROME_STARTUP_TIMEOUT',
    }
    try:
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            return None
        with path.open('rb') as stream:
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - 65536))
            lines = stream.read(65536).decode('utf-8', errors='replace').splitlines()
    except OSError:
        return None
    exceptions, frames, active, truncated = [], [], False, size > 65536
    for line in lines:
        if line == 'Traceback (most recent call last):':
            frames, active = [], True
            continue
        if not active:
            continue
        frame = re.fullmatch(r'  File "([^"\r\n]+)", line ([1-9][0-9]{0,5}), in [^\r\n]+', line)
        if frame:
            filename = next((name for name in files if frame[1] == name or frame[1].endswith('/' + name)), None)
            if filename:
                frames.append({'file': filename, 'line': int(frame[2])})
                truncated = truncated or len(frames) > 8
                frames = frames[-8:]
            continue
        error = re.fullmatch(r'(?:(?:builtins|subprocess)\.)?([A-Za-z]+)(?::(.*))?', line)
        if error and error[1] in types:
            record = {'type': error[1], 'frames': frames}
            value = (error[2] or '').strip()
            errno = re.match(r'^\[Errno ([0-9]{1,3})\](?:\s|$)', value)
            if errno and int(errno[1]) <= 255:
                record['errno'] = int(errno[1])
            if error[1] == 'RuntimeError' and value in browser_codes:
                record['code'] = browser_codes[value]
            exceptions.append(record)
            truncated = truncated or len(exceptions) > 4
            exceptions = exceptions[:1] + exceptions[-3:] if len(exceptions) > 4 else exceptions
            active = False
    return {'truncated': truncated, 'exceptions': exceptions} if exceptions else None


def run_stage(name, command, timeout, *, root, env, output):
    log = output / (name + '.log')
    code = 1
    with log.open('xb') as stream:
        os.chmod(log, 0o600)
        try:
            process = subprocess.Popen(command, cwd=root, env=env, stdout=stream,
                                       stderr=subprocess.STDOUT, start_new_session=True)
        except OSError:
            process = None
            code = 127
        try:
            if process is not None:
                code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            # Kill remaining owned children even if their parent already exited.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            code = 124
    phases = chrome_phases(log)
    if phases: print('  Chrome phases: ' + phases, flush=True)
    if code:
        print(f'FAIL MCP {name} (exit {code}); local log: {log}', flush=True)
        first, recent = failure_context(log)
        print('  first meaningful: ' + (first or 'unclassified failure; inspect private local log'), flush=True)
        chrome = chrome_diagnostic(log)
        if chrome: print('  Chrome startup: ' + chrome, flush=True)
        hit = hit_diagnostic(log)
        if hit: print('  hit diagnostic: ' + hit, flush=True)
        if name == 'join':
            join = join_diagnostic(log)
            if join: print('  join diagnostic: ' + join, flush=True)
            for source, path in (('fixture', log), ('core', output / 'join' / 'core.log')):
                trace = python_tracebacks(path)
                if trace:
                    print(f'  join Python traceback ({source}): ' +
                          json.dumps(trace, separators=(',', ':')), flush=True)
        print('  last context: ' + ('; '.join(recent) or 'no recognized diagnostic markers'), flush=True)
    else:
        print(f'PASS MCP {name}', flush=True)
    return code if code >= 0 else 1


def check(root, output):
    import runpy
    backend = runpy.run_path(str(Path(__file__).with_name('superagent.py')))['backend_root'](root)
    fixture = root / 'frontend/tests/features/mcp_lifecycle'
    sys.path.insert(0, str(fixture))
    from fixture_support import chrome_binary
    import shutil
    node = shutil.which('node')
    if not node:
        raise ValueError('Node.js 24+ is required')
    chrome = chrome_binary()  # Required; never skip browser checks.
    env = dict(os.environ)
    env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=os.pathsep.join(map(str, (
        root / 'frontend', backend, backend / 'core'))),
        D03_BACKEND_ROOT=str(backend), MCP_BACKEND_ROOT=str(backend),
        MCP_UI_ROOT=str(root / 'frontend'), MCP_PHASE='candidate', CHROME_BIN=chrome,
        UI26_PYTHON=sys.executable)
    env['PATH'] = str(Path(sys.executable).parent) + os.pathsep + env.get('PATH', '')
    results = []
    failure = 0
    try:
        for name, command, timeout in stages(root, sys.executable, node):
            stage_env = dict(env, MCP_OUT=str(output / name))
            code = run_stage(name, command, timeout, root=root, env=stage_env, output=output)
            results.append({'stage': name, 'exit_code': code})
            if name in ('join', 'conversation', 'meetings'):
                (output / (name + '-exit.json')).write_text(json.dumps({'exit_code': code}))
            if code:
                failure = failure or code
    finally:
        # Export only the existing bounded synthetic collector's allowlist.
        code = run_stage('collect', [sys.executable, '-B', str(fixture / 'collect_ci_artifacts.py'),
                         str(output), str(output / 'artifacts')], 20,
                         root=root, env=env, output=output)
        results.append({'stage': 'collect', 'exit_code': code})
        failure = failure or code
        (output / 'checks.json').write_text(json.dumps({'status': 'FAIL' if failure else 'PASS',
                                                       'checks': results}, indent=2) + '\n')
    return failure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='New evidence directory; defaults to owned .local temporary directory')
    args = parser.parse_args()
    output = None
    try:
        if args.output:
            output = args.output.expanduser().absolute()
            output.mkdir(mode=0o700, parents=True, exist_ok=False)
        else:
            local = ROOT / '.local'
            if local.is_symlink():
                raise ValueError('Refusing a symlink .local evidence parent')
            local.mkdir(exist_ok=True)
            output = Path(tempfile.mkdtemp(prefix='mcp-check-', dir=local))
        print(f'MCP evidence: {output}', flush=True)
        result = check(ROOT, output)
        print(f'{"FAIL" if result else "PASS"} MCP mandatory gate; bounded summary: {output / "artifacts"}', flush=True)
        return result
    except (OSError, ValueError, RuntimeError) as error:
        print(f'FAIL MCP gate: {error}', file=sys.stderr)
        if output and output.is_dir():
            log=output / 'setup-failure.log'
            log.write_text(str(error)+'\n');os.chmod(log,0o600)
            print(f'FAIL MCP setup; local log: {log}',flush=True)
            (output / 'checks.json').write_text(json.dumps({'status': 'FAIL', 'error': str(error)}))
            artifacts=output / 'artifacts';artifacts.mkdir(exist_ok=True)
            (artifacts / 'gate-summary.json').write_text(json.dumps({'status':'FAIL','setup_failed':True}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
