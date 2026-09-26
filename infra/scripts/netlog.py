#!/usr/bin/env python3
"""RuncaiHub network performance log: one sample every 5 minutes, kept for 7 days.

  runcaihub-netlog sample            # take one sample, append it, drop files older than 7 days
  runcaihub-netlog report [HOURS]    # hourly table for the last HOURS (default 24)

Each sample records the Korea AI upstream (ping and an HTTPS request through it), the same
request direct from Hong Kong, and a 5-minute summary of sing-box connections and error
classes. Upstream credentials are read from the sing-box config and never written out.
"""
import collections
import datetime
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import sys

LOG_DIR = Path('/var/log/runcaihub/netlog')
SINGBOX_CONFIG = Path('/etc/sing-box/config.json')
UPSTREAM_TAG = 'KR_TEST'
PROBE_URL = 'https://www.cloudflare.com/cdn-cgi/trace'
WARP_SOCKS = 'socks5h://127.0.0.1:40001'   # runcaihub-warp container, see infra/warp
KEEP_DAYS = 7
WINDOW = '-5min'
CURL_FORMAT = '%{time_connect} %{time_appconnect} %{time_starttransfer} %{time_total} %{http_code}'

ANSI = re.compile(r'\x1b\[[0-9;]*m')
LINE = re.compile(r'^\S+ \S+ \S+ (\w+) \[\d+ [^\]]*\] (.*)$')
CONN = re.compile(r'^inbound/\w+\[([\w-]+)\]: \[([\w-]+)\] inbound connection')
ERROR_CLASSES = (
    ('mux_eof', 'mux connection closed'),
    ('reality_invalid', 'REALITY: processed invalid connection'),
    ('flow_mismatch', 'flow mismatch'),
    ('ss_replay', 'salt not unique'),
    ('ss_probe', 'bad header'),
    ('ss_probe', 'message authentication failed'),
    ('kr_upstream', f'outbound/http[{UPSTREAM_TAG}]'),
    ('direct_timeout', 'outbound/direct[direct]: dial tcp'),
    ('dns_fail', 'lookup '),
)


def parse_curl(out):
    parts = out.split()
    if len(parts) != 5:
        return {'ok': False}
    connect, tls, ttfb, total = (round(float(v) * 1000) for v in parts[:4])
    code = int(parts[4])
    return {'connect_ms': connect, 'tls_ms': tls, 'ttfb_ms': ttfb, 'total_ms': total,
            'http': code, 'ok': 200 <= code < 400}


def parse_ping(out):
    loss = re.search(r'([\d.]+)% packet loss', out)
    rtt = re.search(r'= [\d.]+/([\d.]+)/([\d.]+)/', out)
    return {'loss_pct': float(loss.group(1)) if loss else 100.0,
            'avg_ms': round(float(rtt.group(1)), 1) if rtt else None,
            'max_ms': round(float(rtt.group(2)), 1) if rtt else None}


def classify(message):
    for name, needle in ERROR_CLASSES:
        if needle in message:
            return name
    return 'other'


def summarize_journal(lines):
    conns, errors = collections.Counter(), collections.Counter()
    for raw in lines:
        m = LINE.match(ANSI.sub('', raw))
        if not m:
            continue
        level, message = m.groups()
        if level in ('ERROR', 'WARN'):
            errors[classify(message)] += 1
            continue
        c = CONN.match(message)
        if c:
            conns[f'{c.group(1)}/{c.group(2)}'] += 1
    return {'conns': dict(conns), 'errors': dict(errors)}


PEER = re.compile(r'^\s*\d+\s+\d+\s+\S+:(\d+)\s+\[?(?:::ffff:)?([\d.]+)\]?:\d+')


def summarize_clients(ss_output):
    """Client -> HK leg: TCP retransmission and RTT of live proxy connections, per port and per
    client /16 (masked). Counters cover each connection's lifetime so far; HY2 (UDP) is not visible."""
    ports, clients = {}, {}
    port = prefix = None
    for line in ss_output.splitlines():
        m = PEER.match(line)
        if m:
            port, prefix = m.group(1), '.'.join(m.group(2).split('.')[:2])
            continue
        if port is None or 'rtt:' not in line:
            continue
        sent = int((re.search(r'bytes_sent:(\d+)', line) or [0, 0])[1])
        retrans = int((re.search(r'bytes_retrans:(\d+)', line) or [0, 0])[1])
        rtt = float(re.search(r'\brtt:([\d.]+)', line).group(1))
        for table, key in ((ports, port), (clients, prefix)):
            t = table.setdefault(key, {'conns': 0, 'sent': 0, 'retrans': 0, 'rtts': []})
            t['conns'] += 1
            t['sent'] += sent
            t['retrans'] += retrans
            t['rtts'].append(rtt)
        port = None

    def finish(t, with_volume):
        out = {'conns': t['conns']}
        if with_volume:
            out['sent_kb'] = t['sent'] // 1000
        out['retrans_pct'] = round(100 * t['retrans'] / t['sent'], 2) if t['sent'] else 0.0
        out['rtt_ms'] = round(statistics.median(t['rtts']))
        return out
    return {'ports': {k: finish(v, True) for k, v in ports.items()},
            'clients': {k: finish(v, False) for k, v in clients.items()}}


