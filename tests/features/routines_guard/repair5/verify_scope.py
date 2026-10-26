"""Read-only scope audit and real Store/bootstrap state probes; no providers."""
import ast
import difflib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

evidence = Path(__file__).resolve().parent
lane = evidence.parents[3]
inputs = json.loads((evidence / 'inputs.json').read_text())
fixed = Path('/Users/run176504/Documents/Codex/ui26/.ci-fixed')
work = Path(inputs['working_copy'])
target = Path('core/tests/test_ui26_routines_guard.py')
owner = lane / '.local/backend'
stop = Path.home() / '.control-plane/failover/STOP_REQUESTED'
if stop.exists():
    raise SystemExit('STOP_REQUESTED')

def sha(data):
    return hashlib.sha256(data).hexdigest()

def inventory(root):
    found = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in sorted(dirs + files):
            path = Path(directory) / name
            if path.is_symlink():
                found[str(path.relative_to(root))] = ['symlink', os.readlink(path)]
            elif path.is_file():
                found[str(path.relative_to(root))] = ['file', sha(path.read_bytes())]
    return found

checks = {}
for source, copy, expected in [('backend-9f32', 'backend', [str(target)]), ('ui-1e9e', 'ui', [])]:
    left, right = inventory(fixed / source), inventory(work / copy)
    delta = sorted(k for k in left.keys() | right.keys() if left.get(k) != right.get(k))
    assert delta == expected, delta
    checks[copy] = {'differing_paths': delta, 'source_entries': len(left),
                    'copy_entries': len(right),
                    'symlinks_preserved': all(right.get(k) == v for k, v in left.items() if v[0] == 'symlink'),
                    'source_tree_sha256': sha(json.dumps(left, sort_keys=True).encode()),
                    'copy_tree_sha256': sha(json.dumps(right, sort_keys=True).encode())}

before = (evidence / 'test_ui26_routines_guard.before.py').read_text()
after = (owner / target).read_text()
assert (work / 'backend' / target).read_text() == after
old_tree, new_tree = ast.parse(before), ast.parse(after)
old_class = next(n for n in old_tree.body if isinstance(n, ast.ClassDef) and n.name == 'RoutineTests')
new_class = next(n for n in new_tree.body if isinstance(n, ast.ClassDef) and n.name == 'RoutineTests')
business = [n.name for n in old_class.body if isinstance(n, ast.FunctionDef) and n.name.startswith('test_')]
assert len(business) == 18
# The import and open_store are the only AST differences, not just the tests.
for index, (old, new) in enumerate(zip(old_tree.body, new_tree.body, strict=True)):
    if isinstance(old, ast.ImportFrom) and old.module == 'assisthub_core.store':
        assert ast.unparse(new) == 'from assisthub_core.store import Store, MIGRATIONS'
        new_tree.body[index] = old
    elif old is old_class:
        for j, (old_method, new_method) in enumerate(zip(old.body, new.body, strict=True)):
            if isinstance(old_method, ast.FunctionDef) and old_method.name == 'open_store':
                new.body[j] = old_method
assert ast.dump(old_tree) == ast.dump(new_tree)
checks['unchanged_business_tests'] = business
for path, expected in inputs['input_sha256'].items():
    if Path(path) != (owner / target).resolve():
        assert sha(Path(path).read_bytes()) == expected, path
checks['saved_input_hashes_unchanged'] = True

probe = r'''
import importlib.util, json, tempfile
from pathlib import Path
from assisthub_core.store import Store, MIGRATIONS
from assisthub_core.contracts import SCHEMA_VERSION
spec=importlib.util.spec_from_file_location('owner_test',Path('core/tests/test_ui26_routines_guard.py'))
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
schema=Path('core/assisthub_core/ui26_schema_routines_guard.sql').read_text()
versions=[v for v,p in MIGRATIONS if p.read_text()==schema]
case=module.RoutineTests('test_pause_readback_restart_undo')
case.setUp()
try:
    before=int(case.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
    tables=sorted(r[0] for r in case.store.conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ui26_routine%' AND type='table'"))
    assert tables==['ui26_routine_requests','ui26_routine_runs','ui26_routines'],tables
    case.run_event('scope-probe')
    case.restart()
    assert case.get()['run_count']==1
    after=int(case.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
    assert before==after==SCHEMA_VERSION
    assert case.store.conn.execute('PRAGMA foreign_key_check').fetchall()==[]
    print(json.dumps({'registered_fragment_versions':versions,'real_schema_version':before,'schema_version_after_restart':after,'tables':tables,'real_terminal_persisted_after_restart':True,'foreign_key_check':[]}))
finally:
    case.tearDown()
'''
checks['migration_probes'] = {}
for name, backend in [('owner_pending', owner), ('combined_registered', work / 'backend')]:
    command = [sys.executable, '-c', probe]
    env_delta = {'PYTHONPATH': str(backend / 'core'), 'PYTHONDONTWRITEBYTECODE': '1'}
    result = subprocess.run(command, cwd=backend, env={**os.environ, **env_delta},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert result.returncode == 0, result.stdout
    checks['migration_probes'][name] = {'command': command, 'cwd': str(backend),
                                      'env_overrides': env_delta, 'exit': result.returncode,
                                      'actual': json.loads(result.stdout)}

patch = ''.join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                   fromfile='a/' + str(target), tofile='b/' + str(target)))
(evidence / 'backend-scoped.patch').write_text(patch)
checks['candidate_sha256'] = sha(after.encode())
checks['patch_sha256'] = sha(patch.encode())
checks['stop_requested_after'] = stop.exists()
(evidence / 'scope-checks.json').write_text(json.dumps(checks, indent=2) + '\n')
print(json.dumps({k: v for k, v in checks.items() if k != 'migration_probes'}, indent=2))
print(json.dumps({k: v['actual'] for k, v in checks['migration_probes'].items()}, indent=2))
