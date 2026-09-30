import json
import sys
import tempfile
import unittest
import urllib.parse
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))
import client  # noqa: E402
import dca  # noqa: E402
import fx  # noqa: E402
import daemon  # noqa: E402
import mcp_server  # noqa: E402
import risk  # noqa: E402
from ledger import Ledger  # noqa: E402
from service import Service, qqq_buyable  # noqa: E402

RKEY, RSEC = 'READKEYaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1', 'READSECRETbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
TKEY, TSEC = 'TRADEKEYcccccccccccccccccccccccccccccccc2', 'TRADESECRETddddddddddddddddddddddddddddd'

BTCUSDC = {'symbol': 'BTCUSDC', 'status': 'TRADING', 'baseAsset': 'BTC', 'quoteAsset': 'USDC',
           'isSpotTradingAllowed': True, 'orderTypes': ['LIMIT', 'MARKET'], 'quoteOrderQtyMarketAllowed': True,
           'filters': [{'filterType': 'LOT_SIZE', 'minQty': '0.00001000', 'maxQty': '9000.00000000',
                        'stepSize': '0.00001000'},
                       {'filterType': 'MARKET_LOT_SIZE', 'minQty': '0.00000000', 'maxQty': '100.00000000',
                        'stepSize': '0.00000000'},
                       {'filterType': 'NOTIONAL', 'minNotional': '5.00000000', 'applyMinToMarket': True,
                        'maxNotional': '9000000.00000000', 'applyMaxToMarket': False}]}
SAFE_RESTRICTIONS = {'ipRestrict': True, 'enableReading': True, 'enableSpotAndMarginTrading': True,
                     'enableWithdrawals': False, 'enableInternalTransfer': False, 'permitsUniversalTransfer': False,
                     'enableMargin': False, 'enableFutures': False, 'enableVanillaOptions': False}


class Clock:
    def __init__(self, t=1790000000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeBinance:
    """Routes (method, path) to canned answers and records every request."""

    def __init__(self, clock):
        self.clock = clock
        self.calls = []
        self.restrictions = dict(SAFE_RESTRICTIONS)
        self.order_mode = 'fill'  # fill | timeout | reject
        self.placed = {}
        self.equity = {'symbols': [{'symbol': 'QQQ', 'tradability': 'TRADABLE'}]}
        self.usdc = '500.00000000'
        self.equity_trades = []

    def __call__(self, method, url, headers, timeout):
        parsed = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(parsed.query))
        self.calls.append((method, parsed.path, q, headers))
        path = parsed.path
        if path == '/api/v3/ping':
            return 200, '{}'
        if path == '/api/v3/time':
            return 200, json.dumps({'serverTime': int(self.clock() * 1000)})
        if path == '/sapi/v1/account/apiRestrictions':
            return 200, json.dumps(self.restrictions)
        if path == '/api/v3/account':
            return 200, json.dumps({'canTrade': True, 'updateTime': 1, 'balances': [
                {'asset': 'USDC', 'free': self.usdc, 'locked': '0.00000000'},
                {'asset': 'BTC', 'free': '0.00100000', 'locked': '0.00000000'}]})
        if path == '/api/v3/openOrders':
            return 200, '[]'
        if path == '/api/v3/exchangeInfo':
            return 200, json.dumps({'symbols': [BTCUSDC]})
        if path == '/api/v3/ticker/price':
            return 200, json.dumps({'symbol': q['symbol'], 'price': '100000.00'})
        if path == '/sapi/v1/equity/market/exchangeInfo':
            return 200, json.dumps(self.equity)
        if path == '/sapi/v1/equity/trade/history':
            assert 'startTime' in q and 'endTime' in q
            rows = self.equity_trades or []
            page, size = int(q['current']), int(q['size'])
            return 200, json.dumps({'total': len(rows), 'page': page, 'size': size,
                                    'rows': rows[(page - 1) * size: page * size]})
        if path == '/sapi/v1/equity/market/quote':
            return 200, json.dumps({'symbol': 'QQQ', 'bidPrice': '499.90', 'askPrice': '500.10'})
        if path == '/api/v3/order/test':
            return 200, json.dumps({'standardCommissionForOrder': {'maker': '0.001', 'taker': '0.001'}})
        if path == '/api/v3/order' and method == 'POST':
            if self.order_mode == 'timeout':
                raise client.Unknown('timeout')
            if self.order_mode == 'reject':
                return 400, json.dumps({'code': -2010, 'msg': 'Account has insufficient balance.'})
            self.placed[q['newClientOrderId']] = q
            return 200, json.dumps({'orderId': 42, 'status': 'FILLED', 'executedQty': '0.00020000',
                                    'cummulativeQuoteQty': '20.00', 'fills': [
                                        {'price': '100000', 'qty': '0.0002', 'commission': '0.0000002',
                                         'commissionAsset': 'BTC'}]})
        if path == '/api/v3/order' and method == 'GET':
            if q['origClientOrderId'] in self.placed:
                return 200, json.dumps({'orderId': 42, 'status': 'FILLED'})
            return 400, json.dumps({'code': -2013, 'msg': 'Order does not exist.'})
        if path in ('/api/v3/allOrders', '/api/v3/myTrades'):
            t = int(self.clock() * 1000) - 3600000
            if path == '/api/v3/allOrders':
                return 200, json.dumps([{'symbol': q['symbol'], 'side': 'BUY', 'type': 'MARKET', 'status': 'FILLED',
                                         'orderId': 1, 'time': t, 'price': '0', 'origQty': '0.0002',
                                         'executedQty': '0.0002', 'cummulativeQuoteQty': '20'}])
            return 200, json.dumps([{'symbol': q['symbol'], 'isBuyer': True, 'price': '100000', 'qty': '0.0002',
                                     'quoteQty': '20', 'commission': '0.0000002', 'commissionAsset': 'BTC',
                                     'orderId': 1, 'time': t}])
        return 404, json.dumps({'code': -1, 'msg': 'no route %s' % path})

    def paths(self, method=None):
        return [p for m, p, _, _ in self.calls if method is None or m == method]


