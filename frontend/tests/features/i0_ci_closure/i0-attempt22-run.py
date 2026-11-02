"""Bounded local subscription fixture evidence; no ambient provider environment."""
import ast
import hashlib
import json
import platform
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
BACKEND = ROOT / '.local/backend'
PYTHON = '/private/tmp/ui26-i0-a5-runtime/bin/python'
STOP = Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED')
MANIFEST = OUT / 'i0-attempt22-commands.json'
LOGS = OUT / 'i0-attempt22-logs'
SOURCE = BACKEND / 'core/tests/test_subscriptions.py'
HELPER = BACKEND / 'core/tests/test_integration_migrations.py'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stopped():
    if STOP.exists():
        raise SystemExit('STOP_REQUESTED: no further work')


def main(name):
    stopped()
    # Reuse exactly a21's literal environment recipe, without executing its runner.
    recipe = ROOT / '.local/i0-attempt21/run.py'
    tree = ast.parse(recipe.read_text())
    node = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'ENV' for t in n.targets))
    env = eval(compile(ast.Expression(node), str(recipe), 'eval'),
               {'__builtins__': {}, 'str': str, 'ROOT': ROOT,
                'PRIVATE': Path('/private/tmp/ui26-i0-attempt21')})
    assert env['npm_config_update_notifier'] == 'false'
    assert env['npm_config_offline'] == 'true'
    selections = [
        'core/tests/test_integration_migrations.py',
        'core/tests/test_subscriptions.py',
        'core/tests/test_subscription_host.py',
        'core/tests/test_subscription_interfaces.py',
        'core/tests/test_subscription_reminders.py',
        'core/tests/test_subscription_trust.py',
    ]
    if name == 'red':
        argv = [PYTHON, '-m', 'unittest', '-v',
                'core.tests.test_subscriptions.SubscriptionMigrations.'
                'test_v8_upgrade_preserves_all_table_definitions_and_rows']
    elif name == 'affected':
        argv = [PYTHON, '.github/scripts/run_required_tests.py', *selections]
    else:
        raise SystemExit('expected red or affected')
    data = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {
        'platform': platform.platform(),
        'python': sys.version,
        'fixed_combined_heads': {
            'ui': '0c7fcbe05e6fb4e14ee777009762355f338faf02',
            'backend': '69edf9acf227a06d71524c08fd9bda4fc797f785'},
        'source_merge_baselines': {
            'ui': '9f2cf3c557120845dfb63f5417c866c744c520a3',
            'backend': '6f143bb16ac6865a4e261a20edd49982d9d282e2'},
        'recipe': {'path': '.local/i0-attempt21/run.py', 'sha256': sha(recipe)},
        'original_logs': {str(p.relative_to(ROOT)): sha(p) for p in (
            OUT / 'i0-attempt21-logs/required.log',
            OUT / 'i0-attempt21-logs/affected-migrations-and-core-env.log')},
        'runs': [],
    }
    LOGS.mkdir(exist_ok=True)
    log = LOGS / (name + '.log')
    source_before = sha(SOURCE)
    helper_before = sha(HELPER)
    started = time.monotonic()
    with log.open('x') as stream:
        proc = subprocess.Popen(argv, cwd=BACKEND, env=env,
                                stdout=stream, stderr=subprocess.STDOUT)
        try:
            code = proc.wait(timeout=300)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=10)
            code = 124
    row = dict(name=name, argv=argv, cwd=str(BACKEND), environment=env,
               exit=code, seconds=round(time.monotonic() - started, 3),
               source_sha256=source_before, helper_sha256=helper_before,
               log=str(log.relative_to(ROOT)), log_sha256=sha(log),
               stop_requested_after=STOP.exists())
    assert sha(SOURCE) == source_before and sha(HELPER) == helper_before
    data['runs'].append(row)
    MANIFEST.write_text(json.dumps(data, indent=2) + '\n')
    print(json.dumps(row), flush=True)
    stopped()
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
