"""GD checks: real git archives, record-only transports, synthetic DB objects."""
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
DEPLOY = ROOT / 'attendance' / 'deploy'
GIT = subprocess.check_output(['which', 'git'], text=True).strip()

# These commands only record calls. ssh never evaluates its command or stdin.
FAKE = r'''#!PYTHON
import json, os, pathlib, subprocess, sys, tarfile
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
payload = sys.stdin.read() if name == 'ssh' and 'bash -s' in args[-1] else ''
with open(os.environ['GD_LOG'], 'a') as f:
    f.write(json.dumps({'name': name, 'args': args, 'stdin': payload}) + '\n')
if name == 'git':
    if 'archive' in args and os.environ.get('GD_MISSING_FIXTURE'):
        with tarfile.open(fileobj=sys.stdout.buffer, mode='w|'):
            pass
        sys.exit(0)
    sys.exit(subprocess.call([os.environ['GD_REAL_GIT']] + args))
if name == 'scp':
    for arg in args:
        if arg.endswith('.tar') and pathlib.Path(arg).is_file():
            with tarfile.open(arg) as tf:
                pathlib.Path(os.environ['GD_MANIFEST']).write_text(json.dumps(tf.getnames()))
    sys.exit(int(os.environ.get('GD_SCP_RC', '0')))
if name == 'ssh':
    command = args[-1]
    if 'readlink' in command:
        p = pathlib.Path(os.environ['GD_READS'])
        count = int(p.read_text()) if p.exists() else 0
        p.write_text(str(count + 1))
        print('/synthetic/releases/' + ('changed' if count and os.environ.get('GD_CHANGED') else 'baseline'))
    elif 'mktemp' in command:
        print('/tmp/assisthub-gd.ABC123def456GHI7')
    elif 'bash -s' in command:
        # Simulate a remote failure without running shell, SQL or Python.
        sys.exit(int(os.environ.get('GD_RUN_RC', '0')))
    elif 'rm -rf' in command:
        sys.exit(int(os.environ.get('GD_CLEANUP_RC', '0')))
sys.exit(0)
'''


class ScriptIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='gd-fakes-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.bin = self.base / 'bin'
        self.bin.mkdir()
        for name in ('ssh', 'scp', 'psql', 'git'):
            path = self.bin / name
            path.write_text(FAKE.replace('#!PYTHON', '#!' + sys.executable))
            path.chmod(0o755)
        # Minimal environment: never inherit credentials, auth state or DB URLs.
        self.env = {
            'PATH': str(self.bin) + ':/usr/bin:/bin:/usr/sbin:/sbin',
            'LC_ALL': 'C', 'PYTHONDONTWRITEBYTECODE': '1',
            'ASSISTHUB_HOST': 'tester@fixture.invalid', 'ASSISTHUB_SSH_PORT': '2022',
            'ASSISTHUB_TEST_PGSERVICE': 'synthetic_test',
            'ASSISTHUB_TEST_PYTHON': '/synthetic/venv/bin/python',
            'GD_LOG': str(self.base / 'calls.jsonl'),
            'GD_MANIFEST': str(self.base / 'manifest.json'),
            'GD_READS': str(self.base / 'reads'), 'GD_REAL_GIT': GIT,
        }

    def calls(self, name=None):
        path = Path(self.env['GD_LOG'])
        calls = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [c for c in calls if name is None or c['name'] == name]

    def run_script(self, script='test-isolated.sh', args=None):
        if args is None:
            args = ['--authorized', str(ROOT)]
        return subprocess.run(['/bin/bash', str(DEPLOY / script), *args], cwd=ROOT,
                              env=self.env, input='', capture_output=True, text=True, timeout=20)

    def assert_no_connections(self):
        self.assertEqual(self.calls('ssh'), [])
        self.assertEqual(self.calls('scp'), [])
        self.assertEqual(self.calls('psql'), [])

    def test_deploy_requires_each_host_setting_before_ssh(self):
        for missing in ('ASSISTHUB_HOST', 'ASSISTHUB_SSH_PORT'):
            with self.subTest(missing=missing):
                value = self.env.pop(missing)
                result = self.run_script('deploy.sh', ['db-test'])
                self.env[missing] = value
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(missing, result.stderr)
                self.assert_no_connections()

    def test_deploy_release_remains_an_explicit_production_action(self):
        result = self.run_script('deploy.sh', ['api'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('systemctl restart assisthub-api', self.calls('ssh')[0]['args'][-1])
        source = (DEPLOY / 'deploy.sh').read_text()
        self.assertIn('release) release', source)
        self.assertIn('ln -sfn $REL', source)

    def test_moodle_runtime_copy_uses_explicit_host_port_and_preserves_paths(self):
        result=self.run_script('deploy.sh',['moodle'])
        self.assertEqual(result.returncode,0,result.stderr)
        call=self.calls('ssh')[0]
        self.assertEqual(call['args'][:4],['-p','2022','-o','BatchMode=yes'])
        self.assertEqual(call['args'][4],'tester@fixture.invalid')
        command=call['args'][-1]
        self.assertIn('gateway/contracts.mjs',command)
        self.assertIn('calendar.mjs',command)
        self.assertIn('current/moodle/$f $f',command)
        self.assertNotIn('tests/',command)
        self.assertNotIn('._',command)

    def test_isolated_requires_each_host_setting(self):
        for missing in ('ASSISTHUB_HOST', 'ASSISTHUB_SSH_PORT'):
            with self.subTest(missing=missing):
                value = self.env.pop(missing)
                result = self.run_script()
                self.env[missing] = value
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(missing, result.stderr)
                self.assert_no_connections()

    def test_authorization_required_before_any_connection(self):
        result = self.run_script(args=[str(ROOT)])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('--authorized', result.stderr)
        self.assert_no_connections()

    def test_test_service_and_interpreter_required(self):
        for missing in ('ASSISTHUB_TEST_PGSERVICE', 'ASSISTHUB_TEST_PYTHON'):
            with self.subTest(missing=missing):
                value = self.env.pop(missing)
                result = self.run_script()
                self.env[missing] = value
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(missing, result.stderr)
                self.assert_no_connections()

    def test_missing_archived_fixture_fails_before_psql_or_ssh(self):
        self.env['GD_MISSING_FIXTURE'] = '1'
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('moodle/fixtures/hash_fixture.json', result.stderr)
        self.assert_no_connections()

    def test_archive_contains_fixture_and_excludes_appledouble(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        names = json.loads(Path(self.env['GD_MANIFEST']).read_text())
        self.assertIn('moodle/fixtures/hash_fixture.json', names)
        self.assertFalse(any(part.startswith('._') for name in names for part in Path(name).parts))
        archive = next(c for c in self.calls('git') if 'archive' in c['args'])
        self.assertIn(':(glob,exclude)**/._*', archive['args'])
        self.assertIn(':(exclude)._*', archive['args'])

    def test_sequence_never_releases_restarts_or_runs_production_migration(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls('ssh')
        sequence = '\n'.join(c['args'][-1] + '\n' + c['stdin'] for c in calls)
        for forbidden in ('deploy.sh release', 'deploy.sh all', 'systemctl', 'systemd-run',
                          'ln -s', 'current.new', 'mv -T', '-m attendance migrate',
                          'neon-prod.env', 'search_path TO public'):
            self.assertNotIn(forbidden, sequence)
        remote = next(c['stdin'] for c in calls if 'bash -s' in c['args'][-1])
        self.assertIn('CREATE SCHEMA', remote)
        self.assertIn('DROP SCHEMA', remote)
        self.assertIn('search_path=', remote)
        self.assertIn('trap', remote)
        command = next(c['args'][-1] for c in calls if 'bash -s' in c['args'][-1])
        self.assertIn('attendance_gd_abc123def456ghi7', command)
        self.assertEqual(subprocess.run(['/bin/bash', '-n'], input=remote,
                                       capture_output=True, text=True).returncode, 0)
        self.assertEqual(sum('readlink' in c['args'][-1] for c in calls), 2)

    def test_failed_upload_still_cleans_and_never_runs_db_payload(self):
        self.env['GD_SCP_RC'] = '19'
        result = self.run_script()
        self.assertEqual(result.returncode, 19, result.stderr)
        calls = self.calls('ssh')
        self.assertFalse(any('bash -s' in c['args'][-1] for c in calls))
        self.assertTrue(any('rm -rf' in c['args'][-1] for c in calls))
        self.assertEqual(sum('readlink' in c['args'][-1] for c in calls), 2)

    def test_failed_cleanup_cannot_pass(self):
        self.env['GD_CLEANUP_RC'] = '1'
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('cleanup failed', result.stderr)

    def test_failure_still_cleans_temp_directory_and_checks_current(self):
        self.env['GD_RUN_RC'] = '17'
        result = self.run_script()
        self.assertEqual(result.returncode, 17, result.stderr)
        calls = self.calls('ssh')
        self.assertEqual(sum('readlink' in c['args'][-1] for c in calls), 2)
        self.assertTrue(any('rm -rf' in c['args'][-1] for c in calls))

    def test_changed_current_fails_even_when_fake_suite_succeeds(self):
        self.env['GD_CHANGED'] = '1'
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('current', result.stderr)

    def test_port_and_host_reject_shell_injection_before_ssh(self):
        for key, value in (('ASSISTHUB_SSH_PORT', '2022; echo unsafe'),
                           ('ASSISTHUB_HOST', 'tester@fixture.invalid; echo unsafe')):
            with self.subTest(key=key):
                old = self.env[key]
                self.env[key] = value
                result = self.run_script()
                self.env[key] = old
                self.assertNotEqual(result.returncode, 0)
                self.assert_no_connections()


class RunnerTests(unittest.TestCase):
    def runner(self):
        spec = importlib.util.spec_from_file_location('gd_runner', DEPLOY / 'tests' / 'isolated_runner.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_empty_and_skipped_suites_are_failures(self):
        runner = self.runner()
        self.assertNotEqual(runner.run_suite(unittest.TestSuite(), io.StringIO()), 0)
        class Skipped(unittest.TestCase):
            @unittest.skip('synthetic skip')
            def test_skip(self):
                pass
        self.assertNotEqual(runner.run_suite(unittest.defaultTestLoader.loadTestsFromTestCase(Skipped), io.StringIO()), 0)

    def test_passing_and_failing_suites_report_actual_counts(self):
        runner = self.runner()
        class Case(unittest.TestCase):
            def test_pass(self):
                self.assertTrue(True)
        output = io.StringIO()
        self.assertEqual(runner.run_suite(unittest.defaultTestLoader.loadTestsFromTestCase(Case), output), 0)
        self.assertIn('Ran 1 test', output.getvalue())
        class Failure(unittest.TestCase):
            def test_fail(self):
                self.fail('synthetic failure')
        self.assertNotEqual(runner.run_suite(unittest.defaultTestLoader.loadTestsFromTestCase(Failure), io.StringIO()), 0)

    def test_legacy_db_suite_uses_single_schema_and_rollback_cleanup(self):
        runner = self.runner()
        statements = []
        class Conn:
            def execute(self, sql):
                statements.append(sql)
                return self
            def rollback(self):
                statements.append('ROLLBACK')
            def close(self):
                statements.append('CLOSE')
        class PipelineDatabaseTests(unittest.TestCase):
            def setUp(self):
                raise AssertionError('original creates another schema')
            def tearDown(self):
                raise AssertionError('original drops another schema')
            def test_db(self):
                self.assertEqual(self.schema, 'attendance_gd_abc123')
        PipelineDatabaseTests.__module__ = 'test_database'
        module = types.ModuleType('test_database')
        module.MIGRATIONS = [self.synthetic_migration()]
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(PipelineDatabaseTests)
        with mock.patch.dict(sys.modules, {'test_database': module}):
            runner.bind_database_suite(suite, 'attendance_gd_abc123', lambda: Conn())
            self.assertEqual(runner.run_suite(suite, io.StringIO()), 0)
        self.assertEqual(statements, ['BEGIN', 'SET LOCAL search_path TO attendance_gd_abc123',
                                      'CREATE TABLE synthetic_fixture (id int);', 'ROLLBACK', 'CLOSE'])

    @staticmethod
    def synthetic_migration():
        return types.SimpleNamespace(read_text=lambda: 'CREATE TABLE synthetic_fixture (id int);')

    def test_failed_migration_still_rolls_back_and_closes(self):
        runner = self.runner()
        statements = []
        class Conn:
            def execute(self, sql):
                statements.append(sql)
                if sql.startswith('CREATE TABLE'):
                    raise RuntimeError('synthetic setup failure')
            def rollback(self):
                statements.append('ROLLBACK')
            def close(self):
                statements.append('CLOSE')
        class PipelineDatabaseTests(unittest.TestCase):
            def test_never_runs(self):
                raise AssertionError('failed setup must not run the body')
        PipelineDatabaseTests.__module__ = 'test_database'
        module = types.ModuleType('test_database')
        module.MIGRATIONS = [self.synthetic_migration()]
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(PipelineDatabaseTests)
        with mock.patch.dict(sys.modules, {'test_database': module}):
            runner.bind_database_suite(suite, 'attendance_gd_abc123', lambda: Conn())
            self.assertNotEqual(runner.run_suite(suite, io.StringIO()), 0)
        self.assertEqual(statements[-2:], ['ROLLBACK', 'CLOSE'])

    def test_invalid_schema_rejected_without_connecting(self):
        runner = self.runner()
        for schema in ('public', 'attendance_gd_x;DROP SCHEMA public', 'attendance_gd_', 'attendance_gd_UPPER'):
            with self.subTest(schema=schema), self.assertRaises(ValueError):
                runner.bind_database_suite(unittest.TestSuite(), schema, lambda: self.fail('connected'))


if __name__ == '__main__':
    unittest.main()
