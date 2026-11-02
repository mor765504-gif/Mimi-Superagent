"""Offline tests for the network performance log. No network, journal or real config is touched."""
import datetime
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import subprocess

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('netlog', ROOT / 'scripts' / 'netlog.py')
netlog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(netlog)

JOURNAL = '''+0800 2026-09-26 12:50:30 INFO [111 0ms] inbound/vless[reality-in]: [u1-ai] inbound connection to claude.ai:443
+0800 2026-09-26 12:50:30 INFO [111 0ms] outbound/http[KR_TEST]: outbound connection to claude.ai:443
+0800 2026-09-26 12:50:31 INFO [112 0ms] inbound/vless[reality-in]: [u1] inbound connection to www.google.com:443
+0800 2026-09-26 12:50:31 INFO [113 0ms] inbound/shadowsocks[kr-test-in]: [u2] inbound connection to chatgpt.com:443
+0800 2026-09-26 12:50:32 \x1b[31mERROR\x1b[0m [114 1m0s] inbound/vless[reality-in]: process connection from 1.2.3.4:5: mux connection closed: read frame header: EOF
+0800 2026-09-26 12:50:33 ERROR [115 5.9s] connection: open connection to 5.6.7.8:443 using outbound/direct[direct]: dial tcp 5.6.7.8:443: i/o timeout
+0800 2026-09-26 12:50:34 ERROR [116 4.8s] inbound/vless[reality-in]: process connection from 1.2.3.4:6: TLS handshake: REALITY: processed invalid connection
+0800 2026-09-26 12:50:35 ERROR [117 0ms] inbound/shadowsocks[kr-test-in]: process connection from 9.9.9.9:1: shadowsocks: serve TCP from 9.9.9.9:1 salt not unique
+0800 2026-09-26 12:50:36 ERROR [118 0ms] inbound/shadowsocks[kr-test-in]: process connection from 9.9.9.9:2: shadowsocks: serve TCP from 9.9.9.9:2 bad header
+0800 2026-09-26 12:50:37 ERROR [119 2s] connection: open connection to claude.ai:443 using outbound/http[KR_TEST]: EOF
+0800 2026-09-26 12:50:38 WARN [120 0ms] router: something unusual
'''


