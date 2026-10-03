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

HERMES_SOURCE = Path.home() / '.hermes/hermes-agent'
PLUGIN = Path(__file__).resolve().parents[1]


class FakeCore:
    def __init__(self):
        self.rows = {}
        self.requests = {}
        self.calls = []

    def factory(self, binding, scope):
        return FakeBoundPort(self, binding['owner_ref'], scope)

    def writes(self):
        return [c for c in self.calls if c['operation'] != 'get_context']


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
                              (include_historical or r['lifecycle'] not in ('historical', 'withdrawn'))])

    def _receipt(self, applied, reason, row):
        return copy.deepcopy(dict(applied=applied, reason=reason, context=row))

    def upsert_context(self, subject_key, summary, domain=None, lifecycle='active',
                       importance='medium', valid_until=None, request_key=None,
                       expected_version=None, source='hermes', source_ref=None):
        args = dict(subject_key=subject_key, summary=summary, domain=domain,
                    lifecycle=lifecycle, importance=importance, valid_until=valid_until,
                    request_key=request_key, expected_version=expected_version,
                    source=source, source_ref=source_ref)
        self._call('upsert_context', args)
        key = (self.owner, self.scope, subject_key.strip().lower())
        row = self.store.rows.get(key)
        request = (self.owner, self.scope, request_key)
        if row and row['lifecycle'] == 'withdrawn':
            return self._receipt(False, 'withdrawn', row)
        if request_key and request in self.store.requests:
            return self._receipt(False, 'already_recorded', self.store.rows[self.store.requests[request]])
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
        if request_key:
            self.store.requests[request] = key
        return self._receipt(True, None, row)

    def close_context(self, subject_key, request_key=None):
        return self._close('close_context', 'historical', subject_key, request_key)

    def withdraw_context(self, subject_key, request_key=None):
        return self._close('withdraw_context', 'withdrawn', subject_key, request_key)

    def _close(self, operation, lifecycle, subject_key, request_key):
        self._call(operation, dict(subject_key=subject_key, request_key=request_key))
        key = (self.owner, self.scope, subject_key.strip().lower())
        row = self.store.rows.get(key)
        request = (self.owner, self.scope, request_key)
        if request_key and request in self.store.requests:
            return self._receipt(False, 'already_recorded', self.store.rows[self.store.requests[request]])
        if row is None:
            return self._receipt(False, 'not_found', None)
        if row['lifecycle'] == lifecycle:
            return self._receipt(False, 'already_closed', row)
        row.update(lifecycle=lifecycle, version=row['version'] + 1)
        if request_key:
            self.store.requests[request] = key
        return self._receipt(True, None, row)


class MemoryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.a = Path(self.tmp.name, 'a')
        self.b = Path(self.tmp.name, 'b')
        self.a.mkdir()
        self.b.mkdir()
        self.env = patch.dict(os.environ, {'HERMES_HOME': str(self.a),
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
