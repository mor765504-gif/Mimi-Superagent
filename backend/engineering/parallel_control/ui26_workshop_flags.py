"""UI decisions on the existing engineering Store's single writer.

No second database, Supervisor, task acceptance, cancellation or execution rollback.
The host installs the pending schema fragment and binds the optional U18 redo port.
"""
from __future__ import annotations

import json
from pathlib import Path
import threading
import logging
import time
import uuid

from .contracts import AppendObservation, ControlRequest, to_wire
from .monitor import classify_event
from .service import ControlService, _Handler
import socketserver
from .store import Store

READS = frozenset(('read_ui_incidents', 'read_ui_decisions'))
WRITES = frozenset(('record_ui_decision', 'correct_ui_decision', 'resume_ui_redo'))
UNRESOLVED_EFFECTS = frozenset(('pending', 'dispatching', 'unknown'))


def encoded(value):
    return json.dumps(to_wire(value), sort_keys=True, separators=(',', ':'), allow_nan=False)


def install_schema(store):
    """Explicit host migration hook, same lock/connection. I0 assigns registration."""
    fragment = Path(__file__).resolve().parents[2] / 'core/assisthub_core/ui26_schema_workshop_flags.sql'
    with store._lock:
        store._alive()
        try:
            store._db.executescript('BEGIN IMMEDIATE;\n' + fragment.read_text() + '\nCOMMIT;')
        except Exception:
            if store._db.in_transaction:
                store._db.execute('ROLLBACK')
            raise


class DecisionError(Exception):
    def __init__(self, code, message, current=None):
        super().__init__(message)
        self.code, self.current = code, current


