import copy
from pathlib import Path
import pytest
from assisthub_core.enterprise_meetings.minutes import generate_minutes
from assisthub_core.enterprise_meetings.minutes_repository import FakeMinutesRepository
from assisthub_core.enterprise_meetings.transcript import Segment, TranscriptRevision, revision_payload

def fixture():
    return revision_payload(TranscriptRevision('meeting', 2, (Segment('Discuss this', 0, 10),)))

def output():
    return {'decisions': [{'text': 'A decision', 'segment_indices': [0]}], 'disagreements': [], 'unresolved': [], 'actions': [{'text': 'Proposed action', 'segment_indices': [0]}]}

def test_producer_grounding_and_retry():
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
    with pytest.raises(PermissionError):
        generate_minutes(t, request, lambda r: False, gen, repo, 'k')
    changed = copy.deepcopy(t); changed['revision'] = 3
    with pytest.raises(ValueError):
        generate_minutes(changed, dict(request, revision=3), lambda r: True, gen, repo, 'k')

def test_invalid_output_does_not_persist_and_recovery():
    t = fixture(); repo = FakeMinutesRepository(); request = dict(domain_id='domain-a', transcript_id='meeting', revision=2, action='generate_minutes')
    bad = output(); bad['actions'][0]['segment_indices'] = [True]
    with pytest.raises(ValueError):
        generate_minutes(t, request, lambda r: True, lambda t: bad, repo, 'k')
    assert repo.get('domain-a', 'k') is None
    assert generate_minutes(t, request, lambda r: True, lambda t: output(), repo, 'k')['actions']
    with pytest.raises(PermissionError):
        generate_minutes(t, dict(request, revision=1), lambda r: True, lambda t: output(), repo, 'other')


def test_sqlite_commit_reopen_conflict_and_immutable(tmp_path):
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
    assert generate_minutes(t, request, lambda r: True, lambda t: pytest.fail('regenerated'), repo, 'k') == result
    changed = copy.deepcopy(t); changed['revision'] = 3
    with pytest.raises(ValueError, match='conflict'):
        generate_minutes(changed, dict(request, revision=3), lambda r: True, lambda t: output(), repo, 'k')
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE enterprise_minutes SET record_json = '{}' WHERE retry_key = 'k'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM enterprise_minutes WHERE retry_key = 'k'")
    store.close()


def test_minutes_service_real_transcript_repository(tmp_path):
    import sqlite3
    from assisthub_core.enterprise_meetings.transcript import Segment, save_revision
    from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository
    from assisthub_core.enterprise_meetings.minutes import MinutesService, MinutesUnconfigured
    from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository

    db = sqlite3.connect(tmp_path / 'core.sqlite', isolation_level=None)
    directory = Path(__file__).parents[1] / 'assisthub_core/enterprise_meetings'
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
    with pytest.raises(MinutesUnconfigured):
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
    with pytest.raises(ValueError, match='current transcript'):
        MinutesService(SQLiteTranscriptRepository(db, 'domain-b'), SQLiteMinutesRepository(db), allowed).load(request)
    with pytest.raises(PermissionError):
        MinutesService(transcripts, SQLiteMinutesRepository(db), lambda r: False).load(request)
    db.execute('BEGIN')
    save_revision(transcripts, 'meeting', 1, (Segment('New revision', 0, 10),))
    db.commit()
    with pytest.raises(ValueError, match='current transcript'):
        service.load(request)
    with pytest.raises(ValueError, match='current transcript'):
        service.generate(request)
    db.close()


def test_minutes_service_rejects_invalid_sources_without_persistence(tmp_path):
    import sqlite3
    from assisthub_core.enterprise_meetings.transcript import Segment, save_revision
    from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository
    from assisthub_core.enterprise_meetings.minutes import MinutesService
    from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository
    db = sqlite3.connect(tmp_path / 'core.sqlite', isolation_level=None)
    directory = Path(__file__).parents[1] / 'assisthub_core/enterprise_meetings'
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
    with pytest.raises(ValueError, match='source reference'):
        service.generate(request)
    db.rollback()
    assert service.load(request) is None
    db.close()


def test_sqlite_caller_rollback(tmp_path):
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


def test_core_autocommit_requires_transaction_and_isolates_domains(tmp_path):
    import sqlite3
    from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository
    from assisthub_core.store import Store
    store = Store(tmp_path / 'core.sqlite', tmp_path / 'blobs')
    db = store.conn
    repo = SQLiteMinutesRepository(db)
    t = fixture()
    a = dict(domain_id='domain-a', transcript_id='meeting', revision=2, action='generate_minutes')
    b = dict(a, domain_id='domain-b')
    with pytest.raises(RuntimeError, match='caller must start a transaction'):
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
    assert generate_minutes(t, a, lambda r: True, lambda t: pytest.fail('regenerated'), repo, 'same') == first
    assert generate_minutes(t, b, lambda r: True, lambda t: pytest.fail('regenerated'), repo, 'same') == second
    store.close()
