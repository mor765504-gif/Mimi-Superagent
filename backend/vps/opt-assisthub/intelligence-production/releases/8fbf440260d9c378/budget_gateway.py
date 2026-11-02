"""Opt-in request planner for Sol work and Astra top-level strategy.

This is not a deployed runner or a shared spending ledger. Callers must reserve
this attempt in the shared DB ledger before generation and account for each retry
separately. No network transport is supplied: counting requires an explicit opener.
Input envelopes guide batching; this module never truncates source evidence.
"""
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
from hashlib import sha256
import json
from urllib.request import Request
from urllib.parse import urlsplit

from compute_policy import BudgetExceeded, estimate_cost

ROLES = {
    'canonical_extraction': ('gpt-5.6-sol', 6000, 3000),
    'ra_assessment': ('gpt-5.6-sol', 12000, 2500),
    'conflict_review': ('gpt-5.6-sol', 8000, 3000),
    'daily_strategy': ('gpt-6-astra', 15000, 4000),
    'periodic_strategy': ('gpt-6-astra', 30000, 6000),
}
MAX_INPUT = 272000


def role_envelope(role, *, input_tokens=None, output_tokens=None):
    """Return configurable batch guidance; excess input needs batching, not slicing."""
    if role not in ROLES:
        raise ValueError('unknown_model_role')
    model, inp, out = ROLES[role]
    inp = inp if input_tokens is None else input_tokens
    out = out if output_tokens is None else output_tokens
    if any(type(n) is not int or n <= 0 for n in (inp, out)) or inp > MAX_INPUT:
        raise ValueError('invalid_token_envelope')
    return {'model': model, 'input_tokens': inp, 'output_tokens': out}


def build_request(role, payload, prompt, schema, *, output_tokens=None):
    """Build one complete request; input batch guidance is available via role_envelope."""
    spec = role_envelope(role, output_tokens=output_tokens)
    if not isinstance(prompt, str) or not isinstance(schema, dict):
        raise ValueError('invalid_prompt_or_schema')
    return {
        'model': spec['model'], 'store': False, 'service_tier': 'default',
        'truncation': 'disabled',
        'reasoning': {'effort': 'low'}, 'max_output_tokens': spec['output_tokens'],
        'input': [
            {'role': 'system', 'content': prompt},
            {'role': 'user', 'content': json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False)},
        ],
        'text': {'format': {'type': 'json_schema', 'name': role,
                            'strict': True, 'schema': deepcopy(schema)}},
    }


def _validate_body(body):
    supported = {'model', 'store', 'service_tier', 'truncation', 'reasoning',
                 'max_output_tokens', 'input', 'text'}
    if set(body) != supported or body.get('truncation') != 'disabled':
        raise BudgetExceeded('unsupported_request_fields')
    if body.get('model') not in {r[0] for r in ROLES.values()}:
        raise BudgetExceeded('unsupported_model')
    if (body.get('reasoning') != {'effort': 'low'} or body.get('store') is not False
            or body.get('service_tier') != 'default'):
        raise BudgetExceeded('unsupported_request_policy')
    out = body.get('max_output_tokens')
    if type(out) is not int or out <= 0:
        raise BudgetExceeded('invalid_output_limit')


def _validate_count(value):
    if type(value) is not int or value < 0:
        raise BudgetExceeded('exact_input_token_count_required')
    if value > MAX_INPUT:
        raise BudgetExceeded('long_context_not_budgeted')
    return value


def count_request(body, opener, base, key):
    """Count the exact model/input/text/reasoning planned for generation.

    The injected opener must implement urllib's (request, timeout=...) contract.
    Failure never triggers generation, character estimation or a model fallback.
    """
    _validate_body(body)
    if not callable(opener):
        raise BudgetExceeded('explicit_count_transport_required')
    fields = ('model', 'input', 'text', 'reasoning')
    try:
        origin = urlsplit(base)
        if (origin.scheme != 'https' or not origin.hostname or origin.port not in (None, 443)
                or origin.username or origin.password or origin.query or origin.fragment
                or origin.path.rstrip('/') not in ('', '/v1') or not key):
            raise BudgetExceeded('invalid_count_endpoint')
        count_body = {field: deepcopy(body[field]) for field in fields}
        root = base.rstrip('/')
        url = root + ('/responses/input_tokens' if root.endswith('/v1')
                      else '/v1/responses/input_tokens')
        request = Request(url, data=json.dumps(count_body, allow_nan=False).encode(),
                          headers={'Authorization': 'Bearer ' + key,
                                   'Content-Type': 'application/json'}, method='POST')
        with opener(request, timeout=30) as response:
            raw = response.read(16385)
        if len(raw) > 16384:
            raise BudgetExceeded('count_response_too_large')
        def reject_constant(_):
            raise ValueError('nonfinite_count_json')
        result = json.loads(raw, parse_constant=reject_constant)
        if not isinstance(result, dict):
            raise BudgetExceeded('exact_input_token_count_required')
        return _validate_count(result.get('input_tokens'))
    except BudgetExceeded:
        raise
    except Exception:
        raise BudgetExceeded('exact_input_token_count_unavailable') from None


def quote_request(body, input_tokens):
    """Worst-case price for this one attempt, all input at cache-write rate."""
    _validate_body(body)
    inp = _validate_count(input_tokens)
    amount = estimate_cost(body['model'], inp, body['max_output_tokens'],
                           cache_write_tokens=inp)
    return amount.quantize(Decimal('0.01'), rounding=ROUND_CEILING)


@dataclass(frozen=True)
class CountedQuote:
    request_hash: str
    input_tokens: int
    reserved_usd: Decimal


def _request_hash(body):
    return sha256(json.dumps(body, sort_keys=True, ensure_ascii=False,
                             allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def count_and_quote(body, opener, base, key):
    """Bind count and price to one immutable request snapshot; no DB reservation."""
    snapshot = deepcopy(body)
    count = count_request(snapshot, opener, base, key)
    quoted = CountedQuote(_request_hash(snapshot), count, quote_request(snapshot, count))
    verify_quote(body, quoted)
    return quoted


def verify_quote(body, quoted):
    """Runner must verify immediately before DB reserve and generation."""
    if (not isinstance(quoted, CountedQuote) or _request_hash(body) != quoted.request_hash
            or quote_request(body, quoted.input_tokens) != quoted.reserved_usd):
        raise BudgetExceeded('counted_request_changed')
    return True