def make(live=False, single_key=False):
    clock = Clock()
    fake = FakeBinance(clock)
    reader = client.Client(RKEY, RSEC, 'reader', transport=fake, clock=clock)
    executor = client.Client(RKEY if single_key else TKEY, RSEC if single_key else TSEC, 'executor',
                             transport=fake, clock=clock)
    tmp = tempfile.mkdtemp()
    svc = Service(reader, executor, Ledger(tmp + '/orders.sqlite', clock=clock), tmp + '/audit.jsonl',
                  live=live, clock=clock)
    return svc, fake, clock, tmp


ORDER = {'symbol': 'BTCUSDC', 'side': 'BUY', 'quote_amount': 20, 'reason': 'user asked for a test buy'}


class ClientTest(unittest.TestCase):
    def test_signature_matches_binance_docs_example(self):
        secret = 'NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j'
        query = ('symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1&recvWindow=5000'
                 '&timestamp=1499827319559')
        self.assertEqual(client.sign(secret, query),
                         'c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71')

    def test_roles_are_enforced(self):
        svc, fake, _, _ = make()
        with self.assertRaises(PermissionError):
            svc.reader.signed('POST', '/api/v3/order', {})
        with self.assertRaises(PermissionError):
            svc.executor.signed('GET', '/api/v3/account')
        with self.assertRaises(PermissionError):
            svc.executor.signed('POST', '/sapi/v1/capital/withdraw/apply', {})
        self.assertEqual(fake.calls, [])

    def test_5xx_is_unknown_and_4xx_is_definite(self):
        c = client.Client(RKEY, RSEC, 'reader', transport=lambda *a: (503, 'busy'))
        with self.assertRaises(client.Unknown):
            c.public('/api/v3/ping')
        c = client.Client(RKEY, RSEC, 'reader', transport=lambda *a: (400, '{"code": -1100, "msg": "bad"}'))
        with self.assertRaises(client.BinanceError) as ctx:
            c.public('/api/v3/ping')
        self.assertEqual(ctx.exception.code, -1100)


