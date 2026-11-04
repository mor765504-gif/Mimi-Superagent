"""Integration upgrades preserve every pre-existing table and populated row."""
import sqlite3
import hashlib
import tempfile
import unittest
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from assisthub_core import contracts
from assisthub_core.store import Store, MIGRATIONS, SchemaError, open_reader
from assisthub_core import tasks, waiting, events, context, backup
from assisthub_core import store as store_module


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


@contextmanager
def historical_store_version(version):
    """Run the real Store migrator against exactly the named historical registry."""
    with patch('assisthub_core.store.MIGRATIONS', [(v, p) for v, p in MIGRATIONS if v <= version]), \
            patch.object(contracts, 'SCHEMA_VERSION', version):
        yield


def seed_legacy_context(conn):
    """Exercise populated context tables on each historical baseline."""
    conn.execute("INSERT INTO context_items VALUES "
                 "('context-fixture','subject',NULL,'fixture summary','active','medium',"
                 "NULL,'fixture','fixture:context',4,'created','updated')")
    conn.execute("INSERT INTO context_events VALUES "
                 "(7,'context-fixture','update','fixture summary','active','fixture-key',4,'updated')")


def assert_context_upgrade(case, conn, table, old_sql, old_rows, target_version):
    """Pin v17/v18 scope DDL and the sole v20 event commitment delta separately."""
    actual_sql = conn.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0]
    digest = table == 'context_events' and target_version >= 20
    with closing(sqlite3.connect(':memory:')) as expected, expected:
        expected.execute(CONTEXT_V17_SQL[table])
        if digest:
            expected.execute("ALTER TABLE context_events ADD COLUMN request_digest TEXT "
                             "CHECK (request_digest IS NULL OR (length(request_digest) = 64 "
                             "AND request_digest NOT GLOB '*[^0-9a-f]*'))")
        expected_sql = expected.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0]
    # Whitespace is formatting; every column, CHECK, FK and UNIQUE must match.
    case.assertEqual(' '.join(actual_sql.split()), ' '.join(expected_sql.split()))
    with closing(sqlite3.connect(':memory:')) as old, old:
        old.execute(old_sql)
        old_columns = old.execute('PRAGMA table_info("'+table+'")').fetchall()
        old_fks = old.execute('PRAGMA foreign_key_list("'+table+'")').fetchall()
    columns = [tuple(r) for r in conn.execute('PRAGMA table_info("'+table+'")')]
    case.assertEqual(columns, old_columns + [
        (len(old_columns), 'owner_ref', 'TEXT', 1, "'legacy'", 0),
        (len(old_columns) + 1, 'scope', 'TEXT', 1, "'shared'", 0),
    ] + ([(len(old_columns) + 2, 'request_digest', 'TEXT', 0, None, 0)] if digest else []))
    case.assertEqual([tuple(r) for r in conn.execute('PRAGMA foreign_key_list("'+table+'")')], old_fks)
    case.assertEqual([tuple(r) for r in conn.execute('SELECT * FROM "'+table+'"')],
                     [tuple(r) + ('legacy', 'shared') + ((None,) if digest else ()) for r in old_rows])


