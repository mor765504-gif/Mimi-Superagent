"""Luna over the ChatGPT subscription (Codex backend Responses API).

Translates the runner's Chat Completions shape to Responses items and back, so
the runner, budgets and retries stay unchanged. The OAuth credential is a
dedicated file owned by this adapter (never shared with Hermes, whose refresh
would rotate the same refresh token); it is read and refreshed lazily under an
exclusive lock. Requests leave through LUNA_CODEX_PROXY when set.
"""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import fcntl
import json
import os
import tempfile
import time
from urllib import parse, request

from .openrouter_client import Attempt, HTTPResponse, OpenRouterClient
from .usage import map_usage, new_attempt

CODEX_URL = 'https://chatgpt.com/backend-api/codex/responses'
TOKEN_URL = 'https://auth.openai.com/oauth/token'
CLIENT_ID = 'app_EMoamEEZ73f0CkXaXp7hrann'
REFRESH_SKEW_SECONDS = 300
# Plan exhaustion / plan exclusion: retrying Luna cannot help until the plan resets.
HARD_QUOTA_CODES = frozenset(('usage_limit_reached', 'usage_not_included', 'insufficient_quota'))


def is_hard_quota(response):
    """True only for an explicit subscription quota wall, never for ordinary throttling."""
    if not isinstance(response, HTTPResponse) or response.status != 429:
        return False
    err = response.body.get('error') if isinstance(response.body, dict) else None
    err = err if isinstance(err, dict) else {}
    return bool({err.get('type'), err.get('code')} & HARD_QUOTA_CODES)


def _claims(token):
    try:
        part = token.split('.')[1]
        return json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
    except (AttributeError, IndexError, ValueError, UnicodeError):
        return {}


def _post_form(form, proxy=None):
    handlers = [request.ProxyHandler({'https': proxy})] if proxy else []
    req = request.Request(TOKEN_URL, data=parse.urlencode(form).encode(), method='POST',
                          headers={'Content-Type': 'application/x-www-form-urlencoded',
                                   'Accept': 'application/json'})
    with request.build_opener(*handlers).open(req, timeout=30) as response:
        return json.loads(response.read(1024 * 1024))


class CodexAuth:
    def __init__(self, path, *, proxy=None, post=None):
        self.path, self.proxy = path, proxy
        self.post = post or (lambda form: _post_form(form, proxy))

    def _refresh_locked(self):
        with open(self.path + '.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with open(self.path) as stream:  # re-read: another process may have refreshed
                data = json.load(stream)
            token = data.get('access_token')
            if _claims(token).get('exp', 0) - time.time() > REFRESH_SKEW_SECONDS:
                return token
            fresh = self.post({'grant_type': 'refresh_token', 'client_id': CLIENT_ID,
                               'refresh_token': data['refresh_token']})
            if not isinstance(fresh, dict) or not fresh.get('access_token'):
                raise OSError('codex_refresh_failed')
            data.update({k: fresh[k] for k in ('access_token', 'refresh_token', 'id_token') if fresh.get(k)})
            directory = os.path.dirname(os.path.abspath(self.path))
            fd, tmp = tempfile.mkstemp(dir=directory, prefix='.luna-codex-')
            try:
                with os.fdopen(fd, 'w') as out:
                    json.dump(data, out)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            except BaseException:
                os.unlink(tmp)
                raise
            return data['access_token']

    async def access_token(self):
        with open(self.path) as stream:
            token = json.load(stream).get('access_token')
        if _claims(token).get('exp', 0) - time.time() > REFRESH_SKEW_SECONDS:
            return token
        return await asyncio.to_thread(self._refresh_locked)


def make_codex_transport(proxy=None):
    async def transport(url, headers, body, timeout):
        """POST, read the SSE stream, return the terminal response object (or the error body)."""
        import httpx
        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=timeout, proxy=proxy,
                                         trust_env=False) as client:
                async with client.stream('POST', url, headers=headers,
                                         content=json.dumps(body, allow_nan=False).encode()) as response:
                    if response.status_code != 200:
                        raw = await response.aread()
                        try:
                            parsed = json.loads(raw)
                        except (ValueError, UnicodeError):
                            parsed = {}
                        return HTTPResponse(response.status_code, parsed if isinstance(parsed, dict) else {},
                                            dict(response.headers))
                    output_items = {}
                    async for line in response.aiter_lines():
                        if not line.startswith('data:'):
                            continue
                        try:
                            event = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if not isinstance(event, dict):
                            continue
                        kind = event.get('type')
                        if kind == 'response.output_item.done':
                            index, item = event.get('output_index'), event.get('item')
                            if type(index) is int and isinstance(item, dict):
                                output_items[index] = item
                        if kind in ('response.completed', 'response.incomplete'):
                            body = dict(event.get('response') or {})
                            # Codex terminal events can omit output even though done
                            # events already delivered complete function/message items.
                            if not body.get('output'):
                                body['output'] = [output_items[i] for i in sorted(output_items)]
                            return HTTPResponse(200, body, dict(response.headers))
                        if kind in ('response.failed', 'error'):
                            err = (event.get('response') or {}).get('error') or event.get('error') or event
                            codes = {err.get('type'), err.get('code')} if isinstance(err, dict) else set()
                            status = (429 if codes & (HARD_QUOTA_CODES | {'rate_limit_exceeded'}) else
                                      503 if codes & {'server_error', 'service_unavailable'} else 400)
                            return HTTPResponse(status, {'error': err}, dict(response.headers))
                    raise OSError('codex_stream_ended_without_result')
        except httpx.RequestError:
            raise OSError('provider_transport_unavailable') from None
    return transport


