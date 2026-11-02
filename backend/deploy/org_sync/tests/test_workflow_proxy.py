"""Verify the actual pre-checkout proxy bootstrap without changing host settings."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import textwrap
import unittest
from unittest.mock import patch


WORKFLOW = Path(__file__).resolve().parents[3] / '.github/workflows/org-sync.yml'
SETTINGS = 'HTTPSEnable : 1\nHTTPSProxy : 127.0.0.1\nHTTPSPort : 7897\n'


def bootstrap(text):
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "python3 - <<'PYTHON'"), None)
    if start is None:
        raise AssertionError('Sync job has no pre-checkout system proxy bootstrap')
    end = next(i for i in range(start + 1, len(lines)) if lines[i].strip() == 'PYTHON')
    return compile(textwrap.dedent('\n'.join(lines[start + 1:end])), 'workflow-proxy', 'exec')


class WorkflowProxyTests(unittest.TestCase):
    def run_bootstrap(self, settings=SETTINGS, existing=None, unreachable=False):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'job-env'
            with patch.dict(os.environ, {'GITHUB_ENV': str(output), **(existing or {})}, clear=True), \
                 patch('subprocess.check_output', return_value=settings) as read, \
                 patch('socket.create_connection', side_effect=OSError('unreachable') if unreachable else None), \
                 contextlib.redirect_stdout(io.StringIO()):
                exec(bootstrap(WORKFLOW.read_text()), {})
            return output.read_text() if output.exists() else '', read.call_count

    def test_configured_proxy_is_job_local_and_precedes_checkout(self):
        output, reads = self.run_bootstrap()
        self.assertEqual(reads, 1)
        self.assertEqual(output.splitlines(), [name + '=http://127.0.0.1:7897' for name in
                                               ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy')])
        text = WORKFLOW.read_text()
        self.assertLess(text.index('Use the existing macOS system proxy'), text.index('Check out source main'))

    def test_disabled_system_proxy_keeps_direct_mode(self):
        self.assertEqual(self.run_bootstrap('HTTPSEnable : 0')[0], '')

    def test_existing_job_proxy_is_preserved_without_reading_system_settings(self):
        self.assertEqual(self.run_bootstrap(existing={'HTTPS_PROXY': 'http://existing.invalid:1234'}), ('', 0))
        self.assertEqual(self.run_bootstrap(existing={'https_proxy': 'http://existing.invalid:1234'}), ('', 0))

    def test_nonlocal_proxy_is_not_implicitly_adopted(self):
        with self.assertRaises(SystemExit):
            self.run_bootstrap(SETTINGS.replace('127.0.0.1', 'other.invalid'))

    def test_invalid_port_is_rejected(self):
        for port in ('0', '70000', 'not-a-port'):
            with self.subTest(port=port), self.assertRaises(SystemExit):
                self.run_bootstrap(SETTINGS.replace('7897', port))

    def test_unreachable_configured_proxy_stops_before_checkout(self):
        with self.assertRaises(OSError):
            self.run_bootstrap(unreachable=True)
