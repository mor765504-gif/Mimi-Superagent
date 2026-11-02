"""Managed native inbox and request evidence; host-loop ports own persistence.

The native event journal is the durable inbox. No task projection is written here.
An exact, host-generated envelope is checked in the final outgoing payload, never
in model output. An assembly snapshot prevents a concurrent amendment from being
attributed to a request assembled earlier.
"""
import asyncio
from concurrent.futures import Future
from copy import deepcopy
import json
import hashlib
import uuid


def _key(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def _delivery_id(message_id, attempt_id, native_ref):
    # Same canonical identity as A contracts.stable_id(message_id, attempt_id, native_ref).
    payload = json.dumps((message_id, attempt_id, native_ref), sort_keys=True,
                         separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        # Only content-bearing fields, never metadata/tool schemas or quoted IDs.
        for key in ('content', 'text', 'messages', 'input'):
            if key in value:
                yield from _strings(value[key])


class InputAdapter:
    def __init__(self, loop, runtime, emit_event, read_events):
        self.loop, self.runtime = loop, runtime
        self.emit_event, self.read_events = emit_event, read_events
        self.bindings = {}
        self.children = {}

    def _host(self, fn, *args):
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is self.loop:
            return fn(*args)
        if not self.loop.is_running():
            raise RuntimeError('managed input host loop is not running')
        result = Future()
        def run():
            try:
                result.set_result(fn(*args))
            except BaseException as exc:
                result.set_exception(exc)
        self.loop.call_soon_threadsafe(run)
        return result.result(timeout=30)

    def bind_child(self, child, attempt_id, native_ref, basis):
        return self._host(self._bind, child, attempt_id, native_ref, basis)

    def _bind(self, child, attempt_id, native_ref, basis):
        key = _key(native_ref)
        old = self.bindings.get(key)
        if old and (old['child'] is not child or old['attempt_id'] != attempt_id):
            raise ValueError('NATIVE_BINDING_MISMATCH')
        if old:
            return
        state = dict(child=child, attempt_id=attempt_id, native_ref=deepcopy(native_ref),
                     launch_basis=deepcopy(basis), prepared=None, requests={}, observed=None,
                     closed=False, observed_order=-1, session_id=str(child.session_id))
        self.bindings[key] = state
        self.children[id(child)] = state
        child._mimi_input_bridge = self

    def _state(self, child):
        state = self.children.get(id(child))
        if state is None or state['child'] is not child:
            raise ValueError('NATIVE_BINDING_MISMATCH')
        return state

    def _events(self, state):
        return self.read_events(state['attempt_id'])

    def _emit(self, state, kind, evidence, fact_id):
        return self.emit_event(state['attempt_id'], kind, evidence, fact_id=fact_id)

    def _inbox(self, state):
        # Stable logical message ID deduplicates history and inbox together.
        inbox = {}
        for event in self._events(state):
            if event['kind'] == 'input_queued' and event['native_ref'] == state['native_ref']:
                inbox.setdefault(event['message_id'], event)
        return sorted(inbox.values(), key=lambda e: (e['input'].get('seq', 0), e['message_id']))

    async def deliver(self, delivery_id, native_ref, input, basis):
        if asyncio.get_running_loop() is not self.loop:
            raise RuntimeError('deliver must run on host loop')
        state = self.bindings.get(_key(native_ref))
        if state is None:
            return {'status': 'CONFLICT', 'error': 'NATIVE_BINDING_MISMATCH'}
        if state['closed']:
            return {'status': 'TARGET_ENDED'}
        attempt = state['attempt_id']
        if input.get('attempt_id', attempt) != attempt or not self.runtime.binding_valid(attempt, native_ref, basis):
            return {'status': 'CONFLICT', 'error': 'NATIVE_BINDING_MISMATCH'}
        return self._queue(state, delivery_id, input)

    def _queue(self, state, delivery_id, input):
        # Caller validates either public delivery binding or the trusted child +
        # current runtime snapshot. This also works before A projects B's BOUND ACK.
        message_id = input.get('message_id')
        if not message_id or not delivery_id:
            return {'status': 'CONFLICT', 'error': 'INPUT_ID_REQUIRED'}
        logical = {k: v for k, v in input.items() if k not in ('delivery_id', 'attempt_id')}
        for existing in self._inbox(state):
            if existing['delivery_id'] == delivery_id or existing['message_id'] == message_id:
                if existing['message_id'] != message_id or existing['input'] != logical:
                    return {'status': 'CONFLICT', 'error': 'IDEMPOTENCY_CONFLICT'}
                return {'status': 'ALREADY_PRESENT', 'evidence_ref': existing['evidence_ref']}
        token = uuid.uuid4().hex
        content = logical.get('amendment', logical.get('content_ref'))
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, sort_keys=True)
        # Stable random envelope persists with the inbox, independent of compression.
        envelope = '[Managed input ' + token + ']\n' + text + '\n[/Managed input ' + token + ']'
        evidence = self._emit(state, 'input_queued', dict(delivery_id=delivery_id, message_id=message_id,
            input=logical, envelope=envelope, session_id=state['session_id']), 'queued:' + delivery_id)
        return {'status': 'QUEUED', 'evidence_ref': evidence['evidence_ref']}

    def prepare_request(self, child, messages):
        return self._host(self._prepare, child, messages)

    def _prepare(self, child, messages):
        state = self._state(child)
        basis = self.runtime.current_basis(state['attempt_id'])
        if state['closed'] or basis is None:
            raise RuntimeError('STALE_MANAGED_ATTEMPT')
        state['prepared'] = None
        # Native execution can reach its first request before A's next pump creates
        # Delivery actions. Pull the durable logical requirements at this boundary;
        # never rely on the scheduler delivering them first. Host-loop execution is
        # synchronous through queue persistence and the assembly snapshot.
        pending = {i['message_id']: i for i in self.runtime.pending_inputs(state['attempt_id'])}
        known = {i['message_id']: i for i in self._inbox(state)}
        for message_id in basis['required_input_ids']:
            item = pending.get(message_id)
            if item is None:
                if message_id not in known:
                    raise RuntimeError('REQUIRED_INPUT_UNAVAILABLE:' + message_id)
                continue
            reply = self._queue(state, _delivery_id(message_id, state['attempt_id'], state['native_ref']), item)
            if reply['status'] not in ('QUEUED', 'ALREADY_PRESENT'):
                raise RuntimeError('REQUIRED_INPUT_CONFLICT:' + message_id)
        inbox = self._inbox(state)
        if not set(basis['required_input_ids']) <= {i['message_id'] for i in inbox}:
            raise RuntimeError('REQUIRED_INPUT_PERSISTENCE_UNCONFIRMED')
        present = list(_strings(messages))
        # Reinsert even observed requirements if compression selected them away.
        # No HISTORY_STORED claim: journal persistence is not native chat history.
        for item in inbox:
            if not any(item['envelope'] in text for text in present):
                messages.append({'role': 'user', 'content': item['envelope']})
        state['prepared'] = dict(basis=deepcopy(basis), inbox=deepcopy(inbox))
        return messages

    def final_request(self, child, kwargs):
        return self._host(self._final, child, kwargs)

    def _final(self, child, kwargs):
        state = self._state(child)
        prepared = state['prepared']
        if state['closed'] or prepared is None:
            raise RuntimeError('MANAGED_REQUEST_NOT_PREPARED')
        if not isinstance(kwargs.get('messages', kwargs.get('input')), (list, str)):
            raise RuntimeError('UNSUPPORTED_MANAGED_REQUEST_SHAPE')
        texts = list(_strings({k: kwargs[k] for k in ('messages', 'input') if k in kwargs}))
        included = [i for i in prepared['inbox'] if any(i['envelope'] in t for t in texts)]
        basis = deepcopy(prepared['basis'])
        ids = {i['message_id'] for i in included}
        basis['required_input_ids'] = [i for i in basis['required_input_ids'] if i in ids]
        trace = uuid.uuid4().hex
        fact = dict(request_trace_id=trace, delivery_ids=[i['delivery_id'] for i in included], basis=basis)
        self._emit(state, 'request_included', fact, 'request:' + trace)
        state['requests'][trace] = fact
        return trace

    def observe_response(self, child, trace, response):
        if response is not None:
            return self._host(self._observe, child, trace)

    def _observe(self, child, trace):
        state = self._state(child)
        request = state['requests'].get(trace)
        if request is None:
            raise ValueError('UNKNOWN_REQUEST_TRACE')
        self._emit(state, 'step_observed', {'request_trace_id': trace}, 'step:' + trace)
        order = list(state['requests']).index(trace)
        if order >= state['observed_order']:
            state['observed'] = deepcopy(request['basis'])
            state['observed_order'] = order

    def result_basis(self, child):
        return self._host(lambda: deepcopy(self._state(child)['observed']))

    def tool_allowed(self, child):
        def check():
            state = self._state(child)
            return bool(not state['closed'] and state['observed'] is not None and
                self.runtime.binding_valid(state['attempt_id'], state['native_ref'], state['observed']))
        return self._host(check)

    def close_child(self, child):
        return self._host(self._close, child)

    def _close(self, child):
        state = self._state(child)
        state['closed'] = True  # same host-loop linearization point as delivery
        events = self._events(state)
        observed = {e['request_trace_id'] for e in events if e['kind'] == 'step_observed'}
        consumed = {d for e in events if e['kind'] == 'request_included' and e['request_trace_id'] in observed
                    for d in e['delivery_ids']}
        for item in self._inbox(state):
            if item['delivery_id'] not in consumed:
                self._emit(state, 'input_missed', dict(delivery_id=item['delivery_id'], message_id=item['message_id'],
                    reason='native child ended before observed request; retain logical input for next attempt'),
                    'missed:' + item['delivery_id'])
