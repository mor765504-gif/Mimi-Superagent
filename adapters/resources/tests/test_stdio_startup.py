import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
MODULES = {'public-research': 'adapters.public_research.mcp_server',
           'ebook-acquire': 'adapters.ebook_acquire.mcp_server'}


class StdioStartupTests(unittest.TestCase):
    def run_process(self, args, messages=(), extra_env=None):
        env = {'PATH': os.defpath, 'PYTHONPATH': str(ROOT / 'core') + os.pathsep + str(ROOT),
               'PYTHONDONTWRITEBYTECODE': '1'}
        env.update(extra_env or {})
        return subprocess.run([sys.executable, *args], cwd=ROOT, env=env,
            input=''.join(json.dumps(m) + '\n' for m in messages), text=True,
            capture_output=True, timeout=15)

    def test_bare_modules_fail_explicitly_instead_of_silently_exiting(self):
        for module in MODULES.values():
            with self.subTest(module=module):
                result = self.run_process(['-m', module])
                self.assertNotEqual(0, result.returncode)
                self.assertIn('host_bootstrap_required', result.stderr)
                self.assertEqual('', result.stdout)

    def test_launcher_real_initialize_list_and_forged_ingress_are_closed(self):
        messages = [{'id': 1, 'method': 'initialize'}, {'method': 'notifications/initialized'},
                    {'id': 2, 'method': 'tools/list'}]
        with tempfile.TemporaryDirectory() as root:
            envfile = Path(root) / 'luna.env'
            envfile.write_text('LUNA_PROVIDER=openrouter\nLUNA_MODEL=fixture/model\nOPENROUTER_API_KEY=synthetic-key\n')
            envfile.chmod(0o640)
            for server, factory, scope, operation, arguments, expected in (
                ('public-research', 'research', 'secretary', 'research_public', {'question': 'q'},
                 {'research_public', 'inspect_github', 'get_research_result'}),
                ('public-research', 'research', 'frugal', 'research_public', {'question': 'q'},
                 {'research_public', 'inspect_github', 'get_research_result'}),
                ('ebook-acquire', 'ebooks', 'frugal', 'find_ebooks', {'query': {'title': 'q'}},
                 {'find_ebooks', 'get_ebook_request', 'acquire_ebook', 'deliver_ebook'}),
            ):
                with self.subTest(server=server, scope=scope):
                    forged = {'id': 'not-authentication', 'method': 'tools/call', 'request_key': 'forged',
                        'params': {'name': operation, 'arguments': arguments}}
                    filename = 'secretary-p3.fragment.yaml' if scope == 'secretary' else 'frugal-p34.fragment.yaml'
                    config = json.loads((ROOT / 'deploy/hermes/p34wire' / filename).read_text())
                    startup = config['mcp_servers'][server]
                    args = list(startup['args'])
                    for flag, value in (('--env-file', str(envfile)), ('--socket', 'unused'),
                        ('--host-path', str(ROOT)),
                        ('--bootstrap', 'adapters.resources.tests.bootstrap_fixture:' + factory)):
                        args[args.index(flag) + 1] = value
                    result = self.run_process(args, [*messages, forged],
                        {'P34_AMBIENT_SECRET': 'must-not-leak', 'AZURE_OPENAI_API_KEY': 'must-not-leak',
                         'HERMES_SESSION_MESSAGE_ID': 'must-not-become-ingress'})
                    self.assertEqual(0, result.returncode, result.stderr)
                    self.assertEqual('', result.stderr)
                    replies = [json.loads(line) for line in result.stdout.splitlines()]
                    self.assertEqual([1, 2, 'not-authentication'], [r['id'] for r in replies])
                    self.assertIn('serverInfo', replies[0]['result'])
                    self.assertEqual(expected, {t['name'] for t in replies[1]['result']['tools']})
                    self.assertEqual(-32602, replies[2]['error']['code'])
                    self.assertNotIn('synthetic-key', result.stdout + result.stderr)

    def test_missing_invalid_and_exceptional_bootstraps_fail_without_private_details(self):
        for factory, reason in (
            ('missing_p34_host:factory', 'host_bootstrap_unavailable'),
            ('adapters.resources.tests.bootstrap_fixture:invalid_binding', 'host_binding_invalid'),
            ('adapters.resources.tests.bootstrap_fixture:raises_private_error', 'host_bootstrap_failed'),
        ):
            result = self.run_process(['-m', MODULES['public-research'], '--bootstrap', factory,
                '--socket', 'unused', '--scope', 'secretary'], extra_env={
                'LUNA_PROVIDER': 'openrouter', 'LUNA_MODEL': 'fixture/model', 'OPENROUTER_API_KEY': 'synthetic-key'})
            self.assertNotEqual(0, result.returncode)
            self.assertIn(reason, result.stderr)
            self.assertEqual('', result.stdout)
            self.assertNotIn('PRIVATE', result.stderr)
            self.assertNotIn('synthetic-key', result.stderr)

    def test_missing_pdf_dependency_is_a_clear_subprocess_startup_error(self):
        result = self.run_process(['-S', '-m', MODULES['ebook-acquire'],
            '--bootstrap', 'missing_p34_host:factory', '--socket', 'unused', '--scope', 'frugal'])
        self.assertNotEqual(0, result.returncode)
        self.assertIn('missing pypdf==6.14.2', result.stderr)
        self.assertIn('requirements.txt', result.stderr)
        self.assertEqual('', result.stdout)

    def test_host_import_exceptions_are_sanitized(self):
        with tempfile.TemporaryDirectory() as root:
            module = Path(root) / 'crashing_host.py'
            for exception in ('ValueError', 'RuntimeError'):
                module.write_text(f'raise {exception}("DO-NOT-PRINT-PRIVATE-IMPORT-DETAILS")\n')
                result = self.run_process(['-m', MODULES['public-research'],
                    '--bootstrap', 'crashing_host:factory', '--socket', 'unused', '--scope', 'secretary'],
                    extra_env={'PYTHONPATH': str(ROOT / 'core') + os.pathsep + str(ROOT) + os.pathsep + root})
                self.assertNotEqual(0, result.returncode)
                self.assertIn('host_bootstrap_unavailable', result.stderr)
                self.assertNotIn('PRIVATE', result.stderr)
                self.assertNotIn('Traceback', result.stderr)
                self.assertEqual('', result.stdout)


if __name__ == '__main__':
    unittest.main()