class ParseTests(unittest.TestCase):
    def test_curl_timings_in_milliseconds(self):
        self.assertEqual(netlog.parse_curl('0.193990 1.331143 1.596202 1.596345 200'),
                         {'connect_ms': 194, 'tls_ms': 1331, 'ttfb_ms': 1596,
                          'total_ms': 1596, 'http': 200, 'ok': True})

    def test_curl_failure_is_recorded_not_raised(self):
        self.assertEqual(netlog.parse_curl('0.000000 0.000000 0.000000 15.001 000')['ok'], False)
        self.assertEqual(netlog.parse_curl(''), {'ok': False})

    def test_curl_distinguishes_proxy_connect_from_target_status(self):
        refused = netlog.parse_curl('0.1 0 0 0.2 000 429', 56, via_proxy=True)
        self.assertEqual(refused['failure'], 'proxy.http_429')
        self.assertEqual(refused['http'], 0)
        self.assertFalse(refused['ok'])
        for code in (401, 403, 429):
            with self.subTest(code=code):
                result = netlog.parse_curl(f'0.1 0.2 0.3 0.4 {code} 200', 0, via_proxy=True)
                self.assertEqual(result['failure'], f'target.http_{code}')
                self.assertFalse(result['ok'])
        direct = netlog.parse_curl('0.1 0.2 0.3 0.4 403 000', 0)
        self.assertEqual(direct['failure'], 'target.http_403')

    def test_curl_missing_connect_evidence_does_not_identify_target(self):
        result = netlog.parse_curl('0.1 0.2 0.3 0.4 403', 22, via_proxy=True)
        self.assertEqual(result['failure'], 'http_unknown.http_403')
        inconsistent = netlog.parse_curl('0.1 0.2 0.3 0.4 200 000', 0, via_proxy=True)
        self.assertFalse(inconsistent['ok'])
        self.assertEqual(inconsistent['failure'], 'probe.unknown')

    def test_curl_transport_failure_is_not_success_or_an_http_error(self):
        for rc, failure in ((35, 'transport.tls'), (60, 'transport.tls'),
                            (28, 'transport.timeout'), (7, 'transport.connect')):
            with self.subTest(rc=rc):
                result = netlog.parse_curl('0.1 0 0 0.2 000 200', rc, via_proxy=True)
                self.assertEqual(result['failure'], failure)
                self.assertFalse(result['ok'])
        partial = netlog.parse_curl('0.1 0.2 0.3 0.4 200 200', 18, via_proxy=True)
        self.assertFalse(partial['ok'])
        self.assertEqual(partial['failure'], 'probe.unknown')

    def test_curl_invalid_metrics_are_unknown_not_exceptions(self):
        for raw in ('', 'nan 0 0 0 200', 'inf 0 0 0 200', '-1 0 0 0 200',
                    'bad 0 0 0 200', '0 0 0 0 bad', '0 0 0 0 200 bad'):
            with self.subTest(raw=raw):
                self.assertEqual(netlog.parse_curl(raw), {'ok': False})
                self.assertEqual(netlog.parse_curl(raw, 0),
                                 {'ok': False, 'curl_exit': 0, 'failure': 'probe.unknown'})

    def test_ping_summary(self):
        out = ('5 packets transmitted, 4 received, 20% packet loss, time 4005ms\n'
               'rtt min/avg/max/mdev = 188.597/190.072/192.662/1.491 ms\n')
        self.assertEqual(netlog.parse_ping(out), {'loss_pct': 20.0, 'avg_ms': 190.1, 'max_ms': 192.7})
        self.assertEqual(netlog.parse_ping('5 packets transmitted, 0 received, 100% packet loss'),
                         {'loss_pct': 100.0, 'avg_ms': None, 'max_ms': None})

    def test_journal_summary_counts_connections_and_error_classes(self):
        s = netlog.summarize_journal(JOURNAL.splitlines())
        self.assertEqual(s['conns'], {'reality-in/u1-ai': 1, 'reality-in/u1': 1, 'kr-test-in/u2': 1})
        self.assertEqual(s['errors'], {'mux_eof': 1, 'direct_timeout': 1, 'reality_invalid': 1,
                                       'ss_replay': 1, 'ss_probe': 1, 'kr_upstream': 1, 'other': 1})

    def test_specific_signals_are_not_hidden_by_generic_upstream_class(self):
        cases = (
            ('unexpected status code: 429 PROXY_MAX_CONNS', 'proxy.connection_limit'),
            ('HTTP CONNECT response: 403 Forbidden', 'proxy.http_403'),
            ('proxy response: HTTP/1.1 401 Unauthorized', 'proxy.http_401'),
            ('unexpected status code: 429', 'http_unknown.http_429'),
            ('TLS handshake: x509: certificate verify failed', 'transport.tls'),
            ('dial tcp example.invalid:443: i/o timeout', 'transport.timeout'),
            ('dial tcp example.invalid:443: connection refused', 'transport.connect'),
            ('read tcp: connection reset by peer', 'transport.closed'),
        )
        rows = [f'+0800 2026-11-02 12:00:00 ERROR [1 1s] '
                f'outbound/http[KR_TEST]: {message}' for message, _ in cases]
        result = netlog.summarize_journal(rows)
        self.assertEqual(result['errors'], {'kr_upstream': len(cases)})
        self.assertEqual(result['error_details'], {detail: 1 for _, detail in cases})

    def test_journal_does_not_infer_http_status_from_port_or_encrypted_tunnel(self):
        for message in ('outbound/http[KR_TEST]: dial tcp example.invalid:429: EOF',
                        'outbound/http[KR_TEST]: remote error: tls: internal error'):
            self.assertNotIn('http_', netlog.classify_detail(message))
        self.assertEqual(netlog.classify_detail('outbound/http[KR_TEST]: unexpected status: 403'),
                         'http_unknown.http_403')
        self.assertEqual(netlog.classify_detail('TLS handshake: REALITY: processed invalid connection'),
                         'protocol.reality_invalid')
        self.assertEqual(netlog.classify_detail('mux connection closed: PROXY_MAX_CONNS'),
                         'proxy.connection_limit')

    def test_journal_serialization_keeps_only_counts_not_private_messages(self):
        raw = ('+0800 2026-11-02 12:00:00 ERROR [1 1s] outbound/http[KR_TEST]: '
               'HTTP CONNECT response: 429 PROXY_MAX_CONNS '
               'https://sentinel-user:sentinel-password@example.invalid/private-token')
        serialized = json.dumps(netlog.summarize_journal([raw]))
        self.assertIn('proxy.connection_limit', serialized)
        for private in ('sentinel-user', 'sentinel-password', 'private-token', 'example.invalid'):
            self.assertNotIn(private, serialized)


