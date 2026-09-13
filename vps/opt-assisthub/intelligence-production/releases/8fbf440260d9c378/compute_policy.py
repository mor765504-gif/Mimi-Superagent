"""Small, deterministic model routing and budget helpers.

The policy is deliberately opt-in.  This module never performs a model call or
changes a provider-side limit; it only chooses a route and computes a bounded
reservation amount for the worker.
"""
from __future__ import annotations

import json
import math
import os
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path


POLICY_PATH = Path(__file__).with_name("compute_policy.proposed.json")
POLICY = json.loads(POLICY_PATH.read_text())
LUNA = "gpt-5.6-luna"
TERRA = "gpt-5.6-terra"
SOL = "gpt-5.6-sol"
ASTRA = "gpt-6-astra"


class BudgetExceeded(RuntimeError):
    """Raised when a reservation would cross a configured hard limit."""


def route_for(route: str = "canonical_extraction", *, explicit_complex: bool = False) -> dict:
    """Return a copy of a route specification, with safe model guardrails.

    Astra is reachable only through ``explicit_complex=True``.  Formal
    extraction always remains Terra with Sol as the narrowly-scoped fallback.
    """
    if explicit_complex:
        spec = dict(POLICY["routes"]["complex_synthesis"])
        spec["model"] = ASTRA
        spec["fallback"] = None
        spec["route"] = "complex_synthesis"
        return spec
    if route in ("crawl_shadow_screen", "shadow_screen", "triage"):
        spec = dict(POLICY["routes"].get("crawl_shadow_screen", POLICY["routes"]["triage"]))
        spec["model"] = LUNA
        spec["fallback"] = None
        spec["route"] = "crawl_shadow_screen"
        return spec
    if route not in ("canonical_extraction", "formal_extraction"):
        raise ValueError("unknown_model_route")
    spec = dict(POLICY["routes"]["canonical_extraction"])
    spec["model"] = TERRA
    spec["fallback"] = SOL
    spec["route"] = "canonical_extraction"
    return spec


def route_enabled(route: str) -> bool:
    """Whether a route is explicitly enabled by policy and environment."""
    spec = route_for(route)
    env = {
        "crawl_shadow_screen": "ASSISTHUB_LUNA_SHADOW_ENABLED",
        "canonical_extraction": "ASSISTHUB_TERRA_EXTRACTION_ENABLED",
    }.get(spec["route"])
    # Existing deployments have all routes disabled.  An operator must make an
    # explicit environment change to opt in; the checked-in policy remains the
    # safe default and cannot enable a route by accident.
    return env is not None and os.environ.get(env, "false").lower() == "true"


def _rates(model: str) -> dict:
    try:
        return POLICY["rates_per_million_tokens"][model]
    except KeyError as exc:
        raise ValueError("unknown_model_rate") from exc


def estimate_cost(model: str, input_tokens: int, output_tokens: int,
                  cached_input_tokens: int = 0, cache_write_tokens: int = 0) -> Decimal:
    """Compute USD cost using policy rates and decimal arithmetic."""
    vals = (input_tokens, output_tokens, cached_input_tokens, cache_write_tokens)
    if any(isinstance(x, bool) or int(x) != x or x < 0 for x in vals):
        raise ValueError("invalid_token_counts")
    if cached_input_tokens + cache_write_tokens > input_tokens:
        raise ValueError("invalid_cached_token_counts")
    rates = _rates(model)
    normal = Decimal(input_tokens - cached_input_tokens - cache_write_tokens) * Decimal(str(rates["input"]))
    cached = Decimal(cached_input_tokens) * Decimal(str(rates["cached_input"]))
    # The provider's cache-write surcharge is 1.25x the regular input rate.
    written = Decimal(cache_write_tokens) * Decimal(str(rates["input"])) * Decimal("1.25")
    output = Decimal(output_tokens) * Decimal(str(rates["output"]))
    return (normal + cached + written + output) / Decimal(1_000_000)


def input_token_estimate(payload) -> int:
    # Advisory sizing only: this is NOT a bound and must never reserve money.
    size = len(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
    return max(1, math.ceil(size / 4))


def reservation_estimate(route: str, payload, *, explicit_complex: bool = False,
                         input_tokens_by_model: dict | None = None) -> Decimal:
    """Reserve both attempts using provider counts of the complete request.

    This policy supports standard service and short-context pricing only.
    Missing counts and long contexts block generation instead of undercharging.
    """
    spec = route_for(route, explicit_complex=explicit_complex)
    out = spec.get("max_output_tokens", 4000)
    if type(out) is not int or out <= 0 or out > 128000:
        raise BudgetExceeded("invalid_output_limit")
    amount = Decimal(0)
    for model in filter(None, (spec["model"], spec.get("fallback"))):
        inp = (input_tokens_by_model or {}).get(model)
        if type(inp) is not int or inp < 0:
            raise BudgetExceeded("exact_input_token_count_required")
        if inp > 272_000:
            raise BudgetExceeded("long_context_not_budgeted")
        amount += estimate_cost(model, inp, out, cache_write_tokens=inp)
    # Round up to cents so a reservation cannot understate a provider charge.
    return amount.quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def hard_limits() -> dict[str, Decimal]:
    # A deployment must explicitly choose its current monthly budget.
    # Checked-in proposals are not spending authorization; zero disables spend.
    if os.environ.get("ASSISTHUB_BUDGET_MONTHLY_USD") is None:
        raise BudgetExceeded("monthly_budget_not_configured")
    b = POLICY.get("proposed_budget", {})
    def configured(name, default):
        value = os.environ.get(name)
        try:
            result = Decimal(value) if value is not None else Decimal(str(default))
        except (InvalidOperation, ValueError):
            raise BudgetExceeded("invalid_budget_limit") from None
        if not result.is_finite() or result < 0:
            raise BudgetExceeded("invalid_budget_limit")
        return result
    limits = {
        "per_run": configured("ASSISTHUB_BUDGET_PER_RUN_USD", b.get("per_run_hard_limit_usd", "0.50")),
        "daily": configured("ASSISTHUB_BUDGET_DAILY_USD", b.get("daily_worker_hard_limit_usd", "3")),
        "monthly": configured("ASSISTHUB_BUDGET_MONTHLY_USD", None),
    }
    limits["daily"] = min(limits["daily"], limits["monthly"])
    limits["per_run"] = min(limits["per_run"], limits["daily"])
    return limits
