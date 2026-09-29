"""Additive v8 migration preserves a populated v7 database."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from assisthub_core import contracts
from assisthub_core.store import MIGRATIONS, Store, _apply_migrations

class TravelMigrations(unittest.TestCase):
    def test_v7_upgrade_preserves_existing_data_and_reaches_supported_schema(self):
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/'db'; blobs=Path(td)/'blobs'
            with sqlite3.connect(db) as conn:
                for version,path in MIGRATIONS:
                    if version<=7:conn.executescript(path.read_text())
                conn.execute("INSERT INTO schema_meta VALUES ('schema_version','7')")
                conn.execute("INSERT INTO schema_meta VALUES ('preserved','sentinel')")
            with Store(db,blobs) as store:
                self.assertGreaterEqual(contracts.SCHEMA_VERSION,8)
                self.assertEqual([v for v,p in MIGRATIONS],list(range(1,contracts.SCHEMA_VERSION+1)))
                self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],str(contracts.SCHEMA_VERSION))
                self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='preserved'").fetchone()[0],'sentinel')
                self.assertEqual(store.conn.execute('SELECT count(*) FROM travel_comparisons').fetchone()[0],0)
                self.assertEqual(store.conn.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_historical_v7_to_v8_delta_stops_at_v8(self):
        with sqlite3.connect(':memory:') as conn:
            conn.isolation_level = None
            for version, path in MIGRATIONS:
                if version <= 7:
                    conn.executescript(path.read_text())
            conn.execute("INSERT INTO schema_meta VALUES ('schema_version','7')")
            _apply_migrations(conn, [(v, p) for v, p in MIGRATIONS if v == 8])
            self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '8')
            self.assertEqual(conn.execute('SELECT count(*) FROM travel_comparisons').fetchone()[0], 0)
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='subscription_assets'").fetchone())
