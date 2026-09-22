import json
import logging
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from attendance import pipeline  # noqa: E402
from attendance.validate import Candidate, Validation  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
HASH_FIXTURE = REPO / 'moodle' / 'fixtures' / 'hash_fixture.json'

ROW = {'teaching_period': 'S2 2026', 'course_code': 'MGW3681', 'week': 7, 'activity_type': 'Tutorial', 'tutorial_group': '05',
       'tutorial_group_raw': '5', 'class_date': '2026-09-08', 'class_time': '12:00PM', 'attendance_code': 'GK7ZT',
       'confidence': 0.97, 'status': 'verified', 'source_kind': 'docx_image',
       'source_post_url': 'https://learning.monash.edu/mod/forum/discuss.php?d=1',
       'source_asset_url': 'https://docs.google.com/document/d/abc', 'source_asset_sha256': 'ab' * 32,
       'source_modified_at': '2026-09-07T22:00:00+00:00'}
OBSERVED = '2026-09-22T01:02:03+00:00'
# Produced by assisthub-lean-integration adapters/mapping/attendance.py map_attendance_code(ROW, OBSERVED).
EXPECTED = {"contract_version": "1.0", "source": "attendance", "source_event_id": "S2 2026:MGW3681:7:Tutorial:05",
            "idempotency_key": "attendance:S2 2026:MGW3681:7:Tutorial:05", "kind": "attendance_code",
            "content_hash": "sha256:332f611c3d8b306d5a48c07d69e8b84302363d41020c2f1f01e2f71a2624b71b",
            "occurred_at": "2026-09-07T22:00:00+00:00", "observed_at": "2026-09-22T01:02:03+00:00",
            "payload": {"tutorial_group_raw": "5", "class_date": "2026-09-08", "class_time": "12:00PM", "attendance_code": "GK7ZT",
                        "confidence": 0.97, "status": "verified", "source_kind": "docx_image",
                        "source_post_url": "https://learning.monash.edu/mod/forum/discuss.php?d=1",
                        "source_asset_url": "https://docs.google.com/document/d/abc", "source_asset_sha256": "ab" * 32},
            "blob_refs": []}


def spooled(root):
    d = Path(root) / 'attendance'
    return sorted(p for p in d.glob('*.json')) if d.exists() else []


class LeanSpoolWriterTests(unittest.TestCase):
    def test_content_hash_matches_cross_language_fixture(self):
        from attendance import lean_spool
        cases = json.loads(HASH_FIXTURE.read_text('utf-8'))
        self.assertGreaterEqual(len(cases), 8)
        for case in cases:
            self.assertEqual(lean_spool.content_hash(case['payload']), case['expected_hash'])

    def test_mapping_matches_canonical_python_mapping(self):
        from attendance import lean_spool
        self.assertEqual(lean_spool.map_attendance_code(dict(ROW, extra='ignored'), OBSERVED), EXPECTED)

    def test_append_writes_canonical_file_and_dead_letter_dir(self):
        from attendance import lean_spool
        with tempfile.TemporaryDirectory() as root:
            path = lean_spool.append_envelope(root, 'attendance', EXPECTED)
            self.assertRegex(Path(path).name, r'^\d{20}-\d{6}\.json$')
            self.assertEqual(Path(path).read_text('utf-8'), lean_spool.canonical_json(EXPECTED))
            self.assertTrue((Path(root) / 'attendance' / 'dead-letter').is_dir())
            self.assertEqual([p.name for p in (Path(root) / 'attendance').iterdir() if p.suffix == '.tmp'], [])

    def test_invalid_envelope_rejected(self):
        from attendance import lean_spool
        with self.assertRaises(ValueError):
            lean_spool.validate_envelope(dict(EXPECTED, observed_at='2026-09-22T01:02:03'))  # naive


class FakeConn:
    def __init__(self):
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        return self

    def fetchone(self):
        return None  # no existing attendance_codes row -> insert


def run_write():
    cand = Candidate('MGW3681', 7, 'Tutorial', '05', '5', date(2026, 9, 8), '12:00PM', 'GK7ZT', 0.97, 'verified', [], {})
    asset = {'id': 42, 'teaching_period': 'S2 2026', 'source_kind': 'docx_image',
             'post_url': 'https://learning.monash.edu/mod/forum/discuss.php?d=1',
             'source_url': 'https://docs.google.com/document/d/abc', 'sha256': 'ab' * 32,
             'source_modified_at': datetime(2026, 9, 7, 22, 0, tzinfo=timezone.utc)}
    conn = FakeConn()
    counts = pipeline.write_candidates(conn, asset, Validation([cand], []), {'notes': ''})
    return conn, counts


class TxConn(FakeConn):
    """FakeConn with a psycopg-style transaction() that can be made to roll back."""
    def __init__(self, fail=False):
        super().__init__()
        self.fail = fail

    def transaction(self):
        conn = self

        class _Tx:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                if conn.fail and exc[0] is None:
                    raise RuntimeError('commit failed')
                return False
        return _Tx()


