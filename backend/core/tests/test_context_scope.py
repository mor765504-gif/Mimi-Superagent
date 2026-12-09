from core.tests.authority_fixture import trusted_tools
"""Synthetic context scopes and v17 migration; no production state."""
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from assisthub_core import context
from assisthub_core.tasks import TaskInputError
from assisthub_core.store import Store, MIGRATIONS, open_reader
from assisthub_core.tools.registry import ToolContext, call_tool

NOW = datetime(2026, 10, 3, tzinfo=timezone.utc)


class ContextScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root/'db', self.root/'blobs')
        self.addCleanup(lambda:self.store.close())

    def write(self, owner='alice', scope='shared', **args):
        return self.store.command('upsert_context', dict({'subject_key':'subject', 'summary':'fixture'}, **args),
                                  NOW, owner_ref=owner, scope=scope)

    def read(self, owner='alice', scope='shared', **kw):
        return context.get_context(self.store.conn, owner_ref=owner, scope=scope, **kw)

    def test_metadata_correction_replay_cas_and_scope(self):
        for owner, scope in (("alice", "shared"), ("bob", "shared"), ("alice", "working:t")):
            first = self.write(owner, scope, domain="old", source_ref="old")["context"]
            args = dict(domain="new", source_ref="new", request_key="correction", expected_version=1)
            corrected = self.write(owner, scope, **args)
            self.assertTrue(corrected["applied"])
            self.assertEqual(corrected["context"]["version"], 2)
            replay = self.write(owner, scope, **args)
            self.assertEqual(replay["reason"], "already_recorded")
            self.assertEqual(replay["context"], corrected["context"])
            conflict = self.write(owner, scope, **dict(args, domain="other"))
            self.assertEqual(conflict["reason"], "idempotency_conflict")
            stale = self.write(owner, scope, **dict(args, request_key="stale"))
            self.assertEqual(stale["reason"], "version_conflict")
            self.assertEqual(self.read(owner, scope), [corrected["context"]])
            self.assertEqual([tuple(row) for row in self.store.conn.execute(
                "SELECT command, version FROM context_events WHERE context_id=? ORDER BY id",
                (first["context_id"],))], [("create", 1), ("update", 2)])

    def test_metadata_correction_through_memory_service_preserves_scope_cas(self):
        from assisthub_core.memory_service import MemoryService, bind_host_memory
        service = MemoryService(self.store, {"rw": dict(owner_ref="alice", scope="work", read=True, write=True)},
                                lambda: NOW, recovery_guard=bind_host_memory(self.store, provision=True))
        args = dict(subject_key="subject", summary="same", domain="old", source_ref="old",
                    expected_version=0, expected_scope_revision="0", request_key="create")
        service.call("upsert_context", args, "rw")
        update = dict(args, domain="new", source_ref="new", expected_version=1,
                      expected_scope_revision="1", request_key="correct")
        corrected = service.call("upsert_context", update, "rw")
        self.assertTrue(corrected["applied"])
        snapshot = service.call("get_memory_snapshot", {}, "rw")
        self.assertEqual(snapshot["facts"], [corrected["context"]])
        self.assertEqual(snapshot["scope_revision"], "2")
        self.assertEqual(service.call("upsert_context", update, "rw")["reason"], "already_recorded")
        stale = service.call("upsert_context", dict(update, request_key="stale", expected_version=2), "rw")
        self.assertEqual(stale["reason"], "version_conflict")
        self.assertEqual(service.call("get_memory_snapshot", {}, "rw"), snapshot)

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

    def test_same_request_key_different_summary_is_conflict(self):
        first = self.write(request_key='rk', summary='submitted')
        self.assertTrue(first['applied'])
        events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
        replay = self.write(request_key='rk', summary='rejected')
        self.assertFalse(replay['applied'])
        self.assertEqual(replay['reason'], 'idempotency_conflict')
        self.assertEqual(replay['context'], first['context'])
        self.assertEqual(self.read(), [first['context']])
        self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_same_request_key_same_payload_is_still_replay(self):
        first = self.write(request_key='rk', summary='submitted')
        replay = self.write(request_key='rk', subject_key=' SUBJECT ', summary='  submitted\n',
                            lifecycle='active', importance='medium', source='hermes')
        self.assertFalse(replay['applied'])
        self.assertEqual(replay['reason'], 'already_recorded')
        self.assertEqual(replay['context'], first['context'])
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0], 1)

    def test_same_request_key_different_lifecycle_is_conflict(self):
        first = self.write(request_key='rk', lifecycle='temporary')
        replay = self.write(request_key='rk', lifecycle='stable')
        self.assertEqual((replay['applied'], replay['reason']), (False, 'idempotency_conflict'))
        self.assertEqual(self.read(), [first['context']])

    def test_same_request_key_different_subject_is_conflict(self):
        first = self.write(request_key='rk')
        replay = self.write(request_key='rk', subject_key='another')
        self.assertEqual((replay['applied'], replay['reason']), (False, 'idempotency_conflict'))
        self.assertEqual(self.read(), [first['context']])

    def test_conflicting_replay_keys_remain_owner_and_scope_local(self):
        records = []
        for owner, scope, summary in (('alice', 'shared', 'submitted'),
                                      ('bob', 'shared', 'rejected'),
                                      ('alice', 'working:t', 'pending')):
            first = self.write(owner, scope, request_key='rk', summary=summary)
            self.assertTrue(first['applied'])
            records.append(first['context']['context_id'])
            replay = self.write(owner, scope, request_key='rk', summary=summary)
            self.assertEqual(replay['reason'], 'already_recorded')
            conflict = self.write(owner, scope, request_key='rk', summary='contradiction')
            self.assertEqual(conflict['reason'], 'idempotency_conflict')
            self.assertEqual(self.read(owner, scope), [first['context']])
        self.assertEqual(len(set(records)), 3)

    def test_replay_compares_original_event_after_later_version(self):
        self.write(request_key='original', summary='submitted')
        latest = self.write(request_key='later', summary='rejected')['context']
        for summary, reason in (('submitted', 'already_recorded'), ('rejected', 'idempotency_conflict')):
            with self.subTest(summary=summary):
                replay = self.write(request_key='original', summary=summary)
                self.assertEqual((replay['applied'], replay['reason']), (False, reason))
                self.assertEqual(replay['context'], latest)
        self.assertEqual([tuple(row) for row in self.store.conn.execute(
            'SELECT summary, version FROM context_events ORDER BY id')],
            [('submitted', 1), ('rejected', 2)])

    def test_update_replay_preserves_expected_version_semantics(self):
        first = self.write(summary='pending')['context']
        updated = self.write(request_key='update', summary='submitted', expected_version=first['version'])
        self.assertTrue(updated['applied'])
        replay = self.write(request_key='update', summary='submitted', expected_version=first['version'])
        self.assertEqual(replay['reason'], 'already_recorded')
        self.assertEqual(replay['context'], updated['context'])
        conflict = self.write(request_key='update', summary='rejected', expected_version=first['version'])
        self.assertEqual(conflict['reason'], 'idempotency_conflict')
        stale = self.write(request_key='new', summary='rejected', expected_version=first['version'])
        self.assertEqual(stale['reason'], 'version_conflict')
        unchanged = self.write(summary='submitted')
        self.assertEqual(unchanged['reason'], 'unchanged')
        self.assertEqual(self.read(), [updated['context']])
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0], 2)

    def test_nondefault_payload_exact_replay_is_already_recorded(self):
        # Every field is committed from the request, independently of the current row.
        for field, value in (('domain', 'study'), ('importance', 'high'),
                             ('valid_until', '2026-10-10'), ('source', 'hermes:mimi_memory'),
                             ('source_ref', 'synthetic-ref')):
            with self.subTest(field=field):
                args = dict(subject_key=field, request_key=field, **{field:value})
                first = self.write(**args)
                self.assertTrue(first['applied'])
                events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
                replay = self.write(**args)
                self.assertEqual((replay['applied'], replay['reason']), (False, 'already_recorded'))
                self.assertEqual(replay['context'], first['context'])
                self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_replay_and_conflict_survive_store_restart(self):
        self.write(request_key='original', summary='submitted')
        latest = self.write(request_key='later', summary='rejected')['context']
        self.store.close()
        self.store = Store(self.root/'db', self.root/'blobs')
        reader = open_reader(self.store.db_path)
        try:
            self.assertEqual(context.get_context(reader, owner_ref='alice'), [latest])
        finally:
            reader.close()
        events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
        for summary, reason in (('submitted', 'already_recorded'), ('rejected', 'idempotency_conflict')):
            replay = self.write(request_key='original', summary=summary)
            self.assertEqual((replay['applied'], replay['reason']), (False, reason))
            self.assertEqual(replay['context'], latest)
        self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_close_key_cannot_replay_as_upsert_and_close_stays_historical(self):
        self.write()
        args = {'subject_key':'subject', 'request_key':'close'}
        closed = self.store.command('close_context', args, NOW, owner_ref='alice')['context']
        again = self.store.command('close_context', args, NOW, owner_ref='alice')
        self.assertEqual((again['applied'], again['reason']), (False, 'already_recorded'))
        self.assertEqual(again['context'], closed)
        collision = self.write(request_key='close', lifecycle='historical')
        self.assertEqual((collision['applied'], collision['reason']), (False, 'idempotency_conflict'))
        self.assertEqual(self.read(), [])
        self.assertEqual(self.read(include_historical=True), [closed])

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

    def test_close_key_cannot_acknowledge_another_subject(self):
        self.write()
        target = self.write(subject_key='another')['context']
        self.store.command('close_context', {'subject_key':'subject', 'request_key':'close'},
                           NOW, owner_ref='alice')
        rows = self.store.conn.execute('SELECT * FROM context_items').fetchall()
        events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
        replay = self.store.command('close_context', {'subject_key':'another', 'request_key':'close'},
                                    NOW, owner_ref='alice')
        self.assertEqual((replay['applied'], replay['reason']), (False, 'idempotency_conflict'))
        self.assertEqual(self.read(), [target])
        self.assertEqual(self.store.conn.execute('SELECT * FROM context_items').fetchall(), rows)
        self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_close_rejects_create_and_update_keys(self):
        for command in ('create', 'update'):
            with self.subTest(command=command):
                self.write(subject_key=command, request_key=command, summary='first')
                if command == 'update':
                    self.write(subject_key=command, request_key='updated', summary='latest')
                rows = self.store.conn.execute('SELECT * FROM context_items').fetchall()
                events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
                key = command if command == 'create' else 'updated'
                replay = self.store.command('close_context', {'subject_key':command, 'request_key':key},
                                            NOW, owner_ref='alice')
                self.assertEqual((replay['applied'], replay['reason']), (False, 'idempotency_conflict'))
                self.assertEqual(self.store.conn.execute('SELECT * FROM context_items').fetchall(), rows)
                self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_close_exact_replay_keeps_stale_revision_and_current_row_semantics(self):
        first = self.write()['context']
        args = {'subject_key':'subject', 'request_key':'close', 'expected_version':first['version']}
        closed = self.store.command('close_context', args, NOW, owner_ref='alice')['context']
        for reactivate in (False, True):
            current = self.write(expected_version=closed['version'])['context'] if reactivate else closed
            events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
            replay = self.store.command('close_context', dict(args, subject_key=' SUBJECT '),
                                        NOW, owner_ref='alice')
            self.assertEqual((replay['applied'], replay['reason']), (False, 'already_recorded'))
            self.assertEqual(replay['context'], current)
            self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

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
                          self.store.command, owner_ref='alice', scope='shared', **trusted_tools(principal='alice', scope='shared'))
        for name in ('get_context', 'upsert_context', 'close_context'):
            for binding in ('owner_ref', 'scope'):
                with self.subTest(name=name, binding=binding):
                    args = {'subject_key':'subject', 'summary':'fixture', binding:'bob'}
                    r = call_tool(name, args, ctx)
                    self.assertEqual(r['status'], 'unavailable')
                    self.assertIn('host_bound_context', r['error'])
        self.assertEqual(self.read(), [])

    def test_registry_uses_trusted_context(self):
        from assisthub_core.memory_service import bind_host_memory, MemoryService
        memory = MemoryService(self.store, {}, lambda:NOW,
                               recovery_guard=bind_host_memory(self.store, provision=True))
        ctx = ToolContext(lambda:open_reader(self.store.db_path), {}, lambda:NOW,
                          self.store.command, owner_ref='alice', scope='working:t',
                          memory=memory.bound_port(owner_ref='alice', scope='working:t'), **trusted_tools(principal='alice', scope='working:t'))
        r = call_tool('upsert_context', {'subject_key':'s', 'summary':'fixture'}, ctx)
        self.assertTrue(r['data']['applied'])
        self.assertEqual(len(call_tool('get_context', {}, ctx)['data']['items']), 1)
        self.assertEqual(self.read(), [])

    def test_legacy_registry_writer_callback_cannot_bypass_memory_guard(self):
        def legacy_command(name, args, now):
            return self.store.command(name, args, now)
        ctx = ToolContext(lambda:open_reader(self.store.db_path), {}, lambda:NOW, legacy_command, **trusted_tools())
        response = call_tool('upsert_context', {'subject_key':'old', 'summary':'fixture'}, ctx)
        self.assertEqual(response['status'], 'unavailable')
        self.assertEqual(response['error'], 'memory_current_authority_unavailable')
        self.assertEqual(context.get_context(self.store.conn), [])

    def test_empty_database_reaches_v18(self):
        from assisthub_core import contracts
        self.assertEqual(self.store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(contracts.SCHEMA_VERSION))
        self.assertEqual(self.store.conn.execute('PRAGMA foreign_key_check').fetchall(), [])


