"""Single-attempt Responses transport. Caller must reserve costs before generate.

Injected opener must be a single-send, no-retry, no-redirect callable; this cannot
be enforced for arbitrary supplied code. Use safe_opener() for urllib's default.
No exceptions expose provider bodies, URLs, credentials or original exceptions.
"""
import json
import math
import re
from datetime import date
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from budget_gateway import _validate_body

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_REQUEST_BYTES = 4 * 1024 * 1024
SAFE_CODES = frozenset(('http_failure', 'redirect_rejected', 'response_too_large',
    'invalid_response_json', 'invalid_response', 'response_not_completed',
    'invalid_output', 'unsupported_output', 'ambiguous_output',
    'invalid_structured_json', 'invalid_structured_result', 'model_mismatch'))


class TransportFailure(Exception):
    def __init__(self, code, meta=None):
        self.code = code
        self.meta = meta or {}
        super().__init__(code)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def safe_opener():
    """Reuse the application's explicit egress, with no retries/direct fallback.

    ModelOpener also rejects redirects and unexpected destination hosts. Keeping
    counting and generation on this same transport preserves the deployed route.
    """
    from ai_transport import ModelOpener
    return ModelOpener().open


def default_transport(base, key):
    return ResponsesTransport(safe_opener(), base, key)


def _reject_constant(value):
    raise ValueError('invalid_json')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def _load(raw):
    value = json.loads(raw, parse_constant=_reject_constant, object_pairs_hook=_unique_object)
    def finite(item):
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError('invalid_json')
        if isinstance(item, dict):
            for child in item.values(): finite(child)
        if isinstance(item, list):
            for child in item: finite(child)
    finite(value)
    return value


