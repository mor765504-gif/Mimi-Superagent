"""Synthetic D006 host-bound Core port and isolated Hermes test fixtures."""
import copy
import importlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERMES_SOURCE = Path('/Users/run176504/.hermes/hermes-agent')
PLUGIN = Path(__file__).resolve().parents[1]


class FakeCore:
    def __init__(self):
        self.rows = {}
        self.requests = {}
        self.calls = []
        self.events = []

    def factory(self, binding, scope):
        return FakeBoundPort(self, binding['owner_ref'], scope)

    def writes(self):
        return [c for c in self.calls if c['operation'] not in ('get_context', 'get_memory_snapshot', 'replay_status')]


class FakeBoundPort:
    """Owner/scope are transport context, never operation arguments."""
    def __init__(self, store, owner, scope):
        self.store, self.owner, self.scope = store, owner, scope

    def _call(self, operation, args):
        assert not {'owner_ref', 'scope'} & args.keys()
        self.store.calls.append(dict(operation=operation, owner_ref=self.owner,
                                     scope=self.scope, args=copy.deepcopy(args)))

    def get_context(self, include_historical=False):
        self._call('get_context', {'include_historical': include_historical})
        return copy.deepcopy([r for (o, s, _), r in self.store.rows.items()
                              if o == self.owner and s == self.scope and
                              r['lifecycle'] != 'withdrawn' and
                              (include_historical or r['lifecycle'] != 'historical')])

    def get_memory_snapshot(self):
        from datetime import datetime, timezone
        from assisthub_core.tasks import due_instant, parse_due
        self._call('get_memory_snapshot', {})
        rows = [r for (o, s, _), r in self.store.rows.items() if (o, s) == (self.owner, self.scope)]
        revision = max((i for i, owner, scope in self.store.events
                        if (owner, scope) == (self.owner, self.scope)), default=0)
        active = []
        for row in rows:
            expiry, kind = parse_due(row.get('valid_until'))
            if row['lifecycle'] not in ('historical', 'withdrawn') and (
                    expiry is None or due_instant(expiry, kind) > datetime.now(timezone.utc)):
                active.append(row)
        return copy.deepcopy(dict(owner_ref=self.owner, scope=self.scope, scope_revision=str(revision),
            facts=active,
            tombstones=[{k: r[k] for k in ('subject_key', 'version', 'updated_at')}
                        for r in rows if r['lifecycle'] == 'withdrawn']))

    def _digest(self, operation, args):
        # Independent contract model (do not call the client's digest helper).
        import hashlib
        payload = dict(subject_key=args['subject_key'].strip().lower())
        if operation == 'upsert_context':
            payload.update(summary=' '.join(args['summary'].split()), domain=args.get('domain'),
                           lifecycle=args.get('lifecycle', 'active'), importance=args.get('importance', 'medium'),
                           valid_until=args.get('valid_until'), source=args.get('source', 'hermes'),
                           source_ref=args.get('source_ref'))
        revision = args.get('expected_scope_revision')
        normalized = dict(operation=operation, payload=payload, expected_scope_revision=revision,
                          expected_version=args.get('expected_version'),
                          owner_ref=self.owner, scope=self.scope)
        return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(',', ':'),
                                         ensure_ascii=True).encode('utf-8')).hexdigest()

    def replay_status(self, idempotency_key, payload_digest):
        self._call('replay_status', dict(idempotency_key=idempotency_key, payload_digest=payload_digest))
        recorded = self.store.requests.get((self.owner, self.scope, idempotency_key))
        if recorded is None:
            return {'state': 'unknown'}
        operation, key, original = recorded
        row = self.store.rows.get(key)
        matches = self._digest(operation, original) == payload_digest
        if row and row['lifecycle'] == 'withdrawn' and operation != 'withdraw_context':
            matches = False
        return {'state': 'recorded' if matches else 'conflict'}

    def _event(self, request_key, operation, key, args):
        self.store.events.append((len(self.store.events) + 1, self.owner, self.scope))
        if request_key:
            self.store.requests[(self.owner, self.scope, request_key)] = (operation, key, copy.deepcopy(args))

    def _receipt(self, applied, reason, row):
        return copy.deepcopy(dict(applied=applied, reason=reason, context=row))

    def upsert_context(self, subject_key, summary, domain=None, lifecycle='active',
                       importance='medium', valid_until=None, request_key=None,
                       expected_version=None, source='hermes', source_ref=None, expected_scope_revision=None):
        args = dict(subject_key=subject_key, summary=summary, domain=domain,
                    lifecycle=lifecycle, importance=importance, valid_until=valid_until,
                    request_key=request_key, expected_version=expected_version,
                    source=source, source_ref=source_ref, expected_scope_revision=expected_scope_revision)
        self._call('upsert_context', args)
        key = (self.owner, self.scope, subject_key.strip().lower())
        row = self.store.rows.get(key)
        request = (self.owner, self.scope, request_key)
        if row and row['lifecycle'] == 'withdrawn':
            return self._receipt(False, 'withdrawn', row)
        if request_key and request in self.store.requests:
            operation, original_key, original = self.store.requests[request]
            matches = (operation == 'upsert_context' and original_key == key and
                       self._digest(operation, original) == self._digest('upsert_context', args))
            return self._receipt(False, 'already_recorded' if matches else 'idempotency_conflict',
                                 self.store.rows[original_key])
        if row and expected_version is not None and expected_version != row['version']:
            return self._receipt(False, 'version_conflict', row)
        if row and (row['summary'], row['lifecycle'], row['importance'], row['valid_until']) == (
                summary, lifecycle, importance, valid_until):
            return self._receipt(False, 'unchanged', row)
        row = dict(context_id='synthetic:' + ':'.join(key), subject_key=key[2], summary=summary,
                   domain=domain, lifecycle=lifecycle, importance=importance, valid_until=valid_until,
                   version=(row['version'] if row else 0) + 1, owner_ref=self.owner, scope=self.scope,
                   source=source, source_ref=source_ref, created_at='2026-10-03T00:00:00+00:00',
                   updated_at='2026-10-03T00:00:00+00:00')
        self.store.rows[key] = row
        self._event(request_key, 'upsert_context', key, args)
        return self._receipt(True, None, row)

    def close_context(self, subject_key, request_key=None):
        return self._close('close_context', 'historical', subject_key, request_key)

    def withdraw_context(self, subject_key, *, expected_version, request_key=None, expected_scope_revision=None):
        return self._close('withdraw_context', 'withdrawn', subject_key, request_key, expected_version, expected_scope_revision)

    def _close(self, operation, lifecycle, subject_key, request_key, expected_version=None, expected_scope_revision=None):
        args = dict(subject_key=subject_key, request_key=request_key)
        if operation == 'withdraw_context':
            args['expected_version'] = expected_version
            args['expected_scope_revision'] = expected_scope_revision
        self._call(operation, args)
        key = (self.owner, self.scope, subject_key.strip().lower())
        row = self.store.rows.get(key)
        request = (self.owner, self.scope, request_key)
        if request_key and request in self.store.requests:
            original_operation, original_key, original = self.store.requests[request]
            matches = (original_operation == operation and original_key == key and
                       self._digest(operation, original) == self._digest(operation, args))
            return self._receipt(False, 'already_recorded' if matches else 'idempotency_conflict',
                                 self.store.rows[original_key])
        if row is None:
            return self._receipt(False, 'not_found', None)
        if expected_version is not None and expected_version != row['version']:
            return self._receipt(False, 'version_conflict', row)
        if row['lifecycle'] == lifecycle:
            return self._receipt(False, 'already_closed', row)
        row.update(lifecycle=lifecycle, version=row['version'] + 1)
        if lifecycle == 'withdrawn':
            row.update(summary='[withdrawn]', domain=None, source_ref=None, valid_until=None)
        self._event(request_key, operation, key, args)
        return self._receipt(True, None, row)


class MemoryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.a = Path(self.tmp.name, 'a')
        self.b = Path(self.tmp.name, 'b')
        self.a.mkdir()
        self.b.mkdir()
        self.env = patch.dict(os.environ, {'HOME': str(self.a), 'HERMES_HOME': str(self.a),
                                          'HERMES_ENABLE_PROJECT_PLUGINS': '0'})
        self.env.start()
        self.addCleanup(self.env.stop)
        if str(HERMES_SOURCE) not in sys.path:
            sys.path.insert(0, str(HERMES_SOURCE))
        if str(PLUGIN.parent) not in sys.path:
            sys.path.insert(0, str(PLUGIN.parent))
        self.core = FakeCore()
        self.bind(self.a)
        self.bind(self.b, profile='school', write=['shared:preferences', 'work:school'])

    def bind(self, home, owner='owner-1', profile='default', read=None, write=None):
        value = dict(owner_ref=owner, owner_user_id='user-' + owner, profile=profile,
                     home=str(home.resolve()), read_scopes=read or ['shared:preferences', 'work:' + profile],
                     write_scopes=write or ['shared:preferences', 'work:' + profile])
        (home / 'mimi_memory.json').write_text(json.dumps(value))
        return value

    def provider_class(self):
        self.assertIsNotNone(importlib.util.find_spec('mimi_memory.provider'),
                             'R2 MimiMemoryProvider has not been implemented')
        return importlib.import_module('mimi_memory.provider').MimiMemoryProvider

    def provider(self, home=None, session='s1', **kwargs):
        home = home or self.a
        with patch.dict(os.environ, {'HERMES_HOME': str(home)}):
            provider = self.provider_class()(self.core.factory)
            self.assertTrue(provider.is_available(), provider.unavailable_reason())
            provider.initialize(session, hermes_home=str(home), **kwargs)
        return provider

    def tool(self, provider, tool='remember', **args):
        raw = provider.handle_tool_call('mimi_memory_' + tool, args)
        self.assertIsInstance(raw, str)
        return json.loads(raw)

    def remember(self, provider, summary='Prefer concise answers', scope='shared:preferences', **args):
        return self.tool(provider, scope=scope, subject_key='style', summary=summary, **args)


