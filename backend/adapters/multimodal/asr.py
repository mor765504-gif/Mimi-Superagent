"""ASR tool over validated M1 materials and M2 attempts.

Trusted host_ctx extends M1 with binding, job_store, artifact_sink, task_ref,
attempt_id, data_category, audio_profile(ref)->{duration_s, track_ids},
audio_source(ref, track_id, asynchronous=...)->single-track source,
asr_sync_max_duration_s/asr_sync_max_bytes (AUTH-2 capability limits), and
optional max_result_bytes. Optional audio_upload supplies one authorized original for DashScope temporary upload.
A source callback MUST enforce one-object external-data authorization and expiry;
return data:audio/... for sync, an authorized HTTPS object for async.
"""
from collections.abc import Mapping
from contextlib import contextmanager
import hashlib
import math
import signal
import threading
import time
from urllib.parse import urlsplit

from adapters.capability_contracts import CapabilityResult, EvidenceItem, MaterialRef
from .intake import _host_value, _load_material, _failure, _IntakeError, is_safe_fetch_target
from .jobs import JobRunner
from .providers.bailian import BailianBinding, BailianError


def _failure_result(gap, status='unavailable'):
    return CapabilityResult(status, None, (), (gap,), (), None)


def _positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


class _DerivedContext:
    def __init__(self, base, ref, options):
        self.base=base
        self.asr_source_material_ref=ref.to_dict()
        self.asr_source_options=dict(options)
    def __getattr__(self, name):
        missing=object()
        value=_host_value(self.base,name,missing)
        if value is missing: raise AttributeError(name)
        return value
    def get(self, name, default=None):
        return getattr(self, name, default)


class _WaitDeadline(BaseException):
    """Escape transport Exception handlers so they cannot swallow the deadline."""


@contextmanager
def _hard_wait(seconds):
    # The dedicated stdio MCP serves on its main thread. Do not steal an
    # embedding host's active timer, or leave a provider thread running after return.
    if (threading.current_thread() is not threading.main_thread()
            or not hasattr(signal,'setitimer') or any(signal.getitimer(signal.ITIMER_REAL))):
        yield False
        return
    previous=signal.getsignal(signal.SIGALRM)
    def expired(signum,frame):
        raise _WaitDeadline()
    signal.signal(signal.SIGALRM,expired)
    try:
        signal.setitimer(signal.ITIMER_REAL,seconds)
        yield True
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,previous)


def _wait(result, runner, host_ctx):
    """One bounded foreground wait; no resubmit, queue or background worker."""
    limit = _host_value(host_ctx, 'asr_wait_seconds', 600)
    interval = _host_value(host_ctx, 'asr_poll_interval_s', 5)
    if type(limit) not in (int,float) or not math.isfinite(limit) or not 0 <= limit <= 3600 or not _positive(interval):
        return CapabilityResult('failed',None,(),('invalid_asr_wait_limits',),(),result.job_ref)
    if not limit or result.status != 'running':
        return result
    clock = _host_value(host_ctx, 'asr_monotonic', time.monotonic)
    sleep = _host_value(host_ctx, 'asr_sleep', time.sleep)
    deadline = clock() + limit
    previous=result
    try:
        with _hard_wait(limit) as bounded:
            if not bounded:
                return CapabilityResult(result.status,result.data,result.evidence_refs,
                    (*result.gaps,'asr_wait_deadline_unavailable'),result.usage_refs,result.job_ref)
            while result.status == 'running':
                remaining = deadline - clock()
                if remaining <= 0:
                    break
                sleep(min(interval, remaining))
                # Poll I/O also consumes wall time. Do not begin a poll at the deadline.
                remaining = deadline - clock()
                if remaining <= 0:
                    break
                previous=result
                result = runner.resume(result.job_ref, deadline=deadline, clock=clock)
                if clock() >= deadline and result.status not in ('ok','partial','failed','needs_authorization','unavailable'):
                    result=previous
                    break
    except _WaitDeadline:
        result=previous
    if result.status == 'running':
        return CapabilityResult(result.status,result.data,result.evidence_refs,
            (*result.gaps,'asr_wait_timeout'),result.usage_refs,result.job_ref)
    return result


