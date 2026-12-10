"""Approved text dispatch with durable attempts; no automatic resubmission."""
from dataclasses import dataclass, replace
from collections.abc import Mapping
from typing import Protocol
from contextlib import AbstractContextManager
import hashlib
import json
import math
import uuid

from adapters.capability_contracts import CapabilityResult, ProviderJob, may_resubmit

ADAPTER_VERSION = 'workbuddy/v1'


@dataclass(frozen=True)
class Attempt:
    action_id: str
    job: ProviderJob
    phase: str = 'prepared'
    expected_artifact_refs: tuple = ()
    cancel_requested_at: float | None = None
    usage_recorded: bool = False
    gaps: tuple = ()
    isolation: str = 'declared_only'
    usage_data: object = None


class ApprovalPort(Protocol):
    def verify(self, action_id: str, body_hash: str) -> Mapping: ...


class JobStorePort(Protocol):
    def action_lock(self, action_id: str) -> AbstractContextManager: ...
    def attempt_lock(self, attempt_id: str) -> AbstractContextManager: ...
    def find_action(self, action_id: str) -> Attempt | None: ...
    def get(self, attempt_id: str) -> Attempt: ...
    def save(self, attempt: Attempt) -> None: ...


class UsageSinkPort(Protocol):
    def record_once(self, attempt_id: str, record: Mapping) -> str: ...


def message_body_hash(text, target, workdir_ref, expires_at, *, adapter_version=ADAPTER_VERSION):
    body = dict(text=text, target=target, workdir_ref=workdir_ref,
                adapter_version=adapter_version, expires_at=expires_at)
    return 'sha256:' + hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _failure(status, gap):
    return CapabilityResult(status, None, (), (gap,), (), None)


def _projection(attempt):
    data = attempt.job.to_dict()
    data.update(phase=attempt.phase, isolation=attempt.isolation, cancel_requested_at=attempt.cancel_requested_at)
    if 'local_permission_required' in attempt.gaps:
        data['message'] = '请在本机确认'
    state = attempt.job.state
    if 'artifact_missing' in attempt.gaps:
        status = 'partial'
    elif state in ('accepted', 'running'):
        status = 'running'
    elif state == 'unknown':
        status = 'unknown'
    elif state == 'failed':
        status = 'failed'
    else:
        status = 'partial' if attempt.gaps else 'ok'
    return CapabilityResult(status, data, attempt.job.artifact_refs, attempt.gaps,
                            attempt.job.usage_refs, attempt.job.attempt_id)


def _record_usage(attempt, job_store, usage_sink):
    if attempt.usage_recorded:
        return attempt
    if usage_sink is None:
        return replace(attempt, gaps=tuple(dict.fromkeys((*attempt.gaps, 'usage_sink_unconfigured'))))
    usage = attempt.usage_data
    try:
        ref = usage_sink.record_once(attempt.job.attempt_id,
                                    {'provider': 'workbuddy', 'status': 'known' if usage is not None else 'unknown',
                                     'usage': usage})
        if not isinstance(ref, str) or not ref:
            raise ValueError('invalid usage reference')
    except Exception:
        return replace(attempt, gaps=tuple(dict.fromkeys((*attempt.gaps, 'usage_recording_unavailable'))))
    job = replace(attempt.job, usage_refs=(ref,))
    attempt = replace(attempt, job=job, usage_recorded=True,
                      gaps=tuple(gap for gap in attempt.gaps if gap not in
                                 ('usage_sink_unconfigured', 'usage_recording_unavailable')))
    job_store.save(attempt)
    return attempt


