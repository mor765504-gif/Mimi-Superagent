"""Finite host-only memory IPC over genuine temporary AF_UNIX sockets."""
from datetime import datetime, timezone
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from assisthub_core import contracts
from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.server import CoreServer


GRANTS = {
    'opaque-a': {'owner_ref': 'owner-a', 'scope': 'shared:preferences', 'read': True, 'write': True},
    'opaque-work': {'owner_ref': 'owner-a', 'scope': 'work:default', 'read': True, 'write': True},
    'opaque-b': {'owner_ref': 'owner-b', 'scope': 'shared:preferences', 'read': True, 'write': True},
    'opaque-read': {'owner_ref': 'owner-a', 'scope': 'shared:preferences', 'read': True, 'write': False},
    'opaque-write': {'owner_ref': 'owner-a', 'scope': 'shared:preferences', 'read': False, 'write': True},
}


class MemoryTransportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = CoreServer(self.root / 'db', self.root / 'blobs', self.root / 'public.sock',
                                 host_socket_path=self.root / 'host.sock', service_scopes={},
                                 memory_bindings=GRANTS)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.host = CoreClient(self.root / 'host.sock')
        self.public = CoreClient(self.root / 'public.sock')

    def call(self, operation, args=None, selector='opaque-a', client=None):
        return (client or self.host).memory(operation, args, selector=selector)

    def put(self, summary='private fact', **args):
        return self.call('upsert_context', dict(subject_key='style', summary=summary, **args))

    def denied(self, operation, args=None, selector='opaque-a', code='BAD_REQUEST', client=None):
        with self.assertRaises(CoreError) as caught:
            self.call(operation, args, selector, client)
        self.assertEqual(caught.exception.code, code)

    def test_real_socket_snapshot_clock_and_single_writer(self):
        self.assertEqual(stat.S_IMODE((self.root / 'host.sock').stat().st_mode), 0o600)
        before = datetime.now(timezone.utc)
        original = self.server.store.command
        with patch.object(self.server.store, 'command', wraps=original) as command:
            receipt = self.put(expected_version=0)
        command.assert_called_once()
        row = receipt['context']
        self.assertLessEqual(before, datetime.fromisoformat(row['updated_at']))
        self.assertLessEqual(datetime.fromisoformat(row['updated_at']), datetime.now(timezone.utc))
        snapshot = self.call('get_memory_snapshot')
        self.assertEqual((snapshot['owner_ref'], snapshot['scope']), ('owner-a', 'shared:preferences'))
        self.assertEqual(snapshot['facts'], [row])
        self.assertNotEqual(snapshot['scope_revision'], '0')
        self.assertFalse(self.server.store.conn.in_transaction)

    def test_unknown_fields_operations_selectors_fail_before_data_io(self):
        bad = [('arbitrary_sql', {}, 'opaque-a'), ('get_memory_snapshot', {}, 'missing'),
               ('get_memory_snapshot', {'owner_ref': 'owner-b'}, 'opaque-a'),
               ('get_memory_snapshot', {'scope': 'work:default'}, 'opaque-a'),
               ('get_memory_snapshot', {'now': '2030-01-01'}, 'opaque-a'),
               ('get_context', {'include_historical': 'yes'}, 'opaque-a'),
               ('upsert_context', {'subject_key': 's', 'summary': 's', 'typo': 1}, 'opaque-a'),
               ('withdraw_context', {'subject_key': 's', 'expected_version': True}, 'opaque-a'),
               ('upsert_context', {'subject_key': 's', 'summary': 's', 'expected_version': '1'}, 'opaque-a')]
        with patch.object(self.server.store, 'command', side_effect=AssertionError('write I/O')), \
             patch('assisthub_core.memory_service.open_reader', side_effect=AssertionError('read I/O')):
            for op, args, selector in bad:
                with self.subTest(op=op, args=args, selector=selector):
                    self.denied(op, args, selector, 'SERVICE_UNAVAILABLE' if selector == 'missing' else 'BAD_REQUEST')
            for extra in ({'owner_ref': 'owner-b'}, {'scope': 'work:default'}, {'extra': 1}):
                with self.assertRaises(CoreError) as caught:
                    self.host.call('memory', dict(selector='opaque-a', operation='get_memory_snapshot', args={}, **extra))
                self.assertEqual(caught.exception.code, 'BAD_REQUEST')

    def test_public_socket_rejects_every_memory_operation(self):
        for op in ('get_context', 'get_memory_snapshot', 'upsert_context', 'close_context', 'withdraw_context', 'unknown'):
            with self.subTest(op=op):
                self.denied(op, {}, code='SERVICE_REJECTED', client=self.public)
        self.assertNotIn('memory', contracts.NAMED_TOOLS)
        self.assertNotIn('get_memory_snapshot', contracts.NAMED_TOOLS)

    def test_explicit_read_and_write_grants(self):
        self.put()
        self.assertEqual(len(self.call('get_context', selector='opaque-read')), 1)
        for op in ('upsert_context', 'close_context', 'withdraw_context'):
            self.denied(op, {}, 'opaque-read', 'SERVICE_REJECTED')
        for op in ('get_context', 'get_memory_snapshot'):
            self.denied(op, {}, 'opaque-write', 'SERVICE_REJECTED')

    def test_cross_owner_same_subject_scope_isolation_and_public_privacy(self):
        for selector, summary in (('opaque-a', 'owner-a private'), ('opaque-work', 'work private'), ('opaque-b', 'owner-b private')):
            receipt = self.call('upsert_context', dict(subject_key='style', summary=summary, request_key='same', expected_version=0), selector)
            self.assertTrue(receipt['applied'])
            self.assertEqual(self.call('get_memory_snapshot', selector=selector)['facts'][0]['summary'], summary)
        self.assertEqual(self.public.tool('get_context')['data']['items'], [])
        refused = self.public.tool('get_context', {'owner_ref': 'owner-a', 'scope': 'shared:preferences'})
        self.assertEqual(refused['status'], 'unavailable')
        self.assertEqual(refused['error'], 'host_bound_context')
        self.assertNotIn('owner-a private', str(refused))

    def test_stale_withdraw_cas_and_metadata_only_tombstone(self):
        self.put('secret original', expected_version=0)
        self.put('secret corrected', expected_version=1)
        receipt = self.call('withdraw_context', dict(subject_key='style', expected_version=1))
        self.assertEqual(receipt['reason'], 'version_conflict')
        self.assertEqual(self.call('get_memory_snapshot')['facts'][0]['summary'], 'secret corrected')
        receipt = self.call('withdraw_context', dict(subject_key='style', expected_version=2, request_key='forget'))
        self.assertTrue(receipt['applied'])
        snapshot = self.call('get_memory_snapshot')
        self.assertEqual(snapshot['facts'], [])
        self.assertEqual(set(snapshot['tombstones'][0]), {'subject_key', 'version', 'updated_at'})
        self.assertEqual(self.call('get_context', {'include_historical': True}), [])
        self.assertNotIn('secret', str(snapshot))
        self.assertEqual(self.put('resurrection', expected_version=3)['reason'], 'withdrawn')
        self.assertEqual(self.call('withdraw_context', dict(subject_key='style', expected_version=2, request_key='forget'))['reason'], 'already_recorded')

    def test_close_expiry_and_nondefault_source_replay(self):
        self.put(expected_version=0, request_key='r', source='hermes:mimi_memory')
        self.assertEqual(self.put(expected_version=0, request_key='r', source='hermes:mimi_memory')['reason'], 'idempotency_conflict')
        self.assertEqual(self.call('close_context', dict(subject_key='style', expected_version=2))['reason'], 'version_conflict')
        self.assertTrue(self.call('close_context', dict(subject_key='style', expected_version=1))['applied'])
        self.assertEqual(self.call('get_memory_snapshot')['facts'], [])
        self.assertEqual(len(self.call('get_context', {'include_historical': True})), 1)
        self.call('upsert_context', dict(subject_key='expired', summary='expired private', valid_until='2000-01-01T00:00:00Z'))
        self.assertEqual(self.call('get_memory_snapshot')['facts'], [])

    def test_nonzero_creation_cas_cannot_create_missing_subject(self):
        receipt = self.put(expected_version=7)
        self.assertEqual(receipt['reason'], 'version_conflict')
        self.assertEqual(self.call('get_memory_snapshot')['scope_revision'], '0')


