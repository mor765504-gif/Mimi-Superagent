"""Pure functions: raw provider usage block -> a contracts-shaped usage record.

No I/O, no env vars, no network calls. Every function here returns a dict with
exactly assisthub_core.contracts.USAGE_FIELDS keys, cost_status="unknown",
cost_usd=None, pricing_version=None -- pricing.price() fills the cost fields in
a separate step. The record returned here already satisfies
contracts.validate_usage() as-is (an unpriced/"unknown" record is valid).

raw_usage is always kept verbatim (never summarized away) so a human or a
later re-pricing pass can audit exactly what the provider returned.
"""
import math

from assisthub_core.contracts import USAGE_FIELDS, validate_usage_tokens

__all__ = ["from_deepseek_usage", "from_generic_usage", "estimate_from_bytes", "openai_compatible_route"]


def _int_or_none(value):
    if value is None:
        return None
    # Keep integer strings and integral floats accepted by older clients,
    # but never truncate fractions or turn malformed measurements into zero.
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("invalid token count: %r" % (value,))
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        raise ValueError("invalid token count: %r" % (value,))
    try:
        count = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("invalid token count: %r" % (value,)) from exc
    if count < 0:
        raise ValueError("negative token count: %r" % (value,))
    return count


def _record(*, attempt_id, subsystem, provider, requested_model, response_model,
            billing_mode, request_id, started_at, input_tokens, cached_input_tokens,
            output_tokens, raw_usage):
    rec = dict.fromkeys(USAGE_FIELDS)
    rec.update(
        attempt_id=attempt_id,
        subsystem=subsystem,
        provider=provider,
        requested_model=requested_model,
        response_model=response_model,
        billing_mode=billing_mode,
        request_id=request_id,
        started_at=started_at,
        input_tokens=input_tokens,
        cached_input_tokens=cached_input_tokens,
        output_tokens=output_tokens,
        cost_usd=None,
        cost_status="unknown",
        pricing_version=None,
        raw_usage=raw_usage,
    )
    validate_usage_tokens(rec)
    return rec


# Same upstream pin as the Hermes profiles' provider_routing; pricing.py prices
# OpenRouter at the most expensive of these, which only holds while the pin does.
_OPENROUTER_ROUTING = {"order": ["gmicloud", "deepinfra", "streamlake"], "ignore": ["relace"]}


def openai_compatible_route(base_url):
    """-> (usage provider, extra request-body fields) for an OpenAI-compatible base URL.
    DeepSeek's official API and OpenRouter speak the same /chat/completions shape but
    are billed from different price tables."""
    if "openrouter.ai" in (base_url or ""):
        return "openrouter", {"provider": dict(_OPENROUTER_ROUTING)}
    return "deepseek", {}


def from_deepseek_usage(usage, *, attempt_id, subsystem, provider="deepseek",
                         requested_model, response_model=None, billing_mode="api",
                         request_id=None, started_at):
    """`usage`: the verbatim `usage` block of a DeepSeek /chat/completions
    response (OpenAI-compatible: prompt_tokens, completion_tokens,
    prompt_cache_hit_tokens/prompt_cache_miss_tokens,
    completion_tokens_details.reasoning_tokens).

    DeepSeek has no token-count endpoint (see bridge/deepseek_bridge.py) and
    counts reasoning tokens inside completion_tokens, so there is no separate
    contracts field for them -- raw_usage keeps the breakdown for audit.
    """
    usage = usage or {}
    cached = usage.get("prompt_cache_hit_tokens")
    if cached is None:
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    return _record(
        attempt_id=attempt_id, subsystem=subsystem, provider=provider,
        requested_model=requested_model, response_model=response_model,
        billing_mode=billing_mode, request_id=request_id, started_at=started_at,
        input_tokens=_int_or_none(usage.get("prompt_tokens")),
        cached_input_tokens=_int_or_none(cached),
        output_tokens=_int_or_none(usage.get("completion_tokens")),
        raw_usage=usage,
    )


def from_generic_usage(usage, *, attempt_id, subsystem, provider, requested_model,
                        response_model=None, billing_mode="api", request_id=None,
                        started_at):
    """Fallback for any provider without a dedicated normalizer above.

    Understands the two common usage shapes seen in this codebase:
    - OpenAI/DeepSeek raw: {prompt_tokens, completion_tokens, prompt_cache_hit_tokens}
    - OpenAI Responses-style (what bridge/deepseek_bridge.to_responses_result
      already produces): {input_tokens, output_tokens,
      input_tokens_details: {cached_tokens}}

    Anything else yields token counts of None (never guessed); raw_usage is
    preserved verbatim regardless of whether it was understood.
    """
    usage = usage or {}
    input_tokens = usage.get("input_tokens", usage.get("prompt_tokens"))
    output_tokens = usage.get("output_tokens", usage.get("completion_tokens"))
    cached = usage.get("cached_input_tokens")
    if cached is None:
        cached = (usage.get("input_tokens_details") or {}).get("cached_tokens")
    if cached is None:
        cached = usage.get("prompt_cache_hit_tokens")
    if cached is None:
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    return _record(
        attempt_id=attempt_id, subsystem=subsystem, provider=provider,
        requested_model=requested_model, response_model=response_model,
        billing_mode=billing_mode, request_id=request_id, started_at=started_at,
        input_tokens=_int_or_none(input_tokens),
        cached_input_tokens=_int_or_none(cached),
        output_tokens=_int_or_none(output_tokens),
        raw_usage=usage,
    )


def estimate_from_bytes(byte_count, *, attempt_id, subsystem, provider,
                         requested_model, response_model=None, billing_mode="api",
                         request_id=None, started_at, bytes_per_token=4):
    """No usage block at all (e.g. the transport failed before any response
    came back, or only a byte-count upper bound is available -- see
    bridge/deepseek_bridge.upper_bound_input_tokens, which uses the same
    "never under-reserve" logic). Marks raw_usage with estimated_from so
    pricing.price() can only ever mark the resulting cost "estimated", never
    "known".
    """
    tokens = None
    byte_count_value = _int_or_none(byte_count)
    divisor = _int_or_none(bytes_per_token)
    if divisor is None or divisor == 0:
        raise ValueError("bytes_per_token must be a positive integer")
    if byte_count_value is not None:
        tokens = max(1, -(-byte_count_value // divisor))  # ceil division
    return _record(
        attempt_id=attempt_id, subsystem=subsystem, provider=provider,
        requested_model=requested_model, response_model=response_model,
        billing_mode=billing_mode, request_id=request_id, started_at=started_at,
        input_tokens=tokens, cached_input_tokens=None, output_tokens=None,
        raw_usage={"estimated_from": "byte_count", "byte_count": byte_count,
                   "bytes_per_token": bytes_per_token},
    )
