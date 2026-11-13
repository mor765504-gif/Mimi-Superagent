"""Binance operations behind the four 秘秘 tools.

status / balance / activity use the reader key only. spot_order runs the risk
engine and Binance's test-order endpoint; it places a real order only when
execute=true, BINANCE_LIVE_TRADING=1 and every check passes. Outputs are
already-shaped dicts, never raw Binance JSON.
"""
import hashlib
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import dca
import risk
from client import RECV_WINDOW, BinanceError, Unknown
from ledger import Duplicate, audit

TZ = timezone(timedelta(hours=8))
BUCKET_SECONDS = 600
# apiRestrictions flags that must be off; any one on puts trading in SECURITY_BLOCKED.
FORBIDDEN = {
    'enableWithdrawals': 'withdrawal', 'enableInternalTransfer': 'internal_transfer',
    'permitsUniversalTransfer': 'universal_transfer', 'enableMargin': 'margin', 'enableFutures': 'futures',
    'enableVanillaOptions': 'options', 'enablePortfolioMarginTrading': 'portfolio_margin',
}
QQQ_BUYABLE = {'TRADABLE', 'TRADING', 'FULL', 'ENABLED', 'TRUE', 'BUY', 'BUY_ONLY', 'BUY_AND_SELL', 'ALL'}
ORDER_STATUS = {'NEW': 'SUBMITTED', 'PARTIALLY_FILLED': 'PARTIALLY_FILLED', 'FILLED': 'FILLED',
                'CANCELED': 'CANCELLED', 'PENDING_CANCEL': 'SUBMITTED', 'REJECTED': 'REJECTED',
                'EXPIRED': 'CANCELLED', 'EXPIRED_IN_MATCH': 'CANCELLED'}
FAILED_BINANCE = {'CANCELED', 'REJECTED', 'EXPIRED', 'EXPIRED_IN_MATCH'}
STABLE = {'USDT', 'USDC', 'FDUSD', 'TUSD', 'BUSD', 'USD1'}
MAX_ACTIVITY_SYMBOLS = 10


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, TZ).isoformat(timespec='seconds') if ms else None


def num(value):
    """Binance decimal string -> plain string without trailing zeros."""
    d = risk.to_decimal(value)
    if d is None:
        return value
    s = format(d.normalize(), 'f')
    return s


def _find_symbol(obj, symbol):
    if isinstance(obj, dict):
        if str(obj.get('symbol', '')).upper() == symbol:
            return obj
        obj = list(obj.values())
    if isinstance(obj, list):
        for item in obj:
            hit = _find_symbol(item, symbol)
            if hit is not None:
                return hit
    return None


def qqq_buyable(entry):
    if not entry:
        return False, None
    raw = entry.get('tradability', entry.get('status'))
    t = str(raw).upper()
    if t.startswith(('NOT', 'NON', 'UN', 'NO_')) or 'SELL_ONLY' in t or 'HALT' in t or 'SUSPEND' in t:
        return False, raw
    return (t in QQQ_BUYABLE or 'BUY' in t), raw


