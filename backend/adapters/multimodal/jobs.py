"""Provider attempts, not a queue or database. Core implements these host ports.

create is atomic (False on existing attempt); save/load are durable and fenced
by the host's single writer. Artifact sink and usage_sink.record_once MUST use
attempt_id as their durable idempotency key, including across crashes between
an external port's acknowledgement and saving its reference here.

capability/v1 has no prepared state: before sending we persist state=unknown
plus host-only phase=submitting. A crash there cannot authorize resubmission.
"""
from dataclasses import replace
import hashlib
import json
import math
import time
from typing import Protocol

from adapters.capability_contracts import CapabilityResult, MaterialRef, ProviderJob, may_resubmit
from .providers.bailian import BailianError
from .production import MMRecoveryError, MaterialAuthorityUnavailable


class JobStorePort(Protocol):
    def create(self, job: ProviderJob, metadata: dict) -> bool: ...
    def load(self, attempt_id: str) -> tuple[ProviderJob, dict] | None: ...
    def save(self, job: ProviderJob, metadata: dict) -> None: ...


class _StoreError(Exception):
    pass


def _fingerprint(binding):
    values = [binding.provider, binding.region, binding.workspace_id,
              binding.openai_base_url, binding.dashscope_base_url, list(binding.allowed_model_ids),
              binding.credential_ref, list(binding.data_policy), binding.budget_ref]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def _options_fingerprint(task):
    return hashlib.sha256(json.dumps(task.get('options', {}), sort_keys=True).encode()).hexdigest()


def _cap(status, job=None, *, data=None, gaps=()):
    return CapabilityResult(status, data, job.artifact_refs if job else (),
                            tuple(dict.fromkeys(gaps)), job.usage_refs if job else (),
                            job.attempt_id if job else None)


