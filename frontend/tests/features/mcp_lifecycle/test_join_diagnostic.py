"""The CI summary must never copy arbitrary child output or exception data."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location('mcp_checker', ROOT / 'tools/check_mcp_lifecycle.py')
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class JoinDiagnosticTests(unittest.TestCase):
    def test_fixed_assertion_mapping_covers_join_checks(self):
        source = (ROOT/'frontend/tests/features/mcp_lifecycle/join-browser.mjs').read_text()
        mapping = json.loads(re.search(r'const assertionCodes = (\{[^\n]+\});', source).group(1))
        messages = set(re.findall(r"throw Error\('([^']*)'\)", source))
        self.assertEqual(set(mapping), messages)
        self.assertEqual(set(mapping.values()), {f'ASSERT_{i:02d}' for i in range(1, 32)})

    def test_accepts_only_exact_allowlisted_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'join.log'
            invalid = [
                {'phase': 'https://SECRET', 'code': 'OTHER_ERROR', 'step': 1},
                {'phase': 'watch', 'code': 'SECRET', 'step': 1},
                {'phase': 'watch', 'code': 'OTHER_ERROR', 'step': True},
                {'phase': 'watch', 'code': 'OTHER_ERROR', 'step': 1001},
                {'phase': 'watch', 'code': 'OTHER_ERROR', 'step': 1, 'url': 'SECRET'},
                {'phase': [], 'code': 'OTHER_ERROR', 'step': 1},
            ]
            log.write_text(''.join('MCP_JOIN_DIAGNOSTIC ' + json.dumps(x) + '\n' for x in invalid))
            self.assertIsNone(checker.join_diagnostic(log))
            with log.open('a') as f:
                f.write('MCP_JOIN_DIAGNOSTIC {"phase":"watch","code":"ASSERT_31","step":4}\n')
            self.assertEqual(json.loads(checker.join_diagnostic(log)), {'phase':'watch','code':'ASSERT_31','step':4})

    def test_failure_summary_forwards_only_validated_fixed_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            child = "import sys;print('Error: SECRET_URL_AUTH_KEY');print('MCP_JOIN_DIAGNOSTIC {\\\"phase\\\":\\\"finance\\\",\\\"code\\\":\\\"ASSERT_11\\\",\\\"step\\\":3}');sys.exit(1)"
            capture = io.StringIO()
            with contextlib.redirect_stdout(capture):
                code = checker.run_stage('join', [sys.executable, '-c', child], 10, root=ROOT, env=os.environ.copy(), output=out)
            self.assertEqual(code, 1)
            summary = capture.getvalue()
            self.assertIn('join diagnostic: {"phase":"finance","code":"ASSERT_11","step":3}', summary)
            self.assertNotIn('SECRET_URL_AUTH_KEY', summary)
            self.assertIn('SECRET_URL_AUTH_KEY', (out/'join.log').read_text())

    def test_fixture_fallback_never_copies_exception_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp)/'join.log'
            log.write_text('subprocess.TimeoutExpired: SECRET_URL_AUTH_KEY\n')
            self.assertEqual(json.loads(checker.join_diagnostic(log)), {'phase':'fixture','code':'PYTHON_TIMEOUT','step':0})
            with log.open('a') as f:
                f.write('MCP_JOIN_DIAGNOSTIC {"phase":"chat","code":"TARGET_MISSING","step":2}\n')
            self.assertEqual(json.loads(checker.join_diagnostic(log)), {'phase':'chat','code':'TARGET_MISSING','step':2})

if __name__ == '__main__':
    unittest.main()
