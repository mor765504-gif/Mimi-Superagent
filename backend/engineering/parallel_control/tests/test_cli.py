"""P8 safe defaults, real CI discovery and control-only rollback."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engineering.parallel_control import cli
from engineering.parallel_control.authority import Authority, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import HostClockSample, Attempt, Operation, StateView
from engineering.parallel_control.store import Store

ROOT = Path(__file__).resolve().parents[3]


def invoke(*args):
    return subprocess.run([sys.executable, '-m', 'engineering.parallel_control.cli', *args],
                          cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True)


class CLITests(unittest.TestCase):
    def write_binding(self, root, source):
        root.chmod(0o700)
        binding = root / 'host_binding.py'
        binding.write_text(source)
        binding.chmod(0o600)

    def test_module_entrypoint_loads_canonical_control_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.write_binding(root, '''from engineering.parallel_control.cli import ControlHost
from engineering.parallel_control.contracts import StateView
class Client:
    def snapshot(self, repo_id):
        return StateView(repo_id=repo_id, revision=7, controller_epoch=3)
def bind(state_root):
    return ControlHost(repo_id='r', client=Client())
''')
            result = invoke('--state-root', str(root), 'status')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        body = json.loads(result.stdout)
        self.assertEqual(body['state'], 'bound')
        self.assertEqual(body['revision'], 7)
        self.assertEqual(body['controller_epoch'], 3)
        self.assertEqual(result.stderr, '')

    def test_module_entrypoint_rejects_untyped_host_with_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.write_binding(root, 'def bind(state_root):\n    return object()\n')
            result = invoke('--state-root', str(root), 'status')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout), {
            'status': 'denied', 'reason': 'host binding unavailable or command denied'})
        self.assertIn('ValueError: host bind must return ControlHost', result.stderr)
        self.assertNotIn('ControlHost', result.stdout)

    def test_stderr_redacts_dynamic_host_exception_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.write_binding(root, '''def bind(state_root):
    raise RuntimeError('synthetic-secret host payload')
''')
            result = invoke('--state-root', str(root), 'status')
        self.assertEqual(result.returncode, 1)
        self.assertIn('RuntimeError:', result.stderr)
        self.assertIn('[private exception message redacted]', result.stderr)
        self.assertNotIn('synthetic-secret', result.stdout + result.stderr)

    def test_stderr_redacts_descriptor_decode_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            root.chmod(0o700)
            approved = root / 'approved'
            approved.mkdir(mode=0o700)
            descriptor = approved / 'private.json'
            descriptor.write_bytes(b'\xffsynthetic-private-descriptor')
            descriptor.chmod(0o600)
            result = invoke('--state-root', str(root), 'controlled-run',
                            '--descriptor', descriptor.name)
        self.assertEqual(result.returncode, 1)
        self.assertIn('UnicodeDecodeError:', result.stderr)
        self.assertIn('[private exception message redacted]', result.stderr)
        self.assertNotIn('synthetic-private-descriptor', result.stdout + result.stderr)

    def test_stderr_preserves_os_error_without_private_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.write_binding(root, '''def bind(state_root):
    raise PermissionError(1, 'synthetic-secret error', 'synthetic-private-descriptor')
''')
            result = invoke('--state-root', str(root), 'status')
        self.assertEqual(result.returncode, 1)
        self.assertIn('PermissionError: [Errno 1] Operation not permitted', result.stderr)
        for private in ('synthetic-secret', 'synthetic-private-descriptor'):
            self.assertNotIn(private, result.stdout + result.stderr)

    def test_cli_safe_defaults(self):
        missing = invoke('status')
        self.assertNotEqual(missing.returncode, 0, 'missing state-root must reject the command')
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp).resolve() / 'private'
            with patch.dict(os.environ, {'SYNTHETIC_SECRET': 'never-echo-this-value'}):
                result = invoke('--state-root', str(state), 'status')
            self.assertEqual(result.returncode, 0, result.stderr)
            body = json.loads(result.stdout)
            self.assertEqual(body['enforcement_mode'], 'OBSERVE_ONLY')
            self.assertTrue(all(value is False for value in body['features'].values()))
            self.assertNotIn('never-echo-this-value', result.stdout + result.stderr)
            self.assertFalse(state.exists(), 'observation must not bootstrap private state')
            relative = invoke('--state-root', 'relative', 'status')
            self.assertNotEqual(relative.returncode, 0)
            denied = invoke('--state-root', str(state), 'controlled-run', '--descriptor', 'anything')
            self.assertNotEqual(denied.returncode, 0, 'effects default off')

    def test_status_redacts_private_payloads(self):
        self.assertTrue(hasattr(cli, 'ControlHost'), 'public CLI needs a host binding boundary')
        view = StateView(repo_id='r', revision=1, controller_epoch=1,
                         operations=(Operation(op_id='secret', kind='fake', target_ref='private',
                                     payload_digest='private-token', expected_target_version='v1',
                                     grant_ref='private-grant', state='UNKNOWN'),))
        class Client:
            def snapshot(self, repo_id): return view
        host = cli.ControlHost(repo_id='r', client=Client())
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main(['--state-root', str(Path(tmp).resolve()), 'status'], host=host)
        self.assertEqual(code, 0)
        body = json.loads(output.getvalue())
        self.assertEqual(body['counts']['unknown_operations'], 1)
        for private in ('private-token', 'private-grant', 'secret'):
            self.assertNotIn(private, output.getvalue())

    def test_roll_back_control_only(self):
        self.assertTrue(hasattr(cli, 'ControlHost'), 'rollback requires an explicit host-only binding')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            product = root / 'product.sqlite3'
            product.write_bytes(b'product baseline')
            auth = Authority((RepoBinding(repo_id='r', root=root),),
                             (PrincipalBinding(principal_ref='c0', role='C0', repo_id='r'),),
                             clock=lambda: HostClockSample(wall_time=1., monotonic_time=1., boot_id='fake'))
            auth.bootstrap('c0')
            with contextlib.ExitStack() as stack:
                store = Store(root / 'state', auth)
                stack.callback(store.close)
                # Frozen private state fixture; no product operations or process launches.
                attempt = Attempt(attempt_id='inflight', task_id='t', generation=1, state='RUNNING')
                unknown = Operation(op_id='unknown', kind='fake', target_ref='target', payload_digest='d',
                                    expected_target_version='v1', grant_ref='g', state='UNKNOWN')
                from engineering.parallel_control.contracts import to_wire
                for table, ident, obj in [('attempts', 'inflight', attempt), ('operations', 'unknown', unknown)]:
                    columns = 'attempt_id,repo_id,body' if table == 'attempts' else 'op_id,repo_id,body'
                    store._db.execute('INSERT INTO ' + table + '(' + columns + ') VALUES(?,?,?)',
                                      (ident, 'r', json.dumps(to_wire(obj))))
                from engineering.parallel_control.contracts import ClaimRecord, ResourceClaim
                claim = ClaimRecord(repo_id='r', owner_ref='unknown', claim=ResourceClaim(
                    resource_id='target', mode='exclusive', scope='host'))
                store._db.execute('INSERT INTO claims VALUES(?,?,?,?,?)',
                                  ('r', 'unknown', 'target', 'host', json.dumps(to_wire(claim))))
                unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL)
                def stop_fixture():
                    unrelated.terminate()
                    unrelated.wait(timeout=5)
                stack.callback(stop_fixture)
                before = store.snapshot('r')
                host = cli.ControlHost(repo_id='r', client=store, store=store, authority=auth)
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    code = cli.main(['--state-root', str(store.root), 'rollback'], host=host)
                self.assertEqual(code, 0, output.getvalue())
                after = store.snapshot('r')
                self.assertEqual(after.controller_epoch, before.controller_epoch)
                self.assertEqual(after.attempts, before.attempts)
                self.assertEqual(after.operations, before.operations)
                self.assertEqual(after.claims, before.claims)
                self.assertIsNone(unrelated.poll(), 'rollback must not kill unrelated processes')
                self.assertFalse(store.handoff_state('r').new_writes_allowed)
                self.assertEqual(product.read_bytes(), b'product baseline')
                store.close()
                reopened = Store(root / 'state', auth)
                stack.callback(reopened.close)
                self.assertFalse(reopened.handoff_state('r').new_writes_allowed)
                self.assertEqual(reopened.snapshot('r').operations, before.operations)

    def test_ci_discovers_new_suites(self):
        script = ROOT / '.github/scripts/run_required_tests.py'
        spec = importlib.util.spec_from_file_location('required_tests_p8', script)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        self.assertIn('engineering/parallel_control/tests', runner.REQUIRED)
        self.assertIn('core/tests', runner.REQUIRED)
        suite = unittest.TestLoader().discover(str(ROOT / 'engineering/parallel_control/tests'))
        def ids(node):
            if isinstance(node, unittest.TestSuite):
                for child in node: yield from ids(child)
            else: yield node.id()
        names = list(ids(suite))
        for module in ('test_cli.', 'test_entrypoints.'):
            self.assertTrue(any(module in name for name in names), names)
        for source, expected in [('', 'collected 0 tests'),
                                 ('import unittest\nclass T(unittest.TestCase):\n @unittest.skip("not optional")\n def test_skip(self): pass\n', 'unexpected skip')]:
            with tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp)
                (directory / 'test_synthetic.py').write_text(source)
                result = subprocess.run([sys.executable, str(script), str(directory)], cwd=ROOT,
                                        stdin=subprocess.DEVNULL, capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('REQUIRED FAILURE', result.stdout)
                self.assertIn(expected, result.stdout)

    def test_public_contract_exports(self):
        import engineering.parallel_control as package
        from engineering.parallel_control import contracts, scheduler, integration, evidence
        for name in ('DispatchProposal', 'CapacityPolicy', 'ClockSample', 'CheckSpec', 'ImpactSpec',
                     'CandidateRun', 'IntegrationReceipt', 'ChangeSet', 'EnvironmentRef', 'ReuseDecision'):
            self.assertTrue(hasattr(contracts, name), name + ' must be a shared contract')
            self.assertIs(getattr(package, name, None), getattr(contracts, name))
        for module, names in [(scheduler, ('ClockSample', 'CapacityPolicy', 'DispatchProposal')),
                              (integration, ('CheckSpec', 'ImpactSpec', 'CandidateRun', 'IntegrationReceipt')),
                              (evidence, ('ChangeSet', 'EnvironmentRef', 'ReuseDecision'))]:
            for name in names:
                self.assertIs(getattr(module, name), getattr(contracts, name))

if __name__ == '__main__':
    unittest.main()
