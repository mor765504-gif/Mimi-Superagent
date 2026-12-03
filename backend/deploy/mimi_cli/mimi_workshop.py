"""Workshop projection and bounded controls over the owned Hermes runtime.

Collection is a receipt-backed read, never an acceptance or delivery operation.
The caller supplies the already-running Core, C1 profile host and native runtime.
"""
import hashlib
import asyncio
import concurrent.futures
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from threading import RLock
import time
from datetime import datetime, timedelta, timezone
from contextlib import closing

from assisthub_core.ui26_profiles import ProfileError
from server.shared.workshop_control import WorkshopError
from mimi_orchestration.contracts import stable_id
from mimi_orchestration.console_projection import project_native_console, sanitize_ref


def _import_t0_bridge():
    try:
        from mimi_orchestration.t0_bridge import UnifiedT0SessionBridge
    except ImportError:
        from deploy.hermes.plugins.mimi_orchestration.t0_bridge import UnifiedT0SessionBridge
    return UnifiedT0SessionBridge


class NativeWorkshop:
    def __init__(self, *, core_host, profile_host, native, scope, workspace, repo_id, journal_path, unified_controller=None, shared_store=None):
        self.core, self.profiles, self.native = core_host, profile_host, native
        self.scope, self.repo_id = tuple(scope), repo_id
        if len(self.scope) != 2 or not all(isinstance(x, str) and x for x in (*self.scope, repo_id)):
            raise ValueError('trusted_scope_and_repo_required')
        path = Path(workspace).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise ValueError('configure_existing_workspace')
        self.workspace = path.resolve(strict=True)
        if self.workspace.stat().st_uid != os.getuid():
            raise ValueError('workspace_owner_required')
        probe = subprocess.run(['git', '-C', str(self.workspace), 'rev-parse', '--show-toplevel'],
                               capture_output=True, text=True, timeout=5)
        if probe.returncode or Path(probe.stdout.strip()).resolve() != self.workspace:
            raise ValueError('configure_workspace_git_root')
        if profile_host.services[self.scope].store is not core_host.store:
            raise ValueError('workshop_core_store_mismatch')
        if unified_controller is not None:
            t0_bridge_cls = _import_t0_bridge()
            if isinstance(unified_controller, t0_bridge_cls):
                unified_controller = unified_controller.controller
            if getattr(unified_controller, 'repo_id', None) != self.repo_id:
                raise ValueError('unified_controller_repo_mismatch')
            ctrl_store = getattr(unified_controller, 'store', None)
            if ctrl_store is None:
                raise ValueError('unified_controller_store_required')
            if shared_store is not None and ctrl_store is not shared_store:
                raise ValueError('unified_controller_store_mismatch')
            self.unified_controller = unified_controller
            self.shared_store = ctrl_store
        elif shared_store is not None:
            t0_bridge_cls = _import_t0_bridge()
            bridge = t0_bridge_cls.from_shared_store(
                store=shared_store,
                repo_id=self.repo_id,
                repo_root=self.workspace,
            )
            self.unified_controller = bridge.controller
            self.shared_store = shared_store
        else:
            self.unified_controller = None
            self.shared_store = None
        self._t0_lock = RLock()
        self._convergence_binding = None
        self._convergence_cleanup = None
        self.journal_path = journal_path
        if journal_path.is_symlink():
            raise ValueError('journal_symlink_forbidden')
        fd = os.open(journal_path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        os.close(fd)
        if journal_path.stat().st_uid != os.getuid() or journal_path.stat().st_mode & 0o077:
            raise ValueError('private_owned_journal_required')
        with closing(sqlite3.connect(journal_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS collections (id TEXT PRIMARY KEY, request TEXT NOT NULL, response TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS controls (id TEXT PRIMARY KEY, request TEXT NOT NULL, plan TEXT NOT NULL)')
        from deploy.mimi_cli.mimi_collaboration_features import WorkshopCollaborationHub
        self.collaboration = WorkshopCollaborationHub(journal_path=journal_path, runtime=native, scope=self.scope)

    def _call_t0(self, operation, payload):
        continuous = operation.startswith('convergence.')
        with self._t0_lock:
            if self.unified_controller is None and self._convergence_binding is not None:
                from deploy.mimi_cli.t0_unified_controller import bind_workshop_convergence
                path = self._convergence_binding
                try:
                    controller, cleanup = bind_workshop_convergence(
                        path, state_dir=path.parent, repo_id=self.repo_id, workspace=self.workspace,
                    )
                except (OSError, ValueError, SyntaxError, ImportError, AttributeError, KeyError, TypeError, RuntimeError) as error:
                    raise WorkshopError(503, 'CONVERGENCE_UNAVAILABLE',
                                        'Host convergence binding is unavailable') from error
                self.unified_controller = controller
                self.shared_store = controller.store
                self._convergence_cleanup = cleanup
            controller = self.unified_controller
            driver = getattr(controller, 'convergence', None)
            if continuous and driver is None:
                raise WorkshopError(503, 'CONVERGENCE_UNAVAILABLE', 'Host convergence controller is not bound')
            if controller is None:
                raise WorkshopError(503, 'T0_UNIFIED_UNCONFIGURED', 'Unified T0 controller is not bound')
            if self.shared_store is not None and controller.store is not self.shared_store:
                raise WorkshopError(500, 'T0_STORE_MISMATCH', 'Unified T0 controller store mismatch')
            bridge = _import_t0_bridge()(controller)
            if operation == 'convergence.status':
                return {**bridge.status(), 'convergence': driver.status()}
            if operation == 'convergence.step':
                return driver.step()
            if operation == 't0_unified.status':
                return bridge.status()
            if operation == 't0_unified.list_tasks':
                return bridge.list_tasks()
            if operation == 't0_unified.recover':
                return bridge.recover()
            req_key = payload.get('request_key')
            goal = payload.get('goal')
            if not isinstance(req_key, str) or not req_key.strip() or not isinstance(goal, str) or not goal.strip():
                raise WorkshopError(400, 'INVALID_REQUEST', 'request_key and goal are required')
            return bridge.submit_goal(request_id=req_key, goal=goal)

    def _close_convergence(self):
        with self._t0_lock:
            self._convergence_binding = None
            if self._convergence_cleanup is not None:
                self._convergence_cleanup()
                self._convergence_cleanup = None
                self.unified_controller = None
                self.shared_store = None

    def _auth(self, identity):
        if self.profiles.scope(identity) != self.scope:
            raise WorkshopError(403, 'WORKSHOP_FORBIDDEN', 'Scope is not authorized')

    def _read(self, identity):
        self._auth(identity)
        store = self.native.store
        with store.lock:
            version = store.version
            raw = {k: store.all(k) for k in ('tasks', 'attempts', 'results', 'events')}
        service, port = self.profiles.services[self.scope], self.profiles.ports[self.scope]
        visible = {}
        for task in raw['tasks']:
            ref = task.get('ui26_turn_ref')
            if not isinstance(ref, dict) or set(ref) != {'scope', 'operation_id'} or ref['scope'] != list(self.scope):
                continue
            oid = ref['operation_id']
            if not isinstance(oid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', oid):
                continue
            try:
                descriptor = service.validate_operation(port, oid)
                # Re-resolve current C1 route; validate_operation fences rotations.
                if service.resolve(descriptor['native_sid'])['route_id'] != descriptor['route_id']:
                    continue
            except ProfileError:
                continue
            visible[task['task_id']] = task
        self._auth(identity)
        # Revalidate after reading native state, as in mimi_progress.
        for tid, task in list(visible.items()):
            try:
                service.validate_operation(port, task['ui26_turn_ref']['operation_id'])
            except ProfileError:
                del visible[tid]
        attempts = {a['attempt_id']: a for a in raw['attempts'] if a.get('task_id') in visible}
        events = [e for e in raw['events'] if e.get('attempt_id') in attempts]
        results = [r for r in raw['results'] if r.get('task_id') in visible and r.get('attempt_id') in attempts]
        return version, visible, attempts, events, results

    @staticmethod
    def _result(task, attempt, results, events):
        result = next((r for r in results if r.get('result_id') == task.get('result_id')
                       and r.get('attempt_id') == attempt.get('attempt_id')), None)
        if not result or not result.get('receipt_id') or not result.get('result_ref'):
            return None
        matches = [e for e in events if e.get('kind') == 'execution_finished'
                   and e.get('attempt_id') == attempt['attempt_id']
                   and e.get('native_ref') == attempt.get('native_ref') and attempt.get('native_ref') is not None
                   and e.get('receipt_id') == result['receipt_id'] and e.get('result_ref') == result['result_ref']
                   and e.get('basis') == result.get('basis')
                   and (e.get('result_id') or stable_id(attempt['attempt_id'], result['receipt_id'])) == result['result_id']]
        receipts = [e.get('receipt') for e in matches]
        if not receipts or not all(isinstance(x, dict) and isinstance(x.get('results'), list)
                                   and x['results'] and all(isinstance(v, dict) and isinstance(v.get('summary'), str) for v in x['results']) for x in receipts):
            return None
        if any(x != receipts[0] for x in receipts):
            return None
        return dict(result_id=result['result_id'], result_ref=result['result_ref'], receipt_id=result['receipt_id'],
                    summaries=[x['summary'] for x in receipts[0]['results']],
                    verification='verified' if result.get('valid') is True and result.get('verified') is True else
                    'unverified' if result.get('valid') is True and result.get('verified') is False else 'invalid')

    def call(self, operation, payload, identity):
        self._auth(identity)
        if not isinstance(payload, dict) or payload.get('repo_id') != self.repo_id:
            raise WorkshopError(403, 'WORKSHOP_FORBIDDEN', 'Repository is not authorized')
        allowed = {'snapshot': {'repo_id'}, 'console': {'repo_id'}, 'events': {'repo_id', 'after_seq', 'limit', 'group_id', 'session_id', 'task_id'},
                   'workshop_redo.tasks': {'repo_id'},
                   'workshop_redo.collect': {'repo_id', 'task_id', 'attempt_id', 'expected_version', 'request_key'},
                   'workshop_request_status': {'repo_id','task_id','request_key','operation'},
                   'workshop_redo.redo': {'repo_id', 'task_id', 'attempt_id', 'expected_version', 'request_key', 'runner_ref', 'task_spec'},
                   'stop': {'repo_id', 'task_id', 'attempt_id', 'expected_revision', 'request_key'},
                   'hold': {'repo_id', 'task_id', 'expected_revision', 'request_key', 'reason', 'resume_rule'},
                   'resume': {'repo_id', 'task_id', 'expected_revision', 'request_key'},
                   'inspect': {'repo_id', 'task_id', 'attempt_id', 'expected_revision', 'request_key'},
                   'release': {'repo_id', 'task_id', 'attempt_id', 'expected_revision', 'request_key'},
                   'workshop_accept.current': {'repo_id', 'task_id', 'attempt_id'},
                   'workshop_accept.dispatch': {'repo_id', 'task_id', 'attempt_id', 'request_key', 'expected_revision', 'base_sha', 'candidate_sha', 'acceptance_refs'},
                   'read_ui_incidents': {'repo_id'}, 'read_ui_decisions': {'repo_id','incident_id'},
                   'record_ui_decision': {'repo_id','request_key','incident_id','expected_version','action'},
                   'correct_ui_decision': {'repo_id','request_key','incident_id','expected_version','supersedes','reason'},
                   'resume_ui_redo': {'repo_id','decision_ref'},
                   't0_unified.status': {'repo_id'},
                   't0_unified.list_tasks': {'repo_id'},
                   't0_unified.recover': {'repo_id'},
                   't0_unified.submit_goal': {'repo_id', 'request_key', 'goal'},
                   'convergence.status': {'repo_id'},
                   'convergence.step': {'repo_id'},
                   'convergence.dispatch': {'repo_id', 'request_key', 'goal'},
                   'collab.snapshot': {'repo_id', 'window_id', 'session_id', 'group_id'},
                   'collab.events': {'repo_id', 'after_seq', 'limit', 'group_id', 'session_id', 'task_id'},
                   'collab.discuss': {'repo_id', 'group_id', 'window_id', 'session_id', 'text', 'sender_seat', 'mentions', 'reply_to', 'attachments', 'idempotency_key', 'kind', 'takeover_window_id', 'causality_chain', 'allow_everyone'},
                   'collab.handoff': {'repo_id', 'source_session_id', 'target_session_id', 'grant_ref', 'message_id', 'source_group_id', 'target_group_id', 'source_window_id', 'target_window_id', 'source_seat_id', 'target_seat_id', 'task_id', 'attempt_id', 'revision', 'causality_chain', 'hop_budget', 'body', 'summary', 'reply_to', 'mentions', 'attachments', 'capsule_refs', 'idempotency_key', 'requires_formal_task', 'steer', 'kind'},
                   'collab.reconcile': {'repo_id', 'delivery_id', 'idempotency_key'},
                   'collab.consume': {'repo_id', 'delivery_id', 'request_trace_id', 'request_included', 'step_observed', 'proof'},
                   'collab.accept': {'repo_id', 'delivery_id', 'result_ref', 'acceptance_proof'},
                   'collab.revise': {'repo_id', 'source_session_id', 'new_revision', 'task_id', 'source_group_id', 'reason'},
                   'collab.revoke': {'repo_id', 'grant_id', 'reason'},
                   'collab.flags': {'repo_id', 'group_id', 'window_id', 'muted', 'dnd', 'stop_forwarding', 'reply_in_group_only', 'hop_budget', 'active_turn_id', 'steer_supported', 'clear_active_turn'},
                   'collab.read': {'repo_id', 'window_id', 'session_id', 'up_to_seq'},
                   **{name: {'repo_id','task_id','session_id','request_key','run_id','op_id','target_ref','action_ref','expected_target_version','material_ref','output_ref','version','revision','attempt_id','result_id'}
                      for name in ('delivery.describe','delivery.execute','delivery.reconcile','delivery.artifacts','delivery.resolve_artifact','delivery.preview','delivery.runs','delivery.github_status','delivery.github_refresh')}}
        if operation not in allowed:
            raise WorkshopError(503, 'NATIVE_OPERATION_UNAVAILABLE', 'Operation is not bound in this slice')
        if set(payload) - allowed[operation]:
            raise WorkshopError(400, 'HOST_FIELDS_FORBIDDEN', 'Unexpected host or browser fields')
        if operation.startswith('collab.'):
            return self._collab_call(operation, payload, identity)
        if operation.startswith(('t0_unified.', 'convergence.')):
            return self._call_t0(operation, payload)
        if operation.startswith('workshop_accept.'):
            if getattr(self, 'acceptance', None) is None:
                raise WorkshopError(503, 'ACCEPTANCE_UNCONFIGURED', 'Trusted project checks are not configured')
            return self.acceptance.call(operation, payload, identity)
        if operation in ('read_ui_incidents','read_ui_decisions','record_ui_decision','correct_ui_decision','resume_ui_redo'):
            return self.flags.call(operation,payload,identity)
        if operation.startswith('delivery.'):
            if operation == 'delivery.reconcile':
                _,visible,_,_,_=self._read(identity)
                if payload.get('task_id') not in visible:
                    raise WorkshopError(404,'TASK_NOT_FOUND','Task is unavailable')
            if operation == 'delivery.describe':
                view=self.delivery.call(operation,payload,identity)
                if view.get('run_id'):
                    opid=stable_id('native-delivery',list(self.scope),view['run_id'])
                    with closing(sqlite3.connect(self.journal_path)) as db:
                        row=db.execute('SELECT request FROM native_deliveries WHERE id=?',(opid,)).fetchone()
                    if row:
                        return self.delivery.call('delivery.reconcile',dict(json.loads(row[0]),repo_id=self.repo_id),identity)
                return view
            return self.delivery.call(operation,payload,identity)
        revision, tasks, attempts, events, results = self._read(identity)
        if operation == 'workshop_request_status':
            task=tasks.get(payload.get('task_id')); key=payload.get('request_key'); kind=payload.get('operation')
            if task is None: raise WorkshopError(404,'TASK_NOT_FOUND','Task is unavailable')
            if not isinstance(key,str) or not 1<=len(key)<=200 or kind not in ('hold','resume','stop','redo','collect'):
                raise WorkshopError(400,'INVALID_REQUEST','Operation and request key required')
            if kind=='collect':
                opid=stable_id('native-collect',list(self.scope),self.repo_id,key)
                with closing(sqlite3.connect(self.journal_path)) as db:
                    row=db.execute('SELECT request,response FROM collections WHERE id=?',(opid,)).fetchone()
                if not row:return {'status':'unknown','request_key':key}
                request=json.loads(row[0]);reply=json.loads(row[1])
                if request.get('task_id')!=task['task_id']: raise WorkshopError(403,'WORKSHOP_FORBIDDEN','Request scope differs')
                if reply.get('status')=='collected':
                    current=attempts.get(task.get('current_attempt'))
                    if not current or self._result(task,current,results,events)!=reply.get('result'):
                        raise WorkshopError(409,'CURRENT_RESULT_CHANGED','Current receipt changed')
                return {**reply,'request_key':key}
            native_kind='workshop_redo.redo' if kind=='redo' else kind
            opid=stable_id('native-control',list(self.scope),self.repo_id,native_kind,key)
            with closing(sqlite3.connect(self.journal_path)) as db:
                row=db.execute('SELECT plan FROM controls WHERE id=?',(opid,)).fetchone()
            if not row:return {'status':'unknown','request_key':key}
            plan=json.loads(row[0])
            if plan.get('task_id')!=task['task_id']: raise WorkshopError(403,'WORKSHOP_FORBIDDEN','Request scope differs')
            step='amend' if kind=='redo' else 'hold' if kind=='hold' or (kind=='resume' and plan.get('hold_mode')) else kind
            decision_id=stable_id(plan['scope_ref'],plan['principal_ref'],'workshop:'+opid+':'+step)
            with self.native.store.lock: decision=self.native.store.get('decisions',decision_id)
            if not decision:return {'status':'unknown','request_key':key,'operation_id':opid}
            if kind=='redo':
                current=attempts.get(task.get('current_attempt'))
                changed=bool(current and current['attempt_id']!=plan['attempt_id'])
                belongs=bool(changed and current.get('generation')==plan['generation']+1 and task.get('revision')==plan['task_revision']+1)
                started=bool(belongs and current.get('native_ref') and
                    any(e.get('attempt_id')==current['attempt_id'] and e.get('kind')=='execution_started' and e.get('native_ref')==current['native_ref'] for e in events))
                return {'status':'started' if started else 'unknown' if changed and not belongs else 'pending','request_key':key,'operation_id':opid,
                        'task_id':task['task_id'],'attempt_id':current['attempt_id'] if started else None,'linked':False}
            return {'status':'acknowledged','request_key':key,'operation_id':opid,'task_id':task['task_id']}
        observed_at = time.time()
        per_task, per_attempt, runtime_console = project_native_console(
            tasks=list(tasks.values()), attempts=list(attempts.values()),
            events=events, results=results,
            repo_id=self.repo_id, revision=revision, observed_at=observed_at,
            source='mimi_orchestration.store',
        )
        scope_dict = {'principal': self.scope[0], 'profile': self.scope[1]}
        needs_rich_projection = operation in ('snapshot', 'workshop_redo.tasks', 'events', 'inspect')
        persisted_acc, persisted_del = self._read_persisted_proofs(tasks) if needs_rich_projection else ({}, {})
        op_sessions = self._resolve_operation_sessions(tasks) if needs_rich_projection else {}
        task_last_seq = {}
        rows = []
        for t in tasks.values():
            tid = t['task_id']
            pt = per_task.get(tid, {})
            aid = t.get('current_attempt')
            att = attempts.get(aid) if aid else None
            acc_proof = persisted_acc.get(tid)
            del_receipt = persisted_del.get(tid)
            t_events = [e for e in events if e.get('attempt_id') in attempts and attempts[e['attempt_id']]['task_id'] == tid]
            t_res = self._result(t, att, results, events) if att else None
            # Honest 4-stage / 6-node stage projection: NATIVE_SATISFIED alone is not Accepted/Delivered.
            if del_receipt and del_receipt.get('delivered') is True:
                stage = 'Delivered'
            elif acc_proof and acc_proof.get('accepted') is True:
                stage = 'Accepted'
            elif t_res is not None and any(e.get('kind') == 'step_observed' for e in t_events):
                stage = 'Consumed'
            elif att is not None:
                stage = 'Routed'
            else:
                stage = 'Durable'
            rows.append({'spec': {'task_id': tid, 'repo_id': self.repo_id, 'goal': t.get('goal'),
                                  'dependencies': [d.get('task_id') for d in t.get('dependencies', [])]},
                         'task_id': tid,
                         'attempt_id': aid,
                         'current_attempt_id': aid,
                         'revision': t.get('revision', revision),
                         'scope': scope_dict,
                         'group_id': t.get('group_id'),
                         'session_id': t.get('session_id') or op_sessions.get(tid),
                         'message_id': t.get('message_id'),
                         'seq': 0,
                         'stage': stage,
                         'acceptance_proof': acc_proof,
                         'delivery_receipt': del_receipt,
                         'state': 'NATIVE_' + str(t.get('disposition', 'UNKNOWN')), 'native_disposition': t.get('disposition'),
                         'waiting_reason': t.get('waiting_reason'), 'admission_held': bool(t.get('admission_held')),
                         'hold_reason': t.get('hold_reason'), 'stop_requested': t.get('stop_requested') is True,
                         'operation_id': t['ui26_turn_ref']['operation_id'],
                         'parent_task_id': pt.get('parent_task_id'),
                         'child_task_ids': pt.get('child_task_ids', []),
                         'seat': pt.get('seat'),
                         'environment_id': pt.get('environment_id'),
                         'environment_ref': pt.get('environment_ref'),
                         'node_id': pt.get('node_id'),
                         'window_id': pt.get('window_id'),
                         'locks': pt.get('locks', []),
                         'activity': pt.get('activity'),
                         'takeover': pt.get('takeover'),
                         'failure': pt.get('failure'),
                         'cancellation': pt.get('cancellation'),
                         'queued': pt.get('queued', False),
                         'log_refs': pt.get('log_refs', []),
                         'result_links': pt.get('result_links', [])})
        projected_attempts = []
        for a in attempts.values():
            pa = per_attempt.get(a['attempt_id'], {})
            projected_attempts.append(dict(attempt_id=a['attempt_id'], task_id=a['task_id'], generation=a.get('generation'),
                runner_ref=tasks[a['task_id']].get('execution_profile_ref'), state=a.get('phase', 'UNKNOWN'),
                process_ref=None, quiet=a.get('quiet'),
                environment_id=pa.get('environment_id'), node_id=pa.get('node_id'), window_id=pa.get('window_id'),
                activity=pa.get('activity'), log_refs=pa.get('log_refs', []),
                result_refs=[r['result_ref'] for r in results if r.get('attempt_id') == a['attempt_id'] and r.get('result_ref')]))
        projected_events = []
        row_by_tid = {r['task_id']: r for r in rows}
        for i, e in enumerate(events, 1):
            ev_occurred = e.get('occurred_at') if isinstance(e.get('occurred_at'), (int, float)) else None
            ev_summary = next((e.get(f)[:240] for f in ('activity', 'summary', 'detail', 'prompt', 'reason', 'error') if isinstance(e.get(f), str) and e.get(f).strip()), None)
            tid = attempts[e['attempt_id']]['task_id']
            task_last_seq[tid] = i
            t_row = row_by_tid.get(tid, {})
            ev_kind = e.get('kind')
            ev_stage = (
                'Consumed' if ev_kind == 'step_observed'
                else 'Routed' if ev_kind in ('input_queued', 'request_included', 'execution_started')
                else t_row.get('stage')
            )
            projected_events.append(dict(
                seq=i,
                event_id=e.get('event_id'),
                event_type=ev_kind,
                attempt_id=e.get('attempt_id'),
                task_id=tid,
                revision=t_row.get('revision', revision),
                scope=scope_dict,
                group_id=e.get('group_id') or t_row.get('group_id'),
                session_id=e.get('session_id') or t_row.get('session_id'),
                message_id=e.get('message_id') or t_row.get('message_id'),
                stage=ev_stage,
                acceptance_proof=t_row.get('acceptance_proof') if ev_kind == 'execution_finished' else None,
                delivery_receipt=t_row.get('delivery_receipt'),
                occurred_at=ev_occurred,
                observed_at=observed_at,
                evidence_ref=sanitize_ref(e.get('evidence_ref')),
                summary=ev_summary,
            ))
        for r in rows:
            r['seq'] = task_last_seq.get(r['task_id'], 0)
        claims = [dict(owner_ref=a['attempt_id'], resource=k, units=v)
                  for a in attempts.values() if not a.get('quiet') for k, v in a.get('claims', {}).items()]
        cursor_seq = projected_events[-1]['seq'] if projected_events else 0
        snapshot = dict(repo_id=self.repo_id, revision=revision, scope=scope_dict, cursor_seq=cursor_seq,
                        tasks=rows, attempts=projected_attempts,
                        claims=claims, events=projected_events, links=[], runtime_console=runtime_console,
                        source='mimi_orchestration.store', observed_at=observed_at)
        flags_obj = getattr(self, 'flags', None)
        if flags_obj is not None and operation in ('snapshot', 'console', 'inspect'):
            decision_log = flags_obj.decision_log(identity)
            runtime_console['decision_log'] = decision_log
            snapshot['decision_log'] = decision_log
        snapshot['workers'] = []
        for a in projected_attempts:
            tid = a['task_id']
            pa = per_attempt.get(a['attempt_id'], {})
            pt = per_task.get(tid, {})
            snapshot['workers'].append(dict(attempt_id=a['attempt_id'], task_id=tid, repo_id=self.repo_id,
                parent_task_id=pt.get('parent_task_id'),
                generation=a['generation'], current=tasks[tid].get('current_attempt') == a['attempt_id'],
                executor=a['runner_ref'], seat=pa.get('seat'), model=pa.get('model'), state=a['state'],
                goal=tasks[tid].get('goal'),
                environment_id=pa.get('environment_id'), environment_ref=pa.get('environment_ref'),
                node_id=pa.get('node_id'), window_id=pa.get('window_id'),
                waiting_reason=tasks[tid].get('waiting_reason'),
                admission_held=bool(tasks[tid].get('admission_held')),
                hold_reason=tasks[tid].get('hold_reason'),
                activity=pa.get('activity'), takeover=pt.get('takeover'),
                failure=pt.get('failure'), cancellation=pt.get('cancellation'),
                locks=pa.get('locks', []), log_refs=pa.get('log_refs', []),
                result_links=pa.get('result_links', []),
                input=None, output_refs=a['result_refs'], quiet=a['quiet'],
                stop_requested=tasks[tid].get('stop_requested') is True,
                claims=[c for c in claims if c['owner_ref'] == a['attempt_id']], observed_at=observed_at))
        if operation == 'console':
            return runtime_console
        if operation == 'events':
            start, limit = payload.get('after_seq', 0), payload.get('limit', 100)
            if type(start) is not int or type(limit) is not int or start < 0 or not 1 <= limit <= 1000:
                raise WorkshopError(400, 'INVALID_QUERY', 'Invalid event page')
            filtered = [
                ev for ev in projected_events
                if ev['seq'] > start
                and (payload.get('group_id') is None or ev.get('group_id') == payload.get('group_id'))
                and (payload.get('session_id') is None or ev.get('session_id') == payload.get('session_id'))
                and (payload.get('task_id') is None or ev.get('task_id') == payload.get('task_id'))
            ]
            page = filtered[:limit]
            return {
                'events': page,
                'after_seq': start,
                'next_seq': page[-1]['seq'] if page else start,
                'cursor_seq': cursor_seq,
                'has_more': len(filtered) > len(page),
                'revision': revision,
                'scope': scope_dict,
                'source': snapshot['source'],
            }
        if operation in ('stop', 'hold', 'resume', 'inspect', 'release', 'workshop_redo.redo'):
            return self._control(operation, payload, identity, revision, tasks, attempts, snapshot)
        if operation != 'workshop_redo.collect':
            return snapshot
        task = tasks.get(payload.get('task_id'))
        if task is None:
            raise WorkshopError(404, 'TASK_NOT_FOUND', 'Task is unavailable')
        if task.get('current_attempt') != payload.get('attempt_id') or not task.get('current_attempt'):
            raise WorkshopError(409, 'STALE_ATTEMPT', 'Current attempt changed')
        key = payload.get('request_key')
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            raise WorkshopError(400, 'REQUEST_KEY_REQUIRED', 'Stable request key required')
        result = self._result(task, attempts[task['current_attempt']], results, events)
        operation_id = stable_id('native-collect', list(self.scope), self.repo_id, key)
        request = json.dumps(payload, sort_keys=True, separators=(',', ':'))
        with closing(sqlite3.connect(self.journal_path, timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._auth(identity)
            try:
                self.profiles.services[self.scope].validate_operation(self.profiles.ports[self.scope],
                    task['ui26_turn_ref']['operation_id'])
            except ProfileError as exc:
                raise WorkshopError(403, 'WORKSHOP_FORBIDDEN', 'Task authority was revoked') from exc
            old = db.execute('SELECT request,response FROM collections WHERE id=?', (operation_id,)).fetchone()
            if old:
                if old[0] != request:
                    raise WorkshopError(409, 'REQUEST_CONFLICT', 'Request key already used')
                saved = json.loads(old[1])
                if saved['status'] == 'collected':
                    if not result or result != saved['result']:
                        raise WorkshopError(409, 'CURRENT_RESULT_CHANGED', 'Current receipt changed')
                    return saved
            if not old and (type(payload.get('expected_version')) is not int or payload['expected_version'] != revision):
                raise WorkshopError(409, 'STALE_STATE', 'Refresh the authoritative revision')
            response = dict(status='collected' if result else 'pending', operation_id=operation_id,
                            task_id=task['task_id'], attempt_id=task['current_attempt'], revision=revision,
                            result=result, source='mimi_orchestration.store')
            db.execute('INSERT INTO collections VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET response=excluded.response',
                       (operation_id, request, json.dumps(response, sort_keys=True)))
            return response

    def _on_native_loop(self, fn):
        loop = self.native._loop
        if loop is None or not loop.is_running():
            raise WorkshopError(503, 'NATIVE_LOOP_UNAVAILABLE', 'Native host loop is not running')
        async def invoke():
            return fn()
        try:
            if asyncio.get_running_loop() is loop:
                raise WorkshopError(503, 'NATIVE_LOOP_REENTRANT', 'Control call must not block the native loop')
        except RuntimeError:
            pass
        future = asyncio.run_coroutine_threadsafe(invoke(), loop)
        try:
            return future.result(timeout=10)
        except concurrent.futures.TimeoutError as exc:
            # Do not cancel: the command may have crossed its commit boundary.
            raise WorkshopError(503, 'NATIVE_OUTCOME_UNKNOWN', 'Retry the same request key') from exc

    def _control(self, operation, payload, identity, revision, tasks, attempts, snapshot):
        task = tasks.get(payload.get('task_id'))
        if task is None:
            raise WorkshopError(404, 'TASK_NOT_FOUND', 'Task is unavailable')
        aid = task.get('current_attempt')
        if operation not in ('hold', 'resume', 'workshop_redo.redo') and (not aid or payload.get('attempt_id') != aid):
            raise WorkshopError(409, 'STALE_ATTEMPT', 'Current attempt changed')
        attempt = attempts.get(aid)
        if operation == 'inspect':
            return snapshot
        if operation == 'release':
            if payload.get('expected_revision') != revision:
                raise WorkshopError(409, 'STALE_STATE', 'Refresh the authoritative revision')
            if not attempt or not attempt.get('quiet'):
                raise WorkshopError(409, 'NATIVE_NOT_QUIET', 'Native claims remain held until quiet evidence')
            return dict(state='QUIET', attempt_id=aid, claims_released=True, source='mimi_orchestration.store')
        key = payload.get('request_key')
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            raise WorkshopError(400, 'REQUEST_KEY_REQUIRED', 'Stable request key required')
        expected = payload.get('expected_version' if operation == 'workshop_redo.redo' else 'expected_revision')
        if type(expected) is not int:
            raise WorkshopError(400, 'INVALID_REVISION', 'Revision required')
        opid = stable_id('native-control', list(self.scope), self.repo_id, operation, key)
        request = json.dumps(payload, sort_keys=True, separators=(',', ':'))
        with closing(sqlite3.connect(self.journal_path, timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT request,plan FROM controls WHERE id=?', (opid,)).fetchone()
            if old and old[0] != request:
                raise WorkshopError(409, 'REQUEST_CONFLICT', 'Request key already used')
            if old:
                plan = json.loads(old[1])
            else:
                if operation == 'workshop_redo.redo' and (not aid or payload.get('attempt_id') != aid):
                    raise WorkshopError(409, 'STALE_ATTEMPT', 'Current attempt changed')
                if expected != revision:
                    raise WorkshopError(409, 'STALE_STATE', 'Refresh the authoritative revision')
                if operation == 'workshop_redo.redo':
                    runner = payload.get('runner_ref')
                    if runner is not None and runner != task.get('execution_profile_ref'):
                        raise WorkshopError(400, 'RUNNER_UNAVAILABLE', 'Runner must match the native binding')
                    spec = payload.get('task_spec')
                    current_spec = next(t['spec'] for t in snapshot['tasks'] if t['spec']['task_id'] == task['task_id'])
                    if spec is not None and (not isinstance(spec, dict) or set(spec) != set(current_spec)
                            or any(spec[k] != current_spec[k] for k in current_spec if k != 'goal')
                            or not isinstance(spec['goal'], str) or not spec['goal'].strip()):
                        raise WorkshopError(400, 'TASK_SPEC_INVALID', 'Only the goal may be changed')
                    goal = spec['goal'] if spec else task['goal']
                else:
                    goal = None
                if operation == 'hold' and (not isinstance(payload.get('reason'), str) or not payload['reason'].strip()
                        or payload.get('resume_rule', 'manual_after_terminal_and_claims_released') != 'manual_after_terminal_and_claims_released'):
                    raise WorkshopError(400, 'HOLD_INVALID', 'A reason and the supported resume rule are required')
                plan = dict(task_id=task['task_id'], attempt_id=aid, generation=task['generation'],
                            task_revision=task['revision'], principal_ref=task['principal_ref'],
                            scope_ref=task['scope_ref'], origin_event_id='workshop:'+opid, goal=goal,
                            hold_revision=task.get('hold_revision', 0),
                            hold_mode=(operation == 'hold' or (operation == 'resume' and bool(task.get('admission_held')))),
                            hold_reason=payload.get('reason', '') if operation == 'hold' else '')
                db.execute('INSERT INTO controls VALUES (?,?,?)', (opid, request, json.dumps(plan, sort_keys=True)))
                db.commit()  # intent survives a lost native acknowledgement
            self._auth(identity)
            try:
                self.profiles.services[self.scope].validate_operation(self.profiles.ports[self.scope], task['ui26_turn_ref']['operation_id'])
            except ProfileError as exc:
                raise WorkshopError(403, 'WORKSHOP_FORBIDDEN', 'Task authority was revoked') from exc
            old_attempt = attempts.get(plan['attempt_id'])
            if operation == 'workshop_redo.redo' and (old_attempt is None or not old_attempt.get('quiet')):
                return dict(status='pending', reason='native_quiet_unconfirmed', task_id=task['task_id'],
                            old_attempt_id=plan['attempt_id'], operation_id=opid)
            def command(method, step, *args, on_loop=False):
                request_id = 'workshop:' + opid + ':' + step
                ctx = dict(principal_ref=plan['principal_ref'], scope_ref=plan['scope_ref'],
                           origin_event_id=plan['origin_event_id'], writer_epoch=self.native.writer_epoch)
                def run():
                    self._auth(identity)
                    try:
                        self.profiles.services[self.scope].validate_operation(self.profiles.ports[self.scope],
                            task['ui26_turn_ref']['operation_id'])
                    except ProfileError as exc:
                        raise WorkshopError(403, 'WORKSHOP_FORBIDDEN', 'Task authority was revoked') from exc
                    with self.native.store.lock:
                        decision = self.native.store.get('decisions', stable_id(ctx['scope_ref'], ctx['principal_ref'], request_id))
                        current = self.native.store.get('tasks', plan['task_id'])
                        if decision is None and (not current or current.get('current_attempt') != plan['attempt_id']
                                or current.get('generation') != plan['generation']):
                            raise WorkshopError(409, 'STALE_ATTEMPT', 'Native attempt changed')
                        expected_task_revision = plan['task_revision'] + (1 if operation == 'workshop_redo.redo' and step == 'resume' else 0)
                        if decision is None and current.get('revision') != expected_task_revision:
                            raise WorkshopError(409, 'STALE_STATE', 'Native task revision changed')
                        return getattr(self.native, method)(ctx, request_id, *args)
                result = run() if on_loop else self._on_native_loop(run)
                if result['outcome'] not in ('ACCEPTED', 'REPLAYED'):
                    raise WorkshopError(409, 'NATIVE_COMMAND_REJECTED', result.get('waiting_reason') or result['outcome'])
                return result
            if operation == 'stop':
                command('stop_task', 'stop', task['task_id'], plan['generation'], 'workshop user request')
                return dict(state='STOP_REQUESTED', confirmed=False, attempt_id=aid, operation_id=opid,
                            claims_released=False, source='mimi_orchestration.runtime')
            if operation == 'hold' or (operation == 'resume' and plan.get('hold_mode')):
                held_attempt = attempts.get(plan['attempt_id'])
                if operation == 'resume' and held_attempt and not held_attempt.get('quiet'):
                    # A reserved attempt whose start was explicitly fenced by
                    # WAIT_HOLD has no crossed native launch. Releasing the
                    # hold resumes that same reservation, never a new attempt.
                    start_action = self.native.store.get('actions', stable_id('start', plan['attempt_id']))
                    fenced = (held_attempt.get('native_ref') is None and start_action
                              and start_action.get('last_status') == 'WAIT_HOLD')
                    if not fenced:
                        return dict(state='WAIT_QUIET', admission_held=True, operation_id=opid,
                                    attempt_id=plan['attempt_id'], source='mimi_orchestration.runtime')
                command('set_hold', 'hold', task['task_id'], plan['task_revision'], plan['hold_revision'], operation == 'hold', plan['hold_reason'])
                return dict(state='ADMISSION_HELD' if operation == 'hold' else 'ADMISSION_RELEASED',
                            admission_held=operation == 'hold', operation_id=opid,
                            attempt_id=plan['attempt_id'], source='mimi_orchestration.runtime')
            if operation == 'resume':
                command('resume_task', 'resume', task['task_id'], plan['task_revision'])
                return dict(state='RESUME_REQUESTED', operation_id=opid, confirmed=False, source='mimi_orchestration.runtime')
            def redo_on_loop():
                amend_key = stable_id(plan['scope_ref'], plan['principal_ref'], 'workshop:'+opid+':amend')
                with self.native.store.lock:
                    current = self.native.store.get('tasks', plan['task_id'])
                    applied = self.native.store.get('decisions', amend_key)
                    if applied and current and current.get('current_attempt') != plan['attempt_id']:
                        if current.get('generation') != plan['generation']+1 or current.get('revision') != plan['task_revision']+1:
                            raise WorkshopError(409, 'STALE_ATTEMPT', 'Native task advanced beyond this redo')
                        return
                command('amend_task', 'amend', task['task_id'], plan['task_revision'],
                        'workshop:'+opid, {'goal':plan['goal']}, on_loop=True)
                command('resume_task', 'resume', task['task_id'], plan['task_revision']+1, on_loop=True)
            self._on_native_loop(redo_on_loop)
            _, fresh_tasks, fresh_attempts, fresh_events, _ = self._read(identity)
            fresh = fresh_tasks.get(task['task_id'])
            new = fresh_attempts.get(fresh.get('current_attempt')) if fresh else None
            started = bool(new and new['attempt_id'] != plan['attempt_id'] and new.get('native_ref') and
                           any(e.get('attempt_id') == new['attempt_id'] and e.get('kind') == 'execution_started'
                               and e.get('native_ref') == new['native_ref'] for e in fresh_events))
            return dict(status='started' if started else 'pending', task_id=task['task_id'],
                        source_task_id=task['task_id'], old_attempt_id=plan['attempt_id'],
                        attempt_id=new['attempt_id'] if started else None, linked=False, operation_id=opid)

    def _resolve_operation_sessions(self, tasks):
        out = {}
        services = getattr(self.profiles, 'services', None) or {}
        ports = getattr(self.profiles, 'ports', None) or {}
        service = services.get(self.scope)
        port = ports.get(self.scope)
        if service is None or port is None:
            return out
        for tid, task in tasks.items():
            ref = task.get('ui26_turn_ref') or {}
            oid = ref.get('operation_id')
            if not oid:
                continue
            try:
                desc = service.validate_operation(port, oid)
                if isinstance(desc, dict) and desc.get('effective_native_sid'):
                    out[tid] = desc['effective_native_sid']
            except Exception:
                continue
        return out

    def _read_persisted_proofs(self, tasks):
        acc_map, del_map = {}, {}
        if not tasks or (getattr(self, 'acceptance', None) is None and getattr(self, 'delivery', None) is None):
            return acc_map, del_map
        with closing(sqlite3.connect(self.journal_path)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if 'acceptance' in tables:
                for tid in tasks:
                    task_key = stable_id('native-accept-task', list(self.scope), self.repo_id, tid)
                    row = db.execute('SELECT record FROM acceptance WHERE task=? ORDER BY rowid DESC LIMIT 1', (task_key,)).fetchone()
                    if row:
                        rec = json.loads(row[0])
                        t_row = tasks[tid]
                        valid = bool(
                            rec.get('state') == 'ACCEPTED'
                            and rec.get('attempt_id') == t_row.get('current_attempt')
                            and rec.get('task_revision') == t_row.get('revision')
                        )
                        acc_map[tid] = {
                            'accepted': valid,
                            'state': rec.get('state'),
                            'result_id': rec.get('result_id'),
                            'result_proof': rec.get('result_proof'),
                            'combined_sha': rec.get('combined_sha'),
                            'file_manifest_sha': rec.get('file_manifest_sha'),
                            'request_key': rec.get('request_key'),
                        }
            if 'native_deliveries' in tables:
                for _, raw in db.execute('SELECT id, body FROM native_deliveries ORDER BY rowid').fetchall():
                    try:
                        saved = json.loads(raw)
                    except Exception:
                        continue
                    tid = saved.get('task_id')
                    if tid in tasks:
                        del_map[tid] = {
                            'delivered': saved.get('state') == 'SUCCEEDED',
                            'state': saved.get('state'),
                            'target_ref': saved.get('marker'),
                            'desired_version': saved.get('desired'),
                        }
        return acc_map, del_map

    def _collab_call(self, operation, payload, identity):
        from deploy.mimi_cli.mimi_collaboration_features import WorkshopCollaborationError
        hub = self.collaboration
        args = {k: v for k, v in payload.items() if k != 'repo_id'}
        try:
            if operation == 'collab.snapshot':
                return hub.inbox(identity, **args)
            if operation == 'collab.events':
                return hub.events(identity, **args)
            if operation == 'collab.discuss':
                return hub.discuss(identity, **args)
            if operation == 'collab.handoff':
                return hub.send_handoff(identity, **args)
            if operation == 'collab.reconcile':
                return hub.reconcile_handoff(identity, **args)
            if operation == 'collab.consume':
                did = args.pop('delivery_id')
                return hub.mark_consumed(identity, did, **args)
            if operation == 'collab.accept':
                did = args.pop('delivery_id')
                return hub.mark_accepted(identity, did, **args)
            if operation == 'collab.revise':
                return hub.revise_requirement(identity, **args)
            if operation == 'collab.revoke':
                return hub.revoke_grant(identity, **args)
            if operation == 'collab.flags':
                return hub.set_flags(identity, **args)
            if operation == 'collab.read':
                return hub.mark_read(identity, **args)
        except WorkshopCollaborationError as exc:
            raise WorkshopError(exc.status, exc.code, str(exc), exc.details) from exc
        raise WorkshopError(503, 'NATIVE_OPERATION_UNAVAILABLE', 'Operation is not bound')


class NativeOrganization:
    """Observed relations only; profile declarations do not imply call edges."""
    kind = 'registry'

    def __init__(self, workshop, registry_path, profile_seats):
        self.workshop, self.path, self.profile_seats = workshop, registry_path, profile_seats

    def call(self, operation, payload, identity):
        from engineering.parallel_control.ui26_org_actual import DomainError, iso
        from server.features.org_formal.registry import RegistryReader
        if operation != 'snapshot' or payload:
            raise DomainError(503, 'ORG_DECISIONS_UNAVAILABLE', 'Organization decisions are not bound')
        try:
            _, tasks, attempts, events, _ = self.workshop._read(identity)
        except WorkshopError as exc:
            raise DomainError(exc.status, exc.code, str(exc)) from exc
        registry = RegistryReader(self.path, source_kind='registry', source_id='native-profile-declarations').read()
        now = datetime.now(timezone.utc)
        runs = []
        for a in attempts.values():
            started = next((e for e in events if e.get('attempt_id') == a['attempt_id'] and e.get('kind') == 'execution_started'), None)
            seat = self.profile_seats.get(tasks[a['task_id']].get('execution_profile_ref'))
            if started and seat and a.get('phase') in ('RUNNING', 'STOPPING') and not a.get('quiet'):
                runs.append(dict(run_id=a['attempt_id'], seat_id=seat, spawned_by=None, kind='temporary',
                                 started=None, evidence_ref=started.get('evidence_ref')))
        history = dict(window_start=iso(now-timedelta(days=30)), window_end=iso(now), as_of=iso(now), timezone='UTC',
            source={'id':'native-task-events', 'kind':'registry', 'file_updated_at':None},
            coverage={'status':'unknown','complete':False,'ratio':None,'intervals':[],'synced_at':None},
            calls=[], counts=[], seat_totals=[], unassigned=[], excluded=[], diagnostics=[],
            current={'source':'native-task-events','as_of':iso(now),'file_updated_at':None,'window_start':None,
                     'window_end':iso(now),'coverage':'observed_running_records_only','runs':runs})
        return dict(contract_version='org_actual.v1', source={'id':'native-task-events','kind':'registry'},
                    registry_version=registry['version'], seats=registry['seats'], history=history, proposals=[], decisions=[])


def build(*, core_host, profile_host, native, scope, workspace, repo_id, state_dir, execution_profiles, acceptance=None, delivery=None, delivery_materials=None, delivery_github=None, unified_controller=None, shared_store=None, t0_bridge=None):
    """Return (application_options, cleanup); profiles are trusted declarations.

    Use after C1 host exists. For an existing app, install returned services into
    app.services and pass registry to the host's normal org_formal configuration.
    Optional `unified_controller` / `shared_store` / `t0_bridge` binds the single
    T0=C0=Mimi controller without creating a second parallel Store or owner.
    With the default ProductRuntime arguments, a private workshop-convergence.py
    next to workshop-config.json supplies bind(state_dir=..., repo_id=..., workspace=...).
    It returns (ContinuousConvergenceController, release). Binding happens on the
    first authorized Workshop request so a provisional build never opens a writer.
    """
    if not isinstance(execution_profiles, dict) or not execution_profiles:
        raise ValueError('configured_execution_profiles_required')
    root = Path(state_dir).expanduser()
    if not root.is_absolute() or not root.is_dir() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError('private_owned_state_dir_required')
    if t0_bridge is not None:
        bridge_ctrl = getattr(t0_bridge, 'controller', t0_bridge)
        if unified_controller is None:
            unified_controller = bridge_ctrl
        elif bridge_ctrl is not unified_controller:
            raise ValueError('unified_controller_bridge_mismatch')
    workshop = NativeWorkshop(core_host=core_host, profile_host=profile_host, native=native,
                              scope=scope, workspace=workspace, repo_id=repo_id,
                              journal_path=root/'native-workshop-collections.sqlite',
                              unified_controller=unified_controller,
                              shared_store=shared_store)
    profile_seats, seats = {}, []
    for name, declaration in sorted(execution_profiles.items()):
        if not isinstance(name, str) or not name or not isinstance(declaration, dict):
            raise ValueError('invalid_profile_declaration')
        sid = 'profile-' + hashlib.sha256(name.encode()).hexdigest()[:24]
        profile_seats[name] = sid
        seats.append(dict(id=sid, name=name, layer='core', parent=None, status='active',
                          entry='declared native execution profile', profile_ref=name,
                          declaration_source='mimi_orchestration.execution_profiles'))
    content = json.dumps({'metadata': {'source':'declared execution profiles'}, 'seats':seats}, ensure_ascii=False, sort_keys=True)
    path = root / ('native-profile-registry-' + hashlib.sha256(content.encode()).hexdigest() + '.json')
    if path.is_symlink():
        raise ValueError('registry_symlink_forbidden')
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if path.read_text() != content or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
            raise ValueError('registry_content_or_owner_mismatch')
    else:
        with os.fdopen(fd, 'w') as out:
            out.write(content)
    registry = dict(registry_path=path, source_kind='registry', source_id='native-profile-declarations',
                    registry_readers=[scope[0]])
    services = {'workshop_control':workshop, 'workshop_redo_repo_id':repo_id,
                'org_actual':NativeOrganization(workshop, path, profile_seats)}
    from deploy.mimi_cli.mimi_workshop_flags import NativeFlags
    workshop.flags = NativeFlags(workshop)
    services['workshop_flags_repo_id'] = repo_id
    from deploy.mimi_cli.mimi_workshop_delivery import NativeDelivery
    workshop.delivery = NativeDelivery(workshop, delivery, delivery_materials, delivery_github)
    services['workshop_deliver_repo_id'] = repo_id
    if acceptance is not None:
        from deploy.mimi_cli.mimi_workshop_acceptance import NativeAcceptance
        workshop.acceptance = NativeAcceptance(workshop, state_dir=root, **acceptance)
        services['workshop_accept_repo_id'] = repo_id
    binding = root / 'workshop-convergence.py'
    if workshop.unified_controller is None and os.path.lexists(binding):
        workshop._convergence_binding = binding
    return {'registry':registry, 'services':services}, workshop._close_convergence


NativeWorkshop.build = staticmethod(build)
