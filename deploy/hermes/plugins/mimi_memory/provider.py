"""Native Hermes provider: static snapshots and explicit Core context tools only."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Callable

from agent.memory_provider import MemoryProvider
from adapters.capability_contracts import MemoryProjection, strip_model_supplied_bindings
from .core_port import CoreContextPort, read_binding


class MimiMemoryProvider(MemoryProvider):
    def __init__(self, port_factory: Callable[[dict, str], CoreContextPort] | None = None):
        self._factory = port_factory
        self._binding = None
        self._home = os.environ.get('HERMES_HOME', '')
        self._reason = 'not_initialized'
        self._ready = False
        self._ports = {}
        self._known = {}
        self._requests = {}
        self._prompt = ''
        self._session_id = ''
        self._init_kwargs = {}
        self._primary = False
        self._author_allowed = True

    @property
    def name(self) -> str:
        return 'mimi_memory'

    def is_available(self) -> bool:
        if self._factory is None:
            self._reason = 'core_context_v17_not_wired'
            return False
        try:
            self._binding = read_binding(self._home)
        except (ValueError, OSError) as exc:
            self._reason = str(exc) if isinstance(exc, ValueError) else 'binding_invalid'
            return False
        self._reason = ''
        return True

    def unavailable_reason(self) -> str:
        return self._reason

    def initialize(self, session_id: str, **kwargs) -> None:
        self._ready = False
        self._prompt = ''
        self._ports = {}
        self._known = {}
        self._requests = {}
        self._session_id = session_id
        self._init_kwargs = dict(kwargs)
        self._author_allowed = True
        if not self.is_available():
            return
        try:
            home = Path(kwargs.get('hermes_home', ''))
            if not home.is_absolute() or home.is_symlink() or home.resolve() != Path(self._binding['home']).resolve():
                raise ValueError('binding_home_mismatch')
            if kwargs.get('user_id') is not None and kwargs['user_id'] != self._binding['owner_user_id']:
                raise ValueError('binding_user_mismatch')
            if kwargs.get('agent_identity') is not None and kwargs['agent_identity'] != self._binding['profile']:
                raise ValueError('binding_profile_mismatch')
            self._primary = kwargs.get('agent_context', 'primary') == 'primary'
            projections = []
            for scope in self._binding['read_scopes']:
                rows = self._rows(scope)
                self._known[scope] = rows
                projections.append(self._projection(scope, rows).to_dict())
            header = 'mimi_memory session snapshot\n' + json.dumps({
                'owner_ref': self._binding['owner_ref'], 'profile': self._binding['profile'],
                'revision': {p['scope']: p['revision'] for p in projections}},
                ensure_ascii=False, sort_keys=True) + '\n'
            if len(header) > 2000:
                raise ValueError('snapshot_metadata_too_large')
            facts = '\n'.join(json.dumps({'scope': p['scope'], 'subject_key': fact['subject_key'],
                                          'summary': fact['summary'], 'version': fact['version']},
                                         ensure_ascii=False, sort_keys=True)
                              for p in projections for fact in p['facts'])
            self._prompt = header + facts[:2000 - len(header)]
            self._reason = ''
            self._ready = True
        except Exception:
            self._ports = {}
            self._known = {}
            self._reason = 'binding_or_port_unavailable'

    def _port(self, scope: str) -> CoreContextPort:
        if scope not in self._binding['read_scopes'] + self._binding['write_scopes']:
            raise ValueError('scope_denied')
        if scope not in self._ports:
            self._ports[scope] = self._factory(deepcopy(self._binding), scope)
        return self._ports[scope]

    def _rows(self, scope: str) -> list[dict]:
        # Include tombstones for revision/conflict checks; never project their contents.
        rows = self._port(scope).get_context(include_historical=True)
        for row in rows:
            if (row.get('owner_ref') != self._binding['owner_ref'] or row.get('scope') != scope
                    or type(row.get('version')) is not int or row['version'] < 1):
                raise ValueError('port_binding_or_version_mismatch')
        return deepcopy(rows)

    @staticmethod
    def _revision(rows: list[dict]) -> str:
        return str(max((r['version'] for r in rows), default=0))

    def _projection(self, scope: str, rows: list[dict]) -> MemoryProjection:
        active = []
        for row in sorted(rows, key=lambda r: r['subject_key']):
            if row['lifecycle'] in ('withdrawn', 'historical'):
                continue
            if row.get('valid_until'):
                expiry = datetime.fromisoformat(row['valid_until'].replace('Z', '+00:00'))
                if expiry <= datetime.now(timezone.utc):
                    continue
            active.append(row)
        validity = ('corrected' if any(r['version'] > 1 for r in active) else 'active') if active else (
            'withdrawn' if any(r['lifecycle'] == 'withdrawn' for r in rows) else 'unknown')
        projection = MemoryProjection(owner_ref=self._binding['owner_ref'], scope=scope,
                                      revision=self._revision(rows), facts=tuple(active),
                                      source_refs=tuple(r['source_ref'] for r in active if r.get('source_ref')),
                                      validity=validity)
        projection.validate()
        return projection

    def system_prompt_block(self) -> str:
        return self._prompt

    def get_tool_schemas(self) -> list[dict]:
        binding = self._binding or {}
        schemas = []
        for action, scopes in (('recall', binding.get('read_scopes', [])),
                               ('remember', binding.get('write_scopes', [])),
                               ('forget', binding.get('write_scopes', []))):
            properties = {'scope': {'type': 'string', 'enum': list(scopes)}}
            required = ['scope']
            if action != 'recall':
                properties['subject_key'] = {'type': 'string', 'minLength': 1}
                properties['expected_revision'] = {'type': 'string', 'description':
                    'Revision returned by recall or a write; required for corrections and withdrawal.'}
                required.append('subject_key')
            if action == 'remember':
                properties['summary'] = {'type': 'string', 'minLength': 1, 'maxLength': 500}
                required.append('summary')
            if action == 'forget':
                required.append('expected_revision')
            schemas.append({'name': 'mimi_memory_' + action,
                            'description': {'recall': 'Read explicitly permitted Core memory in this scope.',
                                'remember': 'Store an explicitly requested stable fact, preference or correction. '
                                            'Do not store conversation transcripts or learning-library material.',
                                'forget': 'Withdraw a memory as a permanent tombstone; cannot be restored by remember.'}[action],
                            'parameters': {'type': 'object', 'properties': properties,
                                           'required': required, 'additionalProperties': False}})
        return schemas

    @staticmethod
    def _error(reason: str, **extra) -> dict:
        return dict(applied=False, reason=reason, **extra)

    def handle_tool_call(self, tool_name: str, args: dict, **kwargs) -> str:
        try:
            clean = strip_model_supplied_bindings(args)
            if not isinstance(clean, dict):
                result = self._error('invalid_args')
            else:
                result = self._handle(tool_name, clean, kwargs)
        except (ValueError, TypeError, KeyError):
            result = self._error('invalid_args')
        except Exception:
            result = self._error('unavailable')
        try:
            return json.dumps(result, ensure_ascii=False, allow_nan=False)
        except (ValueError, TypeError):
            return json.dumps(self._error('unavailable'))

    def _handle(self, name: str, args: dict, host: dict) -> dict:
        if name not in {'mimi_memory_recall', 'mimi_memory_remember', 'mimi_memory_forget'}:
            return self._error('unknown_tool')
        if not self._ready:
            return self._error('unavailable', detail=self._reason)
        recall = name == 'mimi_memory_recall'
        scope = args.get('scope')
        allowed = self._binding['read_scopes' if recall else 'write_scopes']
        if scope not in allowed:
            return self._error('scope_denied')
        if not recall and not self._primary:
            return self._error('read_only')
        if not recall and not self._author_allowed:
            return self._error('author_mismatch')
        try:
            rows = self._rows(scope)
        except Exception:
            return self._error('unavailable')
        if recall:
            self._known[scope] = rows
            return self._projection(scope, rows).to_dict()
        subject = args.get('subject_key')
        if not isinstance(subject, str) or not subject.strip():
            return self._error('invalid_args')
        subject = subject.strip().lower()
        current = next((r for r in rows if r['subject_key'] == subject), None)
        known = next((r for r in self._known.get(scope, []) if r['subject_key'] == subject), None)
        if current and current['lifecycle'] == 'withdrawn' and name == 'mimi_memory_remember':
            return self._error('withdrawn', revision=self._revision(rows), context=None)
        summary = args.get('summary')
        if name == 'mimi_memory_remember':
            if not isinstance(summary, str):
                return self._error('invalid_args')
            summary = ' '.join(summary.split())
            if not summary or len(summary) > 500:
                return self._error('invalid_args')
        # Host request IDs are never accepted from model args. Without one, exact
        # same-session calls are idempotent via a session-bound canonical digest.
        request = host.get('request_key')
        if request is not None and (not isinstance(request, str) or not request.strip()):
            return self._error('invalid_args')
        if request is None:
            canonical = json.dumps([self._session_id, name, scope, subject, summary,
                                    args.get('expected_revision')], sort_keys=True, ensure_ascii=False)
            request = 'mimi_memory:' + hashlib.sha256(canonical.encode()).hexdigest()
        cache_key = (scope, request)
        if cache_key in self._requests:
            method, payload = self._requests[cache_key]
            receipt = getattr(self._port(scope), method)(**payload)
            return self._finish(scope, receipt, method == 'upsert_context' and bool(known))
        expected = args.get('expected_revision')
        correction = current is not None
        if (correction or name == 'mimi_memory_forget') and expected is None:
            return self._error('expected_revision_required')
        if expected is not None and not isinstance(expected, str):
            return self._error('invalid_args')
        if expected is not None and expected != self._revision(rows):
            return self._error('version_conflict', revision=self._revision(rows), context=None)
        # A newer row may be hidden by the max(version) projection revision;
        # compare the subject version too, using the separate observed view.
        if current and (known is None or known['version'] != current['version']):
            return self._error('version_conflict', revision=self._revision(rows), context=None)
        if name == 'mimi_memory_forget':
            method = 'withdraw_context'
            payload = dict(subject_key=subject, request_key=request)
        else:
            method = 'upsert_context'
            payload = dict(subject_key=subject, summary=summary, lifecycle='active',
                           source='hermes:mimi_memory', source_ref=None, request_key=request,
                           expected_version=known['version'] if known else 0)
        receipt = getattr(self._port(scope), method)(**payload)
        result = self._finish(scope, receipt, correction)
        if result.get('applied'):
            self._requests[cache_key] = (method, payload)
        return result

    def _finish(self, scope: str, receipt: dict, corrected: bool) -> dict:
        if not isinstance(receipt, dict) or type(receipt.get('applied')) is not bool:
            return self._error('unavailable')
        context = receipt.get('context')
        if context is not None and (not isinstance(context, dict)
                or context.get('owner_ref') != self._binding['owner_ref'] or context.get('scope') != scope):
            return self._error('unavailable')
        try:
            json.dumps(receipt, allow_nan=False)
        except (ValueError, TypeError):
            return self._error('unavailable')
        # Reading after a write may fail; preserve the durable receipt as such.
        try:
            rows = self._rows(scope)
            self._known[scope] = rows
            revision = self._revision(rows)
        except Exception:
            revision = None
        result = deepcopy(receipt)
        result['revision'] = revision
        context = result.get('context')
        if context and context.get('lifecycle') == 'withdrawn':
            result['validity'] = 'withdrawn'
        else:
            result['validity'] = 'corrected' if corrected else 'active'
        return result

    def on_turn_start(self, turn_number: int, message: str, **kwargs) -> None:
        author = kwargs.get('author_id')
        self._author_allowed = bool(self._binding) and (
            author is None or author == self._binding['owner_user_id']) and not kwargs.get('author_is_bot', False)

    def on_session_switch(self, new_session_id: str, *, parent_session_id: str = '',
                          reset: bool = False, rewound: bool = False, **kwargs) -> None:
        self._session_id = new_session_id
        if reset:
            self.initialize(new_session_id, **self._init_kwargs)

    def identity_signature(self) -> dict:
        if self._binding is None:
            try:
                self._binding = read_binding(self._home)
            except (ValueError, OSError):
                return {}
        return {'mimi_memory.owner_ref': self._binding['owner_ref'],
                'mimi_memory.profile': self._binding['profile']}

    # Every optional background/write hook inherits the pinned ABC's no-op.
    # This includes prefetch (""), on_pre_compress (""), and backup_paths ([]).
