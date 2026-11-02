"""Regression checks exercise the real OS boundary and child reaping."""
import signal
import subprocess
import unittest
from unittest.mock import patch

from adapters.enterprise_finance import pdf_parser


class PDFResourceLimitsTests(unittest.TestCase):
    def run_child_case(self, code, timeout, expected):
        children = []
        real_popen = subprocess.Popen

        def capture(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            children.append(child)
            return child

        with patch.object(pdf_parser, '_WORKER_CODE', code), \
             patch.object(pdf_parser, 'MAX_WALL_SECONDS', timeout), \
             patch.object(pdf_parser.subprocess, 'Popen', side_effect=capture):
            with self.assertRaisesRegex(pdf_parser.PDFExtractionError, expected):
                pdf_parser.PDFFinancialParser().parse('d', 'r', pdf_parser.PDFSource(b'%PDF-test', (1,)))
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].returncode)
        return children[0].returncode

    def test_wall_timeout_kills_and_reaps_child(self):
        code = 'import sys,time; sys.stdin.buffer.read(); time.sleep(60)'
        self.assertEqual(self.run_child_case(code, 0.3, 'execution timeout'), -signal.SIGKILL)

    def test_cpu_limit_kills_and_reaps_busy_child(self):
        code = ("import json,sys; sys.path[:0]=json.loads(sys.argv[1]); "
                "from adapters.enterprise_finance.pdf_parser import _set_cpu_limit; "
                "sys.stdin.buffer.read(); _set_cpu_limit(1); exec('while True: pass')")
        self.assertIn(self.run_child_case(code, 8, 'exceeded resource limit'),
                      (-signal.SIGKILL, -signal.SIGXCPU))


if __name__ == '__main__':
    unittest.main()
