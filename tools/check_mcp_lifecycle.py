#!/usr/bin/env python3
"""Mandatory portable MCP checks for the existing paired-source check entry."""
import argparse
import json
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
    if code:
        print(f'FAIL MCP {name} (exit {code}); local log: {log}', flush=True)
        first, recent = failure_context(log)
        print('  first meaningful: ' + (first or 'unclassified failure; inspect private local log'), flush=True)
        print('  last context: ' + ('; '.join(recent) or 'no recognized diagnostic markers'), flush=True)
    else:
        print(f'PASS MCP {name}', flush=True)
    return code if code >= 0 else 1


def check(root, output):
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
        root / 'frontend', root / 'backend', root / 'backend/core'))),
        D03_BACKEND_ROOT=str(root / 'backend'), MCP_BACKEND_ROOT=str(root / 'backend'),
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