class RealCore(FakeCore):
    """Test-only port boundary over a temporary genuine Core Store, no transport."""
    def __init__(self, root):
        from assisthub_core.store import Store
        super().__init__()
        self.store = Store(root / 'core.db', root / 'blobs')

    def factory(self, binding, scope):
        return RealBoundPort(self, binding['owner_ref'], scope)


class RealBoundPort(FakeBoundPort):
    def replay_status(self, idempotency_key, payload_digest):
        from assisthub_core import context
        from assisthub_core.store import open_reader
        if not hasattr(context, 'replay_status'):
            # Baseline Core predates R3A; never fake a recorded result.
            return super().replay_status(idempotency_key, payload_digest)
        self._call('replay_status', dict(idempotency_key=idempotency_key, payload_digest=payload_digest))
        reader = open_reader(self.store.store.db_path)
        try:
            return context.replay_status(reader, idempotency_key, payload_digest,
                                         owner_ref=self.owner, scope=self.scope)
        finally:
            reader.close()

    def get_context(self, include_historical=False):
        from assisthub_core.context import get_context
        from assisthub_core.store import open_reader
        self._call('get_context', dict(include_historical=include_historical))
        reader = open_reader(self.store.store.db_path)
        try:
            return get_context(reader, include_historical, owner_ref=self.owner, scope=self.scope)
        finally:
            reader.close()

    def get_memory_snapshot(self):
        from assisthub_core.context import get_memory_snapshot
        from assisthub_core.store import open_reader
        self._call('get_memory_snapshot', {})
        reader = open_reader(self.store.store.db_path)
        try:
            return get_memory_snapshot(reader, owner_ref=self.owner, scope=self.scope)
        finally:
            reader.close()

    def _command(self, name, args):
        self._call(name, args)
        return self.store.store.command(name, args, owner_ref=self.owner, scope=self.scope)

    def upsert_context(self, **args):
        return self._command('upsert_context', args)

    def withdraw_context(self, **args):
        return self._command('withdraw_context', args)


class RealMemoryCase(MemoryCase):
    def setUp(self):
        super().setUp()
        self.core = RealCore(Path(self.tmp.name))
        self.addCleanup(self.core.store.close)
