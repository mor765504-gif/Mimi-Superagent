"""U18 host-side redo/collection companion; Store remains lifecycle authority.

The private journal is a crash recovery/send receipt, like Supervisor's journal.
It retains exact ControlRequests across lost acknowledgements and task links;
it never writes the Store database or invents lifecycle states. Bind this object
behind U17's host-authorized call port, not directly to untrusted JSON RPC.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import uuid

from .contracts import (AppendObservation, Attempt, ClaimTask, ControlRequest, RegisterTask,
                        ReleaseResources, TaskSpec, Transition, from_wire, to_wire)
from .supervisor import StartUnknown, _lock, _read, _write


class RedoError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


class WorkshopRedo:
    """Concrete adapter over real ControlClient + Supervisor + trusted bindings.

    authorize(identity, operation, task_id) must be a host permission check.
    confirm_exit and cancel_grant are trusted host capabilities, never payload.
    A call returns pending/unknown for unresolved processes; repeat the identical
    request_key to continue. `started` requires the actual ProcessRef.
    """
    def __init__(self, *, client, supervisor, repo_id, journal_root: Path,
                 cancel_grant, confirm_exit, authorize):
        if not callable(authorize) or not callable(confirm_exit):
            raise ValueError('trusted authorization and exit registrar required')
        if not journal_root.is_absolute() or journal_root.is_symlink():
            raise ValueError('explicit private host journal required')
        journal_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.client, self.supervisor, self.repo_id = client, supervisor, repo_id
        self.root, self.cancel_grant = journal_root, cancel_grant
        self.confirm_exit, self.authorize = confirm_exit, authorize

    def _view(self):
        return self.client.snapshot(self.repo_id)

    @staticmethod
    def _task(view, task_id):
        task = next((t for t in view.tasks if t.spec.task_id == task_id), None)
        if task is None:
            raise RedoError(404, 'TASK_NOT_FOUND', 'Unknown task')
        return task

    @staticmethod
    def _attempt(view, attempt_id):
        return next((a for a in view.attempts if a.attempt_id == attempt_id), None)

    def call(self, operation, payload, identity):
        if payload.get('repo_id', self.repo_id) != self.repo_id:
            raise RedoError(403, 'WORKSHOP_FORBIDDEN', 'Repository differs from trusted host binding')
        payload = {k:v for k,v in payload.items() if k != 'repo_id'}
        task_id = payload.get('task_id')
        if (not identity.get('authenticated') or not identity.get('principal')
                or not self.authorize(identity, operation, task_id)):
            raise RedoError(403, 'WORKSHOP_FORBIDDEN', 'Host control permission required')
        # Serialize this companion's operations; Store separately fences other
        # controllers/epochs, resource conflicts and revision races.
        with _lock(self.root / 'control.lock'):
            if operation == 'workshop_redo.tasks':
                return self.tasks(identity)
            if operation not in ('workshop_redo.redo', 'workshop_redo.collect'):
                raise RedoError(400, 'INVALID_OPERATION', 'Unsupported U18 operation')
            return self._execute(operation, payload, identity)

    def _execute(self, operation, payload, identity):
        allowed = {'task_id', 'attempt_id', 'request_key', 'expected_version'}
        if operation.endswith('.redo'):
            allowed |= {'runner_ref', 'task_spec'}
        if set(payload) - allowed:
            raise RedoError(400, 'INVALID_REQUEST', 'Unexpected control fields')
        key = payload.get('request_key')
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            raise RedoError(400, 'REQUEST_KEY_REQUIRED', 'A stable request_key is required')
        token = _digest([self.repo_id, identity['principal'], operation, key])
        path = self.root / (token + '.json')
        journal = _read(path)
        fingerprint = _digest(payload)
        if journal is not None and journal['fingerprint'] != fingerprint:
            raise RedoError(409, 'REQUEST_CONFLICT', 'request_key already binds another intent')
        view = self._view()
        if journal is None:
            if type(payload.get('expected_version')) is not int or payload['expected_version'] != view.revision:
                raise RedoError(409, 'STALE_STATE', 'Refresh the authoritative revision')
            task = self._task(view, payload.get('task_id'))
            if payload.get('attempt_id') != task.current_attempt_id:
                raise RedoError(409, 'STALE_ATTEMPT', 'Task attempt changed')
            if operation.endswith('.collect') and not task.current_attempt_id:
                raise RedoError(409, 'NO_ATTEMPT', 'Task has no attempt to collect')
            runner = payload.get('runner_ref') or (self._attempt(view, task.current_attempt_id).runner_ref
                                                   if task.current_attempt_id else None)
            if operation.endswith('.redo') and runner not in self.supervisor.bindings:
                raise RedoError(400, 'RUNNER_UNAVAILABLE', 'Runner must be configured by the host')
            spec = task.spec
            if payload.get('task_spec') is not None:
                spec = from_wire(TaskSpec, payload['task_spec'])
                if spec.repo_id != self.repo_id or spec.task_id != task.spec.task_id:
                    raise RedoError(400, 'TASK_SCOPE_MISMATCH', 'Spec must retain source task/repository identity')
            linked = task.state in ('ACCEPTED', 'CANCELLED', 'CANCEL_REQUESTED') or spec != task.spec
            target_id = 'redo-' + token[:40] if linked else task.spec.task_id
            journal = dict(fingerprint=fingerprint, operation=operation,
                           principal=identity['principal'], source_task_id=task.spec.task_id,
                           old_attempt_id=task.current_attempt_id, target_task_id=target_id,
                           task_spec=to_wire(replace(spec, task_id=target_id)), runner_ref=runner,
                           linked=linked, steps={}, result=None)
            _write(path, journal)
        if journal['result'] is not None:
            return journal['result']
        if operation.endswith('.collect'):
            return self._collect(journal, path)
        return self._redo(journal, path)

    def _step(self, journal, path, name, action, payload):
        """Persist before dispatch; replay the exact revision/id after lost ack."""
        step = journal['steps'].get(name)
        if step and step.get('result'):
            return step['result']
        if step is None:
            request = ControlRequest(request_id='u18-' + uuid.uuid4().hex,
                                     expected_revision=self._view().revision,
                                     action=action, payload=payload)
            step = {'request': to_wire(request)}
            journal['steps'][name] = step
            _write(path, journal)
        result = self.client.dispatch(from_wire(ControlRequest, step['request']))
        if result.status != 'ok':
            del journal['steps'][name]  # Nothing committed; next continuation may rebase.
            _write(path, journal)
            raise RedoError(409, 'CONTROL_' + result.status.upper(), result.reason or result.status)
        step['result'] = to_wire(result)
        _write(path, journal)
        return step['result']

    def _transition(self, journal, path, name, task_id, state):
        return self._step(journal, path, name, 'transition',
                          Transition(entity_kind='task', entity_id=task_id, state=state))

    def _reply(self, journal, status, **extra):
        view = self._view()
        return dict(status=status, source_task_id=journal['source_task_id'],
                    old_attempt_id=journal['old_attempt_id'], task_id=journal['target_task_id'],
                    linked=journal['linked'], revision=view.revision, **extra)

    def _terminal(self, journal, path, cancel):
        aid = journal['old_attempt_id']
        if aid is None:
            return True
        view = self._view()
        source = self._task(view, journal['source_task_id'])
        if source.current_attempt_id != aid:
            raise RedoError(409, 'STALE_ATTEMPT', 'Source attempt changed during continuation')
        observed = self.supervisor.reconcile(aid)
        if not observed.confirmed_terminal:
            if cancel and observed.process_ref and observed.state != 'UNKNOWN':
                current = self._attempt(view, aid)
                if current.state == 'CANCEL_REQUESTED':
                    # Another owner may already have fenced cancellation in P1,
                    # before the signal request was sent. Revalidate this channel
                    # with a fresh authorized write, then resume host cancellation.
                    self._step(journal, path, 'cancel-resume-' + uuid.uuid4().hex,
                               'append_observation', AppendObservation(event_type='ui26.redo.cancel_resume',
                                                                      task_id=source.spec.task_id, attempt_id=aid))
                    receipt = self.supervisor.cancel(observed.process_ref, self.cancel_grant)
                else:
                    receipt = self.supervisor.cancel_controlled(observed.process_ref, self.cancel_grant,
                                                              client=self.client, repo_id=self.repo_id)
                if receipt.state == 'UNKNOWN':
                    return False
                if receipt.reason:
                    raise RedoError(409, 'CANCEL_UNCONFIRMED', receipt.reason)
            return False
        # Reconcile verifies durable terminal/identity, registrar confirms it,
        # Store authorizes terminal publication; only then release resources.
        if not observed.result_refs:
            raise RedoError(409, 'RESULTS_UNVERIFIED', 'No durable result references')
        result = self.supervisor.publish_control(aid, client=self.client, repo_id=self.repo_id,
                                                 confirm_exit=self.confirm_exit)
        if result.status != 'ok':
            raise RedoError(409, 'PUBLICATION_' + result.status.upper(), result.reason or result.status)
        if any(c.owner_ref == aid for c in self._view().claims):
            self._step(journal, path, 'release', 'release_resources', ReleaseResources(owner_ref=aid))
        return True

    def _redo(self, journal, path):
        # A claim may have committed while its socket acknowledgement was lost.
        # Resolve its exact send receipt before comparing the source attempt.
        if 'claim' in journal['steps'] and not journal['steps']['claim'].get('result'):
            self._step(journal, path, 'claim', 'claim',
                       ClaimTask(task_id=journal['target_task_id'], runner_ref=journal['runner_ref']))
        if 'claim' not in journal['steps'] or not journal['steps']['claim'].get('result'):
            if not self._terminal(journal, path, cancel=True):
                return self._reply(journal, 'pending', reason='old_attempt_exit_unconfirmed')
            target = journal['target_task_id']
            if journal['linked']:
                source = self._task(self._view(), journal['source_task_id'])
                if source.state in ('RUNNING', 'REVIEW_READY', 'INTEGRATION_READY'):
                    self._transition(journal, path, 'source-block', source.spec.task_id, 'BLOCKED')
                self._step(journal, path, 'register', 'register_task',
                           RegisterTask(task=from_wire(TaskSpec, journal['task_spec'])))
            task = self._task(self._view(), target)
            if task.state not in ('READY', 'PLANNED', 'BLOCKED'):
                if task.state in ('RUNNING', 'REVIEW_READY', 'INTEGRATION_READY'):
                    self._transition(journal, path, 'block', target, 'BLOCKED')
                else:
                    raise RedoError(409, 'TASK_STATE_CHANGED', 'Task state changed outside redo')
            task = self._task(self._view(), target)
            if task.state != 'READY':
                self._transition(journal, path, 'ready', target, 'READY')
            self._step(journal, path, 'claim', 'claim',
                       ClaimTask(task_id=target, runner_ref=journal['runner_ref']))
        claimed = journal['steps']['claim']['result']['data']['attempt']
        attempt = from_wire(Attempt, claimed)
        try:
            process = self.supervisor.start_controlled(attempt, self.supervisor.bindings[journal['runner_ref']],
                                                       client=self.client, repo_id=self.repo_id)
        except StartUnknown as error:
            return self._reply(journal, 'unknown', attempt_id=attempt.attempt_id,
                               generation=attempt.generation, start_token=error.start_token,
                               reason='start_acknowledgement_unknown')
        result = self._reply(journal, 'started', attempt_id=attempt.attempt_id,
                             generation=attempt.generation, process_ref=to_wire(process))
        journal['result'] = result
        _write(path, journal)
        return result

    def _collect(self, journal, path):
        if not self._terminal(journal, path, cancel=False):
            return self._reply(journal, 'pending', reason='durable_terminal_unconfirmed')
        view = self._view()
        task = self._task(view, journal['source_task_id'])
        attempt = self._attempt(view, journal['old_attempt_id'])
        if task.state == 'RUNNING':
            self._transition(journal, path, 'collected-state', task.spec.task_id,
                             'REVIEW_READY' if attempt.state == 'EXITED' else 'BLOCKED')
        journal['result'] = self._reply(journal, 'collected', attempt_id=attempt.attempt_id,
                                        result_refs=to_wire(attempt.result_refs),
                                        task_state=self._task(self._view(), task.spec.task_id).state)
        _write(path, journal)
        return journal['result']

    def tasks(self, identity):
        view = self._view()
        visible = {t.spec.task_id for t in view.tasks
                   if self.authorize(identity, 'workshop_redo.tasks', t.spec.task_id)}
        # Named, paginated ControlClient reads retain native event identities.
        events, cursor = [], 0
        while True:
            batch = self.client.events(cursor, 1000)
            if not batch:
                break
            for event in batch:
                raw = to_wire(event)
                payload = to_wire(self.client.event_payload(event.payload_ref)) if event.payload_ref else None
                task_id = event.task_id
                if not task_id and payload:
                    p = payload.get('payload', {})
                    task_id = p.get('task_id') or p.get('task', {}).get('task_id')
                    if p.get('entity_kind') == 'task':
                        task_id = p.get('entity_id')
                    elif p.get('entity_kind') == 'attempt':
                        attempt = self._attempt(view, p.get('entity_id'))
                        task_id = attempt.task_id if attempt else None
                    if not task_id and p.get('owner_ref'):
                        attempt = self._attempt(view, p['owner_ref'])
                        task_id = attempt.task_id if attempt else None
                if task_id in visible:
                    events.append(dict(raw, task_id=task_id, payload=payload))
            cursor = batch[-1].seq
        links = []
        for path in self.root.glob('*.json'):
            journal = _read(path)
            if (journal['operation'].endswith('.redo') and journal['source_task_id'] in visible
                    and journal['target_task_id'] in visible):
                claim = journal['steps'].get('claim', {}).get('result')
                links.append(dict(source_task_id=journal['source_task_id'],
                                  old_attempt_id=journal['old_attempt_id'],
                                  task_id=journal['target_task_id'], linked=journal['linked'],
                                  attempt_id=claim['data']['attempt_id'] if claim else None))
        return dict(repo_id=view.repo_id, revision=view.revision,
                    tasks=[to_wire(t) for t in view.tasks if t.spec.task_id in visible],
                    attempts=[to_wire(a) for a in view.attempts if a.task_id in visible],
                    claims=[to_wire(c) for c in view.claims if any(a.attempt_id == c.owner_ref and a.task_id in visible for a in view.attempts)],
                    events=events, links=links)
