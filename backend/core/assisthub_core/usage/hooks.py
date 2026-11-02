"""observe(): wrap one model call so its usage is recorded, without ever
letting a recording failure break the underlying call.
"""
import logging
import uuid
from datetime import datetime, timezone

from assisthub_core.usage import ledger as _ledger
from assisthub_core.usage import normalize as _normalize
from assisthub_core.usage import pricing as _pricing

logger = logging.getLogger("assisthub_core.usage.hooks")

__all__ = ["observe"]


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _split_result(returned):
    """call_fn may return `result` or `(result, meta)`. `meta`, when present,
    is a dict read for `usage` (any shape normalize.from_generic_usage
    understands), `response_id`/`request_id`, and
    `response_model`/`provider_model`/`model`. Anything else (a bare result,
    or a tuple of a different shape/arity) is treated as "no meta available".
    """
    if isinstance(returned, tuple) and len(returned) == 2 and isinstance(returned[1], dict):
        return returned[0], returned[1]
    return returned, {}


def observe(call_fn, *, subsystem, provider, requested_model, sink):
    """Call `call_fn()` (a zero-arg callable wrapping exactly one model call)
    and return its result unchanged.

    On the way, best-effort record usage into `sink` (an sqlite3.Connection,
    or a JSONL path/file-like writer -- see ledger.record). Recording is
    entirely best-effort: any exception raised while extracting, pricing, or
    writing usage is logged and swallowed, so a broken usage sink can never
    take down a caller's model call.

    A failure raised by `call_fn` itself is NOT caught here; it propagates to
    the caller exactly as if observe() were not used.
    """
    started_at = _now_iso()
    returned = call_fn()
    try:
        result, meta = _split_result(returned)
        usage_block = meta.get("usage")
        request_id = meta.get("response_id") or meta.get("request_id")
        response_model = meta.get("response_model") or meta.get("provider_model") or meta.get("model")
        attempt_id = request_id or ("%s:%s:%s" % (subsystem, provider, uuid.uuid4().hex))
        record = _normalize.from_generic_usage(
            usage_block, attempt_id=attempt_id, subsystem=subsystem, provider=provider,
            requested_model=requested_model, response_model=response_model,
            request_id=request_id, started_at=started_at,
        )
        record = _pricing.price(record)
        _ledger.record(sink, record)
    except Exception:
        logger.exception(
            "usage.hooks.observe: failed to record usage (subsystem=%s provider=%s)",
            subsystem, provider,
        )
    return returned