class ContextReplayCommitmentTests(unittest.TestCase):
    setUp = ContextScopeTests.setUp
    write = ContextScopeTests.write
    def state(self):
        return ([tuple(r) for r in self.store.conn.execute('SELECT * FROM context_items ORDER BY context_id')],
                [tuple(r) for r in self.store.conn.execute('SELECT * FROM context_events ORDER BY id')],
                context.get_memory_snapshot(self.store.conn, owner_ref='alice', scope='shared', now=NOW))

    def test_complete_original_payload_survives_restart_later_update_and_withdrawal(self):
        args = dict(subject_key='subject', summary=' original  fact ', domain='study', importance='high',
                    lifecycle='stable', valid_until='2030-10-10T08:00:00+08:00', source='hermes:mimi_memory',
                    source_ref='synthetic-ref', expected_version=0, expected_scope_revision='0', request_key='original')
        self.assertTrue(self.write(**args)['applied'])
        digest = context.request_digest('upsert_context', args, owner_ref='alice', scope='shared')
        self.store.close()
        self.store = Store(self.root/'db', self.root/'blobs')
        before = self.state()
        normalized = dict(args, subject_key=' SUBJECT ', summary='original\nfact', valid_until='2030-10-10T00:00:00Z')
        self.assertEqual(self.write(**normalized)['reason'], 'already_recorded')
        mutations = dict(subject_key='other', summary='other', domain='work', importance='low', lifecycle='active',
                         valid_until='2031-10-10', source='other', source_ref='other',
                         expected_version=1, expected_scope_revision='1')
        for field, value in mutations.items():
            with self.subTest(field=field):
                self.assertEqual(self.write(**dict(args, **{field:value}))['reason'], 'idempotency_conflict')
                self.assertEqual(self.state(), before)
        self.assertEqual(context.replay_status(self.store.conn, 'original', digest, owner_ref='alice', scope='shared'),
                         {'state':'recorded'})
        for owner, scope in (('bob', 'shared'), ('alice', 'working:t')):
            self.assertEqual(context.replay_status(self.store.conn, 'original', digest, owner_ref=owner, scope=scope),
                             {'state':'unknown'})
        self.assertTrue(self.write(summary='later fact', expected_version=1, request_key='later')['applied'])
        before = self.state()
        self.assertEqual(self.write(**args)['reason'], 'already_recorded')
        self.assertEqual(self.write(**dict(args, summary='later fact'))['reason'], 'idempotency_conflict')
        self.assertEqual(self.state(), before)
        self.store.command('withdraw_context', dict(subject_key='subject', expected_version=2, request_key='forget'),
                           NOW, owner_ref='alice')
        self.store.close()
        self.store = Store(self.root/'db', self.root/'blobs')
        before = self.state()
        replay = self.write(**args)
        self.assertEqual((replay['applied'], replay['reason']), (False, 'withdrawn'))
        self.assertEqual(replay['context']['version'], 3)
        self.assertNotIn('original fact', str(before))
        self.assertEqual(context.replay_status(self.store.conn, 'original', digest, owner_ref='alice', scope='shared'),
                         {'state':'conflict'})
        self.assertEqual(self.state(), before)

    def test_close_and_forget_compare_full_original_cas_after_restart(self):
        for operation in ('close_context', 'withdraw_context'):
            with self.subTest(operation=operation):
                self.write(subject_key=operation)
                args = dict(subject_key=operation, expected_version=1,
                            expected_scope_revision=context.get_memory_snapshot(
                                self.store.conn, owner_ref='alice', scope='shared', now=NOW)['scope_revision'],
                            request_key=operation)
                first = self.store.command(operation, args, NOW, owner_ref='alice')
                self.assertTrue(first['applied'])
                self.store.close()
                self.store = Store(self.root/'db', self.root/'blobs')
                before = self.state()
                self.assertEqual(self.store.command(operation, args, NOW, owner_ref='alice')['reason'], 'already_recorded')
                self.write(subject_key='subject')
                for changed in ({'expected_version':None}, {'expected_version':2}, {'expected_scope_revision':None},
                                {'expected_scope_revision':'changed'}, {'subject_key':'subject'}):
                    before = self.state()
                    self.assertEqual(self.store.command(operation, dict(args, **changed), NOW, owner_ref='alice')['reason'],
                                     'idempotency_conflict')
                    self.assertEqual(self.state(), before)


