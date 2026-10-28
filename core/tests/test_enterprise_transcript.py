import unittest
import sqlite3
import tempfile
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from assisthub_core import enterprise_contracts as contract
from assisthub_core.enterprise_meetings.transcript import (
    RevisionConflict, Segment, TranscriptRevision, save_revision, save_revision_result,
)


class FakePort:
    def __init__(self):
        self.rows = {}

    def append_if_current(self, revision, expected_revision):
        rows = self.rows.get(revision.transcript_id, ())
        if len(rows) != expected_revision:
            return False
        self.rows[revision.transcript_id] = rows + (revision,)
        return True


class TranscriptTest(unittest.TestCase):
    def test_producer_results_validate_against_fixed_wire_contract(self):
        port = FakePort()
        segments = (Segment('one', 0, 1000), Segment('overlap', 500, 500),
                    Segment('same start', 500, 1200))
        result = save_revision_result(port, 'meeting', 0, segments, version='fixture')
        contract.validate_fragment_result(result, 'fixture', contract.validate_cm_transcript)
        self.assertEqual(result['payload']['segments'][1]['start_ms'], 500)
        result['payload']['segments'][0]['text'] = 'mutated wire'
        self.assertEqual(port.rows['meeting'][0].segments[0].text, 'one')
        conflict = save_revision_result(port, 'meeting', 0, (), version='fixture')
        contract.validate_fragment_result(conflict, 'fixture', contract.validate_cm_transcript)
        self.assertEqual(conflict['outcome'], 'conflict')
        self.assertEqual(len(port.rows['meeting']), 1)
        second = save_revision_result(port, 'meeting', 1, (), version='fixture')
        contract.validate_fragment_result(second, 'fixture', contract.validate_cm_transcript)
        self.assertEqual(second['payload']['revision'], 2)

    def test_revisions_preserve_source_offsets_and_history(self):
        port = FakePort()
        first = save_revision(port, 'synthetic', 0, (Segment('hello', 0, 1200),))
        second = save_revision(port, 'synthetic', 1, (Segment('corrected', 50, 1200),))
        self.assertEqual(port.rows['synthetic'], (first, second))
        self.assertEqual(first.segments[0].start_ms, 0)
        self.assertEqual(second.segments[0].start_ms, 50)
        save_revision(port, 'other', 0, ())
        with self.assertRaises(RevisionConflict):
            save_revision(port, 'synthetic', 1, ())
        self.assertEqual(port.rows['synthetic'], (first, second))

    def test_invalid_values_never_reach_port(self):
        port = FakePort()
        for args in [('x', -1, ()), ('', 0, ()), (' x ', 0, ()), ('x', 0, []),
                     ('x', 0, (Segment('b', 2, 3), Segment('a', 1, 2)))]:
            with self.assertRaises(ValueError):
                save_revision(port, *args)
        for args in [('', 0, 1), ('a', -1, 1), ('a', 2, 1), ('a', True, 1)]:
            with self.assertRaises(ValueError):
                Segment(*args)
        self.assertEqual(port.rows, {})


