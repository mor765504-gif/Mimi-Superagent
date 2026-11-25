"""Video Analysis Skill analyzer (S01 / A06).

Inherits Hermes MIT `youtube-content` timestamp formatting, subtitle/transcript
ingestion, and chunking workflow; reuses `adapters/multimodal` contracts
(`Segment`, `plan_frames`, `align`, `frame_coverage`, `CapabilityResult`); and
enforces `check_skill_external_action_guard` with no default external publish.
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import json
import math
from pathlib import Path
import re
import sys

from adapters.capability_contracts import CapabilityResult
from adapters.multimodal.timeline import Segment, align, frame_coverage, plan_frames
from deploy.mimi_cli.mimi_skill_features import parse_skill_frontmatter

try:
    from deploy.mimi_cli.capabilities import check_skill_external_action_guard
except ImportError:  # Canonical guard lives in mimi_skill_features.
    from deploy.mimi_cli.mimi_skill_features import check_skill_external_action_guard


SKILL_DIR = Path(__file__).resolve().parent
SKILL_MD_PATH = SKILL_DIR / 'SKILL.md'

DEFAULT_MAX_CHARS = 50_000
DEFAULT_CHUNK_CHARS = 40_000
DEFAULT_OVERLAP_CHARS = 2_000

_TIMESTAMP_RE = re.compile(
    r'^(?:(?P<h>\d+):)?(?P<m>\d{1,2}):(?P<s>\d{1,2})(?:[.,](?P<ms>\d{1,3}))?$'
)
_VTT_TAG_RE = re.compile(r'<[^>]+>')


def format_timestamp(seconds: float) -> str:
    """Convert seconds to H:MM:SS or M:SS format (from youtube-content)."""
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f'invalid_timestamp_seconds: {seconds!r}')
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f'{hours}:{minutes:02d}:{secs:02d}'
    return f'{minutes}:{secs:02d}'


def _parse_timestamp_str(raw: str) -> float:
    token = raw.strip()
    match = _TIMESTAMP_RE.fullmatch(token)
    if match:
        hours = int(match.group('h') or 0)
        minutes = int(match.group('m'))
        secs = int(match.group('s'))
        ms_raw = match.group('ms') or '0'
        ms = int(ms_raw.ljust(3, '0'))
        return hours * 3600 + minutes * 60 + secs + ms / 1000.0
    try:
        value = float(token)
    except ValueError as exc:
        raise ValueError(f'invalid_timestamp: {raw!r}') from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError(f'invalid_timestamp: {raw!r}')
    return value


def _build_subtitle_row(
    start_s: float,
    end_s: float,
    text: str,
    *,
    track_id: str,
    language: str | None,
) -> dict | None:
    clean = ' '.join(text.split())
    if not clean:
        return None
    if not math.isfinite(start_s) or not math.isfinite(end_s) or start_s < 0 or end_s < start_s:
        raise ValueError(f'invalid_subtitle_range: {start_s}..{end_s}')
    return {
        'start_s': round(float(start_s), 3),
        'end_s': round(float(end_s), 3),
        'timestamp': format_timestamp(start_s),
        'text': clean,
        'track_id': track_id,
        'language': language,
        'origin': 'sidecar',
    }


def parse_srt(text: str, *, track_id: str = 'srt-0', language: str | None = None) -> list[dict]:
    """Parse SRT subtitle text into timestamped segment dicts."""
    if not isinstance(text, str):
        raise ValueError('srt_text_required')
    rows: list[dict] = []
    blocks = re.split(r'\r?\n\s*\r?\n', text.strip().lstrip('\ufeff'))
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        if '-->' not in lines[0] and len(lines) >= 2 and '-->' in lines[1]:
            lines = lines[1:]
        if '-->' not in lines[0]:
            continue
        left, right = (part.strip() for part in lines[0].split('-->', 1))
        right = right.split()[0]
        start_s = _parse_timestamp_str(left)
        end_s = _parse_timestamp_str(right)
        body = ' '.join(lines[1:])
        row = _build_subtitle_row(start_s, end_s, body, track_id=track_id, language=language)
        if row is not None:
            rows.append(row)
    return rows


def parse_vtt(text: str, *, track_id: str = 'vtt-0', language: str | None = None) -> list[dict]:
    """Parse WebVTT subtitle text into timestamped segment dicts."""
    if not isinstance(text, str):
        raise ValueError('vtt_text_required')
    rows: list[dict] = []
    blocks = re.split(r'\r?\n\s*\r?\n', text.strip().lstrip('\ufeff'))
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        header = lines[0].upper()
        if header.startswith('WEBVTT') or header.startswith('NOTE') or header.startswith('STYLE'):
            continue
        if '-->' not in lines[0] and len(lines) >= 2 and '-->' in lines[1]:
            lines = lines[1:]
        if '-->' not in lines[0]:
            continue
        left, right = (part.strip() for part in lines[0].split('-->', 1))
        right = right.split()[0]
        start_s = _parse_timestamp_str(left)
        end_s = _parse_timestamp_str(right)
        body = _VTT_TAG_RE.sub('', ' '.join(lines[1:]))
        row = _build_subtitle_row(start_s, end_s, body, track_id=track_id, language=language)
        if row is not None:
            rows.append(row)
    return rows


def _extract_json_segment_list(data) -> tuple[list, str | None]:
    if isinstance(data, list):
        return data, None
    if not isinstance(data, Mapping):
        raise ValueError('json_transcript_invalid')
    lang = data.get('language') if isinstance(data.get('language'), str) else None
    if isinstance(data.get('segments'), list):
        return data['segments'], lang
    if isinstance(data.get('items'), list):
        return data['items'], lang
    if isinstance(data.get('transcripts'), list) and data['transcripts']:
        first = data['transcripts'][0]
        if isinstance(first, Mapping) and isinstance(first.get('sentences'), list):
            return first['sentences'], lang
    raise ValueError('json_transcript_missing_segments')


def parse_json_transcript(
    payload: str | Mapping | Sequence,
    *,
    track_id: str = 'json-0',
    language: str | None = None,
) -> list[dict]:
    """Parse JSON transcripts (youtube-content, timeline, or ASR sentence schemas)."""
    data = json.loads(payload) if isinstance(payload, str) else payload
    raw_segments, detected_lang = _extract_json_segment_list(data)
    effective_lang = language or detected_lang
    rows: list[dict] = []
    for seg in raw_segments:
        if not isinstance(seg, Mapping):
            continue
        text = seg.get('text') or seg.get('excerpt') or ''
        if not isinstance(text, str) or not text.strip():
            continue
        locator = seg.get('locator') if isinstance(seg.get('locator'), Mapping) else None
        if locator and locator.get('kind') == 'time_range':
            start_s = float(locator['start_s'])
            end_s = float(locator['end_s'])
        elif 'start_s' in seg and 'end_s' in seg and seg['start_s'] is not None and seg['end_s'] is not None:
            start_s = float(seg['start_s'])
            end_s = float(seg['end_s'])
        elif 'start' in seg and seg['start'] is not None:
            start_s = float(seg['start'])
            duration = float(seg.get('duration') or 0.0)
            end_s = float(seg['end']) if seg.get('end') is not None else start_s + max(0.0, duration)
        elif 'begin_time' in seg and 'end_time' in seg:
            start_s = float(seg['begin_time']) / 1000.0
            end_s = float(seg['end_time']) / 1000.0
        else:
            raise ValueError('json_segment_timestamps_missing')
        row = _build_subtitle_row(start_s, end_s, text, track_id=track_id, language=effective_lang)
        if row is not None:
            rows.append(row)
    return rows


def parse_subtitles(
    source: str | Path,
    *,
    fmt: str | None = None,
    language: str | None = None,
    is_path: bool | None = None,
) -> list[dict]:
    """Parse SRT, VTT, or JSON subtitles from a file path or raw text."""
    path_mode = isinstance(source, Path) if is_path is None else is_path
    if path_mode:
        path = Path(source)
        raw = path.read_text(encoding='utf-8-sig')
        detected_fmt = (fmt or path.suffix.lstrip('.')).lower()
    else:
        raw = str(source)
        detected_fmt = (fmt or '').lower()
        if not detected_fmt:
            stripped = raw.lstrip()
            if stripped.startswith('{') or stripped.startswith('['):
                detected_fmt = 'json'
            elif stripped.upper().startswith('WEBVTT'):
                detected_fmt = 'vtt'
            else:
                detected_fmt = 'srt'

    if detected_fmt == 'srt':
        return parse_srt(raw, language=language)
    if detected_fmt == 'vtt':
        return parse_vtt(raw, language=language)
    if detected_fmt == 'json':
        return parse_json_transcript(raw, language=language)
    raise ValueError(f'unsupported_subtitle_format: {detected_fmt}')


def chunk_transcript(
    segments_or_text: Sequence[Mapping] | str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    chunk_chars: int = DEFAULT_CHUNK_CHARS,
    overlap_chars: int = DEFAULT_OVERLAP_CHARS,
) -> list[dict]:
    """Chunk long transcripts (~50K threshold -> ~40K chunks with ~2K overlap)."""
    if max_chars <= 0 or chunk_chars <= 0 or overlap_chars < 0 or overlap_chars >= chunk_chars:
        raise ValueError('invalid_chunk_limits')

    if isinstance(segments_or_text, str):
        full_text = segments_or_text.strip()
        if not full_text:
            return []
        if len(full_text) <= max_chars:
            return [{
                'chunk_index': 0,
                'text': full_text,
                'char_count': len(full_text),
                'start_s': None,
                'end_s': None,
                'start_timestamp': None,
                'end_timestamp': None,
            }]
        chunks = []
        step = chunk_chars - overlap_chars
        offset = 0
        while offset < len(full_text):
            piece = full_text[offset:offset + chunk_chars]
            chunks.append({
                'chunk_index': len(chunks),
                'text': piece,
                'char_count': len(piece),
                'start_s': None,
                'end_s': None,
                'start_timestamp': None,
                'end_timestamp': None,
            })
            if offset + chunk_chars >= len(full_text):
                break
            offset += step
        return chunks

    segments = list(segments_or_text)
    if not segments:
        return []
    full_text = ' '.join(str(seg['text']).strip() for seg in segments if str(seg.get('text', '')).strip())
    if not full_text:
        return []
    if len(full_text) <= max_chars:
        start_s = segments[0].get('start_s')
        end_s = segments[-1].get('end_s')
        return [{
            'chunk_index': 0,
            'text': full_text,
            'char_count': len(full_text),
            'start_s': start_s,
            'end_s': end_s,
            'start_timestamp': format_timestamp(start_s) if start_s is not None else None,
            'end_timestamp': format_timestamp(end_s) if end_s is not None else None,
        }]

    chunks: list[dict] = []
    idx = 0
    while idx < len(segments):
        buf: list[str] = []
        char_count = 0
        end_idx = idx
        while end_idx < len(segments):
            piece = str(segments[end_idx].get('text', '')).strip()
            added = len(piece) + (1 if buf else 0)
            if buf and char_count + added > chunk_chars:
                break
            buf.append(piece)
            char_count += added
            end_idx += 1
        start_s = segments[idx].get('start_s')
        end_s = segments[end_idx - 1].get('end_s')
        joined = ' '.join(buf)
        chunks.append({
            'chunk_index': len(chunks),
            'text': joined,
            'char_count': len(joined),
            'start_s': start_s,
            'end_s': end_s,
            'start_timestamp': format_timestamp(start_s) if start_s is not None else None,
            'end_timestamp': format_timestamp(end_s) if end_s is not None else None,
        })
        if end_idx >= len(segments):
            break
        # Step back by overlap_chars worth of segments so context is preserved.
        overlap_acc = 0
        next_idx = end_idx
        while next_idx > idx + 1 and overlap_acc < overlap_chars:
            next_idx -= 1
            overlap_acc += len(str(segments[next_idx].get('text', '')).strip()) + 1
        idx = max(idx + 1, next_idx)
    return chunks


def load_skill_metadata(skill_md_path: Path = SKILL_MD_PATH) -> dict:
    """Load YAML frontmatter metadata from SKILL.md."""
    raw = Path(skill_md_path).read_text(encoding='utf-8-sig')
    return parse_skill_frontmatter(raw)


def guard_external_action(
    action: str,
    *,
    user_confirmed: bool = False,
    skill_meta: dict | None = None,
) -> dict | None:
    """Enforce check_skill_external_action_guard (default-block external sends)."""
    meta = skill_meta if skill_meta is not None else load_skill_metadata()
    return check_skill_external_action_guard(meta, action, user_confirmed=user_confirmed)


def plan_storyboard_frames(
    duration_s: float | None,
    *,
    frame_budget: int = 12,
    max_coverage_gap_s: float = 30.0,
    focus_ranges: tuple = (),
) -> dict:
    """Plan storyboard/keyframe sampling timestamps using adapters/multimodal/timeline."""
    plan = plan_frames(
        duration_s,
        frame_budget=frame_budget,
        max_coverage_gap_s=max_coverage_gap_s,
        focus_ranges=focus_ranges,
    )
    return {
        'timestamps_s': list(plan.timestamps_s),
        'timestamps_formatted': [format_timestamp(t) for t in plan.timestamps_s],
        'uncovered_ranges': [list(r) for r in plan.uncovered_ranges],
        'coverage_ratio': plan.coverage_ratio,
        'gaps': list(plan.gaps),
    }


def _coerce_asr_segments(asr_segments: Sequence[Segment | Mapping] | None) -> list[Segment]:
    if not asr_segments:
        return []
    result: list[Segment] = []
    for item in asr_segments:
        if isinstance(item, Segment):
            result.append(item)
        elif isinstance(item, Mapping):
            result.append(
                Segment(
                    item.get('start_s'),
                    item.get('end_s'),
                    str(item.get('text', '')),
                    item.get('evidence_id'),
                )
            )
        else:
            raise ValueError('invalid_asr_segment')
    return result


def _normalize_visual_frames(visual_frames: Sequence[Mapping] | None) -> list[dict]:
    if not visual_frames:
        return []
    normalized: list[dict] = []
    for frame in visual_frames:
        if not isinstance(frame, Mapping) or 't_s' not in frame:
            raise ValueError('invalid_visual_frame')
        t_s = float(frame['t_s'])
        duration_s = float(frame.get('duration_s') or 1.0)
        if not math.isfinite(t_s) or t_s < 0 or not math.isfinite(duration_s) or duration_s < 0:
            raise ValueError('invalid_visual_frame_timing')
        entry = dict(frame)
        entry['t_s'] = t_s
        entry['duration_s'] = duration_s
        entry['timestamp'] = format_timestamp(t_s)
        entry['evidence_kind'] = frame.get('evidence_kind', 'derived')
        normalized.append(entry)
    normalized.sort(key=lambda item: item['t_s'])
    return normalized


def analyze_video_skill(
    *,
    subtitle_path: str | Path | None = None,
    subtitle_text: str | None = None,
    subtitle_format: str | None = None,
    asr_segments: Sequence[Segment | Mapping] | None = None,
    visual_frames: Sequence[Mapping] | None = None,
    duration_s: float | None = None,
    frame_budget: int = 12,
    max_coverage_gap_s: float = 30.0,
    focus_ranges: tuple = (),
    language: str | None = None,
    output_format: str = 'summary',
    external_action: str | None = None,
    user_confirmed_external: bool = False,
    video_path: str | Path | None = None,
) -> CapabilityResult:
    """Analyze available transcript/ASR/visual-frame evidence without fabrication.

    Keeps `transcript_segments` strictly separate from `visual_frames`, preserves
    source timestamps, reports `coverage_gaps` / `unavailable` modalities, and
    blocks unconfirmed external publishing via `check_skill_external_action_guard`.
    """
    if external_action:
        blocked = guard_external_action(
            external_action,
            user_confirmed=user_confirmed_external,
        )
        if blocked is not None:
            return CapabilityResult(
                'needs_authorization',
                {
                    'blocked_action': external_action,
                    'guard': blocked,
                    'external_publish_default': False,
                },
                (),
                ('explicit_external_action_required',),
                (),
                None,
            )

    gaps: list[str] = []
    unavailable: list[str] = []

    if video_path is not None and not Path(video_path).is_file():
        gaps.append('video_file_unavailable')
        unavailable.append('video_file')

    subtitles: list[dict] = []
    if subtitle_path is not None:
        sub_path = Path(subtitle_path)
        if not sub_path.is_file():
            gaps.append('subtitle_file_unavailable')
            unavailable.append('subtitles')
        else:
            subtitles = parse_subtitles(
                sub_path,
                fmt=subtitle_format,
                language=language,
                is_path=True,
            )
    elif subtitle_text is not None:
        subtitles = parse_subtitles(
            subtitle_text,
            fmt=subtitle_format,
            language=language,
            is_path=False,
        )

    if not subtitles and 'subtitles' not in unavailable:
        gaps.append('subtitles_unavailable')
        unavailable.append('subtitles')

    asr_objs = _coerce_asr_segments(asr_segments)
    if not asr_objs:
        gaps.append('asr_unavailable')
        unavailable.append('asr')

    frames = _normalize_visual_frames(visual_frames)
    if not frames:
        gaps.append('visual_frames_unavailable')
        unavailable.append('visual_frames')

    frame_plan = plan_storyboard_frames(
        duration_s,
        frame_budget=frame_budget,
        max_coverage_gap_s=max_coverage_gap_s,
        focus_ranges=focus_ranges,
    )
    gaps.extend(frame_plan['gaps'])

    timeline = align(asr_objs, frames, subtitles)
    gaps.extend(timeline.gaps)
    if timeline.conflicts:
        gaps.append('subtitle_asr_conflicts')

    missing_ranges: tuple = ()
    coverage_ratio: float | None = None
    if duration_s is not None:
        missing_ranges, coverage_ratio = frame_coverage(
            duration_s,
            [frame['t_s'] for frame in frames],
            max_coverage_gap_s,
        )
        if missing_ranges:
            gaps.append('frames_not_covering_full_video')

    combined_for_chunking = subtitles or [
        {
            'start_s': seg.start_s,
            'end_s': seg.end_s,
            'text': seg.text,
        }
        for seg in asr_objs
    ]
    chunks = chunk_transcript(combined_for_chunking)
    full_text = ' '.join(item['text'] for item in combined_for_chunking).strip()
    timestamped_text = '\n'.join(
        f"{format_timestamp(item['start_s']) if item.get('start_s') is not None else '??:??'} {item['text']}"
        for item in combined_for_chunking
    )

    asr_rows = [
        {
            **row,
            'timestamp': (
                format_timestamp(row['locator']['start_s'])
                if row.get('locator') and row['locator'].get('start_s') is not None
                else None
            ),
        }
        for row in timeline.asr
    ]

    dedup_gaps = tuple(dict.fromkeys(gaps))
    dedup_unavailable = list(dict.fromkeys(unavailable))
    has_any_evidence = bool(subtitles or asr_objs or frames)

    if not has_any_evidence:
        status = 'unavailable'
    elif dedup_gaps:
        status = 'partial'
    else:
        status = 'ok'

    data = {
        'skill': 'video-analysis',
        'output_format': output_format,
        'transcript_segments': {
            'subtitles': subtitles,
            'asr': asr_rows,
            'chunks': chunks,
            'full_text': full_text,
            'timestamped_text': timestamped_text,
        },
        'visual_frames': list(timeline.frames),
        'frame_plan': frame_plan,
        'timeline': timeline.to_dict(),
        'conflicts': list(timeline.conflicts),
        'coverage_gaps': list(dedup_gaps),
        'unavailable': dedup_unavailable,
        'uncovered_ranges': [list(r) for r in missing_ranges],
        'coverage_ratio': coverage_ratio,
        'external_publish_default': False,
    }
    return CapabilityResult(status, data, (), dedup_gaps, (), None)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='python -m deploy.hermes.skills.video-analysis.analyzer',
        description='Analyze local video subtitles/transcripts and optional storyboard plans.',
    )
    parser.add_argument('--subtitle', help='Path to local .srt, .vtt, or .json transcript file')
    parser.add_argument('--format', dest='subtitle_format', choices=('srt', 'vtt', 'json'), default=None)
    parser.add_argument('--video', dest='video_path', default=None, help='Optional local video path')
    parser.add_argument('--duration', type=float, default=None, help='Video duration in seconds')
    parser.add_argument('--frame-budget', type=int, default=12, help='Max storyboard frames to plan')
    parser.add_argument('--max-gap', type=float, default=30.0, help='Max coverage gap in seconds')
    parser.add_argument('--language', default=None, help='Optional language code')
    parser.add_argument('--output-format', default='summary', help='Requested output format label')
    parser.add_argument('--external-action', default=None, help='Optional guarded external action')
    parser.add_argument('--confirm-external', action='store_true', help='Explicit user confirmation')
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    result = analyze_video_skill(
        subtitle_path=args.subtitle,
        subtitle_format=args.subtitle_format,
        video_path=args.video_path,
        duration_s=args.duration,
        frame_budget=args.frame_budget,
        max_coverage_gap_s=args.max_gap,
        language=args.language,
        output_format=args.output_format,
        external_action=args.external_action,
        user_confirmed_external=args.confirm_external,
    )
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    if result.status == 'needs_authorization':
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