class ContextMigrationTests(unittest.TestCase):
    def test_v16_upgrade_preserves_rows_events_and_reader_does_not_upgrade(self):
        from assisthub_core import contracts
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
                self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(contracts.SCHEMA_VERSION))
                item = context.get_context(store.conn)[0]
                self.assertEqual((item['context_id'], item['version'], item['owner_ref'], item['scope']),
                                 ('c', 4, 'legacy', 'shared'))
                self.assertEqual(store.command('upsert_context', {'subject_key':'subject','summary':'old', 'request_key':'old-key'}, NOW)['reason'], 'idempotency_conflict')
                self.assertEqual(store.conn.execute('SELECT id FROM context_events').fetchone()[0], 7)
                self.assertEqual(store.conn.execute('PRAGMA foreign_key_check').fetchall(), [])
                self.assertEqual(store.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_v19_upgrade_retains_unprovable_events_without_inventing_request(self):
        from assisthub_core import contracts
        from core.tests.test_integration_migrations import historical_store_version
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root/'db'
            with sqlite3.connect(db) as conn:
                for version, path in MIGRATIONS:
                    if version <= 19:
                        conn.executescript(path.read_text())
                conn.execute("INSERT INTO schema_meta VALUES('schema_version','19')")
                conn.execute("INSERT INTO context_items VALUES('c','subject','study','latest','active','high',NULL,'hermes:mimi_memory','ref',2,'now','now','alice','shared')")
                conn.execute("INSERT INTO context_events VALUES(7,'c','create','old','active','old-key',1,'then','alice','shared')")
                conn.execute("INSERT INTO context_events VALUES(8,'c','update','latest','active','later-key',2,'now','alice','shared')")
                rows = conn.execute('SELECT * FROM context_items').fetchall()
                events = conn.execute('SELECT * FROM context_events').fetchall()
            # Scope this version-specific fixture to the real v20 registry;
            # current context operations require the commitment introduced here.
            with historical_store_version(20), Store(db, root/'blobs') as store:
                self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '20')
                self.assertEqual([tuple(r) for r in store.conn.execute('SELECT * FROM context_items')], rows)
                self.assertEqual([tuple(r) for r in store.conn.execute('SELECT * FROM context_events')], [r+(None,) for r in events])
                for summary in ('old', 'latest'):
                    args = dict(subject_key='subject', summary=summary, request_key='old-key')
                    self.assertEqual(store.command('upsert_context', args, NOW, owner_ref='alice')['reason'], 'idempotency_conflict')
                self.assertEqual(context.replay_status(store.conn, 'old-key', '0'*64, owner_ref='alice', scope='shared'),
                                 {'state':'conflict'})
                self.assertEqual(store.conn.execute('PRAGMA foreign_key_check').fetchall(), [])
                self.assertEqual(store.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
                new = dict(subject_key='subject', summary='new', expected_version=2, request_key='new')
                self.assertTrue(store.command('upsert_context', new, NOW, owner_ref='alice')['applied'])
            with Store(db, root/'blobs') as store:
                self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(contracts.SCHEMA_VERSION))
                self.assertEqual(store.command('upsert_context', new, NOW, owner_ref='alice')['reason'], 'already_recorded')

    def test_failed_v20_migration_rolls_back_column_and_version(self):
        from assisthub_core.store import _apply_migrations, _split_sql_statements
        with sqlite3.connect(':memory:') as conn:
            conn.isolation_level = None
            for version, path in MIGRATIONS:
                if version <= 19:
                    conn.executescript(path.read_text())
            conn.execute("INSERT INTO schema_meta VALUES('schema_version','19')")
            before = conn.execute('SELECT name,sql FROM sqlite_master ORDER BY name').fetchall()
            with patch('assisthub_core.store._split_sql_statements', side_effect=lambda sql:
                       _split_sql_statements(sql)+['INSERT INTO missing_fixture_table VALUES (1)']):
                with self.assertRaises(sqlite3.OperationalError):
                    _apply_migrations(conn, [(v,p) for v,p in MIGRATIONS if v == 20])
            self.assertEqual(conn.execute('SELECT name,sql FROM sqlite_master ORDER BY name').fetchall(), before)
            self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '19')
            self.assertFalse(conn.in_transaction)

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