class RiskTest(unittest.TestCase):
    def ctx(self, **kw):
        base = {'security_blocked': False, 'spot_trade': True, 'symbol_info': BTCUSDC, 'price': Decimal('100000'),
                'balances': {'USDC': Decimal('500'), 'BTC': Decimal('0.001')}, 'daily_used': Decimal(0),
                'duplicate': False, 'unknown_orders': 0}
        base.update(kw)
        return base

    def req(self, amount='20', symbol='BTCUSDC', side='BUY'):
        return {'symbol': symbol, 'side': side, 'quote_amount': risk.to_decimal(amount)}

    def failed(self, verdict):
        return {c['check'] for c in verdict['checks'] if not c['ok']}

    def test_passes_small_buy(self):
        v = risk.evaluate(self.req(), self.ctx())
        self.assertTrue(v['ok'], v['checks'])
        self.assertEqual(v['estimated_qty'], Decimal('0.00020'))

    def test_each_rule_rejects(self):
        cases = [
            (self.req('20.01'), self.ctx(), 'single_order_limit'),
            (self.req('15'), self.ctx(daily_used=Decimal('20')), 'daily_limit'),
            (self.req(symbol='ETHUSDC'), self.ctx(), 'symbol_allowed'),
            (self.req(side='HOLD'), self.ctx(), 'side_valid'),
            (self.req('-1'), self.ctx(), 'amount_valid'),
            (self.req('4'), self.ctx(), 'min_notional'),
            (self.req(), self.ctx(security_blocked=True), 'security_not_blocked'),
            (self.req(), self.ctx(spot_trade=False), 'spot_trade_permission'),
            (self.req(), self.ctx(price=None), 'price_available'),
            (self.req(), self.ctx(balances={'USDC': Decimal('10')}), 'balance'),
            (self.req(side='SELL'), self.ctx(balances={'BTC': Decimal('0.0001')}), 'balance'),
            (self.req(), self.ctx(duplicate=True), 'no_duplicate'),
            (self.req(), self.ctx(unknown_orders=1), 'no_unknown_orders'),
            (self.req(), self.ctx(symbol_info=dict(BTCUSDC, status='BREAK')), 'symbol_tradable'),
            (self.req('0.00001'), self.ctx(), 'quantity_precision'),
        ]
        for req, ctx, expected in cases:
            v = risk.evaluate(req, ctx)
            self.assertFalse(v['ok'], expected)
            self.assertIn(expected, self.failed(v))

    def test_non_numbers_are_rejected(self):
        for bad in ('abc', None, True, float('nan'), 'Infinity'):
            self.assertIsNone(risk.to_decimal(bad))


class StatusTest(unittest.TestCase):
    def test_healthy_status(self):
        svc, _, _, _ = make()
        s = svc.status()
        for k, want in {'connected': True, 'spot_read': True, 'spot_trade': True, 'withdrawal': False,
                        'futures': False, 'margin': False, 'stocks': True, 'qqq': True, 'mode': 'dry-run'}.items():
            self.assertEqual(s[k], want, k)
        self.assertEqual(s['api_keys']['reader'], 'READ****aaa1')

    def test_withdrawal_permission_blocks_trading(self):
        svc, fake, _, _ = make(live=True)
        fake.restrictions['enableWithdrawals'] = True
        self.assertEqual(svc.status()['mode'], 'SECURITY_BLOCKED')
        out = svc.spot_order(dict(ORDER, execute=True))
        self.assertEqual(out['result'], 'REJECTED')
        self.assertNotIn('/api/v3/order', fake.paths('POST'))
        self.assertNotIn('/api/v3/order/test', fake.paths('POST'))

    def test_futures_or_transfer_also_block(self):
        for flag in ('enableFutures', 'enableMargin', 'permitsUniversalTransfer', 'enableInternalTransfer'):
            svc, fake, _, _ = make()
            fake.restrictions[flag] = True
            self.assertEqual(svc.status()['mode'], 'SECURITY_BLOCKED', flag)

    def test_single_key_warns(self):
        svc, _, _, _ = make(single_key=True)
        self.assertIn('one API key serves both reader and executor roles', svc.status()['warnings'])

    def test_stocks_unreachable_and_qqq_rules(self):
        svc, fake, _, _ = make()
        fake.equity = None

        def broken(method, url, headers, timeout, _orig=fake):
            if 'equity' in url:
                return 400, '{"code": -1002, "msg": "not authorized"}'
            return _orig(method, url, headers, timeout)
        svc.reader._transport = broken
        s = svc.status()
        self.assertEqual((s['stocks'], s['qqq']), (False, False))
        self.assertEqual(qqq_buyable({'symbol': 'QQQ', 'tradability': 'NOT_TRADABLE'})[0], False)
        self.assertEqual(qqq_buyable({'symbol': 'QQQ', 'tradability': 'SELL_ONLY'})[0], False)
        self.assertEqual(qqq_buyable(None)[0], False)


