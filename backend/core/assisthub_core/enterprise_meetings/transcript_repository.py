"""SQLite transcript port over a caller-owned Core connection and transaction.

I-D must register transcripts.pending.sql in Core's migration system. The caller
starts and commits/rolls back the transaction and serializes access to its
connection. This repository never opens a database or commits a transaction.
"""
import json

from .transcript import Segment, TranscriptRevision, revision_payload, save_revision_result


class SQLiteTranscriptRepository:
    def __init__(self, connection, domain_id: str):
        if not isinstance(domain_id, str) or not domain_id.strip() or domain_id != domain_id.strip():
            raise ValueError('domain_id must be non-empty')
        self.connection = connection
        self.domain_id = domain_id

    def append_if_current(self, revision: TranscriptRevision, expected_revision: int) -> bool:
        if type(expected_revision) is not int or expected_revision < 0 or revision.revision != expected_revision + 1:
            raise ValueError('revision must follow expected_revision')
        if not self.connection.in_transaction:
            raise RuntimeError('caller must start a transaction')
        segments = json.dumps([{'text': s.text, 'start_ms': s.start_ms, 'end_ms': s.end_ms}
                               for s in revision.segments], ensure_ascii=False)
        cursor = self.connection.execute('''
            INSERT INTO enterprise_transcript_revisions (domain_id, transcript_id, revision, segments_json)
            SELECT ?, ?, ?, ? WHERE COALESCE((SELECT MAX(revision)
                FROM enterprise_transcript_revisions WHERE domain_id = ? AND transcript_id = ?), 0) = ?
        ''', (self.domain_id, revision.transcript_id, revision.revision, segments,
              self.domain_id, revision.transcript_id, expected_revision))
        return cursor.rowcount == 1

    def history(self, transcript_id: str) -> tuple[TranscriptRevision, ...]:
        rows = self.connection.execute('''SELECT revision, segments_json FROM enterprise_transcript_revisions
            WHERE domain_id = ? AND transcript_id = ? ORDER BY revision''',
            (self.domain_id, transcript_id))
        return tuple(TranscriptRevision(transcript_id, rev, tuple(Segment(**s) for s in json.loads(data)))
                     for rev, data in rows)

    def latest(self, transcript_id: str):
        row = self.connection.execute('''SELECT revision, segments_json FROM enterprise_transcript_revisions
            WHERE domain_id = ? AND transcript_id = ? ORDER BY revision DESC LIMIT 1''',
            (self.domain_id, transcript_id)).fetchone()
        if row is None:
            return None
        return TranscriptRevision(transcript_id, row[0], tuple(Segment(**s) for s in json.loads(row[1])))


class TranscriptService:
    """M03-T-shaped service over an injected authorized repository scope.

    scope() must authorize the current caller, serialize the Core connection,
    begin a transaction and yield its domain-bound SQLiteTranscriptRepository.
    It must commit on normal exit and roll back on exceptions. A response is
    returned only after scope exit; database and authorization errors propagate.
    A lost response is recovered by load; stale saves conflict, not replay.
    """
    def __init__(self, scope, *, version: str):
        if not callable(scope) or not isinstance(version, str) or not version.strip():
            raise ValueError('scope and version are required')
        self.scope = scope
        self.version = version

    def load(self, request: dict) -> dict:
        if not isinstance(request, dict) or set(request) != {'transcript_id'}:
            raise ValueError('invalid load request')
        transcript_id = request['transcript_id']
        TranscriptRevision(transcript_id, 1, ())  # validate identity before use
        with self.scope() as repo:
            revision = repo.latest(transcript_id)
        if revision is None:
            return {'version': self.version, 'outcome': 'failure', 'payload': None,
                    'reason': 'transcript not found'}
        return {'version': self.version, 'outcome': 'success',
                'payload': revision_payload(revision), 'reason': None}

    def save(self, request: dict) -> dict:
        if not isinstance(request, dict) or set(request) != {'transcript_id', 'expected_revision', 'segments'}:
            raise ValueError('invalid save request')
        raw = request['segments']
        if not isinstance(raw, list) or any(not isinstance(s, dict) or set(s) != {'text', 'start_ms', 'end_ms'} for s in raw):
            raise ValueError('invalid segments')
        segments = tuple(Segment(**s) for s in raw)
        with self.scope() as repo:
            result = save_revision_result(repo, request['transcript_id'], request['expected_revision'],
                                          segments, version=self.version)
        return result
