"""Local-only replay of the unchanged finite runner and required module runner."""
import ast
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import textwrap
import time

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / '.local/backend'
OUT = Path(__file__).parent
LOGS = OUT / 'i0-attempt24-logs'
MANIFEST = OUT / 'i0-attempt24-commands.json'
STOP = Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED')
PYTHON = '/private/tmp/ui26-i0-a5-runtime/bin/python'
WORKFLOW = BACKEND / '.github/workflows/public-extract.yml'
SOURCE = BACKEND / 'deploy/mimi_cli/tests/test_public_extract.py'
RECIPE = ROOT / '.local/i0-attempt21/run.py'
recipe = ast.parse(RECIPE.read_text())
expression = next(n.value for n in recipe.body if isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == 'ENV' for t in n.targets))
ENV = eval(compile(ast.Expression(expression), str(RECIPE), 'eval'),
           {'__builtins__': {}, 'str': str, 'ROOT': ROOT,
            'PRIVATE': Path('/private/tmp/ui26-i0-attempt21')})


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def methods():
    return {n.name: hashlib.sha256(ast.dump(n, include_attributes=False).encode()).hexdigest()
            for cls in ast.parse(SOURCE.read_text()).body if isinstance(cls, ast.ClassDef)
            for n in cls.body if isinstance(n, ast.FunctionDef)}


def main(phase):
    assert phase in ('red', 'green', 'module')
    assert not STOP.exists(), 'STOP_REQUESTED'
    LOGS.mkdir(mode=0o700, exist_ok=True)
    evidence = LOGS / phase
    evidence.mkdir(mode=0o700)
    data = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {
        'candidate': {'ui': '6bff631ad9f8b87b457c709e2a838d9c5b656403',
                      'backend': '901d2f0117e153fa518125e0681a825e4b1a3d34'},
        'environment_recipe': {'path': str(RECIPE.relative_to(ROOT)), 'sha256': sha(RECIPE)},
        'before_source_sha256': sha(SOURCE), 'before_method_ast_sha256': methods(),
        'workflow_sha256': sha(WORKFLOW),
        'required_runner_sha256': sha(BACKEND / '.github/scripts/run_required_tests.py'),
        'runs': []}
    assert not any(row['phase'] == phase for row in data['runs'])
    assert sha(WORKFLOW) == data['workflow_sha256']
    assert sha(BACKEND / '.github/scripts/run_required_tests.py') == data['required_runner_sha256']
    assert methods() == data['before_method_ast_sha256'], 'test/fixture method changed'
    env = dict(ENV, MIMI_TEST_ARTIFACTS=str(evidence / 'lifecycle'))
    if phase in ('red', 'green'):
        # Extract the existing here-doc verbatim; no selection/assertion changes.
        runner = textwrap.dedent(WORKFLOW.read_text().split(
            '          cat > "$PE_ROOT/runner.py" <<\'PY\'\n', 1)[1].split('\n          PY', 1)[0]) + '\n'
        runner_path = LOGS / 'finite-workflow-runner.py'
        if runner_path.exists():
            assert runner_path.read_text() == runner
        else:
            runner_path.write_text(runner)
        (evidence / 'runtime.json').write_text(json.dumps({
            'runtime_channel': 'local_settled_a23', 'platform': platform.system(),
            'uname_machine': os.uname().machine, 'python_version': platform.python_version(),
            'executable': sys.executable, 'prefix': sys.prefix,
            'fresh_os_claim': False, 'remote_ci_claim': False}, indent=2) + '\n')
        env.update(PE_EVIDENCE=str(evidence), PE_SOURCE_SHA=data['candidate']['backend'])
        argv = [PYTHON, str(runner_path)]
    else:
        argv = [PYTHON, '.github/scripts/run_required_tests.py',
                'deploy/mimi_cli/tests/test_public_extract.py']
    log = evidence / 'command.log'
    started = time.monotonic()
    with log.open('x') as stream:
        child = subprocess.Popen(argv, cwd=BACKEND, env=env, stdin=subprocess.DEVNULL,
                                 stdout=stream, stderr=subprocess.STDOUT,
                                 start_new_session=True, umask=0o022)
        code = child.wait()
    row = dict(phase=phase, argv=argv, cwd=str(BACKEND), environment=env,
               umask='0022', stdin='DEVNULL', start_new_session=True,
               actual_exit_code=code, seconds=round(time.monotonic()-started, 3),
               log=str(log.relative_to(ROOT)), log_sha256=sha(log),
               source_sha256=sha(SOURCE), stop_requested_after=STOP.exists())
    if phase in ('red', 'green'):
        row['result'] = json.loads((evidence / 'result.json').read_text())
    data['runs'].append(row)
    MANIFEST.write_text(json.dumps(data, indent=2) + '\n')
    print(json.dumps(row), flush=True)
    assert not STOP.exists(), 'STOP_REQUESTED'
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
