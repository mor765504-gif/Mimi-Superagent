"""OpenAI Responses API -> DeepSeek Chat Completions bridge.

Installed behind ai_transport.ModelOpener so every existing caller (provider.py,
response_transport.py, budget_gateway.count_request, app/assisthub_api.py)
keeps building OpenAI Responses requests unchanged.

Semantics preserved for the callers' strict checks:
- the returned response object reports the ORIGINAL request URL (geturl);
- `model` echoes the requested logical role name for strict legacy callers.
  `provider_requested_model` records the configured upstream alias, while
  `provider_model_alias` and `provider_model_family` use only the reported model.
  `provider_backend` is deepseek/<reported model>, or deepseek if unknown, so
  the existing Core usage wrapper preserves unknown response identity;
- usage retains the Responses dictionary shape, omitting unreported counts
  (including details) so strict legacy parsers preserve unknown measurements;
- strict json_schema -> response_format json_object + schema in the system
  message; callers still validate against the schema;
- /v1/responses/input_tokens has no DeepSeek equivalent: we return the UTF-8
  byte length of the counted fields, a guaranteed UPPER bound on tokens
  (every BPE token covers >= 1 byte), so budget reservations never under-reserve.
"""
from __future__ import annotations

import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = 'https://api.deepseek.com'
DEFAULT_MODEL = 'deepseek-flash'
MODEL_FAMILIES = {
    'deepseek-flash': 'DeepSeek V4.1 Flash',
}


class BridgedResponse(io.BytesIO):
    """Minimal urllib-response lookalike returned to Responses callers."""

    def __init__(self, data: bytes, url: str, status: int = 200):
        super().__init__(data)
        self._url, self.status = url, status

    def getcode(self):
        return self.status

    def geturl(self):
        return self._url

    def info(self):
        return {'Content-Type': 'application/json'}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for item in content or []:
        if isinstance(item, dict) and item.get('type') in ('input_text', 'output_text', 'text'):
            parts.append(item.get('text', ''))
        elif isinstance(item, dict) and item.get('type') in ('input_image', 'input_file'):
            raise ValueError('bridge_unsupported_input_type')
    return '\n'.join(parts)


def to_chat_request(body: dict, model: str) -> dict:
    messages = []
    if body.get('instructions'):
        messages.append({'role': 'system', 'content': str(body['instructions'])})
    inp = body.get('input')
    if isinstance(inp, str):
        messages.append({'role': 'user', 'content': inp})
    else:
        for item in inp or []:
            role = item.get('role', 'user')
            role = 'system' if role in ('system', 'developer') else ('assistant' if role == 'assistant' else 'user')
            messages.append({'role': role, 'content': _text_of(item.get('content'))})
    chat = {'model': model, 'messages': messages, 'stream': False}
    fmt = ((body.get('text') or {}).get('format') or {})
    if fmt.get('type') == 'json_schema':
        schema_note = ('Return ONLY one JSON object (no markdown) that validates against this JSON Schema'
                       + (' (strict: no additional properties, all required fields present)' if fmt.get('strict') else '')
                       + ':\n' + json.dumps(fmt.get('schema', {}), ensure_ascii=False))
        if messages and messages[0]['role'] == 'system':
            messages[0] = {'role': 'system', 'content': messages[0]['content'] + '\n\n' + schema_note}
        else:
            messages.insert(0, {'role': 'system', 'content': schema_note})
        chat['response_format'] = {'type': 'json_object'}
    elif fmt.get('type') == 'json_object':
        chat['response_format'] = {'type': 'json_object'}
    if body.get('max_output_tokens'):
        chat['max_tokens'] = int(body['max_output_tokens'])
    effort = ((body.get('reasoning') or {}).get('effort') or os.environ.get('DEEPSEEK_REASONING_EFFORT', 'low'))
    # DeepSeek counts reasoning inside max_tokens. Small output budgets (e.g. the
    # 800-token shadow screen) would end 'incomplete' with thinking on.
    min_for_reasoning = int(os.environ.get('DEEPSEEK_MIN_TOKENS_FOR_REASONING', '4000'))
    if body.get('max_output_tokens') and int(body['max_output_tokens']) < min_for_reasoning:
        effort = 'disabled'
    if effort in ('none', 'minimal', 'disabled'):
        chat['thinking'] = {'type': 'disabled'}
    else:
        chat['reasoning_effort'] = effort if effort in ('low', 'medium', 'high') else 'low'
    if body.get('temperature') is not None:
        chat['temperature'] = body['temperature']
    return chat


def _safe_id(value) -> str:
    return 'deepseek:' + re.sub(r'[^A-Za-z0-9_.:-]', '', str(value or 'unknown'))[:180]


def _usage_count(value):
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise ValueError('bridge_invalid_usage')
    return value


def _responses_usage(usage):
    usage = usage or {}
    prompt = _usage_count(usage.get('prompt_tokens'))
    completion = _usage_count(usage.get('completion_tokens'))
    cached = usage.get('prompt_cache_hit_tokens')
    if cached is None:
        cached = (usage.get('prompt_tokens_details') or {}).get('cached_tokens')
    cached = _usage_count(cached)
    reasoning = _usage_count((usage.get('completion_tokens_details') or {}).get('reasoning_tokens'))
    result = {}
    if prompt is not None:
        result['input_tokens'] = prompt
    if completion is not None:
        result['output_tokens'] = completion
    if prompt is not None and completion is not None:
        result['total_tokens'] = prompt + completion
    if cached is not None and prompt is not None:
        if cached > prompt:
            raise ValueError('bridge_invalid_usage')
        result['input_tokens_details'] = {'cached_tokens': cached}
    if reasoning is not None and completion is not None:
        if reasoning > completion:
            raise ValueError('bridge_invalid_usage')
        result['output_tokens_details'] = {'reasoning_tokens': reasoning}
    return result