def send_message(approved, text, *, target, workdir_ref, approval_port, job_store, client, clock, usage_sink=None):
    if (not isinstance(approved, Mapping) or set(approved) != {'action_id', 'body_hash', 'expires_at'}
            or not all(isinstance(value, str) and value.strip() for value in (text, target, workdir_ref))
            or not isinstance(approved.get('action_id'), str) or not approved['action_id']):
        return _failure('failed', 'invalid_text_payload')
    approved = dict(approved)  # Keep the original action and expiry across host callbacks.
    expiry = approved['expires_at']
    if type(expiry) not in (int, float) or not math.isfinite(expiry):
        return _failure('needs_authorization', 'approval_invalid')
    digest = message_body_hash(text, target, workdir_ref, expiry)
    if digest != approved['body_hash']:
        return _failure('needs_authorization', 'approval_binding_mismatch')
    with job_store.action_lock(approved['action_id']):
        existing = job_store.find_action(approved['action_id'])
        if existing is not None:
            # failed is eligible in the shared contract, but W0 still requires a NEW action.
            may_resubmit(existing.job)  # Never pass None for prepared or lost receipts.
            with job_store.attempt_lock(existing.job.attempt_id):
                return _projection(job_store.get(existing.job.attempt_id))
        try:
            approval = approval_port.verify(approved['action_id'], digest)
            if (not isinstance(approval, Mapping) or approval.get('approved') is not True
                    or approval.get('binding_hash') != digest or approval.get('expires_at') != expiry
                    or clock() >= expiry or approval.get('kind') not in ('explicit', 'standing')):
                return _failure('needs_authorization', 'approval_invalid')
            expected = approval.get('expected_artifact_refs', ())
            if not isinstance(expected, (tuple, list)) or not all(isinstance(ref, str) and ref for ref in expected):
                return _failure('failed', 'artifact_expectation_invalid')
        except Exception:
            return _failure('needs_authorization', 'approval_unavailable')
        ready = client.preflight('send')
        if ready.status != 'ok':
            return ready

        def verify_dispatch(parameters):
            try:
                if not isinstance(parameters, Mapping) or set(parameters) != {'text', 'target', 'workdir_ref'}:
                    return _failure('needs_authorization', 'approval_binding_mismatch')
                actual_digest = message_body_hash(parameters['text'], parameters['target'],
                                                  parameters['workdir_ref'], expiry)
                if actual_digest != digest:
                    return _failure('needs_authorization', 'approval_binding_mismatch')
                latest = approval_port.verify(approved['action_id'], digest)
                if (not isinstance(latest, Mapping) or latest.get('approved') is not True
                        or latest.get('binding_hash') != digest or latest.get('expires_at') != expiry
                        or latest.get('kind') not in ('explicit', 'standing') or clock() >= expiry):
                    return _failure('needs_authorization', 'approval_invalid')
            except Exception:
                return _failure('needs_authorization', 'approval_unavailable')
            return None

        denied = verify_dispatch(dict(text=text, target=target, workdir_ref=workdir_ref))
        if denied is not None:
            return denied
        attempt_id = uuid.uuid4().hex
        job = ProviderJob(approved['action_id'], attempt_id, None, 'workbuddy', None, 'unknown', (), ())
        attempt = Attempt(approved['action_id'], job, expected_artifact_refs=tuple(expected))
        with job_store.attempt_lock(attempt_id):
            job_store.save(attempt)  # Before external I/O; a crash here is an unknown submission.
            try:
                dispatch = getattr(client, '_send_approved_message', None)
                if dispatch is not None:
                    result = dispatch(text, target=target, workdir_ref=workdir_ref,
                                      before_send=verify_dispatch)
                else:
                    # Older injected clients own their internals. Check at their public port boundary.
                    result = verify_dispatch(dict(text=text, target=target, workdir_ref=workdir_ref))
                    if result is None:
                        result = client._send_message(text, target=target, workdir_ref=workdir_ref)
            except Exception:
                result = _failure('unknown', 'provider_response_unknown')
            message_id = result.data.get('message_id') if isinstance(result.data, Mapping) else None
            if result.status == 'ok' and isinstance(message_id, str) and message_id:
                attempt = replace(attempt, phase='submitted', job=replace(job, provider_job_id=message_id, state='accepted'))
            else:
                attempt = replace(attempt, phase='submission_unknown', gaps=result.gaps or ('submission_receipt_missing',))
            usage = result.data.get('usage') if isinstance(result.data, Mapping) else None
            attempt = replace(attempt, usage_data=usage)
            job_store.save(attempt)  # Persist receipt and pending usage before a separate sink can fail.
            attempt = _record_usage(attempt, job_store, usage_sink)
            job_store.save(attempt)
            return _projection(attempt)