class DecimalFromPostgresTests(unittest.TestCase):
    def test_numeric_confidence_from_db_is_spooled_like_the_float_write(self):
        from decimal import Decimal
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {'ASSISTHUB_SPOOL_DIR': root}), \
                mock.patch.object(pipeline, 'log') as fake_log:
            conn, _ = run_write()
            params = list(conn.statements[-1][1])
            params[pipeline._CODE_COLUMNS.index('confidence')] = Decimal(str(params[pipeline._CODE_COLUMNS.index('confidence')]))
            for f in spooled(root):
                f.unlink()
            pipeline._spool_code(params)
            fake_log.warning.assert_not_called()
            env = json.loads(spooled(root)[0].read_text('utf-8'))
            self.assertEqual(env['content_hash'], EXPECTED['content_hash'])


class SpoolAfterCommitTests(unittest.TestCase):
    def _write_in_tx(self, conn):
        cand = Candidate('MGW3681', 7, 'Tutorial', '05', '5', date(2026, 9, 8), '12:00PM', 'GK7ZT', 0.97, 'verified', [], {})
        asset = {'id': 42, 'teaching_period': 'S2 2026', 'source_kind': 'docx_image', 'post_url': 'https://x.invalid/p',
                 'source_url': 'https://x.invalid/d', 'sha256': 'ab' * 32,
                 'source_modified_at': datetime(2026, 9, 7, 22, 0, tzinfo=timezone.utc)}
        with pipeline._spooling_transaction(conn):
            pipeline.write_candidates(conn, asset, Validation([cand], []), {'notes': ''})

    def test_rolled_back_write_is_never_spooled(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {'ASSISTHUB_SPOOL_DIR': root}):
            with self.assertRaises(RuntimeError):
                self._write_in_tx(TxConn(fail=True))
            self.assertEqual(spooled(root), [])

    def test_committed_write_is_spooled_after_commit(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {'ASSISTHUB_SPOOL_DIR': root}):
            self._write_in_tx(TxConn())
            self.assertEqual(len(spooled(root)), 1)


class PipelineSpoolHookTests(unittest.TestCase):
    def test_flag_unset_writes_nothing_and_never_imports_writer(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('ASSISTHUB_SPOOL_DIR', None)
            # A None entry makes any import of the module raise ImportError.
            with mock.patch.dict(sys.modules, {'attendance.lean_spool': None}), \
                    mock.patch.object(pipeline, 'log') as fake_log:
                conn, counts = run_write()
            fake_log.warning.assert_not_called()
            self.assertEqual(counts['verified'], 1)
            self.assertEqual(spooled(root), [])

    def test_flag_set_writes_exactly_the_expected_envelope(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {'ASSISTHUB_SPOOL_DIR': root}):
            conn, counts = run_write()
            self.assertEqual(counts['verified'], 1)
            files = spooled(root)
            self.assertEqual(len(files), 1)
            env = json.loads(files[0].read_text('utf-8'))
            expected_payload = dict(EXPECTED['payload'])
            self.assertEqual(env['payload'], expected_payload)
            self.assertEqual(env['content_hash'], EXPECTED['content_hash'])
            self.assertEqual(env['source_event_id'], EXPECTED['source_event_id'])
            self.assertEqual(env['occurred_at'], '2026-09-07T22:00:00+00:00')
            self.assertEqual(env['kind'], 'attendance_code')
            datetime.fromisoformat(env['observed_at'])  # tz-aware ISO
            self.assertIsNotNone(datetime.fromisoformat(env['observed_at']).tzinfo)

    def test_spool_failure_is_logged_and_does_not_break_the_db_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / 'not-a-dir'
            blocker.write_text('x')
            with mock.patch.dict(os.environ, {'ASSISTHUB_SPOOL_DIR': str(blocker)}), \
                    self.assertLogs('attendance.pipeline', level='WARNING') as logs:
                conn, counts = run_write()
            self.assertEqual(counts['verified'], 1)
            self.assertTrue(any('INSERT INTO attendance_codes' in sql for sql, _ in conn.statements))
            self.assertTrue(any('attendance_spool_append_failed' in line for line in logs.output))

    def test_writer_import_failure_is_contained(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {'ASSISTHUB_SPOOL_DIR': root}), \
                mock.patch.dict(sys.modules, {'attendance.lean_spool': None}), \
                self.assertLogs('attendance.pipeline', level='WARNING'):
            conn, counts = run_write()
        self.assertEqual(counts['verified'], 1)


if __name__ == '__main__':
    unittest.main()


class SpoolFileModeTests(unittest.TestCase):
    def test_spooled_file_is_group_readable(self):
        import stat
        old = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {'ASSISTHUB_SPOOL_DIR': root}):
                run_write()
                self.assertEqual(stat.S_IMODE(spooled(root)[0].stat().st_mode), 0o640)
        finally:
            os.umask(old)