class Service:
    def __init__(self, reader, executor, ledger, audit_path, live=False, clock=time.time, fx=None):
        self.reader, self.executor, self.ledger, self.fx = reader, executor, ledger, fx
        self.audit_path, self.live, self._clock = audit_path, live, clock
        self.cap = {'mode': 'UNAVAILABLE', 'checked_at': None, 'error': 'not checked yet'}

    # ---------- capability ----------
    def refresh(self, stocks=True):
        cap = {'connected': False, 'spot_read': False, 'spot_trade': False, 'withdrawal': None, 'futures': None,
               'margin': None, 'transfer': None, 'stocks': self.cap.get('stocks', False),
               'qqq': self.cap.get('qqq', False), 'security_blocked': True, 'warnings': [],
               'checked_at': iso(int(self._clock() * 1000))}
        for k in ('stocks_detail', 'qqq_tradability'):
            if k in self.cap:
                cap[k] = self.cap[k]
        try:
            self.reader.public('/api/v3/ping')
            cap['connected'] = True
            self.reader.sync_time()
            if self.executor:
                self.executor.offset_ms = self.reader.offset_ms
            restrictions = {'reader': self.reader.signed('GET', '/sapi/v1/account/apiRestrictions')}
            if self.executor and not self.executor.same_key(self.reader):
                restrictions['executor'] = self.executor.signed('GET', '/sapi/v1/account/apiRestrictions')
            elif self.executor:
                restrictions['executor'] = restrictions['reader']
                cap['warnings'].append('one API key serves both reader and executor roles')
            on = sorted({name for r in restrictions.values() for flag, name in FORBIDDEN.items() if r.get(flag)})
            cap['withdrawal'] = 'withdrawal' in on
            cap['futures'] = 'futures' in on
            cap['margin'] = 'margin' in on
            cap['transfer'] = any(n.endswith('transfer') for n in on)
            cap['forbidden_permissions_on'] = on
            cap['security_blocked'] = bool(on)
            account = self.reader.signed('GET', '/api/v3/account', {'omitZeroBalances': 'true'})
            cap['spot_read'] = bool(restrictions['reader'].get('enableReading'))
            ex = restrictions.get('executor') or {}
            cap['spot_trade'] = bool(self.executor and ex.get('enableSpotAndMarginTrading') and account.get('canTrade'))
            if not all(r.get('ipRestrict') for r in restrictions.values()):
                cap['warnings'].append('API key has no IP whitelist; restrict it to the VPS address')
            cap['api_keys'] = {role: c.key_masked for role, c in
                               (('reader', self.reader), ('executor', self.executor)) if c}
        except (BinanceError, Unknown, OSError, KeyError, ValueError) as exc:
            cap['error'] = str(exc)
        if stocks and cap['connected']:
            cap.update(self._stocks())
        cap['mode'] = ('UNAVAILABLE' if cap.get('error') else 'SECURITY_BLOCKED' if cap['security_blocked']
                       else 'live' if self.live else 'dry-run')
        self.cap = cap
        return cap

    def _stocks(self):
        try:
            data = self.reader.keyed('/sapi/v1/equity/market/exchangeInfo', {'symbol': 'QQQ'})
        except (BinanceError, Unknown, OSError) as exc:
            return {'stocks': False, 'qqq': False, 'stocks_detail': str(exc)}
        ok, raw = qqq_buyable(_find_symbol(data, 'QQQ'))
        return {'stocks': True, 'qqq': ok, 'qqq_tradability': raw, 'stocks_detail': 'equity exchangeInfo reachable'}

    def status(self):
        cap = dict(self.refresh())
        cap['live_trading_enabled'] = self.live
        cap['unknown_orders'] = len(self.ledger.pending_reconciliation())
        cap['limits'] = {'max_single_order': str(risk.MAX_SINGLE_ORDER_USD),
                         'max_daily_order': str(risk.MAX_DAILY_ORDER_USD),
                         'symbols': sorted(risk.ALLOWED_SYMBOLS)}
        return cap

    # ---------- reads ----------
    def balance(self):
        account = self.reader.signed('GET', '/api/v3/account', {'omitZeroBalances': 'true'})
        assets = [{'asset': b['asset'], 'free': num(b['free']), 'locked': num(b['locked'])}
                  for b in account.get('balances', [])
                  if (risk.to_decimal(b.get('free')) or 0) + (risk.to_decimal(b.get('locked')) or 0) > 0]
        opens = self.reader.signed('GET', '/api/v3/openOrders')
        return {'assets': assets, 'open_orders': [self._order(o) for o in opens],
                'updated_at': iso(account.get('updateTime') or int(self._clock() * 1000))}

    def _order(self, o):
        return {'symbol': o.get('symbol'), 'side': o.get('side'), 'type': o.get('type'), 'status': o.get('status'),
                'price': num(o.get('price')), 'orig_qty': num(o.get('origQty')),
                'executed_qty': num(o.get('executedQty')), 'quote_filled': num(o.get('cummulativeQuoteQty')),
                'order_id': o.get('orderId'), 'client_order_id': o.get('clientOrderId'), 'time': iso(o.get('time'))}

    def _activity_symbols(self, symbol):
        if symbol:
            return [symbol.upper()]
        wanted = list(risk.ALLOWED_SYMBOLS)
        account = self.reader.signed('GET', '/api/v3/account', {'omitZeroBalances': 'true'})
        for b in account.get('balances', []):
            if b['asset'] not in STABLE and b['asset'] != 'BTC' and not b['asset'].startswith('LD'):
                wanted += [b['asset'] + 'USDT', b['asset'] + 'USDC']
        info = self.reader.public('/api/v3/exchangeInfo', {'symbols': '["%s"]' % '","'.join(wanted[:40]),
                                                           'showPermissionSets': 'false'}) if len(wanted) > 2 else None
        if info:
            listed = {s['symbol'] for s in info.get('symbols', [])}
            wanted = [s for s in wanted if s in listed or s in risk.ALLOWED_SYMBOLS]
        return wanted[:MAX_ACTIVITY_SYMBOLS]

    def activity(self, days=7, symbol=None):
        days = max(1, min(int(days or 7), 90))
        since = int(self._clock() * 1000) - days * 86400000
        orders, fills, errors = [], [], []
        try:
            symbols = self._activity_symbols(symbol)
        except (BinanceError, Unknown) as exc:
            symbols, errors = list(risk.ALLOWED_SYMBOLS), ['symbol discovery: %s' % exc]
        for sym in symbols:
            try:
                orders += [o for o in self.reader.signed('GET', '/api/v3/allOrders', {'symbol': sym, 'limit': 1000})
                           if (o.get('time') or 0) >= since]
                fills += [t for t in self.reader.signed('GET', '/api/v3/myTrades', {'symbol': sym, 'limit': 1000})
                          if (t.get('time') or 0) >= since]
            except (BinanceError, Unknown) as exc:
                errors.append('%s: %s' % (sym, exc))
        fees = {}
        for t in fills:
            fees[t['commissionAsset']] = fees.get(t['commissionAsset'], Decimal(0)) + Decimal(t['commission'])
        failed = [self._order(o) for o in orders if o.get('status') in FAILED_BINANCE]
        # Only orders that reached Binance: an order Binance refused, or one whose outcome is UNKNOWN.
        # Requests stopped by the risk engine or the live switch never left this server; listing them
        # here made the model believe the user had placed orders.
        local = [{'request_id': r['request_id'], 'symbol': r['symbol'], 'side': r['side'], 'amount': r['amount'],
                  'status': r['status'], 'time': iso(r['created_at']),
                  'binance_error': json.loads(r['detail'] or '{}').get('binance_msg')}
                 for r in self.ledger.since(since, ('REJECTED', 'UNKNOWN'))
                 if r['status'] == 'UNKNOWN' or 'binance_code' in json.loads(r['detail'] or '{}')]
        orders.sort(key=lambda o: o.get('time') or 0, reverse=True)
        fills.sort(key=lambda t: t.get('time') or 0, reverse=True)
        return {'days': days, 'symbols': symbols,
                'orders': [self._order(o) for o in orders],
                'fills': [{'symbol': t['symbol'], 'side': 'BUY' if t.get('isBuyer') else 'SELL',
                           'price': num(t['price']), 'qty': num(t['qty']), 'quote_qty': num(t['quoteQty']),
                           'fee': num(t['commission']), 'fee_asset': t['commissionAsset'],
                           'order_id': t.get('orderId'), 'time': iso(t.get('time'))} for t in fills],
                'fees': {a: num(v) for a, v in fees.items()},
                'failed_orders': failed + local, 'errors': errors}

    # ---------- DCA plan (advice only) ----------
    def _qqq_position(self):
        """QQQ shares from Stocks trade history (Binance has no Stocks holdings endpoint): filled buys minus
        filled sells since 30 days before Day 0, paged 100 at a time. Returns (quantity, error or None)."""
        start = int(datetime(dca.DAY0.year, dca.DAY0.month, dca.DAY0.day, tzinfo=TZ).timestamp() * 1000) - 30 * 86400000
        end, qty, page = int(self._clock() * 1000), Decimal(0), 1
        while True:
            try:
                data = self.reader.signed('GET', '/sapi/v1/equity/trade/history',
                                          {'symbol': 'QQQ', 'startTime': start, 'endTime': end,
                                           'current': page, 'size': 100})
            except (BinanceError, Unknown) as exc:
                return Decimal(0), str(exc)
            rows = (data or {}).get('rows') or []
            for t in rows:
                q = risk.to_decimal(t.get('qty'))
                if str(t.get('symbol', 'QQQ')).upper() == 'QQQ' and q is not None:
                    qty += q if str(t.get('side')).upper() == 'BUY' else -q
            if len(rows) < 100 or page * 100 >= int((data or {}).get('total') or 0) or page >= 50:
                return qty, None
            page += 1

    def _qqq_price(self):
        try:
            data = self.reader.keyed('/sapi/v1/equity/market/quote', {'symbol': 'QQQ'})
        except (BinanceError, Unknown) as exc:
            return None, str(exc)
        q = _find_symbol(data, 'QQQ') or (data if isinstance(data, dict) else {})
        for k in ('price', 'lastPrice', 'last', 'close'):
            if risk.to_decimal(q.get(k)):
                return risk.to_decimal(q[k]), None
        bid, ask = risk.to_decimal(q.get('bidPrice', q.get('bid'))), risk.to_decimal(q.get('askPrice', q.get('ask')))
        if bid and ask:
            return (bid + ask) / 2, None
        return None, 'no price field in quote'

    def dca_plan(self, invest_amount=None):
        today = datetime.fromtimestamp(self._clock(), TZ).date()
        period, scheduled, next_date = dca.current_period(today)
        invest = risk.to_decimal(invest_amount) if invest_amount not in (None, '') else scheduled
        if invest is None or invest <= 0:
            return {'mode': 'DRY RUN', 'period': period, 'error': 'no amount for this period; give invest_amount'}
        fx = self.fx.usd_cny()
        rate = Decimal(str(fx['rate']))
        warnings = []

        account = self.reader.signed('GET', '/api/v3/account', {'omitZeroBalances': 'true'})
        free = {b['asset']: (risk.to_decimal(b['free']) or Decimal(0)) + (risk.to_decimal(b['locked']) or Decimal(0))
                for b in account.get('balances', [])}
        btc_price = risk.to_decimal(self.reader.public('/api/v3/ticker/price', {'symbol': 'BTCUSDT'})['price'])
        btc_qty = free.get('BTC', Decimal(0))
        qqq_qty, qqq_err = self._qqq_position()
        if qqq_err:
            warnings.append('QQQ holdings unreadable (%s); counted as 0' % qqq_err)
        qqq_price, price_err = self._qqq_price()
        if qqq_qty and qqq_price is None:
            warnings.append('QQQ price unavailable (%s); holding counted as 0' % price_err)
        usd = {'BTC': btc_qty * btc_price, 'QQQ': qqq_qty * qqq_price if qqq_price else Decimal(0)}
        rmb = {a: v * rate for a, v in usd.items()}
        buy = dca.allocate(invest, rmb)

        cash_usd = free.get('USDT', Decimal(0)) + free.get('USDC', Decimal(0))
        invest_usd = invest / rate
        if cash_usd < invest_usd:
            warnings.append('spot USDT+USDC %s < %s needed; transfer from Funding before buying'
                            % (dca.money(cash_usd, '0.01'), dca.money(invest_usd, '0.01')))
        btc_min = Decimal(5)
        if 0 < buy['BTC'] / rate < btc_min:
            warnings.append('BTC portion below Binance minimum order (%s USDT)' % btc_min)
        if not self.cap.get('qqq'):
            warnings.append('QQQ not confirmed tradable in the last capability check')
        holdings_total = sum(rmb.values(), Decimal(0))
        return {
            'mode': 'DRY RUN',
            'period': period, 'scheduled_rmb': str(scheduled) if scheduled else None,
            'next_date': str(next_date) if next_date else None,
            'invest_rmb': str(dca.money(invest)), 'invest_usdt': str(dca.money(invest_usd, '0.01')),
            'fx': {'usd_cny': fx['rate'], 'source': fx['source'], 'as_of': fx['as_of'], 'stale': fx.get('stale', False)},
            'holdings': {
                'BTC': {'qty': num(btc_qty), 'price_usdt': num(btc_price), 'value_rmb': str(dca.money(rmb['BTC']))},
                'QQQ': {'qty': num(qqq_qty), 'price_usd': num(qqq_price) if qqq_price else None,
                        'value_rmb': str(dca.money(rmb['QQQ'])), 'source': 'Stocks trade history'},
                'total_rmb': str(dca.money(holdings_total)),
                'weights_now': {a: str(dca.money(v / holdings_total * 100, '0.1')) + '%' for a, v in rmb.items()}
                if holdings_total else None,
                'spot_cash_usdt': num(cash_usd)},
            'target_weights': {a: str(w * 100) + '%' for a, w in dca.WEIGHTS.items()},
            'suggestion': {a: {'rmb': str(dca.money(v)), 'usdt': str(dca.money(v / rate, '0.01'))} for a, v in buy.items()},
            'rule': 'new money fills the gaps to 85/15; nothing is sold',
            'plan': {'total_rmb': str(dca.TOTAL_RMB), 'day0': str(dca.DAY0),
                     'schedule': ['Day %d: %s' % (d, a) for d, a in dca.SCHEDULE]},
            'warnings': warnings,
        }

    # ---------- orders ----------
    def _day_start_ms(self):
        now = datetime.fromtimestamp(self._clock(), TZ)
        return int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)

    def reconcile(self):
        """Look up unresolved sends, including crash remnants, using their original identity.

        Only a completed transport failure records an upper bound on signing time.
        A crash row's updated_at precedes signing and cannot prove expiry or absence.
        """
        for row in self.ledger.pending_reconciliation():
            if not row['client_order_id']:
                continue
            detail = json.loads(row['detail'] or '{}')
            sent_by = detail.get('sent_by_ms')
            try:
                o = self.executor.signed('GET', '/api/v3/order', {'symbol': row['symbol'],
                                                                   'origClientOrderId': row['client_order_id']})
            except BinanceError as exc:
                if (exc.code == -2013 and row['status'] == 'UNKNOWN' and not row['binance_order_id']
                        and sent_by is not None
                        and self.executor.now_ms() > int(sent_by) + RECV_WINDOW + 5000):
                    self.ledger.update(row['request_id'], 'REJECTED', detail={'resolution': 'confirmed not placed'})
                continue
            except Unknown:
                continue
            self.ledger.update(row['request_id'], ORDER_STATUS.get(o.get('status'), 'UNKNOWN'),
                               binance_order_id=o.get('orderId'), detail={'binance_status': o.get('status')})

    def spot_order(self, args, caller=None):
        allowed = {'symbol', 'side', 'quote_amount', 'reason', 'execute'}
        extra = sorted(set(args) - allowed)
        if extra:
            return {'result': 'REJECTED', 'error': 'unsupported fields: %s' % ', '.join(extra)}
        symbol, side = str(args.get('symbol', '')).upper(), str(args.get('side', '')).upper()
        amount = risk.to_decimal(args.get('quote_amount'))
        reason = str(args.get('reason') or '')[:300]
        execute = args.get('execute') is True
        request_id = uuid.uuid4().hex
        if not self.executor:
            return {'result': 'REJECTED', 'error': 'no executor key configured'}
        if self.ledger.pending_reconciliation():
            self.reconcile()
        self.refresh(stocks=False)
        cap = self.cap
        ctx = {'security_blocked': cap.get('security_blocked', True) or bool(cap.get('error')),
               'spot_trade': cap.get('spot_trade'), 'unknown_orders': len(self.ledger.pending_reconciliation())}
        errors = []
        try:
            info = self.reader.public('/api/v3/exchangeInfo', {'symbol': symbol}) if symbol in risk.ALLOWED_SYMBOLS else {}
            ctx['symbol_info'] = _find_symbol(info.get('symbols', []), symbol)
            ctx['price'] = risk.to_decimal(self.reader.public('/api/v3/ticker/price', {'symbol': symbol})['price']) \
                if ctx['symbol_info'] else None
            account = self.reader.signed('GET', '/api/v3/account', {'omitZeroBalances': 'true'})
            ctx['balances'] = {b['asset']: risk.to_decimal(b['free']) for b in account.get('balances', [])}
        except (BinanceError, Unknown, KeyError) as exc:
            errors.append(str(exc))
        key = hashlib.sha256(('%s|%s|%s|%d' % (symbol, side, amount, int(self._clock() // BUCKET_SECONDS))).encode()
                             ).hexdigest()[:32]
        ctx['duplicate'] = self.ledger.active_for_key(key)
        ctx['daily_used'] = sum((Decimal(r['amount']) for r in self.ledger.used_since(self._day_start_ms())), Decimal(0))
        verdict = risk.evaluate({'symbol': symbol, 'side': side, 'quote_amount': amount}, ctx)
        out = {'request_id': request_id, 'mode': cap.get('mode'), 'symbol': symbol, 'side': side,
               'quote_amount': num(amount) if amount is not None else args.get('quote_amount'),
               'price': num(verdict['price']) if verdict['price'] else None,
               'estimated_qty': num(verdict['estimated_qty']) if verdict['estimated_qty'] is not None else None,
               'checks': verdict['checks'], 'errors': errors}
        params = {'symbol': symbol, 'side': side, 'type': 'MARKET', 'quoteOrderQty': num(amount)}
        ok = verdict['ok'] and not errors
        # test-order does not check funds, so a preview that fails only on balance still validates the
        # parameters and the trading permission; the order itself stays rejected.
        failed = {c['check'] for c in verdict['checks'] if not c['ok']}
        if not errors and failed <= {'balance'}:
            try:
                test = self.executor.signed('POST', '/api/v3/order/test', dict(params, computeCommissionRates='true'))
                out['test_order'] = {'ok': True, 'commission': test.get('standardCommissionForOrder') or test}
            except (BinanceError, Unknown) as exc:
                out['test_order'] = {'ok': False, 'error': str(exc)}
                ok = False
        source = 'live' if execute else 'preview'
        record = {'kind': source, 'request_id': request_id, 'caller': caller or {}, 'request': dict(args),
                  'risk_ok': ok, 'checks': verdict['checks'], 'errors': errors}

        if not execute or not ok:
            status = 'PREVIEW' if ok else 'REJECTED'
            self.ledger.insert(request_id, key, symbol, side, amount if amount is not None else '0', status, source,
                               reason, detail={'checks_failed': [c['check'] for c in verdict['checks'] if not c['ok']]})
            out['result'] = 'PREVIEW_OK' if ok else 'REJECTED'
            out['note'] = 'dry-run: nothing was sent to the order book' if not execute else 'rejected by risk checks'
            audit(self.audit_path, dict(record, result=out['result']))
            return out
        if not self.live:
            self.ledger.insert(request_id, key, symbol, side, amount, 'REJECTED', source, reason,
                               detail={'why': 'live trading disabled'})
            out['result'] = 'REJECTED'
            out['note'] = 'live trading is disabled (BINANCE_LIVE_TRADING=0); preview passed, no order placed'
            audit(self.audit_path, dict(record, result='REJECTED', why='live disabled'))
            return out
        return self._place(out, record, request_id, key, symbol, side, amount, reason, params)

    def _place(self, out, record, request_id, key, symbol, side, amount, reason, params):
        client_order_id = 'mimi-' + request_id[:24]
        try:
            self.ledger.insert(request_id, key, symbol, side, amount, 'APPROVED', 'live', reason,
                               client_order_id=client_order_id)
        except Duplicate:
            out['result'] = 'REJECTED'
            out['note'] = 'duplicate request: an identical order is already active'
            audit(self.audit_path, dict(record, result='REJECTED', why='duplicate'))
            return out
        self.ledger.update(request_id, 'SUBMITTED')
        try:
            resp = self.executor.signed('POST', '/api/v3/order', dict(params, newClientOrderId=client_order_id,
                                                                       newOrderRespType='FULL'))
        except BinanceError as exc:
            self.ledger.update(request_id, 'REJECTED', detail={'binance_code': exc.code, 'binance_msg': exc.msg})
            out.update(result='REJECTED', note='Binance refused the order', binance_error=str(exc))
            audit(self.audit_path, dict(record, result='REJECTED', binance_error=str(exc)))
            return out
        except Unknown as exc:
            # Upper bound on the timestamp that was signed: reconcile may only call it absent after
            # this plus recvWindow, when Binance must reject the request if it ever arrives.
            self.ledger.update(request_id, 'UNKNOWN', detail={'transport': str(exc),
                                                              'sent_by_ms': self.executor.now_ms()})
            out.update(result='UNKNOWN', client_order_id=client_order_id,
                       note='no answer from Binance; the order may exist. It will be looked up before any new '
                            'order; do not resend.')
            audit(self.audit_path, dict(record, result='UNKNOWN', transport=str(exc)))
            return out
        status = ORDER_STATUS.get(resp.get('status'), 'UNKNOWN')
        order = {'order_id': resp.get('orderId'), 'client_order_id': client_order_id,
                 'binance_status': resp.get('status'), 'executed_qty': num(resp.get('executedQty')),
                 'quote_filled': num(resp.get('cummulativeQuoteQty')),
                 'fills': [{'price': num(f['price']), 'qty': num(f['qty']), 'fee': num(f['commission']),
                            'fee_asset': f['commissionAsset']} for f in resp.get('fills', [])]}
        self.ledger.update(request_id, status, binance_order_id=resp.get('orderId'), detail={'order': order})
        out.update(result=status, order=order)
        audit(self.audit_path, dict(record, result=status, order=order, binance_response=resp))
        return out
