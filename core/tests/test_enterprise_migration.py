"""Migration 36 and integrated adapters against the real Core Store."""
import importlib
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from assisthub_core import contracts
from assisthub_core.store import Store, MIGRATIONS, _split_sql_statements

TABLES = {'finance_documents', 'finance_revisions', 'finance_jobs', 'finance_attempts', 'finance_edit_receipts', 'enterprise_transcript_revisions', 'enterprise_minutes', 'meeting_action_intents', 'derived_materials'}

class EnterpriseMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'core.db'
        self.blobs = Path(self.tmp.name) / 'blobs'

    def open(self):
        store = Store(self.db, self.blobs)
        self.addCleanup(store.close)
        return store

    def old_store(self):
        conn = sqlite3.connect(self.db, isolation_level=None)
        conn.execute('BEGIN IMMEDIATE')
        for version, path in MIGRATIONS:
            if version <= 35:
                for stmt in _split_sql_statements(path.read_text()):
                    conn.execute(stmt)
        conn.execute("INSERT INTO schema_meta(key,value) VALUES ('schema_version','35')")
        conn.execute("INSERT INTO schema_meta(key,value) VALUES ('sqlite_version',?)", (sqlite3.sqlite_version,))
        conn.execute('COMMIT')
        from types import SimpleNamespace
        old = SimpleNamespace(conn=conn, close=conn.close)
        self.addCleanup(conn.close)
        return old

    def seed(self, conn):
        conn.execute("INSERT INTO source_events (idempotency_key,version,source,source_event_id,kind,content_hash,observed_at,ingested_at,payload_json) VALUES ('e',1,'s','id','kind','hash','t','t','{}')")
        conn.execute("INSERT INTO tasks (task_id,title,status,origin,created_at,updated_at) VALUES ('t','title','open','manual','t','t')")
        conn.execute("INSERT INTO blobs VALUES ('hash','text/plain',3,'t')")

    def test_fresh_and_upgrade_preserve_data(self):
        fresh = self.open()
        self.assertEqual(fresh.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '37')
        self.assertTrue(TABLES <= {r[0] for r in fresh.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")})
        fresh.close()
        self.db.unlink()
        old = self.old_store()
        self.seed(old.conn)
        before = {t: [tuple(r) for r in old.conn.execute('SELECT * FROM '+t)] for t in ('source_events','tasks','blobs')}
        old.close()
        upgraded = self.open()
        self.assertEqual(upgraded.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '37')
        for table, rows in before.items():
            self.assertEqual([tuple(r) for r in upgraded.conn.execute('SELECT * FROM '+table)], rows)
        self.assertTrue(TABLES <= {r[0] for r in upgraded.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")})

    def test_upgrade_failure_rolls_back_ddl_and_version(self):
        old = self.old_store()
        self.seed(old.conn)
        old.conn.execute('CREATE TABLE finance_jobs (collision TEXT)')
        old.close()
        with self.assertRaises(sqlite3.OperationalError):
            self.open()
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '35')
            self.assertFalse(TABLES.intersection({r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name != 'finance_jobs'")}))
            self.assertEqual([r[1] for r in conn.execute('PRAGMA table_info(finance_jobs)')], ['collision'])
            self.assertEqual(conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 1)
            self.assertEqual(conn.execute('SELECT count(*) FROM source_events').fetchone()[0], 1)

    def test_late_collision_rolls_back_entire_migration(self):
        old = self.old_store()
        self.seed(old.conn)
        old.conn.execute('CREATE TABLE derived_materials (collision TEXT)')
        old.close()
        with self.assertRaises(sqlite3.OperationalError):
            self.open()
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '35')
            for table in TABLES - {'derived_materials'}:
                self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name=?", (table,)).fetchone())
            self.assertEqual(conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 1)

    def test_new_tables_transactions_and_constraints(self):
        for upgrade in (False, True):
            with self.subTest(upgrade=upgrade):
                if upgrade:
                    self.db.unlink()
                    old = self.old_store()
                    self.seed(old.conn)
                    old.close()
                store = self.open()
                conn = store.conn
                conn.execute('BEGIN IMMEDIATE')
                conn.execute("INSERT INTO meeting_action_intents(request_key,binding,state) VALUES ('k','{}','pending')")
                conn.execute("INSERT INTO derived_materials VALUES ('task','attempt','{}')")
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("INSERT INTO derived_materials VALUES ('task','attempt','other')")
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("UPDATE meeting_action_intents SET binding='other' WHERE request_key='k'")
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("UPDATE meeting_action_intents SET state='complete' WHERE request_key='k'")
                conn.execute('ROLLBACK')
                self.assertEqual(conn.execute('SELECT count(*) FROM meeting_action_intents').fetchone()[0], 0)
                self.assertEqual(conn.execute('SELECT count(*) FROM derived_materials').fetchone()[0], 0)
                conn.execute('BEGIN IMMEDIATE')
                conn.execute("INSERT INTO meeting_action_intents VALUES ('k','{}','complete','task','{}')")
                conn.execute("INSERT INTO derived_materials VALUES ('task','attempt','{}')")
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("DELETE FROM meeting_action_intents WHERE request_key='k'")
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("UPDATE meeting_action_intents SET state='unknown',task_id=NULL,receipt=NULL WHERE request_key='k'")
                conn.execute('COMMIT')
                store.close()
                reopened = self.open()
                self.assertEqual(reopened.conn.execute('SELECT count(*) FROM derived_materials').fetchone()[0], 1)
                self.assertEqual(reopened.conn.execute('SELECT state FROM meeting_action_intents').fetchone()[0], 'complete')
                reopened.close()

    def test_minutes_domain_keys_and_caller_rollback(self):
        store = self.open()
        conn = store.conn
        with store._lock:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute("INSERT INTO enterprise_minutes (domain_id, retry_key, record_json) VALUES ('a', 'key', '{}')")
            conn.execute("INSERT INTO enterprise_minutes (domain_id, retry_key, record_json) VALUES ('b', 'key', '{}')")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO enterprise_minutes (domain_id, retry_key, record_json) VALUES ('a', 'key', '{}')")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE enterprise_minutes SET record_json = 'x' WHERE domain_id = 'a'")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM enterprise_minutes WHERE domain_id = 'a'")
            conn.execute('ROLLBACK')
        self.assertEqual(conn.execute('SELECT count(*) FROM enterprise_minutes').fetchone()[0], 0)

    def test_candidate_minutes_with_canonical_fresh_and_upgrade(self):
        pending = (Path(__file__).parents[1] / 'assisthub_core/enterprise_meetings/minutes.pending.sql').read_text()
        registered = (Path(__file__).parents[1] / 'assisthub_core/schema_v36.sql').read_text()
        marker = 'CREATE TABLE enterprise_minutes ('
        self.assertIn(pending[pending.index(marker):].strip(), registered)
        repository = importlib.import_module('assisthub_core.enterprise_meetings.minutes_repository')
        minutes = importlib.import_module('assisthub_core.enterprise_meetings.minutes')
        transcript = {'transcript_id': 'meeting', 'revision': 1,
                      'segments': [{'text': 'hello', 'start_ms': 0, 'end_ms': 1}]}
        output = {'decisions': [], 'disagreements': [], 'unresolved': [],
                  'actions': [{'text': 'action', 'segment_indices': [0]}]}
        for upgrade in (False, True):
            with self.subTest(upgrade=upgrade):
                if upgrade:
                    self.db.unlink()
                    old = self.old_store()
                    self.seed(old.conn)
                    old.close()
                store = self.open()
                repo = repository.SQLiteMinutesRepository(store.conn)
                request = {'domain_id': 'a', 'transcript_id': 'meeting', 'revision': 1, 'action': 'generate_minutes'}
                with self.assertRaises(RuntimeError):
                    minutes.generate_minutes(transcript, request, lambda _: True, lambda _: output, repo, 'no-transaction')
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    first = minutes.generate_minutes(transcript, request, lambda _: True, lambda _: output, repo, 'same')
                    other = dict(request, domain_id='b')
                    second = minutes.generate_minutes(transcript, other, lambda _: True, lambda _: output, repo, 'same')
                    self.assertEqual(first['actions'][0]['domain_id'], 'a')
                    self.assertEqual(second['actions'][0]['domain_id'], 'b')
                    changed = dict(transcript, revision=2)
                    with self.assertRaisesRegex(ValueError, 'conflict'):
                        minutes.generate_minutes(changed, dict(request, revision=2), lambda _: True, lambda _: output, repo, 'same')
                    store.conn.execute('ROLLBACK')
                self.assertIsNone(repo.get('a', 'same'))
                self.assertIsNone(repo.get('b', 'same'))
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    minutes.generate_minutes(transcript, request, lambda _: True, lambda _: output, repo, 'same')
                    store.conn.execute('COMMIT')
                store.close()
                reopened = self.open()
                repo = repository.SQLiteMinutesRepository(reopened.conn)
                self.assertEqual(minutes.generate_minutes(transcript, request, lambda _: True,
                                 lambda _: self.fail('retry regenerated'), repo, 'same'), first)
                self.assertIsNone(repo.get('b', 'same'))
                reopened.close()

    def test_adapters_with_real_store(self):
        finance = importlib.import_module('assisthub_core.enterprise_finance.repository')
        jobs = importlib.import_module('assisthub_core.enterprise_finance.jobs')
        from assisthub_core.enterprise_contracts import validate_cf_cell
        transcript = importlib.import_module('assisthub_core.enterprise_meetings.transcript')
        repo = importlib.import_module('assisthub_core.enterprise_meetings.transcript_repository')
        store = self.open()
        f = finance.SQLiteRepository(store, caller_owned=True)
        t = repo.SQLiteTranscriptRepository(store.conn, 'domain')
        with self.assertRaises(RuntimeError):
            f.create_revision('doc', None, 'r1', [])
        with store._lock:
            store.conn.execute('BEGIN IMMEDIATE')
            cell = dict(document_id='doc', revision='r1', page=1, table=1,
                        row=1, column=1, text='3', verification_status='unverified')
            validate_cf_cell(cell)
            jobs.save_revision(f, 'doc', None, 'r1', [cell])
            self.assertEqual(f.read_revision('doc', 'r1'), [cell])
            job = f.begin('job', 'doc', 'r1')
            facts = [dict(value='3', currency='USD', unit='ones', period='2026')]
            completed = jobs.complete_processing(f, 'job', job['attempt'], facts)
            self.assertEqual(completed['result'], facts)
            self.assertEqual(completed['state'], 'complete')
            request = dict(document_id='doc', revision='r1', cell=dict(cell), text='4', request_key='edit')
            receipt = f.edit_cell(request)
            self.assertEqual(f.lookup_edit('edit'), receipt)
            self.assertEqual(f.edit_cell(request), receipt)
            with self.assertRaises(ValueError):
                f.edit_cell(dict(request, text='different'))
            rev = transcript.TranscriptRevision('tr', 1, (transcript.Segment('hello', 0, 100),))
            self.assertTrue(t.append_if_current(rev, 0))
            self.assertEqual(t.history('tr'), (rev,))
            with self.assertRaises(sqlite3.IntegrityError):
                store.conn.execute("UPDATE enterprise_transcript_revisions SET segments_json='[]'")
            with self.assertRaises(sqlite3.IntegrityError):
                store.conn.execute('DELETE FROM enterprise_transcript_revisions')
            store.conn.execute('ROLLBACK')
        self.assertEqual(store.conn.execute('SELECT count(*) FROM finance_documents').fetchone()[0], 0)
        self.assertEqual(store.conn.execute('SELECT count(*) FROM finance_edit_receipts').fetchone()[0], 0)
        self.assertEqual(store.conn.execute('SELECT count(*) FROM enterprise_transcript_revisions').fetchone()[0], 0)

    def test_transcript_commit_reopen_and_domain_scope(self):
        from assisthub_core.enterprise_meetings.transcript import Segment, TranscriptRevision
        from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository
        store = self.open()
        a = SQLiteTranscriptRepository(store.conn, 'a')
        b = SQLiteTranscriptRepository(store.conn, 'b')
        revision = TranscriptRevision('tr', 1, (Segment('hello', 0, 100),))
        with self.assertRaises(RuntimeError):
            a.append_if_current(revision, 0)
        with store._lock:
            store.conn.execute('BEGIN IMMEDIATE')
            self.assertTrue(a.append_if_current(revision, 0))
            self.assertFalse(a.append_if_current(revision, 0))
            self.assertTrue(b.append_if_current(revision, 0))
            store.conn.commit()
        store.close()
        store = self.open()
        self.assertEqual(SQLiteTranscriptRepository(store.conn, 'a').history('tr'), (revision,))
        self.assertEqual(SQLiteTranscriptRepository(store.conn, 'b').latest('tr'), revision)
        self.assertEqual(SQLiteTranscriptRepository(store.conn, 'c').history('tr'), ())
    def test_frozen_action_and_lineage_candidates(self):
        base = Path(__file__).parents[1] / 'assisthub_core'
        sql = (base / 'schema_v36.sql').read_text()
        fragment = (base / 'enterprise_meetings/actions.pending.sql').read_text()
        marker = 'CREATE TABLE meeting_action_intents'
        self.assertIn(fragment[fragment.index(marker):].strip(), sql)
        actions = importlib.import_module('assisthub_core.enterprise_meetings.actions')
        action_repo = importlib.import_module('assisthub_core.enterprise_meetings.action_repository')
        facts = importlib.import_module('assisthub_core.enterprise_finance.facts')
        rules = importlib.import_module('assisthub_core.enterprise_finance.rules')
        from assisthub_core.enterprise_contracts import validate_cf_calculation_lineage
        cell = dict(document_id='d', revision='r', page=1, table=1, row=1, column=1, text='2', verification_status='unverified')
        sourced = facts.SourcedFact('fact', facts.FinancialFact('2', 'USD', 'ones', '2026'), cell)
        result = rules.calculate_with_lineage('add', sourced, sourced)
        self.assertEqual(validate_cf_calculation_lineage(result)['result']['value'], '4')
        store = self.open()
        repo = action_repo.ActionRepository(store.conn)
        binding = dict(tenant='tenant', proposal='proposal', revision=1, assignee='assignee', task=dict(title='title'))
        store.conn.execute('BEGIN IMMEDIATE')
        now = datetime(2026, 10, 29, tzinfo=timezone.utc)
        first = actions.execute_core(repo, 'key', binding, lambda _: True, now)
        self.assertEqual(first['state'], 'complete')
        self.assertEqual(actions.execute_core(repo, 'key', binding, lambda _: True, now), first)
        self.assertEqual(store.conn.execute("SELECT count(*) FROM tasks WHERE request_key='key'").fetchone()[0], 1)
        store.conn.execute('ROLLBACK')
        self.assertIsNone(repo.get('key'))
        self.assertEqual(store.conn.execute("SELECT count(*) FROM tasks WHERE request_key='key'").fetchone()[0], 0)
