"""Deterministic risk engine for Spot orders. Pure code: no network, no LLM.

Every check is evaluated and reported; any failing check rejects the order.
Limits are fixed here on purpose -- changing them is a code change, not a prompt.
Amounts are in the symbol's quote stablecoin (USDC / USDT), counted at par.
"""
from decimal import Decimal, InvalidOperation

ALLOWED_SYMBOLS = {'BTCUSDC': ('BTC', 'USDC'), 'BTCUSDT': ('BTC', 'USDT')}
SIDES = ('BUY', 'SELL')
MAX_SINGLE_ORDER_USD = Decimal('20')
MAX_DAILY_ORDER_USD = Decimal('30')
MAX_DECIMALS = 8


def to_decimal(value):
    """Decimal from a JSON number or string; None when it is not a finite number."""
    if isinstance(value, bool):
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _filters(symbol_info):
    return {f.get('filterType'): f for f in (symbol_info or {}).get('filters', [])}


def floor_step(value, step):
    return (value // step) * step if step > 0 else value


def evaluate(req, ctx):
    """req: symbol, side, quote_amount (Decimal or None).
    ctx: security_blocked, spot_trade, symbol_info, price (Decimal|None), balances {asset: Decimal free},
    daily_used (Decimal), duplicate (bool), unknown_orders (int).
    Returns {'ok', 'checks': [{'check', 'ok', 'detail'}], 'estimated_qty', 'price'}."""
    checks = []

    def check(name, ok, detail=''):
        checks.append({'check': name, 'ok': bool(ok), 'detail': detail})
        return bool(ok)

    symbol, side, amount = req.get('symbol'), req.get('side'), req.get('quote_amount')
    pair = ALLOWED_SYMBOLS.get(symbol)
    check('symbol_allowed', pair, '%s; allowed: %s' % (symbol, ', '.join(ALLOWED_SYMBOLS)))
    check('side_valid', side in SIDES, str(side))
    amount_ok = check('amount_valid', amount is not None and amount > 0 and -amount.as_tuple().exponent <= MAX_DECIMALS,
                      'quote_amount=%s (positive, at most %d decimals)' % (amount, MAX_DECIMALS))
    if amount_ok:
        check('single_order_limit', amount <= MAX_SINGLE_ORDER_USD, '%s <= %s' % (amount, MAX_SINGLE_ORDER_USD))
        used = ctx.get('daily_used', Decimal(0))
        check('daily_limit', used + amount <= MAX_DAILY_ORDER_USD,
              'already %s today + %s <= %s' % (used, amount, MAX_DAILY_ORDER_USD))
    check('security_not_blocked', not ctx.get('security_blocked', True),
          'withdrawal / futures / margin / transfer permission must be off')
    check('spot_trade_permission', ctx.get('spot_trade'), 'executor key has Spot trading enabled')

    info = ctx.get('symbol_info')
    tradable = bool(info) and info.get('status') == 'TRADING' and info.get('isSpotTradingAllowed', False) \
        and 'MARKET' in info.get('orderTypes', []) and info.get('quoteOrderQtyMarketAllowed', False)
    check('symbol_tradable', tradable, 'status=%s' % ((info or {}).get('status')))

    price = ctx.get('price')
    check('price_available', price is not None and price > 0, 'last price %s' % price)

    est_qty = None
    if tradable and amount_ok and price:
        f = _filters(info)
        notional = f.get('NOTIONAL') or {}
        min_n = to_decimal(notional.get('minNotional')) if notional.get('applyMinToMarket', True) else None
        max_n = to_decimal(notional.get('maxNotional')) if notional.get('applyMaxToMarket', False) else None
        legacy = f.get('MIN_NOTIONAL') or {}
        if min_n is None and legacy.get('applyToMarket', True):
            min_n = to_decimal(legacy.get('minNotional'))
        check('min_notional', min_n is None or amount >= min_n, '%s >= %s' % (amount, min_n))
        if max_n:
            check('max_notional', amount <= max_n, '%s <= %s' % (amount, max_n))

        lot = f.get('MARKET_LOT_SIZE') or {}
        if not to_decimal(lot.get('stepSize')):
            lot = f.get('LOT_SIZE') or {}
        step = to_decimal(lot.get('stepSize')) or Decimal(0)
        min_q, max_q = to_decimal(lot.get('minQty')) or Decimal(0), to_decimal(lot.get('maxQty'))
        est_qty = floor_step(amount / price, step)
        check('quantity_precision', est_qty >= min_q and est_qty > 0 and (not max_q or est_qty <= max_q),
              'estimated %s (step %s, min %s, max %s)' % (est_qty, step, min_q, max_q))

    if pair and amount_ok and side in SIDES:
        base, quote = pair
        free = ctx.get('balances', {})
        if side == 'BUY':
            have = free.get(quote, Decimal(0))
            check('balance', have >= amount, 'free %s %s >= %s' % (have, quote, amount))
        elif price:
            need = amount / price
            have = free.get(base, Decimal(0))
            check('balance', have >= need, 'free %s %s >= ~%s' % (have, base, need.quantize(Decimal('1e-8'))))
        else:
            check('balance', False, 'no price to size the sell')

    check('no_duplicate', not ctx.get('duplicate'), 'same symbol/side/amount already active in this 10-minute window')
    check('no_unknown_orders', not ctx.get('unknown_orders'),
          '%s earlier order(s) still UNKNOWN; resolve before placing another' % ctx.get('unknown_orders', 0))
    return {'ok': all(c['ok'] for c in checks), 'checks': checks, 'estimated_qty': est_qty, 'price': price}
