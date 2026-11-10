"""Pure exponential-backoff-with-jitter helper for the spool drain daemon.

`compute_backoff(attempt, base, cap, rng)` is deliberately stateless and
side-effect free: the caller owns the retry-attempt counter (increment it
each cycle that stops early on CoreUnavailable/CoreError, reset it to 0 on
any cycle that runs to completion). Full-jitter strategy:

    delay = rng() * min(cap, base * 2 ** attempt)

so delay is always in [0, cap] and its ceiling doubles with `attempt` until
it saturates at `cap` (default 1s -> 60s).
"""


def compute_backoff(attempt, base=1.0, cap=60.0, rng=None):
    if rng is None:
        import random
        rng = random.random
    if attempt < 0:
        raise ValueError("attempt must be >= 0")
    import math
    if not math.isfinite(base) or not math.isfinite(cap) or base < 0 or cap < 0:
        raise ValueError("base and cap must be finite and >= 0")
    if base == 0 or cap == 0:
        ceiling = 0.0
    elif base >= cap or attempt >= math.log2(cap) - math.log2(base):
        ceiling = cap
    else:
        ceiling = min(cap, math.ldexp(base, attempt))
    return rng() * ceiling
