"""Mechanical required-runner membership and native import-environment checks."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / '.github/scripts/run_required_tests.py'
TARGETS = ('test_provider_claude_artifact', 'test_provider_gemini_canvas',
           'test_x_acquisition', 'test_x_content', 'test_auxiliary_capture',
           'test_av_review_regressions', 'test_av_auxiliary')


def runner():
    spec = importlib.util.spec_from_file_location('required_link12', RUNNER)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from cases(test)
        else:
            yield test


class RequiredDiscoveryTests(unittest.TestCase):
    def test_accepted_leaf_modules_are_discovered_by_required_entries(self):
        module = runner()
        ids = []
        for target in TARGETS:
            suite = 'adapters/link_intake/tests/' + target + '.py'
            self.assertIn(suite, module.REQUIRED)
            collected = list(cases(module.discover_suite(suite)))
            self.assertTrue(collected)
            self.assertFalse(any(isinstance(test, unittest.loader._FailedTest) for test in collected))
            prefix = 'adapters.link_intake.tests.' + target + '.'
            # unittest also collects TestCase classes imported by a module;
            # preserve that existing behavior rather than filter its tests.
            self.assertTrue(any(test.id().startswith(prefix) for test in collected))
            ids.extend(test.id() for test in collected)
        self.assertEqual(len(ids), len(set(ids)))
    def test_required_native_import_is_enabled_even_when_parent_env_disables_it(self):
        # Fresh interpreter: the leaf's skipUnless is evaluated at import time.
        script = '''import importlib.util,json,pathlib
p=pathlib.Path('.github/scripts/run_required_tests.py')
s=importlib.util.spec_from_file_location('required_link12',p)
m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
env=m.required_environment()
def cases(suite):
 for t in suite:
  if hasattr(t,'_testMethodName'):yield t
  else:yield from cases(t)
suite=m.discover_suite('adapters/link_intake/tests/test_provider_claude_artifact.py')
t=next(t for t in cases(suite) if t._testMethodName=='test_native_core_adoption_readback_and_current_authority')
print(json.dumps({'env':env['LINK12_NATIVE_CORE'],'skip':bool(getattr(getattr(t,t._testMethodName),'__unittest_skip__',False)),
 'optional':m._allowed(t.id(),'native Core Unix socket requires LINK12_NATIVE_CORE=1 and socket permission')}))
'''
        result = subprocess.run([sys.executable, '-c', script], cwd=ROOT,
            env=dict(os.environ, LINK12_NATIVE_CORE='0', PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='core:.'),
            text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {'env': '1', 'skip': False, 'optional': False})
    def test_shared_integration_regressions_are_in_the_existing_required_suite(self):
        module = runner(); self.assertIn('adapters/tests', module.REQUIRED)
        ids = {test.id() for test in cases(module.discover_suite('adapters/tests'))}
        for name in ('test_link12_ai_rich_host', 'test_link12_fxembed_host', 'test_link12_social_host',
                     'test_link12_av_host', 'test_original_adopter', 'test_link12_required_discovery'):
            self.assertTrue(any(test.startswith('adapters.tests.' + name + '.') for test in ids), name)
    def test_workflow_and_child_path_force_native_environment(self):
        workflow = (ROOT / '.github/workflows/convergence-tests.yml').read_text()
        self.assertRegex(workflow, r'''LINK12_NATIVE_CORE:\s*['"]1['"]''')
        self.assertIn('python .github/scripts/run_required_tests.py', workflow)
        module = runner()
        with patch.dict(os.environ, {'LINK12_NATIVE_CORE': '0'}):
            self.assertEqual(module.required_environment()['LINK12_NATIVE_CORE'], '1')


if __name__ == '__main__':
    unittest.main()
