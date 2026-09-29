"""Integration upgrades preserve every pre-existing table and populated row."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from assisthub_core import contracts
from assisthub_core.store import Store, MIGRATIONS, SchemaError, open_reader


class IntegrationMigrations(unittest.TestCase):
    def test_zero_and_existing_baselines(self):
        for baseline in (0, 8, 9):
            with self.subTest(baseline=baseline), tempfile.TemporaryDirectory() as td:
                db = Path(td) / 'core.db'
                definitions, rows = {}, {}
                if baseline:
                    with sqlite3.connect(db) as conn:
                        for version, path in MIGRATIONS:
                            if version <= baseline:
                                conn.executescript(path.read_text())
                        conn.execute("INSERT INTO schema_meta VALUES ('schema_version',?)", (str(baseline),))
                        conn.execute("INSERT INTO schema_meta VALUES ('sentinel','preserved')")
                        conn.execute("INSERT INTO travel_requests VALUES ('owner','op','request','{}')")
                        conn.execute("INSERT INTO blobs VALUES ('sentinel','text/plain',1,'today')")
                        if baseline == 9:
                            # Use the historical subscription service to populate its related tables.
                            from datetime import datetime, timezone
                            from assisthub_core.subscriptions.service import record_subscription
                            conn.row_factory = sqlite3.Row
                            record_subscription(conn, {'service_name':'fixture','request_key':'asset',
                                'source_ref':'fixture:bill','billing_currency':'USD'}, datetime.now(timezone.utc))
                        definitions = dict(conn.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"))
                        rows = {t: [tuple(r) for r in conn.execute('SELECT * FROM "'+t+'"')] for t in definitions if t != 'schema_meta'}
                with Store(db, Path(td)/'blobs') as st:
                    self.assertEqual(st.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(contracts.SCHEMA_VERSION))
                    for table, sql in definitions.items():
                        self.assertEqual(st.conn.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0], sql)
                        if table != 'schema_meta':
                            self.assertEqual([tuple(r) for r in st.conn.execute('SELECT * FROM "'+table+'"')], rows[table])
                    for table in ('research_requests','resource_artifacts','school_records','secretary_skill_releases','p7_candidates'):
                        self.assertEqual(st.conn.execute('SELECT count(*) FROM '+table).fetchone()[0], 0)
                    self.assertEqual(st.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
                    self.assertEqual(st.conn.execute('PRAGMA foreign_key_check').fetchall(), [])
                with Store(db, Path(td)/'blobs') as st:
                    self.assertEqual(st.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_newer_database_refuses_writer_and_reader(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td)/'db'
            with Store(db, Path(td)/'blobs') as st:
                st.conn.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'", (str(contracts.SCHEMA_VERSION+1),))
            with self.assertRaises(SchemaError):
                Store(db, Path(td)/'blobs')
            with self.assertRaises(SchemaError):
                open_reader(db)