class ReadTest(unittest.TestCase):
    def test_balance_shape(self):
        svc, _, _, _ = make()
        b = svc.balance()
        self.assertEqual(b['assets'], [{'asset': 'USDC', 'free': '500', 'locked': '0'},
                                       {'asset': 'BTC', 'free': '0.001', 'locked': '0'}])
        self.assertEqual(b['open_orders'], [])

    def test_activity_shape(self):
        svc, _, _, _ = make()
        a = svc.activity(days=3)
        self.assertEqual(a['symbols'], ['BTCUSDC', 'BTCUSDT'])
        self.assertEqual(len(a['orders']), 2)
        self.assertEqual(a['fees'], {'BTC': '0.0000004'})
        self.assertEqual(a['fills'][0]['side'], 'BUY')


class OrderTest(unittest.TestCase):
    def test_preview_never_places(self):
        svc, fake, _, tmp = make(live=True)
        out = svc.spot_order(dict(ORDER))
        self.assertEqual(out['result'], 'PREVIEW_OK', out)
        self.assertTrue(out['test_order']['ok'])
        self.assertIn('/api/v3/order/test', fake.paths('POST'))
        self.assertNotIn('/api/v3/order', fake.paths('POST'))
        self.assertEqual(svc.ledger.get(out['request_id'])['status'], 'PREVIEW')

    def test_short_balance_still_runs_test_order_but_rejects(self):
        svc, fake, _, _ = make(live=True)
        fake.usdc = '5.00000000'
        out = svc.spot_order(dict(ORDER, execute=True))
        self.assertEqual({c['check'] for c in out['checks'] if not c['ok']}, {'balance'})
        self.assertEqual(out['result'], 'REJECTED')
        self.assertTrue(out['test_order']['ok'])
        self.assertIn('/api/v3/order/test', fake.paths('POST'))
        self.assertNotIn('/api/v3/order', fake.paths('POST'))

    def test_execute_with_live_off_is_rejected(self):
        svc, fake, _, _ = make(live=False)
        out = svc.spot_order(dict(ORDER, execute=True))
        self.assertEqual(out['result'], 'REJECTED')
        self.assertIn('BINANCE_LIVE_TRADING=0', out['note'])
        self.assertNotIn('/api/v3/order', fake.paths('POST'))

    def test_live_fill_is_recorded_and_duplicate_is_blocked(self):
        svc, fake, _, tmp = make(live=True)
        out = svc.spot_order(dict(ORDER, execute=True))
        self.assertEqual(out['result'], 'FILLED', out)
        row = svc.ledger.get(out['request_id'])
        self.assertEqual((row['status'], row['binance_order_id']), ('FILLED', '42'))
        self.assertTrue(row['client_order_id'].startswith('mimi-'))
        again = svc.spot_order(dict(ORDER, execute=True))
        self.assertEqual(again['result'], 'REJECTED')
        self.assertIn('no_duplicate', {c['check'] for c in again['checks'] if not c['ok']})
        self.assertEqual(fake.paths('POST').count('/api/v3/order'), 1)
        audit = (Path(tmp) / 'audit.jsonl').read_text()
        self.assertIn('"result": "FILLED"', audit)
        self.assertIn('user asked for a test buy', audit)

    def test_daily_limit_counts_live_orders(self):
        svc, fake, clock, _ = make(live=True)
        self.assertEqual(svc.spot_order(dict(ORDER, execute=True))['result'], 'FILLED')
        clock.t += 700  # next idempotency bucket
        out = svc.spot_order(dict(ORDER, quote_amount=15, execute=True))
        self.assertIn('daily_limit', {c['check'] for c in out['checks'] if not c['ok']})

    def test_timeout_becomes_unknown_and_blocks_until_reconciled(self):
        svc, fake, clock, _ = make(live=True)
        fake.order_mode = 'timeout'
        out = svc.spot_order(dict(ORDER, execute=True))
        self.assertEqual(out['result'], 'UNKNOWN')
        fake.order_mode = 'fill'
        clock.t += 1  # too early to call it absent: must stay UNKNOWN and block
        blocked = svc.spot_order(dict(ORDER, quote_amount=10, execute=True))
        self.assertEqual(blocked['result'], 'REJECTED')
        self.assertIn('no_unknown_orders', {c['check'] for c in blocked['checks'] if not c['ok']})
        self.assertEqual(fake.paths('POST').count('/api/v3/order'), 1)
        clock.t += 30  # past recvWindow: Binance can no longer accept it, absence is final
        again = svc.spot_order(dict(ORDER, quote_amount=10, execute=True))
        self.assertEqual(svc.ledger.get(out['request_id'])['status'], 'REJECTED')
        self.assertEqual(again['result'], 'FILLED', again)

    def test_activity_lists_only_orders_that_reached_binance(self):
        svc, fake, clock, _ = make(live=False)
        svc.spot_order(dict(ORDER, execute=True))  # stopped by the live switch: never sent
        svc.live = True
        fake.order_mode = 'reject'
        clock.t += 700
        svc.spot_order(dict(ORDER, execute=True))  # Binance refused it
        failed = svc.activity(days=1)['failed_orders']
        local = [f for f in failed if 'request_id' in f]
        self.assertEqual(len(local), 1)
        self.assertEqual(local[0]['binance_error'], 'Account has insufficient balance.')

    def test_timeout_that_actually_filled_is_recovered(self):
        svc, fake, clock, _ = make(live=True)
        fake.order_mode = 'timeout'
        out = svc.spot_order(dict(ORDER, execute=True))
        cid = svc.ledger.get(out['request_id'])['client_order_id']
        fake.placed[cid] = {}  # it did reach Binance
        fake.order_mode = 'fill'
        svc.reconcile()
        self.assertEqual(svc.ledger.get(out['request_id'])['status'], 'FILLED')

    def test_binance_refusal_is_rejected_not_unknown(self):
        svc, fake, _, _ = make(live=True)
        fake.order_mode = 'reject'
        out = svc.spot_order(dict(ORDER, execute=True))
        self.assertEqual(out['result'], 'REJECTED')
        self.assertEqual(svc.ledger.get(out['request_id'])['status'], 'REJECTED')

    def test_model_cannot_pass_raw_parameters(self):
        svc, fake, _, _ = make(live=True)
        out = svc.spot_order(dict(ORDER, recvWindow=60000, type='LIMIT'))
        self.assertEqual(out['result'], 'REJECTED')
        self.assertEqual(fake.calls, [])


