"""Run only U13 Core tests on fresh frozen inputs, then overlay the owned fixture.

No Git, network, product, workflow or shared-state mutation. Explicit paired roots
are mandatory; missing runtime/UI dependencies fail normally (never skip).
"""
import argparse
import ast
import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

TEST = Path('core/tests/test_ui26_gu_renderer.py')
parser = argparse.ArgumentParser()
parser.add_argument('--frozen-backend', type=Path, required=True)
parser.add_argument('--paired-ui', type=Path, required=True)
parser.add_argument('--fixture', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
a = parser.parse_args()
for name in ('frozen_backend', 'paired_ui', 'fixture', 'output'):
    setattr(a, name, getattr(a, name).resolve())
stop = Path.home()/'.control-plane/failover/STOP_REQUESTED'
if stop.exists():
    raise SystemExit('STOP_REQUESTED present')
a.output.mkdir(parents=True, exist_ok=False)
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
work = Path(tempfile.mkdtemp(prefix='u13-ci-fixture-', dir='/private/tmp'))
backend, ui = work/'backend-9f32', work/'ui-1e9e'
shutil.copytree(a.frozen_backend, backend, symlinks=True)
shutil.copytree(a.paired_ui, ui, symlinks=True)
link = ui/'.local/backend'
link.parent.mkdir(parents=True, exist_ok=True)
if link.is_symlink():
    link.unlink()
assert not link.exists(), 'Do not replace an existing UI backend directory'
link.symlink_to(backend, target_is_directory=True)
assert link.resolve() == backend

# Preserve every original assertion, with only persisted IDs made canonical.
def assertions(source):
    tree = ast.parse(source)
    return {node.name: [ast.dump(x, include_attributes=False) for x in ast.walk(node)
                       if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute)
                       and x.func.attr.startswith('assert')]
            for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'BlocksTest'
            for node in node.body if isinstance(node, ast.FunctionDef) and node.name.startswith('test_')}
original = (backend/TEST).read_text()
expected = assertions(original.replace("'m1'", "'native-42'"))
actual = assertions(a.fixture.read_text())
for method, checks in expected.items():
    remaining = actual[method].copy()
    for check in checks:
        assert check in remaining, 'Original assertion lost: '+method+' '+check
        remaining.remove(check)

consumers = ['deploy/hermes/ui26_blocks.py', 'core/assisthub_core/chat_feedback.py',
             'core/assisthub_core/store.py', 'core/assisthub_core/contracts.py']
ui_consumers = ['web/shared/genui/validate.mjs', 'web/shared/genui/catalog.js',
                'web/shared/genui-state.js', 'web/shared/chat/session.js', 'web/shared/chat/send.js']
inputs = {
    'frozen_backend': str(a.frozen_backend), 'paired_ui_source': str(a.paired_ui),
    'executing_backend': str(backend), 'executing_ui': str(ui), 'fixture': str(a.fixture),
    'backend_consumers': {p: sha(backend/p) for p in consumers},
    'ui_consumers': {p: sha(ui/p) for p in ui_consumers},
    'original_test_sha256': sha(backend/TEST), 'fixture_sha256': sha(a.fixture),
    'original_assertions_preserved': {k: len(v) for k,v in expected.items()},
    'python': sys.version, 'python_executable': sys.executable,
    'node': subprocess.check_output(['node','--version'], text=True).strip(),
    'ui_backend_link': str(link.resolve()),
}
env = {**os.environ, 'PYTHONPATH': str(backend/'core')+os.pathsep+str(backend),
       'PYTHONDONTWRITEBYTECODE':'1', 'UI26_LAB_ROOT':str(ui), 'TMPDIR':'/private/tmp'}
records=[]
def run(label):
    if stop.exists():
        raise SystemExit('STOP_REQUESTED present')
    command = [sys.executable, '-B', '-m', 'unittest', '-v', 'core.tests.test_ui26_gu_renderer']
    result = subprocess.run(command, cwd=backend, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log=a.output/(label+'.log')
    log.write_text(result.stdout)
    record = dict(label=label, command=command, cwd=str(backend),
                  environment={k:env[k] for k in ('PYTHONPATH','PYTHONDONTWRITEBYTECODE','UI26_LAB_ROOT','TMPDIR')},
                  exit=result.returncode, log=log.name, log_sha256=sha(log))
    records.append(record)
    print(json.dumps(record), flush=True)
    print(result.stdout, flush=True)
    return result
red=run('red-original')
assert red.returncode == 1 and 'FAILED (errors=3)' in red.stdout, red.stdout
(backend/TEST).write_bytes(a.fixture.read_bytes())
green=run('green-fixture')
assert inputs['backend_consumers']=={p:sha(backend/p) for p in consumers}
assert inputs['ui_consumers']=={p:sha(ui/p) for p in ui_consumers}
(a.output/'fixture.patch').write_text(''.join(difflib.unified_diff(
    original.splitlines(True), a.fixture.read_text().splitlines(True),
    fromfile='a/'+str(TEST), tofile='b/'+str(TEST))))
(a.output/'results.json').write_text(json.dumps(dict(
    status='PASS' if green.returncode == 0 else 'FAIL', inputs=inputs, commands=records,
    stop_requested_present=stop.exists(), boundary='actual Core/validator/authorizer; declared synthetic native history port, no SDK/live proof'), indent=2)+'\n')
raise SystemExit(green.returncode)
