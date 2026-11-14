"""Offline SQL fixtures. FOR UPDATE is removed for SQLite, so locking is NOT tested."""
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from contextlib import nullcontext
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attendance import pipeline
from attendance.query import compute_course_view
from attendance.validate import Validation


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return next(iter(self.rows), None)

    def fetchall(self):
        return self.rows


class LocalSQL:
    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.statements = []
        self.db.executescript('''
            CREATE TABLE attendance_posts(id INTEGER PRIMARY KEY, teaching_period TEXT, post_url TEXT, title TEXT);
            INSERT INTO attendance_posts VALUES(1,'S2 2026','fixture','Synthetic');
            CREATE TABLE attendance_assets(id INTEGER PRIMARY KEY, post_id INT DEFAULT 1, parent_asset_id INT,
                teaching_period TEXT DEFAULT 'S2 2026', course_code TEXT DEFAULT 'TEST', week_hint INT DEFAULT 1,
                source_kind TEXT DEFAULT 'moodle_text', source_url TEXT DEFAULT 'fixture', sha256 TEXT DEFAULT 'A',
                extraction_status TEXT DEFAULT 'extracted', fetch_status TEXT DEFAULT 'fetched', attempts INT DEFAULT 0);
            CREATE TABLE attendance_codes(id INTEGER PRIMARY KEY, teaching_period TEXT DEFAULT 'S2 2026',
                course_code TEXT DEFAULT 'TEST', week INT DEFAULT 1, activity_type TEXT DEFAULT 'Tutorial',
                tutorial_group TEXT DEFAULT '3', status TEXT DEFAULT 'verified', source_kind TEXT DEFAULT 'moodle_text',
                source_post_url TEXT DEFAULT 'fixture', source_asset_id INT, source_asset_sha256 TEXT DEFAULT 'A',
                attendance_code TEXT DEFAULT 'ABCDE', confidence REAL DEFAULT 1);
            CREATE TABLE student_class_map(teaching_period TEXT, course_code TEXT, activity_type TEXT, tutorial_group TEXT);
            INSERT INTO student_class_map VALUES('S2 2026','TEST','Tutorial','3');
            CREATE TABLE attendance_notifications(id INTEGER PRIMARY KEY, dedupe_key TEXT UNIQUE, kind TEXT,
                teaching_period TEXT, course_code TEXT, week INT, message TEXT, payload TEXT);
        ''')

    def execute(self, sql, args=()):
        self.statements.append((sql, args))
        if 'make_interval' in sql:
            return Rows([])  # Explicitly disable cadence in document fixtures.
        sql = sql.replace('DISTINCT ON (source_url) ', '')
        if '(xmax=0)' in sql:
            old = self.db.execute('SELECT id FROM attendance_assets WHERE source_url=? AND locator=? AND sha256=?',
                                  (args[4], args[5], args[11])).fetchone()
            sql = sql.replace('(xmax=0)', 'FALSE' if old else 'TRUE')
        if 'locator<>ALL' in sql:
            locators = args[1]
            sql = sql.replace('locator<>ALL(%s::text[])',
                              'locator NOT IN (' + ','.join('?' for _ in locators) + ')' if locators else '1=1')
            args = (args[0], *locators)
        args = tuple(json.dumps(value) if isinstance(value, list) else value for value in args)
        sql = sql.replace('FOR UPDATE OF a', '').replace('FOR UPDATE OF c', '').replace('FOR UPDATE', '').replace('%s', '?')
        rows = self.db.execute(sql, args).fetchall()
        return Rows([dict(row) for row in rows])

    def transaction(self):
        return nullcontext()


