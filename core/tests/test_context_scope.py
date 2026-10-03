"""Synthetic context scopes and v17 migration; no production state."""
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from assisthub_core import context
from assisthub_core.store import Store, MIGRATIONS, open_reader
from assisthub_core.tools.registry import ToolContext, call_tool

NOW = datetime(2026, 10, 3, tzinfo=timezone.utc)


class ContextScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root/'db', self.root/'blobs')
        self.addCleanup(self.store.close)

    def write(self, owner='alice', scope='shared', **args):
        return self.store.command('upsert_context', dict(subject_key='subject', summary='fixture', **args),
                                  NOW, owner_ref=owner, scope=scope)

    def read(self, owner='alice', scope='shared', **kw):
        return context.get_context(self.store.conn, owner_ref=owner, scope=scope, **kw)

    def test_two_owners_same_subject_are_isolated(self):
        self.write()
        self.assertEqual(self.read('bob'), [])
        self.write('bob')
        self.assertNotEqual(self.read()[0]['context_id'], self.read('bob')[0]['context_id'])

    def test_working_scope_does_not_leak(self):
        self.write(scope='working:task1')
        self.assertEqual(self.read(), [])
        self.assertEqual(len(self.read(scope='working:task1')), 1)
        self.assertEqual(self.read(scope='working:task2'), [])

    def test_replay_keys_are_scoped_without_leaking(self):
        a = self.write(request_key='same')
        b = self.write('bob', request_key='same')
        c = self.write(scope='working:t', request_key='same')
        self.assertTrue(all(r['applied'] for r in (a, b, c)))
        self.assertEqual(self.write(request_key='same')['reason'], 'already_recorded')

    def test_close_fences_stale_version_and_revision_increases(self):
        a = self.write()['context']
        b = self.store.command('close_context', {'subject_key':'subject'}, NOW,
                               owner_ref='alice', scope='shared')['context']
        self.assertEqual(b['version'], a['version'] + 1)
        stale = self.write(expected_version=a['version'])
        self.assertEqual(stale['reason'], 'version_conflict')
        self.assertEqual(self.read(), [])
        updated = self.write(expected_version=b['version'])['context']
        self.assertEqual(updated['version'], b['version'] + 1)

    def test_close_checks_expected_version(self):
        self.write()
        r = self.store.command('close_context', {'subject_key':'subject', 'expected_version':0}, NOW,
                               owner_ref='alice', scope='shared')
        self.assertEqual(r['reason'], 'version_conflict')
        self.assertEqual(len(self.read()), 1)

    def test_legacy_calls_remain_compatible(self):
        a = self.store.command('upsert_context', {'subject_key':'old', 'summary':'legacy'}, NOW)
        item = context.get_context(self.store.conn)[0]
        self.assertEqual((item['owner_ref'], item['scope']), ('legacy', 'shared'))
        self.assertEqual(a['context']['version'], 1)
        self.assertEqual(self.read(), [])

    def test_registry_rejects_model_bindings_on_reads_and_writes(self):
        ctx = ToolContext(lambda:open_reader(self.store.db_path), {}, lambda:NOW,
                          self.store.command, owner_ref='alice', scope='shared')
        for name in ('get_context', 'upsert_context', 'close_context'):
            for binding in ('owner_ref', 'scope'):
                with self.subTest(name=name, binding=binding):
                    args = {'subject_key':'subject', 'summary':'fixture', binding:'bob'}
                    r = call_tool(name, args, ctx)
                    self.assertEqual(r['status'], 'unavailable')
                    self.assertIn('host_bound_context', r['error'])
        self.assertEqual(self.read(), [])

    def test_registry_uses_trusted_context(self):
        ctx = ToolContext(lambda:open_reader(self.store.db_path), {}, lambda:NOW,
                          self.store.command, owner_ref='alice', scope='working:t')
        r = call_tool('upsert_context', {'subject_key':'s', 'summary':'fixture'}, ctx)
        self.assertTrue(r['data']['applied'])
        self.assertEqual(len(call_tool('get_context', {}, ctx)['data']['items']), 1)
        self.assertEqual(self.read(), [])

    def test_legacy_registry_writer_callback_keeps_three_argument_contract(self):
        def legacy_command(name, args, now):
            return self.store.command(name, args, now)
        ctx = ToolContext(lambda:open_reader(self.store.db_path), {}, lambda:NOW, legacy_command)
        response = call_tool('upsert_context', {'subject_key':'old', 'summary':'fixture'}, ctx)
        self.assertTrue(response['data']['applied'])
        self.assertEqual(context.get_context(self.store.conn)[0]['scope'], 'shared')

    def test_empty_database_reaches_v18(self):
        self.assertEqual(self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '18')
        self.assertEqual(self.store.conn.execute('PRAGMA foreign_key_check').fetchall(), [])


