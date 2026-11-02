"""Injected local ASR job driver boundary; no model or transport is configured here.

Drivers implement submit(segment), query(job_id), result(job_id), capabilities().
They own execution and durable job storage. This adapter never retries a call.
"""
from collections.abc import Mapping
import sys
from .d03_asr_contract import AudioSegment, SegmentResult, transcribe_segments


def _validated_segments(segments, duration):
    """Apply the shared contract to the actual result, returning its snapshot."""
    class ResultProvider:
        def transcribe(self, segment):
            return SegmentResult('ok', segments)

    checked = transcribe_segments(ResultProvider(), [AudioSegment(0, duration)],
                                  max_segments=1, max_segment_duration_s=duration)
    if checked['outcomes'] != ['ok']:
        raise ValueError('invalid_asr_result')
    return tuple(checked['chunks'][0]['segments'])


class LocalASRAdapter:
    provider = 'qwen_local'

    def __init__(self, backend=None):
        self.backend = backend

    def capabilities(self):
        if self.backend is None:
            return {'provider': self.provider, 'available': False}
        try:
            value = self.backend.capabilities()
            if not isinstance(value, Mapping):
                raise ValueError
            return {**value, 'provider': self.provider}
        except Exception:
            return {'provider': self.provider, 'available': False}

    def submit(self, segment):
        if self.backend is None:
            return {'status': 'unavailable', 'provider_job_id': None}
        if not isinstance(segment, AudioSegment):
            raise ValueError('invalid_asr_segment')
        try:
            response = self.backend.submit(segment)
        except Exception:
            return {'status': 'unknown', 'provider_job_id': None}
        if not isinstance(response, Mapping):
            return {'status': 'unknown', 'provider_job_id': None}
        job_id = response.get('provider_job_id')
        job_id = job_id if isinstance(job_id, str) and job_id.strip() else None
        status = response.get('status')
        if status not in ('accepted', 'failed', 'unknown') or (status == 'accepted' and job_id is None):
            status = 'unknown'
        return {'status': status, 'provider_job_id': job_id}

    def _read(self, operation, job_id):
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError('invalid_provider_job_id')
        if self.backend is None:
            return {'status': 'unavailable', 'provider_job_id': job_id}
        try:
            response = getattr(self.backend, operation)(job_id)
            if not isinstance(response, Mapping) or response.get('provider_job_id') != job_id:
                raise ValueError
            status = response.get('status')
            if status not in ('accepted', 'running', 'ok', 'failed', 'unknown'):
                raise ValueError
            result = {'status': status, 'provider_job_id': job_id}
            if operation == 'result' and status == 'ok':
                # A direct result lookup has no segment duration available.
                result['segments'] = _validated_segments(response.get('segments'), sys.float_info.max)
            return result
        except Exception:
            return {'status': 'unknown', 'provider_job_id': job_id}

    def query(self, job_id):
        return self._read('query', job_id)

    def result(self, job_id):
        return self._read('result', job_id)

    def transcribe(self, segment):
        submitted = self.submit(segment)
        if submitted['status'] != 'accepted':
            return SegmentResult('failed' if submitted['status'] == 'failed' else 'unknown')
        job_id = submitted['provider_job_id']
        state = self.query(job_id)
        if state['status'] == 'failed':
            return SegmentResult('failed')
        if state['status'] != 'ok':
            return SegmentResult('unknown')
        result = self.result(job_id)
        if result['status'] == 'ok':
            try:
                return SegmentResult('ok', _validated_segments(result['segments'], segment.duration_s))
            except Exception:
                return SegmentResult('unknown')
        return SegmentResult('failed' if result['status'] == 'failed' else 'unknown')


class QwenLocalAdapter(LocalASRAdapter):
    pass