def _to_input(messages):
    instructions, items = [], []
    for m in messages:
        role = m.get('role')
        if role == 'system':
            instructions.append(m['content'])
        elif role == 'tool':
            items.append({'type': 'function_call_output', 'call_id': m['tool_call_id'],
                          'output': m['content'] if isinstance(m['content'], str) else json.dumps(m['content'])})
        elif role == 'assistant' and m.get('_codex_output'):
            items.extend(m['_codex_output'])
        elif role == 'assistant' and m.get('tool_calls'):
            items.extend({'type': 'function_call', 'call_id': c['id'], 'name': c['function']['name'],
                          'arguments': c['function']['arguments']} for c in m['tool_calls'])
        else:
            kind = 'output_text' if role == 'assistant' else 'input_text'
            items.append({'role': role, 'content': [{'type': kind, 'text': m['content']}]})
    return '\n\n'.join(instructions), items


def _to_chat(body):
    """Responses result -> the Chat Completions shape the runner validates."""
    text, calls, refusal = [], [], None
    for item in body.get('output') or ():
        if item.get('type') == 'function_call':
            calls.append({'id': item.get('call_id'), 'type': 'function',
                          'function': {'name': item.get('name'), 'arguments': item.get('arguments')}})
        elif item.get('type') == 'message':
            for part in item.get('content') or ():
                if part.get('type') == 'output_text':
                    text.append(part.get('text') or '')
                elif part.get('type') == 'refusal':
                    refusal = part.get('refusal') or 'refused'
    message = {'role': 'assistant', 'content': ''.join(text) if text else None}
    if calls:
        message['tool_calls'] = calls
    if refusal:
        message['refusal'] = refusal
    finish = ('length' if body.get('status') == 'incomplete' else 'tool_calls' if calls else 'stop')
    usage = body.get('usage') if isinstance(body.get('usage'), dict) else {}
    return {'id': body.get('id'), 'model': body.get('model'), 'provider': 'openai-codex',
            'choices': [{'message': message, 'finish_reason': finish}],
            'usage': {'prompt_tokens': usage.get('input_tokens'),
                      'completion_tokens': usage.get('output_tokens'),
                      'prompt_tokens_details': usage.get('input_tokens_details') or {},
                      'completion_tokens_details': usage.get('output_tokens_details') or {}}}


