import copy
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from unittest import mock
from assisthub_core.enterprise_meetings.minutes import generate_minutes
from assisthub_core.enterprise_meetings.minutes_repository import FakeMinutesRepository
from assisthub_core.enterprise_meetings.transcript import Segment, TranscriptRevision, revision_payload

def fixture():
    return revision_payload(TranscriptRevision('meeting', 2, (Segment('Discuss this', 0, 10),)))

def output():
    return {'decisions': [{'text': 'A decision', 'segment_indices': [0]}], 'disagreements': [], 'unresolved': [], 'actions': [{'text': 'Proposed action', 'segment_indices': [0]}]}


class ConvertedTests(unittest.TestCase):
    def test_producer_grounding_and_retry(self):
        t = fixture(); repo = FakeMinutesRepository(); request = dict(domain_id='domain-a', transcript_id='meeting', revision=2, action='generate_minutes')
        calls = []
        def gen(value):
            calls.append(value)
            return output()
        first = generate_minutes(t, request, lambda r: True, gen, repo, 'k')
        assert first['actions'][0]['revision'] == 2 and first['actions'][0]['segment_indices'] == [0]
        first['actions'].clear()
        assert generate_minutes(t, request, lambda r: True, gen, repo, 'k')['actions']
        assert len(calls) == 1
        with self.assertRaises(PermissionError):
            generate_minutes(t, request, lambda r: False, gen, repo, 'k')
        changed = copy.deepcopy(t); changed['revision'] = 3
        with self.assertRaises(ValueError):
            generate_minutes(changed, dict(request, revision=3), lambda r: True, gen, repo, 'k')

    def test_invalid_output_does_not_persist_and_recovery(self):
        t = fixture(); repo = FakeMinutesRepository(); request = dict(domain_id='domain-a', transcript_id='meeting', revision=2, action='generate_minutes')
        bad = output(); bad['actions'][0]['segment_indices'] = [True]
        with self.assertRaises(ValueError):
            generate_minutes(t, request, lambda r: True, lambda t: bad, repo, 'k')
        assert repo.get('domain-a', 'k') is None
        assert generate_minutes(t, request, lambda r: True, lambda t: output(), repo, 'k')['actions']
        with self.assertRaises(PermissionError):
            generate_minutes(t, dict(request, revision=1), lambda r: True, lambda t: output(), repo, 'other')

    def test_sqlite_commit_reopen_conflict_and_immutable(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        import sqlite3
        from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository
        from assisthub_core.store import Store
        path = tmp_path / 'core.sqlite'
        store = Store(path, tmp_path / 'blobs')
        db = store.conn
        repo = SQLiteMinutesRepository(db)
        t = fixture(); request = dict(domain_id='domain-a', transcript_id='meeting', revision=2, action='generate_minutes')
        db.execute('BEGIN')
        result = generate_minutes(t, request, lambda r: True, lambda t: output(), repo, 'k')
        assert db.in_transaction
        db.commit(); store.close()
        store = Store(path, tmp_path / 'blobs'); db = store.conn; repo = SQLiteMinutesRepository(db)
        assert generate_minutes(t, request, lambda r: True, lambda t: self.fail('regenerated'), repo, 'k') == result
        changed = copy.deepcopy(t); changed['revision'] = 3
        with self.assertRaisesRegex(ValueError, 'conflict'):
            generate_minutes(changed, dict(request, revision=3), lambda r: True, lambda t: output(), repo, 'k')
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE enterprise_minutes SET record_json = '{}' WHERE retry_key = 'k'")
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("DELETE FROM enterprise_minutes WHERE retry_key = 'k'")
        store.close()

    def test_minutes_service_real_transcript_repository(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        import sqlite3
        from assisthub_core.enterprise_meetings.transcript import Segment, save_revision
        from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository
        from assisthub_core.enterprise_meetings.minutes import MinutesService, MinutesUnconfigured
        from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository

        db = sqlite3.connect(tmp_path / 'core.sqlite', isolation_level=None)
        import assisthub_core.enterprise_meetings.minutes as minutes_module
        directory = Path(minutes_module.__file__).parent
        db.executescript((directory / 'transcripts.pending.sql').read_text())
        db.executescript((directory / 'minutes.pending.sql').read_text())
        transcripts = SQLiteTranscriptRepository(db, 'domain-a')
        minutes = SQLiteMinutesRepository(db)
        db.execute('BEGIN')
        save_revision(transcripts, 'meeting', 0, (Segment('Discuss this', 0, 10),))
        db.commit()
        request = {'transcript_id': 'meeting', 'revision': 1}
        allowed = lambda r: True
        service = MinutesService(transcripts, minutes, allowed)
        assert service.load(request) is None
        db.execute('BEGIN')
        with self.assertRaises(MinutesUnconfigured):
            service.generate(request)
        db.rollback()
        assert service.load(request) is None
        calls = []
        def generator(snapshot):
            calls.append(copy.deepcopy(snapshot))
            return output()
        service = MinutesService(transcripts, minutes, allowed, generator)
        db.execute('BEGIN')
        result = service.generate(request)
        assert result['transcript'] == calls[0]
        assert result['sections']['actions'] == [{'text': 'Proposed action', 'segmentIndexes': [0]}]
        db.commit()
        db.close()
        db = sqlite3.connect(tmp_path / 'core.sqlite', isolation_level=None)
        transcripts = SQLiteTranscriptRepository(db, 'domain-a')
        service = MinutesService(transcripts, SQLiteMinutesRepository(db), allowed)
        assert service.load(request) == result
        assert service.generate(request) == result  # saved result requires no generator
        with self.assertRaisesRegex(ValueError, 'current transcript'):
            MinutesService(SQLiteTranscriptRepository(db, 'domain-b'), SQLiteMinutesRepository(db), allowed).load(request)
        with self.assertRaises(PermissionError):
            MinutesService(transcripts, SQLiteMinutesRepository(db), lambda r: False).load(request)
        db.execute('BEGIN')
        save_revision(transcripts, 'meeting', 1, (Segment('New revision', 0, 10),))
        db.commit()
        with self.assertRaisesRegex(ValueError, 'current transcript'):
            service.load(request)
        with self.assertRaisesRegex(ValueError, 'current transcript'):
            service.generate(request)
        db.close()

    def test_minutes_service_rejects_invalid_sources_without_persistence(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        import sqlite3
        from assisthub_core.enterprise_meetings.transcript import Segment, save_revision
        from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository
        from assisthub_core.enterprise_meetings.minutes import MinutesService
        from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository
        db = sqlite3.connect(tmp_path / 'core.sqlite', isolation_level=None)
        import assisthub_core.enterprise_meetings.minutes as minutes_module
        directory = Path(minutes_module.__file__).parent
        db.executescript((directory / 'transcripts.pending.sql').read_text())
        db.executescript((directory / 'minutes.pending.sql').read_text())
        transcripts = SQLiteTranscriptRepository(db, 'domain-a')
        db.execute('BEGIN')
        save_revision(transcripts, 'meeting', 0, (Segment('Discuss this', 0, 10),))
        db.commit()
        bad = output(); bad['actions'][0]['segment_indices'] = [1]
        service = MinutesService(transcripts, SQLiteMinutesRepository(db), lambda r: True, lambda t: bad)
        request = {'transcript_id': 'meeting', 'revision': 1}
        db.execute('BEGIN')
        with self.assertRaisesRegex(ValueError, 'source reference'):
            service.generate(request)
        db.rollback()
        assert service.load(request) is None
        db.close()

    def test_sqlite_caller_rollback(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        import sqlite3
        from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository
        from assisthub_core.store import Store
        store = Store(tmp_path / 'core.sqlite', tmp_path / 'blobs')
        db = store.conn
        repo = SQLiteMinutesRepository(db)
        t = fixture(); request = dict(domain_id='domain-a', transcript_id='meeting', revision=2, action='generate_minutes')
        db.execute('BEGIN')
        generate_minutes(t, request, lambda r: True, lambda t: output(), repo, 'rolled-back')
        db.rollback()
        assert repo.get('domain-a', 'rolled-back') is None
        store.close()

    def test_core_autocommit_requires_transaction_and_isolates_domains(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        import sqlite3
        from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository
        from assisthub_core.store import Store
        store = Store(tmp_path / 'core.sqlite', tmp_path / 'blobs')
        db = store.conn
        repo = SQLiteMinutesRepository(db)
        t = fixture()
        a = dict(domain_id='domain-a', transcript_id='meeting', revision=2, action='generate_minutes')
        b = dict(a, domain_id='domain-b')
        with self.assertRaisesRegex(RuntimeError, 'caller must start a transaction'):
            generate_minutes(t, a, lambda r: True, lambda t: output(), repo, 'same')
        assert repo.get('domain-a', 'same') is None
        db.execute('BEGIN')
        first = generate_minutes(t, a, lambda r: True, lambda t: output(), repo, 'same')
        other = output(); other['actions'][0]['text'] = 'Other domain'
        second = generate_minutes(t, b, lambda r: True, lambda t: other, repo, 'same')
        assert first['actions'][0]['domain_id'] == 'domain-a'
        assert second['actions'][0]['domain_id'] == 'domain-b'
        assert second['actions'][0]['text'] == 'Other domain'
        assert repo.get('domain-a', 'same')['domain_id'] == 'domain-a'
        assert repo.get('domain-b', 'same')['domain_id'] == 'domain-b'
        db.rollback()
        assert repo.get('domain-a', 'same') is None
        assert repo.get('domain-b', 'same') is None
        db.execute('BEGIN')
        generate_minutes(t, a, lambda r: True, lambda t: output(), repo, 'same')
        generate_minutes(t, b, lambda r: True, lambda t: other, repo, 'same')
        db.commit()
        store.close()
        store = Store(tmp_path / 'core.sqlite', tmp_path / 'blobs')
        db = store.conn
        repo = SQLiteMinutesRepository(db)
        assert generate_minutes(t, a, lambda r: True, lambda t: self.fail('regenerated'), repo, 'same') == first
        assert generate_minutes(t, b, lambda r: True, lambda t: self.fail('regenerated'), repo, 'same') == second
        store.close()