def run(cmd, stdin=None, timeout=30):
    try:
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def upstream():
    """Return (host, proxy URL) of the Korea upstream; the URL carries credentials."""
    for o in json.loads(SINGBOX_CONFIG.read_text()).get('outbounds', []):
        if o.get('tag') == UPSTREAM_TAG:
            auth = f"{o['username']}:{o['password']}@" if o.get('username') else ''
            return o['server'], f"http://{auth}{o['server']}:{o['server_port']}"
    raise SystemExit(f'outbound {UPSTREAM_TAG} not found in {SINGBOX_CONFIG}')


def curl(proxy=None, preproxy=None):
    cmd = ['curl', '-s', '-o', '/dev/null', '--max-time', '15', '-w', CURL_FORMAT]
    if proxy:
        # Pass the proxy through a stdin config so the credentials never appear in argv.
        config = f'proxy = "{proxy}"\n' + (f'preproxy = "{preproxy}"\n' if preproxy else '')
        return parse_curl(run(cmd + ['-K', '-', PROBE_URL], stdin=config))
    return parse_curl(run(cmd + [PROBE_URL]))


def sample(now):
    host, proxy = upstream()
    journal = run(['journalctl', '-u', 'sing-box', '--since', WINDOW, '--no-pager', '-o', 'cat'])
    return {'ts': now.isoformat(timespec='seconds'),
            'kr_ping': parse_ping(run(['ping', '-c', '5', '-q', '-W', '2', host])),
            'kr_http': curl(proxy),
            'kr_warp': curl(proxy, WARP_SOCKS),
            'hk_http': curl(),
            'singbox': summarize_journal(journal.splitlines()),
            'clients': summarize_clients(run(['ss', '-tin', 'state', 'established',
                                              '( sport = :8445 or sport = :8444 )'])),
            'load1': float(Path('/proc/loadavg').read_text().split()[0])}


def append(log_dir, record, now):
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(log_dir / f'{now.date().isoformat()}.jsonl', 'a') as f:
        f.write(json.dumps(record, sort_keys=True) + '\n')
    oldest = now.date() - datetime.timedelta(days=KEEP_DAYS)
    for path in log_dir.glob('*.jsonl'):
        try:
            day = datetime.date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day < oldest:
            path.unlink()


def p95(values):
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def records(log_dir, since):
    for path in sorted(log_dir.glob('*.jsonl')):
        for line in path.read_text().splitlines():
            try:
                rec = json.loads(line)
                if datetime.datetime.fromisoformat(rec['ts']) >= since:
                    yield rec
            except (ValueError, KeyError, TypeError):
                continue


def report(log_dir, since):
    hours = collections.defaultdict(list)
    for rec in records(log_dir, since):
        hours[rec['ts'][:13].replace('T', ' ')].append(rec)
    out = ['hour          n  kr_fail kr_p50 kr_p95 warp_fail warp_p50 ping_ms loss% hk_p50 ai_conns cl_retr% cl_rtt errors',
           '(ms; kr = HTTPS through the Korea upstream dialled directly, warp = the same dialled via WARP,',
           ' hk = same request direct from HK; ping is the direct path to the upstream;',
           ' cl_* = client -> HK REALITY connections (TCP 8445): retransmitted bytes %, median RTT)']
    for hour in sorted(hours):
        recs = hours[hour]
        kr = [r['kr_http']['total_ms'] for r in recs if r.get('kr_http', {}).get('ok')]
        warp = [r['kr_warp']['total_ms'] for r in recs if r.get('kr_warp', {}).get('ok')]
        hk = [r['hk_http']['total_ms'] for r in recs if r.get('hk_http', {}).get('ok')]
        ping = [r['kr_ping']['avg_ms'] for r in recs if r.get('kr_ping', {}).get('avg_ms') is not None]
        loss = [r['kr_ping']['loss_pct'] for r in recs if 'kr_ping' in r]
        ai = sum(v for r in recs for k, v in r.get('singbox', {}).get('conns', {}).items()
                 if k.startswith('kr-test-in/') or k.endswith('-ai'))
        reality = [r['clients']['ports']['8445'] for r in recs
                   if '8445' in r.get('clients', {}).get('ports', {})]
        sent = sum(c['sent_kb'] for c in reality)
        cl_retr = (sum(c['retrans_pct'] * c['sent_kb'] for c in reality) / sent if sent
                   else (statistics.mean(c['retrans_pct'] for c in reality) if reality else None))
        cl_rtt = statistics.median(c['rtt_ms'] for c in reality) if reality else None
        errors = collections.Counter()
        for r in recs:
            errors.update(r.get('singbox', {}).get('errors', {}))

        def fmt(v):
            return '-' if v is None else str(round(v))
        out.append(' '.join([
            hour, str(len(recs)), str(len(recs) - len(kr)),
            fmt(statistics.median(kr) if kr else None), fmt(p95(kr) if kr else None),
            str(sum(1 for r in recs if 'kr_warp' in r) - len(warp)),
            fmt(statistics.median(warp) if warp else None),
            fmt(statistics.mean(ping) if ping else None), fmt(statistics.mean(loss) if loss else None),
            fmt(statistics.median(hk) if hk else None), str(ai),
            '-' if cl_retr is None else f'{cl_retr:.1f}', fmt(cl_rtt),
            ','.join(f'{k}={v}' for k, v in errors.most_common()) or '-']))
    return '\n'.join(out)


def main(argv):
    now = datetime.datetime.now().astimezone()
    if argv[:1] == ['sample']:
        append(LOG_DIR, sample(now), now)
    elif argv[:1] == ['report'] and len(argv) <= 2:
        hours = int(argv[1]) if len(argv) == 2 else 24
        print(report(LOG_DIR, now - datetime.timedelta(hours=hours)))
    else:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