def to_responses_result(chat: dict, requested_model: str, backend_model: str) -> dict:
    choice = (chat.get('choices') or [{}])[0]
    message = choice.get('message') or {}
    text = message.get('content') or ''
    finish = choice.get('finish_reason')
    completed = finish == 'stop'
    reported_model = chat.get('model')
    if not isinstance(reported_model, str) or not reported_model.strip():
        reported_model = None
    return {
        'id': _safe_id(chat.get('id')),
        'object': 'response',
        'status': 'completed' if completed else 'incomplete',
        'incomplete_details': None if completed else {'reason': 'max_output_tokens' if finish == 'length' else str(finish)},
        'error': None,
        'model': requested_model,
        'provider_backend': f'deepseek/{reported_model}' if reported_model else 'deepseek',
        'provider_requested_model': backend_model,
        'provider_model_alias': reported_model,
        'provider_model_family': MODEL_FAMILIES.get(reported_model),
        'output': [{
            'type': 'message', 'id': _safe_id(chat.get('id')) + ':msg', 'role': 'assistant',
            'status': 'completed' if completed else 'incomplete',
            'content': [{'type': 'output_text', 'text': text, 'annotations': []}],
        }],
        'output_text': text,
        'usage': _responses_usage(chat.get('usage')),
    }


def upper_bound_input_tokens(count_body: dict) -> int:
    fields = {k: count_body.get(k) for k in ('model', 'input', 'text', 'reasoning', 'instructions') if k in count_body}
    return len(json.dumps(fields, ensure_ascii=False).encode('utf-8'))


def _read_before_deadline(response, deadline):
    """Bound successive urllib body reads by the remaining call budget.

    HTTPResponse.read1 performs at most one underlying read. Resetting the
    socket timeout before each read prevents slow trickles from renewing the
    original per-operation timeout indefinitely. Injected openers retain their
    own blocking-I/O contract.
    """
    raw = bytearray()
    reader = getattr(response, 'read1', response.read)
    while len(raw) < 4_000_001:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('ai_deadline_exceeded')
        sock = getattr(getattr(getattr(response, 'fp', None), 'raw', None), '_sock', None)
        if sock is not None:
            sock.settimeout(remaining)
        chunk = reader(4_000_001 - len(raw))
        if not chunk:
            break
        raw.extend(chunk)
    if time.monotonic() >= deadline:
        raise TimeoutError('ai_deadline_exceeded')
    return bytes(raw)


class DeepSeekBridge:
    def __init__(self, base=None, key=None, model=None, opener=None):
        self.base = (base or os.environ.get('DEEPSEEK_BASE_URL', DEFAULT_BASE)).rstrip('/')
        self.key = key if key is not None else os.environ.get('DEEPSEEK_API_KEY', '')
        self.model = model or os.environ.get('DEEPSEEK_MODEL', DEFAULT_MODEL)
        if not self.base.startswith('https://'):
            raise RuntimeError('deepseek_https_required')
        if not self.key:
            raise RuntimeError('DEEPSEEK_API_KEY_missing')
        self.host = urllib.parse.urlsplit(self.base).hostname
        if opener is None:
            from ai_transport import configured_opener
            opener = configured_opener().open
        self._opener = opener

    def handles(self, url: str) -> bool:
        path = urllib.parse.urlsplit(url).path.rstrip('/')
        return path.endswith('/responses') or path.endswith('/responses/input_tokens')

    def open(self, request, timeout=60):
        from ai_transport import validate_timeout
        timeout = validate_timeout(timeout)
        deadline = time.monotonic() + timeout
        url = request.full_url
        path = urllib.parse.urlsplit(url).path.rstrip('/')
        body = json.loads(request.data or b'{}')
        if path.endswith('/responses/input_tokens'):
            payload = {'object': 'response.input_tokens', 'input_tokens': upper_bound_input_tokens(body),
                       'counting': 'utf8_bytes_upper_bound'}
            return BridgedResponse(json.dumps(payload).encode(), url)
        if not path.endswith('/responses'):
            raise RuntimeError('bridge_unsupported_endpoint')
        try:
            chat = to_chat_request(body, self.model)
        except ValueError:
            raise urllib.error.HTTPError(url, 400, 'bridge_unsupported_input', {}, None) from None
        target = self.base + '/chat/completions'
        req = urllib.request.Request(target, data=json.dumps(chat).encode(), method='POST',
                                     headers={'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'})
        if urllib.parse.urlsplit(req.full_url).hostname != self.host:
            raise RuntimeError('ai_destination_not_allowed')
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('ai_deadline_exceeded')
            with self._opener(req, timeout=min(timeout, remaining)) as response:
                raw = _read_before_deadline(response, deadline)
        except urllib.error.HTTPError as exc:
            # Keep the status code (callers classify 429/5xx as retryable); drop provider body.
            code = 429 if exc.code == 402 else exc.code
            raise urllib.error.HTTPError(url, code, f'deepseek_http_{exc.code}', {}, None) from None
        result = to_responses_result(json.loads(raw), body.get('model', ''), self.model)
        if time.monotonic() >= deadline:
            raise TimeoutError('ai_deadline_exceeded')
        return BridgedResponse(json.dumps(result, ensure_ascii=False).encode(), url)


def bridge_from_env(opener=None):
    if os.environ.get('ASSISTHUB_AI_BACKEND', 'openai').lower() != 'deepseek':
        return None
    return DeepSeekBridge(opener=opener)
