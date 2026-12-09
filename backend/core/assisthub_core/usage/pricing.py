"""Versioned price table. A model/provider absent from the table -> cost_status
"unknown" and cost_usd None (NEVER 0). "known" is only reached when both token
counts and a price exist AND the tokens were measured (not estimated) AND the
price table entry is controller-confirmed; otherwise the result is "estimated".

DeepSeek prices below are copied from the official pricing page
(api-docs.deepseek.com/quick_start/pricing, read 2026-09-23): peak rates apply
01:00-04:00 and 06:00-10:00 UTC Monday-Friday, off-peak rates (half) at all
other times. Chinese public holidays are also off-peak; this table does not
know them and bills those weekdays at peak, so it can only overestimate. They
are still NOT reconciled against a live invoice, so every DeepSeek-priced
record stays capped at "estimated" (see _UNCONFIRMED_PROVIDERS) until the
controller confirms the numbers against a bill and removes the cap here.
"""
import math
from datetime import datetime, timezone

from assisthub_core.contracts import validate_usage_tokens

PRICING_VERSION = "usage-pricing-2026-09-30"

# USD per 1,000,000 tokens: {"input": ..., "cached_input": ... or None, "output": ...}.
# cached_input=None means "no separate cached-input rate; bill cached tokens at
# the input rate". An optional "peak" entry holds the rates used inside the
# provider's _PEAK_HOURS_UTC windows; the top-level rates are off-peak.
_DEEPSEEK_FLASH = {"input": 0.15, "cached_input": 0.003, "output": 0.60,
                   "peak": {"input": 0.30, "cached_input": 0.006, "output": 1.20}}
_TABLE = {
    # Azure deployment/model prices are not confirmed. No cross-provider lookup.
    "azure": {},
    "deepseek": {
        "deepseek-flash": _DEEPSEEK_FLASH,
        # Retired names the API still accepts and bills as deepseek-flash.
        "deepseek-v4-flash": _DEEPSEEK_FLASH,
        "deepseek-v4-flash-vision-exp": _DEEPSEEK_FLASH,
    },
    # Hermes profiles moved to OpenRouter 2026-09-30 with provider routing pinned to
    # gmicloud -> deepinfra -> streamlake (openrouter.ai model endpoints page, read
    # 2026-09-30). Priced at the most expensive allowed upstream (GMICloud) so an
    # unobserved fallback can only overestimate. No peak schedule on OpenRouter.
    "openrouter": {
        "deepseek/deepseek-v4-flash": {"input": 0.091, "cached_input": 0.0182, "output": 0.182},
    },
}

# Weekday (Mon-Fri) UTC hour windows [start, end) billed at the "peak" rates.
_PEAK_HOURS_UTC = {"deepseek": ((1, 4), (6, 10))}

# Providers whose price table entries are not controller-confirmed: cost_status
# is capped at "estimated" even when token counts are exact measurements.
_UNCONFIRMED_PROVIDERS = frozenset({"deepseek", "openrouter"})

__all__ = ["PRICING_VERSION", "price"]


def _lookup(table, provider, model_names):
    provider_table = table.get(provider)
    if not provider_table:
        return None
    for name in model_names:
        if name and name in provider_table:
            return provider_table[name]
    return None


def _is_peak(provider, started_at):
    """A missing or unreadable call time is billed at peak: overestimate, never under."""
    windows = _PEAK_HOURS_UTC.get(provider)
    if not windows:
        return False
    try:
        at = datetime.fromisoformat(started_at).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return True
    return at.weekday() < 5 and any(start <= at.hour < end for start, end in windows)


def price(record, table=None, unconfirmed=None):
    """Return a NEW record (input dict untouched) with cost_usd, cost_status,
    and pricing_version filled in.

    `record` must already be normalize.py-shaped (token counts, provider,
    requested_model, response_model, raw_usage). `table`/`unconfirmed` default
    to the module-level production table; tests may pass their own to exercise
    the "known" branch without touching production pricing.
    """
    table = _TABLE if table is None else table
    unconfirmed = _UNCONFIRMED_PROVIDERS if unconfirmed is None else unconfirmed

    validate_usage_tokens(record)
    out = dict(record)
    tokens_were_estimated = (record.get("raw_usage") or {}).get("estimated_from") is not None
    rates = _lookup(table, record.get("provider"), (record.get("requested_model"), record.get("response_model")))
    input_tokens = record.get("input_tokens")
    output_tokens = record.get("output_tokens")

    if rates is None or input_tokens is None or output_tokens is None:
        out["cost_usd"] = None
        out["cost_status"] = "unknown"
        out["pricing_version"] = None
        return out

    if "peak" in rates and _is_peak(record.get("provider"), record.get("started_at")):
        rates = rates["peak"]
    cached_tokens = record.get("cached_input_tokens") or 0
    billed_input = input_tokens - cached_tokens
    cached_rate = rates["input"] if rates.get("cached_input") is None else rates["cached_input"]
    cost = (billed_input / 1_000_000.0) * rates["input"]
    cost += (cached_tokens / 1_000_000.0) * cached_rate
    cost += (output_tokens / 1_000_000.0) * rates["output"]

    if not math.isfinite(cost) or cost < 0:
        raise ValueError("calculated usage cost must be finite and nonnegative")
    out["cost_usd"] = round(cost, 8)
    out["pricing_version"] = PRICING_VERSION
    if tokens_were_estimated or record.get("provider") in unconfirmed:
        out["cost_status"] = "estimated"
    else:
        out["cost_status"] = "known"
    return out
