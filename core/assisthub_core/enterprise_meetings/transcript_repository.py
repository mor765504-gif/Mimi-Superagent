"""SQLite transcript port over a caller-owned Core connection and transaction.

I-D must register transcripts.pending.sql in Core's migration system. The caller
starts and commits/rolls back the transaction and serializes access to its
connection. This repository never opens a database or commits a transaction.
"""
import json

from .transcript import Segment, TranscriptRevision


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
