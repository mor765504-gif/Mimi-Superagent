"""Run the original assertion with only backend source, outside the lab layout.

Copies Python/SQL source and the scoped PR369 test fixture into a disposable
directory. No Git, network, credentials, production data or upstream cache.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

BACKEND = Path(__file__).resolve().parents[4] / '.local/backend'


def source_only(directory, names):
    return [name for name in names
            if name == '__pycache__' or
            (not Path(directory, name).is_dir() and
             Path(name).suffix not in ('.py', '.sql'))]


with tempfile.TemporaryDirectory(prefix='u12-standalone-') as temporary:
    root = Path(temporary) / 'backend'
    for relative in ('core/assisthub_core', 'adapters/notify',
                     'deploy/hermes/plugins/wecom_outbox'):
        shutil.copytree(BACKEND / relative, root / relative, ignore=source_only)
        for parent in Path(relative).parents:
            init = BACKEND / parent / '__init__.py'
            if init.is_file():
                shutil.copyfile(init, root / parent / '__init__.py')
    test = Path('core/tests/test_ui26_notifications.py')
    (root / test.parent).mkdir(parents=True)
    shutil.copyfile(BACKEND / test, root / test)
    fixtures = Path('tests/ui26/notifications/fixtures')
    if (BACKEND / fixtures).is_dir():
        shutil.copytree(BACKEND / fixtures, root / fixtures)
    assert not (root.parent / 'upstream-evidence').exists()
    assert not (root / 'upstream-evidence').exists()
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(
        str(root / part) for part in ('.', 'core', 'core/tests')))
    command = [sys.executable, '-B', '-m', 'unittest',
               'test_ui26_notifications.NotificationTests.'
               'test_supplied_pr369_successful_receipt_helper_is_consumed_when_present',
               '-v']
    print('cwd:', root, flush=True)
    print('PYTHONPATH:', env['PYTHONPATH'], flush=True)
    print('command:', ' '.join(command), flush=True)
    print('Backend source only; no lab/upstream-evidence available.', flush=True)
    result = subprocess.run(command, cwd=root, env=env)
    print('ASSERTION_EXIT=' + str(result.returncode), flush=True)
    sys.exit(result.returncode)