@dataclass(frozen=True)
class CodexClientConfig:
    model: str
    auth_file: str
    reasoning_effort: str = 'high'
    proxy: str | None = None

    def __post_init__(self):
        if not isinstance(self.model, str) or not self.model or any(c.isspace() or c == ',' for c in self.model):
            raise ValueError('one explicit model required')
        if not isinstance(self.auth_file, str) or not os.path.isabs(self.auth_file):
            raise ValueError('LUNA_CODEX_AUTH_FILE must be an absolute path')
        if self.reasoning_effort not in ('low', 'medium', 'high'):
            raise ValueError('invalid reasoning effort')
        if self.proxy is not None and not self.proxy.startswith(('http://', 'socks5://', 'socks5h://')):
            raise ValueError('invalid LUNA_CODEX_PROXY')

    @classmethod
    def from_env(cls, env):
        return cls(model=env.get('LUNA_MODEL', ''), auth_file=env.get('LUNA_CODEX_AUTH_FILE', ''),
                   reasoning_effort=env.get('LUNA_REASONING_EFFORT', 'high'),
                   proxy=env.get('LUNA_CODEX_PROXY') or None)


class CodexClient(OpenRouterClient):
    gateway = 'codex'

    def __init__(self, config, transport=None, auth=None):
        self.config = config
        self.transport = transport or make_codex_transport(config.proxy)
        self.auth = auth or CodexAuth(config.auth_file, proxy=config.proxy)

    async def call(self, messages, schema, definitions, budget, usage_sink, *, tool_choice=None):
        instructions, items = _to_input(messages)
        body = {'model': self.config.model, 'instructions': instructions, 'input': items,
                'reasoning': {'effort': self.config.reasoning_effort}, 'store': False, 'stream': True,
                'include': ['reasoning.encrypted_content']}
        if definitions:
            body['tools'] = [{'type': 'function', 'name': d['function']['name'],
                              'description': d['function'].get('description', ''),
                              'parameters': d['function']['parameters'], 'strict': True} for d in definitions]
        if isinstance(tool_choice, dict):
            body['tool_choice'] = {'type': 'function', 'name': tool_choice['function']['name']}
        elif tool_choice is not None:
            body['tool_choice'] = tool_choice
        if tool_choice is None or tool_choice == 'auto':
            body['text'] = {'format': {'type': 'json_schema', 'name': 'execution_result',
                                       'strict': True, 'schema': schema}}
        attempt_id, started_at = new_attempt()
        response, uncertain, cancelled = None, False, False
        dispatched, unavailable, continuation = False, False, ()
        try:
            token = await asyncio.wait_for(self.auth.access_token(), timeout=budget.timeout_seconds)
            headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
                       'Accept': 'text/event-stream', 'originator': 'codex_cli_rs'}
            account = _claims(token).get('https://api.openai.com/auth', {}).get('chatgpt_account_id')
            if account:
                headers['ChatGPT-Account-ID'] = account
            dispatched = True
            response = await asyncio.wait_for(self.transport(CODEX_URL, headers, body, budget.timeout_seconds),
                                              timeout=budget.timeout_seconds)
            if not isinstance(response, HTTPResponse):
                raise ValueError('invalid transport response')
            if response.status == 200:
                continuation = tuple(response.body.get('output') or ())
                tokens = (response.body.get('usage') or {}).get('output_tokens')
                if type(tokens) is int and tokens > budget.output_tokens:
                    # The subscription endpoint rejects max_output_tokens. We
                    # can reject an oversized result, not cap provider spending.
                    response = HTTPResponse(200, dict(response.body, status='incomplete'), response.headers)
                response = HTTPResponse(200, _to_chat(response.body), response.headers)
        except asyncio.CancelledError:
            uncertain, cancelled = True, True
        except (asyncio.TimeoutError, TimeoutError, OSError, ValueError, KeyError):
            uncertain, unavailable = dispatched, not dispatched
        record = map_usage(response.body if response else None, attempt_id=attempt_id,
                           started_at=started_at, requested_model=self.config.model,
                           outcome=('uncertain' if uncertain else 'unavailable' if unavailable else
                                    'success' if response.status == 200 else 'http_error'),
                           http_status=response.status if response else None, gateway=self.gateway)
        try:
            usage_sink.record(record)
        except Exception:
            return Attempt(response, attempt_id, uncertain=True, accounting_failed=True)
        if cancelled:
            raise asyncio.CancelledError
        return Attempt(response, attempt_id, uncertain, unavailable=unavailable, continuation=continuation)
