"""U17 hold/resume companion, retaining P1's writer, authorization and transitions.

Use WorkshopStore/WorkshopControlService/WorkshopControlClient at the trusted
host. Ordinary ControlClient methods remain unchanged. No worker supplies host
identity, process identity, cancel grants or exit evidence through this protocol.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from .contracts import ControlRequest, ControlResult, Transition, from_wire, to_wire
from .service import ControlClient, ControlService
from .store import Store, Rejection

RESUME_RULE = 'manual_after_terminal_and_claims_released'


class WorkshopStore(Store):
    def __init__(self, state_root, authority):
        super().__init__(state_root, authority)
        self._workshop_command = None
        schema = Path(__file__).resolve().parents[2] / 'core/assisthub_core/ui26_schema_workshop_hold_stop.sql'
        with self._lock:
            self._db.executescript(schema.read_text())

    def holds(self, repo_id):
        with self._lock:
            self.snapshot(repo_id)  # bound repository, open writer
            return [json.loads(row['body']) for row in self._db.execute(
                'SELECT body FROM ui26_workshop_holds WHERE repo_id=? ORDER BY task_id', (repo_id,))]

    def hold(self, *, repo_id, task_id, reason, resume_rule, request_key, expected_revision, ctx):
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 4096:
            raise ValueError('hold requires a nonempty reason of at most 4096 characters')
        if resume_rule != RESUME_RULE:
            raise ValueError('unsupported resume rule')
        return self._command('hold', repo_id, task_id, request_key, expected_revision, ctx,
                             reason=reason.strip(), resume_rule=resume_rule)

    def resume(self, *, repo_id, task_id, request_key, expected_revision, ctx):
        return self._command('resume', repo_id, task_id, request_key, expected_revision, ctx)

    def _command(self, kind, repo_id, task_id, request_key, expected_revision, ctx, **metadata):
        if repo_id != ctx.repo_id:
            raise PermissionError('cross-repository hold command')
        if not isinstance(request_key, str) or not request_key or len(request_key) > 200:
            raise ValueError('bounded request_key required')
        request = ControlRequest(request_id='u17-' + request_key,
            expected_revision=expected_revision, action='transition',
            payload=Transition(entity_kind='task', entity_id=task_id,
                               state='BLOCKED' if kind == 'hold' else 'READY'))
        command = dict(kind=kind, repo_id=repo_id, task_id=task_id, **metadata)
        # P1's request fingerprint already includes principal/channel and revision;
        # include the extra hold fields so a reused key cannot change its reason.
        fingerprint = hashlib.sha256(json.dumps(command, sort_keys=True).encode()).hexdigest()
        with self._lock:
            self._workshop_command = (command, fingerprint)
            try:
                return self.dispatch(request, ctx)
            finally:
                self._workshop_command = None

    def _scope(self, request, ctx):
        super()._scope(request, ctx)
        if self._workshop_command is not None:
            _, fingerprint = self._workshop_command
            prior = self._db.execute('SELECT fingerprint FROM ui26_workshop_hold_requests WHERE request_id=?',
                                     (request.request_id,)).fetchone()
            if prior is not None and prior['fingerprint'] != fingerprint:
                raise PermissionError('request_key belongs to different hold metadata')

    def _apply(self, request, ctx, meta):
        pending = self._workshop_command
        if pending is None:
            # An ordinary transition cannot silently resume an active manual hold.
            p = request.payload
            if isinstance(p, Transition) and p.entity_kind == 'task' and p.state == 'READY':
                row = self._db.execute('SELECT body FROM ui26_workshop_holds WHERE repo_id=? AND task_id=?',
                                      (ctx.repo_id, p.entity_id)).fetchone()
                if row is not None and json.loads(row['body'])['active']:
                    raise Rejection('blocked', 'manual hold requires explicit workshop resume')
            return super()._apply(request, ctx, meta)
        command, fingerprint = pending
        repo_id, task_id = command['repo_id'], command['task_id']
        task = self._task(task_id, repo_id)
        row = self._db.execute('SELECT body FROM ui26_workshop_holds WHERE repo_id=? AND task_id=?',
                               (repo_id, task_id)).fetchone()
        previous = json.loads(row['body']) if row else None
        if command['kind'] == 'hold':
            if task.state != 'BLOCKED':
                super()._apply(request, ctx, meta)  # native legal edge and no signals
            record = dict(task_id=task_id, repo_id=repo_id, reason=command['reason'],
                resume_rule=command['resume_rule'], active=True, held_by=ctx.principal_ref,
                observed_at=time.time(), operation_ref=request.request_id,
                previous_state=task.state, attempt_id=task.current_attempt_id)
        else:
            if previous is None or not previous['active']:
                raise Rejection('blocked', 'no active manual hold to resume')
            super()._apply(request, ctx, meta)  # terminal + claims checks stay in P1
            record = dict(previous, active=False, resumed_by=ctx.principal_ref,
                          resumed_at=time.time(), resume_operation_ref=request.request_id)
        self._db.execute('INSERT INTO ui26_workshop_holds VALUES(?,?,?) '
            'ON CONFLICT(repo_id,task_id) DO UPDATE SET body=excluded.body',
            (repo_id, task_id, json.dumps(record, sort_keys=True)))
        self._db.execute('INSERT INTO ui26_workshop_hold_requests VALUES(?,?)',
                          (request.request_id, fingerprint))
        return {'task_id': task_id, 'state': request.payload.state, 'hold': record}, ()


class WorkshopControlService(ControlService):
    def _handle(self, message):
        method = message.get('method') if isinstance(message, dict) else None
        if method not in ('workshop_hold', 'workshop_resume', 'workshop_holds'):
            return super()._handle(message)
        from .contracts import PROTOCOL
        if set(message) != {'protocol', 'token', 'method', 'params'} or message['protocol'] != PROTOCOL:
            raise ValueError('invalid protocol envelope')
        ctx = self.authority.resolve_channel(message['token'])
        if not self.authority.authentic(ctx):
            raise PermissionError('revoked channel identity')
        params = message['params']
        keys = {'repo_id'} if method == 'workshop_holds' else {
            'repo_id', 'task_id', 'request_key', 'expected_revision'}
        if method == 'workshop_hold':
            keys |= {'reason', 'resume_rule'}
        if not isinstance(params, dict) or set(params) != keys or params['repo_id'] != ctx.repo_id:
            raise ValueError('unknown or cross-repository workshop fields')
        if method == 'workshop_holds':
            return {'holds': self.store.holds(params['repo_id'])}
        result = getattr(self.store, method.removeprefix('workshop_'))(**params, ctx=ctx)
        return {'result': to_wire(result)}


class WorkshopControlClient(ControlClient):
    def holds(self, repo_id):
        return self._call('workshop_holds', {'repo_id': repo_id})['holds']

    def hold(self, *, repo_id, task_id, reason, resume_rule=RESUME_RULE, request_key, expected_revision):
        return from_wire(ControlResult, self._call('workshop_hold', dict(repo_id=repo_id, task_id=task_id,
            reason=reason, resume_rule=resume_rule, request_key=request_key, expected_revision=expected_revision))['result'])

    def resume(self, *, repo_id, task_id, request_key, expected_revision):
        return from_wire(ControlResult, self._call('workshop_resume', dict(repo_id=repo_id, task_id=task_id,
            request_key=request_key, expected_revision=expected_revision))['result'])
