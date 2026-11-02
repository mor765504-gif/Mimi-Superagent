"""Loopback self-test of every node in a user's published subscription.

Parses the Shadowrocket node subscription (<tag>.txt, standard share links),
runs the server's own sing-box binary as a client with one local listener per
node, and fetches a Cloudflare trace through each. This checks the server
configuration and the published links; it cannot see the GFW path from the
mainland (that is what the Mac-side check and device use are for).
The generated client config holds credentials, so it lives in a 0700 temp
directory and is deleted before returning; results carry no secret.
"""
import base64
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from urllib.parse import urlsplit, parse_qs, unquote

BASE_PORT = 20800


def _b64d(text):
    text = text.strip()
    text += '=' * (-len(text) % 4)
    return base64.b64decode(text.replace('-', '+').replace('_', '/')).decode()


def outbound(line):
    u = urlsplit(line.strip())
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    name, host, port = unquote(u.fragment), u.hostname, u.port
    if u.scheme == 'vless':
        return {'type': 'vless', 'tag': name, 'server': host, 'server_port': port, 'uuid': unquote(u.username),
                'flow': q.get('flow', ''),
                'tls': {'enabled': True, 'server_name': q['sni'],
                        'utls': {'enabled': True, 'fingerprint': q.get('fp', 'chrome')},
                        'reality': {'enabled': True, 'public_key': q['pbk'], 'short_id': q.get('sid', '')}}}
    if u.scheme in ('hysteria2', 'hy2'):
        out = {'type': 'hysteria2', 'tag': name, 'server': host, 'server_port': port,
               'password': unquote(u.username), 'tls': {'enabled': True, 'server_name': q.get('sni', host)}}
        # Since 2026-09-27 the v2 server requires Salamander; without it every probe fails.
        if q.get('obfs', 'none') != 'none':
            out['obfs'] = {'type': q['obfs'], 'password': q['obfs-password']}
        return out
    if u.scheme == 'ss':
        method, password = _b64d(unquote(u.username)).split(':', 1)
        return {'type': 'shadowsocks', 'tag': name, 'server': host, 'server_port': port,
                'method': method, 'password': password}
    raise ValueError('unsupported scheme')


def client_config(subscription_text):
    outs = [outbound(l) for l in _b64d(subscription_text).splitlines() if l.strip()]
    inbounds = [{'type': 'mixed', 'tag': 'in-%d' % i, 'listen': '127.0.0.1', 'listen_port': BASE_PORT + i}
                for i in range(len(outs))]
    rules = [{'inbound': ['in-%d' % i], 'action': 'route', 'outbound': o['tag']} for i, o in enumerate(outs)]
    return {'log': {'level': 'error'}, 'inbounds': inbounds, 'outbounds': outs + [{'type': 'direct', 'tag': 'direct'}],
            'route': {'rules': rules, 'final': 'direct'}}, [o['tag'] for o in outs]


def _wait_port(port, deadline):
    while time.time() < deadline:
        try:
            socket.create_connection(('127.0.0.1', port), 0.5).close()
            return True
        except OSError:
            time.sleep(0.2)
    return False


def probe(subscription_path, singbox='sing-box', url='https://www.cloudflare.com/cdn-cgi/trace'):
    with open(subscription_path) as f:
        cfg, names = client_config(f.read())
    tmp = tempfile.mkdtemp(prefix='sre-probe-')
    os.chmod(tmp, 0o700)
    proc = None
    try:
        path = os.path.join(tmp, 'client.json')
        with open(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), 'w') as f:
            json.dump(cfg, f)
        proc = subprocess.Popen([singbox, 'run', '-c', path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not _wait_port(BASE_PORT + len(names) - 1, time.time() + 10):
            return [(n, 'fail client did not start') for n in names]
        results = []
        for i, name in enumerate(names):
            start = time.time()
            r = subprocess.run(['curl', '-s', '-m', '10', '-x', 'socks5h://127.0.0.1:%d' % (BASE_PORT + i), url],
                               capture_output=True, text=True)
            loc = next((l.split('=', 1)[1] for l in r.stdout.splitlines() if l.startswith('loc=')), None)
            results.append((name, ('ok %.2fs loc=%s' % (time.time() - start, loc)) if loc else 'fail'))
        return results
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)
