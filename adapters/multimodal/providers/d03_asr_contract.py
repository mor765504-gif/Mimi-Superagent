"""D03 candidate ASR port. Pure orchestration; no transport or production wiring.

Times returned by a provider are relative to the supplied audio segment. A failed
or unknown segment is retained explicitly and is never retried by this boundary.
Limits are supplied by the caller, not inferred from a model or deployment.
"""
from dataclasses import dataclass
import math
from typing import Protocol


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


@dataclass(frozen=True)
class AudioSegment:
    offset_s: float
    duration_s: float
    overlap_s: float = 0


@dataclass(frozen=True)
class SegmentResult:
    status: str  # ok, failed, unknown
    segments: tuple = ()


class ASRProvider(Protocol):
    def transcribe(self, segment: AudioSegment) -> SegmentResult: ...


def transcribe_segments(provider: ASRProvider, segments, *, max_segments: int,
                        max_segment_duration_s: float):
    """Return timeline-compatible chunks and per-segment outcomes, without retries.

    An exception or invalid response is unknown: dispatch may have occurred.
    Validation of the entire plan precedes any provider invocation.
    """
    if (type(max_segments) is not int or max_segments < 1 or
            not _number(max_segment_duration_s) or max_segment_duration_s <= 0 or
            not isinstance(segments, (list, tuple)) or not 1 <= len(segments) <= max_segments):
        raise ValueError('invalid_asr_limits_or_plan')
    previous_end = 0
    for i, segment in enumerate(segments):
        if (not isinstance(segment, AudioSegment) or
                not all(_number(v) for v in (segment.offset_s, segment.duration_s, segment.overlap_s)) or
                segment.offset_s < 0 or not 0 < segment.duration_s <= max_segment_duration_s or
                not 0 <= segment.overlap_s < segment.duration_s or
                (i == 0 and segment.overlap_s != 0) or
                (i > 0 and (segment.offset_s < segments[i-1].offset_s or
                 segment.offset_s != previous_end - segment.overlap_s))):
            raise ValueError('invalid_asr_segment')
        previous_end = segment.offset_s + segment.duration_s
        if not math.isfinite(previous_end):
            raise ValueError('invalid_asr_segment')
    chunks, outcomes = [], []
    for segment in segments:
        try:
            result = provider.transcribe(segment)
            if not isinstance(result, SegmentResult) or result.status not in ('ok', 'failed', 'unknown'):
                raise ValueError('invalid_response')
            if not isinstance(result.segments, tuple) or (result.status != 'ok' and result.segments):
                raise ValueError('invalid_response')
            values = []
            for item in result.segments:
                if not isinstance(item, dict) or set(item) != {'start_s', 'end_s', 'text'}:
                    raise ValueError('invalid_response')
                start, end, text = item['start_s'], item['end_s'], item['text']
                if (not isinstance(text, str) or not text.strip() or
                    not ((start is None and end is None) or
                         (_number(start) and _number(end) and 0 <= start <= end <= segment.duration_s))):
                    raise ValueError('invalid_response')
                values.append(dict(item))
            status = result.status
        except Exception:
            status, values = 'unknown', []
        outcomes.append(status)
        chunks.append(dict(offset_s=segment.offset_s, overlap_s=segment.overlap_s, segments=values))
    return {'chunks': chunks, 'outcomes': outcomes}
