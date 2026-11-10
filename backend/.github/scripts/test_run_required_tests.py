"""Finite CI runner pairing checks with isolated source and subprocess fixtures."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).with_name('run_required_tests.py')
spec = importlib.util.spec_from_file_location('required_runner', SCRIPT)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class CanonicalPairTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.frontend = self.root / 'frontend'
        for name in ('server/shared/profiles_host.py', 'server/app.py',
                     'web/shared/genui/validate.mjs'):
            target = self.frontend / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()
        (self.frontend / '.local').mkdir()
        (self.frontend / '.local/backend').symlink_to(self.root, target_is_directory=True)
        root_patch = patch.object(runner, 'ROOT', self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)

    def test_stale_overrides_are_replaced_together(self):
        names = ('CI_UI26_ROOT', 'UI26_LAB_ROOT', 'UI26_U13_ROOT', 'UI26_I0_ROOT')
        with patch.dict(os.environ, {**dict.fromkeys(names, '/old/ui'), 'PYTHONPATH': '/old/ui'}):
            env = runner.required_environment()
        for name in names:
            self.assertEqual(env[name], str(self.frontend))
        self.assertEqual(env['PYTHONPATH'].split(os.pathsep),
                         list(map(str, (self.root, self.root / 'core', self.frontend))))
        self.assertEqual(env['LINK12_NATIVE_CORE'], '1')

    def test_partial_canonical_refuses_even_with_legacy_root(self):
        (self.frontend / 'server/shared/profiles_host.py').unlink()
        with patch.dict(os.environ, {'CI_UI26_ROOT': '/old/ui'}):
            with self.assertRaisesRegex(FileNotFoundError, 'Canonical frontend is incomplete'):
                runner.required_environment()

    def test_missing_canonical_refuses(self):
        with patch.object(runner, 'ROOT', self.root / 'missing'):
            with self.assertRaises(FileNotFoundError):
                runner.required_environment()

    def test_foreign_backend_pair_refuses(self):
        pair = self.frontend / '.local/backend'
        pair.unlink()
        pair.symlink_to(self.root.parent, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'this source tree'):
            runner.required_environment()

    def test_direct_child_and_nested_process_use_exact_source_tree(self):
        suite = self.root / 'core/tests'
        suite.mkdir(parents=True)
        module = suite / 'test_pair.py'
        module.write_text('''import os, subprocess, sys, unittest
from pathlib import Path
from server.shared import profiles_host
class Pair(unittest.TestCase):
    def test_pair(self):
        root = Path(os.environ['CI_UI26_ROOT'])
        self.assertEqual(Path(profiles_host.__file__), root / 'server/shared/profiles_host.py')
        self.assertEqual((root / '.local/backend').resolve(), Path(__file__).resolve().parents[2])
        child = subprocess.check_output([sys.executable, '-c',
            'from server.shared import profiles_host; print(profiles_host.__file__)'], text=True)
        self.assertEqual(Path(child.strip()), Path(profiles_host.__file__))
''')
        # Exercise --child's setup without main() supplying an environment first.
        code = '''import importlib.util, pathlib, sys
spec = importlib.util.spec_from_file_location('runner', sys.argv[1])
r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
r.ROOT = pathlib.Path(sys.argv[2]); r._run_one('core/tests', sys.argv[3])
'''
        out = self.root / 'counts.json'
        proc = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPT), str(self.root), str(out)],
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='/old/ui'),
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(out.read_text()),
                         dict(collected=1, run=1, failed=0, skipped=[]))

    def test_independent_suite_needs_no_frontend_or_generated_link(self):
        with patch.object(runner, 'ROOT', self.root / 'without-frontend'):
            for suite in ('engineering/parallel_control/tests',
                          'engineering/parallel_control/tests/test_cli.py',
                          str(self.root / 'temporary-runner-fixture')):
                with self.subTest(suite=suite):
                    env = runner.required_environment(suite)
                    self.assertEqual(env['PYTHONPATH'].split(os.pathsep),
                                     [str(runner.ROOT), str(runner.ROOT / 'core')])

    def test_independent_main_and_direct_child_run_without_ui(self):
        root = self.root / 'independent'
        script = root / '.github/scripts/run_required_tests.py'
        script.parent.mkdir(parents=True)
        script.write_text(SCRIPT.read_text())
        suite = root / 'engineering/parallel_control/tests'
        suite.mkdir(parents=True)
        (suite / 'test_independent.py').write_text(
            'import unittest\nclass Independent(unittest.TestCase):\n'
            '    def test_ok(self): self.assertTrue(True)\n')
        out = root / 'counts.json'
        selection = 'engineering/parallel_control/tests'
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        for args in ([selection], ['--child', selection, str(out)]):
            with self.subTest(args=args):
                proc = subprocess.run([sys.executable, '-B', str(script), *args],
                                      cwd=root, env=env, capture_output=True,
                                      text=True, timeout=15)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn('Ran 1 test', proc.stderr)
                self.assertFalse((root / 'frontend').exists())
        self.assertEqual(json.loads(out.read_text()),
                         dict(collected=1, run=1, failed=0, skipped=[]))

    def test_core_selections_and_full_default_refuse_unpaired_source(self):
        (self.frontend / '.local/backend').unlink()
        stale = {name: '/old/ui' for name in (
            'CI_UI26_ROOT', 'UI26_LAB_ROOT', 'UI26_U13_ROOT', 'UI26_I0_ROOT')}
        with patch.dict(os.environ, stale):
            for suite in (None, 'core', 'core/tests', 'core/tests/test_ui26_routines_guard.py',
                          str(self.root / 'core/tests/test_ui26_gu_actions.py')):
                with self.subTest(suite=suite):
                    with self.assertRaisesRegex(ValueError, 'this source tree'):
                        runner.required_environment(suite)

    def test_actual_workflow_pair_step_checks_exact_backend(self):
        workflow = SCRIPT.parents[1] / 'workflows/convergence-tests.yml'
        text = workflow.read_text()
        block = text.split('      - name: Pair canonical frontend tests', 1)[1].split('      - uses:', 1)[0]
        commands = block.split('        run: |\n', 1)[1]
        commands = '\n'.join(line[10:] for line in commands.splitlines())
        env = dict(os.environ, GITHUB_WORKSPACE=str(self.root))
        for _ in range(2):
            proc = subprocess.run(['bash', '-euc', commands], env=env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        pair = self.frontend / '.local/backend'
        pair.unlink()
        proc = subprocess.run(['bash', '-euc', commands], env=env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(pair.resolve(), self.root)
        pair.unlink()
        pair.symlink_to(self.root.parent, target_is_directory=True)
        proc = subprocess.run(['bash', '-euc', commands], env=env, capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(pair.resolve(), self.root.parent)
        self.assertNotIn('mimi-ui-integration-lab', text)
        self.assertNotIn('.local/ui26-ci', text)


if __name__ == '__main__':
    unittest.main()