def _options(options):
    if not isinstance(options, Mapping) or set(options) - {'track_id', 'language', 'terms', 'job_ref', '_transcript_target'}:
        return False
    target=options.get('_transcript_target')
    if target is not None and (not isinstance(target,dict) or set(target)!={'mode','transcript_id','expected_revision'} or target['mode'] not in ('new','existing')
            or not isinstance(target['transcript_id'],str) or not target['transcript_id'].strip()
            or type(target['expected_revision']) is not int or target['expected_revision']<0
            or (target['mode']=='new' and target['expected_revision']!=0)
            or (target['mode']=='existing' and target['expected_revision']<1)):
        return False
    if 'track_id' in options and type(options['track_id']) is not int:
        return False
    if 'job_ref' in options and (not isinstance(options['job_ref'],str) or not options['job_ref'].strip()):
        return False
    language = options.get('language')
    terms = options.get('terms', ())
    return ((language is None or isinstance(language, str) and bool(language.strip()))
            and isinstance(terms, (list, tuple)) and len(terms) <= 100
            and all(isinstance(term, str) and 0 < len(term) <= 200 for term in terms))


def _evidence_result(result, material_ref, language):
    if result.status not in ('ok', 'partial') or not result.evidence_refs:
        return result
    response = result.data['provider_result']
    text, sentences, words = None, [], None
    if isinstance(response, Mapping):
        transcripts = response.get('transcripts')
        if isinstance(transcripts, (list, tuple)) and len(transcripts) == 1 and isinstance(transcripts[0], Mapping):
            text = transcripts[0].get('text')
            sentences = transcripts[0].get('sentences', ())
        elif 'choices' in response:
            choices = response['choices']
            if isinstance(choices, (list, tuple)) and len(choices) == 1 and isinstance(choices[0], Mapping):
                message = choices[0].get('message', {})
                text = message.get('content') if isinstance(message, Mapping) else None
    if not isinstance(text, str) or not text.strip():
        return CapabilityResult('partial', {'job': result.data['job']}, result.evidence_refs,
                                (*result.gaps, 'transcript_unavailable'), result.usage_refs, result.job_ref)
    # Whitespace cleanup only, never rewrite negations, numbers, terms or grammar.
    clean = ' '.join(text.split())
    items = []
    seed = hashlib.sha256((result.job_ref + material_ref.sha256).encode()).hexdigest()[:24]
    def item(kind, excerpt, locator=None):
        value = EvidenceItem('asr:' + seed + ':' + str(len(items)), material_ref, locator,
            excerpt, kind, language, None, None, None, material_ref.fetched_at,
            (material_ref.blob_ref, *result.evidence_refs))
        items.append(value.to_dict())
    item('transcript_raw', text)
    item('transcript_clean', clean)
    gaps = list(result.gaps)
    observed_words = []
    if not isinstance(sentences, (list, tuple)):
        gaps.append('sentence_metadata_invalid')
        sentences = ()
    for sentence in sentences:
        if not isinstance(sentence, Mapping) or not isinstance(sentence.get('text'), str):
            gaps.append('sentence_metadata_invalid')
            continue
        start, end = sentence.get('begin_time'), sentence.get('end_time')
        locator = None
        if type(start) in (int, float) and type(end) in (int, float) and math.isfinite(start) and math.isfinite(end) and 0 <= start < end:
            locator = {'kind': 'time_range', 'start_s': start / 1000, 'end_s': end / 1000}
        elif start is not None or end is not None:
            gaps.append('sentence_timestamps_invalid')
        item('transcript_raw', sentence['text'], locator)
        for word in sentence.get('words', ()) if isinstance(sentence.get('words', ()), (list, tuple)) else ():
            if (isinstance(word, Mapping) and isinstance(word.get('text'), str)
                    and type(word.get('begin_time')) in (int, float) and type(word.get('end_time')) in (int, float)
                    and math.isfinite(word['begin_time']) and math.isfinite(word['end_time'])
                    and 0 <= word['begin_time'] < word['end_time']):
                observed_words.append(dict(word))
            else:
                gaps.append('word_timestamps_invalid')
    if observed_words:
        words = observed_words
    data = dict(transcript_raw=text, transcript_clean=clean, word_timestamps=words,
                items=items, track_ids=list(result.data['track_ids']), job=result.data['job'])
    return CapabilityResult('partial' if gaps else 'ok', data,
        (*result.evidence_refs, *(value['evidence_id'] for value in items)),
        tuple(dict.fromkeys(gaps)), result.usage_refs, result.job_ref)