class MemorySnapshotTests(unittest.TestCase):
    setUp = ContextScopeTests.setUp
    write = ContextScopeTests.write
    read = ContextScopeTests.read

    def snapshot(self, owner='alice', scope='shared'):
        return context.get_memory_snapshot(self.store.conn, owner_ref=owner, scope=scope, now=NOW)

    def test_snapshot_revision_tracks_low_version_updates_and_new_subjects(self):
        self.assertEqual(self.snapshot()['scope_revision'], '0')
        for version in range(1, 5):
            self.write(subject_key='high', summary='high %d' % version)
        before = self.snapshot()
        self.write(subject_key='low', summary='low 1')
        created = self.snapshot()
        self.write(subject_key='low', summary='low 2', expected_version=1)
        updated = self.snapshot()
        self.assertEqual([s['scope_revision'] for s in (before, created, updated)], ['4', '5', '6'])
        self.assertEqual(max(r['version'] for r in updated['facts']), 4)
        self.write(subject_key='low', summary='low 2')
        self.assertEqual(self.snapshot(), updated)

    def test_snapshot_binding_revision_isolation_and_read_only_reader(self):
        self.write()
        snapshot = self.snapshot()
        self.write('bob', summary='foreign owner')
        self.write(scope='working:t', summary='foreign scope')
        self.assertEqual(self.snapshot(), snapshot)
        self.assertEqual(self.snapshot('nobody')['scope_revision'], '0')
        self.assertEqual(self.snapshot('bob')['scope_revision'], '2')
        self.assertEqual(self.snapshot(scope='working:t')['scope_revision'], '3')
        reader = open_reader(self.store.db_path)
        try:
            self.assertEqual(context.get_memory_snapshot(reader, owner_ref='alice', scope='shared', now=NOW), snapshot)
            self.assertFalse(reader.in_transaction)
        finally:
            reader.close()
        with self.assertRaises(TaskInputError):
            context.get_memory_snapshot(self.store.conn, owner_ref='', scope='shared')

    def test_snapshot_tombstone_has_only_metadata_and_no_withdrawn_content(self):
        self.write(summary='SYNTHETIC_PRIVATE', domain='private', source_ref='private-ref')
        receipt = self.store.command('withdraw_context', dict(subject_key='subject', expected_version=1),
                                     NOW, owner_ref='alice')
        snapshot = self.snapshot()
        self.assertEqual(snapshot['facts'], [])
        self.assertEqual(snapshot['scope_revision'], '2')
        self.assertEqual(snapshot['tombstones'], [dict(subject_key='subject', version=2,
                                                     updated_at=receipt['context']['updated_at'])])
        self.assertNotIn('PRIVATE', str(snapshot))
        self.assertNotIn('private-ref', str(snapshot))
        self.assertEqual(self.read(include_historical=True), [])
        self.assertNotIn('SYNTHETIC_PRIVATE', str(self.store.conn.execute('SELECT * FROM context_events').fetchall()))

    def test_snapshot_excludes_historical_and_expired_facts_without_losing_revision(self):
        self.write(subject_key='historical', lifecycle='historical')
        self.write(subject_key='expired', valid_until='2020-01-01')
        self.write(subject_key='current', lifecycle='stable', valid_until='2030-01-01')
        snapshot = self.snapshot()
        self.assertEqual(snapshot['scope_revision'], '3')
        self.assertEqual([r['subject_key'] for r in snapshot['facts']], ['current'])
        self.assertEqual(snapshot['tombstones'], [])


