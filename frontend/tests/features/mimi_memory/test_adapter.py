"""Actual U05 route handlers and adapter over an isolated real Core authority."""
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT.parent), str(ROOT.parent / 'core')]
from assisthub_core.store import Store
from assisthub_core.memory_service import MemoryService, bind_host_memory

spec = importlib.util.spec_from_file_location('u05_feature', ROOT/'server/features/mimi_memory/feature.py')
feature = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feature)

AUTH = dict(authenticated=True, principal='user', profile='default', allowed_sessions=[], allowed_seats=[])
GRANT = dict(principal='user', profile='default', owner_ref='owner', scope='shared:preferences',
             selector='trusted', read=True, write=True)


class Client:
    def __init__(self, service): self.service = service
    def memory(self, operation, args, *, selector): return self.service.call(operation, args, selector)


class Host:
    def __init__(self, backend): self.services, self.routes = {'mimi_memory':backend}, {}
    def route(self, method, path):
        def register(handler):
            self.routes[method, path] = handler
            return handler
        return register


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp', prefix='u05-adapter-')
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        self.store = Store(root/'db', root/'blobs')
        self.addCleanup(self.store.close)
        guard = bind_host_memory(self.store, provision=True)
        self.service = MemoryService(self.store, {'trusted':{k: GRANT[k] for k in ('owner_ref','scope','read','write')}},
            lambda: datetime.now(timezone.utc), recovery_guard=guard)
        self.client = Client(self.service)
        self.backend = feature.MemoryBackend(self.client, [GRANT])
        self.host = Host(self.backend)
        feature.register(self.host)

    def call(self, action, body=None, auth=AUTH, scope=GRANT['scope']):
        method = 'GET' if action in ('scopes','snapshot') else 'POST'
        return self.host.routes[method, '/api/features/mimi_memory/'+action](
            SimpleNamespace(auth=auth, json=body, query={'scope':[scope]}, fixture=False))

    def remember(self, **values):
        body = dict(scope=GRANT['scope'], subject_key='style', summary='Unique memory sentinel',
            request_key='write-1', expected_version=0, expected_scope_revision='0')
        body.update(values)
        return self.call('remember', body)

    def test_save_refresh_delete_and_stale_write(self):
        self.assertEqual(self.call('scopes'), {'scopes':[dict(scope=GRANT['scope'],read=True,write=True)]})
        created = self.remember()
        self.assertTrue(created['receipt']['applied'])
        self.assertEqual(created['readback'], 'current')
        fact = created['snapshot']['facts'][0]
        self.assertEqual(fact['version'], 1)
        self.assertTrue(fact['context_id'])
        self.assertEqual(self.call('snapshot')['facts'], [fact])
        self.assertEqual(self.store.conn.execute('SELECT summary FROM context_items').fetchone()[0], 'Unique memory sentinel')
        deleted = self.call('forget', dict(scope=GRANT['scope'],subject_key=fact['subject_key'],request_key='delete',
            expected_version=1,expected_scope_revision=created['snapshot']['scope_revision']))
        self.assertTrue(deleted['receipt']['applied'])
        self.assertEqual(deleted['snapshot']['facts'], [])
        self.assertEqual(deleted['snapshot']['scope_revision'], '2')
        self.assertNotIn('Unique memory sentinel', str(deleted))
        stale = self.remember(request_key='stale', expected_version=1, expected_scope_revision='2')
        self.assertEqual(stale['receipt']['reason'], 'withdrawn')
        self.assertEqual(stale['snapshot']['facts'], [])

    def test_duplicate_and_conflict_preserve_authority(self):
        self.remember()
        duplicate = self.remember()
        self.assertFalse(duplicate['receipt']['applied'])
        self.assertEqual(duplicate['receipt']['reason'], 'already_recorded')
        self.assertEqual(duplicate['snapshot']['scope_revision'], '1')
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0], 1)
        updated = self.remember(summary='New fact', expected_version=1, expected_scope_revision='1', request_key='write-2')
        self.assertTrue(updated['receipt']['applied'])
        stale = self.call('forget',dict(scope=GRANT['scope'],subject_key='style',request_key='delete',
            expected_version=1,expected_scope_revision='1'))
        self.assertEqual(stale['receipt']['reason'], 'version_conflict')
        self.assertEqual(stale['snapshot']['facts'][0]['summary'], 'New fact')
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0], 2)

    def test_permissions_and_browser_bindings_cannot_authorize(self):
        for identity in ({}, {**AUTH,'principal':'foreign'}, {**AUTH,'profile':'foreign'}):
            response = self.call('snapshot', auth=identity)
            self.assertIn(response[0], (401,403))
        self.assertEqual(self.call('snapshot', scope='shared:foreign')[0], 403)
        self.assertEqual(self.remember(owner_ref='foreign')[0], 400)
        self.backend.grants[0]['write'] = False
        self.assertEqual(self.remember()[0], 403)
        self.assertEqual(self.call('snapshot')['facts'], [])
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0], 0)

    def test_durable_receipt_survives_readback_failure(self):
        original = self.client.memory
        def failing_read(operation, args, *, selector):
            if operation == 'get_memory_snapshot': raise RuntimeError('offline')
            return original(operation, args, selector=selector)
        with patch.object(self.client, 'memory', side_effect=failing_read):
            result = self.remember()
        self.assertTrue(result['receipt']['applied'])
        self.assertEqual(result['readback'], 'unavailable')
        self.assertIsNone(result['snapshot'])
        self.assertEqual(self.call('snapshot')['facts'][0]['summary'], 'Unique memory sentinel')

    def test_lost_write_response_is_unknown_and_readable_without_duplicate(self):
        original = self.client.memory
        def lost(operation, args, *, selector):
            result = original(operation, args, selector=selector)
            if operation == 'upsert_context': raise TimeoutError('response lost')
            return result
        with patch.object(self.client, 'memory', side_effect=lost):
            result = self.remember()
        self.assertIsNone(result['receipt']['applied'])
        self.assertEqual(result['receipt']['reason'], 'outcome_unknown')
        self.assertEqual(len(result['snapshot']['facts']), 1)
        retry = self.remember()
        self.assertEqual(retry['receipt']['reason'], 'already_recorded')
        self.assertEqual(retry['readback'], 'current')
        self.assertEqual(len(self.call('snapshot')['facts']), 1)
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0], 1)

    def test_missing_authority_is_not_fixture_success(self):
        self.host.services.clear()
        self.assertEqual(self.call('snapshot')[0], 503)

    def test_sensitive_values_never_reach_core_memory_or_receipts(self):
        pan = '4242  4242  4242  4242'
        cvv = '937'
        key = 'sk-test-syntheticcanary1234567890'
        short_key = 'abc123'
        result = self.remember(summary=f'Prefer mint. {pan}; CVV: {cvv}; {key}; SERVICE_API_KEY="{short_key}"')
        self.assertTrue(result['receipt']['applied'])
        self.assertEqual(result['snapshot']['facts'][0]['summary'],
                         'Prefer mint. [REDACTED]; [REDACTED]; [REDACTED]; [REDACTED]')
        for table in ('context_items', 'context_events'):
            self.assertEqual(self.store.conn.execute(f'SELECT summary FROM {table}').fetchone()[0],
                             result['snapshot']['facts'][0]['summary'])
        for canary in (pan, cvv, key, short_key):
            self.assertNotIn(canary, result['receipt']['context']['summary'])

    def test_secret_identifiers_are_rejected_before_any_write(self):
        for field, value in [('subject_key', 'CVV:937'), ('request_key', '4242424242424242')]:
            status, error = self.remember(**{field: value})
            self.assertEqual((status, error['error']['code']), (400, 'SENSITIVE_IDENTIFIER'))
            self.assertNotIn(value, str(error))
        self.assertEqual(self.call('snapshot')['facts'], [])
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0], 0)

    def test_memory_import_redacts_before_truncation_and_deduplicates_sanitized_text(self):
        canary = 'sk-test-syntheticcanary1234567890'
        text = 'x' * 462 + ' ' + canary + ' end'
        entries = [{'summary': text}, {'summary': text}]
        result = self.backend.import_four_layer_memories(AUTH, entries, migration_id='test-import')
        self.assertEqual(len(result['imported']), 1)
        self.assertEqual(len(result['deduplicated']), 1)
        saved = result['imported'][0]['summary']
        self.assertIn('[REDACTED]', saved)
        self.assertEqual(self.call('snapshot')['facts'][0]['summary'], saved)
        self.assertFalse('sk-test-' in '\n'.join(self.store.conn.iterdump()))
        self.assertNotIn('sk-test-', str(result))

    def test_memory_import_stops_on_unconfirmed_write(self):
        original = self.client.memory

        def lose_ack(operation, args, *, selector):
            result = original(operation, args, selector=selector)
            if operation == 'upsert_context':
                raise TimeoutError('test lost acknowledgement after Core committed')
            return result

        with patch.object(self.client, 'memory', side_effect=lose_ack):
            result = self.backend.import_four_layer_memories(AUTH, ['first', 'second'], migration_id='test-import')
        self.assertEqual(result['imported'], [])
        self.assertEqual(result['skipped'], [{'index': 0, 'reason': 'outcome_unknown'}])
        self.assertEqual([item['summary'] for item in self.call('snapshot')['facts']], ['[L3:Knowledge] first'])


if __name__ == '__main__': unittest.main()
