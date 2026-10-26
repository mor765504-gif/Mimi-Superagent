"""U19 acceptance orchestration. P1 Store alone owns tasks and evidence.

A private host journal records request identity and exact native ControlRequests,
not a second task database. No finalization, publication, runner spawning or grants.
"""
from dataclasses import dataclass
from pathlib import Path
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import threading
import time
import uuid

from .contracts import (ControlRequest, EvidenceRecord, ImpactSpec, RecordEvidence,
                        Transition, from_wire, to_wire)


class AcceptanceError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status, self.code, self.details = status, code, details


@dataclass(frozen=True)
class CandidatePlan:
    base_sha: str
    candidate_sha: str
    impact: ImpactSpec
    # Existing Integration-issued run may be supplied after the host has bound
    # its combined SHA to the immutable task baseline and acceptance gates.
    prepared_run: object = None


class WorkshopAcceptance:
    def __init__(self, *, client, evidence_client, integration, repo_id, journal_root,
                 plan_for, authorize, target_reader=None):
        self.client, self.evidence_client, self.integration = client, evidence_client, integration
        self.repo_id, self.plan_for, self.authorize = repo_id, plan_for, authorize
        self.target_reader = target_reader or integration._head
        self.root = Path(journal_root)
        if not self.root.is_absolute() or self.root.is_symlink():
            raise ValueError('absolute private host journal required')
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root.chmod(0o700)
        self._lock = threading.RLock()
        self._active_requests = set()

    @contextmanager
    def _exclusive(self):
        with self._lock:
            fd = os.open(self.root / 'accept.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                os.close(fd)

    def _path(self, task_id, attempt_id):
        key = json.dumps([self.repo_id, task_id, attempt_id], separators=(',', ':'))
        return self.root / (hashlib.sha256(key.encode()).hexdigest() + '.json')

    def _save(self, path, data):
        temp = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        fd = os.open(self.root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @staticmethod
    def _load(path):
        return json.loads(path.read_text()) if path.exists() else None

    def _identity(self, identity, operation, task_id):
        if (not isinstance(identity, dict) or identity.get('authenticated') is not True
                or not identity.get('principal')):
            raise AcceptanceError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        if not self.authorize(identity, operation, task_id):
            raise AcceptanceError(403, 'WORKSHOP_FORBIDDEN', 'Task outside trusted host scope')

    def _task(self, view, task_id):
        task = next((t for t in view.tasks if t.spec.task_id == task_id), None)
        if task is None:
            raise AcceptanceError(404, 'TASK_NOT_FOUND', 'Unknown native task_id')
        return task

    def context(self, task_id, identity, attempt_id=None):
        self._identity(identity, 'read', task_id)
        view = self.client.snapshot(self.repo_id)
        task = self._task(view, task_id)
        aid = attempt_id or task.current_attempt_id
        if not aid or not any(a.attempt_id == aid and a.task_id == task_id for a in view.attempts):
            raise AcceptanceError(409, 'ATTEMPT_REQUIRED', 'Task has no matching attempt')
        saved = self._load(self._path(task_id, aid))
        if saved:
            return self._view(saved, view)
        if aid != task.current_attempt_id:
            raise AcceptanceError(404, 'REQUEST_NOT_FOUND', 'No acceptance request for old attempt')
        plan = self.plan_for(task, aid)
        if not isinstance(plan, CandidatePlan):
            raise AcceptanceError(503, 'CANDIDATE_UNBOUND', 'Host candidate/impact plan is not bound')
        return dict(repo_id=self.repo_id, task_id=task_id, attempt_id=aid,
                    expected_revision=view.revision, base_sha=plan.base_sha,
                    candidate_sha=plan.candidate_sha, candidate_input_sha=plan.candidate_sha,
                    acceptance_refs=list(task.spec.acceptance_refs), request_key=None,
                    run_id=None, combined_sha=None, state='NOT_REQUESTED', status='ready',
                    evidence=[], evidence_refs=[], source='ControlClient.snapshot',
                    task_state=task.state, accepted=False, reason=None)

    def dispatch_acceptance(self, payload, identity):
        allowed = {'repo_id', 'task_id', 'attempt_id', 'request_key', 'expected_revision',
                   'base_sha', 'candidate_sha', 'acceptance_refs'}
        if not isinstance(payload, dict) or set(payload) != allowed:
            raise AcceptanceError(400, 'INVALID_REQUEST', 'Exact acceptance request fields required')
        if payload['repo_id'] != self.repo_id:
            raise AcceptanceError(403, 'WORKSHOP_FORBIDDEN', 'Repository binding mismatch')
        for field in ('task_id', 'attempt_id', 'request_key', 'base_sha', 'candidate_sha'):
            if not isinstance(payload[field], str) or not payload[field]:
                raise AcceptanceError(400, 'INVALID_REQUEST', 'Missing ' + field)
        if type(payload['expected_revision']) is not int or payload['expected_revision'] < 0:
            raise AcceptanceError(400, 'INVALID_REQUEST', 'Native expected_revision required')
        if not isinstance(payload['acceptance_refs'], list) or not all(isinstance(r, str) for r in payload['acceptance_refs']):
            raise AcceptanceError(400, 'INVALID_REQUEST', 'acceptance_refs must be a list of refs')
        self._identity(identity, 'dispatch', payload['task_id'])
        path = self._path(payload['task_id'], payload['attempt_id'])
        with self._exclusive():
            data = self._load(path)
            if data:
                if data['request'] != payload or data['principal'] != identity['principal']:
                    raise AcceptanceError(409, 'REQUEST_CONFLICT', 'Attempt already bound to another acceptance request',
                                          {'request_key': data['request']['request_key']})
                if data['stage'] in ('created', 'prepared', 'verified', 'recording', 'accepting'):
                    return self._continue(path, data)
                # Unknown preparation/check execution is never blindly rerun.
                return self._view(data, self.client.snapshot(self.repo_id))
            view = self.client.snapshot(self.repo_id)
            task = self._task(view, payload['task_id'])
            if task.current_attempt_id != payload['attempt_id'] or view.revision != payload['expected_revision']:
                raise AcceptanceError(409, 'STALE_STATE', 'Task attempt or revision changed')
            if task.state not in ('REVIEW_READY', 'INTEGRATION_READY'):
                raise AcceptanceError(409, 'TASK_NOT_READY', 'Collect the successful current attempt first')
            attempt = next(a for a in view.attempts if a.attempt_id == task.current_attempt_id)
            if attempt.state != 'EXITED':
                raise AcceptanceError(409, 'ATTEMPT_NOT_EXITED', 'Verified worker exit required')
            plan = self.plan_for(task, task.current_attempt_id)
            if (not isinstance(plan, CandidatePlan) or plan.base_sha != payload['base_sha']
                    or plan.candidate_sha != payload['candidate_sha']
                    or list(task.spec.acceptance_refs) != payload['acceptance_refs']):
                raise AcceptanceError(409, 'CANDIDATE_MISMATCH', 'Candidate or gate differs from trusted host plan')
            key_path = self.root / ('key-' + hashlib.sha256(json.dumps([self.repo_id, identity['principal'], payload['request_key']]).encode()).hexdigest() + '.ref')
            binding = [payload['task_id'], payload['attempt_id']]
            previous = self._load(key_path)
            if previous is not None and previous != binding:
                raise AcceptanceError(409, 'REQUEST_CONFLICT', 'request_key belongs to another task/attempt')
            if previous is None:
                self._save(key_path, binding)
            data = dict(request=payload, principal=identity['principal'], stage='created',
                        run_id=None, combined_sha=None, target_sha=None, evidence=[], steps={},
                        impact=to_wire(plan.impact), reason=None, status='running')
            self._save(path, data)
            return self._continue(path, data, plan)

    def _continue(self, path, data, plan=None):
        key = data['request']['request_key']
        self._active_requests.add(key)
        try:
            return self._advance(path, data, plan)
        finally:
            self._active_requests.discard(key)

    def _advance(self, path, data, plan=None):
        request = data['request']
        try:
            if data['stage'] in ('created', 'prepared'):
                task = self._task(self.client.snapshot(self.repo_id), request['task_id'])
                plan = plan or self.plan_for(task, request['attempt_id'])
                if (not isinstance(plan, CandidatePlan) or to_wire(plan.impact) != data['impact']
                        or plan.base_sha != request['base_sha'] or plan.candidate_sha != request['candidate_sha']):
                    return self._finish(path, data, 'stale', 'Host candidate plan changed')
                if data['stage'] == 'created':
                    data['stage'] = 'preparing'; self._save(path, data)
                    run = plan.prepared_run or self.integration.prepare_candidate(plan.base_sha, plan.candidate_sha, plan.impact)
                    data.update(run_id=run.run_id, combined_sha=run.combined_sha, target_sha=run.target_sha,
                                prepare_output_refs=list(run.output_refs))
                    if run.status != 'ok':
                        return self._finish(path, data, run.status, run.reason)
                    if (run.base_sha != plan.base_sha or run.candidate_sha != plan.candidate_sha or run.impact != plan.impact):
                        return self._finish(path, data, 'denied', 'Prepared run differs from trusted plan')
                    data['stage'] = 'prepared'; self._save(path, data)
                run = self.integration._runs.get(data['run_id'])
                if run is None:
                    return self._finish(path, data, 'unknown', 'Prepared run unavailable after host restart; do not redispatch')
                data['stage'] = 'verifying'; self._save(path, data)
                data['evidence'] = to_wire(self.integration.verify_candidate(run))
                data['stage'] = 'verified'; self._save(path, data)
            if data['stage'] in ('verified', 'recording', 'accepting'):
                records = [from_wire(EvidenceRecord, e) for e in data['evidence']]
                # Persist each exact native request before dispatch. Lost replies
                # resume SAME request (and revision), never relabel evidence.
                for index, evidence in enumerate(records):
                    result = self._step(path, data, 'evidence-' + str(index), self.evidence_client,
                                        'record_evidence', RecordEvidence(evidence=evidence))
                    if result.status != 'ok':
                        return self._finish(path, data, result.status, result.reason)
                if not records or any(e.outcome != 'PASS' for e in records):
                    return self._finish(path, data, 'failed', 'Existing checks failed or produced no evidence')
                view = self.client.snapshot(self.repo_id)
                task = self._task(view, request['task_id'])
                if (task.current_attempt_id != request['attempt_id'] or task.spec.base_sha != data['combined_sha']
                        or list(task.spec.acceptance_refs) != request['acceptance_refs']
                        or self.target_reader() != data['target_sha']):
                    return self._finish(path, data, 'stale', 'Current attempt, combined baseline, gates or target changed')
                if task.state == 'REVIEW_READY':
                    result = self._step(path, data, 'integration-ready', self.client, 'transition',
                        Transition(entity_kind='task', entity_id=request['task_id'], state='INTEGRATION_READY'))
                    if result.status != 'ok':
                        return self._finish(path, data, result.status, result.reason)
                result = self._step(path, data, 'accepted', self.client, 'transition',
                    Transition(entity_kind='task', entity_id=request['task_id'], state='ACCEPTED',
                               evidence_refs=tuple(e.evidence_id for e in records)))
                return self._finish(path, data, result.status, result.reason)
            return self._view(data, self.client.snapshot(self.repo_id))
        except (OSError, TimeoutError) as error:
            # Native dispatch ambiguity can replay the saved request. Preparation
            # or check ambiguity cannot safely repeat arbitrary host commands.
            data.update(status='unknown', reason=str(error))
            self._save(path, data)
            return self._view(data, self.client.snapshot(self.repo_id))
        except (ValueError, PermissionError) as error:
            return self._finish(path, data, 'denied', str(error))

    def _step(self, path, data, name, client, action, payload):
        step = data['steps'].get(name)
        if step and 'result' in step:
            from .contracts import ControlResult
            return from_wire(ControlResult, step['result'])
        if step is None:
            observed = self.client.snapshot(self.repo_id)
            if action == 'transition':
                task = self._task(observed, data['request']['task_id'])
                if (task.current_attempt_id != data['request']['attempt_id']
                        or task.spec.base_sha != data['combined_sha']
                        or list(task.spec.acceptance_refs) != data['request']['acceptance_refs']
                        or self.target_reader() != data['target_sha']):
                    raise ValueError('Transition candidate/attempt binding changed')
            req = ControlRequest(request_id='u19-' + uuid.uuid4().hex,
                                 expected_revision=observed.revision,
                                 action=action, payload=payload)
            step = {'request': to_wire(req)}
            data['steps'][name] = step
            data['stage'] = 'accepting' if name == 'accepted' else 'recording'
            self._save(path, data)
        result = client.dispatch(from_wire(ControlRequest, step['request']))
        step['result'] = to_wire(result)
        self._save(path, data)
        return result

    def _finish(self, path, data, status, reason):
        data.update(stage='done', status=status, reason=reason)
        self._save(path, data)
        return self._view(data, self.client.snapshot(self.repo_id))

    def _view(self, data, view):
        request = data['request']
        task = self._task(view, request['task_id'])
        evidence_ids = [e['evidence_id'] for e in data['evidence']]
        stored = {e.evidence_id: to_wire(e) for e in view.evidence}
        now = time.time()
        fresh = bool(evidence_ids) and all(stored.get(eid) == e and e['outcome'] == 'PASS'
            and e['observed_at'] <= now and e['valid_until'] is not None
            and now < e['valid_until'] and e['candidate_sha'] == data['combined_sha']
            and e['target_sha'] == data['target_sha'] for eid, e in zip(evidence_ids, data['evidence']))
        step = data['steps'].get('accepted', {})
        current_plan = self.plan_for(task, task.current_attempt_id)
        plan_matches = (isinstance(current_plan, CandidatePlan)
                        and current_plan.base_sha == request['base_sha']
                        and current_plan.candidate_sha == request['candidate_sha']
                        and to_wire(current_plan.impact) == data['impact'])
        accepted = (step.get('result', {}).get('status') == 'ok' and task.state == 'ACCEPTED'
                    and task.current_attempt_id == request['attempt_id']
                    and task.spec.base_sha == data['combined_sha']
                    and list(task.spec.acceptance_refs) == request['acceptance_refs']
                    and plan_matches and fresh and self.target_reader() == data['target_sha'])
        status = data['status']
        interrupted = (data['stage'] in ('preparing', 'verifying')
                       and request['request_key'] not in self._active_requests)
        if interrupted:
            status = 'unknown'
        if status == 'ok' and not accepted:
            status = 'stale'
        running = data['stage'] != 'done' and status != 'unknown'
        return dict(repo_id=self.repo_id, request_key=request['request_key'], task_id=request['task_id'],
                    attempt_id=request['attempt_id'], expected_revision=request['expected_revision'],
                    base_sha=request['base_sha'], candidate_sha=request['candidate_sha'],
                    candidate_input_sha=request['candidate_sha'], acceptance_refs=request['acceptance_refs'],
                    combined_sha=data['combined_sha'], target_sha=data['target_sha'], run_id=data['run_id'],
                    state='ACCEPTED' if accepted else 'RUNNING' if running else status.upper(),
                    task_state=task.state, accepted=accepted, status=status,
                    stage=data['stage'], reason=data['reason'] or ('Host check/preparation interrupted; do not redispatch' if interrupted else None) or ('Evidence or candidate no longer current' if status == 'stale' else None),
                    evidence_refs=evidence_ids, evidence=data['evidence'],
                    checks=[dict(command_ref=c['command_ref'], argv=c['argv'], kind=c['kind']) for c in data['impact']['checks']],
                    prepare_output_refs=data.get('prepare_output_refs', []),
                    source='ControlClient.snapshot + Store acceptance', observed_at=now)
