"""Host-controlled subtitle/audio/frame analysis; no codecs, uploads or Omni.

The host provides the MediaToolsPort below plus M1/M2/M3 host capabilities.
Derived audio must be a stable, single-track controlled blob on recovery.
video_data_category/audio_data_category default to video/audio; the host owns
these classifications, provider bindings, budgets and attempt identity.
"""
from collections.abc import Mapping
import hashlib
import json
from typing import Protocol

from adapters.capability_contracts import CapabilityResult, EvidenceItem, EvidencePack, MaterialRef
from .asr import transcribe_audio
from .vision import inspect_visual
from .intake import inspect_media, _host_value
from .providers.bailian import BailianError
from .timeline import (Segment, align, plan_frames, merge_asr_chunks, frame_coverage,
                       _number, _range)


class MediaToolsPort(Protocol):
    def probe(self, material_ref: MaterialRef) -> dict: ...
    def extract_audio(self, material_ref: MaterialRef, track_id: str) -> MaterialRef: ...
    def extract_frames(self, material_ref: MaterialRef, timestamps_s) -> list[dict]: ...
    def read_subtitles(self, material_ref: MaterialRef, track_id: str) -> list[dict]: ...


class _HostView:
    def __init__(self, base, **overrides):
        self.base, self.overrides = base, overrides

    def __getattr__(self, key):
        if key in self.overrides:
            return self.overrides[key]
        missing = object()
        value = _host_value(self.base, key, missing)
        if value is missing:
            raise AttributeError(key)
        return value


def _result(status, gap, *, data=None, job_ref=None):
    return CapabilityResult(status, data, (), (gap,), (), job_ref)


def _valid_options(options):
    if not isinstance(options, Mapping) or set(options) - {'language', 'audio_track', 'subtitle_track', 'focus_ranges'}:
        return False
    for key in ('language', 'audio_track', 'subtitle_track'):
        value = options.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            return False
    ranges = options.get('focus_ranges')
    if ranges is not None and (not isinstance(ranges, (list, tuple)) or any(
        not isinstance(r, (list, tuple)) or len(r) != 2 or not all(_number(x) for x in r)
        or not 0 <= r[0] < r[1] for r in ranges)):
        return False
    return True


def _tracks(values, *, subtitle=False):
    return (isinstance(values, (list, tuple)) and all(isinstance(t, Mapping)
        and isinstance(t.get('track_id'), str) and t['track_id'].strip()
        and (t.get('language') is None or isinstance(t['language'], str))
        and (not subtitle or t.get('origin') in ('embedded', 'sidecar')) for t in values)
        and len({t['track_id'] for t in values}) == len(values))


def _identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]


def _item(material, kind, excerpt, loc, suffix, language=None, derivations=()):
    return EvidenceItem('video:' + _identity([material.sha256, suffix]), material, loc,
        excerpt if excerpt and excerpt.strip() else None, kind, language, None, None, None,
        material.fetched_at, (material.blob_ref, *derivations))


def _asr_segments(result, overlap):
    data = result.data if isinstance(result.data, Mapping) else {}
    if isinstance(data.get('chunks'), (tuple, list)):
        # Optional upstream chunks use raw sentences only, with real local times.
        return merge_asr_chunks([{**chunk, 'overlap_s': chunk.get('overlap_s', overlap)}
                                 for chunk in data['chunks']])
    raws = [item for item in data.get('items', ()) if item['evidence_kind'] == 'transcript_raw']
    # M2 emits aggregate raw text first, then each observed sentence. Keep all
    # sentences, including untimed ones, without duplicating the aggregate.
    selected = raws[1:] if len(raws) > 1 else raws
    return [Segment(item['locator']['start_s'] if item.get('locator') else None,
                    item['locator']['end_s'] if item.get('locator') else None,
                    item['excerpt'], item['evidence_id']) for item in selected]