class SQLiteTranscriptTest(unittest.TestCase):
    def test_service_on_core_store_reopen_competition_and_lost_response(self):
        from assisthub_core.store import Store
        from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository, TranscriptService
        sql = (Path(__file__).resolve().parents[1] / 'assisthub_core/enterprise_meetings/transcripts.pending.sql').read_text()
        with tempfile.TemporaryDirectory() as tmp:
            path, blobs = str(Path(tmp) / 'core.sqlite'), str(Path(tmp) / 'blobs')
            store = Store(path, blobs)
            # Test-only pending schema; I-D owns the actual migration.
            store.conn.executescript(sql)
            allowed = {'value': True}

            @contextmanager
            def scope():
                if not allowed['value']:
                    raise PermissionError('caller denied')
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    try:
                        yield SQLiteTranscriptRepository(store.conn, 'authorized-domain')
                        store.conn.commit()
                    except BaseException:
                        store.conn.rollback()
                        raise

            service = TranscriptService(scope, version='fixture')
            original = {'transcript_id': 'meeting', 'expected_revision': 0,
                        'segments': [{'text': 'original', 'start_ms': 123, 'end_ms': 456}]}
            first = service.save(original)
            self.assertEqual(first['outcome'], 'success')
            if os.environ.get('ENTERPRISE_CONTRACT_PATH'):
                contract = load_fixed_contract()
                contract.validate_fragment_result(first, 'fixture', contract.validate_cm_transcript)
            request = {'transcript_id': 'meeting', 'expected_revision': 1,
                       'segments': [{'text': 'corrected', 'start_ms': 123, 'end_ms': 456}]}
            # Simulate success committed but its response discarded.
            service.save(request)
            conflict = service.save(request)
            self.assertEqual(conflict['outcome'], 'conflict')
            if os.environ.get('ENTERPRISE_CONTRACT_PATH'):
                contract.validate_fragment_result(conflict, 'fixture', contract.validate_cm_transcript)
            recovered = service.load({'transcript_id': 'meeting'})
            if os.environ.get('ENTERPRISE_CONTRACT_PATH'):
                contract.validate_fragment_result(recovered, 'fixture', contract.validate_cm_transcript)
            self.assertEqual(recovered['payload']['revision'], 2)
            self.assertEqual(recovered['payload']['segments'], request['segments'])

            @contextmanager
            def failing_commit_scope():
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    try:
                        yield SQLiteTranscriptRepository(store.conn, 'authorized-domain')
                        raise OSError('simulated commit failure')
                    finally:
                        store.conn.rollback()

            failed_service = TranscriptService(failing_commit_scope, version='fixture')
            with self.assertRaises(OSError):
                failed_service.save({**request, 'expected_revision': 2})
            self.assertEqual(service.load({'transcript_id': 'meeting'})['payload']['revision'], 2)
            competing = lambda text: service.save({'transcript_id': 'meeting', 'expected_revision': 2,
                'segments': [{'text': text, 'start_ms': 123, 'end_ms': 456}]})['outcome']
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertCountEqual(list(pool.map(competing, ('one', 'two'))), ['success', 'conflict'])
            allowed['value'] = False
            with self.assertRaises(PermissionError):
                service.load({'transcript_id': 'meeting'})
            store.close()
            store = Store(path, blobs)
            allowed['value'] = True
            with scope() as repo:
                history = repo.history('meeting')
            self.assertEqual(len(history), 3)
            self.assertEqual(history[0].segments, (Segment('original', 123, 456),))
            self.assertEqual(service.load({'transcript_id': 'meeting'})['payload']['revision'], 3)
            store.close()

    def test_persistence_isolation_rollback_and_competition(self):
        from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository
        sql = (Path(__file__).resolve().parents[1] / 'assisthub_core/enterprise_meetings/transcripts.pending.sql').read_text()
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'core.sqlite')
            conn = sqlite3.connect(path)
            conn.executescript(sql)
            repo = SQLiteTranscriptRepository(conn, 'a')
            conn.execute('BEGIN IMMEDIATE')
            first = save_revision(repo, 'm', 0, (Segment('original', 0, 10),))
            conn.commit()
            conn.execute('BEGIN IMMEDIATE')
            save_revision(repo, 'm', 1, (Segment('rolled back', 0, 10),))
            conn.rollback()
            conn.execute('BEGIN IMMEDIATE')
            save_revision(SQLiteTranscriptRepository(conn, 'b'), 'm', 0, ())
            conn.commit()
            conn.close()
            def compete(text):
                c = sqlite3.connect(path, timeout=10)
                try:
                    c.execute('BEGIN IMMEDIATE')
                    result = save_revision_result(SQLiteTranscriptRepository(c, 'a'), 'm', 1,
                                                  (Segment(text, 0, 10),), version='fixture')
                    c.commit()
                    return result['outcome']
                finally:
                    c.close()
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(compete, ('one', 'two')))
            self.assertCountEqual(outcomes, ['success', 'conflict'])
            conn = sqlite3.connect(path)
            history = SQLiteTranscriptRepository(conn, 'a').history('m')
            self.assertEqual(history[0], first)
            self.assertEqual(len(history), 2)
            self.assertEqual(len(SQLiteTranscriptRepository(conn, 'b').history('m')), 1)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM enterprise_transcript_revisions WHERE domain_id='a'")
            conn.close()


if __name__ == '__main__':
    unittest.main()
