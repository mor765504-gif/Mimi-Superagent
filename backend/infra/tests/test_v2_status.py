"""Task C: offline health/telemetry checks; no real service or API is contacted."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
GOOD = {'status': 'ok', 'database': 'ok', 'query_database': 'ok'}

# Only pure text/file utilities are real. Every host/service/network observer is
# stubbed; PATH has no fallback to system tools. The absolute report command is
# redirected in the temporary script copy, including when testing the old code.
STUB = r'''import json, os, pathlib, subprocess, sys
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
if name == 'curl':
    pathlib.Path(os.environ['CURL_ARGS']).write_text(json.dumps(args))
    for flag in ('--output', '-o'):
        if flag in args:
            pathlib.Path(args[args.index(flag) + 1]).write_text(os.environ['BODY'])
            break
    print(os.environ['METRICS'])
    if os.environ.get('CURL_RC') != '0':
        print('DUMMY_PRIVATE_ERROR 192.0.2.99 password=TEST_ONLY', file=sys.stderr)
    sys.exit(int(os.environ['CURL_RC']))
elif name == 'timeout':
    sys.exit(subprocess.run(args[1:]).returncode)
elif name == 'openssl':
    sys.exit(int(os.environ.get('REALITY_RC', '0')))
elif name == 'systemctl':
    print('active' if args[0] == 'is-active' else '2026-09-20 00:00:00 UTC')
elif name == 'journalctl':
    print(os.environ['PREVIOUS' if '--until' in args else 'RECENT'])
    sys.exit(int(os.environ.get('JOURNAL_RC', '0')))
elif name == 'date':
    print('1000')
elif name == 'df':
    print('Filesystem Size Used Avail Use% Mounted\nDUMMY 10G 1G 9G 10% /')
elif name == 'runcaihub-traffic':
    print('Traffic: UNKNOWN (DUMMY unconfigured source)')
elif name not in ('ss', 'ufw'):
    raise AssertionError('unapproved system command')
'''


class StatusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.bin = self.base / 'bin'
        self.bin.mkdir()
        for name in ('awk', 'sed', 'sort', 'grep', 'cut', 'mktemp', 'rm', 'tail'):
            (self.bin / name).symlink_to(shutil.which(name))
        (self.bin / 'python3').symlink_to(sys.executable)
        for name in ('curl', 'timeout', 'openssl', 'systemctl', 'journalctl',
                     'date', 'df', 'ss', 'ufw', 'runcaihub-traffic'):
            path = self.bin / name
            path.write_text('#!' + sys.executable + '\n' + STUB)
            path.chmod(0o755)
        source = (ROOT / 'scripts/status.sh').read_text()
        source = source.replace('/usr/local/bin/runcaihub-traffic', str(self.bin / 'runcaihub-traffic'))
        source = '\n'.join('CERTDIR=' + str(self.base / 'no-cert') if line.startswith('CERTDIR=') else line
                           for line in source.splitlines())
        self.script = self.base / 'status.sh'
        self.script.write_text(source)
        self.env = dict(os.environ, PATH=str(self.bin), TMPDIR=str(self.base),
                        CURL_ARGS=str(self.base / 'args.json'), BODY=json.dumps(GOOD),
                        METRICS='200 0.01 0.02 0.03 0', CURL_RC='0', RECENT='', PREVIOUS='')

    def run_status(self, **env):
        result = subprocess.run(['/bin/bash', str(self.script)], env=dict(self.env, **env),
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        return result.stdout

    def test_success_requires_verified_transport_and_application(self):
        out = self.run_status()
        for text in ('DNS: PASS', 'TCP connect: PASS', 'TLS verify: PASS',
                     'HTTP status: 200', 'AssistHub application health: HEALTHY'):
            self.assertIn(text, out)

    def test_curl_uses_trust_and_both_timeouts_without_user_config(self):
        self.run_status()
        args = json.loads((self.base / 'args.json').read_text())
        self.assertNotIn('-k', args)
        self.assertNotIn('--insecure', args)
        self.assertEqual(args[0], '--disable')
        for flag in ('--connect-timeout', '--max-time'):
            self.assertGreater(float(args[args.index(flag) + 1]), 0)
        self.assertEqual(args[args.index('--noproxy') + 1], '*')

    def test_tls_failure_cannot_be_healthy_even_with_good_body(self):
        out = self.run_status(CURL_RC='60', METRICS='000 0.01 0.02 0 20')
        self.assertIn('TLS verify: FAIL', out)
        self.assertNotIn('application health: HEALTHY', out)
        self.assertNotIn('DUMMY_PRIVATE_ERROR', out)

    def test_dns_failure_leaves_downstream_unknown(self):
        out = self.run_status(CURL_RC='6', METRICS='000 0 0 0 0')
        self.assertIn('DNS: FAIL', out)
        self.assertIn('TCP connect: UNKNOWN', out)
        self.assertIn('TLS verify: UNKNOWN', out)

    def test_tcp_failure_leaves_tls_unknown(self):
        out = self.run_status(CURL_RC='7', METRICS='000 0.01 0 0 0')
        self.assertIn('DNS: PASS', out)
        self.assertIn('TCP connect: FAIL', out)
        self.assertIn('TLS verify: UNKNOWN', out)

    def test_timeout_after_tls_is_not_application_health(self):
        out = self.run_status(CURL_RC='28', METRICS='200 0.01 0.02 0.03 0')
        self.assertNotIn('application health: HEALTHY', out)

    def test_http_500_cannot_be_healthy(self):
        out = self.run_status(METRICS='500 0.01 0.02 0.03 0')
        self.assertIn('HTTP status: 500', out)
        self.assertNotIn('application health: HEALTHY', out)

    def test_application_requires_all_three_explicit_ok_fields(self):
        for body in ({}, [], {'status': 'ok'}, dict(GOOD, status='degraded'),
                     dict(GOOD, database='error'), dict(GOOD, query_database='error'),
                     dict(GOOD, database=True), '<html>not JSON</html>'):
            with self.subTest(body=body):
                out = self.run_status(BODY=body if isinstance(body, str) else json.dumps(body))
                self.assertIn('AssistHub application health: FAIL', out)

    def test_reality_failure_is_not_authenticated_user_failure(self):
        out = self.run_status(REALITY_RC='1')
        self.assertIn('REALITY handshake-target check: UNKNOWN', out)
        self.assertIn('REALITY user proxy: NOT TESTED', out)
        self.assertIn('AssistHub application health: HEALTHY', out)

    def test_reality_success_is_still_not_authenticated(self):
        out = self.run_status()
        self.assertIn('REALITY handshake-target check: PASS', out)
        self.assertIn('REALITY user proxy: NOT TESTED', out)
        self.assertNotIn('REALITY user proxy: HEALTHY', out)

    def test_invalid_connections_are_counted_separately_with_trend(self):
        invalid = 'ERROR REALITY: processed invalid connection from 192.0.2.99'
        out = self.run_status(RECENT='\n'.join([invalid] * 4 + ['ERROR unrelated failure']), PREVIOUS=invalid)
        self.assertIn('invalid connections: recent_5m=4 previous_5m=1 delta=+3 trend=UP', out)
        self.assertIn('other error/fatal: recent_5m=1', out)
        self.assertIn('investigation signal', out)

    def test_log_details_are_redacted_including_addresses_urls_and_secrets(self):
        secret = ('ERROR 192.0.2.99 2001:db8::99 uuid=TEST_ONLY_UUID '
                  'password=TEST_ONLY_PASSWORD https://example.invalid/TEST_ONLY_SUB '
                  'Authorization: Bearer TEST_ONLY_TOKEN')
        out = self.run_status(RECENT=secret)
        self.assertIn('other error/fatal: recent_5m=1', out)
        for value in ('192.0.2.99', '2001:db8::99', 'TEST_ONLY_', 'example.invalid'):
            self.assertNotIn(value, out)
        self.assertIn('redacted', out)

    def test_unreadable_journal_is_unknown_not_zero_errors(self):
        out = self.run_status(JOURNAL_RC='1')
        self.assertIn('sing-box logs: UNKNOWN', out)
        self.assertNotIn('recent_5m=0', out)


class TrafficTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        spec = importlib.util.spec_from_file_location('task_c_traffic', ROOT / 'scripts/traffic.py')
        self.traffic = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.traffic)
        self.traffic.STATE = str(self.base / 'state.json')
        self.traffic.NAMES = str(self.base / 'names.json')
        guard = mock.patch.object(self.traffic.urllib.request, 'urlopen',
                                  side_effect=AssertionError('real network forbidden'))
        guard.start()
        self.addCleanup(guard.stop)
        clock = mock.patch.object(self.traffic.time, 'time', return_value=1000)
        clock.start()
        self.addCleanup(clock.stop)

    def seed(self, **fields):
        st = dict(by_ip={}, grand=0, samples=1, started=900, updated=1000, last_poll_ok=True)
        st.update(fields)
        Path(self.traffic.STATE).write_text(json.dumps(st))

    def report(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.traffic.report()
        return out.getvalue()

    def poll(self, payload=None, error=None):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(payload).encode()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(self.traffic.urllib.request, 'urlopen', return_value=response, side_effect=error), \
             mock.patch.object(self.traffic.time, 'sleep', side_effect=StopIteration), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(StopIteration):
                self.traffic.serve()
        return out.getvalue() + err.getvalue()

    def test_missing_state_is_unknown_without_valid_zero(self):
        out = self.report()
        self.assertIn('Traffic: UNKNOWN', out)
        self.assertNotIn('current valid zero', out)
        self.assertNotIn('0.00 GB', out)

    def test_unreadable_or_malformed_state_is_unknown(self):
        for value in ('not json', '[]', '{"by_ip": null}', '{"grand": "bad"}'):
            with self.subTest(value=value):
                Path(self.traffic.STATE).write_text(value)
                self.assertIn('Traffic: UNKNOWN', self.report())

    def test_old_sample_is_stale_and_totals_are_historical(self):
        self.seed(updated=939, grand=3 * 1024 ** 3)
        out = self.report()
        self.assertIn('Traffic: STALE', out)
        self.assertIn('historical / last known', out)
        self.assertIn('3.00 GB', out)

    def test_failed_recent_poll_is_unknown_with_historical_counters(self):
        self.seed(last_poll_ok=False, grand=1024 ** 3)
        out = self.report()
        self.assertIn('Traffic: UNKNOWN', out)
        self.assertIn('historical / last known', out)
        self.assertIn('1.00 GB', out)

    def test_stale_takes_priority_over_failed_poll(self):
        self.seed(updated=939, last_poll_ok=False)
        self.assertIn('Traffic: STALE', self.report())

    def test_future_or_invalid_timestamp_is_not_fresh(self):
        for stamp in (1001, None, 'bad', float('nan'), float('inf'), -1):
            with self.subTest(stamp=stamp):
                self.seed(updated=stamp)
                self.assertIn('Traffic: UNKNOWN', self.report())

    def test_exactly_sixty_seconds_is_fresh_zero(self):
        self.seed(updated=940)
        out = self.report()
        self.assertIn('Traffic: HEALTHY', out)
        self.assertIn('current valid zero', out)
        self.assertIn('0.00 GB', out)
        self.assertIn('按 source IP 估计', out)
        self.assertNotIn('按用户归属', out)

    def test_no_successful_sample_overrides_recent_timestamp(self):
        self.seed(samples=0)
        self.assertIn('Traffic: UNKNOWN', self.report())

    def test_legacy_sample_without_poll_flag_is_not_claimed_healthy(self):
        self.seed()
        data = self.traffic.load()
        del data['last_poll_ok']
        Path(self.traffic.STATE).write_text(json.dumps(data))
        self.assertIn('Traffic: UNKNOWN', self.report())

    def test_repeated_api_failure_is_persisted_and_redacted(self):
        for _ in range(2):
            log = self.poll(error=OSError('TEST_ONLY_SECRET 192.0.2.99 https://example.invalid/private'))
            self.assertNotIn('TEST_ONLY_SECRET', log)
            self.assertNotIn('192.0.2.99', log)
        self.assertFalse(self.traffic.load().get('last_poll_ok', True))
        self.assertIn('Traffic: UNKNOWN', self.report())

    def test_failed_poll_preserves_success_time_and_totals_then_ages(self):
        self.seed(grand=1024 ** 3, by_ip={'192.0.2.1': 25})
        self.poll(error=OSError('DUMMY'))
        saved = self.traffic.load()
        self.assertFalse(saved.get('last_poll_ok', True))
        self.assertEqual((saved['updated'], saved['grand'], saved['by_ip']['192.0.2.1']),
                         (1000, 1024 ** 3, 25))
        self.assertIn('Traffic: UNKNOWN', self.report())
        with mock.patch.object(self.traffic.time, 'time', return_value=1061):
            self.assertIn('Traffic: STALE', self.report())

    def test_successful_zero_poll_recovers_health(self):
        self.seed(updated=900, last_poll_ok=False)
        self.poll({'connections': [], 'downloadTotal': 0, 'uploadTotal': 0})
        saved = self.traffic.load()
        self.assertTrue(saved['last_poll_ok'])
        self.assertEqual(saved['updated'], 1000)
        self.assertEqual(saved['samples'], 2)
        self.assertIn('Traffic: HEALTHY', self.report())
        self.assertIn('current valid zero', self.report())

    def test_invalid_api_payloads_cannot_refresh_or_zero_historical_totals(self):
        for payload in ({}, [], {'connections': []},
                        {'connections': [], 'downloadTotal': -1, 'uploadTotal': 0},
                        {'connections': [], 'downloadTotal': True, 'uploadTotal': 0},
                        {'connections': [], 'downloadTotal': 'oops', 'uploadTotal': 0},
                        {'connections': 'bad', 'downloadTotal': 0, 'uploadTotal': 0},
                        {'connections': [{}], 'downloadTotal': 0, 'uploadTotal': 0}):
            with self.subTest(payload=payload):
                self.seed(grand=42, updated=990)
                self.poll(payload)
                saved = self.traffic.load()
                self.assertEqual((saved['grand'], saved['updated'], saved['samples']), (42, 990, 1))
                self.assertIn('Traffic: UNKNOWN', self.report())

    def test_success_records_source_ip_estimate_and_totals(self):
        self.poll({'connections': [{'id': 'DUMMY', 'metadata': {'sourceIP': '192.0.2.1'},
                                   'upload': 10, 'download': 20}],
                   'downloadTotal': 80, 'uploadTotal': 20})
        data = self.traffic.load()
        self.assertEqual(data['grand'], 100)
        self.assertEqual(data['by_ip'], {'192.0.2.1': 30})
        self.assertIn('按 source IP 估计', self.report())


if __name__ == '__main__':
    unittest.main()
