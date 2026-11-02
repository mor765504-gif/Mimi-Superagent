"""One counted, reserved, persisted shadow attempt; never promotes or retries.

Transport, ledger and result store are injected explicitly. Callers must supply
ACL-filtered evidence and stable request keys; a duplicate key must not generate
again. A failed settlement keeps its reservation for operator reconciliation.
"""
from copy import deepcopy
from hashlib import sha256
import json

from budget_gateway import count_and_quote, verify_quote
from shadow_pipeline import prepare, validate_response


class ShadowRunner:
    def __init__(self, ledger, transport, store, counter, prompts):
        self.ledger, self.transport, self.store = ledger, transport, store
        self.counter, self.prompts = counter, prompts

    def run(self, request_key, role, payload, *, periodic=False):
        if not isinstance(request_key, str) or not request_key.strip() or len(request_key) > 240:
            raise ValueError('invalid_request_key')
        common, specific = self.prompts(role, periodic=periodic)
        prepared = prepare(role, payload, common, specific, periodic=periodic)
        self.store.ready()
        # The snapshot never escapes to callback code: callbacks receive copies.
        body = prepared['body']
        quoted = self.counter(deepcopy(body))
        verify_quote(body, quoted)
        reservation = self.ledger.reserve(request_key, prepared['route'], deepcopy(body), quoted)
        # reserve() must commit before returning; no transaction spans the HTTP call.
        result, validation, meta, error = None, None, None, None
        generated = False
        try:
            verify_quote(body, quoted)
            result, meta = self.transport.generate(deepcopy(body))
            generated = True
        except Exception as exc:
            # Exception text and upstream response bodies may contain private input.
            # Preserve safe transport metadata, but classify billing as uncertain.
            meta = getattr(exc, 'meta', None)
            error = 'generation_failed'
        try:
            self.ledger.settle(reservation, meta or {},
                               status='succeeded' if generated else 'failed')
        except Exception:
            # Never release or regenerate on a failed ledger write.
            error = 'settlement_failed'
        if generated:
            validation = validate_response(prepared, result)
        status = 'failed' if error else validation['status']
        record = {
            'request_key': request_key, 'reservation_id': str(reservation['id']),
            'role': role, 'route': prepared['route'],
            'request_hash': prepared['request_hash'], 'payload_hash': prepared['payload_hash'],
            'schema_version': prepared['schema_version'],
            'prompt_hash': sha256(json.dumps([common, specific], ensure_ascii=False).encode()).hexdigest(),
            'input_payload': prepared['payload'],
            'generation_terminal': generated or (isinstance(meta, dict) and meta.get('generation_terminal') is True),
            'status': status, 'shadow_only': True, 'error_code': error,
            'result': result, 'validation': validation,
        }
        try:
            self.store.record(deepcopy(record))
        except Exception:
            return {'status': 'failed', 'shadow_only': True, 'request_key': request_key,
                    'reservation_id': str(reservation['id']),
                    'error_code': 'result_persistence_failed', 'durable_result': False}
        return {**record, 'durable_result': True}


def exact_counter(opener, base, key):
    """Factory for the official exact-count endpoint; never an estimate fallback."""
    return lambda body: count_and_quote(body, opener, base, key)