class ProbeTests(unittest.TestCase):
    @mock.patch.object(netlog.subprocess, 'run')
    def test_probe_drops_stderr_and_keeps_credentials_off_argv(self, run):
        proxy = 'http://sentinel-user:sentinel-password@example.invalid:8080'
        run.return_value = subprocess.CompletedProcess([], 56, '0.1 0 0 0.2 000 429',
                                                      stderr=f'failed: {proxy}')
        result = netlog.curl(proxy)
        self.assertEqual(result['failure'], 'proxy.http_429')
        self.assertNotIn('sentinel', json.dumps(result))
        self.assertNotIn('sentinel', repr(run.call_args.args))
        self.assertIn(proxy, run.call_args.kwargs['input'])
        argv = run.call_args.args[0]
        self.assertIn('%{http_connect}', argv[argv.index('-w') + 1])
        self.assertEqual(argv[1], '-q')
        self.assertEqual(argv[argv.index('--noproxy') + 1], '')

    @mock.patch.object(netlog.subprocess, 'run')
    def test_direct_probe_ignores_environment_proxy_routing(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, '0.1 0.2 0.3 0.4 200 000')
        self.assertTrue(netlog.curl()['ok'])
        argv = run.call_args.args[0]
        self.assertEqual(argv[1], '-q')
        self.assertEqual(argv[argv.index('--noproxy') + 1], '*')
        self.assertIsNone(run.call_args.kwargs['input'])

    @mock.patch.object(netlog.subprocess, 'run')
    def test_probe_timeout_and_missing_curl_have_explicit_results(self, run):
        run.side_effect = subprocess.TimeoutExpired(['curl'], 30, stderr='private-sentinel')
        self.assertEqual(netlog.curl()['failure'], 'transport.timeout')
        run.side_effect = FileNotFoundError('private-sentinel')
        self.assertEqual(netlog.curl(), {'ok': False, 'failure': 'probe.unavailable'})


SS = """Recv-Q Send-Q Local Address:Port Peer Address:Port Process
0      0      [::ffff:23.27.96.243]:8445   [::ffff:116.4.1.2]:3321
	 bbr wscale:8,7 rto:290 rtt:89.159/1.336 mss:1300 bytes_sent:10000 bytes_retrans:200 bytes_acked:9800 segs_out:161
0      0      [::ffff:23.27.96.243]:8445   [::ffff:116.4.7.7]:3322
	 bbr rtt:101.2/3.1 bytes_sent:30000 bytes_retrans:0 segs_out:61
0      0      [::ffff:23.27.96.243]:8444 [::ffff:120.229.3.4]:25978
	 bbr rtt:77.575/38.787 mss:1400 segs_out:3 segs_in:4
"""


class ClientTests(unittest.TestCase):
    def test_client_side_retransmission_by_port_and_masked_client(self):
        c = netlog.summarize_clients(SS)
        self.assertEqual(c['ports'], {'8445': {'conns': 2, 'sent_kb': 40, 'retrans_pct': 0.5, 'rtt_ms': 95},
                                      '8444': {'conns': 1, 'sent_kb': 0, 'retrans_pct': 0.0, 'rtt_ms': 78}})
        self.assertEqual(c['clients'], {'116.4': {'conns': 2, 'retrans_pct': 0.5, 'rtt_ms': 95},
                                        '120.229': {'conns': 1, 'retrans_pct': 0.0, 'rtt_ms': 78}})
        self.assertEqual(netlog.summarize_clients(''), {'ports': {}, 'clients': {}})