class WorkshopFlagsWriter:
    """Bound to the actual Store. ctx is host-issued, never decoded from JSON.

    redo is U18's host port: submit(payload, ctx) and lookup(request_key, ctx).
    Both return {status: accepted|failed|unknown, related_op_ref?, new_attempt_id?}.
    submit MUST durably deduplicate request_key and bind decision_ref. Recovery
    looks up an ambiguous attempt; it never blindly submits it again.
    """
    def __init__(self, store: Store, redo=None):
        if not isinstance(store, Store):
            raise TypeError('existing engineering Store required')
        self.store, self.redo = store, redo
        self._active_effects = set()
        self._scheduled_effects = set()

    def _authorize(self, ctx, write=False):
        s = self.store
        s._alive()
        if not s.authority.authentic(ctx) or ctx.repo_id not in s.authority.repos:
            raise DecisionError('DENIED', 'trusted host identity required')
        if write:
            m = s._meta()
            if s.authority.enforcement_mode == 'OBSERVE_ONLY' or ctx.role != 'C0':
                raise DecisionError('DENIED', 'only the bound controller may write decisions')
            if (ctx.principal_ref, ctx.controller_epoch) != (m['controller_principal'], m['controller_epoch']):
                raise DecisionError('STALE', 'retired controller')
            lease = s.check_controller_lease(ctx.repo_id, ctx.principal_ref, ctx.controller_epoch)
            if lease.status != 'ok' or m['new_writes_stopped'] or m['controller_state'] != 'ACTIVE':
                raise DecisionError('STALE', 'controller writes are stopped or lease is invalid')

    def _incidents(self, ctx):
        s = self.store
        view = s.snapshot(ctx.repo_id)
        result, cursor = {}, 0
        while True:
            page = s.events(cursor, 1000, repo_id=ctx.repo_id)
            if not page:
                break
            for event in page:
                proposal = classify_event(event, view)
                if proposal is None or proposal.data.get('action') != 'diagnose':
                    continue
                ident = event.incident_id
                item = result.setdefault(ident, {
                    'incident_id': ident, 'task_id': event.task_id,
                    'attempt_id': event.attempt_id, 'kind': proposal.data['category'],
                    'claim': 'Evidence outcome: ' + proposal.data['mechanical_outcome'],
                    'evidence_refs': [], 'evidence': [], 'source_event_ids': [],
                    'occurred_at': event.occurred_at, 'observed_at': event.observed_at,
                })
                # A canonical incident cannot silently move to another task/attempt.
                if (item['task_id'], item['attempt_id']) != (event.task_id, event.attempt_id):
                    raise DecisionError('INVALID_SOURCE', 'incident source scope changed')
                item['source_event_ids'].append(event.event_id)
                for ref in proposal.data['evidence_refs']:
                    if ref not in item['evidence_refs']:
                        item['evidence_refs'].append(ref)
                        ev = next(e for e in view.evidence if e.evidence_id == ref)
                        item['evidence'].append(to_wire(ev))
            cursor = page[-1].seq
        return list(result.values())

    def _history(self, repo, incident):
        return [json.loads(r['body']) for r in self.store._db.execute(
            'SELECT body FROM ui26_flag_decisions WHERE repo_id=? AND incident_id=? ORDER BY version', (repo, incident))]

    def _effect(self, ref):
        row = self.store._db.execute('SELECT body FROM ui26_flag_effects WHERE decision_ref=?', (ref,)).fetchone()
        return json.loads(row['body']) if row else None

    def _projection(self, repo, incident):
        history = self._history(repo, incident)
        # Effect receipts remain visible after a correction.
        effects = {d['decision_ref']: self._effect(d['decision_ref']) for d in history if d['action'] == 'redo'}
        return {'incident_id': incident, 'version': len(history),
                'current': history[-1] if history else None, 'history': history, 'effects': effects}

    def call(self, operation, payload, ctx):
        if operation not in READS | WRITES or not isinstance(payload, dict):
            raise DecisionError('INVALID_REQUEST', 'unknown operation or invalid payload')
        with self.store._lock, self.store.authority._lock:
            self._authorize(ctx, operation in WRITES)
            if operation == 'read_ui_incidents':
                if payload:
                    raise DecisionError('INVALID_REQUEST', 'incident reads take no browser scope')
                return {'incidents': [{**i, **self._projection(ctx.repo_id, i['incident_id'])} for i in self._incidents(ctx)]}
            if operation == 'read_ui_decisions':
                if set(payload) != {'incident_id'}:
                    raise DecisionError('INVALID_REQUEST', 'incident_id required')
                self._source(ctx, payload['incident_id'])
                return self._projection(ctx.repo_id, payload['incident_id'])
            if operation == 'resume_ui_redo':
                if set(payload) != {'decision_ref'} or not isinstance(payload['decision_ref'], str) or not payload['decision_ref']:
                    raise DecisionError('INVALID_REQUEST', 'decision_ref required')
                redo_ref = payload['decision_ref']
                result = None
            else:
                result = self._record(operation, payload, ctx)
                redo_ref = result.pop('_resume_ref', None)
        # U18 calls the same writer through ControlClient. Never hold its lock
        # across an external call: the socket writer must be able to progress.
        if redo_ref:
            effect = self._schedule(redo_ref, ctx)
            if result is None:
                return effect
            with self.store._lock:
                result.update(self._projection(ctx.repo_id, result['incident_id']))
        return result

    def _source(self, ctx, incident):
        if not isinstance(incident, str) or not incident:
            raise DecisionError('INVALID_REQUEST', 'incident_id required')
        item = next((i for i in self._incidents(ctx) if i['incident_id'] == incident), None)
        if item is None:
            raise DecisionError('NOT_FOUND', 'no canonical incident in this repository')
        return item

    def _record(self, operation, p, ctx):
        correction = operation == 'correct_ui_decision'
        required = {'request_key', 'incident_id', 'expected_version'} | ({'supersedes', 'reason'} if correction else {'action'})
        if set(p) != required or type(p.get('expected_version')) is not int or p['expected_version'] < 0:
            raise DecisionError('INVALID_REQUEST', 'exact fields and nonnegative integer expected_version required')
        if not isinstance(p['request_key'], str) or not 1 <= len(p['request_key']) <= 200:
            raise DecisionError('INVALID_REQUEST', 'bounded request_key required')
        if correction:
            if not isinstance(p['reason'], str) or not p['reason'].strip() or len(p['reason']) > 2000:
                raise DecisionError('INVALID_REQUEST', 'correction reason required')
        elif p['action'] not in ('ok', 'redo'):
            raise DecisionError('INVALID_REQUEST', 'action must be ok or redo')
        source = self._source(ctx, p['incident_id'])
        binding = encoded({'operation': operation, 'payload': p, 'principal': ctx.principal_ref})
        db = self.store._db
        prior = db.execute('SELECT binding,body FROM ui26_flag_decisions WHERE repo_id=? AND request_key=?',
                           (ctx.repo_id, p['request_key'])).fetchone()
        if prior:
            if prior['binding'] != binding:
                raise DecisionError('IDEMPOTENCY_CONFLICT', 'request_key already bound to another decision')
            decision = json.loads(prior['body'])
            return {'decision': decision, **self._projection(ctx.repo_id, p['incident_id'])}
        history = self._history(ctx.repo_id, p['incident_id'])
        if p['expected_version'] != len(history):
            raise DecisionError('VERSION_CONFLICT', 'decision version changed', self._projection(ctx.repo_id, p['incident_id']))
        if correction and (not history or history[-1]['decision_ref'] != p['supersedes'] or history[-1]['action'] == 'correct'):
            raise DecisionError('VERSION_CONFLICT', 'correction must supersede current decision', self._projection(ctx.repo_id, p['incident_id']))
        if not correction and history and history[-1]['action'] != 'correct':
            raise DecisionError('VERSION_CONFLICT', 'correct the existing decision first', self._projection(ctx.repo_id, p['incident_id']))
        decision = {'decision_ref': 'decision-' + uuid.uuid4().hex, 'incident_id': p['incident_id'],
                    'action': 'correct' if correction else p['action'], 'version': len(history) + 1,
                    'supersedes': p['supersedes'] if correction else None,
                    'author_ref': ctx.principal_ref, 'author_source': 'host-control-channel', 'created_at': time.time(),
                    'reason': p['reason'] if correction else None, 'request_key': p['request_key'],
                    'task_id': source['task_id'], 'attempt_id': source['attempt_id'],
                    'evidence_refs': source['evidence_refs'], 'related_op_ref': None}
        ref = decision['decision_ref']
        try:
            db.execute('BEGIN IMMEDIATE')
            # A correction changes the decision history, never the execution
            # intent. Fence a fresh redo in the SAME writer transaction until
            # every earlier intent for this incident has an authoritative result.
            # Replays above still return their original receipt; ok/corrections
            # and other incidents do not acquire this gate.
            if decision['action'] == 'redo':
                unresolved = [d['decision_ref'] for d in history if d['action'] == 'redo'
                              and (self._effect(d['decision_ref']) or {}).get('status') in UNRESOLVED_EFFECTS]
                if unresolved:
                    raise DecisionError('REDO_UNRESOLVED',
                        '先按原决定查询或继续重派：' + ', '.join(unresolved),
                        self._projection(ctx.repo_id, p['incident_id']))
            db.execute('INSERT INTO ui26_flag_decisions VALUES(?,?,?,?,?,?,?)',
                       (ref, ctx.repo_id, p['incident_id'], decision['version'], p['request_key'], binding, encoded(decision)))
            if decision['action'] == 'redo':
                db.execute('INSERT INTO ui26_flag_effects VALUES(?,?,?)',
                           (ref, ctx.repo_id, encoded({'status': 'pending', 'decision_ref': ref, 'request_key': 'redo:' + ref})))
            observation = ControlRequest(request_id=ref, expected_revision=self.store._meta()['revision'],
                action='append_observation', payload=AppendObservation(event_type='UI_DECISION_CORRECTED' if correction else 'UI_DECISION_RECORDED',
                    incident_id=p['incident_id'], task_id=source['task_id'], attempt_id=source['attempt_id'], payload_ref=ref))
            self.store._append_event(observation, ctx)
            db.execute('UPDATE metadata SET revision=revision+1 WHERE singleton=1')
            db.execute('INSERT INTO requests VALUES(?,?,?,?,?)',
                       (ref, ctx.principal_ref, encoded({'decision_ref': ref}), ctx.repo_id, encoded({'decision': decision})))
            db.execute('COMMIT')
        except Exception:
            if db.in_transaction:
                db.execute('ROLLBACK')
            raise
        return {'decision': decision, **self._projection(ctx.repo_id, p['incident_id']),
                **({'_resume_ref': ref} if decision['action'] == 'redo' else {})}

    def _save_effect(self, ref, effect):
        # Same serialized writer; every status is durable before the external call.
        self.store._db.execute('UPDATE ui26_flag_effects SET body=? WHERE decision_ref=?', (encoded(effect), ref))

    def _schedule(self, ref, ctx):
        # Native ControlClient has a five-second socket timeout. Never make its
        # writer response depend on Supervisor/guardian startup duration.
        with self.store._lock:
            row = self.store._db.execute('SELECT body FROM ui26_flag_decisions WHERE decision_ref=? AND repo_id=?', (ref, ctx.repo_id)).fetchone()
            if row is None or json.loads(row['body'])['action'] != 'redo':
                raise DecisionError('NOT_FOUND', 'redo decision not found')
            effect = self._effect(ref)
            if self.redo is None or effect['status'] in ('accepted', 'failed', 'cancelled') or ref in self._scheduled_effects:
                return effect
            self._scheduled_effects.add(ref)
        def advance():
            try:
                self._resume(ref, ctx)
            except Exception:
                # The intent is already durable. A stopped/revoked writer or
                # shutdown must not turn a missing acknowledgement into success.
                with self.store._lock:
                    if not self.store._closed:
                        current = self._effect(ref)
                        current.update(status='unknown', reason='host continuation requires reconciliation')
                        self._save_effect(ref, current)
                logging.getLogger(__name__).warning('U21 redo continuation needs reconciliation')
            finally:
                with self.store._lock:
                    self._scheduled_effects.discard(ref)
        thread = threading.Thread(target=advance, name='u21-redo-continuation', daemon=True)
        thread.start()
        thread.join(.05)  # permit quick receipts without blocking a native channel
        with self.store._lock:
            return self._effect(ref)

    def _resume(self, ref, ctx):
        with self.store._lock, self.store.authority._lock:
            self._authorize(ctx, True)
            row = self.store._db.execute('SELECT body FROM ui26_flag_decisions WHERE decision_ref=? AND repo_id=?', (ref, ctx.repo_id)).fetchone()
            if row is None or json.loads(row['body'])['action'] != 'redo':
                raise DecisionError('NOT_FOUND', 'redo decision not found')
            decision = json.loads(row['body'])
            effect = self._effect(ref)
            if effect['status'] in ('accepted', 'failed', 'cancelled') or ref in self._active_effects:
                return effect
            if self.redo is None:
                return {**effect, 'reason': 'U18 redo port is not bound'}
            pending = effect['status'] == 'pending'
            effect.update(status='dispatching' if pending else 'unknown')
            self._save_effect(ref, effect)
            self._active_effects.add(ref)
        try:
            if pending:
                receipt = self.redo.submit({**decision, 'request_key': effect['request_key']}, ctx)
            else:
                receipt = self.redo.lookup(effect['request_key'], ctx)
            if not isinstance(receipt, dict) or receipt.get('status') not in ('accepted', 'failed', 'unknown'):
                raise ValueError('invalid redo receipt')
            if receipt['status'] == 'accepted' and not (receipt.get('related_op_ref') or receipt.get('new_attempt_id')):
                raise ValueError('accepted redo needs actual operation or attempt reference')
        except Exception:
            receipt = {'status': 'unknown', 'reason': 'redo outcome requires authoritative lookup'}
        with self.store._lock:
            effect = self._effect(ref)  # retain the U18 adapter's durable send payload
            effect.update(receipt)
            effect.update(decision_ref=ref, request_key='redo:' + ref)
            self._save_effect(ref, effect)
            self._active_effects.discard(ref)
            return effect


