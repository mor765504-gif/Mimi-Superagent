#!/usr/bin/env python3
"""binance-agent: the only process that holds the Binance keys and signs requests.

Runs as the unprivileged system user binance-agent (group hermes) and listens on
a unix socket only the hermes group can open. The 秘秘 MCP server forwards one
of four ops per connection. Keys come from systemd's EnvironmentFile and are
removed from os.environ at start; every response and log line is scrubbed of
key and secret values. Capabilities are checked at start and then daily.
"""
import json
import os
import re
import socket
import struct
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client import Client  # noqa: E402
from ledger import Ledger  # noqa: E402
from fx import FxRate  # noqa: E402
from service import Service  # noqa: E402

SOCKET = os.environ.get('BINANCE_AGENT_SOCKET', '/run/binance-agent/agent.sock')
DATA = Path(os.environ.get('BINANCE_AGENT_DATA', '/var/lib/binance-agent'))
DAILY = 86400
_SIGNATURE = re.compile(r'signature=[0-9a-fA-F]+')
OPS = ('status', 'balance', 'activity', 'spot_order', 'dca_plan')


def load_clients(env):
    """Pop the keys out of the environment and build the two role-bound clients."""
    vals = {k: env.pop(k, '').strip() for k in ('BINANCE_READ_API_KEY', 'BINANCE_READ_API_SECRET',
                                                 'BINANCE_TRADE_API_KEY', 'BINANCE_TRADE_API_SECRET')}
    if not (vals['BINANCE_READ_API_KEY'] and vals['BINANCE_READ_API_SECRET']):
        raise SystemExit('BINANCE_READ_API_KEY / BINANCE_READ_API_SECRET missing (run set_keys.sh)')
    reader = Client(vals['BINANCE_READ_API_KEY'], vals['BINANCE_READ_API_SECRET'], 'reader')
    executor = None
    if vals['BINANCE_TRADE_API_KEY'] and vals['BINANCE_TRADE_API_SECRET']:
        executor = Client(vals['BINANCE_TRADE_API_KEY'], vals['BINANCE_TRADE_API_SECRET'], 'executor')
    return reader, executor


class Scrubber:
    """Replaces each API key with its masked form and each secret with <secret>, longest first."""

    def __init__(self, clients):
        pairs = [pair for c in clients if c for pair in c.scrub_pairs()]
        self.pairs = sorted(pairs, key=lambda p: len(p[0]), reverse=True)

    def text(self, s):
        s = _SIGNATURE.sub('signature=<hidden>', s)
        for value, replacement in self.pairs:
            s = s.replace(value, replacement)
        return s

    def obj(self, o):
        return json.loads(self.text(json.dumps(o, ensure_ascii=False, default=str)))


class Agent:
    def __init__(self, service, scrubber, log=print):
        self.service, self.scrub, self._log = service, scrubber, log
        self._order_lock = threading.Lock()  # one spot_order at a time: no concurrent double orders

    def log(self, **fields):
        self._log(self.scrub.text(' '.join('%s=%s' % kv for kv in fields.items())), flush=True)

    def handle(self, req, peer_uid=None):
        op, args = req.get('op'), req.get('args') or {}
        if op not in OPS:
            return {'ok': False, 'error': 'unknown op %r' % (op,)}
        if not isinstance(args, dict):
            return {'ok': False, 'error': 'args must be an object'}
        started = time.time()
        try:
            if op == 'status':
                result = self.service.status()
            elif op == 'balance':
                result = self.service.balance()
            elif op == 'activity':
                result = self.service.activity(args.get('days', 7), args.get('symbol'))
            elif op == 'dca_plan':
                result = self.service.dca_plan(args.get('invest_amount'))
            else:
                caller = dict(req.get('caller') or {}, peer_uid=peer_uid)
                with self._order_lock:
                    result = self.service.spot_order(args, caller=self.scrub.obj(caller))
            resp = {'ok': True, 'result': result}
        except Exception as exc:  # noqa: BLE001 -- always answer; the error text is scrubbed below
            resp = {'ok': False, 'error': '%s: %s' % (type(exc).__name__, exc)}
        fields = {'op': op, 'ok': resp['ok'], 'latency_ms': int((time.time() - started) * 1000)}
        if op == 'spot_order' and resp['ok']:
            r = resp['result']
            fields.update(symbol=r.get('symbol'), side=r.get('side'), notional=r.get('quote_amount'),
                          status=r.get('result'), order_id=(r.get('order') or {}).get('order_id'))
        if not resp['ok']:
            fields['error'] = resp['error'][:200]
        self.log(**fields)
        return self.scrub.obj(resp)


def peer_uid(conn):
    try:
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
        return struct.unpack('3i', creds)[1]
    except (OSError, AttributeError):
        return None


def serve(agent, path=SOCKET):
    if os.path.exists(path):
        os.unlink(path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    os.chmod(path, 0o660)  # group is hermes via the unit's Group=
    srv.listen(8)

    def one(conn):
        with conn:
            conn.settimeout(120)
            data = b''
            while not data.endswith(b'\n') and len(data) < 65536:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
            try:
                req = json.loads(data.decode())
            except ValueError:
                resp = {'ok': False, 'error': 'bad request'}
            else:
                resp = agent.handle(req if isinstance(req, dict) else {}, peer_uid(conn))
            conn.sendall((json.dumps(resp, ensure_ascii=False) + '\n').encode())

    while True:
        conn, _ = srv.accept()
        threading.Thread(target=one, args=(conn,), daemon=True).start()


def daily_check(agent):
    while True:
        cap = agent.service.refresh()
        agent.log(op='capability_check', mode=cap.get('mode'), connected=cap.get('connected'),
                  withdrawal=cap.get('withdrawal'), futures=cap.get('futures'), margin=cap.get('margin'),
                  spot_trade=cap.get('spot_trade'), stocks=cap.get('stocks'), qqq=cap.get('qqq'),
                  error=cap.get('error'))
        time.sleep(DAILY)


def main():
    reader, executor = load_clients(os.environ)
    live = os.environ.get('BINANCE_LIVE_TRADING', '0').strip() == '1'
    DATA.mkdir(parents=True, exist_ok=True)
    service = Service(reader, executor, Ledger(str(DATA / 'orders.sqlite')), str(DATA / 'audit.jsonl'), live=live,
                      fx=FxRate(str(DATA / 'fx_cache.json')))
    agent = Agent(service, Scrubber([reader, executor]))
    agent.log(op='start', reader=reader.key_masked, executor=executor.key_masked if executor else None, live=live)
    threading.Thread(target=daily_check, args=(agent,), daemon=True).start()
    serve(agent)


if __name__ == '__main__':
    main()
