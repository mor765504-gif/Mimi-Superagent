"""MCP stdio server: the four Binance tools of 秘秘's main window.

Each tool forwards one request to the binance-agent daemon over its unix socket
(group hermes). This process holds no key, builds no signature and cannot name
a Binance endpoint; the daemon and its risk engine decide everything. Same
framing as the other assisthub MCP servers: newline-delimited JSON-RPC 2.0,
stdlib only.
"""
import json
import os
import socket
import sys

PROTOCOL_VERSION = '2025-03-26'
SOCKET = os.environ.get('BINANCE_AGENT_SOCKET', '/run/binance-agent/agent.sock')
WINDOW = os.environ.get('BINANCE_WINDOW', 'main')


def _schema(props=None, required=()):
    return {'type': 'object', 'properties': props or {}, 'required': list(required), 'additionalProperties': False}


TOOLS = [
    ('binance_status', 'status', True,
     'Is Binance connected and healthy? Returns connectivity, the API key\'s actual permissions (spot_read, '
     'spot_trade, withdrawal, futures, margin, transfer), whether Binance Stocks and QQQ are available, the '
     'trading mode (dry-run / live / SECURITY_BLOCKED / UNAVAILABLE), warnings and risk limits. Call it for '
     '"看看我币安" / "币安正常吗".', _schema()),
    ('binance_balance', 'balance', True,
     'Spot balances (free / locked per asset, zero balances omitted) and open orders. Use for "我有多少 BTC", '
     '"USDT 余额".', _schema()),
    ('binance_activity', 'activity', True,
     'Recent Spot orders, fills, fees and failed orders. Use for "最近买过什么", "上次什么时候买 BTC", '
     '"手续费多少".',
     _schema({'days': {'type': 'integer', 'description': '1-90, default 7'},
              'symbol': {'type': 'string', 'description': 'optional, e.g. BTCUSDC; default: BTC pairs and held '
                         'assets'}})),
    ('dca_plan', 'dca_plan', True,
     'This period\'s DCA (定投) advice for the fixed plan: 7000 RMB total, QQQ 85% / BTC 15%, Day 0 = '
     '2026-09-30 with 3500 / 1750 / 1750 on Day 0 / 14 / 28. Reads real holdings (BTC spot, QQQ from Stocks '
     'trades), converts at the live USD/CNY rate (Yahoo, Bank of China fallback) and splits this period\'s '
     'money to fill the gaps to 85/15 without selling. Advice only (DRY RUN): it places nothing. Use it for '
     '"看看这期该怎么买" / "这期定投买多少". Report the amounts, the rate used and every warning.',
     _schema({'invest_amount': {'type': 'number', 'description': 'RMB for this period; omit to use the '
                                'scheduled amount of the current period'}})),
    ('binance_spot_order', 'spot_order', False,
     'Preview (default) or place a small market Spot order on BTCUSDC / BTCUSDT, sized in the quote stablecoin. '
     'Call it ONLY when the user explicitly asks to buy, sell, or preview/test an order with an amount -- never '
     'for "看看币安", balances or history, and never on your own initiative. Every call runs the fixed risk '
     'checks and Binance\'s test-order; a preview never trades. execute=true places a real order only if live '
     'trading is enabled on the server and every check passes -- set it only when the user has explicitly asked '
     'to buy/sell now. You cannot override a rejection; report it.',
     _schema({'symbol': {'type': 'string', 'enum': ['BTCUSDC', 'BTCUSDT']},
              'side': {'type': 'string', 'enum': ['BUY', 'SELL']},
              'quote_amount': {'type': 'number', 'description': 'amount in USDC/USDT, e.g. 20'},
              'reason': {'type': 'string', 'description': 'why, in the user\'s words'},
              'execute': {'type': 'boolean', 'description': 'default false = preview only'}},
             ['symbol', 'side', 'quote_amount', 'reason'])),
]
BY_NAME = {name: (op, ro, desc, schema) for name, op, ro, desc, schema in TOOLS}


def call_daemon(op, args, path=SOCKET, timeout=120):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall((json.dumps({'op': op, 'args': args, 'caller': {'window': WINDOW}}) + '\n').encode())
        data = b''
        while not data.endswith(b'\n'):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode())
    except (OSError, ValueError) as exc:
        return {'ok': False, 'error': 'binance-agent unreachable (%s): do not guess, say the Binance tool is down'
                % type(exc).__name__}
    finally:
        s.close()


def handle_message(msg, caller=call_daemon):
    msg_id, method, params = msg.get('id'), msg.get('method'), msg.get('params') or {}
    if method == 'initialize':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {
            'protocolVersion': PROTOCOL_VERSION, 'capabilities': {'tools': {}},
            'serverInfo': {'name': 'binance-agent', 'version': '0.1'}}}
    if method == 'tools/list':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {'tools': [
            {'name': n, 'description': d, 'inputSchema': s, 'annotations': {'readOnlyHint': ro}}
            for n, (_, ro, d, s) in BY_NAME.items()]}}
    if method == 'tools/call':
        name = params.get('name')
        if name not in BY_NAME:
            return {'jsonrpc': '2.0', 'id': msg_id, 'error': {'code': -32602, 'message': 'unknown tool %r' % (name,)}}
        resp = caller(BY_NAME[name][0], params.get('arguments') or {})
        text = resp.get('result') if resp.get('ok') else 'ERROR: ' + str(resp.get('error'))
        if not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False)
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {'content': [{'type': 'text', 'text': text}],
                                                            'isError': not resp.get('ok')}}
    if msg_id is None:
        return None
    return {'jsonrpc': '2.0', 'id': msg_id, 'error': {'code': -32601, 'message': 'method not found: %s' % method}}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        resp = handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + '\n')
            sys.stdout.flush()


if __name__ == '__main__':
    main()