class DaemonTest(unittest.TestCase):
    def test_responses_and_logs_never_carry_secrets(self):
        svc, fake, _, _ = make(live=True)
        lines = []
        agent = daemon.Agent(svc, daemon.Scrubber([svc.reader, svc.executor]),
                             log=lambda s, flush=True: lines.append(s))
        fake.order_mode = 'reject'
        for op, args in (('status', {}), ('balance', {}), ('activity', {'days': 2}),
                         ('spot_order', dict(ORDER, execute=True))):
            resp = agent.handle({'op': op, 'args': args, 'caller': {'window': 'main'}})
            self.assertTrue(resp['ok'], resp)
            text = json.dumps(resp) + '\n'.join(lines)
            for secret in (RKEY, RSEC, TKEY, TSEC):
                self.assertNotIn(secret, text)
        self.assertIn('op=spot_order', lines[-1])
        self.assertIn('status=REJECTED', lines[-1])

    def test_scrubber_masks_keys_and_signatures(self):
        svc, _, _, _ = make()
        s = daemon.Scrubber([svc.reader, svc.executor])
        self.assertEqual(s.text('k=%s s=%s signature=abc123' % (TKEY, TSEC)),
                         'k=TRAD****ccc2 s=<secret> signature=<hidden>')

    def test_unknown_op_rejected(self):
        svc, _, _, _ = make()
        agent = daemon.Agent(svc, daemon.Scrubber([svc.reader]), log=lambda *a, **k: None)
        self.assertFalse(agent.handle({'op': 'withdraw'})['ok'])

    def test_load_clients_pops_env(self):
        env = {'BINANCE_READ_API_KEY': RKEY, 'BINANCE_READ_API_SECRET': RSEC, 'OTHER': 'x'}
        reader, executor = daemon.load_clients(env)
        self.assertIsNone(executor)
        self.assertEqual(env, {'OTHER': 'x'})


