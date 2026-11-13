"""Deterministic managed task runtime on the host event loop.

Native operations are short async control calls, never worker/model execution.
Every uncertain operation is reconciled against the SAME attempt. Only native
quiet evidence releases reservations; notification delivery is independent.
"""
import asyncio
import copy
import sqlite3
import time
import uuid
from .contracts import ContractError, canonical, claims, response, stable_id


class Runtime:
    def __init__(self, store, adapter, *, writer_epoch, resolve_binding,
                 verifiers=None, notify=None, interval=1.0, action_timeout=5.0, batch_size=32):
        if interval <= 0 or action_timeout <= 0 or batch_size <= 0:
            raise ValueError('positive pump bounds required')
        self.store, self.adapter, self.writer_epoch = store, adapter, writer_epoch
        self.resolve_binding, self.verifiers, self.notify = resolve_binding, verifiers or {}, notify
        self.interval, self.action_timeout, self.batch_size = interval, action_timeout, batch_size
        self._loop = self._runner = None
        self._wake = asyncio.Event()
        self._pump_lock = asyncio.Lock()
        self._closed = False

    def wake(self):
        if self._loop:
            self._loop.call_soon_threadsafe(self._wake.set)
        else:
            self._wake.set()

    def _task(self, ctx, task_id):
        task = self.store.get('tasks', task_id)
        if not task or (task['scope_ref'], task['principal_ref']) != (ctx['scope_ref'], ctx['principal_ref']):
            raise ContractError('SCOPE_MISMATCH')
        return task

    def _command(self, ctx, request_id, payload, operation):
        try:
            for field in ('principal_ref', 'scope_ref', 'origin_event_id', 'writer_epoch'):
                if field not in ctx or ctx[field] is None:
                    raise ContractError('HOST_CONTEXT_REQUIRED')
            if ctx['writer_epoch'] != self.writer_epoch:
                raise ContractError('STALE_WRITER')
            key = stable_id(ctx['scope_ref'], ctx['principal_ref'], request_id)
            body = canonical(dict(payload=payload, origin_event_id=ctx['origin_event_id']))
            with self.store.atomic(self.writer_epoch):
                old = self.store.get('decisions', key)
                if old:
                    if old['body'] != body:
                        raise ContractError('IDEMPOTENCY_CONFLICT')
                    result = dict(old['response'], outcome='REPLAYED')
                else:
                    refs, revision = operation()
                    result = response(request_id, 'ACCEPTED', refs, revision)
                    self.store.put('decisions', key, dict(body=body, response=result), immutable=True)
            self.wake()
            return result
        except sqlite3.Error:
            return response(request_id, 'REJECTED', waiting_reason='PERSISTENCE_FAILED')
        except (ContractError, KeyError, TypeError, ValueError) as exc:
            reason = str(exc)
            return response(request_id, 'CONFLICT' if 'CONFLICT' in reason else 'REJECTED', waiting_reason=reason)

    def _action(self, kind, key, **payload):
        action_id = stable_id(kind, key)
        if not self.store.get('actions', action_id):
            self.store.put('actions', action_id, dict(action_id=action_id, kind=kind, state='PENDING',
                           due=0, payload=payload, created=time.time()))
        return action_id

    def submit_plan(self, ctx, request_id, decision_revision, nodes, edges):
        def apply():
            keys = [n['node_key'] for n in nodes]
            if not keys or len(keys) != len(set(keys)):
                raise ContractError('DEPENDENCY_INVALID')
            mapping = {key: uuid.uuid4().hex for key in keys}
            tasks = {}
            for node in nodes:
                for field in ('goal', 'context_refs', 'result_rule', 'execution_profile_ref', 'environment_ref', 'resource_claims'):
                    if field not in node:
                        raise ContractError('MISSING_' + field)
                if type(node.get('priority', 0)) is not int:
                    raise ContractError('PRIORITY_INVALID')
                rule = node['result_rule']
                if not isinstance(rule, dict) or rule.get('kind') not in ('artifact_contract', 'native_check', 'core_readback', 'c0_judgement') or not rule.get('name'):
                    raise ContractError('RESULT_RULE_INVALID')
                task_id = mapping[node['node_key']]
                tasks[task_id] = dict(copy.deepcopy(node), task_id=task_id,
                    principal_ref=ctx['principal_ref'], scope_ref=ctx['scope_ref'], ui26_turn_ref=copy.deepcopy(ctx.get('ui26_turn_ref')), revision=1,
                    generation=0, current_attempt=None, disposition='OPEN', stop_requested=False,
                    dependencies=[], resource_claims=claims(node['resource_claims']), waiting_reason=None,
                    created=time.time(), resume_requested=False, result_id=None)
            for edge in edges:
                upstream = mapping.get(edge['upstream'], edge['upstream'])
                downstream = mapping.get(edge['downstream'], edge['downstream'])
                if downstream not in tasks:
                    raise ContractError('DEPENDENCY_INVALID')
                source = tasks.get(upstream) or self._task(ctx, upstream)
                revision = edge.get('required_revision', 1)
                gate = edge.get('result_gate', 'result_verified')
                if revision != source['revision'] or gate not in ('result_verified', 'result_available'):
                    raise ContractError('DEPENDENCY_INVALID')
                tasks[downstream]['dependencies'].append(dict(task_id=upstream, required_revision=revision, result_gate=gate))
            visiting, visited = set(), set()
            def visit(key):
                if key in visiting:
                    raise ContractError('DEPENDENCY_INVALID')
                if key in visited or key not in tasks:
                    return
                visiting.add(key)
                for edge in tasks[key]['dependencies']:
                    visit(edge['task_id'])
                visiting.remove(key)
                visited.add(key)
            for key, task in tasks.items():
                visit(key)
                self.store.put('tasks', key, task)
            self._action('advance', request_id)
            return mapping, 1
        return self._command(ctx, request_id, dict(command='submit_plan', decision_revision=decision_revision, nodes=nodes, edges=edges), apply)

    def _input(self, task, message_id, kind, content):
        key = stable_id(task['task_id'], message_id)
        old = self.store.get('inputs', key)
        if old:
            if old['kind'] != kind or old['content'] != content:
                raise ContractError('IDEMPOTENCY_CONFLICT')
            return
        seq = 1 + sum(i['task_id'] == task['task_id'] for i in self.store.all('inputs'))
        item = dict(message_id=message_id, task_id=task['task_id'], kind=kind, content=content,
                    revision=task['revision'], seq=seq)
        item['amendment' if kind == 'amendment' else 'content_ref'] = content
        self.store.put('inputs', key, item, immutable=True)

    def amend_task(self, ctx, request_id, task_id, expected_revision, message_id, amendment):
        def apply():
            task = self._task(ctx, task_id)
            self._public_message_id(message_id)
            if task['revision'] != expected_revision:
                raise ContractError('REVISION_CONFLICT')
            # Authorization/environment/resource expansion is a new host decision,
            # never inferred from free text. Existing claims remain held until quiet.
            allowed = {'goal', 'context_refs', 'result_rule', 'source_ref', 'content_ref', 'text'}
            if not isinstance(amendment, dict) or set(amendment) - allowed:
                raise ContractError('AMENDMENT_INVALID')
            rule = amendment.get('result_rule', task['result_rule'])
            if not isinstance(rule, dict) or rule.get('kind') not in ('artifact_contract', 'native_check', 'core_readback', 'c0_judgement') or not rule.get('name'):
                raise ContractError('RESULT_RULE_INVALID')
            task['revision'] += 1
            for key in ('goal', 'context_refs', 'result_rule'):
                if key in amendment:
                    task[key] = amendment[key]
            task.update(disposition='CANCELLED' if task['stop_requested'] else 'OPEN', result_id=None)
            self._input(task, message_id, 'amendment', amendment)
            self.store.put('tasks', task_id, task)
            self._invalidate_dependents(task_id)
            self._action('advance', request_id)
            return {'task_id': task_id, 'message_id': message_id}, task['revision']
        return self._command(ctx, request_id, dict(command='amend_task', task_id=task_id, expected_revision=expected_revision, message_id=message_id, amendment=amendment), apply)

    def _invalidate_dependents(self, upstream):
        for task in self.store.all('tasks'):
            if any(e['task_id'] == upstream for e in task['dependencies']):
                task.update(result_id=None, disposition='CANCELLED' if task['stop_requested'] else 'OPEN', waiting_reason='WAIT_DEPENDENCY')
                self.store.put('tasks', task['task_id'], task)
                if task['current_attempt']:
                    self._action('stop', (task['current_attempt'], 'dependency-invalid'), attempt_id=task['current_attempt'])
                self._invalidate_dependents(task['task_id'])

    def append_context(self, ctx, request_id, task_id, message_id, content_ref):
        def apply():
            task = self._task(ctx, task_id)
            self._public_message_id(message_id)
            self._input(task, message_id, 'context', content_ref)
            self._action('advance', request_id)
            return {'task_id': task_id, 'message_id': message_id}, task['revision']
        return self._command(ctx, request_id, dict(command='append_context', task_id=task_id, message_id=message_id, content_ref=content_ref), apply)

    @staticmethod
    def _public_message_id(message_id):
        if not isinstance(message_id, str) or not message_id:
            raise ContractError('MESSAGE_ID_INVALID')
        if message_id.startswith('dependency:'):
            raise ContractError('MESSAGE_ID_RESERVED')

    def stop_task(self, ctx, request_id, task_id, expected_generation, reason):
        def apply():
            task = self._task(ctx, task_id)
            if task['generation'] != expected_generation:
                raise ContractError('GENERATION_CONFLICT')
            task.update(stop_requested=True, disposition='CANCELLED', stop_reason=reason, resume_requested=False)
            self.store.put('tasks', task_id, task)
            self._invalidate_dependents(task_id)
            if task['current_attempt']:
                self._action('stop', (task['current_attempt'], request_id), attempt_id=task['current_attempt'])
            return {'task_id': task_id}, task['revision']
        return self._command(ctx, request_id, dict(command='stop_task', task_id=task_id, expected_generation=expected_generation, reason=reason), apply)

    def resume_task(self, ctx, request_id, task_id, expected_revision):
        def apply():
            task = self._task(ctx, task_id)
            if task['revision'] != expected_revision:
                raise ContractError('REVISION_CONFLICT')
            task.update(resume_requested=True)
            # Stop intent survives until reconciliation proves old execution quiet.
            if not task['current_attempt']:
                task.update(stop_requested=False, disposition='OPEN')
            else:
                self._action('observe', (task['current_attempt'], request_id), attempt_id=task['current_attempt'])
            self.store.put('tasks', task_id, task)
            self._action('advance', request_id)
            return {'task_id': task_id}, task['revision']
        return self._command(ctx, request_id, dict(command='resume_task', task_id=task_id, expected_revision=expected_revision), apply)

    def set_hold(self, ctx, request_id, task_id, expected_revision, expected_hold_revision, held, reason):
        def apply():
            task = self._task(ctx, task_id)
            if task['revision'] != expected_revision:
                raise ContractError('REVISION_CONFLICT')
            if task.get('hold_revision', 0) != expected_hold_revision:
                raise ContractError('HOLD_REVISION_CONFLICT')
            if type(held) is not bool or not isinstance(reason, str) or len(reason) > 1000:
                raise ContractError('HOLD_INVALID')
            task['admission_held'] = held
            task['hold_revision'] = expected_hold_revision + 1
            task['hold_reason'] = reason if held else None
            if not held and task.get('waiting_reason') == 'WAIT_HOLD':
                task['waiting_reason'] = None
            self.store.put('tasks', task_id, task)
            self._action('advance', request_id)
            return {'task_id':task_id, 'admission_held':held}, task['revision']
        return self._command(ctx, request_id, dict(command='set_hold', task_id=task_id,
            expected_revision=expected_revision, expected_hold_revision=expected_hold_revision, held=held, reason=reason), apply)

    def recheck_current_result(self, ctx, request_id, task_id, expected_revision, result_id):
        """Private host hook: rerun only the result's declared registered verifier."""
        def apply():
            task = self._task(ctx, task_id)
            result = self.store.get('results', result_id)
            if (task['revision'] != expected_revision or task.get('result_id') != result_id
                    or not result or result.get('task_id') != task_id
                    or result.get('attempt_id') != task.get('current_attempt')
                    or result.get('valid') is not True or result.get('basis') != self._basis(task)):
                raise ContractError('RESULT_STALE')
            name = task.get('result_rule', {}).get('name')
            if name not in self.verifiers:
                raise ContractError('VERIFIER_UNAVAILABLE')
            attempt = self.store.get('attempts', result['attempt_id'])
            matching = [e for e in self.store.all('events') if e.get('kind') == 'execution_finished'
                and e.get('attempt_id') == result['attempt_id'] and e.get('native_ref') == attempt.get('native_ref')
                and e.get('receipt_id') == result.get('receipt_id') and e.get('result_ref') == result.get('result_ref')
                and e.get('basis') == result.get('basis')
                and (e.get('result_id') or stable_id(result['attempt_id'], result['receipt_id'])) == result_id]
            if len(matching) != 1 or not attempt.get('native_ref') or not attempt.get('quiet') or task.get('stop_requested') or task.get('resume_requested'):
                raise ContractError('RESULT_EVIDENCE_INVALID')
            verified = result.get('verified') is True or self.verifiers[name](copy.deepcopy(task), copy.deepcopy(matching[0])) is True
            if verified:
                result['verified'] = True
                task.update(disposition='SATISFIED', waiting_reason=None, repair_needed=None)
                self.store.put('results', result_id, result)
                self.store.put('tasks', task_id, task)
                self._action('advance', ('result', result_id))
                self._action('notify', result_id, task_id=task_id, result_id=result_id)
            return {'task_id':task_id, 'result_id':result_id, 'verified':verified}, task['revision']
        return self._command(ctx, request_id, dict(command='recheck_current_result', task_id=task_id,
            expected_revision=expected_revision, result_id=result_id), apply)

    def status(self, ctx, task_ids):
        with self.store.lock:
            result = []
            for key in task_ids:
                task = self._task(ctx, key)
                for table in ('attempts', 'inputs', 'deliveries', 'results'):
                    task[table] = [v for v in self.store.all(table) if v.get('task_id') == key]
                task['resources'] = [a['claims'] for a in task['attempts'] if not a['quiet']]
                task['notifications'] = [v for v in self.store.all('actions') if v['kind'] == 'notify' and v['payload'].get('task_id') == key]
                result.append(task)
            return result

    def _basis(self, task):
        deps = {}
        for edge in task['dependencies']:
            source = self.store.get('tasks', edge['task_id'])
            result = self.store.get('results', source['result_id']) if source and source['result_id'] else None
            if (not result or source['stop_requested'] or source['revision'] != edge['required_revision']
                    or (source['principal_ref'], source['scope_ref']) != (task['principal_ref'], task['scope_ref'])
                    or result.get('task_id') != source['task_id']
                    or result.get('attempt_id') != source['current_attempt']
                    or not result['valid'] or (edge['result_gate'] == 'result_verified' and not result['verified'])):
                return None
            source_attempt = self.store.get('attempts', result['attempt_id'])
            if not source_attempt or source_attempt.get('task_id') != source['task_id'] or not source_attempt.get('native_ref'):
                return None
            message_id = self._dependency_message_id(source['task_id'], result['result_id'])
            old = self.store.get('inputs', stable_id(task['task_id'], message_id))
            if old and not self._dependency_input_matches(old, source, result):
                return None  # A pre-upgrade user row cannot impersonate internal evidence.
            deps[source['task_id']] = result['result_id']
        required = [i['message_id'] for i in self.store.all('inputs') if i['task_id'] == task['task_id'] and i['kind'] == 'amendment']
        # A satisfied dependency is a scheduling fact, not proof that the child
        # saw its result. Its source-bound input uses the same native inbox and
        # final-request/response evidence as an explicit user amendment.
        required.extend(self._dependency_message_id(source, result) for source, result in sorted(deps.items()))
        return dict(task_revision=task['revision'], dependency_results=deps, required_input_ids=required)

    @staticmethod
    def _dependency_message_id(task_id, result_id):
        return 'dependency:' + stable_id(task_id, result_id)

    @staticmethod
    def _dependency_input_matches(item, source, result):
        content = item.get('content_ref')
        return (item.get('kind') == 'dependency_result' and isinstance(content, dict)
                and item.get('content') == content
                and all(content.get(key) == value for key, value in dict(
                    kind='mimi_dependency_result/1', task_id=source['task_id'],
                    task_revision=source['revision'], result_id=result['result_id'],
                    attempt_id=result['attempt_id'], receipt_id=result['receipt_id'],
                    result_ref=result['result_ref']).items()))

    def _ensure_dependency_inputs(self, task, basis):
        """Persist source evidence through the existing immutable logical inbox.

        Only the current, same-scope result selected by _basis can be routed.
        Native summaries are evidence, never fresh task instructions. A result
        with only an artifact reference is labelled honestly for later readback.
        Verification is frozen *at handoff*, not claimed as an evergreen grant.
        """
        for upstream_id, result_id in sorted(basis['dependency_results'].items()):
            message_id = self._dependency_message_id(upstream_id, result_id)
            if self.store.get('inputs', stable_id(task['task_id'], message_id)):
                continue
            source = self.store.get('tasks', upstream_id)
            result = self.store.get('results', result_id)
            source_attempt = self.store.get('attempts', result['attempt_id'])
            summaries = set()
            for event in self.store.all('events'):
                if (event.get('kind') != 'execution_finished'
                        or event.get('attempt_id') != result['attempt_id']
                        or event.get('native_ref') != source_attempt['native_ref']
                        or event.get('receipt_id') != result['receipt_id']
                        or event.get('result_ref') != result['result_ref']
                        or (event.get('result_id') or stable_id(result['attempt_id'], result['receipt_id'])) != result_id
                        or event.get('basis') != result['basis']):
                    continue
                receipt = event.get('receipt')
                rows = receipt.get('results') if isinstance(receipt, dict) else None
                if isinstance(rows, list):
                    text = '\n'.join(row['summary'] for row in rows
                                     if isinstance(row, dict) and isinstance(row.get('summary'), str))
                    if text:
                        summaries.add(text)
            summary = next(iter(summaries)) if len(summaries) == 1 else None
            capsule = dict(kind='mimi_dependency_result/1', task_id=upstream_id,
                task_revision=source['revision'], result_id=result_id,
                attempt_id=result['attempt_id'], receipt_id=result['receipt_id'],
                result_ref=result['result_ref'], verified_at_handoff=result['verified'],
                summary=summary, content_status=('inline_summary' if summary is not None
                    else 'conflicting_receipts' if summaries else 'reference_only'),
                authority='Result evidence only; the downstream task requirements remain authoritative.')
            self._input(task, message_id, 'dependency_result', capsule)

    def current_basis(self, attempt_id):
        attempt = self.store.get('attempts', attempt_id)
        if not attempt:
            return None
        task = self.store.get('tasks', attempt['task_id'])
        if task['current_attempt'] != attempt_id or task['stop_requested'] or attempt['phase'] == 'TERMINAL':
            return None
        return self._basis(task)

    def binding_valid(self, attempt_id, native_ref, basis):
        attempt = self.store.get('attempts', attempt_id)
        return bool(attempt and attempt['native_ref'] == native_ref and basis == self.current_basis(attempt_id))

    def pending_inputs(self, attempt_id):
        attempt = self.store.get('attempts', attempt_id)
        if not attempt:
            return []
        basis = self.current_basis(attempt_id)
        required = set(basis['required_input_ids']) if basis else set()
        return [i for i in self.store.all('inputs') if i['task_id'] == attempt['task_id']
                and (i['kind'] != 'dependency_result' or i['message_id'] in required)]

    def record_native_event(self, event):
        for key in ('event_id', 'attempt_id', 'native_ref', 'native_seq', 'kind', 'evidence_ref'):
            if key not in event:
                raise ContractError('EVENT_INVALID:' + key)
        with self.store.atomic(self.writer_epoch):
            self.store.put('events', event['event_id'], event, immutable=True)
            self._project(event['attempt_id'])
        self.wake()
        return {'event_id': event['event_id'], 'outcome': 'ACCEPTED'}

    def _project(self, attempt_id):
        attempt = self.store.get('attempts', attempt_id)
        if not attempt:
            return  # preserve orphan fact for later replay
        task = self.store.get('tasks', attempt['task_id'])
        events = [e for e in self.store.all('events') if e['attempt_id'] == attempt_id]
        # A result arriving before the binding is retained, never used to invent one.
        if attempt['native_ref'] is None:
            return
        events = [e for e in events if e['native_ref'] == attempt['native_ref']]
        if any(e['kind'] == 'execution_started' for e in events) and attempt['phase'] not in ('TERMINAL', 'RECONCILING'):
            attempt['phase'] = 'STOPPING' if task['stop_requested'] else 'RUNNING'
        if any(e['kind'] == 'execution_quiet' for e in events):
            attempt['quiet'] = True
            attempt['phase'] = 'TERMINAL'
            self._action('advance', ('quiet', attempt_id))
        steps = {e.get('request_trace_id') for e in events if e['kind'] == 'step_observed'}
        requests = {e['request_trace_id']: e for e in events if e['kind'] == 'request_included'}
        # C may persist its native inbox before the next scheduler pump. Rebuild
        # the projection only from the known logical Input and deterministic key.
        for queued in events:
            if queued['kind'] != 'input_queued':
                continue
            message_id = queued.get('message_id')
            item = self.store.get('inputs', stable_id(task['task_id'], message_id))
            delivery_id = stable_id(message_id, attempt_id, attempt['native_ref'])
            if item is None or queued.get('input') != item or queued.get('delivery_id') != delivery_id:
                continue
            if not self.store.get('deliveries', delivery_id):
                self.store.put('deliveries', delivery_id, dict(delivery_id=delivery_id,
                    message_id=message_id, task_id=task['task_id'], attempt_id=attempt_id,
                    native_ref=attempt['native_ref'], phase='PENDING', rank=0))
        for delivery in self.store.all('deliveries'):
            if delivery['attempt_id'] != attempt_id:
                continue
            facts = [e for e in events if e.get('delivery_id') == delivery['delivery_id']]
            stages = {'input_queued': 1, 'input_history_stored': 2}
            rank = max([stages.get(e['kind'], 0) for e in facts] + [delivery.get('rank', 0)])
            for trace, req in requests.items():
                if delivery['delivery_id'] in req.get('delivery_ids', []):
                    rank = max(rank, 4 if trace in steps else 3)
            delivery['rank'] = rank
            delivery['phase'] = ['PENDING', 'QUEUED', 'HISTORY_STORED', 'REQUEST_INCLUDED', 'STEP_OBSERVED'][rank]
            if rank < 3 and any(e['kind'] == 'input_missed' for e in facts):
                delivery['phase'] = 'MISSED'
            self.store.put('deliveries', delivery['delivery_id'], delivery)
        for event in events:
            if event['kind'] == 'execution_error' and attempt['phase'] != 'TERMINAL' and task['current_attempt'] == attempt_id:
                task['waiting_reason'] = 'WAIT_PROVIDER' if event.get('retry_state') == 'retrying' else 'RECONCILING'
            if event['kind'] != 'execution_finished':
                continue
            attempt['phase'] = 'TERMINAL'
            receipt = event.get('receipt_id')
            if not receipt or not event.get('result_ref'):
                continue
            result_id = event.get('result_id') or stable_id(attempt_id, receipt)
            basis = self._basis(task)
            supplied = event.get('basis')
            # Initial basis is host persisted. Amended basis needs final-request + step evidence.
            basis_known = (supplied == attempt['basis'] and not supplied.get('required_input_ids')) or any(r.get('basis') == supplied and trace in steps and
                set(supplied.get('required_input_ids', [])) <= {d['message_id'] for d in self.store.all('deliveries') if d['delivery_id'] in r.get('delivery_ids', []) and d['attempt_id'] == attempt_id}
                for trace, r in requests.items()) if supplied else False
            valid = bool(task['current_attempt'] == attempt_id and not task['stop_requested'] and not task['resume_requested'] and basis is not None and supplied == basis and basis_known)
            old = self.store.get('results', result_id)
            if old and any(old[k] != v for k, v in {'receipt_id': receipt, 'attempt_id': attempt_id, 'result_ref': event['result_ref'], 'basis': supplied}.items()):
                task['waiting_reason'] = 'RECEIPT_CONFLICT'
                continue
            verified = bool(old and old['verified'] and valid)
            verifier = self.verifiers.get(task['result_rule'].get('name'))
            verification_error = None
            if valid and not verified and verifier:
                try:
                    verified = verifier(copy.deepcopy(task), copy.deepcopy(event)) is True
                except Exception as exc:
                    verification_error = type(exc).__name__
            result = dict(result_id=result_id, task_id=task['task_id'], attempt_id=attempt_id,
                receipt_id=receipt, result_ref=event['result_ref'], basis=supplied, valid=valid, verified=verified,
                verification_error=verification_error)
            self.store.put('results', result_id, result)
            if task['current_attempt'] == attempt_id and not task['stop_requested']:
                required = set(basis['required_input_ids']) if basis else set()
                # Only actual final-request + response evidence can prove missing
                # consumption; unknown basis is never permission to repeat work.
                known_missing = required - set(supplied.get('required_input_ids', [])) if basis_known else set()
                attempt['unconsumed_input_ids'] = sorted(known_missing)
                if not valid:
                    task['waiting_reason'] = 'WAIT_DEPENDENCY' if basis is None else 'WAIT_INPUT'
                    task['repair_needed'] = dict(kind='required_input_unconsumed' if known_missing else 'result_basis_unresolved',
                        attempt_id=attempt_id, message_ids=sorted(known_missing), result_id=result_id)
                    self._action('notify', ('repair', result_id), task_id=task['task_id'], result_id=result_id)
            if valid:
                task['result_id'] = result_id
                task['waiting_reason'] = None if verified else 'WAIT_INPUT'
                task['repair_needed'] = None if verified else dict(kind='result_verification_failed' if verifier else 'result_verifier_unavailable',
                    result_id=result_id, attempt_id=attempt_id)
                if verified:
                    task['disposition'] = 'SATISFIED'
                self._action('advance', ('result', result_id))
                self._action('notify', result_id, task_id=task['task_id'], result_id=result_id)
        if task['current_attempt'] == attempt_id and not task['stop_requested'] and task['disposition'] == 'OPEN':
            basis = self._basis(task)
            required = set(basis['required_input_ids']) if basis else set()
            consumed = {d['message_id'] for d in self.store.all('deliveries')
                        if d['attempt_id'] == attempt_id and d.get('rank', 0) >= 4}
            missed = {e.get('message_id') for e in events if e['kind'] == 'input_missed'
                      and e.get('delivery_id') == stable_id(e.get('message_id'), attempt_id, attempt['native_ref'])}
            missing = set(attempt.get('unconsumed_input_ids', [])) | ((missed & required) - consumed)
            if missing:
                attempt['unconsumed_input_ids'] = sorted(missing)
                task['waiting_reason'] = 'WAIT_INPUT'
                task['repair_needed'] = dict(kind='required_input_unconsumed', attempt_id=attempt_id,
                    message_ids=sorted(missing), needs_quiet=not attempt['quiet'])
            elif attempt['quiet'] and not task.get('waiting_reason'):
                task['waiting_reason'] = 'WAIT_INPUT'
                task['repair_needed'] = dict(kind='terminal_result_unresolved', attempt_id=attempt_id)
        self.store.put('attempts', attempt_id, attempt)
        self.store.put('tasks', task['task_id'], task)

    def _deliveries(self, task, attempt):
        if not attempt['native_ref'] or task['stop_requested'] or attempt['phase'] == 'TERMINAL':
            return
        basis = self._basis(task)
        if basis is None:
            return
        self._ensure_dependency_inputs(task, basis)
        for item in self.pending_inputs(attempt['attempt_id']):
            key = stable_id(item['message_id'], attempt['attempt_id'], attempt['native_ref'])
            if not self.store.get('deliveries', key):
                self.store.put('deliveries', key, dict(delivery_id=key, message_id=item['message_id'],
                    task_id=task['task_id'], attempt_id=attempt['attempt_id'], native_ref=attempt['native_ref'], phase='PENDING', rank=0))
            self._action('deliver', (key, basis), attempt_id=attempt['attempt_id'], delivery_id=key, input=item, basis=basis)

    def _process_preflight(self, binding):
        # Router selects the process port by the same pinned backend kind.
        port = getattr(self.adapter, 'process', self.adapter)
        preflight = getattr(port, 'preflight', None)
        if preflight is None:
            return dict(status='WAIT_CAPABILITY', error='executor_preflight_unavailable')
        return preflight(binding)

    def _advance(self):
        # First project retained out-of-order facts and create durable deliveries.
        for attempt in self.store.all('attempts'):
            if not attempt['quiet'] and attempt.get('reconciled_epoch', attempt['launch_epoch']) != self.writer_epoch:
                attempt['reconciled_epoch'] = self.writer_epoch
                self.store.put('attempts', attempt['attempt_id'], attempt)
                for action in self.store.all('actions'):
                    if action['kind'] == 'start' and action['payload'].get('attempt_id') == attempt['attempt_id']:
                        action['state'] = 'DONE'
                        self.store.put('actions', action['action_id'], action)
                key = self._action('observe', attempt['attempt_id'], attempt_id=attempt['attempt_id'])
                action = self.store.get('actions', key)
                action.update(state='PENDING', due=0)
                self.store.put('actions', key, action)
            self._project(attempt['attempt_id'])
        held = {}
        for attempt in self.store.all('attempts'):
            if not attempt['quiet']:
                for resource, units in attempt['claims'].items():
                    held[resource] = held.get(resource, 0) + units
        now = time.time()
        eligible = []
        for task in self.store.all('tasks'):
            if type(task.get('priority', 0)) is not int:
                task['waiting_reason'] = 'WAIT_CAPABILITY'
                task['repair_needed'] = dict(kind='invalid_priority')
                self.store.put('tasks', task['task_id'], task)
                continue
            eligible.append(task)
        tasks = sorted(eligible, key=lambda t: (-(t.get('priority', 0) + int((now-t['created'])/60)), t['created'], t['task_id']))
        protected = set()
        admitted = 0
        for task in tasks:
            attempt = self.store.get('attempts', task['current_attempt']) if task['current_attempt'] else None
            if attempt:
                self._deliveries(task, attempt)
                if task['resume_requested'] and attempt['quiet'] and attempt.get('observed'):
                    task.update(stop_requested=False, disposition='OPEN', result_id=None)
                elif task['stop_requested'] or task['disposition'] == 'SATISFIED':
                    continue
                if not attempt['quiet']:
                    continue
                # One explicit handoff per logical requirement, after quiet only.
                # Repeated transport/input failures wait for repair, not an endless
                # whole-task retry loop. Ordinary result verification failure never
                # grants a new attempt.
                result = self.store.get('results', task['result_id']) if task.get('result_id') else None
                if result and result['valid'] and not result['verified'] and not task['resume_requested']:
                    continue
                task.pop('pending_input_handoff', None)
                missing = set(attempt.get('unconsumed_input_ids', []))
                handed = set(task.get('input_handoff_ids', []))
                handoff = bool(missing - handed)
                if not task['resume_requested'] and attempt['basis'] == self._basis(task) and not handoff:
                    continue
                if handoff:
                    task['pending_input_handoff'] = dict(from_attempt=attempt['attempt_id'], message_ids=sorted(missing))
            if task['stop_requested'] or task['disposition'] != 'OPEN':
                continue
            if task.get('admission_held'):
                task['waiting_reason'] = 'WAIT_HOLD'
                self.store.put('tasks', task['task_id'], task)
                continue
            basis = self._basis(task)
            if basis is None:
                task['waiting_reason'] = 'WAIT_DEPENDENCY'
                self.store.put('tasks', task['task_id'], task)
                continue
            self._ensure_dependency_inputs(task, basis)
            try:
                binding = self.resolve_binding(copy.deepcopy(task))
                canonical(binding)  # host binding is public JSON, never credentials/objects
            except Exception:
                binding = None
            if binding and binding.get('backend_kind') == 'process' and basis['required_input_ids']:
                # Current process profiles cannot acknowledge required inputs.
                # Refuse before reserving resources: a preflight failure after
                # admission would keep unrelated process work waiting forever.
                task['waiting_reason'] = 'WAIT_CAPABILITY'
                task['repair_needed'] = dict(kind='executor_required_input_unsupported',
                    message_ids=list(basis['required_input_ids']))
                self.store.put('tasks', task['task_id'], task)
                continue
            if binding:
                binding = dict(binding, task_id=task['task_id'], scope_ref=task['scope_ref'],
                    principal_ref=task['principal_ref'], goal=task['goal'], context_refs=task['context_refs'],
                    execution_profile_ref=task['execution_profile_ref'], environment_ref=task['environment_ref'],
                    retry_policy_ref=task.get('retry_policy_ref'),
                    recovery_context={'previous_attempt': ({k: attempt[k] for k in ('attempt_id', 'generation', 'native_ref', 'phase', 'quiet', 'basis')} if attempt else None),
                        'inputs': [i for i in self.store.all('inputs') if i['task_id'] == task['task_id']],
                        'results': [r for r in self.store.all('results') if r['task_id'] == task['task_id']]})
            if binding and binding.get('backend_kind') == 'process':
                failure = self._process_preflight(binding)
                if failure is not None:
                    task['waiting_reason'] = failure['status']
                    task['repair_needed'] = dict(kind='executor_preflight_failed', error=failure.get('error'))
                    self.store.put('tasks', task['task_id'], task)
                    continue
            capacities = binding.get('resource_capacities', {}) if binding else {}
            needed = task['resource_claims']
            if binding and binding.get('status') in ('WAIT_CAPABILITY', 'WAIT_ENVIRONMENT', 'WAIT_RESOURCE', 'WAIT_PROVIDER'):
                task['waiting_reason'] = binding['status']
            elif not binding or not needed or any(type(capacities.get(k)) is not int or capacities[k] < v for k, v in needed.items()):
                task['waiting_reason'] = 'WAIT_CAPABILITY'
            elif set(needed) & protected or any(held.get(k, 0) + v > capacities[k] for k, v in needed.items()):
                task['waiting_reason'] = 'WAIT_RESOURCE'
                # Prevent younger single-resource jobs starving a multi-resource waiter.
                protected.update(needed)
            elif admitted < self.batch_size:
                attempt_id = uuid.uuid4().hex
                handoff = task.pop('pending_input_handoff', None)
                if handoff:
                    task['input_handoff_ids'] = sorted(set(task.get('input_handoff_ids', [])) | set(handoff['message_ids']))
                    binding['recovery_context']['input_handoff'] = handoff
                task.update(generation=task['generation']+1, current_attempt=attempt_id, waiting_reason=None,
                            repair_needed=None, resume_requested=False)
                attempt = dict(attempt_id=attempt_id, task_id=task['task_id'], generation=task['generation'],
                    launch_epoch=self.writer_epoch, basis=basis, execution_binding=binding, native_ref=None,
                    phase='RESERVED', quiet=False, claims=needed, observed=False)
                self.store.put('attempts', attempt_id, attempt)
                self._action('start', attempt_id, attempt_id=attempt_id)
                for resource, units in needed.items():
                    held[resource] = held.get(resource, 0) + units
                admitted += 1
            self.store.put('tasks', task['task_id'], task)

    async def _validate_ui26(self, task):
        ref = task.get('ui26_turn_ref')
        if ref is not None:
            from ui26_native_turn import validate_ref
            policy = getattr(self.resolve_binding, '__self__', None)
            await asyncio.to_thread(validate_ref, getattr(policy, 'runner', None), ref)

    async def _execute(self, action):
        # pump schedules an explicit Task after the INFLIGHT transaction.
        # Fence again in this actual dispatch turn, before any adapter invocation.
        with self.store.lock:
            self.store.check_writer(self.writer_epoch)
        payload, kind = action['payload'], action['kind']
        if kind == 'advance':
            return {'status': 'DONE'}
        if kind == 'notify':
            if self.notify is None:
                return {'status': 'WAIT_NOTIFICATION'}
            task = self.store.get('tasks', payload['task_id'])
            await self._validate_ui26(task)
            with self.store.lock:
                self.store.check_writer(self.writer_epoch)
            await self.notify(dict(payload, action_id=action['action_id']))
            return {'status': 'DONE'}
        attempt = self.store.get('attempts', payload['attempt_id'])
        task = self.store.get('tasks', attempt['task_id'])
        if kind in ('start', 'deliver'):
            await self._validate_ui26(task)
            with self.store.lock:
                self.store.check_writer(self.writer_epoch)
        if kind == 'start':
            if attempt['quiet']:
                return {'status': 'SUPERSEDED'}
            # The task may have been held while C1 was being checked.
            task = self.store.get('tasks', attempt['task_id'])
            if task.get('admission_held'):
                return {'status':'WAIT_HOLD'}
            if type(task.get('priority', 0)) is not int:
                return {'status': 'WAIT_CAPABILITY', 'error': 'PRIORITY_INVALID'}
            if task['stop_requested'] or self._basis(task) != attempt['basis']:
                return {'status': 'RECONCILING'}
            return await self.adapter.ensure_started(attempt['attempt_id'], attempt['basis'], attempt['execution_binding'])
        if kind == 'observe':
            observed = await self.adapter.observe(attempt['attempt_id'])
            snapshot = await self.adapter.recovery_snapshot(attempt['attempt_id'])
            return dict(observed, events=observed.get('events', []) + snapshot.get('events', []))
        if kind == 'stop':
            if attempt['quiet']:
                return {'status': 'ALREADY_TERMINAL'}
            return await self.adapter.request_stop(attempt['attempt_id'], attempt['native_ref'], action['action_id'])
        if kind == 'deliver':
            if not self.binding_valid(attempt['attempt_id'], attempt['native_ref'], payload['basis']):
                return {'status': 'SUPERSEDED'}
            return await self.adapter.deliver(payload['delivery_id'], attempt['native_ref'], dict(payload['input'], delivery_id=payload['delivery_id']), payload['basis'])
        raise ContractError('ACTION_INVALID')

    def _complete(self, action, answer):
        action = self.store.get('actions', action['action_id'])
        status = answer.get('status', 'UNKNOWN')
        action.update(state='DONE', last_status=status)
        attempt_id = action['payload'].get('attempt_id')
        if attempt_id:
            attempt = self.store.get('attempts', attempt_id)
            task = self.store.get('tasks', attempt['task_id'])
            ref = answer.get('native_ref')
            if ref is not None:
                if attempt['native_ref'] is not None and attempt['native_ref'] != ref:
                    raise ContractError('NATIVE_BINDING_MISMATCH')
                attempt['native_ref'] = ref
            if action['kind'] == 'observe':
                attempt['observed'] = True
            if status in ('BOUND', 'RUNNING', 'STOPPING') and attempt['phase'] != 'TERMINAL':
                # RUNNING still requires an execution_started fact.
                attempt['phase'] = 'STOPPING' if task['stop_requested'] else 'BOUND'
                if task.get('waiting_reason') == 'RECONCILING':
                    task['waiting_reason'] = None
            if status == 'NOT_STARTED' and answer.get('evidence_ref'):
                # A current no-start observation permits a bounded settlement of
                # a legacy reservation. UNKNOWN never takes this branch.
                binding = attempt['execution_binding']
                failure = (self._process_preflight(binding)
                           if binding.get('backend_kind') == 'process' else None)
                invalid_priority = type(task.get('priority', 0)) is not int
                if failure is not None or invalid_priority:
                    attempt.update(quiet=True, phase='TERMINAL', no_start_evidence=answer['evidence_ref'])
                    task['waiting_reason'] = 'WAIT_CAPABILITY'
                    task['repair_needed'] = dict(kind='invalid_priority' if invalid_priority else 'executor_preflight_failed',
                                                 evidence_ref=answer['evidence_ref'])
                    start_key = self._action('start', attempt_id, attempt_id=attempt_id)
                    start = self.store.get('actions', start_key)
                    start.update(state='DONE', last_status='NOT_STARTED')
                    self.store.put('actions', start_key, start)
                elif task['stop_requested'] or self._basis(task) != attempt['basis']:
                    attempt.update(quiet=True, phase='TERMINAL')
                else:
                    start_key = self._action('start', attempt_id, attempt_id=attempt_id)
                    start = self.store.get('actions', start_key)
                    start.update(state='PENDING', due=time.time()+self.interval)
                    self.store.put('actions', start_key, start)
            if status in ('UNKNOWN', 'RECONCILING'):
                if attempt['phase'] != 'TERMINAL':
                    attempt['phase'] = 'RECONCILING'
                task['waiting_reason'] = 'RECONCILING'
            if status.startswith('WAIT_'):
                task['waiting_reason'] = status
            self.store.put('attempts', attempt_id, attempt)
            self.store.put('tasks', task['task_id'], task)
            for event in answer.get('events', []):
                if event.get('attempt_id') != attempt_id:
                    raise ContractError('NATIVE_BINDING_MISMATCH')
                self.store.put('events', event['event_id'], event, immutable=True)
            self._project(attempt_id)
            if action['kind'] in ('start', 'stop', 'observe') and status != 'WAIT_HOLD':
                attempt = self.store.get('attempts', attempt_id)
                if not attempt['quiet']:
                    key = self._action('observe', attempt_id, attempt_id=attempt_id)
                    follow = self.store.get('actions', key)
                    follow.update(state='PENDING', due=time.time()+self.interval)
                    self.store.put('actions', key, follow)
                    if key == action['action_id']:
                        action = follow
            if action['kind'] == 'stop' and not self.store.get('attempts', attempt_id)['quiet']:
                # Same stable stop_id is safe to resend until quiet is evidenced,
                # including when the response or the original request was lost.
                action.update(state='PENDING', due=time.time()+self.interval)
            if status in ('WAIT_CAPABILITY', 'WAIT_RESOURCE') and action['kind'] == 'start':
                # Preserve reservation until observe proves NOT_STARTED; never sync fallback.
                pass
            if status == 'WAIT_HOLD' and action['kind'] == 'start':
                action.update(state='PENDING', due=time.time()+self.interval)
            if action['kind'] == 'deliver' and status not in ('QUEUED', 'ALREADY_PRESENT', 'TARGET_ENDED', 'CONFLICT', 'SUPERSEDED'):
                action.update(state='PENDING', due=time.time()+self.interval)
        elif status.startswith('WAIT_') or status == 'UNKNOWN':
            action.update(state='PENDING', due=time.time()+self.interval)
        self.store.put('actions', action['action_id'], action)

    async def pump(self):
        async with self._pump_lock:
            with self.store.atomic(self.writer_epoch):
                self._advance()
                # Abandoned in-flight actions never restart blindly, even after takeover.
                for action in self.store.all('actions'):
                    if action['state'] == 'INFLIGHT':
                        if action['kind'] == 'start':
                            action.update(state='DONE')
                            key = self._action('observe', action['payload']['attempt_id'], attempt_id=action['payload']['attempt_id'])
                            follow = self.store.get('actions', key)
                            follow.update(state='PENDING', due=0)
                            self.store.put('actions', key, follow)
                        else:
                            action['state'] = 'PENDING'  # stable delivery/notification IDs
                        self.store.put('actions', action['action_id'], action)
                pending = [a for a in self.store.all('actions') if a['state'] == 'PENDING' and a['due'] <= time.time()]
                order = {'stop': 0, 'observe': 1, 'deliver': 2, 'advance': 3, 'start': 4, 'notify': 5}
                pending.sort(key=lambda a: (order[a['kind']], a['created']))
                # Rotate each attempted action via due time; finite batch per pass.
                buckets = [[a for a in pending if order[a['kind']] == rank] for rank in range(6)]
                pending = []
                while len(pending) < self.batch_size and any(buckets):
                    for bucket in buckets:
                        if bucket and len(pending) < self.batch_size:
                            pending.append(bucket.pop(0))
            for action in pending:
                with self.store.atomic(self.writer_epoch):
                    fresh = self.store.get('actions', action['action_id'])
                    if fresh['state'] != 'PENDING':
                        continue
                    fresh.update(state='INFLIGHT', epoch=self.writer_epoch)
                    self.store.put('actions', fresh['action_id'], fresh)
                try:
                    # Python 3.11+ wait_for can await a coroutine inline. Explicit
                    # scheduling preserves the dispatch-turn writer fence.
                    dispatch = asyncio.create_task(self._execute(fresh))
                    answer = await asyncio.wait_for(dispatch, self.action_timeout)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    answer = {'status': 'UNKNOWN', 'error': type(exc).__name__}
                with self.store.atomic(self.writer_epoch):
                    self._complete(fresh, answer)
            return len(pending)

    async def start(self):
        if self._runner and not self._runner.done():
            return
        self._closed = False
        self._loop = asyncio.get_running_loop()
        with self.store.atomic(self.writer_epoch):
            for attempt in self.store.all('attempts'):
                if not attempt['quiet']:
                    self._action('observe', attempt['attempt_id'], attempt_id=attempt['attempt_id'])
        self._runner = self._loop.create_task(self._run())
        self.wake()

    async def _run(self):
        while not self._closed:
            self._wake.clear()  # BEFORE processing; a commit during pump cannot lose its wake
            try:
                count = await self.pump()
            except ContractError as exc:
                if str(exc) == 'STALE_WRITER':
                    return
                raise
            if count >= self.batch_size:
                await asyncio.sleep(0)
                continue
            try:
                await asyncio.wait_for(self._wake.wait(), self.interval)
            except asyncio.TimeoutError:
                pass

    async def close(self):
        self._closed = True
        if self._runner:
            self._runner.cancel()
            try:
                await self._runner
            except asyncio.CancelledError:
                pass
            self._runner = None
