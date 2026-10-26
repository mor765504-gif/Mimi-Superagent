"""Bounded U04 RED/GREEN reproduction; never writes the frozen CI inputs."""
import ast
import difflib
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[3]
FIXED = ROOT.parent / '.ci-fixed'
PYTHON = Path('/private/tmp/ui26-i0-a5-runtime/bin/python')
OUT = ROOT / 'tests/features/mimi_tasks/ci-40315115754'
TEST = Path('core/tests/test_ui26_mimi_tasks.py')
STOP = Path.home() / '.control-plane/failover/STOP_REQUESTED'
PRIVATE = Path.home() / '.control-plane/lanes/ui26/results/private'


def check_stop():
    if STOP.exists():
        raise SystemExit('STOP_REQUESTED: stopped before next operation')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(root):
    result = {}
    for base, dirs, files in os.walk(root, followlinks=False):
        for name in sorted(dirs + files):
            path = Path(base) / name
            rel = str(path.relative_to(root))
            if path.is_symlink():
                result[rel] = ['symlink', os.readlink(path)]
            elif path.is_file():
                result[rel] = ['file', sha(path)]
            else:
                result[rel] = ['directory']
    return result


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def run(label, backend, ui):
    check_stop()
    command = [str(PYTHON), '-m', 'unittest', 'discover', '-s', 'core/tests',
               '-p', TEST.name, '-v']
    env = {'PATH': os.defpath, 'PYTHONDONTWRITEBYTECODE': '1',
           'PYTHONPATH': os.pathsep.join((str(backend / 'core'), str(backend))),
           'UI26_LAB_ROOT': str(ui)}
    result = subprocess.run(command, cwd=backend, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log = OUT / (label + '.log')
    log.write_text(result.stdout)
    row = {'label': label, 'command': command, 'cwd': str(backend), 'env': env,
           'exit': result.returncode, 'log': log.name, 'sha256': sha(log),
           'test_sha256': sha(backend / TEST)}
    print(label, 'exit', result.returncode, flush=True)
    return row, result.stdout


def main():
    check_stop()
    OUT.mkdir(exist_ok=False)  # Never overwrite earlier failure evidence.
    manifest = FIXED / 'manifest.json'
    digest_manifest = sha(manifest)
    inputs = json.loads(manifest.read_text())
    assert inputs['backend'] == '9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146'
    assert inputs['ui'] == '1e9e47f43be13a103df52e544c2fa810c91683f7'
    sources = {'backend': FIXED / 'backend-9f32', 'ui': FIXED / 'ui-1e9e'}
    before = {name: inventory(path) for name, path in sources.items()}
    private_hashes = {name: sha(PRIVATE / name) for name in (
        'ci-40315115754-failed.log', 'ci-40315115754-grouped.json')}
    workspace = Path(tempfile.mkdtemp(prefix='ui26-u04-ci40315115754-', dir='/private/tmp'))
    copies = {name: workspace / name for name in sources}
    for name, source in sources.items():
        check_stop()
        shutil.copytree(source, copies[name], symlinks=True)
        assert inventory(copies[name]) == before[name], name + ': copy mismatch'

    original = sources['backend'] / TEST
    repaired = ROOT / '.local/backend' / TEST
    old = ast.parse(original.read_text())
    new = ast.parse(repaired.read_text())
    business = lambda tree: {node.name: ast.dump(node) for node in ast.walk(tree)
                             if isinstance(node, ast.FunctionDef)
                             and node.name != 'setUp'}
    assert business(old) == business(new), 'business/helper methods changed'
    assert len([name for name in business(new) if name.startswith('test_')]) == 8
    patch = ''.join(difflib.unified_diff(original.read_text().splitlines(True),
                    repaired.read_text().splitlines(True),
                    fromfile='a/' + str(TEST), tofile='b/' + str(TEST)))
    (OUT / 'repair.patch').write_text(patch)
    assert patch

    red, red_text = run('combined-before', copies['backend'], copies['ui'])
    assert red['exit'] == 1
    assert red_text.count('sqlite3.OperationalError: table ui26_event_tracking already exists') == 8
    assert 'FAILED (errors=8)' in red_text
    check_stop()
    assert not (copies['backend'] / TEST).is_symlink()
    shutil.copyfile(repaired, copies['backend'] / TEST)
    green, green_text = run('combined-after', copies['backend'], copies['ui'])
    pending, pending_text = run('pending-after', ROOT / '.local/backend', ROOT)
    assert green['exit'] == pending['exit'] == 0
    assert 'Ran 8 tests' in green_text and 'Ran 8 tests' in pending_text

    after = {name: inventory(path) for name, path in copies.items()}
    changed = {name: [path for path in sorted(set(before[name]) | set(after[name]))
                     if before[name].get(path) != after[name].get(path)]
               for name in sources}
    assert changed == {'backend': [str(TEST)], 'ui': []}, changed
    for name, source in sources.items():
        assert inventory(source) == before[name], name + ': immutable input changed'
    assert sha(manifest) == digest_manifest
    assert {name: sha(PRIVATE / name) for name in private_hashes} == private_hashes
    receipt = {
        'status': 'PASS', 'scope': 'U04 test bootstrap only; eight unchanged business tests',
        'inputs': inputs, 'manifest_sha256': sha(manifest),
        'own_start_ui': '6da6e2c6cfe40cc12cc1864680a16730342a637a',
        'own_start_backend': '2711a7572ab56ee08a8f92b436d7b38478ca2ada',
        'workspace': str(workspace), 'copy': 'shutil.copytree(symlinks=True)',
        'input_tree_sha256': {name: digest(data) for name, data in before.items()},
        'combined_after_tree_sha256': {name: digest(data) for name, data in after.items()},
        'symlink_counts': {name: sum(v[0] == 'symlink' for v in data.values())
                           for name, data in before.items()},
        'declared_copy_changes': changed, 'immutable_inputs_unchanged': True,
        'private_originals_unchanged_sha256': private_hashes,
        'business_methods_ast_unchanged': True,
        'patch_sha256': sha(OUT / 'repair.patch'),
        'support_script_sha256': sha(Path(__file__)),
        'platform': platform.platform(), 'python': str(PYTHON),
        'checks': [red, green, pending],
        'boundary': 'Actual local Core Store and temporary SQLite DBs. No native/provider/live acceptance; no full suite. Patched combined copy is not unchanged backend SHA.',
    }
    (OUT / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    check_stop()
    print('PASS; report:', OUT / 'receipt.json')


if __name__ == '__main__':
    main()
