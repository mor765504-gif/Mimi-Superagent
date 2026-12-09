"""Map existing model-usage records into Core usage-ledger records.

Two producers already record their model calls, just not in Core:
  legacy PostgreSQL ai_model_usage   one row per call (shadow workers, via the DeepSeek bridge)
  Hermes state.db session_model_usage  running totals per (session, model, base URL, task)

Every record gets a deterministic attempt_id, so Core's insert-once ledger makes a
re-run a no-op. Hermes totals only grow, so each run records the growth since the
counts last recorded for that key; the attempt_id names the call count it reached.

Hermes attempt ids are namespaced by source and epoch (see hermes.py). The legacy
``default`` source at epoch 0 keeps the original ``hermes:<key>:calls<N>`` ids so the
records already in Core stay the same facts; every other source/epoch uses
``hermes:<source_id>:e<epoch>:<key>:calls<N>``. Token growth without new calls is a
token-only record ``...:calls<N>:tokens<T>`` (raw_usage.delta.api_call_count == 0).

Token semantics differ and are converted here, never guessed:
  Hermes input_tokens excludes cache reads/writes; Core input_tokens includes cached
  input and prices cached_input_tokens separately.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from assisthub_core.usage import normalize, pricing

HERMES_COUNTERS = ("api_call_count", "input_tokens", "output_tokens", "cache_read_tokens",
                   "cache_write_tokens", "reasoning_tokens")


def _iso(value):
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return str(value)


def map_pg_model_usage(row):
    """row: ai_model_usage (id, route, model, provider_model, provider_response_id, usage,
    status, created_at). model/provider_model are legacy role names (gpt-5.6-sol, ...);
    a 'deepseek:' response id means the DeepSeek bridge served it with deepseek-flash."""
    response_id = row.get("provider_response_id") or ""
    if response_id.startswith("deepseek:"):
        provider, response_model = "deepseek", "deepseek-flash"
    else:
        provider, response_model = "unknown", row.get("provider_model")
    usage = dict(row.get("usage") or {})
    record = normalize.from_generic_usage(
        usage, attempt_id="pg-ai-model-usage:%s" % row["id"], subsystem="legacy:%s" % row["route"],
        provider=provider, requested_model=row.get("model"), response_model=response_model,
        request_id=response_id or None, started_at=_iso(row["created_at"]))
    record["raw_usage"] = dict(record["raw_usage"] or {}, legacy_status=row.get("status"))
    return pricing.price(record)


def hermes_key(row):
    base = hashlib.sha256((row.get("billing_base_url") or "").encode("utf-8")).hexdigest()[:8]
    return "%s:%s:%s:%s" % (row["session_id"], row.get("task") or "chat", row["model"], base)


DEFAULT_SOURCE = "default"
TOKEN_COUNTERS = HERMES_COUNTERS[1:]


def attempt_prefix(source_id=DEFAULT_SOURCE, epoch=0):
    if source_id == DEFAULT_SOURCE and epoch == 0:
        return "hermes"  # legacy ids, already in Core
    return "hermes:%s:e%d" % (source_id, epoch)


def map_hermes_delta(row, previous, source_id=DEFAULT_SOURCE, epoch=0):
    """Usage record for what a Hermes session_model_usage row gained since ``previous``
    (a dict of HERMES_COUNTERS, zeros for a never-seen key). None when nothing new.
    One record may cover several calls (raw_usage.delta.api_call_count); token growth
    with an unchanged call count is a token-only record, never dropped or given a call."""
    previous = previous or {}
    delta = {k: int(row.get(k) or 0) - int(previous.get(k) or 0) for k in HERMES_COUNTERS}
    if any(v < 0 for v in delta.values()):
        raise ValueError("counters went backwards for %s" % hermes_key(row))
    if not any(delta.values()):
        return None
    calls = int(row.get("api_call_count") or 0)
    attempt_id = "%s:%s:calls%d" % (attempt_prefix(source_id, epoch), hermes_key(row), calls)
    token_only = delta["api_call_count"] == 0
    if token_only:
        attempt_id += ":tokens%d" % sum(int(row.get(k) or 0) for k in TOKEN_COUNTERS)
    task = row.get("task") or "chat"
    record = normalize.from_generic_usage(
        {"input_tokens": delta["input_tokens"] + delta["cache_read_tokens"] + delta["cache_write_tokens"],
         "output_tokens": delta["output_tokens"], "cached_input_tokens": delta["cache_read_tokens"]},
        attempt_id=attempt_id,
        subsystem="hermes" if task == "chat" else "hermes:%s" % task,
        provider=row.get("billing_provider") or "unknown", requested_model=row["model"],
        response_model=row["model"], started_at=_iso(row.get("last_seen")))
    record["raw_usage"] = {"source": "hermes session_model_usage", "delta": delta,
                           "calls_from": int(previous.get("api_call_count") or 0),
                           "token_only": token_only, "hermes_source": source_id, "epoch": epoch,
                           "hermes_estimated_cost_usd_total": row.get("estimated_cost_usd")}
    return pricing.price(record)


def counters(row):
    return {k: int(row.get(k) or 0) for k in HERMES_COUNTERS}
