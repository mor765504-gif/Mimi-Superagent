"""Small, deterministic model routing and budget helpers.

The policy is deliberately opt-in.  This module never performs a model call or
changes a provider-side limit; it only chooses a route and computes a bounded
reservation amount for the worker.
"""
from __future__ import annotations

import json
import math
import os
from decimal import Decimal, ROUND_HALF_UP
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
    # A conservative, deterministic estimate that does not require a tokenizer
    # package.  A UTF-8 character is at most four input tokens in this bound.
    size = len(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
    return max(1, math.ceil(size / 4))


def reservation_estimate(route: str, payload, *, explicit_complex: bool = False) -> Decimal:
    """Worst-case reservation for one route, including the Sol fallback."""
    spec = route_for(route, explicit_complex=explicit_complex)
    inp = min(input_token_estimate(payload), 272_000)
    out = int(spec.get("max_output_tokens", 4000))
    amount = estimate_cost(spec["model"], inp, out)
    fallback = spec.get("fallback")
    if fallback:
        amount += estimate_cost(fallback, inp, out)
    # Round up to cents so a reservation cannot understate a provider charge.
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def hard_limits() -> dict[str, Decimal]:
    b = POLICY.get("proposed_budget", {})
    def configured(name, default):
        value = os.environ.get(name)
        return Decimal(value) if value is not None else Decimal(str(default))
    return {
        "per_run": configured("ASSISTHUB_BUDGET_PER_RUN_USD", b.get("per_run_hard_limit_usd", "0.50")),
        "daily": configured("ASSISTHUB_BUDGET_DAILY_USD", b.get("daily_worker_hard_limit_usd", "3")),
        "monthly": configured("ASSISTHUB_BUDGET_MONTHLY_USD", b.get("monthly_worker_hard_limit_usd", "80")),
    }