class FileTests(unittest.TestCase):
    def test_append_writes_daily_jsonl_and_prunes_after_seven_days(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / '2026-09-18.jsonl').write_text('{}\n')   # 8 days old: removed
            (d / '2026-09-19.jsonl').write_text('{}\n')   # 7 days old: kept
            (d / 'notes.txt').write_text('keep')           # not ours: never touched
            now = datetime.datetime(2026, 9, 26, 12, 55, tzinfo=datetime.timezone.utc)
            netlog.append(d, {'ts': now.isoformat(), 'x': 1}, now)
            netlog.append(d, {'ts': now.isoformat(), 'x': 2}, now)
            self.assertEqual(sorted(p.name for p in d.iterdir()),
                             ['2026-09-19.jsonl', '2026-09-26.jsonl', 'notes.txt'])
            lines = (d / '2026-09-26.jsonl').read_text().splitlines()
            self.assertEqual([json.loads(l)['x'] for l in lines], [1, 2])

    def test_report_groups_by_hour_and_skips_bad_lines(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            recs = []
            for minute, total in ((0, 1000), (5, 1200), (10, None)):
                kr = {'ok': False} if total is None else {'ok': True, 'total_ms': total}
                recs.append({'ts': f'2026-09-26T12:{minute:02d}:00+08:00',
                             'kr_ping': {'loss_pct': 10.0, 'avg_ms': 190.0, 'max_ms': 200.0},
                             'kr_http': kr, 'kr_warp': {'ok': True, 'total_ms': 500},
                             'hk_http': {'ok': True, 'total_ms': 25},
                             'clients': {'ports': {'8445': {'conns': 2, 'sent_kb': 100, 'retrans_pct': 1.5,
                                                            'rtt_ms': 90}}, 'clients': {}},
                             'singbox': {'conns': {'reality-in/u1-ai': 3},
                                         'errors': {'mux_eof': 2}}})
            (d / '2026-09-26.jsonl').write_text(
                ''.join(json.dumps(r) + '\n' for r in recs) + 'not json\n')
            since = datetime.datetime(2026, 9, 26, 0, 0, tzinfo=datetime.timezone.utc)
            text = netlog.report(d, since)
            self.assertIn('2026-09-26 12', text)
            row = [l for l in text.splitlines() if l.startswith('2026-09-26 12')][0]
            # samples, KR fails, KR p50/p95, ping avg/loss, HK p50 (old kr_warp fields are ignored)
            self.assertEqual(row.split()[2:10],
                             ['3', '1', '1100', '1200', '190', '10', '25', '9'])
            self.assertNotIn('warp', text)
            self.assertIn('mux_eof=6', row)
            # client leg (REALITY 8445): retransmission %, RTT
            self.assertEqual(row.split()[10:12], ['1.5', '90'])
            self.assertEqual(row.split()[-2:], ['-', '-'])

    def test_report_appends_observed_details_and_probe_errors(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            rec = {'ts': '2026-11-02T12:00:00+08:00',
                   'kr_http': {'ok': False, 'failure': 'proxy.http_429'},
                   'hk_http': {'ok': False, 'failure': 'transport.tls'},
                   'singbox': {'errors': {'kr_upstream': 2},
                               'error_details': {'proxy.connection_limit': 1,
                                                 'http_unknown.http_403': 1}}}
            (d / '2026-11-02.jsonl').write_text(json.dumps(rec) + '\n')
            text = netlog.report(d, datetime.datetime(2026, 11, 2, tzinfo=datetime.timezone.utc))
            self.assertIn('kr_upstream=2', text)
            self.assertIn('proxy.connection_limit=1', text)
            self.assertIn('http_unknown.http_403=1', text)
            self.assertIn('kr_http:proxy.http_429=1', text)
            self.assertIn('hk_http:transport.tls=1', text)
            self.assertIn('not authenticated AI business health', text)


if __name__ == '__main__':
    unittest.main()
