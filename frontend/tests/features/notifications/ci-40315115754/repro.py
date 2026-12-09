"""Bounded offline CI replay; immutable inputs are copied with symlinks intact."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[3]
FIXED = LAB.parent / '.ci-fixed'
PYTHON = '/private/tmp/ui26-i0-a5-runtime/bin/python'
FILES = (
    'core/tests/test_ui26_notifications.py',
    'adapters/tests/test_share_intake_apply.py',
    'adapters/p34_host/tests/test_g2_identity_boundary.py',
    'sre/tests/test_notify_backend.py',
    'adapters/lark_status/tests/test_wecom_brief_render.py',
)


def stop():
    if (Path.home() / '.control-plane/failover/STOP_REQUESTED').exists():
        raise SystemExit('STOP_REQUESTED')


def inventory(root):
    result = {}
    for p in sorted(root.rglob('*')):
        if p.is_symlink():
            result[str(p.relative_to(root))] = {'symlink': os.readlink(p)}
        elif p.is_file():
            result[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return result


def save(name, data):
    (HERE / name).write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


def prepare():
    stop()
    root = Path(tempfile.mkdtemp(prefix='ui26-u12-ci-40315115754-', dir='/private/tmp'))
    inputs = {}
    for kind, src in (('backend', 'backend-9f32'), ('ui', 'ui-1e9e')):
        before = inventory(FIXED / src)
        shutil.copytree(FIXED / src, root / kind, symlinks=True)
        assert inventory(root / kind) == before
        inputs[kind] = before
    save('inputs.json', {'manifest': json.loads((FIXED / 'manifest.json').read_text()),
                        'trees': inputs, 'copy': str(root), 'symlinks_preserved': True})
    print(root)


def run(phase):
    stop()
    saved = json.loads((HERE / 'inputs.json').read_text())
    root = Path(saved['copy'])
    backend = root / 'backend'
    if phase.startswith('green'):
        for name in FILES:
            shutil.copyfile(LAB / '.local/backend' / name, backend / name)
        changed = {name for name, value in inventory(backend).items()
                   if saved['trees']['backend'].get(name) != value}
        assert changed <= set(FILES), changed
        save('overlay.json', {name: hashlib.sha256((backend / name).read_bytes()).hexdigest()
                              for name in sorted(changed)})
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
               UI26_LAB_ROOT=str(root / 'ui'),
               PYTHONPATH=os.pathsep.join(str(backend / p) for p in ('.', 'core')))
    command = [PYTHON, '-B', str(HERE / 'run_tests.py')]
    if phase == 'boundaries':
        command.append('--boundaries')
    with (HERE / (phase + '.log')).open('w') as log:
        result = subprocess.run(command, cwd=backend, env=env, stdout=log, stderr=subprocess.STDOUT)
    save(phase + '.json', dict(command=command, cwd=str(backend), exit=result.returncode,
         environment={k: env[k] for k in ('PYTHONDONTWRITEBYTECODE', 'UI26_LAB_ROOT', 'PYTHONPATH')},
         python_realpath=str(Path(PYTHON).resolve()),
         log_sha256=hashlib.sha256((HERE / (phase + '.log')).read_bytes()).hexdigest()))
    for kind, src in (('backend', 'backend-9f32'), ('ui', 'ui-1e9e')):
        assert inventory(FIXED / src) == saved['trees'][kind], 'immutable input changed'
    print(phase, 'exit', result.returncode)


if __name__ == '__main__':
    if sys.argv[1] == 'prepare':
        prepare()
    else:
        run(sys.argv[1])
