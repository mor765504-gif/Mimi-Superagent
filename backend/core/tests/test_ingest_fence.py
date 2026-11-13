from core.tests.authority_fixture import trusted_tools
"""Content confirmations and source ordering, exclusively synthetic SQLite data."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assisthub_core import contracts as c, projections
from assisthub_core.store import Store, MIGRATIONS, _apply_migrations, _split_sql_statements, open_reader
from assisthub_core.tools.registry import _latest_moodle_assignments, _latest_google_rows, ToolContext

EARLY = '2026-10-03T00:00:00Z'
LATE = '2026-10-03T00:02:00Z'


def envelope(text, at=EARLY, attempt='1', *, kind='moodle_object', snapshot=True):
    payload = {'text': text, 'observed_at': at, 'attempt_id': attempt}
    if snapshot:
        payload['snapshot_hash'] = c.content_hash({'text': text})
    return c.make_envelope('moodle', 'synthetic', kind, payload, at)


class IngestFenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root/'db', self.root/'blobs')
        self.addCleanup(self.store.close)

    def latest(self):
        return self.store.conn.execute('SELECT * FROM source_event_latest').fetchone()

    def test_content_duplicate_records_confirmation_without_business_version(self):
        a, b = envelope('same'), envelope('same', LATE, '2')
        self.store.ingest(a)
        receipt = self.store.ingest(b)
        self.assertEqual(receipt['status'], 'duplicate')
        self.assertEqual(receipt['content_hash'], b['content_hash'])
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM source_events').fetchone()[0], 1)
        row = self.latest()
        self.assertEqual(row['version'], 1)
        self.assertEqual(row['last_confirmed_at'], '2026-10-03T00:02:00.000000+00:00')
        self.assertEqual(row['last_confirmed_attempt_id'], '2')
        obs = self.store.conn.execute('SELECT observed_at,attempt_id FROM source_observations ORDER BY rowid').fetchall()
        self.assertEqual([r['attempt_id'] for r in obs], ['1', '2'])
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 0)
        self.assertEqual(json.loads(row['payload_json']), a['payload'])

    def test_late_old_content_saved_but_not_latest_and_spool_released(self):
        self.store.ingest(envelope('new', LATE, '2'))
        r = self.store.ingest(envelope('old'))
        self.assertIn(r['status'], c.SPOOL_RELEASABLE)
        self.assertEqual(r['detail'], 'stale_attempt')
        self.assertEqual(json.loads(self.latest()['payload_json'])['text'], 'new')
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM source_events').fetchone()[0], 2)

    def test_equal_time_duplicate_records_latest_attempt_without_version(self):
        self.store.ingest(envelope('same', EARLY, '1'))
        self.assertEqual(self.store.ingest(envelope('same', EARLY, '2'))['status'], 'duplicate')
        self.assertEqual(self.latest()['last_confirmed_attempt_id'], '2')
        self.assertEqual(self.latest()['version'], 1)

    def test_bad_attempt_metadata_is_rejected_before_sql(self):
        e = envelope('same')
        e['payload']['attempt_id'] = {'untrusted':'object'}
        e['content_hash'] = c.content_hash(e['payload'])
        self.assertEqual(self.store.ingest(e)['status'], 'rejected')
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM source_events').fetchone()[0], 0)

    def test_old_duplicate_does_not_regress_confirmation(self):
        self.store.ingest(envelope('same', LATE, '2'))
        r = self.store.ingest(envelope('same'))
        self.assertEqual((r['status'], r['detail']), ('duplicate', 'stale_attempt'))
        self.assertEqual(self.latest()['last_confirmed_attempt_id'], '2')

    def test_reconfirmation_of_previous_content_can_become_current(self):
        self.store.ingest(envelope('A'))
        self.store.ingest(envelope('B', '2026-10-03T00:01:00Z', '2'))
        self.assertEqual(self.store.ingest(envelope('A', LATE, '3'))['status'], 'duplicate')
        self.assertEqual(json.loads(self.latest()['payload_json'])['text'], 'A')
        self.assertEqual(self.latest()['version'], 1)

    def test_equal_observed_time_uses_business_version(self):
        self.store.ingest(envelope('first', EARLY, '10'))
        self.store.ingest(envelope('second', EARLY, '2'))
        self.assertEqual(self.latest()['version'], 2)

    def test_offsets_compare_as_instants(self):
        self.store.ingest(envelope('new', '2026-10-03T08:02:00+08:00'))
        self.assertEqual(self.store.ingest(envelope('old', '2026-10-03T00:01:00Z'))['detail'], 'stale_attempt')
        self.assertEqual(json.loads(self.latest()['payload_json'])['text'], 'new')

    def test_full_envelope_hash_still_required(self):
        e = envelope('same')
        e['payload']['text'] = 'tampered'
        self.assertEqual(self.store.ingest(e)['status'], 'rejected')
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM source_events').fetchone()[0], 0)

    def test_invalid_snapshot_declaration_rejected(self):
        e = envelope('same')
        e['payload']['snapshot_hash'] = 'invalid'
        e['content_hash'] = c.content_hash(e['payload'])
        self.assertEqual(self.store.ingest(e)['status'], 'rejected')

    def test_legacy_without_payload_observation_still_uses_arrival_version(self):
        for text, at in [('new', LATE), ('old', EARLY)]:
            self.store.ingest(c.make_envelope('moodle', 'synthetic', 'assignment', {'title':text}, at))
        self.assertEqual(self.latest()['version'], 2)
        self.assertEqual(projections._latest_assignments(self.store.conn)[0][1]['title'], 'old')

    def test_no_snapshot_hash_keeps_full_payload_deduplication(self):
        self.store.ingest(envelope('same', snapshot=False))
        self.assertEqual(self.store.ingest(envelope('same', LATE, '2', snapshot=False))['status'], 'conflict')

    def test_assignment_projection_and_brief_use_fenced_latest(self):
        for title, at in [('new', LATE), ('old', EARLY)]:
            e = c.make_envelope('moodle', 'assignment-id', 'assignment',
                                {'title': title, 'observed_at': at}, at)
            self.store.ingest(e)
        self.assertEqual(projections._latest_assignments(self.store.conn)[0][1]['title'], 'new')
        self.assertEqual(_latest_moodle_assignments(self.store.conn)[0][0]['title'], 'new')
        self.store.command('sync_source_tasks', {})
        self.assertEqual(self.store.conn.execute('SELECT title FROM tasks').fetchone()[0], 'new')

    def test_other_core_readers_respect_optin_observation_fence(self):
        for source, kind in [('attendance','attendance_code'), ('gmail','email_extract'), ('gmail','email')]:
            for text, at in [('new', LATE), ('old', EARLY)]:
                payload = {'text':text, 'observed_at':at, 'snapshot_hash':c.content_hash({'text':text})}
                self.store.ingest(c.make_envelope(source,kind,kind,payload,at))
        self.assertEqual(projections._latest_attendance_codes(self.store.conn)[0][1]['text'], 'new')
        self.assertEqual(projections._latest_extracts(self.store.conn)[0][1]['text'], 'new')
        ctx = ToolContext(lambda:open_reader(self.store.db_path), {}, **trusted_tools())
        rows = _latest_google_rows(ctx)
        self.assertEqual(rows['email'][0][0]['text'], 'new')
        self.assertEqual(rows['email_extract'][0][0]['text'], 'new')

    def test_receipts_and_observations_roll_back_together(self):
        self.store.ingest(envelope('same'))
        self.store.conn.execute("CREATE TRIGGER fail_observation BEFORE INSERT ON source_observations BEGIN SELECT RAISE(ABORT, 'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.ingest(envelope('same', LATE, '2'))
        self.assertEqual(self.latest()['last_confirmed_attempt_id'], '1')
        self.assertEqual(self.store.conn.execute('SELECT COUNT(*) FROM receipts').fetchone()[0], 1)


class FenceMigrationTests(unittest.TestCase):
    def test_v17_rows_are_fenced_after_upgrade_and_duplicate_confirmation(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td)/'db'
            with sqlite3.connect(db) as conn:
                for v, path in MIGRATIONS:
                    if v <= 17:
                        conn.executescript(path.read_text())
                conn.execute("INSERT INTO schema_meta VALUES ('schema_version','17')")
                for version, text, at in [(1, 'new', LATE), (2, 'old', EARLY)]:
                    e = envelope(text, at)
                    conn.execute('INSERT INTO source_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                                 (version, e['idempotency_key'], version, 'moodle', 'synthetic', e['kind'],
                                  e['content_hash'], None, at, at, c.canonical_json(e['payload']), '[]'))
            with Store(db, Path(td)/'blobs') as st:
                self.assertEqual(st.conn.execute('SELECT version FROM source_event_latest').fetchone()[0], 1)
                self.assertEqual(st.ingest(envelope('new', LATE, '3'))['status'], 'duplicate')
                self.assertEqual(st.conn.execute('SELECT COUNT(*) FROM source_events').fetchone()[0], 2)
                self.assertEqual(st.conn.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_failed_v18_migration_is_atomic(self):
        with sqlite3.connect(':memory:') as conn:
            conn.isolation_level = None
            for v, path in MIGRATIONS:
                if v <= 17:
                    conn.executescript(path.read_text())
            conn.execute("INSERT INTO schema_meta VALUES ('schema_version','17')")
            before = conn.execute('SELECT name,sql FROM sqlite_master ORDER BY name').fetchall()
            paths = [(v,p) for v,p in MIGRATIONS if v == 18]
            self.assertEqual(len(paths), 1)
            with patch('assisthub_core.store._split_sql_statements', side_effect=lambda sql:
                       _split_sql_statements(sql) + ['INSERT INTO nonexistent VALUES(1)']):
                with self.assertRaises(sqlite3.OperationalError):
                    _apply_migrations(conn, paths)
            self.assertEqual(conn.execute('SELECT name,sql FROM sqlite_master ORDER BY name').fetchall(), before)
            self.assertFalse(conn.in_transaction)