def analyze_video(material_ref: MaterialRef, question: str, options, *, host_ctx, client) -> CapabilityResult:
    if not _valid_options(options):
        return _result('failed', 'invalid_options')
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        return _result('failed', 'invalid_question')
    media = inspect_media(material_ref, host_ctx=host_ctx)
    if media.status != 'ok':
        return CapabilityResult('failed' if media.status == 'partial' else media.status,
                                media.data, media.evidence_refs, media.gaps, (), None)
    if media.data['media_type'] not in ('mp4', 'webm'):
        return _result('failed', 'video_material_required')
    tools = _host_value(host_ctx, 'media_tools')
    if tools is None or not all(callable(getattr(tools, key, None)) for key in
                               ('probe', 'extract_audio', 'extract_frames', 'read_subtitles')):
        return _result('unavailable', 'media_tools_unavailable')
    budget = _host_value(host_ctx, 'frame_budget')
    gap_limit = _host_value(host_ctx, 'max_coverage_gap_s', 30)
    overlap = _host_value(host_ctx, 'asr_chunk_overlap_s', 0)
    try:
        plan_frames(None, frame_budget=budget, max_coverage_gap_s=gap_limit)
        if not _number(overlap) or overlap < 0:
            raise ValueError()
    except ValueError:
        return _result('unavailable', 'invalid_host_limits')
    try:
        probe = tools.probe(material_ref)
    except PermissionError:
        return _result('needs_authorization', 'media_access_denied')
    except Exception:
        return _result('unavailable', 'media_probe_unavailable')
    if (not isinstance(probe, Mapping) or not _tracks(probe.get('audio_tracks'))
            or not _tracks(probe.get('subtitle_tracks'), subtitle=True)):
        return _result('unavailable', 'media_probe_invalid')
    duration = probe.get('duration_s')
    if duration is not None and (not _number(duration) or duration <= 0):
        return _result('unavailable', 'media_probe_invalid')
    try:
        plan = plan_frames(duration, frame_budget=budget, max_coverage_gap_s=gap_limit,
                           focus_ranges=options.get('focus_ranges') or ())
    except ValueError:
        return _result('failed', 'invalid_options')
    subtitles, items, gaps, refs, usages = [], [], list(plan.gaps), [], []
    job_ref, segments, asr_data = None, [], None
    sub_tracks = probe['subtitle_tracks']
    sub_id = options.get('subtitle_track')
    if sub_id is not None and sub_id not in {t['track_id'] for t in sub_tracks}:
        return _result('failed', 'invalid_subtitle_track')
    # No paid subtitle provider; read every original track unless one is selected.
    for track in sub_tracks:
        if sub_id is not None and track['track_id'] != sub_id:
            continue
        try:
            values = tools.read_subtitles(material_ref, track['track_id'])
            if not isinstance(values, (list, tuple)):
                raise ValueError()
            for index, value in enumerate(values):
                loc = _range(value['start_s'], value['end_s'])
                if loc is None or not isinstance(value.get('text'), str) or not value['text'].strip():
                    raise ValueError()
                item = _item(material_ref, 'original', value['text'], loc,
                             ['subtitle', track['track_id'], index, dict(value)], track.get('language'))
                subtitles.append({**value, 'evidence_id': item.evidence_id, 'track_id': track['track_id']})
                items.append(item)
        except PermissionError:
            gaps.append('subtitle_access_denied')
        except Exception:
            gaps.append('subtitles_unavailable')

    def finish(status=None, frames=()):
        timeline = align(segments, frames, subtitles)
        missing, ratio = frame_coverage(duration, [f['t_s'] for f in frames], gap_limit)
        final_gaps = list(dict.fromkeys([*gaps, *timeline.gaps]))
        if missing:
            final_gaps.append('frames_not_covering_full_video')
        if timeline.conflicts:
            final_gaps.append('subtitle_asr_conflicts')
        final_gaps = tuple(dict.fromkeys(final_gaps))
        coverage = 'unknown' if duration is None else 'partial' if final_gaps else 'complete'
        task_ref = _host_value(host_ctx, 'task_ref')
        pack = (EvidencePack(task_ref, tuple(items), timeline.conflicts, final_gaps,
                            {'status': coverage, 'scope': 'video timeline and sampled frames'},
                            material_ref.fetched_at).to_dict() if isinstance(task_ref, str) and task_ref.strip() else None)
        data = dict(timeline=timeline.to_dict(), items=[i.to_dict() for i in items],
            asr=asr_data, frames_seen=len(frames), uncovered_ranges=missing, coverage_ratio=ratio,
            coverage_status=coverage, watched_full_video=bool(duration is not None and not missing
                and frames and not final_gaps), evidence_pack=pack)
        return CapabilityResult(status or ('partial' if final_gaps else 'ok'), data,
            tuple(dict.fromkeys([*refs, *(i.evidence_id for i in items)])), final_gaps,
            tuple(usages), job_ref)

    audio_tracks = probe['audio_tracks']
    audio_id = options.get('audio_track')
    if len(audio_tracks) > 1 and audio_id is None:
        gaps.append('audio_track_selection_required')
        return finish('unknown')
    if audio_id is not None and audio_id not in {t['track_id'] for t in audio_tracks}:
        gaps.append('invalid_audio_track')
        return finish('failed')
    if audio_tracks and audio_id is None:
        audio_id = audio_tracks[0]['track_id']
    binding = _host_value(host_ctx, 'binding')
    visual_binding = _host_value(host_ctx, 'bailian_binding', binding)
    video_category = _host_value(host_ctx, 'video_data_category', 'video')
    audio_category = _host_value(host_ctx, 'audio_data_category', 'audio')
    task_ref, root_attempt = (_host_value(host_ctx, k) for k in ('task_ref', 'attempt_id'))
    if not all(isinstance(v, str) and v.strip() for v in (task_ref, root_attempt)):
        gaps.append('trusted_task_binding_required')
        return finish('needs_authorization')
    # Check video scope before ASR can send audio. M2/M3 also check each actual attempt.
    try:
        client.validate(dict(task_ref=task_ref, attempt_id=root_attempt,
            model_id=_host_value(host_ctx, 'visual_model_id'), data_category=video_category,
            payload={}), visual_binding)
        if audio_tracks and audio_category not in getattr(binding, 'data_policy', ()):
            raise BailianError('data_policy_denied', 'needs_authorization')
    except BailianError as error:
        gaps.append(error.gap)
        return finish(error.status)
    except (AttributeError, TypeError):
        gaps.append('invalid_provider_binding')
        return finish('unavailable')
    if audio_tracks:
        asr_attempt = root_attempt + ':video-asr:' + _identity([material_ref.to_dict(), audio_id, options.get('language')])
        resume = _host_value(host_ctx, 'resume_job_ref')
        if resume is not None:
            if resume != asr_attempt:
                gaps.append('resume_job_binding_mismatch')
                return finish('unknown')
            try:
                row = _host_value(host_ctx, 'job_store').load(resume)
            except Exception:
                gaps.append('job_store_unavailable')
                return finish('unknown')
            if row is None:
                gaps.append('attempt_not_found')
                return finish('unknown')
        try:
            audio = tools.extract_audio(material_ref, audio_id)
        except PermissionError:
            gaps.append('audio_access_denied')
            return finish('needs_authorization')
        except Exception:
            gaps.append('audio_extraction_unavailable')
            return finish('unavailable')
        result = transcribe_audio(audio, {'language': options.get('language')},
            host_ctx=_HostView(host_ctx, attempt_id=asr_attempt, data_category=audio_category), client=client)
        job_ref, asr_data = result.job_ref, result.data
        gaps.extend(result.gaps); refs.extend(result.evidence_refs); usages.extend(result.usage_refs)
        if result.status not in ('ok', 'partial'):
            return finish(result.status)
        for value in result.data.get('items', ()):
            items.append(EvidenceItem.from_dict(value))
        segments = _asr_segments(result, overlap)
        if not segments:
            gaps.append('asr_timestamps_unavailable')
    else:
        gaps.append('audio_track_unavailable')
    try:
        extracted = tools.extract_frames(material_ref, plan.timestamps_s)
        if not isinstance(extracted, (tuple, list)):
            raise ValueError()
        requested = set(plan.timestamps_s)
        seen = set()
        for value in extracted:
            if (not isinstance(value, Mapping) or not _number(value.get('t_s'))
                    or value['t_s'] not in requested or value['t_s'] in seen
                    or not isinstance(value.get('material_ref'), MaterialRef)):
                raise ValueError()
            seen.add(value['t_s'])
    except PermissionError:
        gaps.append('frame_access_denied')
        return finish('needs_authorization')
    except Exception:
        gaps.append('frame_extraction_unavailable')
        return finish('partial')
    frames = []
    for frame in sorted(extracted, key=lambda f: f['t_s']):
        t, image = frame['t_s'], frame['material_ref']
        attempt = root_attempt + ':video-frame:' + _identity([material_ref.sha256, t, question, dict(options)])
        visual = inspect_visual(image, question, {'language': options.get('language')},
            host_ctx=_HostView(host_ctx, attempt_id=attempt, data_category=video_category,
                               bailian_binding=visual_binding), client=client)
        refs.extend(visual.evidence_refs); usages.extend(visual.usage_refs); gaps.extend(visual.gaps)
        if visual.status not in ('ok', 'partial'):
            return finish(visual.status, frames)
        distances = [abs(t - other) for other in plan.timestamps_s if other != t]
        representative = min([gap_limit, *distances])
        loc = _range(t, t + representative)
        visual_items = [EvidenceItem.from_dict(x) for x in visual.data.get('items', ())]
        items.extend(visual_items)
        observation = _item(material_ref, 'derived', None, loc, ['frame', t, question],
                            options.get('language'), (image.blob_ref, *visual.evidence_refs))
        items.append(observation)
        frames.append(dict(t_s=t, duration_s=representative, material_ref=image.to_dict(),
                           evidence_id=observation.evidence_id, visual=visual.data))
    return finish(frames=frames)
