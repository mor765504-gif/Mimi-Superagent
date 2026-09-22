"""Versioned price table. A model/provider absent from the table -> cost_status
"unknown" and cost_usd None (NEVER 0). "known" is only reached when both token
counts and a price exist AND the tokens were measured (not estimated) AND the
price table entry is controller-confirmed; otherwise the result is "estimated".

DeepSeek prices below are a TODO-CONFIRM PLACEHOLDER: sourced from public
DeepSeek pricing pages at table-authoring time (2026-09-22), NOT verified by
the controller against a live invoice. README "Model usage" section already
flags that prior budgeting used OpenAI's price table for DeepSeek calls and
overestimated spend as a result -- this table is the intended fix, but it is
itself unconfirmed, so every DeepSeek-priced record is capped at "estimated"
(see _UNCONFIRMED_PROVIDERS) until the controller confirms the numbers and
removes the cap here.
"""

PRICING_VERSION = "usage-pricing-2026-09-22"

# USD per 1,000,000 tokens: {"input": ..., "cached_input": ... or None, "output": ...}.
# cached_input=None means "no separate cached-input rate; bill cached tokens at
# the input rate".
_TABLE = {
    "deepseek": {
        # TODO-CONFIRM: unverified placeholder, see module docstring.
        "deepseek-flash": {"input": 0.07, "cached_input": 0.014, "output": 1.10},
        "deepseek-chat": {"input": 0.28, "cached_input": 0.028, "output": 0.42},
    },
}

# Providers whose price table entries are not controller-confirmed: cost_status
# is capped at "estimated" even when token counts are exact measurements.
_UNCONFIRMED_PROVIDERS = frozenset({"deepseek"})

__all__ = ["PRICING_VERSION", "price"]


def _lookup(table, provider, model_names):
    provider_table = table.get(provider)
    if not provider_table:
        return None
    for name in model_names:
        if name and name in provider_table:
            return provider_table[name]
    return None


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

    cached_tokens = record.get("cached_input_tokens") or 0
    billed_input = max(0, input_tokens - cached_tokens)
    cached_rate = rates["input"] if rates.get("cached_input") is None else rates["cached_input"]
    cost = (billed_input / 1_000_000.0) * rates["input"]
    cost += (cached_tokens / 1_000_000.0) * cached_rate
    cost += (output_tokens / 1_000_000.0) * rates["output"]

    out["cost_usd"] = round(cost, 8)
    out["pricing_version"] = PRICING_VERSION
    if tokens_were_estimated or record.get("provider") in unconfirmed:
        out["cost_status"] = "estimated"
    else:
        out["cost_status"] = "known"
    return out