class ContextWithdrawalTests(unittest.TestCase):
    setUp = ContextScopeTests.setUp
    write = ContextScopeTests.write
    read = ContextScopeTests.read

    def test_withdraw_requires_expected_version_and_rejects_stale_correction(self):
        self.write()
        corrected = self.write(summary='corrected', expected_version=1)['context']
        events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
        with self.assertRaisesRegex(TaskInputError, 'expected_version_required'):
            self.store.command('withdraw_context', {'subject_key':'subject'}, NOW, owner_ref='alice')
        for invalid in (True, '2', -1, 0):
            with self.subTest(invalid=invalid), self.assertRaises(TaskInputError):
                self.store.command('withdraw_context', dict(subject_key='subject', expected_version=invalid),
                                   NOW, owner_ref='alice')
        stale = self.store.command('withdraw_context', dict(subject_key='subject', expected_version=1),
                                   NOW, owner_ref='alice')
        self.assertEqual((stale['applied'], stale['reason']), (False, 'version_conflict'))
        self.assertEqual(self.read(), [corrected])
        self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)
        self.assertFalse(self.store.conn.in_transaction)

    def test_withdraw_replay_preserves_original_cas_and_rejects_changed_cas(self):
        self.write()
        args = dict(subject_key='subject', expected_version=1, request_key='forget')
        first = self.store.command('withdraw_context', args, NOW, owner_ref='alice')
        events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
        self.assertTrue(first['applied'])
        replay = self.store.command('withdraw_context', args, NOW, owner_ref='alice')
        self.assertEqual(replay['reason'], 'already_recorded')
        changed = self.store.command('withdraw_context', dict(args, expected_version=2), NOW, owner_ref='alice')
        self.assertEqual(changed['reason'], 'idempotency_conflict')
        self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_nonreplay_missing_subject_still_requires_expected_version(self):
        with self.assertRaisesRegex(TaskInputError, 'expected_version_required'):
            self.store.command('withdraw_context', {'subject_key':'missing'}, NOW, owner_ref='alice')
        missing = self.store.command('withdraw_context', dict(subject_key='missing', expected_version=1),
                                     NOW, owner_ref='alice')
        self.assertEqual((missing['applied'], missing['reason']), (False, 'not_found'))
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM context_events').fetchone()[0], 0)

    def test_withdraw_key_cannot_acknowledge_another_subject(self):
        self.write(summary='synthetic private summary')
        target = self.write(subject_key='another')['context']
        withdrawn = self.store.command('withdraw_context', {'subject_key':'subject', 'request_key':'forget', 'expected_version':1},
                                       NOW, owner_ref='alice')['context']
        rows = self.store.conn.execute('SELECT * FROM context_items').fetchall()
        events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
        for command in ('withdraw_context', 'close_context'):
            with self.subTest(command=command):
                replay = self.store.command(command, {'subject_key':'another', 'request_key':'forget'},
                                            NOW, owner_ref='alice')
                self.assertEqual((replay['applied'], replay['reason']), (False, 'idempotency_conflict'))
                self.assertEqual(replay['context'], withdrawn)
                self.assertNotIn('synthetic private summary', str(replay))
                self.assertEqual(self.read(), [target])
                self.assertEqual(self.store.conn.execute('SELECT * FROM context_items').fetchall(), rows)
                self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_withdraw_rejects_create_update_and_close_keys(self):
        for command in ('create', 'update', 'close'):
            with self.subTest(command=command):
                self.write(subject_key=command, request_key=command, summary='first')
                key = command
                if command == 'update':
                    key = 'updated'
                    self.write(subject_key=command, request_key=key, summary='latest')
                elif command == 'close':
                    key = 'closed'
                    self.store.command('close_context', {'subject_key':command, 'request_key':key},
                                       NOW, owner_ref='alice')
                rows = self.store.conn.execute('SELECT * FROM context_items').fetchall()
                events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
                replay = self.store.command('withdraw_context', {'subject_key':command, 'request_key':key},
                                            NOW, owner_ref='alice')
                self.assertEqual((replay['applied'], replay['reason']), (False, 'idempotency_conflict'))
                self.assertEqual(self.store.conn.execute('SELECT * FROM context_items').fetchall(), rows)
                self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_terminal_withdraw_rejects_other_command_keys_without_revealing_content(self):
        self.write(summary='synthetic private summary', request_key='create')
        self.store.command('close_context', {'subject_key':'subject', 'request_key':'close'},
                           NOW, owner_ref='alice')
        withdrawn = self.store.command('withdraw_context', {'subject_key':'subject', 'request_key':'forget', 'expected_version':2},
                                       NOW, owner_ref='alice')['context']
        events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
        for key, reason in (('create', 'idempotency_conflict'), ('close', 'idempotency_conflict'),
                            ('forget', 'already_recorded'), ('unused', 'withdrawn')):
            with self.subTest(key=key):
                replay = self.store.command('withdraw_context', {'subject_key':' SUBJECT ', 'request_key':key,
                                                                     'expected_version':3 if key == 'unused' else 2},
                                            NOW, owner_ref='alice')
                self.assertEqual((replay['applied'], replay['reason']), (False, reason))
                self.assertEqual(replay['context'], withdrawn)
                self.assertNotIn('synthetic private summary', str(replay))
                self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_terminal_command_keys_remain_owner_and_scope_local(self):
        for command in ('close_context', 'withdraw_context'):
            for owner, scope in (('alice', 'shared'), ('bob', 'shared'), ('alice', 'working:t')):
                with self.subTest(command=command, owner=owner, scope=scope):
                    self.write(owner, scope, subject_key=command)
                    args = {'subject_key':command, 'request_key':command, 'expected_version':1}
                    result = self.store.command(command, args, NOW, owner_ref=owner, scope=scope)
                    self.assertTrue(result['applied'])
                    rows = self.store.conn.execute('SELECT * FROM context_items').fetchall()
                    events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
                    replay = self.store.command(command, args, NOW, owner_ref=owner, scope=scope)
                    self.assertEqual((replay['applied'], replay['reason']), (False, 'already_recorded'))
                    self.assertEqual(replay['context'], result['context'])
                    self.assertEqual(self.store.conn.execute('SELECT * FROM context_items').fetchall(), rows)
                    self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_closed_context_requires_explicit_current_revision_to_reactivate(self):
        self.write()
        self.store.command('close_context', {'subject_key':'subject'}, NOW, owner_ref='alice')
        self.assertEqual(self.write()['reason'], 'closed')
        self.assertEqual(self.read(), [])

    def test_withdrawal_is_terminal_even_for_replayed_or_current_upserts(self):
        item = self.write(request_key='create')['context']
        r = self.store.command('withdraw_context', {'subject_key':'subject','request_key':'forget','expected_version':1}, NOW,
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
        args = {'subject_key':'subject','request_key':'same','expected_version':1}
        a = self.store.command('withdraw_context', args, NOW, owner_ref='alice')
        b = self.store.command('withdraw_context', args, NOW, owner_ref='bob')
        self.assertTrue(a['applied'] and b['applied'])
        again = self.store.command('withdraw_context', args, NOW, owner_ref='alice')
        self.assertEqual(again['reason'], 'already_recorded')
        self.assertNotIn('fixture', str(again))
        self.assertEqual(a['context']['version'], 2)

    def test_replay_after_withdrawal_uses_redacted_current_row(self):
        self.write(summary='synthetic private summary', request_key='create')
        withdrawn = self.store.command('withdraw_context', {'subject_key':'subject','request_key':'forget','expected_version':1},
                                       NOW, owner_ref='alice')['context']
        events = self.store.conn.execute('SELECT * FROM context_events').fetchall()
        for key in ('create', 'forget'):
            replay = self.write(request_key=key, summary='synthetic private summary')
            self.assertEqual((replay['applied'], replay['reason']), (False, 'withdrawn'))
            self.assertEqual(replay['context'], withdrawn)
        close = self.store.command('close_context', {'subject_key':'subject','request_key':'create'},
                                   NOW, owner_ref='alice')
        self.assertEqual(close['reason'], 'withdrawn')
        again = self.store.command('withdraw_context', {'subject_key':'subject','request_key':'forget','expected_version':1},
                                   NOW, owner_ref='alice')
        self.assertEqual(again['reason'], 'already_recorded')
        self.assertEqual(again['context'], withdrawn)
        self.assertNotIn('synthetic private summary', str(again) + str(events))
        self.assertEqual(self.read(include_historical=True), [])
        self.assertEqual(self.store.conn.execute('SELECT * FROM context_events').fetchall(), events)

    def test_registry_withdraw_host_binding_and_permission(self):
        from assisthub_core.contracts import NAMED_TOOLS
        self.assertEqual(NAMED_TOOLS.get('withdraw_context'), 'P1')
        self.write()
        from assisthub_core.memory_service import bind_host_memory, MemoryService
        memory = MemoryService(self.store, {}, lambda:NOW,
                               recovery_guard=bind_host_memory(self.store, provision=True))
        ctx = ToolContext(lambda:open_reader(self.store.db_path), {}, lambda:NOW,
                          self.store.command, owner_ref='alice',
                          memory=memory.bound_port(owner_ref='alice', scope='shared'), **trusted_tools(principal='alice'))
        for field in ('owner_ref', 'scope'):
            response = call_tool('withdraw_context', {'subject_key':'subject',field:'bob'}, ctx)
            self.assertEqual(response['error'], 'host_bound_context')
        self.assertTrue(call_tool('withdraw_context', {'subject_key':'subject','expected_version':1}, ctx)['data']['applied'])
        self.assertEqual(call_tool('get_context', {'include_historical':True}, ctx)['data']['items'], [])