def validate_unknown_recovery(row, material_ref, context, options):
    """Match a current original to a durable uncertain attempt without a send."""
    from .service import arguments_sha256
    if row is None: raise PermissionError('original_attempt_required')
    job, meta = row
    origin = meta.get('processing_binding')
    source = meta.get('source_material_ref')
    relation = meta.get('derived_relation')
    current = material_ref.to_dict()
    principal = origin.get('principal') if isinstance(origin,dict) else None
    expected = {'owner':context['owner_ref'],'chat':context['chat_id'],
                'profile':context['profile_ref'],'host':context['host_ref']}
    if (not isinstance(principal,dict) or any(principal.get(k)!=v for k,v in expected.items()) or
            not isinstance(source,dict) or source.get('sha256') != current['sha256'] or
            source.get('mime') != current['mime'] or source.get('kind') != 'original' or
            source.get('source_ref',{}).get('surface') != 'school-lark' or
            current.get('source_ref',{}).get('surface') != 'school-lark' or
            origin.get('contract') != 'MM-PROCESS/1' or origin.get('operation') != 'transcribe_audio' or
            origin.get('attempt_id') != job.attempt_id or principal.get('task') != job.task_ref or
            origin.get('material_ref') != source or not isinstance(relation,dict) or
            relation.get('parent') != source or relation.get('child') != meta.get('material_ref') or
            relation.get('task') != job.task_ref or relation.get('attempt') != job.attempt_id or
            relation.get('processing_binding') != origin or
            relation.get('arguments') != dict(material_ref=source,options=meta.get('source_options')) or
            origin.get('arguments_sha256') != arguments_sha256(relation['arguments']) or
            meta.get('source_options') != {k:v for k,v in options.items() if k!='job_ref'} or
            job.attempt_id != options.get('job_ref') or job.state != 'unknown' or
            job.provider != 'bailian' or job.provider_job_id is not None or
            meta.get('phase') not in ('submitting','submission_unknown')):
        raise PermissionError('original_uncertain_attempt_mismatch')
    return job


def reconcile_unknown_attempt(material_ref, options, *, host_ctx, envelope):
    """Current-source, independently approved status-only reconciliation."""
    from .service import ProcessingAuthority, processing_binding
    jobs = host_ctx['job_store']; attempt = options['job_ref']
    args = dict(material_ref=material_ref.to_dict(),options=dict(options))
    # Verify current registered bytes before consulting a durable attempt.
    _load_material(material_ref, host_ctx=host_ctx)
    with jobs.operation(attempt_id=attempt,kind='resume') as operation:
        binding=processing_binding(host_ctx,material_ref,'transcribe_audio',args,attempt,operation.store_epoch)
        authority=ProcessingAuthority(host_ctx.get('processing_authority'),envelope,binding,
            grant_ttl_s=host_ctx.get('processing_grant_ttl_s',600))
        authority.check('resume')
        job=validate_unknown_recovery(jobs.load(attempt),material_ref,host_ctx,options)
        if jobs.guard._head()['attempts'].get(attempt,{}).get('claimed') is not True:
            raise PermissionError('original_dispatch_claim_required')
        host_ctx['material_read_guard'].check(material_ref)
        authority.check('release')
        return CapabilityResult('unknown',None,(),('submission_unknown',),(),job.attempt_id)


def reconcile_unknown_original_wav(material_ref, options, *, host_ctx, envelope):
    """Fresh signed current source can inspect, never resend, the same unknown WAV."""
    from copy import deepcopy
    from .production import same_native_original_audio
    from .service import ProcessingAuthority, processing_binding, arguments_sha256
    jobs=host_ctx['job_store'];attempt=options['job_ref']
    _load_material(material_ref,host_ctx=host_ctx)
    with jobs.operation(attempt_id=attempt,kind='resume') as operation:
        row=jobs.load(attempt)
        if row is None:raise PermissionError('original_attempt_required')
        job,meta=row
        if job.state!='unknown':return None
        origin=meta.get('processing_binding');principal=origin.get('principal') if isinstance(origin,dict) else None
        old=meta.get('material_ref'); expected={'owner':host_ctx['owner_ref'],'chat':host_ctx['chat_id'],
            'profile':host_ctx['profile_ref'],'host':host_ctx['host_ref']}
        original_options=deepcopy(dict(options));original_options.pop('job_ref',None)
        original_args=dict(material_ref=old,options=original_options)
        if (not isinstance(principal,dict) or any(principal.get(k)!=v for k,v in expected.items())
                or principal.get('task')!=job.task_ref or origin.get('attempt_id')!=attempt
                or origin.get('material_ref')!=old or origin.get('operation')!='transcribe_audio'
                or origin.get('arguments_sha256')!=arguments_sha256(original_args)
                or not same_native_original_audio(old,material_ref)
                or meta.get('approved_transcript_target')!=options.get('_transcript_target')
                or meta.get('source_material_ref') is not None or meta.get('derived_relation') is not None
                or job.provider_job_id is not None or meta.get('phase') not in ('submitting','submission_unknown')
                or jobs.guard._head()['attempts'].get(attempt,{}).get('claimed') is not True):
            raise PermissionError('original_uncertain_attempt_mismatch')
        args=dict(material_ref=material_ref.to_dict(),options=dict(options))
        binding=processing_binding(host_ctx,material_ref,'transcribe_audio',args,attempt,operation.store_epoch)
        authority=ProcessingAuthority(host_ctx.get('processing_authority'),envelope,binding,
            grant_ttl_s=host_ctx.get('processing_grant_ttl_s',600))
        authority.check('resume');host_ctx['material_read_guard'].check(material_ref);authority.check('release')
        return CapabilityResult('unknown',None,(),('submission_unknown',),(),attempt)


