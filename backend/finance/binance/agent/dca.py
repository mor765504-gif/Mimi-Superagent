"""Fixed DCA plan and its allocation rule. Pure code: no network, no LLM, no orders.

Plan (fixed by the user, 2026-09-30): 7000 RMB in total, QQQ 85% / BTC Spot 15%,
Day 0 = 2026-09-30: 3500 on Day 0, 1750 on Day 14, 1750 on Day 28.
Rule: new money only fills the gaps to the target weights; nothing is ever sold.
"""
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal

TOTAL_RMB = Decimal('7000')
WEIGHTS = {'QQQ': Decimal('0.85'), 'BTC': Decimal('0.15')}
DAY0 = date(2026, 9, 30)
SCHEDULE = ((0, Decimal('3500')), (14, Decimal('1750')), (28, Decimal('1750')))
PERIOD_DAYS = 14


def current_period(today):
    """-> (label, scheduled amount, next date or None); amount None when outside the plan."""
    days = (today - DAY0).days
    if days < 0:
        return 'not started (Day 0 is %s)' % DAY0, None, DAY0
    for i, (day, amount) in enumerate(SCHEDULE):
        if day <= days < day + PERIOD_DAYS:
            nxt = SCHEDULE[i + 1][0] if i + 1 < len(SCHEDULE) else None
            return ('Day %d (%s)' % (day, DAY0 + timedelta(days=day)), amount,
                    DAY0 + timedelta(days=nxt) if nxt is not None else None)
    return 'plan finished (last period was Day %d)' % SCHEDULE[-1][0], None, None


def allocate(invest, holdings):
    """invest: Decimal RMB; holdings: {'QQQ': Decimal RMB, 'BTC': Decimal RMB}.
    Each asset's gap = weight * (holdings total + invest) - its holding, floored at 0; the new money
    is split in proportion to the gaps. The gaps always sum to at least `invest`, so no asset is
    bought past its target and nothing needs selling."""
    total_after = sum(holdings.values(), Decimal(0)) + invest
    gaps = {a: max(Decimal(0), w * total_after - holdings.get(a, Decimal(0))) for a, w in WEIGHTS.items()}
    gap_sum = sum(gaps.values(), Decimal(0))
    if gap_sum == 0:
        return {a: invest * w for a, w in WEIGHTS.items()}
    return {a: invest * g / gap_sum for a, g in gaps.items()}


def money(d, places='1'):
    return d.quantize(Decimal(places), rounding=ROUND_DOWN)
