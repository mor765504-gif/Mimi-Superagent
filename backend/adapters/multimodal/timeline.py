"""Pure video planning/alignment. Sampling coverage is not continuous viewing.

Chunks: {offset_s, overlap_s, segments: [{start_s, end_s, text}]}.
Segment times are chunk-relative; None means unavailable, never inferred.
These local timeline structures carry capability/v1 locators and evidence kinds;
cross-component evidence/results remain the shared contracts.
"""
from dataclasses import dataclass
import math
import unicodedata
from adapters.capability_contracts.models import locator


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _range(start, end):
    if start is None and end is None:
        return None
    value = {'kind': 'time_range', 'start_s': start, 'end_s': end}
    locator(value)
    return value


def _normalized(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold()
                   if not c.isspace() and not unicodedata.category(c).startswith('P'))


@dataclass(frozen=True)
class Segment:
    start_s: float | None
    end_s: float | None
    text: str
    evidence_id: str | None = None

    def __post_init__(self):
        _range(self.start_s, self.end_s)
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError('segment text required')

    def to_dict(self):
        return dict(text=self.text, locator=_range(self.start_s, self.end_s),
                    evidence_kind='transcript_raw', evidence_id=self.evidence_id)


@dataclass(frozen=True)
class FramePlan:
    timestamps_s: tuple
    uncovered_ranges: tuple
    coverage_ratio: float | None
    gaps: tuple = ()


@dataclass(frozen=True)
class Timeline:
    asr: tuple
    frames: tuple
    subtitles: tuple
    conflicts: tuple
    gaps: tuple

    def to_dict(self):
        return {k: list(getattr(self, k)) for k in ('asr', 'frames', 'subtitles', 'conflicts', 'gaps')}


def frame_coverage(duration_s, timestamps_s, max_coverage_gap_s):
    """Complement of closed nearest-frame coverage intervals in [0,duration]."""
    if duration_s is None:
        return (), None
    covered = sorted((max(0, t - max_coverage_gap_s), min(duration_s, t + max_coverage_gap_s))
                     for t in timestamps_s if 0 <= t <= duration_s)
    cursor, missing = 0.0, []
    for start, end in covered:
        if start > cursor:
            missing.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < duration_s:
        missing.append((cursor, float(duration_s)))
    ratio = 1 - sum(end - start for start, end in missing) / duration_s
    return tuple(missing), ratio


def plan_frames(duration_s, *, frame_budget, max_coverage_gap_s, focus_ranges=()) -> FramePlan:
    if (type(frame_budget) is not int or frame_budget < 1 or not _number(max_coverage_gap_s)
            or max_coverage_gap_s <= 0 or duration_s is not None
            and (not _number(duration_s) or duration_s <= 0)):
        raise ValueError('invalid frame limits or duration')
    if not isinstance(focus_ranges, (list, tuple)):
        raise ValueError('invalid focus ranges')
    ranges = []
    for value in focus_ranges:
        if (not isinstance(value, (list, tuple)) or len(value) != 2
                or not all(_number(x) for x in value) or not 0 <= value[0] < value[1]
                or duration_s is not None and value[1] > duration_s):
            raise ValueError('invalid focus range')
        ranges.append(tuple(value))
    # Merge overlapping focus ranges before distributing a finite frame budget.
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    if not merged:
        merged = [(0, duration_s)] if duration_s is not None else []
    if not merged:
        times = (0.0,)
    else:
        total = sum(e - s for s, e in merged)
        count = min(frame_budget, max(1, math.ceil(total / (2 * max_coverage_gap_s))))
        times = []
        for index in range(count):
            distance = total * ((index + 0.5) / count)
            for start, end in merged:
                if distance <= end - start:
                    times.append(start + distance)
                    break
                distance -= end - start
        times = tuple(times)
    missing, ratio = frame_coverage(duration_s, times, max_coverage_gap_s)
    return FramePlan(times, missing, ratio, ('duration_unknown',) if duration_s is None else ())


def merge_asr_chunks(chunks) -> list[Segment]:
    """Dedup only across chunks, in declared overlap, without rewriting text."""
    output = []  # (segment, chunk index)
    for index, chunk in enumerate(chunks):
        offset, overlap = chunk.get('offset_s', 0), chunk.get('overlap_s', 0)
        if not _number(offset) or offset < 0 or not _number(overlap) or overlap < 0:
            raise ValueError('invalid chunk offset/overlap')
        for value in chunk['segments']:
            start, end = value.get('start_s'), value.get('end_s')
            segment = Segment(start + offset if start is not None else None,
                              end + offset if end is not None else None,
                              value['text'], value.get('evidence_id'))
            duplicates = []
            if segment.start_s is not None and overlap > 0:
                for pos, (previous, prior_chunk) in enumerate(output):
                    if prior_chunk == index or previous.start_s is None:
                        continue
                    # Actual sentence overlap must intersect this chunk's overlap window.
                    left = max(previous.start_s, segment.start_s, offset)
                    right = min(previous.end_s, segment.end_s, offset + overlap)
                    a, b = _normalized(previous.text), _normalized(segment.text)
                    if left < right and a and b and (a in b or b in a):
                        duplicates.append(pos)
            if duplicates:
                candidates = [segment, *(output[pos][0] for pos in duplicates)]
                # Longest observed version; ties retain the earlier original verbatim.
                best = max(reversed(candidates), key=lambda s: len(_normalized(s.text)))
                first = duplicates[0]
                output[first] = (best, index)
                for pos in reversed(duplicates[1:]):
                    del output[pos]
            else:
                output.append((segment, index))
    return [s for s, _ in sorted(output, key=lambda pair: (
        pair[0].start_s is None, pair[0].start_s if pair[0].start_s is not None else 0))]


def align(segments, frames, subtitles) -> Timeline:
    segments = list(segments)
    asr = tuple(s.to_dict() for s in segments)
    gaps = []
    if any(s.start_s is None for s in segments):
        gaps.append('asr_timestamps_unavailable')
    timed = [(i, s) for i, s in enumerate(segments) if s.start_s is not None]
    final = max(timed, key=lambda pair: pair[1].end_s)[0] if timed else None
    aligned = []
    for frame in frames:
        t, duration = frame['t_s'], frame['duration_s']
        loc = _range(t, t + duration)
        owner = next((i for i, s in timed if s.start_s <= t < s.end_s
                      or i == final and t == s.end_s), None)
        aligned.append({**frame, 'locator': loc, 'asr_index': owner})
    captions, conflicts = [], []
    for subtitle in subtitles:
        loc = _range(subtitle['start_s'], subtitle['end_s'])
        caption = dict(text=subtitle['text'], locator=loc, evidence_kind='original',
                       evidence_id=subtitle.get('evidence_id'))
        captions.append(caption)
        for _, segment in timed:
            if (max(segment.start_s, subtitle['start_s']) < min(segment.end_s, subtitle['end_s'])
                    and _normalized(segment.text) != _normalized(subtitle['text'])):
                conflicts.append({'asr': segment.to_dict(), 'subtitle': dict(caption)})
    return Timeline(asr, tuple(aligned), tuple(captions), tuple(conflicts), tuple(gaps))