class MemoryConfigurationTests(unittest.TestCase):
    def test_malformed_server_grants_fail_before_store_is_opened(self):
        bad = [[], {'s': {}}, {'s': dict(GRANTS['opaque-a'], read='yes')},
               {'s': dict(GRANTS['opaque-a'], write=1)}, {'s': dict(GRANTS['opaque-a'], owner_ref='')},
               {'s': dict(GRANTS['opaque-a'], scope=' ')}, {'s': dict(GRANTS['opaque-a'], extra=True)},
               {' ': GRANTS['opaque-a']}, {'s': dict(GRANTS['opaque-a'], read=False, write=False)}]
        with patch('assisthub_core.server.store.Store', side_effect=AssertionError('data I/O')) as store:
            for grants in bad:
                with self.subTest(grants=grants), self.assertRaises(ValueError):
                    CoreServer('/unused/db', '/unused/blobs', '/unused/socket', memory_bindings=grants)
        store.assert_not_called()

    def test_unconfigured_memory_is_rejected_over_actual_transport(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as temp:
            root = Path(temp)
            with CoreServer(root/'db', root/'blobs', root/'public', host_socket_path=root/'host', service_scopes={}):
                with self.assertRaises(CoreError) as caught:
                    CoreClient(root/'host').call('memory', {'selector': 'missing', 'operation': 'get_memory_snapshot', 'args': {}})
                self.assertEqual(caught.exception.code, 'SERVICE_UNAVAILABLE')