class _FlagsControlServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class WorkshopFlagsControlService(ControlService):
    """Concrete existing ControlService extension. No alternate HTTP endpoint."""
    def __init__(self, store, socket_path, authority, *, redo=None, convergence=None):
        # Reuse the native handler/protocol, with concurrent request servicing:
        # U18 may call this same service while a flag request awaits its receipt.
        # The actual Store still serializes ALL database writes with its lock.
        if authority is not store.authority:
            raise ValueError('service must use store host authority')
        if not isinstance(socket_path, Path) or not socket_path.is_absolute() or socket_path.parent.resolve() != store.root.resolve():
            raise ValueError('socket must be inside bound private state root')
        if socket_path.exists() or socket_path.is_symlink():
            raise ValueError('existing socket path; refuse replacement')
        if convergence is not None and (
            convergence.controller.store is not store or convergence.controller.authority is not authority
        ):
            raise ValueError('convergence must share the control Store and Authority')
        self.store, self.socket_path, self.authority = store, socket_path, authority
        self.convergence = convergence
        self._thread, self._closed = None, False
        self._server = _FlagsControlServer(str(socket_path), _Handler)
        self._server.control = self
        socket_path.chmod(0o600)
        self._socket_identity = socket_path.stat().st_ino
        self.flags = WorkshopFlagsWriter(store, redo)

    def _handle(self, message):
        from .contracts import PROTOCOL
        if not isinstance(message, dict) or message.get('method') != 'ui26_workshop_flags':
            return super()._handle(message)
        if set(message) != {'protocol', 'token', 'method', 'params'} or message['protocol'] != PROTOCOL:
            raise ValueError('invalid protocol envelope')
        ctx = self.authority.resolve_channel(message['token'])
        params = message['params']
        if not isinstance(params, dict) or set(params) != {'operation', 'payload'}:
            raise ValueError('invalid parameters')
        try:
            return {'flags': self.flags.call(params['operation'], params['payload'], ctx)}
        except DecisionError as error:
            return {'flags_error': {'code': error.code, 'message': str(error), 'current': error.current}}