def resume_transcription(attempt_id: str, material_ref: MaterialRef, options, *, host_ctx, client) -> CapabilityResult:
    """Host-authorized read/poll of a bound job, no original/upload needed.

    MCP admission and MaterialRegistry row enforce current owner/category; the
    stored material/options/provider binding must still match. Never reassign
    a missing attempt to a newly generated invocation.
    """
    store = _host_value(host_ctx, 'job_store')
    sink = _host_value(host_ctx, 'artifact_sink')
    binding = _host_value(host_ctx, 'binding')
    if store is None or not callable(sink) or binding != client.binding:
        return _failure_result('asr_host_capability_unavailable')
    try:
        row = store.load(attempt_id)
    except Exception:
        return _failure_result('job_store_unavailable','unknown')
    if row is None:
        return _failure_result('attempt_not_found','unknown')
    job,meta = row
    if meta.get('phase') == 'extracted' and meta.get('derived_relation') is not None:
        # The durable host claim may have committed before the process died.
        # A resumed invocation never turns this prepared row into a fresh send.
        return CapabilityResult('unknown', None, (), ('submission_unknown',), (), attempt_id)
    from .jobs import _options_fingerprint, _fingerprint
    requested = {k:v for k,v in options.items() if k!='job_ref'}
    if meta.get('source_material_ref') == material_ref.to_dict() and meta.get('source_options') == requested:
        material_ref = MaterialRef.from_dict(meta['material_ref'])
        requested = dict(requested,track_id=0)
    if (meta.get('material_ref') != material_ref.to_dict()
            or meta.get('data_category') != _host_value(host_ctx,'data_category')
            or meta.get('binding_fingerprint') != _fingerprint(binding)
            or meta.get('options_fingerprint') != _options_fingerprint({'options':requested})):
        return _failure_result('attempt_binding_mismatch','needs_authorization')
    runner = JobRunner(client,store,sink)
    from .production import PreparedExtractionInvocation
    if (type(_host_value(host_ctx,'extraction_preparation')) is PreparedExtractionInvocation
            and material_ref.kind == 'original' and material_ref.mime == 'audio/wav'
            and isinstance(meta.get('filetrans_input'),dict)):
        from .job_store import ProcessingClient
        from .asr_filetrans_coverage import ObservedBailian, FiletransRunner
        base=client._client
        observed=ObservedBailian(base.binding,base._transport,base.secret_reader,base.usage_sink,
                                 store,_host_value(host_ctx,'material_registry'))
        runner=FiletransRunner(ProcessingClient(observed,store),store,sink,
                               _host_value(host_ctx,'material_registry'))
    result = runner.resume(attempt_id)
    return _evidence_result(result,material_ref,requested.get('language'))


