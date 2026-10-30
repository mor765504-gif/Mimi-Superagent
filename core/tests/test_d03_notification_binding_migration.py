"""v38 notification native bindings: real Store and published baseline SQL."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from assisthub_core import contracts
from assisthub_core.store import Store, MIGRATIONS, WriterLockError, _split_sql_statements


class NotificationBindingMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'core.db'
        self.blobs = Path(self.tmp.name) / 'blobs'

    def baseline(self, version):
        c = sqlite3.connect(self.db, isolation_level=None)
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('BEGIN IMMEDIATE')
        for v, path in MIGRATIONS:
            if v <= version:
                for stmt in _split_sql_statements(path.read_text()): c.execute(stmt)
        c.execute("INSERT INTO schema_meta VALUES ('schema_version',?)", (str(version),))
        c.execute("INSERT INTO schema_meta VALUES ('sqlite_version',?)", (sqlite3.sqlite_version,))
        c.execute('COMMIT')
        return c

    def seed(self, c, v):
        c.execute("INSERT INTO ui26_notifications VALUES ('n','p','profile','dedupe','intent','ref','channel','target','outbox','key','source','title','time','reserved')")
        c.execute("INSERT INTO derived_materials VALUES ('t','a','relation')")
        c.execute("INSERT INTO finance_documents VALUES ('doc','r')")
        if v >= 37:
            c.execute("INSERT INTO finance_answer_bindings VALUES ('c','p','s',1,'r','digest','{}')")

    def test_fresh_and_upgrades_reopen_constraints(self):
        self.assertEqual(contracts.SCHEMA_VERSION, 38)
        self.assertEqual(MIGRATIONS[-1][0], 38)
        for version in (None, 36, 37):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as root:
                self.db, self.blobs = Path(root)/'db', Path(root)/'blobs'
                if version:
                    old = self.baseline(version)
                    self.assertEqual(old.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(version))
                    self.seed(old, version); old.close()
                s = Store(self.db, self.blobs); c = s.conn
                self.assertEqual(c.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '38')
                if not version: self.seed(c, 38)
                self.assertEqual(c.execute('SELECT count(*) FROM ui26_notification_native_bindings').fetchone()[0], 0)
                self.assertEqual(c.execute('SELECT outbox_id FROM ui26_notifications').fetchone()[0], 'outbox')
                self.assertEqual(c.execute('SELECT relation FROM derived_materials').fetchone()[0], 'relation')
                self.assertEqual(c.execute('SELECT current_revision FROM finance_documents').fetchone()[0], 'r')
                if version == 37: self.assertEqual(c.execute('SELECT digest FROM finance_answer_bindings').fetchone()[0], 'digest')
                values = ('outbox','selector','customer','principal','session',1)
                c.execute('INSERT INTO ui26_notification_native_bindings VALUES (?,?,?,?,?,?)', values)
                for i in range(6):
                    bad = list(values); bad[i] = None
                    with self.subTest(null_column=i), self.assertRaises(sqlite3.IntegrityError):
                        c.execute('INSERT INTO ui26_notification_native_bindings VALUES (?,?,?,?,?,?)', bad)
                for bad_generation in (0, -1, 'abc'):
                    with self.subTest(generation=bad_generation), self.assertRaises(sqlite3.IntegrityError):
                        c.execute('UPDATE ui26_notification_native_bindings SET generation=?', (bad_generation,))
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute("INSERT INTO ui26_notification_native_bindings VALUES ('missing','x','c','p','s',1)")
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute('INSERT INTO ui26_notification_native_bindings VALUES (?,?,?,?,?,?)', values)
                c.execute('BEGIN IMMEDIATE'); c.execute('DELETE FROM ui26_notification_native_bindings'); c.execute('ROLLBACK')
                s.close(); s = Store(self.db, self.blobs)
                self.assertEqual(tuple(s.conn.execute('SELECT * FROM ui26_notification_native_bindings').fetchone()), values)
                s.close()

    def test_failure_rolls_back_all_pending_and_releases_writer(self):
        for version in (36, 37):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as root:
                self.db, self.blobs = Path(root)/'db', Path(root)/'blobs'
                c = self.baseline(version); self.seed(c, version)
                c.execute('CREATE TABLE ui26_notification_native_bindings (collision TEXT)'); c.close()
                with self.assertRaises(sqlite3.OperationalError): Store(self.db, self.blobs)
                with sqlite3.connect(self.db) as c:
                    self.assertEqual(c.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(version))
                    self.assertEqual(c.execute('SELECT outbox_id FROM ui26_notifications').fetchone()[0], 'outbox')
                    if version == 36:
                        self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='finance_answer_bindings'").fetchone())
                    c.execute('DROP TABLE ui26_notification_native_bindings')
                s = Store(self.db, self.blobs)
                self.assertEqual(s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '38')
                with self.assertRaises(WriterLockError): Store(self.db, self.blobs)
                s.close(); s = Store(self.db, self.blobs); s.close()