class McpTest(unittest.TestCase):
    def test_tools_with_read_only_hints(self):
        tools = mcp_server.handle_message({'id': 1, 'method': 'tools/list'})['result']['tools']
        self.assertEqual({t['name']: t['annotations']['readOnlyHint'] for t in tools},
                         {'binance_status': True, 'binance_balance': True, 'binance_activity': True,
                          'dca_plan': True, 'binance_spot_order': False})
        order = [t for t in tools if t['name'] == 'binance_spot_order'][0]['inputSchema']
        self.assertFalse(order['additionalProperties'])

    def test_call_forwards_op_only(self):
        seen = []
        resp = mcp_server.handle_message(
            {'id': 2, 'method': 'tools/call', 'params': {'name': 'binance_balance', 'arguments': {}}},
            caller=lambda op, args: seen.append((op, args)) or {'ok': True, 'result': {'assets': []}})
        self.assertEqual(seen, [('balance', {})])
        self.assertFalse(resp['result']['isError'])


if __name__ == '__main__':
    unittest.main()


class FakeFx:
    def __init__(self, rate=7.0):
        self.rate = rate

    def usd_cny(self):
        return {'rate': self.rate, 'source': 'test', 'as_of': 'now', 'stale': False}


def D(x):
    return Decimal(str(x))


class DcaRuleTest(unittest.TestCase):
    def test_first_period_splits_by_weight(self):
        buy = dca.allocate(D(3500), {'QQQ': D(0), 'BTC': D(0)})
        self.assertEqual((buy['QQQ'], buy['BTC']), (D('2975.00'), D('525.00')))

    def test_new_money_fills_the_underweight_side_first_and_never_sells(self):
        # BTC ran up: holdings 2800 QQQ / 1200 BTC (30% BTC). Target after 1750: 4972.5 / 877.5.
        buy = dca.allocate(D(1750), {'QQQ': D(2800), 'BTC': D(1200)})
        self.assertEqual(buy['BTC'], 0)
        self.assertEqual(buy['QQQ'], D(1750))

    def test_partial_gaps_are_split_proportionally(self):
        buy = dca.allocate(D(1000), {'QQQ': D(2000), 'BTC': D(600)})
        self.assertEqual(sum(buy.values()), D(1000))
        self.assertTrue(all(v >= 0 for v in buy.values()))
        self.assertEqual(buy['BTC'], 0)  # BTC 600 is already above its 540 target: no BTC, no selling
        self.assertEqual(buy['QQQ'], D(1000))
        buy = dca.allocate(D(1000), {'QQQ': D(1000), 'BTC': D(100)})
        total = D(2100)
        for a, w in dca.WEIGHTS.items():  # a bought asset is never pushed past its target
            self.assertLessEqual({'QQQ': D(1000), 'BTC': D(100)}[a] + buy[a], w * total + D('0.0001'))

    def test_periods(self):
        from datetime import date
        self.assertEqual(dca.current_period(date(2026, 9, 30))[1], D(3500))
        self.assertEqual(dca.current_period(date(2026, 10, 13))[1], D(3500))
        self.assertEqual(dca.current_period(date(2026, 10, 14))[1], D(1750))
        self.assertEqual(dca.current_period(date(2026, 10, 28))[1], D(1750))
        self.assertIsNone(dca.current_period(date(2026, 11, 11))[1])
        self.assertIsNone(dca.current_period(date(2026, 9, 29))[1])


