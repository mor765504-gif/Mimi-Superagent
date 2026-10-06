"""Gemini via the local agy gateway (Google AI Pro subscription).

The gateway owns the Google login; this client only speaks the four socket ops.
Antigravity never runs tools: when tools are offered, the output schema becomes
an envelope {kind: tool_call|final, tool_call, final} and a tool_call is
translated into the runner's Chat Completions `tool_calls`, so the runner stays
the only tool executor with its existing permission validation.

One execution keeps one warm agy session: a call whose messages extend what an
open session has already seen sends only the new tool results / user turns.
Anything else (new execution, fallback return, broken session) starts fresh.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
import time
from uuid import uuid4

from .openrouter_client import Attempt, HTTPResponse
from .policy import parse_json
from .usage import map_usage, new_attempt

MODELS = ('gemini-3.8-flash-medium', 'gemini-3.8-flash-high')
MAX_SESSIONS = 8
SESSION_IDLE_SECONDS = 90
TOOL_RULES = (
    'You never run tools yourself. The host runs them. Reply with exactly one JSON object: '
    'either {"kind":"tool_call","tool_call":{"name":<tool name>,"arguments_json":<JSON object as a string>},'
    '"final":null} to request ONE tool, or {"kind":"final","tool_call":null,"final":<result>} '
    'where <result> matches the result schema.')


@dataclass(frozen=True)
class AgyClientConfig:
    model: str
    socket: str

    def __post_init__(self):
        if self.model not in MODELS:
            raise ValueError('agy model must be one of ' + ', '.join(MODELS))
        if not isinstance(self.socket, str) or not os.path.isabs(self.socket):
            raise ValueError('AGY_SOCKET must be an absolute path')

    @classmethod
    def from_env(cls, env):
        return cls(model=env.get('LUNA_MODEL', ''), socket=env.get('AGY_SOCKET', '/run/assisthub-agy/agy.sock'))


class SocketConnection:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    @classmethod
    async def open(cls, path):
        reader, writer = await asyncio.open_unix_connection(path, limit=1024 * 1024)
        return cls(reader, writer)

    async def request(self, message):
        self.writer.write((json.dumps(message, ensure_ascii=False, allow_nan=False) + '\n').encode())
        await self.writer.drain()
        line = await self.reader.readline()
        if not line:
            raise ConnectionResetError('gateway closed')
        reply = json.loads(line)
        if not isinstance(reply, dict):
            raise ValueError('invalid gateway reply')
        return reply

    async def close(self):
        try:
            self.writer.write(b'{"op":"session_close"}\n')
            self.writer.close()
        except (OSError, RuntimeError):
            pass


def envelope_schema(schema, definitions, tool_choice):
    if not definitions:
        return schema
    names = [d['function']['name'] for d in definitions]
    if isinstance(tool_choice, dict):
        names = [tool_choice['function']['name']]
    kinds = ['tool_call'] if tool_choice not in (None, 'auto') else ['tool_call', 'final']
    call = {'type': ['object', 'null'], 'additionalProperties': False, 'required': ['name', 'arguments_json'],
            'properties': {'name': {'type': 'string', 'enum': names}, 'arguments_json': {'type': 'string'}}}
    final = dict(schema, type=[schema['type'], 'null']) if isinstance(schema.get('type'), str) else schema
    return {'type': 'object', 'additionalProperties': False, 'required': ['kind', 'tool_call', 'final'],
            'properties': {'kind': {'type': 'string', 'enum': kinds}, 'tool_call': call, 'final': final}}


def _plain(messages):
    return [{k: v for k, v in m.items() if not k.startswith('_')} for m in messages]


def render(messages, schema, definitions, tool_choice, *, first):
    """Messages -> one stdin turn. Assistant echoes are skipped: the session saw them."""
    parts = []
    for m in messages:
        role, content = m.get('role'), m.get('content')
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        if role == 'system':
            parts.append('[host instructions]\n' + content)
        elif role == 'tool':
            parts.append('[tool result ' + str(m.get('tool_call_id')) + ']\n' + content)
        elif role == 'assistant':
            if first:  # fresh session continuing an earlier transcript
                calls = m.get('tool_calls') or ()
                parts.append('[your earlier reply]\n' + (content or json.dumps(
                    [{'id': c['id'], 'name': c['function']['name'], 'arguments_json': c['function']['arguments']}
                     for c in calls])))
        else:
            parts.append('[user]\n' + content)
    if first:
        head = ['[result schema]\n' + json.dumps(schema, ensure_ascii=False)]
        if definitions:
            head.append('[tools]\n' + json.dumps([{'name': d['function']['name'],
                                                   'description': d['function'].get('description', ''),
                                                   'parameters': d['function']['parameters']}
                                                  for d in definitions], ensure_ascii=False))
            head.append(TOOL_RULES)
        parts = head + parts
    if definitions and tool_choice not in (None, 'auto'):
        parts.append('[host] This turn must be a tool_call.')
    return '\n\n'.join(parts)


def _to_chat(reply, definitions, budget):
    structured = reply.get('structured')
    if structured is None:
        try:
            structured = parse_json(reply.get('text') or '')
        except ValueError:
            structured = None
    message, finish = {'role': 'assistant', 'content': None}, 'stop'
    call = structured.get('tool_call') if isinstance(structured, dict) else None
    if not isinstance(structured, dict):
        # Hand the raw text to the runner: its schema validation and single repair apply.
        message['content'] = reply.get('text') or ''
    elif definitions and structured.get('kind') == 'tool_call' and isinstance(call, dict):
        message['tool_calls'] = [{'id': 'agy-' + uuid4().hex[:16], 'type': 'function',
                                  'function': {'name': call.get('name'), 'arguments': call.get('arguments_json')}}]
        finish = 'tool_calls'
    elif definitions:
        message['content'] = json.dumps(structured.get('final') if structured.get('kind') == 'final'
                                        else structured, ensure_ascii=False)
    else:
        message['content'] = json.dumps(structured, ensure_ascii=False)
    usage = reply.get('usage') if isinstance(reply.get('usage'), dict) else {}
    tokens = usage.get('output_tokens')
    if type(tokens) is int and tokens > budget.output_tokens:
        # agy has no server-side cap; reject an oversized result like the Codex route.
        finish = 'length'
    return {'id': None, 'model': reply.get('model'), 'provider': 'google-agy',
            'choices': [{'message': message, 'finish_reason': finish}],
            'usage': {'prompt_tokens': usage.get('input_tokens'), 'completion_tokens': tokens,
                      'prompt_tokens_details': {'cached_tokens': usage.get('cache_read_tokens')},
                      'completion_tokens_details': {}}}


class _Session:
    def __init__(self, connection, key):
        self.connection, self.key = connection, key
        self.seen, self.used = [], time.monotonic()


class AgyClient:
    gateway = 'agy'

    def __init__(self, config, connect=None):
        self.config = config
        self.connect = connect or (lambda: SocketConnection.open(config.socket))
        self.sessions = []

    async def _drop(self, session):
        if session in self.sessions:
            self.sessions.remove(session)
        await session.connection.close()

    async def _prune(self):
        now = time.monotonic()
        for session in list(self.sessions):
            if now - session.used > SESSION_IDLE_SECONDS:
                await self._drop(session)
        while len(self.sessions) >= MAX_SESSIONS:
            await self._drop(self.sessions[0])

    def _find(self, messages, key):
        for session in self.sessions:
            if session.key == key and len(messages) > len(session.seen) and messages[:len(session.seen)] == session.seen:
                return session
        return None

    async def call(self, messages, schema, definitions, budget, usage_sink, *, tool_choice=None):
        plain = _plain(messages)
        key = json.dumps([schema, definitions], sort_keys=True)
        wire_schema = envelope_schema(schema, definitions, None)
        attempt_id, started_at = new_attempt()
        response, uncertain, cancelled, unavailable, dispatched = None, False, False, False, False
        session = None
        try:
            await self._prune()
            session = self._find(plain, key)
            first = session is None
            delta = plain if first else plain[len(session.seen):]
            prompt = render(delta, schema, definitions, tool_choice, first=first)
            if first:
                connection = await asyncio.wait_for(self.connect(), timeout=budget.timeout_seconds)
                session = _Session(connection, key)
                reply = await asyncio.wait_for(connection.request(
                    {'op': 'session_start', 'model': self.config.model, 'schema': wire_schema}),
                    timeout=budget.timeout_seconds)
                if not reply.get('ok'):
                    await connection.close()
                    session = None
                    raise _GatewayError(reply.get('error'))
                self.sessions.append(session)
            dispatched = True
            session.used = time.monotonic()
            reply = await asyncio.wait_for(session.connection.request(
                {'op': 'session_turn', 'prompt': prompt, 'timeout': budget.timeout_seconds}),
                timeout=budget.timeout_seconds + 5)
            if not reply.get('ok'):
                await self._drop(session)
                raise _GatewayError(reply.get('error'))
            body = _to_chat(reply, definitions, budget)
            response = HTTPResponse(200, body)
            if body['choices'][0]['finish_reason'] == 'tool_calls':
                session.seen = plain
            else:
                await self._drop(session)
        except _GatewayError as error:
            response, unavailable, uncertain = _map_error(error.reason, dispatched)
        except asyncio.CancelledError:
            uncertain, cancelled = True, True
            if session is not None:
                await self._drop(session)
        except (asyncio.TimeoutError, TimeoutError, OSError, ValueError, KeyError, TypeError):
            uncertain, unavailable = dispatched, not dispatched
            if session is not None:
                await self._drop(session)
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
        return Attempt(response, attempt_id, uncertain, unavailable=unavailable)


class _GatewayError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason if isinstance(reason, str) else 'agent_error'


def _map_error(reason, dispatched):
    """Gateway reason -> (response, unavailable, uncertain) in the runner's vocabulary."""
    if reason == 'quota':
        # Same hard-quota code as Codex, so is_hard_quota() routes it to DS fallback.
        return HTTPResponse(429, {'error': {'type': 'usage_limit_reached', 'code': 'agy_quota'}}), False, False
    if reason in ('auth', 'region'):
        # Not logged in, or refused for location even after the gateway's Korea retry:
        # nothing was inferred, so this execution may fall back to DS.
        return None, True, False
    if reason == 'busy':
        return HTTPResponse(503, {'error': {'code': 'agy_busy'}}, {'Retry-After': '1'}), False, False
    if reason in ('model_not_allowed', 'invalid_request'):
        return HTTPResponse(400, {'error': {'code': 'agy_' + reason}}), False, False
    if reason == 'timeout' or dispatched:
        return None, False, True
    return None, True, False
