"""Required CI registration and runner gates, using isolated stdlib fixtures."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
SUITE = 'engineering/parallel_control/tests'
RUNNER = ROOT / '.github/scripts/run_required_tests.py'
spec = importlib.util.spec_from_file_location('required_runner', RUNNER)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class CIRegistrationTests(unittest.TestCase):
    def run_fixture(self, modules):
        with tempfile.TemporaryDirectory(prefix='parallel-ci-test-') as directory:
            for name, source in modules.items():
                (Path(directory) / name).write_text(source, encoding='utf-8')
            return subprocess.run(
                [sys.executable, str(RUNNER), directory], cwd=ROOT,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'),
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)

    def test_registration_preserves_existing_required_suites(self):
        legacy = [
            'core/tests', 'adapters/tests', 'adapters/intelligence/tests', 'adapters/agy_gateway/tests',
            'adapters/public_research/tests', 'adapters/p34_host/tests',
            'adapters/google_sources/tests', 'adapters/ebook_acquire/tests',
            'adapters/resources/tests', 'adapters/subscriptions/tests',
            'adapters/web_search/tests', 'adapters/flight_compare/tests',
            'adapters/secretary_school/tests', 'sre/tests',
        ]
        baseline = legacy + [SUITE]
        # Keep the original suites and their order without forbidding additions.
        self.assertEqual(runner.REQUIRED[:len(baseline)], baseline)
        self.assertEqual(len(runner.REQUIRED), len(set(runner.REQUIRED)))
        for name in (
            'test_provider_claude_artifact', 'test_provider_gemini_canvas',
            'test_x_acquisition', 'test_x_content', 'test_auxiliary_capture',
            'test_av_review_regressions', 'test_av_auxiliary',
        ):
            with self.subTest(link12_module=name):
                self.assertIn('adapters/link_intake/tests/' + name + '.py',
                              runner.REQUIRED)

    def test_registered_suite_collects_real_tests(self):
        tests = unittest.TestLoader().discover(str(ROOT / SUITE))
        self.assertGreater(tests.countTestCases(), 0)
        def ids(suite):
            for test in suite:
                if isinstance(test, unittest.TestSuite):
                    yield from ids(test)
                else:
                    yield test.id()
        self.assertTrue(any('test_probe.ProbeTests.' in test for test in ids(tests)))

    def test_discovery_includes_future_test_modules(self):
        source = 'import unittest\nclass Tests(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n'
        result = self.run_fixture({'test_current.py': source, 'test_future.py': source})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Ran 2 tests', result.stderr)

    def test_zero_collection_fails(self):
        result = self.run_fixture({})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('collected 0 tests', result.stdout)

    def test_unallowed_skip_fails(self):
        result = self.run_fixture({'test_skip.py':
            'import unittest\nclass Tests(unittest.TestCase):\n'
            '    @unittest.skip("not an optional test")\n'
            '    def test_skip(self):\n        pass\n'})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('unexpected skip', result.stdout)

    def test_test_failure_fails(self):
        result = self.run_fixture({'test_failure.py':
            'import unittest\nclass Tests(unittest.TestCase):\n'
            '    def test_failure(self):\n        self.fail("synthetic failure")\n'})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('1 failed/errored', result.stdout)

    def test_optional_policy_requires_both_id_and_reason(self):
        for prefix, reason in runner.OPTIONAL:
            with self.subTest(prefix=prefix):
                test_id = prefix + 'test_fixture' if prefix.endswith('.') else prefix
                self.assertTrue(runner._allowed(test_id, reason))
                self.assertFalse(runner._allowed(test_id, 'not the allowed reason'))
                self.assertFalse(runner._allowed('test_unknown.Tests.test_skip', reason))


if __name__ == '__main__':
    unittest.main()
