"""Migration 36 and integrated adapters against the real Core Store."""
import importlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assisthub_core import contracts
from assisthub_core.store import Store, MIGRATIONS

TABLES = {'finance_documents', 'finance_revisions', 'finance_jobs', 'finance_attempts', 'finance_edit_receipts', 'enterprise_minutes', 'enterprise_transcript_revisions'}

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
        with patch('assisthub_core.store.MIGRATIONS', [(v, p) for v, p in MIGRATIONS if v <= 35]), patch.object(contracts, 'SCHEMA_VERSION', 35):
            return self.open()

    def seed(self, conn):
        conn.execute("INSERT INTO source_events (idempotency_key,version,source,source_event_id,kind,content_hash,observed_at,ingested_at,payload_json) VALUES ('e',1,'s','id','kind','hash','t','t','{}')")
        conn.execute("INSERT INTO tasks (task_id,title,status,origin,created_at,updated_at) VALUES ('t','title','open','manual','t','t')")
        conn.execute("INSERT INTO blobs VALUES ('hash','text/plain',3,'t')")

    def test_fresh_and_upgrade_preserve_data(self):
        fresh = self.open()
        self.assertEqual(fresh.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '36')
        self.assertTrue(TABLES <= {r[0] for r in fresh.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")})
        fresh.close()
        self.db.unlink()
        old = self.old_store()
        self.seed(old.conn)
        before = {t: [tuple(r) for r in old.conn.execute('SELECT * FROM '+t)] for t in ('source_events','tasks','blobs')}
        old.close()
        upgraded = self.open()
        self.assertEqual(upgraded.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '36')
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
            rev = transcript.TranscriptRevision('tr', 1, (transcript.Segment('hello', 0, 100),))
            self.assertTrue(t.append_if_current(rev, 0))
            self.assertEqual(t.history('tr'), (rev,))
            with self.assertRaises(sqlite3.IntegrityError):
                store.conn.execute("UPDATE enterprise_transcript_revisions SET segments_json='[]'")
            with self.assertRaises(sqlite3.IntegrityError):
                store.conn.execute('DELETE FROM enterprise_transcript_revisions')
            store.conn.execute('ROLLBACK')
        self.assertEqual(store.conn.execute('SELECT count(*) FROM finance_documents').fetchone()[0], 0)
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
