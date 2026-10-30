"""Finance v37 migration contract against the current registered Store version."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assisthub_core import contracts
from assisthub_core.store import Store, MIGRATIONS, SchemaError, WriterLockError, _split_sql_statements


class FinanceAnswerMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'core.db'
        self.blobs = Path(self.tmp.name) / 'blobs'

    def baseline(self, version):
        # Construct the published schema directly without changing runtime constants.
        conn = sqlite3.connect(self.db, isolation_level=None)
        conn.execute('BEGIN IMMEDIATE')
        for v, path in MIGRATIONS:
            if v <= version:
                for stmt in _split_sql_statements(path.read_text()):
                    conn.execute(stmt)
        conn.execute("INSERT INTO schema_meta (key,value) VALUES ('schema_version',?)", (str(version),))
        conn.execute("INSERT INTO schema_meta (key,value) VALUES ('sqlite_version',?)", (sqlite3.sqlite_version,))
        conn.execute('COMMIT')
        return conn

    def open_at(self, version):
        assert version == 38
        return Store(self.db, self.blobs)

    def version(self, conn):
        return conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]

    def test_fresh_v35_v36_upgrade_reopen_and_constraints(self):
        self.assertEqual(contracts.SCHEMA_VERSION, MIGRATIONS[-1][0])
        self.assertEqual(contracts.SCHEMA_VERSION, 38)
        for previous in (None, 35, 36, 37):
            with self.subTest(previous=previous), tempfile.TemporaryDirectory() as root:
                self.db = Path(root) / 'core.db'
                self.blobs = Path(root) / 'blobs'
                if previous:
                    old = self.baseline(previous)
                    old.execute("INSERT INTO tasks(task_id,title,status,origin,created_at,updated_at) VALUES ('keep','x','open','manual','t','t')")
                    if previous == 37:
                        old.execute("INSERT INTO finance_answer_bindings VALUES ('old','p','s',1,'r','old-digest','{}')")
                    if previous == 36:
                        old.execute("INSERT INTO derived_materials VALUES ('task','attempt','relation')")
                        old.execute("INSERT INTO meeting_action_intents(request_key,binding,state) VALUES ('k','{}','pending')")
                    old.close()
                st = self.open_at(38)
                self.assertEqual(self.version(st.conn), '38')
                c = st.conn
                if previous == 37:
                    self.assertEqual(c.execute("SELECT digest FROM finance_answer_bindings WHERE customer='old'").fetchone()[0], 'old-digest')
                binding = ('c','p','s',1,'r','d','{}')
                receipt = ('c','p','s',1,'key','fp','r','id',b'payload','d')
                c.execute('INSERT INTO finance_answer_bindings VALUES (?,?,?,?,?,?,?)', binding)
                c.execute('INSERT INTO finance_export_receipts VALUES (?,?,?,?,?,?,?,?,?,?)', receipt)
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute('INSERT INTO finance_answer_bindings VALUES (?,?,?,?,?,?,?)', binding)
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute('INSERT INTO finance_export_receipts VALUES (?,?,?,?,?,?,?,?,?,?)', receipt)
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute('INSERT INTO finance_answer_bindings VALUES (?,?,?,?,?,?,?)', (None, *binding[1:]))
                c.execute('BEGIN IMMEDIATE')
                c.execute("INSERT INTO finance_export_receipts VALUES ('c','p','s',1,'other','fp','r','id',X'00','d')")
                c.execute('ROLLBACK')
                if previous:
                    self.assertEqual(c.execute("SELECT title FROM tasks WHERE task_id='keep'").fetchone()[0], 'x')
                if previous == 36:
                    self.assertEqual(c.execute('SELECT relation FROM derived_materials').fetchone()[0], 'relation')
                    self.assertEqual(c.execute('SELECT state FROM meeting_action_intents').fetchone()[0], 'pending')
                st.close()
                st = self.open_at(38)
                self.assertEqual(self.version(st.conn), '38')
                self.assertEqual(st.conn.execute('SELECT count(*) FROM finance_answer_bindings').fetchone()[0], 2 if previous == 37 else 1)
                self.assertEqual(st.conn.execute('SELECT count(*) FROM finance_export_receipts').fetchone()[0], 1)
                st.close()

    def test_actual_v36_late_collision_rolls_back(self):
        st = self.baseline(36)
        st.execute('CREATE TABLE finance_export_receipts (collision TEXT)')
        st.execute("INSERT INTO derived_materials VALUES ('t','a','r')")
        st.close()
        with self.assertRaises(sqlite3.OperationalError):
            self.open_at(38)
        with sqlite3.connect(self.db) as c:
            self.assertEqual(self.version(c), '36')
            self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='finance_answer_bindings'").fetchone())
            self.assertEqual(c.execute('SELECT relation FROM derived_materials').fetchone()[0], 'r')
            self.assertEqual(c.execute('PRAGMA table_info(finance_export_receipts)').fetchone()[1], 'collision')
            c.execute('DROP TABLE finance_export_receipts')
        st = self.open_at(38)
        self.assertEqual(self.version(st.conn), '38')
        with self.assertRaises(WriterLockError):
            self.open_at(38)
        st.close()

    def test_v35_to_current_is_one_atomic_upgrade(self):
        st = self.baseline(35)
        st.execute('CREATE TABLE finance_export_receipts (collision TEXT)')
        st.close()
        with self.assertRaises(sqlite3.OperationalError):
            self.open_at(38)
        with sqlite3.connect(self.db) as c:
            self.assertEqual(self.version(c), '35')
            for table in ('finance_documents', 'meeting_action_intents', 'derived_materials', 'finance_answer_bindings'):
                self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name=?", (table,)).fetchone())

    def test_registry_and_shared_version_mismatch_fails_closed(self):
        with patch('assisthub_core.store.MIGRATIONS', MIGRATIONS[:-1]):
            with self.assertRaisesRegex(SchemaError, 'migration.*version|version.*migration'):
                Store(self.db, self.blobs)
