"""Provisional transcript domain model; storage is supplied by the caller.

Offsets are integer milliseconds from the start of the original audio, not
wall-clock time or a chunk-relative offset. Starts are nondecreasing; overlap,
equal starts and zero-duration segments are allowed. Millisecond representation
does not assert source or transcription accuracy, nor a rounding policy.
The caller must map any chunk-relative times to the original timeline. The
port must atomically append only when the current revision equals expected.
"""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Segment:
    text: str
    start_ms: int
    end_ms: int

    def __post_init__(self):
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError('segment text must be non-empty')
        if (type(self.start_ms) is not int or type(self.end_ms) is not int
                or self.start_ms < 0 or self.end_ms < self.start_ms):
            raise ValueError('invalid source time interval')


@dataclass(frozen=True)
class TranscriptRevision:
    transcript_id: str
    revision: int
    segments: tuple[Segment, ...]

    def __post_init__(self):
        if (not isinstance(self.transcript_id, str) or not self.transcript_id.strip()
                or self.transcript_id != self.transcript_id.strip()):
            raise ValueError('transcript_id must be non-empty')
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError('revision must be positive')
        if not isinstance(self.segments, tuple) or not all(isinstance(s, Segment) for s in self.segments):
            raise ValueError('segments must be a tuple of Segment')
        if any(a.start_ms > b.start_ms for a, b in zip(self.segments, self.segments[1:])):
            raise ValueError('segments must be ordered by source start time')


class RevisionConflict(Exception):
    """The persisted revision changed before the append."""


def revision_payload(revision: TranscriptRevision) -> dict:
    """Produce the C-M payload with fresh wire containers."""
    return {'transcript_id': revision.transcript_id, 'revision': revision.revision,
            'segments': [{'text': s.text, 'start_ms': s.start_ms, 'end_ms': s.end_ms}
                         for s in revision.segments]}


def save_revision_result(port: 'TranscriptPort', transcript_id: str, expected_revision: int,
                         segments: tuple[Segment, ...], *, version: str) -> dict:
    """Serialize a successful append or a conflict; other failures propagate."""
    try:
        revision = save_revision(port, transcript_id, expected_revision, segments)
    except RevisionConflict:
        return {'version': version, 'outcome': 'conflict', 'payload': None,
                'reason': 'transcript revision changed'}
    return {'version': version, 'outcome': 'success',
            'payload': revision_payload(revision), 'reason': None}


class TranscriptPort(Protocol):
    def append_if_current(self, revision: TranscriptRevision, expected_revision: int) -> bool:
        """Atomically append and return False if the current revision differs."""
        ...


def save_revision(port: TranscriptPort, transcript_id: str, expected_revision: int,
                  segments: tuple[Segment, ...]) -> TranscriptRevision:
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError('expected_revision must be non-negative')
    revision = TranscriptRevision(transcript_id, expected_revision + 1, segments)
    if not port.append_if_current(revision, expected_revision):
        raise RevisionConflict('transcript revision changed')
    return revision