class WorkshopFlagsClient:
    """Adapter over the existing host-bound ControlClient, consumed by U17.call."""
    def __init__(self, client, principal):
        self.client, self.principal = client, principal

    def call(self, operation, payload, identity):
        if not isinstance(identity, dict) or identity.get('authenticated') is not True or identity.get('principal') != self.principal:
            raise DecisionError('DENIED', 'host principal does not match bound control channel')
        result = self.client._call('ui26_workshop_flags', {'operation': operation, 'payload': payload})
        if 'flags_error' in result:
            error = result['flags_error']
            raise DecisionError(error['code'], error['message'], error.get('current'))
        return result['flags']


class U18RedoPort:
    """Concrete consumer of U18 WorkshopRedo.call; no second lifecycle machine.

    U18's current interface rejects decision_ref as an extra top-level field.
    Bind it using the REAL TaskSpec.decision_refs supported by that producer.
    Its journal resumes by replaying the exact payload/request_key, including
    expected_version; persist that send payload here before the first call.
    """
    def __init__(self, store, service, runner_for=None):
        self.store, self.service, self.runner_for = store, service, runner_for

    def _effect(self, ref, ctx):
        row = self.store._db.execute('SELECT body FROM ui26_flag_effects WHERE decision_ref=? AND repo_id=?', (ref, ctx.repo_id)).fetchone()
        if row is None:
            raise DecisionError('NOT_FOUND', 'no effect for this decision')
        return json.loads(row['body'])

    def submit(self, decision, ctx):
        from dataclasses import replace
        ref = decision['decision_ref']
        with self.store._lock:
            effect = self._effect(ref, ctx)
            if 'u18_payload' not in effect:
                view = self.store.snapshot(ctx.repo_id)
                task = next((t for t in view.tasks if t.spec.task_id == decision['task_id']), None)
                if task is None:
                    return {'status': 'failed', 'reason': 'canonical incident has no task'}
                spec = replace(task.spec, decision_refs=tuple(dict.fromkeys((*task.spec.decision_refs, ref))))
                payload = {'task_id': decision['task_id'], 'attempt_id': decision['attempt_id'],
                           'request_key': decision['request_key'], 'expected_version': view.revision,
                           'task_spec': to_wire(spec)}
                if self.runner_for is not None:
                    payload['runner_ref'] = self.runner_for(task.spec.task_id, ctx)
                effect.update(u18_payload=payload, u18_principal=ctx.principal_ref)
                self.store._db.execute('UPDATE ui26_flag_effects SET body=? WHERE decision_ref=?', (encoded(effect), ref))
        return self.lookup(decision['request_key'], ctx)

    def lookup(self, request_key, ctx):
        if not isinstance(request_key, str) or not request_key.startswith('redo:'):
            raise DecisionError('INVALID_REQUEST', 'canonical redo key required')
        with self.store._lock:
            effect = self._effect(request_key[5:], ctx)
            if effect.get('u18_principal') != ctx.principal_ref or 'u18_payload' not in effect:
                return {'status': 'unknown', 'reason': 'no durable U18 send binding; host reconciliation required'}
            payload = effect['u18_payload']
        identity = {'authenticated': True, 'principal': ctx.principal_ref}
        try:
            receipt = self.service.call('workshop_redo.redo', payload, identity)
        except Exception as error:
            if isinstance(getattr(error, 'status', None), int) and 400 <= error.status < 500:
                return {'status': 'failed', 'reason': str(error), 'producer_code': getattr(error, 'code', None)}
            raise
        if not isinstance(receipt, dict):
            raise ValueError('invalid U18 response')
        if receipt.get('status') == 'started' and receipt.get('attempt_id') and receipt.get('process_ref'):
            return {'status': 'accepted', 'new_attempt_id': receipt['attempt_id'], 'producer_receipt': receipt}
        return {'status': 'unknown', 'reason': receipt.get('reason', 'U18 has not confirmed a start'), 'producer_receipt': receipt}
