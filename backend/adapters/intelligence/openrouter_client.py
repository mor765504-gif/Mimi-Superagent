"""One OpenRouter Chat Completions attempt; retries belong solely to runner.

Production settings are read only when from_env is explicitly called. Injectable
transport takes (url, headers, body, timeout) and returns HTTPResponse. The default
async HTTP transport disables redirects and closes streams on cancellation.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import os
from urllib import request, error
from urllib.parse import urlsplit

from .usage import new_attempt, map_usage


@dataclass(frozen=True)
class ClientConfig:
    model: str
    api_key: str = field(repr=False)
    base_url: str = 'https://openrouter.ai/api/v1'
    reasoning_effort: str = 'low'
    provider_order: tuple[str, ...] = ()
    require_parameters: bool = False

    def __post_init__(self):
        if (not isinstance(self.model, str) or not self.model.strip()
                or self.model != self.model.strip() or self.model.lower() == 'openrouter/auto'
                or any(c.isspace() for c in self.model) or ',' in self.model):
            raise ValueError('one explicit model required')
        url = urlsplit(self.base_url)
        if url.scheme != 'https' or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError('base_url must be a credential-free HTTPS URL')
        if not self.api_key or '\n' in self.api_key or '\r' in self.api_key:
            raise ValueError('OPENROUTER_API_KEY required')
        if self.reasoning_effort not in ('low', 'medium', 'high'):
            raise ValueError('invalid reasoning effort')
        if (not isinstance(self.provider_order, (tuple, list))
                or any(not isinstance(p, str) or not p or any(c.isspace() or c == ',' for c in p)
                       for p in self.provider_order)):
            raise ValueError('invalid provider order')
        object.__setattr__(self, 'provider_order', tuple(self.provider_order))
        if type(self.require_parameters) is not bool:
            raise ValueError('invalid require_parameters')

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        order = env.get('LUNA_PROVIDER_ORDER', '')
        require = env.get('LUNA_REQUIRE_PARAMETERS', 'false').strip().lower()
        if require not in ('true', 'false'):
            raise ValueError('invalid LUNA_REQUIRE_PARAMETERS')
        return cls(model=env.get('LUNA_MODEL', ''), api_key=env.get('OPENROUTER_API_KEY', ''),
                   base_url=env.get('OPENROUTER_BASE_URL', 'https://openrouter.ai/api/v1'),
                   reasoning_effort=env.get('LUNA_REASONING_EFFORT', 'low'),
                   provider_order=tuple(p.strip() for p in order.split(',')) if order else (),
                   require_parameters=require == 'true')


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    body: dict
    headers: dict = field(default_factory=dict)


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _send(url, headers, body, timeout):
    req = request.Request(url, data=json.dumps(body, allow_nan=False).encode(), headers=headers, method='POST')
    opener = request.build_opener(_NoRedirect())
    try:
        response = opener.open(req, timeout=timeout)
    except error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read(4 * 1024 * 1024 + 1)
        try:
            parsed = json.loads(raw) if len(raw) <= 4 * 1024 * 1024 else {}
        except (ValueError, UnicodeError):
            parsed = {}
        return HTTPResponse(response.code, parsed if isinstance(parsed, dict) else {}, dict(response.headers))


async def stdlib_transport(url, headers, body, timeout):
    """Compatibility name for the cancellable shared HTTP transport (httpx)."""
    import httpx
    raw = bytearray()
    try:
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(follow_redirects=False, timeout=timeout) as client:
                async with client.stream('POST', url, headers={'Accept-Encoding': 'identity', **headers},
                        content=json.dumps(body, allow_nan=False).encode()) as response:
                    if response.headers.get('Content-Encoding', 'identity') != 'identity':
                        raise ValueError('provider_content_encoding')
                    async for chunk in response.aiter_raw():
                        if len(raw) + len(chunk) > 4 * 1024 * 1024:
                            raise ValueError('provider_response_limit')
                        raw.extend(chunk)
                    try:
                        parsed = json.loads(raw)
                    except (ValueError, UnicodeError):
                        parsed = {}
                    return HTTPResponse(response.status_code,
                        parsed if isinstance(parsed, dict) else {}, dict(response.headers))
    except httpx.RequestError:
        # Preserve existing unknown/accounting handling without exposing URLs or keys.
        raise OSError('provider_transport_unavailable') from None


@dataclass(frozen=True)
class Attempt:
    response: HTTPResponse | None
    usage_ref: str
    uncertain: bool = False
    accounting_failed: bool = False
    unavailable: bool = False
    continuation: tuple = field(default=(), repr=False)


class OpenRouterClient:
    gateway = 'openrouter'

    def __init__(self, config, transport=stdlib_transport):
        self.config, self.transport = config, transport

    def _base_body(self, messages, budget):
        provider = {'allow_fallbacks': False}
        if self.config.provider_order:
            provider['order'] = list(self.config.provider_order)
        if self.config.require_parameters:
            provider['require_parameters'] = True
        # Provider-specific stateless continuation never crosses into DS.
        wire_messages = [{k: v for k, v in m.items() if k != '_codex_output'} for m in messages]
        return {'model': self.config.model, 'messages': wire_messages,
                'max_tokens': budget.output_tokens,
                'reasoning': {'effort': self.config.reasoning_effort},
                'usage': {'include': True}, 'provider': provider}

    def _headers(self):
        return {'Authorization': 'Bearer ' + self.config.api_key, 'Content-Type': 'application/json'}

    async def call(self, messages, schema, definitions, budget, usage_sink, *, tool_choice=None):
        body = self._base_body(messages, budget)
        if tool_choice is not None:
            body['tool_choice'] = tool_choice
        if tool_choice is None or tool_choice == 'auto':
            body['response_format'] = {'type': 'json_schema', 'json_schema': {
                'name': 'execution_result', 'strict': True, 'schema': schema}}
        if definitions:
            body['tools'] = definitions
        attempt_id, started_at = new_attempt()
        response, uncertain, cancelled = None, False, False
        try:
            # Timeout cannot prove provider non-execution; never replay this attempt.
            response = await asyncio.wait_for(self.transport(
                self.config.base_url.rstrip('/') + '/chat/completions',
                self._headers(),
                body, budget.timeout_seconds), timeout=budget.timeout_seconds)
            if not isinstance(response, HTTPResponse):
                raise ValueError('invalid transport response')
        except asyncio.CancelledError:
            uncertain, cancelled = True, True
        except (asyncio.TimeoutError, TimeoutError, OSError, ValueError):
            uncertain = True
        record = map_usage(response.body if response else None, attempt_id=attempt_id,
                           started_at=started_at, requested_model=self.config.model,
                           outcome=('uncertain' if uncertain else
                                    'success' if response.status == 200 else 'http_error'),
                           http_status=response.status if response else None, gateway=self.gateway)
        try:
            usage_sink.record(record)
        except Exception:
            # No next call is allowed after accounting durability fails.
            return Attempt(response, attempt_id, uncertain=True, accounting_failed=True)
        if cancelled:
            raise asyncio.CancelledError
        return Attempt(response, attempt_id, uncertain)