class JobRunner:
    def __init__(self, client, store: JobStorePort, artifact_sink):
        self.client, self.store, self.artifact_sink = client, store, artifact_sink

    def _execute(self, attempt_id, kind, action, material_ref=None):
        # Fail closed for all production and injected ports without an explicit
        # lifecycle/release binding. A generic Share JobStore stays generic.
        if not all(callable(getattr(self.store, name, None)) for name in
                   ('operation', 'provider_call', 'claim_dispatch', 'release_result')):
            return CapabilityResult('unavailable', None, (), ('mm_recovery_guard_unavailable',), (), attempt_id)
        try:
            with self.store.operation(attempt_id=attempt_id, kind=kind) as operation:
                candidate = action()
                result_material = getattr(self.store, 'result_material_ref', None)
                ref = material_ref or (result_material(attempt_id) if callable(result_material)
                                       else getattr(self.store, 'material_ref', None))
                if ref is None:
                    return CapabilityResult('unavailable', None, (), ('mm_release_binding_unavailable',), (), attempt_id)
                try:
                    released = self.store.release_result(candidate, material_ref=ref,
                        attempt_id=attempt_id, store_epoch=operation.store_epoch)
                    if not isinstance(released, CapabilityResult):
                        raise MaterialAuthorityUnavailable()
                    # Rejection cannot accidentally preserve a candidate's text,
                    # download/artifact refs, temporary URLs or usage refs.
                    if released.status in ('needs_authorization', 'unavailable'):
                        return CapabilityResult(released.status, None, (), released.gaps, (), attempt_id)
                    return released
                except PermissionError:
                    return CapabilityResult('needs_authorization', None, (),
                        ('current_material_authority_required',), (), attempt_id)
                except MMRecoveryError:
                    raise
                except Exception:
                    return CapabilityResult('unavailable', None, (),
                        ('current_material_authority_unavailable',), (), attempt_id)
        except PermissionError:
            return CapabilityResult('needs_authorization', None, (),
                ('current_material_authority_required',), (), attempt_id)
        except MMRecoveryError as error:
            return CapabilityResult(error.status, None, (), (error.gap,), (), attempt_id)

    def start(self, task, binding, *, material_ref: MaterialRef, track_ids,
              asynchronous=False, max_result_bytes=8 * 1024 * 1024) -> CapabilityResult:
        return self._execute(task['attempt_id'], 'start', lambda: self._start(task, binding,
            material_ref=material_ref, track_ids=track_ids, asynchronous=asynchronous,
            max_result_bytes=max_result_bytes), material_ref)

    def resume(self, attempt_id: str, *, deadline=None, clock=time.monotonic) -> CapabilityResult:
        return self._execute(attempt_id, 'resume', lambda: self._resume(attempt_id, deadline=deadline, clock=clock))

    def _load(self, attempt_id):
        result = None
        failed = False
        try:
            result = self.store.load(attempt_id)
        except MMRecoveryError:
            raise
        except Exception:
            failed = True
        if failed:
            raise _StoreError()
        return result

    def _save(self, job, meta):
        failed = False
        try:
            self.store.save(job, meta)
        except MMRecoveryError:
            raise
        except Exception:
            failed = True
        if failed:
            raise _StoreError()
        return job

    def _usage(self, job, meta):
        if job.usage_refs:
            return job
        value = meta.get('usage')
        record = dict(provider=job.provider, model=job.model, task_ref=job.task_ref,
                      provider_job_id=job.provider_job_id, track_ids=meta['track_ids'],
                      reserved_audio_seconds=meta.get('reserved_audio_seconds'),
                      upload_billing_status='unknown' if meta.get('temporary_upload') else 'not_applicable',
                      usage=value, usage_status='known' if isinstance(value, dict) and value else 'unknown')
        usage_ref = None
        try:
            usage_ref = self.client.usage_sink.record_once(job.attempt_id, record)
        except MMRecoveryError:
            raise
        except Exception:
            pass
        if not isinstance(usage_ref, str) or not usage_ref:
            meta['gaps'] = list(dict.fromkeys([*meta.get('gaps', []), 'usage_record_pending']))
            self._save(job, meta)
            return job
        meta['gaps'] = [gap for gap in meta.get('gaps', []) if gap != 'usage_record_pending']
        if record['usage_status'] == 'unknown':
            meta['gaps'] = list(dict.fromkeys([*meta.get('gaps', []), 'usage_unknown']))
        return self._save(replace(job, usage_refs=(usage_ref,)), meta)

    def _view(self, job, meta, *, gaps=()):
        gaps = (*meta.get('gaps', ()), *gaps)
        data = {'job': job.to_dict(), 'provider_result': meta.get('result'),
                'track_ids': meta['track_ids']}
        if job.state in ('accepted', 'running'):
            return _cap('running', job, data=data, gaps=gaps)
        if job.state == 'unknown':
            return _cap('unknown', job, data=data, gaps=(*gaps, 'submission_unknown'))
        if job.state in ('failed', 'cancelled'):
            return _cap(meta.get('failure_status', 'failed'), job, data=data,
                        gaps=(*gaps, meta.get('failure_gap', 'provider_' + job.state)))
        if not job.artifact_refs:
            gaps = (*gaps, 'result_needs_refetch')
        return _cap('partial' if gaps else 'ok', job, data=data, gaps=gaps)

    def _start(self, task, binding, *, material_ref: MaterialRef, track_ids,
              asynchronous=False, max_result_bytes=8 * 1024 * 1024) -> CapabilityResult:
        """Atomic first submission or recovery. Never retry an existing attempt."""
        job = None
        try:
            validate_binding = getattr(self.store, 'validate_binding', None)
            if callable(validate_binding):
                validate_binding(material_ref, source_material_ref=task.get('source_material_ref'))
            existing = self._load(task['attempt_id'])
            prepared_check = getattr(self.store, 'is_extracted_prepared', None)
            prepared = existing is not None and callable(prepared_check) and prepared_check(task['attempt_id'])
            if existing is not None and not prepared:
                job, meta = existing
                if (job.task_ref != task['task_ref'] or job.model != task['model_id']
                        or meta['material_ref'] != material_ref.to_dict()
                        or meta['track_ids'] != list(track_ids)
                        or meta['binding_fingerprint'] != _fingerprint(binding)
                        or meta['options_fingerprint'] != _options_fingerprint(task)
                        or meta['data_category'] != task['data_category']):
                    return _cap('needs_authorization', job, gaps=('attempt_binding_mismatch',))
                return self._resume(job.attempt_id)
            # Target absence is not submission evidence. Before create/RPC the
            # external current host record must atomically grant the first claim.
            if not may_resubmit(None):
                return _cap('unknown', gaps=('submission_unknown',))
            job = ProviderJob(task['task_ref'], task['attempt_id'], None, binding.provider,
                              task['model_id'], 'unknown', (), ())
            meta = dict(phase='submitting', binding_fingerprint=_fingerprint(binding),
                        options_fingerprint=_options_fingerprint(task),
                        material_ref=material_ref.to_dict(), track_ids=list(track_ids),
                        data_category=task['data_category'], asynchronous=asynchronous,
                        max_result_bytes=max_result_bytes, result=None, usage=None, gaps=[],
                        temporary_upload=callable(task.get('upload_source')),
                        reserved_audio_seconds=math.ceil(task['audio_seconds'])
                            if asynchronous and 'audio_seconds' in task else None)
            if task.get('source_material_ref') is not None:
                meta.update(source_material_ref=task['source_material_ref'],source_options=task['source_options'])
            self.store.claim_dispatch(job.attempt_id)
            created = None
            try:
                if prepared:
                    self.store.start_extracted(job, meta)
                    created = True
                else:
                    created = self.store.create(job, meta)
            except MMRecoveryError:
                raise
            except Exception:
                pass
            if created is None:
                raise _StoreError()
            if not created:
                if self._load(job.attempt_id) is None:
                    return _cap('unknown', job, gaps=('attempt_not_found',))
                return self._start(task, binding, material_ref=material_ref, track_ids=track_ids,
                                  asynchronous=asynchronous, max_result_bytes=max_result_bytes)
            try:
                with self.store.provider_call():
                    response = (self.client.submit if asynchronous else self.client.request)(task, binding)
            except BailianError as error:
                meta['sent_attempt'] = error.sent
                if error.ambiguous:
                    meta['phase'] = 'submission_unknown'
                    self._save(job, meta)
                    job = self._usage(job, meta)
                    return self._view(job, meta, gaps=(error.gap,))
                meta.update(phase='rejected', failure_gap=error.gap, failure_status=error.status)
                job = self._save(replace(job, state='failed'), meta)
                if error.sent:
                    job = self._usage(job, meta)
                return self._view(job, meta)
            meta['sent_attempt'] = True
            meta['usage'] = response.get('usage')
            if asynchronous:
                output = response.get('output')
                task_id = output.get('task_id') if isinstance(output, dict) else None
                if not isinstance(task_id, str) or not task_id.strip():
                    meta['phase'] = 'submission_unknown'
                    job = self._usage(self._save(job, meta), meta)
                    return self._view(job, meta)
                # An accepted task ID is not complete, even if a submit response
                # claims success. Poll and archive the verified result separately.
                meta['phase'] = 'accepted'
                job = self._save(replace(job, provider_job_id=task_id, state='accepted'), meta)
                return self._view(job, meta)
            meta.update(phase='result_pending', result=response)
            job = self._save(replace(job, state='succeeded'), meta)
            job = self._usage(job, meta)
            return self._archive(job, meta, json.dumps(response, ensure_ascii=False).encode())
        except _StoreError:
            return _cap('unknown', job, gaps=('job_store_unavailable',))

    def _archive(self, job, meta, content):
        if job.model == 'qwen3-asr-flash' and 'input_coverage' in meta:
            from .asr_coverage import validate_saved_wav_coverage
            validate_saved_wav_coverage(self.store, job, meta, content)
        ref = None
        if len(content) > meta['max_result_bytes']:
            return self._view(job, meta, gaps=('result_too_large',))
        try:
            ref = self.artifact_sink(attempt_id=job.attempt_id,
                material_ref=MaterialRef.from_dict(meta['material_ref']), content=content, mime='application/json')
        except MMRecoveryError:
            raise
        except Exception:
            pass
        if not isinstance(ref, str) or not ref or ref.startswith(('http:', 'https:')):
            return self._view(job, meta, gaps=('artifact_store_unavailable',))
        meta['phase'] = 'archived'
        meta.pop('result_gap', None)
        # Only result bytes in host-controlled evidence storage qualify as an
        # artifact. The temporary URL is never stored or returned as evidence.
        job = self._save(replace(job, artifact_refs=(ref,)), meta)
        return self._view(job, meta)

    def _defer(self, job, meta, gap):
        meta.update(phase='result_needs_refetch', result_gap=gap)
        self._save(job, meta)
        return self._view(job, meta, gaps=(gap,))

    def _resume(self, attempt_id: str, *, deadline=None, clock=time.monotonic) -> CapabilityResult:
        """Recover an attempt. Missing or unknown-without-ID never means retry."""
        job = None
        try:
            row = self._load(attempt_id)
            if row is None:
                return _cap('unknown', gaps=('attempt_not_found',))
            job, meta = row
            if meta['binding_fingerprint'] != _fingerprint(self.client.binding):
                return _cap('needs_authorization', job, gaps=('attempt_binding_mismatch',))
            if job.state in ('failed', 'cancelled') or job.artifact_refs:
                if not job.usage_refs and (job.state == 'succeeded' or meta.get('sent_attempt')):
                    job = self._usage(job, meta)
                return self._view(job, meta)
            if not job.provider_job_id:
                if job.state == 'succeeded' and meta.get('result') is not None:
                    job = self._usage(job, meta)
                    return self._archive(job, meta, json.dumps(meta['result'], ensure_ascii=False).encode())
                # Deliberately do not use may_resubmit(failed) to retry a task:
                # even a known failure needs a new, host-authorized attempt.
                if not job.usage_refs:
                    job = self._usage(job, meta)
                return self._view(job, meta)
            try:
                bounded = {'deadline':deadline,'clock':clock} if deadline is not None else {}
                with self.store.provider_call():
                    response = self.client.poll(job.provider_job_id, self.client.binding, **bounded)
            except BailianError as error:
                return _cap('unknown', job, gaps=(error.gap,))
            output = response.get('output', {})
            if not isinstance(output, dict) or output.get('task_id', job.provider_job_id) != job.provider_job_id:
                return _cap('unknown', job, gaps=('provider_job_mismatch',))
            states = {'PENDING': 'accepted', 'RUNNING': 'running', 'SUCCEEDED': 'succeeded',
                      'FAILED': 'failed', 'CANCELED': 'cancelled', 'CANCELLED': 'cancelled', 'UNKNOWN': 'unknown'}
            state = states.get(output.get('task_status'))
            if state is None:
                return _cap('unknown', job, gaps=('provider_state_unknown',))
            if job.state == 'succeeded' and state != 'succeeded':
                return self._view(job, meta, gaps=('provider_state_regression',))
            meta['phase'] = 'result_pending' if state == 'succeeded' else state
            if isinstance(response.get('usage'), dict) and response['usage']:
                meta['usage'] = response['usage']
            job = self._save(replace(job, state=state), meta)
            if state in ('accepted', 'running'):
                return self._view(job, meta)
            if state == 'unknown':
                return self._view(job, meta)
            job = self._usage(job, meta)
            if state != 'succeeded':
                return self._view(job, meta)
            # C0 Qwen filetrans puts the URL in output.result. Keep direct URL
            # and legacy one-file results manifests compatible. A malformed
            # result object must not silently fall back to another manifest.
            if 'result' in output:
                results = [output['result']]
            elif isinstance(output.get('transcription_url'), str):
                results = [{'transcription_url': output['transcription_url']}]
            else:
                results = output.get('results')
            if (not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict)
                    or results[0].get('subtask_status', 'SUCCEEDED') != 'SUCCEEDED'):
                return self._view(job, meta, gaps=('result_manifest_invalid',))
            result_url = results[0].get('transcription_url')
            try:
                with self.store.provider_call():
                    content = self.client.fetch_result(result_url, self.client.binding,
                                                       max_bytes=meta['max_result_bytes'], **bounded)
            except BailianError as error:
                return self._defer(job, meta, error.gap)
            meta['result'] = json.loads(content)
            self._save(job, meta)
            return self._archive(job, meta, content)
        except _StoreError:
            return _cap('unknown', job, gaps=('job_store_unavailable',))