class PipelineLivenessTests(unittest.TestCase):
    def setUp(self):
        self.conn = LocalSQL()
        self.addCleanup(self.conn.db.close)
        self.conn.execute('INSERT INTO attendance_assets(id) VALUES(1)')
        self.conn.execute('INSERT INTO attendance_codes(id,source_asset_id) VALUES(1,1)')
        self.asset = dict(id=2, course_code='TEST', sha256='B', week_hint=1, post_url='fixture')

    def test_skip_coverage_requires_live_matching_support(self):
        self.assertTrue(pipeline._skip_facts(self.conn, self.asset, 'S2 2026')['post_text_has_my_code'])
        for column, value in [('extraction_status', 'superseded'), ('extraction_status', 'pending'),
                              ('fetch_status', 'unreadable'), ('sha256', 'mismatch')]:
            with self.subTest(column=column, value=value):
                self.conn.execute(f'UPDATE attendance_assets SET {column}=? WHERE id=1', (value,))
                self.assertFalse(pipeline._skip_facts(self.conn, self.asset, 'S2 2026')['post_text_has_my_code'])
                self.conn.execute("UPDATE attendance_assets SET extraction_status='extracted',fetch_status='fetched',sha256='A' WHERE id=1")
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM attendance_codes').fetchone()['n'], 1)

    def test_same_image_and_text_require_live_document_container(self):
        self.conn.execute("INSERT INTO attendance_assets(id,source_kind,extraction_status) VALUES(3,'linked_document','container')")
        self.conn.execute('UPDATE attendance_assets SET parent_asset_id=3 WHERE id=1')
        self.asset['sha256'] = 'A'
        self.assertTrue(pipeline._skip_facts(self.conn, self.asset, 'S2 2026')['same_image_read'])
        for status in ['superseded', 'resource_unreadable', 'pending']:
            self.conn.execute('UPDATE attendance_assets SET extraction_status=? WHERE id=3', (status,))
            result = pipeline._skip_facts(self.conn, self.asset, 'S2 2026')
            self.assertFalse(result['same_image_read'])
            self.assertFalse(result['post_text_has_my_code'])

    def test_stale_expected_row_does_not_suppress_bounded_retry(self):
        self.conn.execute("UPDATE attendance_assets SET source_kind='moodle_image',extraction_status='superseded' WHERE id=1")
        self.conn.execute("INSERT INTO attendance_assets(id,source_kind,sha256) VALUES(2,'moodle_image','B')")
        with patch.object(pipeline, 'load_calendar', return_value=[]), patch.object(pipeline, 'extract_asset') as extract:
            result = pipeline.retry_missing_expected_rows(self.conn, object(), 'S2 2026')
        self.assertEqual(result['retried'], 1)
        self.assertEqual(extract.call_args.args[1]['id'], 2)
        self.assertTrue(extract.call_args.kwargs['force_retry'])
        self.conn.execute('UPDATE attendance_assets SET attempts=2 WHERE id=2')
        with patch.object(pipeline, 'load_calendar', return_value=[]):
            self.assertEqual(pipeline.retry_missing_expected_rows(self.conn, object(), 'S2 2026')['retried'], 0)

    def test_late_text_result_cannot_republish_superseded_asset(self):
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE id=1")
        asset = dict(id=1, post_id=1, source_kind='moodle_text', course_code='TEST', sha256='A',
                     week_hint=1, attempts=2, bytes=b'{"text":"fixture"}')
        with patch.object(pipeline, 'parse_post_text', return_value={}), \
                patch.object(pipeline, 'validate_extraction', return_value=Validation([], [])), \
                patch.object(pipeline, '_record_run') as record, patch.object(pipeline, 'write_candidates') as write:
            self.assertEqual(pipeline.extract_asset(self.conn, asset, None, [], 'S2 2026'), 'superseded')
        write.assert_not_called()
        self.assertEqual(record.call_args.args[3], 'source_superseded')
        self.assertEqual(self.conn.execute('SELECT extraction_status FROM attendance_assets WHERE id=1').fetchone()['extraction_status'], 'superseded')

    def test_notification_reads_current_support_and_retains_original_outbox(self):
        def view(*args):
            rows = self.conn.execute(f'''SELECT c.*, ({pipeline._CODE_SUPPORT_LIVE}) IS TRUE AS source_live
                                         FROM attendance_codes c {pipeline._CODE_SUPPORT_JOINS}''').fetchall()
            assets = self.conn.execute("SELECT * FROM attendance_assets WHERE extraction_status<>'superseded'").fetchall()
            course = compute_course_view('TEST', 1, [dict(activity_type='Tutorial', tutorial_group='3')], rows, assets, [], [])
            return dict(week=1, courses=[course])
        # Avoid the unchanged previous_code auxiliary lookup in this small schema.
        self.conn.db.execute('ALTER TABLE attendance_codes ADD COLUMN previous_code TEXT')
        with patch.object(pipeline, 'get_my_attendance_codes', side_effect=view):
            pipeline.emit_notifications(self.conn, 'S2 2026')
            original = self.conn.execute('SELECT * FROM attendance_notifications').fetchall()
            self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE id=1")
            pipeline.emit_notifications(self.conn, 'S2 2026')
            pipeline.emit_notifications(self.conn, 'S2 2026')
        rows = self.conn.execute('SELECT * FROM attendance_notifications ORDER BY id').fetchall()
        self.assertEqual(rows[0], original[0])
        self.assertEqual([row['kind'] for row in rows], ['code_verified', 'action_required'])
        self.assertIsNone(json.loads(rows[-1]['payload'])['attendance_code'])
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM attendance_codes').fetchone()['n'], 1)

    def test_calendar_recovery_does_not_revive_removed_resource(self):
        self.conn.db.executescript("""
            ALTER TABLE attendance_posts ADD COLUMN captured_at INT DEFAULT 20;
            ALTER TABLE attendance_assets ADD COLUMN last_seen_at INT DEFAULT 10;
            ALTER TABLE attendance_assets ADD COLUMN locator TEXT DEFAULT '';
            ALTER TABLE attendance_assets ADD COLUMN extraction_error TEXT;
            INSERT INTO attendance_assets(id,source_kind,sha256,locator,attempts,extraction_status,extraction_error)
                VALUES(4,'moodle_image','C','calendar',2,'superseded','skipped:past_week');
        """)
        with patch.object(pipeline, '_record_run'):
            self.assertEqual(pipeline.requeue_no_longer_past_week(self.conn, 'S2 2026', 1), 0)
            self.conn.execute('UPDATE attendance_assets SET last_seen_at=30 WHERE id=4')
            self.assertEqual(pipeline.requeue_no_longer_past_week(self.conn, 'S2 2026', 1), 1)
        self.assertEqual(self.conn.execute('SELECT attempts FROM attendance_assets WHERE id=4').fetchone()['attempts'], 2)

    def test_identical_code_rebinds_retired_source_id(self):
        from attendance.validate import Candidate
        existing = dict(attendance_code='ABCDE', status='verified', previous_code=None,
                        source_asset_id=1, source_asset_sha256='A', source_live=False)
        class Connection:
            def __init__(self):
                self.inserts = []
            def execute(self, sql, args):
                if 'INSERT INTO attendance_codes' in sql:
                    self.inserts.append(args)
                    return Rows([])
                return Rows([existing])
        conn = Connection()
        candidate = Candidate('TEST', 1, 'Tutorial', '03', '3', None, None, 'ABCDE', 1, 'verified', [], {})
        asset = dict(id=2, teaching_period='S2 2026', source_kind='moodle_text', source_url='fixture', sha256='A')
        with patch.object(pipeline, '_spool_code'):
            pipeline.write_candidates(conn, asset, Validation([candidate], []), {})
        self.assertEqual(len(conn.inserts), 1)
        self.assertEqual(conn.inserts[0][pipeline._CODE_COLUMNS.index('source_asset_id')], 2)

    def test_document_reversion_removal_and_unreadable_parent(self):
        from fixtures_builder import build_docx, tiny_png
        from attendance.documents import DocumentUnreadable
        self.conn.db.executescript("""
            ALTER TABLE attendance_assets ADD COLUMN locator TEXT DEFAULT '';
            ALTER TABLE attendance_assets ADD COLUMN week_hint_source TEXT;
            ALTER TABLE attendance_assets ADD COLUMN heading_text TEXT;
            ALTER TABLE attendance_assets ADD COLUMN doc_position INT;
            ALTER TABLE attendance_assets ADD COLUMN mime TEXT;
            ALTER TABLE attendance_assets ADD COLUMN bytes BLOB;
            ALTER TABLE attendance_assets ADD COLUMN byte_length INT;
            ALTER TABLE attendance_assets ADD COLUMN last_seen_at TEXT;
            CREATE UNIQUE INDEX asset_version ON attendance_assets(source_url,locator,sha256);
            CREATE TABLE attendance_document_checks(teaching_period TEXT,course_code TEXT,document_url TEXT,
                status TEXT,error TEXT,sha256 TEXT,weeks_found TEXT);
            INSERT INTO attendance_assets(id,source_kind,sha256,extraction_status) VALUES(3,'linked_document','','pending');
        """)
        self.conn.db.create_function('now', 0, lambda: 'fixture-clock')
        ids = []
        for number in [1, 2, 1]:
            document = build_docx({1: 'a.png'}, media_bytes={'a.png': tiny_png(number)})
            pipeline.process_linked_documents(self.conn, 'S2 2026', fetcher=lambda url: document, recheck_minutes=0)
            rows = self.conn.execute("SELECT * FROM attendance_assets WHERE parent_asset_id=3 AND extraction_status<>'superseded'").fetchall()
            self.assertEqual(len(rows), 1)
            ids.append(rows[0]['id'])
        self.assertEqual(ids[0], ids[2])
        self.assertNotEqual(ids[0], ids[1])
        self.assertEqual(len(self.conn.execute('SELECT * FROM attendance_assets WHERE parent_asset_id=3').fetchall()), 2)
        pipeline.process_linked_documents(self.conn, 'S2 2026', fetcher=lambda url: build_docx({}), recheck_minutes=0)
        self.assertEqual(self.conn.execute("SELECT * FROM attendance_assets WHERE parent_asset_id=3 AND extraction_status<>'superseded'").fetchall(), [])
        def unreadable(url):
            raise DocumentUnreadable('fixture unreadable')
        pipeline.process_linked_documents(self.conn, 'S2 2026', fetcher=unreadable, recheck_minutes=0)
        self.assertEqual(self.conn.execute('SELECT extraction_status FROM attendance_assets WHERE id=3').fetchone()['extraction_status'], 'resource_unreadable')
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE id=3")
        with patch.object(pipeline, 'fetch_docx', side_effect=AssertionError('unexpected fetch')) as fetch:
            pipeline.process_linked_documents(self.conn, 'S2 2026', fetcher=fetch, recheck_minutes=0)
            fetch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
