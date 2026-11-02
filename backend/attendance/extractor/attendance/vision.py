"""Single vision-model path. Provider chosen by ATTENDANCE_VISION_PROVIDER (openai|deepseek).

OpenAI: Responses API via existing AssistHub egress.

Uses the same env contract as intelligence-eval/provider.py + ai_transport.py:
OPENAI_BASE_URL, OPENAI_API_KEY, ASSISTHUB_AI_PROXY_URL, ASSISTHUB_AI_PROXY_REQUIRED.
Retries use the same model; there is no second-model route.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

from .transport import ModelOpener

PROMPT = """This image may contain attendance codes.
Transcribe only information visibly present.
Return JSON rows with:
course_code
week
date
activity_type
tutorial_group
class_time
attendance_code

Do not infer missing characters.
Preserve letters and digits exactly.
Pay special attention to:
O vs 0
I vs 1
S vs 5
B vs 8
Z vs 2

If any character is uncertain, return '?' in that position and set
confidence below 1.0.
Do not invent a code.

Use null for any field that is not visible in the image (for example when
the image has no course code or week column). Copy the date exactly as shown
(e.g. "Tuesday, 8 Sep"). tutorial_group is the class/group number exactly as
shown (e.g. "01"). Set is_attendance_table=false and rows=[] when the image
contains no attendance codes."""

NULLABLE_STRING = {'type': ['string', 'null']}
SCHEMA = {
    'type': 'object',
    'properties': {
        'is_attendance_table': {'type': 'boolean'},
        'rows': {'type': 'array', 'maxItems': 200, 'items': {
            'type': 'object',
            'properties': {
                'course_code': NULLABLE_STRING,
                'week': {'type': ['integer', 'null']},
                'date': NULLABLE_STRING,
                'activity_type': NULLABLE_STRING,
                'tutorial_group': NULLABLE_STRING,
                'class_time': NULLABLE_STRING,
                'attendance_code': {'type': 'string'},
                'confidence': {'type': 'number'},
            },
            'required': ['course_code', 'week', 'date', 'activity_type', 'tutorial_group', 'class_time', 'attendance_code', 'confidence'],
            'additionalProperties': False,
        }},
        'notes': {'type': 'string'},
    },
    'required': ['is_attendance_table', 'rows', 'notes'],
    'additionalProperties': False,
}

SUPPORTED_MIME = {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}


class VisionFailure(Exception):
    def __init__(self, code, retryable=False):
        super().__init__(code)
        self.retryable = retryable


class VisionClient:
    def __init__(self, base_url=None, key=None, model=None, timeout=120, opener=None, effort=None):
        self.base = (base_url or os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com')).rstrip('/')
        self.key = key or os.environ.get('OPENAI_API_KEY', '')
        self.model = model or os.environ.get('ATTENDANCE_VISION_MODEL', 'gpt-5.6-terra')
        self.effort = effort or os.environ.get('ATTENDANCE_VISION_EFFORT', 'medium')
        self.timeout = timeout
        self._opener = opener
        if not self.base.startswith('https://'):
            raise ValueError('HTTPS provider required')

    def _open(self, request, timeout):
        if self._opener is None:
            self._opener = ModelOpener().open
        return self._opener(request, timeout=timeout)

    def body(self, image: bytes, mime: str, context: dict) -> dict:
        if mime not in SUPPORTED_MIME:
            raise VisionFailure(f'unsupported_image_type:{mime}')
        hint = ('Context (from the Moodle post, not from the image): '
                + json.dumps({k: v for k, v in context.items() if v is not None}, ensure_ascii=False))
        data_url = f'data:{mime};base64,' + base64.b64encode(image).decode()
        return {
            'model': self.model, 'store': False, 'reasoning': {'effort': self.effort}, 'max_output_tokens': 6000,
            'input': [
                {'role': 'system', 'content': PROMPT},
                {'role': 'user', 'content': [
                    {'type': 'input_text', 'text': hint},
                    {'type': 'input_image', 'image_url': data_url, 'detail': 'high'},
                ]},
            ],
            'text': {'format': {'type': 'json_schema', 'name': 'attendance_codes', 'strict': True, 'schema': SCHEMA}},
        }

    def extract(self, image: bytes, mime: str, context: dict):
        if not self.key:
            raise VisionFailure('OPENAI_API_KEY_missing')
        body = self.body(image, mime, context)
        request = urllib.request.Request(self.base + '/v1/responses', data=json.dumps(body).encode(),
                                         headers={'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'},
                                         method='POST')
        try:
            with self._open(request, timeout=self.timeout) as response:
                raw = response.read(2_000_001)
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                detail = exc.read(4096) if hasattr(exc, 'read') and exc.fp else b''
                if b'insufficient_quota' in detail or b'credit_balance_exhausted' in detail:
                    raise VisionFailure('model_quota_exhausted', True) from None
            raise VisionFailure(f'http_{exc.code}', exc.code == 429 or 500 <= exc.code <= 599) from None
        except (TimeoutError, socket.timeout):
            raise VisionFailure('timeout', True) from None
        except urllib.error.URLError:
            raise VisionFailure('connection_error', True) from None
        if len(raw) > 2_000_000:
            raise VisionFailure('response_too_large')
        try:
            result = json.loads(raw)
        except ValueError:
            raise VisionFailure('invalid_provider_json') from None
        meta = {'model': self.model, 'provider_model': result.get('model'), 'response_id': result.get('id'),
                'usage': result.get('usage', {})}
        if result.get('status') != 'completed':
            raise VisionFailure('response_not_completed:' + str(result.get('status')), True)
        content = [c for o in result.get('output', []) for c in (o.get('content') or [])]
        if any(c.get('type') == 'refusal' for c in content):
            raise VisionFailure('refusal')
        text = result.get('output_text') or ''.join(c.get('text', '') for c in content if c.get('type') == 'output_text')
        try:
            return json.loads(text), meta
        except ValueError:
            return {'_unparseable_output': text[:2000]}, meta


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _host_locked_opener(base_url):
    """Direct HTTPS egress to exactly one provider host; no ambient proxy, no redirects."""
    allowed = urllib.parse.urlsplit(base_url).hostname
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

    def open_(request, timeout=60):
        target = urllib.parse.urlsplit(request.full_url)
        if target.scheme != 'https' or target.hostname != allowed or target.port not in (None, 443):
            raise RuntimeError('ai_destination_not_allowed')
        return opener.open(request, timeout=timeout)
    return open_


class DeepSeekVisionClient:
    """DeepSeek Chat Completions (OpenAI-compatible) with image input.

    DeepSeek has no strict json_schema mode: the schema is given in the system
    prompt, response_format=json_object enforces JSON, and validate.py performs
    the structural checks (invalid structure -> same-model retry).
    """

    def __init__(self, base_url=None, key=None, model=None, timeout=180, opener=None, effort=None):
        self.base = (base_url or os.environ.get('DEEPSEEK_BASE_URL', 'https://api.deepseek.com')).rstrip('/')
        self.key = key or os.environ.get('DEEPSEEK_API_KEY', '')
        self.model = model or os.environ.get('ATTENDANCE_VISION_MODEL', 'deepseek-flash')
        self.effort = effort or os.environ.get('ATTENDANCE_VISION_EFFORT', 'low')
        self.timeout = timeout
        if not self.base.startswith('https://'):
            raise ValueError('HTTPS provider required')
        self._opener = opener or _host_locked_opener(self.base)

    def body(self, image: bytes, mime: str, context: dict) -> dict:
        if mime not in SUPPORTED_MIME:
            raise VisionFailure(f'unsupported_image_type:{mime}')
        hint = ('Context (from the Moodle post, not from the image): '
                + json.dumps({k: v for k, v in context.items() if v is not None}, ensure_ascii=False))
        system = PROMPT + '\n\nReturn ONLY one JSON object that matches this JSON Schema exactly:\n' + json.dumps(SCHEMA)
        body = {
            'model': self.model, 'temperature': 0, 'max_tokens': 16000,
            'response_format': {'type': 'json_object'},
            'messages': [
                {'role': 'system', 'content': system},
                {'role': 'user', 'content': [
                    {'type': 'text', 'text': hint},
                    {'type': 'image_url', 'image_url': {'url': f'data:{mime};base64,' + base64.b64encode(image).decode()}},
                ]},
            ],
        }
        if self.effort == 'disabled':
            body['thinking'] = {'type': 'disabled'}
        else:
            body['reasoning_effort'] = self.effort
        return body

    def extract(self, image: bytes, mime: str, context: dict):
        if not self.key:
            raise VisionFailure('DEEPSEEK_API_KEY_missing')
        request = urllib.request.Request(self.base + '/chat/completions', data=json.dumps(self.body(image, mime, context)).encode(),
                                         headers={'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'},
                                         method='POST')
        try:
            with self._opener(request, timeout=self.timeout) as response:
                raw = response.read(2_000_001)
        except urllib.error.HTTPError as exc:
            if exc.code == 402:
                raise VisionFailure('model_quota_exhausted', True) from None
            raise VisionFailure(f'http_{exc.code}', exc.code == 429 or 500 <= exc.code <= 599) from None
        except (TimeoutError, socket.timeout):
            raise VisionFailure('timeout', True) from None
        except urllib.error.URLError:
            raise VisionFailure('connection_error', True) from None
        if len(raw) > 2_000_000:
            raise VisionFailure('response_too_large')
        try:
            result = json.loads(raw)
            choice = result['choices'][0]
        except (ValueError, KeyError, IndexError):
            raise VisionFailure('invalid_provider_json') from None
        meta = {'model': self.model, 'provider_model': result.get('model'), 'response_id': result.get('id'),
                'usage': result.get('usage', {})}
        if choice.get('finish_reason') not in ('stop', None):
            return {'_unparseable_output': f"finish_reason={choice.get('finish_reason')}"}, meta
        text = (choice.get('message') or {}).get('content') or ''
        try:
            return json.loads(text), meta
        except ValueError:
            return {'_unparseable_output': text[:2000]}, meta


class ConsensusVision:
    """Same model, independent reads with different reasoning settings.

    Measured on 40 real attendance images (2026-09-14): thinking-disabled read
    skipped a whole table once; low-reasoning read transposed TKWV2 -> TKVW2
    with confidence 1.0. Neither alone is safe; agreement of two reads is.
    """

    def __init__(self, readers, tiebreaker):
        self.readers = readers        # first pass, all run
        self.tiebreaker = tiebreaker  # extra read when reads disagree / one is missing
        self.model = readers[0].model


def make_vision_client():
    provider = os.environ.get('ATTENDANCE_VISION_PROVIDER', 'openai').lower()
    if provider == 'deepseek':
        if os.environ.get('ATTENDANCE_VISION_CONSENSUS', 'true') == 'true':
            return ConsensusVision([DeepSeekVisionClient(effort='disabled'), DeepSeekVisionClient(effort='low')],
                                   DeepSeekVisionClient(effort='low'))
        return DeepSeekVisionClient()
    if provider == 'openai':
        return VisionClient()
    raise ValueError(f'unknown ATTENDANCE_VISION_PROVIDER={provider}')