class ContextMigrationTests(unittest.TestCase):
    def test_v16_upgrade_preserves_rows_events_and_reader_does_not_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); db = root/'db'
            with sqlite3.connect(db) as conn:
                for version, path in MIGRATIONS:
                    if version <= 16:
                        conn.executescript(path.read_text())
                conn.execute("INSERT INTO schema_meta VALUES('schema_version','16')")
                conn.execute("INSERT INTO context_items VALUES('c','subject',NULL,'old','active','medium',NULL,'fixture',NULL,4,'now','now')")
                conn.execute("INSERT INTO context_events VALUES(7,'c','update','old','active','old-key',4,'now')")
            reader = open_reader(db)
            try:
                self.assertEqual(reader.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '16')
                self.assertNotIn('owner_ref', [r[1] for r in reader.execute('PRAGMA table_info(context_items)')])
            finally:
                reader.close()
            with Store(db, root/'blobs') as store:
                self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '18')
                item = context.get_context(store.conn)[0]
                self.assertEqual((item['context_id'], item['version'], item['owner_ref'], item['scope']),
                                 ('c', 4, 'legacy', 'shared'))
                self.assertEqual(store.command('upsert_context', {'subject_key':'subject','summary':'old', 'request_key':'old-key'}, NOW)['reason'], 'already_recorded')
                self.assertEqual(store.conn.execute('SELECT id FROM context_events').fetchone()[0], 7)
                self.assertEqual(store.conn.execute('PRAGMA foreign_key_check').fetchall(), [])
                self.assertEqual(store.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_failed_v17_migration_rolls_back_schema_rows_and_history(self):
        from assisthub_core.store import _apply_migrations, _split_sql_statements
        with sqlite3.connect(':memory:') as conn:
            conn.isolation_level = None
            for version, path in MIGRATIONS:
                if version <= 16:
                    conn.executescript(path.read_text())
            conn.execute("INSERT INTO schema_meta VALUES('schema_version','16')")
            conn.execute("INSERT INTO context_items VALUES('c','subject',NULL,'old','active','medium',NULL,'fixture',NULL,4,'now','now')")
            conn.execute("INSERT INTO context_events VALUES(7,'c','update','old','active','old-key',4,'now')")
            definitions = conn.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall()
            rows = conn.execute('SELECT * FROM context_items').fetchall()
            events = conn.execute('SELECT * FROM context_events').fetchall()
            def failing_sql(text):
                return _split_sql_statements(text) + ['INSERT INTO missing_fixture_table VALUES (1)']
            with patch('assisthub_core.store._split_sql_statements', side_effect=failing_sql):
                with self.assertRaises(sqlite3.OperationalError):
                    _apply_migrations(conn, [(v,p) for v,p in MIGRATIONS if v == 17])
            self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '16')
            self.assertEqual(conn.execute('SELECT * FROM context_items').fetchall(), rows)
            self.assertEqual(conn.execute('SELECT * FROM context_events').fetchall(), events)
            self.assertEqual(conn.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall(), definitions)
            self.assertFalse(conn.in_transaction)


class ContextWithdrawalTests(unittest.TestCase):
    setUp = ContextScopeTests.setUp
    write = ContextScopeTests.write
    read = ContextScopeTests.read

    def test_closed_context_requires_explicit_current_revision_to_reactivate(self):
        self.write()
        self.store.command('close_context', {'subject_key':'subject'}, NOW, owner_ref='alice')
        self.assertEqual(self.write()['reason'], 'closed')
        self.assertEqual(self.read(), [])

    def test_withdrawal_is_terminal_even_for_replayed_or_current_upserts(self):
        item = self.write(request_key='create')['context']
        r = self.store.command('withdraw_context', {'subject_key':'subject','request_key':'forget'}, NOW,
                               owner_ref='alice')
        self.assertTrue(r['applied'])
        self.assertEqual(r['context']['lifecycle'], 'withdrawn')
        for args in ({}, {'request_key':'create'}, {'expected_version':item['version'] + 1}):
            self.assertEqual(self.write(**args)['reason'], 'withdrawn')
        self.assertEqual(self.read(include_historical=True), [])
        self.assertEqual(self.store.command('close_context', {'subject_key':'subject'}, NOW,
                                           owner_ref='alice')['reason'], 'withdrawn')

    def test_withdraw_replay_is_scoped_and_does_not_reveal_content(self):
        self.write(); self.write('bob')
        args = {'subject_key':'subject','request_key':'same'}
        a = self.store.command('withdraw_context', args, NOW, owner_ref='alice')
        b = self.store.command('withdraw_context', args, NOW, owner_ref='bob')
        self.assertTrue(a['applied'] and b['applied'])
        again = self.store.command('withdraw_context', args, NOW, owner_ref='alice')
        self.assertEqual(again['reason'], 'already_recorded')
        self.assertNotIn('fixture', str(again))
        self.assertEqual(a['context']['version'], 2)

    def test_registry_withdraw_host_binding_and_permission(self):
        from assisthub_core.contracts import NAMED_TOOLS
        self.assertEqual(NAMED_TOOLS.get('withdraw_context'), 'P1')
        self.write()
        ctx = ToolContext(lambda:open_reader(self.store.db_path), {}, lambda:NOW,
                          self.store.command, owner_ref='alice')
        for field in ('owner_ref', 'scope'):
            response = call_tool('withdraw_context', {'subject_key':'subject',field:'bob'}, ctx)
            self.assertEqual(response['error'], 'host_bound_context')
        self.assertTrue(call_tool('withdraw_context', {'subject_key':'subject'}, ctx)['data']['applied'])
        self.assertEqual(call_tool('get_context', {'include_historical':True}, ctx)['data']['items'], [])
