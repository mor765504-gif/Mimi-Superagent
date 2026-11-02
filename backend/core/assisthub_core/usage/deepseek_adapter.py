"""Non-invasive usage-ledger wiring for bridge/deepseek_bridge.py.

Does NOT modify deepseek_bridge.py or ai_transport.py in any way. `wrap()`
returns a drop-in replacement for `DeepSeekBridge.open` that, after a normal
open() call succeeds, peeks at the Responses-shaped JSON body deepseek_bridge
already produces (bridge.BridgedResponse is a seekable io.BytesIO -- see
to_responses_result() in deepseek_bridge.py, whose `usage` is already
input_tokens/output_tokens/input_tokens_details.cached_tokens shaped, which is
exactly what normalize.from_generic_usage understands) to record usage, then
restores the read position so the caller sees the exact same bytes it would
have without this wrapper.

Wiring example (nothing here is imported automatically -- a caller opts in
explicitly, e.g. in a release's own startup code):

    from deepseek_bridge import bridge_from_env
    from assisthub_core.usage import deepseek_adapter

    bridge = bridge_from_env()
    if bridge is not None:
        bridge.open = deepseek_adapter.wrap(bridge, subsystem="shadow", sink=core_conn)
"""
import json
import logging
from datetime import datetime, timezone

from assisthub_core.usage import ledger as _ledger
from assisthub_core.usage import normalize as _normalize
from assisthub_core.usage import pricing as _pricing

logger = logging.getLogger("assisthub_core.usage.deepseek_adapter")

__all__ = ["wrap"]


def wrap(bridge, *, subsystem, sink, provider="deepseek"):
    """Return a callable with the same signature as
    `deepseek_bridge.DeepSeekBridge.open(request, timeout=60)` that records
    usage as a side effect. `bridge` is any object exposing `.open(request,
    timeout)` returning a seekable, `.read()`-able JSON body (normally a
    `deepseek_bridge.DeepSeekBridge` instance); `bridge` itself is never
    mutated or subclassed by this function.

    A caller wires this in explicitly (see module docstring); nothing here
    monkey-patches deepseek_bridge globally.
    """

    def observed_open(request, timeout=60):
        response = bridge.open(request, timeout=timeout)
        try:
            _record_from_response(response, subsystem=subsystem, provider=provider, sink=sink)
        except Exception:
            logger.exception("usage.deepseek_adapter: failed to record usage")
        return response

    return observed_open


def _record_from_response(response, *, subsystem, provider, sink):
    pos = response.tell()
    response.seek(0)
    try:
        body = json.loads(response.read())
    finally:
        response.seek(pos)

    usage = body.get("usage")
    if usage is None:
        return

    requested_model = body.get("model")
    backend = (body.get("provider_backend") or "").split("/", 1)
    response_model = backend[1] if len(backend) == 2 else None
    request_id = body.get("id")
    started_at = datetime.now(timezone.utc).isoformat()

    record = _normalize.from_generic_usage(
        usage, attempt_id=request_id or ("%s:noid:%s" % (provider, id(response))),
        subsystem=subsystem, provider=provider, requested_model=requested_model,
        response_model=response_model, request_id=request_id, started_at=started_at,
    )
    record = _pricing.price(record)
    _ledger.record(sink, record)