def assert_v17_context_upgrade(case, conn, table, old_sql, old_rows):
    """Keep the published fixture import while checking the registered target.

    The original name describes the scope introduction; current Store also
    applies the v20 request-digest delta. Do not infer a target from column
    presence or mask schema differences. Reuse the exact DDL/rows/FK checks.
    """
    version = int(conn.execute(
        "SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
    case.assertEqual(version, contracts.SCHEMA_VERSION)
    return assert_context_upgrade(case, conn, table, old_sql, old_rows, version)


def source_v18_sql(old_sql):
    """Expected v18 DDL delta only; all historical columns/constraints remain."""
    with closing(sqlite3.connect(':memory:')) as expected, expected:
        expected.execute(old_sql)
        for column in ('snapshot_hash', 'last_confirmed_at', 'last_confirmed_attempt_id'):
            expected.execute('ALTER TABLE source_events ADD COLUMN '+column+' TEXT')
        return expected.execute("SELECT sql FROM sqlite_master WHERE name='source_events'").fetchone()[0]


class IntegrationMigrations(unittest.TestCase):
    def seed_v18(self, db, blob_dir=None):
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.row_factory = sqlite3.Row
            for version, path in MIGRATIONS:
                if version <= 18:
                    conn.executescript(path.read_text())
            conn.execute("INSERT INTO schema_meta VALUES ('schema_version','18')")
            conn.execute("INSERT INTO schema_meta VALUES ('sentinel','preserved')")
            now = datetime(2026, 10, 7, tzinfo=timezone.utc)
            tasks.record_task(conn, {"title": "old task", "request_key": "task-old"}, now)
            waiting.record_waiting(conn, {"subject": "old waiting", "request_key": "waiting-old"}, now)
            events.record_event(conn, {"title": "old event", "starts_at": "2026-10-08T01:00:00+00:00",
                "ends_at": "2026-10-08T02:00:00+00:00", "request_key": "event-old"}, now)
            # Historical v18 rows have no v20 request commitment. A failed Store
            # migration does not make current digest-requiring APIs valid here.
            conn.execute("INSERT INTO context_items VALUES ('context-v18','old',NULL,"
                         "'old scoped context','active','medium',NULL,'fixture',NULL,1,"
                         "'created','updated','fixture','private')")
            conn.execute("INSERT INTO context_events VALUES (1,'context-v18','create',"
                         "'old scoped context','active','context-old',1,'created','fixture','private')")
            if blob_dir is None:
                conn.execute("INSERT INTO blobs VALUES ('fixture','text/plain',1,'today')")
            else:
                data = b'synthetic historical18 blob\x00\xff\n'
                sha = hashlib.sha256(data).hexdigest()
                blob_dir.mkdir(parents=True)
                (blob_dir / sha).write_bytes(data)
                conn.execute("INSERT INTO blobs VALUES (?, 'application/octet-stream', ?, 'today')",
                             (sha, len(data)))
            definitions = dict(conn.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"))
            rows = {t: [tuple(r) for r in conn.execute('SELECT * FROM "'+t+'"')]
                    for t in definitions if t != 'schema_meta'}
        return definitions, rows

    def logical_state(self, conn):
        """All schema objects and all values, independent of physical row order."""
        ddl = conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                           "ORDER BY type,name").fetchall()
        tables = [r[1] for r in ddl if r[0] == 'table']
        rows = {t: sorted((tuple(r) for r in conn.execute('SELECT * FROM "'+t+'"')),
                          key=repr) for t in tables}
        return [tuple(r) for r in ddl], rows

    def assert_healthy(self, conn):
        self.assertEqual([tuple(r) for r in conn.execute('PRAGMA integrity_check')], [('ok',)])
        self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])

    def assert_blobs(self, conn, blob_dir):
        refs = conn.execute('SELECT sha256,bytes FROM blobs').fetchall()
        self.assertEqual(len(refs), 1)
        for sha, size in refs:
            data = (blob_dir / sha).read_bytes()
            self.assertEqual(data, b'synthetic historical18 blob\x00\xff\n')
            self.assertEqual(len(data), size)
            self.assertEqual(hashlib.sha256(data).hexdigest(), sha)

    def assert_v18_preserved_at_current(self, conn, definitions, rows):
        self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE "
                                      "key='schema_version'").fetchone()[0],
                         str(contracts.SCHEMA_VERSION))
        self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE "
                                      "key='sentinel'").fetchone()[0], 'preserved')
        for table, sql in definitions.items():
            with self.subTest(table=table):
                expected_rows = rows.get(table)
                if table == 'context_events':
                    # The only historical-table delta in the source41 registry.
                    # Fail closed on future deltas until explicitly reviewed.
                    with closing(sqlite3.connect(':memory:')) as expected, expected:
                        expected.execute(sql)
                        expected.execute("ALTER TABLE context_events ADD COLUMN request_digest TEXT "
                                         "CHECK (request_digest IS NULL OR (length(request_digest) = 64 "
                                         "AND request_digest NOT GLOB '*[^0-9a-f]*'))")
                        sql = expected.execute("SELECT sql FROM sqlite_master WHERE "
                                               "name='context_events'").fetchone()[0]
                    expected_rows = [r + (None,) for r in expected_rows]
                actual = conn.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0]
                self.assertEqual(' '.join(actual.split()), ' '.join(sql.split()))
                if expected_rows is not None:
                    self.assertEqual(sorted((tuple(r) for r in conn.execute('SELECT * FROM "'+table+'"')), key=repr),
                                     sorted(expected_rows, key=repr))
        self.assert_healthy(conn)

    def test_populated_v18_full_registry_reopen_preserves_values_and_blob(self):
        # Source baseline main90d1adc / schema41. Follow the explicit current
        # contract and real registry; never patch the target to a fixed 41/42.
        self.assertEqual([v for v, _ in MIGRATIONS], list(range(1, contracts.SCHEMA_VERSION + 1)))
        with tempfile.TemporaryDirectory() as td:
            db, blobs = Path(td)/'candidate.db', Path(td)/'blobs'
            definitions, rows = self.seed_v18(db, blobs)
            with closing(sqlite3.connect(db)) as conn:
                old_ddl, old_rows = self.logical_state(conn)
            with Store(db, blobs) as st:
                self.assert_v18_preserved_at_current(st.conn, definitions, rows)
                self.assert_blobs(st.conn, blobs)
                upgraded = self.logical_state(st.conn)
                # Include metadata rows and non-table objects in preservation.
                self.assertEqual(upgraded[1]['schema_meta'], sorted(
                    [(key, str(contracts.SCHEMA_VERSION) if key == 'schema_version' else value)
                     for key, value in old_rows['schema_meta']], key=repr))
                objects = {r[:3]: r for r in upgraded[0]}
                for obj in old_ddl:
                    if obj[:2] != ('table', 'context_events'):
                        self.assertEqual(objects[obj[:3]], obj)
            with Store(db, blobs) as st:
                self.assertEqual(self.logical_state(st.conn), upgraded)
                self.assert_v18_preserved_at_current(st.conn, definitions, rows)
                self.assert_blobs(st.conn, blobs)

    def test_v42_late_collision_rolls_back_entire_v18_chain(self):
        with tempfile.TemporaryDirectory() as td:
            db, blobs = Path(td)/'candidate.db', Path(td)/'blobs'
            self.seed_v18(db, blobs)
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute('CREATE TABLE ui26_profile_turns (sentinel TEXT)')
                conn.execute("INSERT INTO ui26_profile_turns VALUES ('keep')")
                original = self.logical_state(conn)
            with self.assertRaisesRegex(sqlite3.OperationalError,
                                        'table ui26_profile_turns already exists'):
                Store(db, blobs)
            with closing(sqlite3.connect(db)) as conn, conn:
                self.assertEqual(self.logical_state(conn), original)
                self.assert_healthy(conn)
                self.assert_blobs(conn, blobs)
                conn.execute('DROP TABLE ui26_profile_turns')
            with Store(db, blobs) as st:
                self.assertEqual(st.conn.execute("SELECT value FROM schema_meta "
                    "WHERE key='schema_version'").fetchone()[0], '42')
                self.assert_blobs(st.conn, blobs)

    def test_late_chain_failure_snapshot_restore_and_old_contract(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db, blobs = root/'candidate.db', root/'blobs'
            self.seed_v18(db, blobs)
            # Real v41 CREATE TABLE collides only after actual v19..v40 SQL.
            collision = 'finance_initial_import_receipts'
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute('CREATE TABLE '+collision+' (sentinel TEXT)')
                conn.execute('INSERT INTO '+collision+" VALUES ('late-collision')")
                original = self.logical_state(conn)
            snapshot_dir = root/'original18-snapshot'
            # backup.snapshot records the supported contract in its manifest;
            # select the historical contract for this offline historical seed.
            with historical_store_version(18):
                manifest = backup.snapshot(db, blobs, snapshot_dir)
            self.assertEqual(manifest['schema_version'], 18)
            snapshot_bytes = (snapshot_dir/backup.DB_FILENAME).read_bytes()
            trace = []
            real_connect = store_module._connect

            def traced_connect(*args, **kwargs):
                conn = real_connect(*args, **kwargs)
                conn.set_trace_callback(trace.append)
                return conn

            with patch.object(store_module, '_connect', traced_connect):
                with self.assertRaisesRegex(sqlite3.OperationalError,
                                            'table finance_initial_import_receipts already exists'):
                    Store(db, blobs)
            statements = '\n'.join(trace)
            for marker in ('CREATE TABLE cases', 'ALTER TABLE context_events',
                           'CREATE TABLE schedule_native_admissions',
                           'CREATE TRIGGER schedule_admission_no_replace', 'ROLLBACK'):
                self.assertIn(marker, statements)
            # SQLite rejects the colliding v41 statement during preparation,
            # before trace_callback; the exact exception above identifies it.
            with closing(sqlite3.connect(db)) as conn, conn:
                # Exact whole schema equality proves no intermediate tables,
                # triggers, indexes or request_digest survived the rollback.
                self.assertEqual(self.logical_state(conn), original)
                self.assert_healthy(conn)
                self.assert_blobs(conn, blobs)
            # Preserve the failed candidate independently; restore NEVER targets
            # it or the original snapshot. All files are temporary synthetic data.
            with historical_store_version(18):
                backup.snapshot(db, blobs, root/'failed-candidate')
            restored_db, restored_blobs = root/'restored.db', root/'restored-blobs'
            self.assertTrue(backup.restore(snapshot_dir, restored_db, restored_blobs))
            for path in (db, root/'failed-candidate'/backup.DB_FILENAME, restored_db):
                with closing(sqlite3.connect(path)) as conn, conn:
                    self.assertEqual(self.logical_state(conn), original)
                    self.assert_healthy(conn)
            # Compatibility SIMULATION: current Store with real registry capped
            # at18 and contract18. This does not execute the installed old binary.
            with historical_store_version(18):
                reader = open_reader(restored_db)
                try:
                    self.assertEqual(self.logical_state(reader), original)
                finally:
                    reader.close()
                with Store(restored_db, restored_blobs) as st:
                    self.assertEqual(self.logical_state(st.conn), original)
                    self.assert_blobs(st.conn, restored_blobs)
            self.assertEqual((snapshot_dir/backup.DB_FILENAME).read_bytes(), snapshot_bytes)
            # A separate successful candidate proves old-version rejection of
            # an actually migrated DB, without erasing the failed candidate.
            newer_db, newer_blobs = root/'newer.db', root/'newer-blobs'
            self.seed_v18(newer_db, newer_blobs)
            with Store(newer_db, newer_blobs) as st:
                newer = self.logical_state(st.conn)
            newer_bytes = newer_db.read_bytes()
            with historical_store_version(18):
                for opener in (lambda: open_reader(newer_db), lambda: Store(newer_db, newer_blobs)):
                    with self.assertRaisesRegex(SchemaError, 'newer than supported 18'):
                        opener()
            self.assertEqual(newer_db.read_bytes(), newer_bytes)
            with closing(sqlite3.connect(newer_db)) as conn, conn:
                self.assertEqual(self.logical_state(conn), newer)

    def test_v18_to_v19_preserves_all_tables_rows_and_foreign_keys(self):
        with historical_store_version(19), tempfile.TemporaryDirectory() as td:
            self.assertEqual(contracts.SCHEMA_VERSION, 19)
            db = Path(td)/'db'
            definitions, rows = self.seed_v18(db)
            with Store(db, Path(td)/'blobs') as st:
                self.assertEqual(st.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '19')
                for table, sql in definitions.items():
                    self.assertEqual(st.conn.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0], sql)
                    if table != 'schema_meta':
                        self.assertEqual([tuple(r) for r in st.conn.execute('SELECT * FROM "'+table+'"')], rows[table])
                self.assertEqual(st.conn.execute("SELECT value FROM schema_meta WHERE key='sentinel'").fetchone()[0], 'preserved')
                for table in ('cases', 'case_relations', 'case_events', 'interpretation_receipts'):
                    self.assertEqual(st.conn.execute('SELECT count(*) FROM '+table).fetchone()[0], 0)
                self.assertEqual(st.conn.execute('PRAGMA foreign_key_check').fetchall(), [])
                self.assertEqual(st.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            with Store(db, Path(td)/'blobs') as reopened:
                self.assertEqual(reopened.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_failed_v19_migration_rolls_back_prior_ddl_and_preserves_v18(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td)/'db'
            definitions, rows = self.seed_v18(db)
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute('CREATE TABLE interpretation_receipts(sentinel TEXT)')
                conn.execute("INSERT INTO interpretation_receipts VALUES ('collision-fixture')")
            with self.assertRaises(sqlite3.OperationalError):
                Store(db, Path(td)/'blobs')
            with closing(sqlite3.connect(db)) as conn, conn:
                self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '18')
                for table in ('cases', 'case_relations', 'case_events'):
                    self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name=?", (table,)).fetchone())
                for table, old in rows.items():
                    self.assertEqual(conn.execute('SELECT * FROM "'+table+'"').fetchall(), old)
                self.assertEqual(conn.execute('SELECT * FROM interpretation_receipts').fetchall(), [('collision-fixture',)])

    def test_v18_supported_reader_and_writer_refuse_v19_without_writes(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td)/'db'
            with historical_store_version(19), Store(db, Path(td)/'blobs') as st:
                self.assertEqual(st.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '19')
            before = db.read_bytes()
            with patch.object(contracts, 'SCHEMA_VERSION', 18):
                with self.assertRaises(SchemaError):
                    open_reader(db)
                with self.assertRaises(SchemaError):
                    Store(db, Path(td)/'blobs')
            self.assertEqual(db.read_bytes(), before)
            with closing(sqlite3.connect(db)) as conn, conn:
                self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '19')

    def test_zero_and_existing_baselines(self):
        # Both the exact historical scope DDL and the current registry upgrade
        # remain covered. Do not label current Store as a v18 runtime.
        with historical_store_version(18):
            self.check_zero_and_existing_baselines(18)
        self.assertEqual(MIGRATIONS[-1][0], contracts.SCHEMA_VERSION)
        self.check_zero_and_existing_baselines(contracts.SCHEMA_VERSION)

    def check_zero_and_existing_baselines(self, target_version):
        for baseline in (0, 8, 9):
            with self.subTest(baseline=baseline, target=target_version), tempfile.TemporaryDirectory() as td:
                db = Path(td) / 'core.db'
                definitions, rows = {}, {}
                if baseline:
                    with closing(sqlite3.connect(db)) as conn, conn:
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
                            assert_context_upgrade(self, st.conn, table, sql, rows[table], target_version)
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