def transcribe_audio(material_ref: MaterialRef, options, *, host_ctx, client) -> CapabilityResult:
    if not _options(options):
        return _failure_result('invalid_asr_options')
    if options.get('job_ref'):
        return resume_transcription(options['job_ref'], material_ref, options, host_ctx=host_ctx, client=client)
    try:
        _, media, intake_gaps = _load_material(material_ref, host_ctx=host_ctx)
    except _IntakeError as error:
        return _failure(error)
    if media['media_type'] in ('m4a','aac','mp4','webm') and not intake_gaps:
        processing_store = _host_value(host_ctx, 'processing_job_store')
        tools = _host_value(host_ctx, 'media_tools')
        if tools is None:
            return _failure_result('audio_extraction_unavailable')
        if processing_store is not None:
            from .media import ExtractionCapabilities, RemoteExtractionCapabilities
            caps = _host_value(host_ctx, 'extraction_capabilities')
            if type(caps) not in (ExtractionCapabilities, RemoteExtractionCapabilities) or caps.tools is not tools:
                return _failure_result('audio_extraction_authority_unavailable')
        try:
            profile = tools.probe(material_ref)
            tracks = [row['track_id'] for row in profile['audio_tracks']]
            selected = options.get('track_id')
            if selected is None:
                if len(tracks)!=1:
                    return _failure_result('explicit_track_selection_required')
                selected=tracks[0]
            if selected not in tracks:
                return _failure_result('invalid_audio_track')
            if processing_store is not None:
                guard = _host_value(host_ctx, 'material_read_guard')
                with caps.extract(material_ref, selected, guard, processing_store) as (_, _, child):
                    return transcribe_audio(child, dict(options, track_id=0),
                        host_ctx=_DerivedContext(host_ctx, material_ref, options), client=client)
            child = tools.extract_audio(material_ref, selected)
        except FileNotFoundError:
            return _failure_result('ffmpeg_unavailable')
        except ValueError as error:
            gap = str(error)
            return _failure_result(gap if gap in ('ffmpeg_unavailable','ffprobe_unavailable','audio_duration_exceeds_limit','media_output_too_large','media_timeout') else 'audio_extraction_failed')
        except PermissionError:
            return _failure_result('audio_access_denied','needs_authorization')
        except Exception:
            return _failure_result('audio_extraction_failed')
        # Transcribe a single derived track. Retain the original binding for restart
        # recovery; caller keeps the original MaterialRef/options and job_ref.
        derived_options = dict(options,track_id=0)
        return transcribe_audio(child,derived_options,
            host_ctx=_DerivedContext(host_ctx,material_ref,options),client=client)
    if media['media_type'] not in ('wav', 'mp3', 'flac', 'ogg') or intake_gaps:
        return _failure_result('audio_material_required')
    binding = _host_value(host_ctx, 'binding')
    profile_reader = _host_value(host_ctx, 'audio_profile')
    source_reader = _host_value(host_ctx, 'audio_source')
    upload_reader = _host_value(host_ctx, 'audio_upload')
    store = _host_value(host_ctx, 'job_store')
    artifact_sink = _host_value(host_ctx, 'artifact_sink')
    duration_limit = _host_value(host_ctx, 'asr_sync_max_duration_s')
    byte_limit = _host_value(host_ctx, 'asr_sync_max_bytes')
    result_limit = _host_value(host_ctx, 'max_result_bytes', 8 * 1024 * 1024)
    if (not isinstance(binding, BailianBinding) or not callable(profile_reader)
            or store is None or not callable(artifact_sink) or not _positive(duration_limit)
            or type(byte_limit) is not int or byte_limit < 1 or type(result_limit) is not int or result_limit < 1):
        return _failure_result('asr_host_capability_unavailable')
    task_ref = _host_value(host_ctx, 'task_ref')
    attempt_id = _host_value(host_ctx, 'attempt_id')
    category = _host_value(host_ctx, 'data_category')
    if not all(isinstance(value, str) and value.strip() for value in (task_ref, attempt_id, category)):
        return _failure_result('trusted_task_binding_required', 'needs_authorization')
    profile, denied = None, False
    try:
        profile = profile_reader(material_ref)
    except PermissionError:
        denied = True
    except Exception:
        pass
    if denied:
        return _failure_result('audio_access_denied', 'needs_authorization')
    if not isinstance(profile, Mapping) or not _positive(profile.get('duration_s')):
        return _failure_result('audio_profile_unavailable')
    tracks = profile.get('track_ids')
    if (not isinstance(tracks, (list, tuple)) or not tracks
            or any(type(track) is not int or track < 0 for track in tracks) or len(set(tracks)) != len(tracks)):
        return _failure_result('audio_tracks_unknown')
    track_id = options.get('track_id')
    if track_id is None:
        if len(tracks) != 1:
            return _failure_result('explicit_track_selection_required')
        track_id = tracks[0]
    if track_id not in tracks:
        return _failure_result('invalid_audio_track')
    asynchronous = profile['duration_s'] > duration_limit or media['size_bytes'] > byte_limit
    if asynchronous and options.get('terms'):
        return _failure_result('filetrans_terms_not_supported')
    model = 'qwen3-asr-flash-filetrans' if asynchronous else 'qwen3-asr-flash'
    task = dict(task_ref=task_ref, attempt_id=attempt_id, model_id=model, data_category=category,
                options=dict(options), payload={}, audio_seconds=profile['duration_s'])
    source_ref = _host_value(host_ctx,'asr_source_material_ref')
    if source_ref is not None:
        task.update(source_material_ref=source_ref,source_options=_host_value(host_ctx,'asr_source_options'))
    try:
        client.validate(task, binding, asynchronous=asynchronous)
    except BailianError as error:
        return _failure_result(error.gap, error.status)
    runner = JobRunner(client, store, artifact_sink)
    # Existing attempts are recovered before asking for a new expiring source.
    row, failed = None, False
    try:
        row = store.load(attempt_id)
    except Exception:
        failed = True
    if failed:
        return _failure_result('job_store_unavailable', 'unknown')
    # Only an admitted, held native preparation may attest whole-WAV coverage.
    # Other formats and existing generic invocations keep their prior runner.
    from .production import PreparedExtractionInvocation
    preparation = _host_value(host_ctx, 'extraction_preparation')
    if (type(preparation) is PreparedExtractionInvocation and material_ref.kind == 'original'
            and material_ref.mime == 'audio/wav' and source_ref is None
            and not asynchronous and track_id == 0 and row is None):
        from .asr_coverage import SingleWavCoverageRunner
        runner = SingleWavCoverageRunner(client, store, artifact_sink,
                                          _host_value(host_ctx, 'material_registry'))
    elif (type(preparation) is PreparedExtractionInvocation and material_ref.kind == 'original'
            and material_ref.mime == 'audio/wav' and source_ref is None
            and asynchronous and track_id == 0 and row is None):
        from .job_store import ProcessingClient
        from .asr_filetrans_coverage import ObservedBailian, FiletransRunner
        base=client._client
        observed=ObservedBailian(base.binding,base._transport,base.secret_reader,base.usage_sink,
                                store,_host_value(host_ctx,'material_registry'))
        client=ProcessingClient(observed,store)
        runner=FiletransRunner(client,store,artifact_sink,_host_value(host_ctx,'material_registry'))
    prepared = getattr(store, 'is_extracted_prepared', None)
    if row is not None and not (callable(prepared) and prepared(attempt_id)):
        result = runner.start(task, binding, material_ref=material_ref, track_ids=[track_id],
                              asynchronous=asynchronous, max_result_bytes=result_limit)
        return _evidence_result(_wait(result,runner,host_ctx), material_ref, options.get('language'))
    source = None
    if asynchronous and callable(upload_reader):
        # The runner persists the attempt before upload/policy/submit. The client
        # reserves once before the first external operation; no URL is persisted.
        task['upload_source'] = lambda: upload_reader(material_ref, track_id)
        payload = {'input': {}, 'parameters': {'enable_itn': False}}
        if options.get('language'):
            payload['parameters']['language'] = options['language']
    else:
        try:
            source = source_reader(material_ref, track_id, asynchronous=asynchronous)
        except Exception:
            pass
        if asynchronous:
            if not is_safe_fetch_target(source) or urlsplit(source).scheme != 'https':
                return _failure_result('authorized_audio_url_unavailable', 'needs_authorization')
            payload = {'input': {'file_url': source}, 'parameters': {'enable_itn': False}}
            if options.get('language'):
                payload['parameters']['language'] = options['language']
        else:
            if not isinstance(source, str) or not source.startswith('data:audio/') or ';base64,' not in source:
                return _failure_result('authorized_audio_source_unavailable', 'needs_authorization')
            payload = {'messages': [{'role': 'user', 'content': [
                        {'type': 'input_audio', 'input_audio': {'data': source}}]}],
                       'asr_options': {'enable_itn': False}}
            if options.get('language'):
                payload['asr_options']['language'] = options['language']
            if options.get('terms'):
                payload['messages'].insert(0, {'role': 'system', 'content': 'Terms: ' + ', '.join(options['terms'])})
    task['payload'] = payload
    result = runner.start(task, binding, material_ref=material_ref, track_ids=[track_id],
                          asynchronous=asynchronous, max_result_bytes=result_limit)
    return _evidence_result(_wait(result,runner,host_ctx), material_ref, options.get('language'))
