"""Private single-original-WAV coverage producer; no authority issuer.

The host installs this only with existing current processing/material guards.
Unsupported inputs must use the old runner without a completeness claim.
"""
import base64
from copy import deepcopy
import hashlib
import io
import json
import wave

from adapters.multimodal.job_store import ProcessingClient, ProcessingJobStore
from adapters.multimodal.jobs import JobRunner, _fingerprint
from adapters.multimodal.production import MaterialRegistry


class CoverageUnavailable(Exception):
    pass


def wav_input(raw, original):
    original.validate()
    if original.kind != 'original' or original.mime != 'audio/wav':
        raise CoverageUnavailable('original_wav_required')
    if hashlib.sha256(raw).hexdigest() != original.sha256:
        raise CoverageUnavailable('original_bytes_mismatch')
    try:
        with wave.open(io.BytesIO(raw), 'rb') as wav:
            channels, width, rate, frames = wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()
            if wav.getcomptype() != 'NONE' or channels < 1 or width not in (1, 2, 3, 4) or rate < 1 or frames < 1:
                raise CoverageUnavailable('wav_format_unsupported')
            pcm = wav.readframes(frames)
            if len(pcm) != frames * width * channels or wav.readframes(1):
                raise CoverageUnavailable('wav_truncated_or_overflow')
    except (wave.Error, EOFError, ValueError) as exc:
        raise CoverageUnavailable('wav_invalid') from exc
    return dict(sample_rate=rate, total_frames=frames, channels=channels,
                sample_width=width, source_sha256=original.sha256)


def _wire_audio(task):
    try:
        messages = task['payload']['messages']
        audio = [part['input_audio']['data'] for message in messages
                 for part in message.get('content', []) if isinstance(part, dict)
                 and part.get('type') == 'input_audio']
        if len(audio) != 1 or not audio[0].startswith('data:audio/wav;base64,'):
            raise CoverageUnavailable('single_inline_wav_required')
        return base64.b64decode(audio[0].split(',', 1)[1], validate=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise CoverageUnavailable('single_inline_wav_required') from exc


class SingleWavCoverageRunner(JobRunner):
    def __init__(self, client, store, artifact_sink, registry):
        if (type(store) is not ProcessingJobStore or type(client) is not ProcessingClient
                or client._store is not store or type(registry) is not MaterialRegistry
                or getattr(registry.state, 'guard', None) is not store._raw.guard
                or getattr(artifact_sink, '__self__', None) is not store._raw):
            raise CoverageUnavailable('trusted_host_ports_required')
        super().__init__(client, store, artifact_sink)
        self.registry = registry
        self._coverage = None

    def _start(self, task, binding, *, material_ref, track_ids, asynchronous=False,
               max_result_bytes=8 * 1024 * 1024):
        if (asynchronous or material_ref != self.store.material_ref or track_ids != [0]
                or task.get('source_material_ref') is not None or
                task.get('model_id') != 'qwen3-asr-flash'):
            raise CoverageUnavailable('single_original_sync_wav_only')
        # A recovered attempt must use only its saved observation. Even direct
        # callers of this runner cannot attest a prior result from today's input.
        if self.store.load(task['attempt_id']) is not None:
            self._coverage = None
            return super()._start(task, binding, material_ref=material_ref, track_ids=track_ids,
                asynchronous=asynchronous, max_result_bytes=max_result_bytes)
        self.store._check('dispatch')
        self.store._ctx['material_read_guard'].check(material_ref)
        raw = self.registry.content(material_ref)
        observation = wav_input(raw, material_ref)
        frozen = deepcopy(task)
        if _wire_audio(frozen) != raw:
            raise CoverageUnavailable('submitted_input_mismatch')
        op = self.store._op
        self._coverage = dict(version='host-wav-coverage/1', store_id=op.store_id,
            attempt=task['attempt_id'], task_ref=task['task_ref'], original=material_ref.to_dict(),
            provider_binding_sha256=_fingerprint(binding), input=observation,
            parts=[dict(start_frame=0, end_frame=observation['total_frames'],
                        input_sha256=observation['source_sha256'])])
        try:
            return super()._start(frozen, binding, material_ref=material_ref, track_ids=track_ids,
                asynchronous=False, max_result_bytes=max_result_bytes)
        finally:
            self._coverage = None

    def _save(self, job, meta):
        # Commit the observed whole input and the exact returned result in the
        # SAME durable update. Recovery uses JobRunner, not this live instance.
        if self._coverage is not None and meta.get('phase') == 'result_pending':
            coverage = self._coverage
            if (job.attempt_id != coverage['attempt'] or job.task_ref != coverage['task_ref']
                    or meta.get('material_ref') != coverage['original'] or
                    meta.get('binding_fingerprint') != coverage['provider_binding_sha256']):
                raise CoverageUnavailable('archive_binding_mismatch')
            meta['input_coverage'] = dict(coverage, completion_sha256=_result_digest(meta['result']))
        return super()._save(job, meta)


def _result_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
        ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def validate_saved_wav_coverage(store, job, meta, content):
    """Validate an existing attestation; never reconstruct missing coverage.

    The trusted ProcessingJobStore and its recovery guard establish metadata
    provenance. Fresh source observation only checks that saved coverage still
    matches, and cannot create an attestation for a legacy row.
    """
    try:
        if type(store) is not ProcessingJobStore:
            raise ValueError('trusted_store_required')
        store._check('release')
        coverage = meta['input_coverage']
        ref = store.material_ref
        store._ctx['material_read_guard'].check(ref)
        registry = store._ctx['material_registry']
        if (type(registry) is not MaterialRegistry or registry.state.guard is not store._raw.guard):
            raise ValueError('trusted_registry_required')
        observation = wav_input(registry.content(ref), ref)
        expected = dict(version='host-wav-coverage/1', store_id=store._op.store_id,
            attempt=job.attempt_id, task_ref=job.task_ref, original=ref.to_dict(),
            provider_binding_sha256=meta['binding_fingerprint'], input=observation,
            parts=[dict(start_frame=0, end_frame=observation['total_frames'],
                        input_sha256=observation['source_sha256'])],
            completion_sha256=_result_digest(meta['result']))
        if (_result_digest(coverage) != _result_digest(expected)
                or _result_digest(json.loads(content)) != _result_digest(meta['result'])
                or job.state != 'succeeded' or job.model != 'qwen3-asr-flash'
                or job.provider_job_id is not None or meta.get('asynchronous') is not False
                or meta.get('track_ids') != [0] or meta.get('material_ref') != ref.to_dict()
                or meta.get('source_material_ref') is not None or meta.get('derived_relation') is not None):
            raise ValueError('coverage_binding_mismatch')
    except (ValueError, TypeError, KeyError, AttributeError, CoverageUnavailable) as exc:
        raise PermissionError('saved_wav_coverage_invalid') from exc