class WorkBuddyActions:
    def __init__(self, *, approval_port, job_store, client, clock, usage_sink=None):
        self._approvals, self._jobs, self._client = approval_port, job_store, client
        self._clock, self._usage = clock, usage_sink

    def send_message(self, approved, text, *, target, workdir_ref):
        return send_message(approved, text, target=target, workdir_ref=workdir_ref,
                            approval_port=self._approvals, job_store=self._jobs, client=self._client,
                            clock=self._clock, usage_sink=self._usage)

    def poll(self, attempt_id):
        with self._jobs.attempt_lock(attempt_id):
            attempt = self._jobs.get(attempt_id)
            if attempt.job.state in ('succeeded', 'failed', 'cancelled'):
                attempt = _record_usage(attempt, self._jobs, self._usage)
                self._jobs.save(attempt)
                return _projection(attempt)
            if attempt.job.provider_job_id is None:
                attempt = _record_usage(attempt, self._jobs, self._usage)
                self._jobs.save(attempt)
                return _projection(attempt)
            result = self._client.get_task(attempt.job.provider_job_id)
            if 'local_permission_required' in result.gaps:
                attempt = replace(attempt, job=replace(attempt.job, state='running'),
                                  gaps=('local_permission_required',))
            elif result.status != 'ok':
                attempt = replace(attempt, job=replace(attempt.job, state='unknown'), gaps=result.gaps)
            else:
                data = result.data
                state = data.get('state')
                if data.get('local_permission_required') is True:
                    attempt = replace(attempt, job=replace(attempt.job, state='running'), gaps=('local_permission_required',))
                elif state == 'succeeded':
                    artifacts = self._client.list_artifacts(attempt.job.provider_job_id)
                    refs = artifacts.data.get('artifact_refs') if isinstance(artifacts.data, Mapping) else None
                    valid = isinstance(refs, (tuple, list)) and all(isinstance(ref, str) and ref for ref in refs)
                    if artifacts.status != 'ok' or not valid:
                        attempt = replace(attempt, job=replace(attempt.job, state='running'),
                                          gaps=artifacts.gaps or ('artifact_readback_unknown',))
                    elif not set(attempt.expected_artifact_refs) <= set(refs):
                        attempt = replace(attempt, job=replace(attempt.job, state='running', artifact_refs=tuple(refs)),
                                          gaps=('artifact_missing',))
                    else:
                        attempt = replace(attempt, job=replace(attempt.job, state='succeeded', artifact_refs=tuple(refs)), gaps=())
                elif state in ('accepted', 'running', 'failed', 'cancelled', 'unknown'):
                    attempt = replace(attempt, job=replace(attempt.job, state=state), gaps=())
                else:
                    attempt = replace(attempt, job=replace(attempt.job, state='unknown'), gaps=('task_state_unknown',))
            attempt = _record_usage(attempt, self._jobs, self._usage)
            self._jobs.save(attempt)
            return _projection(attempt)

    def request_cancel(self, attempt_id):
        with self._jobs.attempt_lock(attempt_id):
            attempt = self._jobs.get(attempt_id)
            if attempt.job.state in ('succeeded', 'failed', 'cancelled') or attempt.cancel_requested_at is not None:
                return _projection(attempt)
            attempt = replace(attempt, cancel_requested_at=self._clock())
            self._jobs.save(attempt)
            if attempt.job.provider_job_id is None:
                attempt = replace(attempt, gaps=tuple(dict.fromkeys((*attempt.gaps, 'cancel_job_id_unknown'))))
            else:
                result = self._client._request_cancel(attempt.job.provider_job_id)
                if result.status != 'ok':
                    attempt = replace(attempt, gaps=tuple(dict.fromkeys((*attempt.gaps, *result.gaps))))
            self._jobs.save(attempt)
            return _projection(attempt)
