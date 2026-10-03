"""Integration upgrades preserve every pre-existing table and populated row."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from assisthub_core import contracts
from assisthub_core.store import Store, MIGRATIONS, SchemaError, open_reader


CONTEXT_V17_SQL = {
    'context_items': '''CREATE TABLE "context_items" (
      context_id TEXT PRIMARY KEY,
      subject_key TEXT NOT NULL CHECK (length(trim(subject_key)) > 0),
      domain TEXT,
      summary TEXT NOT NULL CHECK (length(trim(summary)) > 0),
      lifecycle TEXT NOT NULL CHECK (lifecycle IN ('stable','active','temporary','historical','withdrawn')),
      importance TEXT NOT NULL CHECK (importance IN ('high','medium','low')),
      valid_until TEXT,
      source TEXT NOT NULL,
      source_ref TEXT,
      version INTEGER NOT NULL DEFAULT 1,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      owner_ref TEXT NOT NULL DEFAULT 'legacy' CHECK (length(trim(owner_ref)) > 0),
      scope TEXT NOT NULL DEFAULT 'shared' CHECK (length(trim(scope)) > 0),
      UNIQUE (owner_ref, scope, subject_key)
    )''',
    'context_events': '''CREATE TABLE "context_events" (
      id INTEGER PRIMARY KEY,
      context_id TEXT NOT NULL REFERENCES "context_items"(context_id),
      command TEXT NOT NULL CHECK (command IN ('create','update','close','withdraw')),
      summary TEXT NOT NULL,
      lifecycle TEXT NOT NULL,
      request_key TEXT,
      version INTEGER NOT NULL,
      at TEXT NOT NULL,
      owner_ref TEXT NOT NULL DEFAULT 'legacy',
      scope TEXT NOT NULL DEFAULT 'shared',
      UNIQUE (owner_ref, scope, request_key)
    )''',
}


def seed_legacy_context(conn):
    """Exercise populated context tables on each historical baseline."""
    conn.execute("INSERT INTO context_items VALUES "
                 "('context-fixture','subject',NULL,'fixture summary','active','medium',"
                 "NULL,'fixture','fixture:context',4,'created','updated')")
    conn.execute("INSERT INTO context_events VALUES "
                 "(7,'context-fixture','update','fixture summary','active','fixture-key',4,'updated')")


def assert_v17_context_upgrade(case, conn, table, old_sql, old_rows):
    """Pin the intentional v17/v18 DDL changes and preserve every legacy field/row/FK."""
    actual_sql = conn.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0]
    # Whitespace is formatting; every column, CHECK, FK and UNIQUE must match.
    case.assertEqual(' '.join(actual_sql.split()), ' '.join(CONTEXT_V17_SQL[table].split()))
    with sqlite3.connect(':memory:') as old:
        old.execute(old_sql)
        old_columns = old.execute('PRAGMA table_info("'+table+'")').fetchall()
        old_fks = old.execute('PRAGMA foreign_key_list("'+table+'")').fetchall()
    columns = [tuple(r) for r in conn.execute('PRAGMA table_info("'+table+'")')]
    case.assertEqual(columns, old_columns + [
        (len(old_columns), 'owner_ref', 'TEXT', 1, "'legacy'", 0),
        (len(old_columns) + 1, 'scope', 'TEXT', 1, "'shared'", 0),
    ])
    case.assertEqual([tuple(r) for r in conn.execute('PRAGMA foreign_key_list("'+table+'")')], old_fks)
    case.assertEqual([tuple(r) for r in conn.execute('SELECT * FROM "'+table+'"')],
                     [tuple(r) + ('legacy', 'shared') for r in old_rows])


def source_v18_sql(old_sql):
    """Expected v18 DDL delta only; all historical columns/constraints remain."""
    with sqlite3.connect(':memory:') as expected:
        expected.execute(old_sql)
        for column in ('snapshot_hash', 'last_confirmed_at', 'last_confirmed_attempt_id'):
            expected.execute('ALTER TABLE source_events ADD COLUMN '+column+' TEXT')
        return expected.execute("SELECT sql FROM sqlite_master WHERE name='source_events'").fetchone()[0]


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
                        seed_legacy_context(conn)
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
                        if table in CONTEXT_V17_SQL:
                            assert_v17_context_upgrade(self, st.conn, table, sql, rows[table])
                            continue
                        if table == 'source_events':
                            # v18 appends only these three nullable columns; pin
                            # the exact resulting DDL, indexes/constraints and data.
                            sql = source_v18_sql(sql)
                            rows[table] = [r + (None, None, None) for r in rows[table]]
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