def _safe_id(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', value) else None


def _usage(value):
    """Only numerical billing fields may leave error paths."""
    if not isinstance(value, dict):
        return {}
    result = {}
    for key in ('input_tokens', 'output_tokens', 'total_tokens'):
        if key in value:
            number = value[key]
            if type(number) is not int or not 0 <= number <= 10**12:
                return {}
            result[key] = number
    for field, keys in (('input_tokens_details', ('cached_tokens', 'cache_write_tokens')),
                        ('output_tokens_details', ('reasoning_tokens',))):
        if field in value:
            detail = value[field]
            if not isinstance(detail, dict):
                return {}
            safe = {}
            for key in keys:
                if key in detail:
                    if type(detail[key]) is not int or not 0 <= detail[key] <= 10**12:
                        return {}
                    safe[key] = detail[key]
            if safe:
                result[field] = safe
    inputs = result.get('input_tokens_details', {})
    cache_total = inputs.get('cached_tokens', 0) + inputs.get('cache_write_tokens', 0)
    if cache_total and ('input_tokens' not in result or cache_total > result['input_tokens']):
        return {}
    reasoning = result.get('output_tokens_details', {}).get('reasoning_tokens', 0)
    if reasoning and ('output_tokens' not in result or reasoning > result['output_tokens']):
        return {}
    if all(key in result for key in ('input_tokens', 'output_tokens', 'total_tokens')):
        if result['total_tokens'] != result['input_tokens'] + result['output_tokens']:
            return {}
    return result


class ResponsesTransport:
    def __init__(self, opener, base, key):
        try:
            origin = urlsplit(base)
            if (not callable(opener) or origin.scheme != 'https' or not origin.hostname
                    or origin.port not in (None, 443) or origin.username is not None
                    or origin.password is not None or origin.query or origin.fragment
                    or '?' in base or '#' in base
                    or any(char.isspace() or ord(char) < 32 for char in base)
                    or origin.path not in ('', '/', '/v1', '/v1/')
                    or not isinstance(key, str) or not key or '\r' in key or '\n' in key):
                raise ValueError()
            root = base.rstrip('/')
            self.url = root + ('/responses' if origin.path.rstrip('/') == '/v1' else '/v1/responses')
            self.opener, self.key = opener, key
        except Exception:
            raise TransportFailure('invalid_endpoint') from None

    def generate(self, body):
        try:
            _validate_body(body)
            data = json.dumps(body, allow_nan=False).encode('utf-8')
            if len(data) > MAX_REQUEST_BYTES:
                raise ValueError()
            request = Request(self.url, data=data, method='POST', headers={
                'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'})
        except Exception:
            raise TransportFailure('invalid_request') from None
        meta = {'model': body['model'], 'provider_model': None, 'response_id': None,
                'usage': {}, 'generation_terminal': False,
                'attempts': [{'model': body['model'], 'status': 'started'}]}
        try:
            with self.opener(request, timeout=120) as response:
                status = response.getcode()
                if type(status) is not int or not 200 <= status < 300:
                    raise TransportFailure('http_failure')
                # A supplied redirecting opener is forbidden by contract; also
                # reject a changed final URL before consuming provider content.
                if response.geturl() != self.url:
                    raise TransportFailure('redirect_rejected')
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise TransportFailure('response_too_large')
            try:
                result = _load(raw)
            except Exception:
                raise TransportFailure('invalid_response_json') from None
            if not isinstance(result, dict):
                raise TransportFailure('invalid_response')
            # A recognized final provider status proves this HTTP operation ended,
            # even if structured parsing/validation subsequently fails. A timeout
            # or gateway failure has no such proof and must not free a queue slot.
            if result.get('status') in ('completed', 'failed', 'incomplete', 'cancelled'):
                meta['generation_terminal'] = True
            meta['usage'] = _usage(result.get('usage'))
            # IDs/model names are returned only on success, never failure paths.
            if result.get('status') != 'completed' or result.get('error') is not None:
                raise TransportFailure('response_not_completed')
            provider_model = result.get('model')
            expected = body['model']
            if (not isinstance(provider_model, str) or not re.fullmatch(
                    re.escape(expected) + r'(?:-\d{4}-\d{2}-\d{2})?', provider_model)):
                raise TransportFailure('model_mismatch')
            if provider_model != expected:
                try:
                    date.fromisoformat(provider_model[-10:])
                except ValueError:
                    raise TransportFailure('model_mismatch') from None
            output = result.get('output')
            if not isinstance(output, list) or not output:
                raise TransportFailure('invalid_output')
            texts = []
            for item in output:
                # Opaque reasoning metadata is not parsed, returned or logged.
                if isinstance(item, dict) and item.get('type') == 'reasoning':
                    continue
                if (not isinstance(item, dict) or item.get('type') != 'message'
                        or item.get('status') != 'completed' or item.get('role') != 'assistant'):
                    raise TransportFailure('unsupported_output')
                content = item.get('content')
                if not isinstance(content, list) or not content:
                    raise TransportFailure('invalid_output')
                for part in content:
                    if (not isinstance(part, dict) or part.get('type') != 'output_text'
                            or not isinstance(part.get('text'), str)):
                        raise TransportFailure('unsupported_output')
                    texts.append(part['text'])
            if len(texts) != 1:
                raise TransportFailure('ambiguous_output')
            try:
                structured = _load(texts[0])
            except Exception:
                raise TransportFailure('invalid_structured_json') from None
            if not isinstance(structured, dict):
                raise TransportFailure('invalid_structured_result')
            meta['provider_model'] = _safe_id(result.get('model'))
            meta['response_id'] = _safe_id(result.get('id'))
            meta['attempts'][0]['status'] = 'succeeded'
            return structured, meta
        except Exception as exc:
            code = (exc.code if isinstance(exc, TransportFailure) and exc.code in SAFE_CODES else
                    'http_failure' if isinstance(exc, HTTPError) else 'transport_failure')
            meta['attempts'][0]['status'] = 'failed'
            raise TransportFailure(code, meta) from None
