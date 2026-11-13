"""Synthetic extraction-history recovery. SQLite does not prove PG locks."""
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from attendance import pipeline
from test_pipeline_liveness import LocalSQL


def payload(code):
    return dict(is_attendance_table=True, rows=[dict(attendance_code=code, tutorial_group='03',
                activity_type='Tutorial', confidence=1)])


class Vision:
    def __init__(self, code='ABCDE'):
        self.calls = 0
        self.code = code

    def extract(self, *args):
        self.calls += 1
        return payload(self.code), dict(model='synthetic', usage={'calls': 1})


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.conn = LocalSQL()
        self.addCleanup(self.conn.db.close)
        self.conn.db.create_function('now', 0, lambda: 'fixture-clock')
        self.conn.db.create_function('octet_length', 1, lambda value: len(value.encode()) if value is not None else None)
        self.conn.db.executescript('''
            ALTER TABLE attendance_assets ADD COLUMN mime TEXT DEFAULT 'image/png';
            ALTER TABLE attendance_assets ADD COLUMN bytes BLOB;
            ALTER TABLE attendance_assets ADD COLUMN week_hint_source TEXT DEFAULT 'post_title';
            ALTER TABLE attendance_assets ADD COLUMN heading_text TEXT;
            ALTER TABLE attendance_assets ADD COLUMN locator TEXT DEFAULT 'image';
            ALTER TABLE attendance_assets ADD COLUMN doc_position INT;
            ALTER TABLE attendance_assets ADD COLUMN extraction_error TEXT;
            ALTER TABLE attendance_assets ADD COLUMN extracted_at TEXT;
            CREATE TABLE attendance_extraction_runs(id INTEGER PRIMARY KEY, asset_id INT,attempt INT,
                model TEXT,response_id TEXT,outcome TEXT,usage TEXT,raw_output TEXT,notes TEXT);
            CREATE UNIQUE INDEX code_key ON attendance_codes(teaching_period,course_code,week,activity_type,tutorial_group);
        ''')
        for name in ['tutorial_group_raw','class_date','class_time','source_asset_url','source_modified_at',
                     'raw_extraction_json','validation_notes','previous_code','extracted_at','updated_at']:
            self.conn.db.execute(f'ALTER TABLE attendance_codes ADD COLUMN {name} TEXT')
        original = self.conn.execute
        self.conn.execute = lambda sql, args=(): original(sql.replace('raw_output::text','raw_output'), args)
        self.conn.execute("INSERT INTO attendance_assets(id,bytes,sha256,source_kind,extraction_status,attempts) VALUES(1,?,?,'moodle_image','pending',2)",
                          (b'A', hashlib.sha256(b'A').hexdigest()))
        self.vision = Vision()
        self.assertEqual(self.extract(self.vision), 'extracted')
        self.assertEqual(self.asset()['attempts'], 3)

    def asset(self):
        return self.conn.execute(pipeline.ASSET_SELECT + ' WHERE a.id=1').fetchone()

    def extract(self, vision):
        return pipeline.extract_asset(self.conn, self.asset(), vision, [], 'S2 2026')

    def reactivate(self):
        self.conn.execute("UPDATE attendance_assets SET extraction_status='pending' WHERE id=1")

    def test_returning_A_rebinds_fact_overwritten_by_extracted_B_without_calls(self):
        originals = self.conn.execute('SELECT * FROM attendance_extraction_runs').fetchall()
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE id=1")
        self.conn.execute("INSERT INTO attendance_assets(id,bytes,sha256,source_kind,extraction_status) VALUES(2,?,?,'moodle_image','pending')",
                          (b'B', hashlib.sha256(b'B').hexdigest()))
        b = self.conn.execute(pipeline.ASSET_SELECT + ' WHERE a.id=2').fetchone()
        pipeline.extract_asset(self.conn, b, Vision('BBBBB'), [], 'S2 2026')
        self.assertEqual(self.conn.execute('SELECT attendance_code FROM attendance_codes').fetchone()['attendance_code'], 'BBBBB')
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE id=2")
        self.reactivate()
        with patch.object(self.vision, 'extract', side_effect=AssertionError('extra provider call')):
            self.assertEqual(self.extract(self.vision), 'extracted')
        row = self.conn.execute('SELECT * FROM attendance_codes').fetchone()
        self.assertEqual((row['source_asset_id'], row['attendance_code']), (1, 'ABCDE'))
        self.assertEqual(self.asset()['attempts'], 3)
        self.assertEqual(self.vision.calls, 1)
        self.assertEqual(self.conn.execute('SELECT * FROM attendance_extraction_runs ORDER BY id').fetchall()[:len(originals)], originals)
        reused = self.conn.execute("SELECT * FROM attendance_extraction_runs WHERE outcome='revalidated_extraction'").fetchone()
        self.assertEqual(json.loads(reused['usage']), None)
        self.assertEqual(reused['attempt'], 3)

    def test_rejects_changed_course_week_heading_and_calendar_context(self):
        self.reactivate()
        original = self.asset()
        for column, value in [('course_code','OTHER'),('week_hint',2),('heading_text','Week 2')]:
            with self.subTest(column=column):
                self.conn.execute(f'UPDATE attendance_assets SET {column}=? WHERE id=1', (value,))
                with patch.object(self.vision,'extract',side_effect=AssertionError('extra call')):
                    self.assertEqual(self.extract(self.vision),'failed')
                self.conn.execute(f'UPDATE attendance_assets SET {column}=?,extraction_status=\'pending\' WHERE id=1', (original[column],))
        record = self.conn.execute("SELECT raw_output FROM attendance_extraction_runs WHERE outcome='validated_extraction'").fetchone()
        proof = json.loads(record['raw_output']);proof['context']['calendar'] = ['invalid-calendar']
        self.conn.execute("UPDATE attendance_extraction_runs SET raw_output=? WHERE outcome='validated_extraction'", (json.dumps(proof),))
        self.assertEqual(self.extract(self.vision),'failed')
        self.assertEqual(self.vision.calls,1)

    def test_explicit_missing_group_retry_keeps_existing_read_budget(self):
        self.conn.execute("INSERT INTO attendance_assets(id,bytes,sha256,source_kind,extraction_status) VALUES(4,?,?,'moodle_image','pending')",
                          (b'D', hashlib.sha256(b'D').hexdigest()))
        reader = Vision()
        def selected():
            return self.conn.execute(pipeline.ASSET_SELECT + ' WHERE a.id=4').fetchone()
        pipeline.extract_asset(self.conn, selected(), reader, [], 'S2 2026')
        pipeline.extract_asset(self.conn, selected(), reader, [], 'S2 2026', force_retry=True)
        self.assertEqual((reader.calls, selected()['attempts']), (2, 2))

    def test_consensus_history_revalidates_without_new_reads(self):
        self.conn.execute("INSERT INTO attendance_assets(id,bytes,sha256,source_kind,extraction_status,attempts) VALUES(3,?,?,'docx_image','pending',7)",
                          (b'C', hashlib.sha256(b'C').hexdigest()))
        first, second = Vision(), Vision()
        class Consensus:
            readers = [first, second]
            tiebreaker = first
        def selected():
            return self.conn.execute(pipeline.ASSET_SELECT + ' WHERE a.id=3').fetchone()
        self.assertEqual(pipeline.extract_asset(self.conn, selected(), Consensus(), [], 'S2 2026'), 'extracted')
        self.conn.execute("UPDATE attendance_assets SET extraction_status='pending' WHERE id=3")
        self.assertEqual(pipeline.extract_asset(self.conn, selected(), Consensus(), [], 'S2 2026'), 'extracted')
        self.assertEqual((first.calls, second.calls), (1, 1))
        self.assertEqual(selected()['attempts'], 9)

    def test_missing_or_invalid_proof_does_not_reset_budget(self):
        for raw in [None,'{}','{"context":null}','{"reads":false}']:
            with self.subTest(raw=raw):
                self.reactivate()
                self.conn.execute("UPDATE attendance_extraction_runs SET raw_output=? WHERE outcome='validated_extraction'", (raw,))
                self.assertEqual(self.extract(self.vision),'failed')
                self.assertEqual(self.asset()['attempts'],3)
        self.assertEqual(self.vision.calls,1)

    def test_changed_bytes_and_context_revocation_during_revalidation(self):
        self.reactivate()
        self.conn.execute('UPDATE attendance_assets SET bytes=? WHERE id=1', (b'changed',))
        self.assertEqual(self.extract(self.vision), 'failed')
        self.conn.execute("UPDATE attendance_assets SET bytes=?,extraction_status='pending' WHERE id=1", (b'A',))
        validate = pipeline.validate_extraction
        def changed_context(payload, **kwargs):
            result = validate(payload, **kwargs)
            self.conn.execute('UPDATE attendance_assets SET week_hint=2 WHERE id=1')
            return result
        with patch.object(pipeline, 'validate_extraction', side_effect=changed_context):
            self.assertEqual(self.extract(self.vision), 'pending')
        self.assertEqual(self.vision.calls, 1)
        self.assertEqual(self.asset()['attempts'], 3)

    def test_revalidation_and_currentness_fence_reject_invalid_or_revoked_result(self):
        self.reactivate()
        with patch.object(pipeline,'validate_extraction',return_value=pipeline.Validation([],[],structural_error='invalid current context')):
            self.assertEqual(self.extract(self.vision),'failed')
        self.reactivate()
        fence = pipeline._source_is_current
        def revoked(conn, asset):
            conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE id=1")
            return fence(conn, asset)
        with patch.object(pipeline,'_source_is_current',side_effect=revoked):
            self.assertEqual(self.extract(self.vision),'superseded')
        self.assertEqual(self.asset()['extraction_status'],'superseded')
        self.assertEqual(self.vision.calls,1)


if __name__=='__main__':
    unittest.main()
