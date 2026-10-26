"""Reproduce U14 fixture RED/GREEN against actual frozen paired applications.

Only native history/send leaves in the test are synthetic. This harness copies
actual immutable checkouts, never vendors business logic or a canonical catalog.
No Git command, workflow mutation, provider access or external action occurs.
"""
import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


LAB = Path(__file__).resolve().parents[3]
TEST = Path('core/tests/test_ui26_gu_actions.py')
U13_TEST = Path('core/tests/test_ui26_gu_renderer.py')
STOP = Path.home() / '.control-plane/failover/STOP_REQUESTED'
U13_ORIGINAL_TESTS = [
    'test_native_observer_core_state_history_and_conflict',
    'test_failure_cannot_be_reported_as_complete',
    'test_owner_profile_and_session_are_trusted_host_bound',
    'test_existing_core_client_adapter_over_isolated_unix_ipc',
    'test_missing_catalog_validator_never_claims_success',
]


def check_stop():
    if STOP.exists():
        raise SystemExit('STOP_REQUESTED present; stopped without starting further work')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--frozen', type=Path, required=True)
    parser.add_argument('--python', type=Path, required=True)
    parser.add_argument('--u13-test', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args()
    check_stop()
    frozen, evidence = args.frozen.resolve(), args.evidence.resolve()
    # Refuse to overwrite previous red/green evidence or an existing workspace.
    evidence.mkdir(parents=True, exist_ok=False)
    workspace = Path(tempfile.mkdtemp(prefix='ui26-u14-ci-fixture-', dir='/private/tmp'))
    backend, ui = workspace / 'backend-9f32', workspace / 'ui-1e9e'
    for source, target in ((frozen / 'backend-9f32', backend), (frozen / 'ui-1e9e', ui)):
        shutil.copytree(source, target, symlinks=True)
    link = ui / '.local/backend'
    assert link.is_symlink(), link
    link.unlink()
    link.symlink_to(backend, target_is_directory=True)
    assert link.resolve() == backend.resolve()
    # Freeze only declared test deltas; never borrow unrelated working products.
    own = LAB / '.local/backend' / TEST
    own_snapshot = evidence / 'test_ui26_gu_actions.after.py'
    before_snapshot = evidence / 'test_ui26_gu_actions.before.py'
    u13_snapshot = evidence / 'test_ui26_gu_renderer.paired.py'
    shutil.copy2(own, own_snapshot)
    shutil.copy2(backend / TEST, before_snapshot)
    shutil.copy2(args.u13_test, u13_snapshot)
    before = before_snapshot.read_text()
    after = own_snapshot.read_text()
    (evidence / 'fixture.patch').write_text(''.join(difflib.unified_diff(
        before.splitlines(True), after.splitlines(True),
        fromfile='a/' + str(TEST), tofile='b/' + str(TEST))))
    # Compare original assertion syntax per test, allowing only the declared
    # wire-to-canonical ID migration. Counting assertions alone is insufficient.
    import ast
    from collections import Counter
    def assertions(source):
        tree = ast.parse(source)
        class CanonicalID(ast.NodeTransformer):
            def visit_Constant(self, node):
                return ast.Name(id='NATIVE_MESSAGE', ctx=ast.Load()) if node.value == 'm1' else node
        tree = CanonicalID().visit(tree)
        return {method.name: Counter(ast.dump(node) for node in ast.walk(method)
                                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                                    and node.func.attr.startswith('assert'))
                for cls in tree.body if isinstance(cls, ast.ClassDef) and cls.name == 'ActionTests'
                for method in cls.body if isinstance(method, ast.FunctionDef) and method.name.startswith('test_')}
    original, revised = assertions(before), assertions(after)
    assert original.keys() == revised.keys()
    assert all(not (calls - revised[name]) for name, calls in original.items())
    results = dict(
        frozen_manifest=json.loads((frozen / 'manifest.json').read_text()),
        actual_owner_heads=dict(ui='039b9fb253666b71f00caf2357bb273de12fc33b',
                               backend='102588b0128bf66920cc7c40c865e1ebb7b3ac71'),
        workspace=str(workspace), lab=str(ui), backend=str(backend),
        claim='fresh immutable frozen applications plus explicit test-only deltas and pairing link; not unchanged SHA',
        python=str(args.python), runtime=subprocess.check_output([str(args.python), '--version'], text=True).strip(),
        node=subprocess.check_output(['node', '--version'], text=True).strip(),
        inputs={str(p): digest(p) for p in (before_snapshot, own_snapshot, u13_snapshot)},
        u13_source=str(args.u13_test.resolve()),
        assertion_retention='all original test-method assertions retained with only canonical ID normalization',
        original_assertions=sum(sum(c.values()) for c in original.values()),
        revised_assertions=sum(sum(c.values()) for c in revised.values()),
        commands=[])
    paths = {
        'backend': ['deploy/hermes/ui26_actions.py', 'deploy/hermes/ui26_blocks.py',
                    'core/assisthub_core/store.py', 'core/assisthub_core/chat_feedback.py',
                    'core/assisthub_core/ui26_schema_gu_renderer.sql',
                    'core/assisthub_core/ui26_schema_gu_actions.sql'],
        'ui': ['server/app.py', 'server/features/gu_actions/feature.py', 'server/shared/transport.py',
               'web/shared/genui/validate.mjs', 'web/shared/genui/blocks.js',
               'web/shared/genui/renderer.js', 'web/shared/genui/catalog.js',
               'web/shared/genui-state.js', 'web/features/gu_actions/actions.js'],
    }
    results['consumer_sha256'] = {
        str(root / path): digest(root / path)
        for kind, root in (('backend', backend), ('ui', ui)) for path in paths[kind]}
    (evidence / 'results.json').write_text(json.dumps(results, indent=2) + '\n')

    def run(label, selectors):
        check_stop()
        env_delta = dict(UI26_LAB_ROOT=str(ui), UI26_U13_ROOT=str(ui), UI26_I0_ROOT=str(ui),
                         PYTHONPATH=str(backend / 'core') + ':' + str(backend),
                         PYTHONDONTWRITEBYTECODE='1', TMPDIR='/private/tmp')
        command = [str(args.python), '-B', '-m', 'unittest', '-v', *selectors]
        log = evidence / (label + '.log')
        with log.open('w') as output:
            completed = subprocess.run(command, cwd=backend, env={**os.environ, **env_delta},
                                       stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        result = dict(label=label, cwd=str(backend), command=command, environment=env_delta,
                      exit=completed.returncode, log=str(log), log_sha256=digest(log),
                      summary=[line for line in log.read_text().splitlines()
                               if line.startswith(('Ran ', 'OK', 'FAILED', 'ERROR:', 'FAIL:'))])
        results['commands'].append(result)
        results['stop_requested_present'] = STOP.exists()
        (evidence / 'results.json').write_text(json.dumps(results, indent=2) + '\n')
        print(json.dumps(result), flush=True)
        check_stop()
        return completed.returncode

    assert run('red-original-u14', ['core.tests.test_ui26_gu_actions']) != 0
    shutil.copy2(own_snapshot, backend / TEST)
    if run('green-u14', ['core.tests.test_ui26_gu_actions']) != 0:
        raise SystemExit(1)
    # U13 remains independently owned: its captured test delta is an explicit
    # combination input, never written back to that owner's source checkout.
    shutil.copy2(u13_snapshot, backend / U13_TEST)
    selectors = ['core.tests.test_ui26_gu_actions', *[
        'core.tests.test_ui26_gu_renderer.BlocksTest.' + name for name in U13_ORIGINAL_TESTS]]
    combined_exit = run('combined-direct13', selectors)
    results['product_consumers_unchanged'] = all(digest(Path(path)) == sha
                                               for path, sha in results['consumer_sha256'].items())
    assert results['product_consumers_unchanged']
    results['test_overlay_sha256'] = {str(path): digest(path) for path in (backend / TEST, backend / U13_TEST)}
    (evidence / 'results.json').write_text(json.dumps(results, indent=2) + '\n')
    raise SystemExit(combined_exit)


if __name__ == '__main__':
    main()
