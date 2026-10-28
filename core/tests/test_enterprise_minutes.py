import copy
import importlib.util
from pathlib import Path
import pytest
from assisthub_core.enterprise_meetings.minutes import generate_minutes
from assisthub_core.enterprise_meetings.minutes_repository import FakeMinutesRepository

PRODUCER = Path('/Users/run176504/Documents/Codex/assisthub-wt/d03-m02-t-20261029/core/assisthub_core/enterprise_meetings/transcript.py')

def fixture():
    spec = importlib.util.spec_from_file_location('producer_transcript', PRODUCER)
    import sys
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod.revision_payload(mod.TranscriptRevision('meeting', 2, (mod.Segment('Discuss this', 0, 10),)))

def output():
    return {'decisions': [{'text': 'A decision', 'segment_indices': [0]}], 'disagreements': [], 'unresolved': [], 'actions': [{'text': 'Proposed action', 'segment_indices': [0]}]}

def test_producer_grounding_and_retry():
    t = fixture(); repo = FakeMinutesRepository(); request = dict(transcript_id='meeting', revision=2, action='generate_minutes')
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
    t = fixture(); repo = FakeMinutesRepository(); request = dict(transcript_id='meeting', revision=2, action='generate_minutes')
    bad = output(); bad['actions'][0]['segment_indices'] = [True]
    with pytest.raises(ValueError):
        generate_minutes(t, request, lambda r: True, lambda t: bad, repo, 'k')
    assert repo.get('k') is None
    assert generate_minutes(t, request, lambda r: True, lambda t: output(), repo, 'k')['actions']
    with pytest.raises(PermissionError):
        generate_minutes(t, dict(request, revision=1), lambda r: True, lambda t: output(), repo, 'other')


def test_sqlite_commit_reopen_conflict_and_immutable(tmp_path):
    import sqlite3
    from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository
    path = tmp_path / 'core.sqlite'
    schema = Path(__file__).parents[1] / 'assisthub_core/enterprise_meetings/minutes.pending.sql'
    db = sqlite3.connect(path)
    db.executescript(schema.read_text())
    repo = SQLiteMinutesRepository(db)
    t = fixture(); request = dict(transcript_id='meeting', revision=2, action='generate_minutes')
    result = generate_minutes(t, request, lambda r: True, lambda t: output(), repo, 'k')
    assert db.in_transaction
    db.commit(); db.close()
    db = sqlite3.connect(path); repo = SQLiteMinutesRepository(db)
    assert generate_minutes(t, request, lambda r: True, lambda t: pytest.fail('regenerated'), repo, 'k') == result
    changed = copy.deepcopy(t); changed['revision'] = 3
    with pytest.raises(ValueError, match='conflict'):
        generate_minutes(changed, dict(request, revision=3), lambda r: True, lambda t: output(), repo, 'k')
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE enterprise_minutes SET record_json = '{}' WHERE retry_key = 'k'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM enterprise_minutes WHERE retry_key = 'k'")
    db.close()


def test_sqlite_caller_rollback(tmp_path):
    import sqlite3
    from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository
    db = sqlite3.connect(tmp_path / 'core.sqlite')
    schema = Path(__file__).parents[1] / 'assisthub_core/enterprise_meetings/minutes.pending.sql'
    db.executescript(schema.read_text())
    repo = SQLiteMinutesRepository(db)
    t = fixture(); request = dict(transcript_id='meeting', revision=2, action='generate_minutes')
    generate_minutes(t, request, lambda r: True, lambda t: output(), repo, 'rolled-back')
    db.rollback()
    assert repo.get('rolled-back') is None
    db.close()