class FxTest(unittest.TestCase):
    YAHOO = json.dumps({'chart': {'result': [{'meta': {'regularMarketPrice': 6.6987,
                                                        'regularMarketTime': 1790702440}}]}})
    BOC = ('<table><tr><td>货币名称</td></tr><tr><td>美元</td><td>669.87</td><td>669.87</td>'
           '<td>672.69</td><td>672.69</td><td>673.51</td><td>2026/09/30 09:18:08</td><td>09:18:08</td></tr></table>')

    def make(self, answers):
        tmp = tempfile.mkdtemp()

        def get(url, timeout=10):
            a = answers.get('yahoo' if 'yahoo' in url else 'boc')
            if isinstance(a, Exception):
                raise a
            return a
        return fx.FxRate(tmp + '/fx.json', get=get)

    def test_yahoo_first(self):
        r = self.make({'yahoo': self.YAHOO, 'boc': self.BOC}).usd_cny()
        self.assertEqual((r['rate'], r['source']), (6.6987, 'Yahoo USDCNY=X'))

    def test_boc_fallback_uses_selling_rate(self):
        r = self.make({'yahoo': OSError('down'), 'boc': self.BOC}).usd_cny()
        self.assertEqual((r['rate'], r['source'], r['stale']), (6.7269, '中行牌价 现汇卖出价', False))

    def test_cache_then_refuse(self):
        f = self.make({'yahoo': self.YAHOO})
        f.usd_cny()
        f._get = lambda url, timeout=10: (_ for _ in ()).throw(OSError('offline'))
        r = f.usd_cny()
        self.assertTrue(r['stale'])
        self.assertEqual(r['rate'], 6.6987)
        with self.assertRaises(fx.FxUnavailable):
            self.make({'yahoo': OSError('x'), 'boc': OSError('y')}).usd_cny()

    def test_absurd_rate_rejected(self):
        bad = json.dumps({'chart': {'result': [{'meta': {'regularMarketPrice': 0.14, 'regularMarketTime': 1}}]}})
        r = self.make({'yahoo': bad, 'boc': self.BOC}).usd_cny()
        self.assertEqual(r['source'], '中行牌价 现汇卖出价')


class DcaPlanTest(unittest.TestCase):
    def test_day0_plan_from_real_holdings(self):
        svc, fake, clock, _ = make()
        clock.t = 1790700000.0  # 2026-09-30 +08
        svc.fx = FakeFx(7.0)
        svc.refresh()
        # 150 buys of 0.01 and 50 sells of 0.01 across two pages -> 1 share = 500 USD = 3500 RMB
        fake.equity_trades = [{'symbol': 'QQQ', 'side': 'BUY', 'qty': '0.01'}] * 150 + \
            [{'symbol': 'QQQ', 'side': 'SELL', 'qty': '0.01'}] * 50
        plan = svc.dca_plan()
        self.assertEqual(plan['mode'], 'DRY RUN')
        self.assertEqual(plan['invest_rmb'], '3500')
        # holdings: BTC 0.001 * 100000 = 100 USD = 700 RMB; QQQ 3500 RMB; total after = 7700
        # targets: QQQ 6545 (gap 3045), BTC 1155 (gap 455) -> exactly 3500
        self.assertEqual(plan['suggestion']['QQQ']['rmb'], '3045')
        self.assertEqual(plan['suggestion']['BTC']['rmb'], '455')
        self.assertEqual(plan['holdings']['QQQ']['qty'], '1')
        self.assertEqual(fake.paths('GET').count('/sapi/v1/equity/trade/history'), 2)
        self.assertEqual(plan['holdings']['QQQ']['price_usd'], '500')
        self.assertNotIn('/api/v3/order', fake.paths('POST'))
        self.assertNotIn('/api/v3/order/test', fake.paths('POST'))

    def test_explicit_amount_and_cash_warning(self):
        svc, fake, clock, _ = make()
        svc.fx = FakeFx(7.0)
        fake.usdc = '10.00000000'
        plan = svc.dca_plan(invest_amount=1750)
        self.assertEqual(plan['invest_rmb'], '1750')
        self.assertTrue(any('transfer from Funding' in w for w in plan['warnings']))

    def test_qqq_trades_unreadable_is_flagged(self):
        svc, fake, clock, _ = make()
        svc.fx = FakeFx(7.0)
        fake.equity_trades = None

        def broken(method, url, headers, timeout, _orig=fake):
            if 'trade/history' in url:
                return 400, '{"code": -1002, "msg": "not authorized"}'
            return _orig(method, url, headers, timeout)
        svc.reader._transport = broken
        plan = svc.dca_plan(invest_amount=3500)
        self.assertTrue(any('QQQ holdings unreadable' in w for w in plan['warnings']))
