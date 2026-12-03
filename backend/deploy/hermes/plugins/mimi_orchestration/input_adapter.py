"""Managed native inbox and request evidence; host-loop ports own persistence.

The native event journal is the durable inbox. No task projection is written here.
An exact, host-generated envelope is checked in the final outgoing payload, never
in model output. An assembly snapshot prevents a concurrent amendment from being
attributed to a request assembled earlier.
"""
import asyncio
from concurrent.futures import Future
from copy import deepcopy
import hmac
import importlib.util
import json
import hashlib
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlsplit
import uuid

try:
    from . import contracts as _contracts
except ImportError:
    _contracts_path = Path(__file__).resolve().with_name('contracts.py')
    _contracts_spec = importlib.util.spec_from_file_location('mimi_orchestration_contracts_fallback', _contracts_path)
    _contracts = importlib.util.module_from_spec(_contracts_spec)
    _contracts_spec.loader.exec_module(_contracts)


_ROUTINE_KINDS = ('routine_result', 'mimi_routine_result/1', 'routine_evidence')
_ROUTINE_ALLOWED_KEYS = frozenset({
    'kind', 'type', 'provider', 'job_id', 'run_id', 'result_ref',
    'expected_sha256', 'content_sha256', 'sha256',
    'principal', 'profile', 'seat_id', 'session_id', 'owner',
})
_ROUTINE_FORBIDDEN_KEYS = frozenset({
    'text', 'body', 'content', 'authenticated', 'allowed_seats', 'allowed_sessions', 'routine_producer',
})


def _dict_is_routine_candidate(value):
    return isinstance(value, dict) and (
        value.get('kind') in _ROUTINE_KINDS
        or value.get('type') in _ROUTINE_KINDS
        or ('kind' not in value and 'type' not in value and {'provider', 'job_id', 'run_id'} <= value.keys())
    )


def _parse_routine_ref(value):
    if isinstance(value, str):
        raw = value.strip()
        if raw.startswith('routine://'):
            parsed = urlsplit(raw)
            provider = unquote(parsed.netloc)
            parts = [unquote(part) for part in parsed.path.lstrip('/').split('/') if part]
            if not provider or len(parts) != 2 or parsed.fragment:
                raise ValueError('ROUTINE_REF_INVALID')
            data = {'kind': 'mimi_routine_result/1', 'provider': provider, 'job_id': parts[0], 'run_id': parts[1]}
            if parsed.query:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                for k, vals in query.items():
                    if k not in _ROUTINE_ALLOWED_KEYS or k in ('kind', 'type', 'provider', 'job_id', 'run_id') or len(vals) != 1:
                        raise ValueError('ROUTINE_REF_INVALID')
                    data[k] = vals[0]
            value = data
        elif raw.startswith('routine:'):
            rest = raw[len('routine:'):]
            if rest.lstrip().startswith('{'):
                try:
                    value = json.loads(rest)
                except ValueError as exc:
                    raise ValueError('ROUTINE_REF_INVALID') from exc
                if not isinstance(value, dict):
                    raise ValueError('ROUTINE_REF_INVALID')
            else:
                digest = None
                if '@sha256:' in rest:
                    rest, digest = rest.rsplit('@sha256:', 1)
                parts = rest.split(':', 2)
                if len(parts) != 3 or any(not p for p in parts):
                    raise ValueError('ROUTINE_REF_INVALID')
                value = {'kind': 'mimi_routine_result/1', 'provider': parts[0], 'job_id': parts[1], 'run_id': parts[2]}
                if digest is not None:
                    value['expected_sha256'] = digest
        elif raw.startswith('{'):
            try:
                loaded = json.loads(raw)
            except ValueError:
                return None
            if not _dict_is_routine_candidate(loaded):
                return None
            value = loaded
        else:
            return None
    elif not _dict_is_routine_candidate(value):
        return None
    if not isinstance(value, dict):
        raise ValueError('ROUTINE_REF_INVALID')
    if _ROUTINE_FORBIDDEN_KEYS & value.keys() or set(value) - _ROUTINE_ALLOWED_KEYS:
        raise ValueError('ROUTINE_REF_INVALID')
    if 'kind' in value and value['kind'] not in _ROUTINE_KINDS:
        raise ValueError('ROUTINE_REF_INVALID')
    if 'type' in value and value['type'] not in _ROUTINE_KINDS:
        raise ValueError('ROUTINE_REF_INVALID')
    out = {'kind': 'mimi_routine_result/1'}
    for key in ('provider', 'job_id', 'run_id'):
        item = value.get(key)
        if not isinstance(item, str) or not item.strip() or '\0' in item:
            raise ValueError('ROUTINE_REF_INVALID')
        out[key] = item
    for key in ('result_ref', 'principal', 'profile', 'seat_id', 'session_id', 'owner'):
        if key in value and value[key] is not None:
            item = value[key]
            if not isinstance(item, str) or not item.strip() or '\0' in item:
                raise ValueError('ROUTINE_REF_INVALID')
            out[key] = item
    digests = []
    for key in ('expected_sha256', 'content_sha256', 'sha256'):
        if key in value and value[key] is not None:
            item = value[key]
            if not isinstance(item, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', item):
                raise ValueError('ROUTINE_REF_INVALID')
            digests.append(item.lower())
    if 'result_ref' in out and '@sha256:' in out['result_ref']:
        _, ref_digest = out['result_ref'].rsplit('@sha256:', 1)
        if not re.fullmatch(r'[0-9a-f]{64}', ref_digest):
            raise ValueError('ROUTINE_REF_INVALID')
        digests.append(ref_digest)
    if len(set(digests)) > 1:
        raise ValueError('ROUTINE_REF_INVALID')
    if digests:
        out['expected_sha256'] = digests[0]
    return out


def _extract_routine_refs_from_input(logical, *, include_amendment_context_refs=False):
    if not isinstance(logical, dict):
        return []
    kind = logical.get('kind')
    refs = []
    if kind == 'routine_evidence':
        parsed = _parse_routine_ref(logical.get('content_ref', logical.get('content')))
        if parsed is None:
            raise ValueError('ROUTINE_REF_INVALID')
        refs.append(parsed)
    elif kind == 'context' or (kind is None and 'content_ref' in logical and 'amendment' not in logical):
        parsed = _parse_routine_ref(logical.get('content_ref', logical.get('content')))
        if parsed is not None:
            refs.append(parsed)
    elif kind == 'amendment' or 'amendment' in logical:
        amendment = logical.get('amendment', logical.get('content'))
        if isinstance(amendment, dict):
            for field in ('content_ref', 'source_ref'):
                if field in amendment:
                    parsed = _parse_routine_ref(amendment[field])
                    if parsed is not None:
                        refs.append(parsed)
            if include_amendment_context_refs and isinstance(amendment.get('context_refs'), (list, tuple)):
                for item in amendment['context_refs']:
                    parsed = _parse_routine_ref(item)
                    if parsed is not None:
                        refs.append(parsed)
        else:
            parsed = _parse_routine_ref(amendment)
            if parsed is not None:
                refs.append(parsed)
    return refs


def _task_matches_verified(task, verified):
    principal = verified.get('principal')
    profile = verified.get('profile')
    if not isinstance(principal, str) or not principal:
        return False
    turn_ref = task.get('ui26_turn_ref')
    if turn_ref is not None:
        if not isinstance(turn_ref, dict) or not isinstance(turn_ref.get('scope'), (list, tuple)) or len(turn_ref['scope']) < 1:
            return False
        if turn_ref['scope'][0] != principal:
            return False
        if profile and len(turn_ref['scope']) >= 2 and turn_ref['scope'][1] != profile:
            return False
    pref = task.get('principal_ref')
    if isinstance(pref, str):
        if pref.startswith('['):
            try:
                arr = json.loads(pref)
            except ValueError:
                return False
            if isinstance(arr, list) and len(arr) >= 6 and arr[4] == 'user':
                if arr[5] != principal:
                    return False
                if profile and arr[2] != profile:
                    return False
            elif pref != principal:
                return False
        elif pref != principal:
            return False
    return True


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
    def __init__(self, loop, runtime, emit_event, read_events, *, routine_verifier=None, capsule_reader=None, grant_verifier=None, artifact_reader=None):
        self.loop, self.runtime = loop, runtime
        self.emit_event, self.read_events = emit_event, read_events
        self.routine_verifier = routine_verifier
        self.capsule_reader = capsule_reader
        self.grant_verifier = grant_verifier
        self.artifact_reader = artifact_reader
        self.bindings = {}
        self.children = {}

    def _routine_verifier(self):
        if self.routine_verifier is not None:
            return self.routine_verifier
        return getattr(self.runtime, 'routine_verifier', None)

    def _capsule_reader(self):
        if self.capsule_reader is not None:
            return self.capsule_reader
        return getattr(self.runtime, 'capsule_reader', None)

    def _grant_verifier(self):
        if self.grant_verifier is not None:
            return self.grant_verifier
        gv = getattr(self.runtime, 'grant_verifier', None)
        if gv is not None:
            return gv
        return getattr(self.runtime, 'verify_handoff_grant', None)

    def _artifact_reader(self):
        if self.artifact_reader is not None:
            return self.artifact_reader
        return getattr(self.runtime, 'artifact_reader', None)

    @staticmethod
    def _is_handoff_input(logical):
        if not isinstance(logical, dict):
            return False
        if logical.get('kind') in ('handoff', 'cross_window_handoff', 'discussion_handoff', 'mimi_handoff/1'):
            return True
        if isinstance(logical.get('handoff_envelope'), dict):
            return True
        inner = logical.get('content_ref', logical.get('content'))
        return isinstance(inner, dict) and isinstance(inner.get('handoff_envelope'), dict)

    def _verify_handoff_input(self, logical, state):
        raw_env = logical.get('handoff_envelope')
        if raw_env is None:
            inner = logical.get('content_ref', logical.get('content'))
            if isinstance(inner, dict) and isinstance(inner.get('handoff_envelope'), dict):
                raw_env = inner['handoff_envelope']
            else:
                raw_env = inner
        try:
            env = _contracts.validate_handoff_envelope(raw_env)
        except _contracts.ContractError as exc:
            raise RuntimeError(str(exc)) from exc
        verified_capsules = []
        for cap in env.get('capsule_refs', ()):
            verified_capsules.append(self._verify_result_capsule(cap))
        art_reader = self._artifact_reader()
        verified_artifacts = []
        for att in env.get('attachments', ()):
            loaded_sha = att.get('sha256')
            if callable(art_reader):
                try:
                    loaded = art_reader(att['ref'], deepcopy(att), deepcopy(env))
                except Exception as exc:
                    raise RuntimeError(f'UNAUTHORIZED_ATTACHMENT:{type(exc).__name__}') from exc
                if loaded is False or loaded is None:
                    raise RuntimeError('UNAUTHORIZED_ATTACHMENT')
                if isinstance(loaded, dict):
                    if loaded.get('revoked') is True or loaded.get('authorized') is False:
                        raise RuntimeError('UNAUTHORIZED_ATTACHMENT')
                    if loaded.get('profile') is not None and env.get('profile') is not None and loaded['profile'] != env['profile']:
                        raise RuntimeError('CROSS_PROFILE_FORBIDDEN')
                    if loaded.get('allowed_groups') is not None and env.get('target_group_id') is not None:
                        if env['target_group_id'] not in loaded['allowed_groups']:
                            raise RuntimeError('UNAUTHORIZED_ATTACHMENT')
                    content = loaded.get('bytes') if isinstance(loaded.get('bytes'), (bytes, bytearray)) else (
                        loaded.get('content').encode('utf-8') if isinstance(loaded.get('content'), str) else None
                    )
                    if content is not None:
                        actual = hashlib.sha256(content).hexdigest()
                        if loaded_sha and not hmac.compare_digest(actual, loaded_sha):
                            raise RuntimeError('ARTIFACT_SHA256_MISMATCH')
                        loaded_sha = actual
                    elif loaded.get('sha256'):
                        loaded_sha = str(loaded['sha256']).lower()
            verified_artifacts.append({
                'ref': att['ref'],
                'kind': att.get('kind', 'artifact'),
                'sha256': loaded_sha,
                'version': att.get('version', att.get('revision')),
            })
        gv = self._grant_verifier()
        if callable(gv):
            try:
                res = gv(deepcopy(env), {'attempt_id': state.get('attempt_id'), 'session_id': state.get('session_id')})
            except Exception as exc:
                raise RuntimeError(str(exc)) from exc
            if res is False:
                raise RuntimeError('GRANT_REVOKED')
        return {
            'envelope': env,
            'verified_capsules': verified_capsules,
            'verified_artifacts': verified_artifacts,
        }

    def _is_capsule_dependency(self, logical):
        if not isinstance(logical, dict) or logical.get('kind') != 'dependency_result':
            return False
        dep = logical.get('content_ref', logical.get('content'))
        if not isinstance(dep, dict):
            return False
        return bool(
            dep.get('content_status') == 'verified_capsule'
            or any(k in dep for k in ('body', 'sha256', 'content_sha256', 'expected_sha256'))
            or callable(self._capsule_reader())
            or getattr(self.runtime, 'require_result_capsule', False)
        )

    def _verify_result_capsule(self, dep):
        if not isinstance(dep, dict):
            raise RuntimeError('RESULT_CAPSULE_INVALID')
        result_ref = dep.get('result_ref')
        if not isinstance(result_ref, str) or not result_ref.strip():
            raise RuntimeError('RESULT_CAPSULE_REF_REQUIRED')
        body = dep.get('body') if 'body' in dep else None
        expected_sha = dep.get('sha256') or dep.get('content_sha256') or dep.get('expected_sha256')
        reader = self._capsule_reader()
        if callable(reader):
            try:
                loaded = reader(result_ref, deepcopy(dep))
            except Exception as exc:
                raise RuntimeError(f'RESULT_CAPSULE_UNAVAILABLE:{type(exc).__name__}') from exc
            if loaded is not None:
                if isinstance(loaded, str):
                    loaded_body, loaded_sha, loaded_ref = loaded, None, None
                elif isinstance(loaded, dict):
                    loaded_body = loaded.get('body') if 'body' in loaded else loaded.get('content') if 'content' in loaded else loaded.get('text')
                    loaded_sha = loaded.get('sha256') or loaded.get('content_sha256') or loaded.get('expected_sha256')
                    loaded_ref = loaded.get('result_ref')
                else:
                    raise RuntimeError('RESULT_CAPSULE_INVALID')
                if loaded_ref and loaded_ref != result_ref:
                    raise RuntimeError('RESULT_CAPSULE_REF_MISMATCH')
                if body is None:
                    body = loaded_body
                elif loaded_body is not None and loaded_body != body:
                    raise RuntimeError('RESULT_CAPSULE_SHA256_MISMATCH')
                if expected_sha is None:
                    expected_sha = loaded_sha
                elif loaded_sha is not None and str(loaded_sha).lower() != str(expected_sha).lower():
                    raise RuntimeError('RESULT_CAPSULE_SHA256_MISMATCH')
        if not isinstance(body, str) or body == '':
            raise RuntimeError('RESULT_CAPSULE_MISSING_BODY')
        if not isinstance(expected_sha, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', expected_sha):
            raise RuntimeError('RESULT_CAPSULE_SHA256_MISSING')
        actual_sha = hashlib.sha256(body.encode('utf-8')).hexdigest()
        if not hmac.compare_digest(actual_sha, expected_sha.lower()):
            raise RuntimeError('RESULT_CAPSULE_SHA256_MISMATCH')
        if '@sha256:' in result_ref:
            _, ref_digest = result_ref.rsplit('@sha256:', 1)
            if not re.fullmatch(r'[0-9a-fA-F]{64}', ref_digest) or not hmac.compare_digest(actual_sha, ref_digest.lower()):
                raise RuntimeError('RESULT_CAPSULE_SHA256_MISMATCH')
        return {
            'result_ref': result_ref,
            'body': body,
            'sha256': actual_sha,
            'task_id': dep.get('task_id'),
            'result_id': dep.get('result_id'),
            'verified_at_handoff': dep.get('verified_at_handoff'),
        }

    def _verify_routine_ref(self, verifier, ref, state):
        try:
            verified = verifier(deepcopy(ref))
        except Exception as exc:
            code = getattr(exc, 'code', None) or type(exc).__name__
            raise RuntimeError(f'ROUTINE_VERIFICATION_FAILED:{code}') from exc
        if (not isinstance(verified, dict)
                or verified.get('status') != 'succeeded'
                or not isinstance(verified.get('text'), str)
                or not isinstance(verified.get('result_ref'), str)
                or not verified['result_ref'].strip()
                or verified.get('provider') != ref['provider']
                or verified.get('job_id') != ref['job_id']
                or verified.get('run_id') != ref['run_id']):
            raise RuntimeError('ROUTINE_VERIFICATION_FAILED')
        actual_sha256 = hashlib.sha256(verified['text'].encode('utf-8')).hexdigest()
        reported_sha = verified.get('sha256')
        if reported_sha is not None:
            if not isinstance(reported_sha, str) or not re.fullmatch(r'[0-9a-f]{64}', reported_sha) or not hmac.compare_digest(actual_sha256, reported_sha):
                raise RuntimeError('ROUTINE_SHA256_MISMATCH')
        if 'expected_sha256' in ref and not hmac.compare_digest(actual_sha256, ref['expected_sha256']):
            raise RuntimeError('ROUTINE_SHA256_MISMATCH')
        if 'result_ref' in ref and verified['result_ref'] != ref['result_ref']:
            raise RuntimeError('ROUTINE_RESULT_REF_MISMATCH')
        if '@sha256:' in verified['result_ref']:
            _, ref_digest = verified['result_ref'].rsplit('@sha256:', 1)
            if not re.fullmatch(r'[0-9a-f]{64}', ref_digest) or not hmac.compare_digest(actual_sha256, ref_digest):
                raise RuntimeError('ROUTINE_SHA256_MISMATCH')
        for field in ('principal', 'profile', 'seat_id', 'session_id', 'owner'):
            if field in ref and verified.get(field) != ref[field]:
                raise RuntimeError('ROUTINE_OWNER_MISMATCH')
        store = getattr(self.runtime, 'store', None)
        if store is not None:
            attempt = store.get('attempts', state['attempt_id'])
            task = store.get('tasks', attempt['task_id']) if attempt else None
            if attempt is None or task is None or not _task_matches_verified(task, verified):
                raise RuntimeError('ROUTINE_SCOPE_MISMATCH')
        return {**verified, 'sha256': actual_sha256}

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
                     observed_routines=[], observed_capsules=[], observed_handoffs=[],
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
        include_ctx_refs = getattr(self.runtime, 'store', None) is None
        if _extract_routine_refs_from_input(logical, include_amendment_context_refs=include_ctx_refs):
            # Never persist raw routine plaintext into task/event metadata; resolve live at _prepare.
            evidence = self._emit(state, 'input_queued', dict(delivery_id=delivery_id, message_id=message_id,
                input=logical, envelope=None, envelope_token=token, session_id=state['session_id']), 'queued:' + delivery_id)
            return {'status': 'QUEUED', 'evidence_ref': evidence['evidence_ref']}
        if self._is_capsule_dependency(logical):
            # Verify ResultCapsule live at _prepare/_final/tool_allowed; avoid stale envelope mismatch.
            evidence = self._emit(state, 'input_queued', dict(delivery_id=delivery_id, message_id=message_id,
                input=logical, envelope=None, envelope_token=token, session_id=state['session_id']), 'queued:' + delivery_id)
            return {'status': 'QUEUED', 'evidence_ref': evidence['evidence_ref']}
        if self._is_handoff_input(logical):
            # Verify handoff grant/revision/attachments live at _prepare/_final/tool_allowed.
            evidence = self._emit(state, 'input_queued', dict(delivery_id=delivery_id, message_id=message_id,
                input=logical, envelope=None, envelope_token=token, session_id=state['session_id']), 'queued:' + delivery_id)
            return {'status': 'QUEUED', 'evidence_ref': evidence['evidence_ref']}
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
        prepared_inbox = []
        include_ctx_refs = getattr(self.runtime, 'store', None) is None
        required_ids = set(basis['required_input_ids'])
        # Reinsert even observed requirements if compression selected them away.
        # No HISTORY_STORED claim: journal persistence is not native chat history.
        for item in inbox:
            logical = item.get('input', {})
            refs = _extract_routine_refs_from_input(logical, include_amendment_context_refs=include_ctx_refs)
            if refs:
                if logical.get('kind') == 'routine_evidence' and item['message_id'] not in required_ids:
                    continue
                verifier = self._routine_verifier()
                if not callable(verifier):
                    raise RuntimeError('ROUTINE_VERIFIER_UNAVAILABLE')
                sections = []
                verified_records = []
                for ref in refs:
                    verified = self._verify_routine_ref(verifier, ref, state)
                    meta = {k: verified[k] for k in ('provider', 'job_id', 'run_id', 'result_ref', 'sha256') if k in verified}
                    sections.append(
                        '[Routine evidence ' + json.dumps(meta, ensure_ascii=False, sort_keys=True) + ']\n'
                        + verified['text'] + '\n[/Routine evidence]'
                    )
                    verified_records.append((ref, verified))
                token = item.get('envelope_token') or item['delivery_id']
                if logical.get('kind') == 'routine_evidence':
                    body = '\n'.join(sections)
                else:
                    content = logical.get('amendment', logical.get('content_ref'))
                    header = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, sort_keys=True)
                    body = header + '\n' + '\n'.join(sections)
                envelope = '[Managed input ' + token + ']\n' + body + '\n[/Managed input ' + token + ']'
                if not any(envelope in text for text in present):
                    messages.append({'role': 'user', 'content': envelope})
                env_sha = hashlib.sha256(envelope.encode('utf-8')).hexdigest()
                prepared_records = [
                    {
                        'message_id': item['message_id'],
                        'delivery_id': item['delivery_id'],
                        'ref': deepcopy(ref),
                        'provider': verified['provider'],
                        'job_id': verified['job_id'],
                        'run_id': verified['run_id'],
                        'result_ref': verified['result_ref'],
                        'sha256': verified['sha256'],
                        'envelope_sha256': env_sha,
                    }
                    for ref, verified in verified_records
                ]
                prepared_inbox.append(dict(item, envelope=envelope, routine_verified=prepared_records))
            elif self._is_capsule_dependency(logical):
                dep = logical.get('content_ref', logical.get('content'))
                verified = self._verify_result_capsule(dep)
                meta = {
                    'kind': 'ResultCapsule',
                    'task_id': verified.get('task_id'),
                    'result_id': verified.get('result_id'),
                    'result_ref': verified['result_ref'],
                    'sha256': verified['sha256'],
                    'byte_length': len(verified['body'].encode('utf-8')),
                    'verified_at_handoff': verified.get('verified_at_handoff'),
                }
                token = item.get('envelope_token') or item['delivery_id']
                envelope = (
                    '[Managed input ' + token + ']\n'
                    '[ResultCapsule ' + json.dumps(meta, ensure_ascii=False, sort_keys=True) + ']\n'
                    + verified['body'] + '\n[/ResultCapsule]\n[/Managed input ' + token + ']'
                )
                if not any(envelope in text for text in present):
                    messages.append({'role': 'user', 'content': envelope})
                prepared_inbox.append(dict(item, envelope=envelope, capsule_verified=dict(verified, message_id=item['message_id'], delivery_id=item['delivery_id'])))
            elif self._is_handoff_input(logical):
                verified_ho = self._verify_handoff_input(logical, state)
                env = verified_ho['envelope']
                meta = {
                    'kind': 'HandoffEnvelope',
                    'message_id': env['message_id'],
                    'delivery_id': env['delivery_id'],
                    'source_session_id': env['source_session_id'],
                    'target_session_id': env['target_session_id'],
                    'source_group_id': env.get('source_group_id'),
                    'target_group_id': env.get('target_group_id'),
                    'task_id': env.get('task_id'),
                    'attempt_id': env.get('attempt_id'),
                    'revision': env['revision'],
                    'grant_ref': env['grant_ref'],
                    'envelope_sha256': env['envelope_sha256'],
                    'artifacts': verified_ho['verified_artifacts'],
                    'capsules': [
                        {'result_ref': c['result_ref'], 'sha256': c['sha256']}
                        for c in verified_ho['verified_capsules']
                    ],
                }
                token = item.get('envelope_token') or item['delivery_id']
                cap_sections = '\n'.join(
                    f"[ResultCapsule {json.dumps({'result_ref': c['result_ref'], 'sha256': c['sha256']}, ensure_ascii=False, sort_keys=True)}]\n{c['body']}\n[/ResultCapsule]"
                    for c in verified_ho['verified_capsules']
                )
                body_text = env.get('body') or env.get('summary') or ''
                inner = body_text + ('\n' + cap_sections if cap_sections else '')
                envelope = (
                    '[Managed input ' + token + ']\n'
                    '[HandoffEnvelope ' + json.dumps(meta, ensure_ascii=False, sort_keys=True) + ']\n'
                    + inner + '\n[/HandoffEnvelope]\n[/Managed input ' + token + ']'
                )
                if not any(envelope in text for text in present):
                    messages.append({'role': 'user', 'content': envelope})
                prepared_inbox.append(dict(
                    item,
                    envelope=envelope,
                    handoff_verified={
                        'message_id': item['message_id'],
                        'delivery_id': item['delivery_id'],
                        'envelope': env,
                        'verified_artifacts': verified_ho['verified_artifacts'],
                        'verified_capsules': verified_ho['verified_capsules'],
                    },
                ))
            else:
                if logical.get('kind') == 'routine_evidence':
                    raise RuntimeError('ROUTINE_REF_INVALID')
                if not any(item['envelope'] in text for text in present):
                    messages.append({'role': 'user', 'content': item['envelope']})
                prepared_inbox.append(item)
        state['prepared'] = dict(basis=deepcopy(basis), inbox=prepared_inbox)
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
        routine_records = [rec for i in included for rec in i.get('routine_verified', ())]
        if routine_records:
            verifier = self._routine_verifier()
            if not callable(verifier):
                raise RuntimeError('ROUTINE_VERIFIER_UNAVAILABLE')
            for rec in routine_records:
                live = self._verify_routine_ref(verifier, rec['ref'], state)
                if live['result_ref'] != rec['result_ref'] or not hmac.compare_digest(live['sha256'], rec['sha256']):
                    raise RuntimeError('ROUTINE_SHA256_MISMATCH')
        capsule_records = [i['capsule_verified'] for i in included if i.get('capsule_verified') is not None]
        for cap_item in included:
            cap_rec = cap_item.get('capsule_verified')
            if cap_rec is not None:
                dep = cap_item.get('input', {}).get('content_ref', cap_item.get('input', {}).get('content'))
                live_cap = self._verify_result_capsule(dep)
                if live_cap['result_ref'] != cap_rec['result_ref'] or not hmac.compare_digest(live_cap['sha256'], cap_rec['sha256']):
                    raise RuntimeError('RESULT_CAPSULE_SHA256_MISMATCH')
        handoff_records = []
        for ho_item in included:
            ho_rec = ho_item.get('handoff_verified')
            if ho_rec is not None:
                live_ho = self._verify_handoff_input(ho_item.get('input', {}), state)
                if live_ho['envelope']['envelope_sha256'] != ho_rec['envelope']['envelope_sha256']:
                    raise RuntimeError('HANDOFF_ENVELOPE_CHANGED')
                handoff_records.append(ho_rec)
        basis = deepcopy(prepared['basis'])
        ids = {i['message_id'] for i in included}
        basis['required_input_ids'] = [i for i in basis['required_input_ids'] if i in ids]
        trace = uuid.uuid4().hex
        fact = dict(request_trace_id=trace, delivery_ids=[i['delivery_id'] for i in included], basis=basis)
        if routine_records:
            fact['routine_envelopes'] = [
                {k: rec[k] for k in ('message_id', 'delivery_id', 'provider', 'job_id', 'run_id', 'result_ref', 'sha256', 'envelope_sha256')}
                for rec in routine_records
            ]
        if capsule_records:
            fact['capsule_envelopes'] = [
                {k: rec[k] for k in ('message_id', 'delivery_id', 'result_ref', 'sha256')}
                for rec in capsule_records
            ]
        if handoff_records:
            fact['handoff_envelopes'] = [
                {
                    'message_id': rec['message_id'],
                    'delivery_id': rec['delivery_id'],
                    'source_session_id': rec['envelope']['source_session_id'],
                    'target_session_id': rec['envelope']['target_session_id'],
                    'source_group_id': rec['envelope'].get('source_group_id'),
                    'target_group_id': rec['envelope'].get('target_group_id'),
                    'revision': rec['envelope']['revision'],
                    'grant_ref': rec['envelope']['grant_ref'],
                    'envelope_sha256': rec['envelope']['envelope_sha256'],
                }
                for rec in handoff_records
            ]
        self._emit(state, 'request_included', fact, 'request:' + trace)
        state['requests'][trace] = dict(
            fact,
            routine_verified=deepcopy(routine_records),
            capsule_verified=deepcopy(capsule_records),
            handoff_verified=deepcopy(handoff_records),
        )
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
            state['observed_routines'] = deepcopy(request.get('routine_verified', []))
            state['observed_capsules'] = deepcopy(request.get('capsule_verified', []))
            state['observed_handoffs'] = deepcopy(request.get('handoff_verified', []))
            state['observed_order'] = order

    def result_basis(self, child):
        return self._host(lambda: deepcopy(self._state(child)['observed']))

    def tool_allowed(self, child):
        def check():
            state = self._state(child)
            if (state['closed'] or state['observed'] is None
                    or not self.runtime.binding_valid(state['attempt_id'], state['native_ref'], state['observed'])):
                return False
            include_ctx_refs = getattr(self.runtime, 'store', None) is None
            observed_ids = set(state['observed'].get('required_input_ids', []))
            inbox_by_id = {i['message_id']: i for i in self._inbox(state)}
            expected_routine_ids = set()
            expected_capsule_ids = set()
            expected_handoff_ids = set()
            for mid in observed_ids:
                item = inbox_by_id.get(mid)
                if item is None:
                    continue
                logical = item.get('input', {})
                if self._is_capsule_dependency(logical):
                    expected_capsule_ids.add(mid)
                if self._is_handoff_input(logical):
                    expected_handoff_ids.add(mid)
                try:
                    if _extract_routine_refs_from_input(logical, include_amendment_context_refs=include_ctx_refs):
                        expected_routine_ids.add(mid)
                except ValueError:
                    return False
            observed_routines = state.get('observed_routines', ())
            if expected_routine_ids and not expected_routine_ids <= {r['message_id'] for r in observed_routines}:
                return False
            if observed_routines:
                verifier = self._routine_verifier()
                if not callable(verifier):
                    return False
                try:
                    for rec in observed_routines:
                        live = self._verify_routine_ref(verifier, rec['ref'], state)
                        if live['result_ref'] != rec['result_ref'] or not hmac.compare_digest(live['sha256'], rec['sha256']):
                            return False
                except Exception:
                    return False
            observed_capsules = state.get('observed_capsules', ())
            if expected_capsule_ids and not expected_capsule_ids <= {c['message_id'] for c in observed_capsules}:
                return False
            for cap_rec in observed_capsules:
                item = inbox_by_id.get(cap_rec['message_id'])
                if item is None:
                    return False
                try:
                    dep = item.get('input', {}).get('content_ref', item.get('input', {}).get('content'))
                    live_cap = self._verify_result_capsule(dep)
                    if live_cap['result_ref'] != cap_rec['result_ref'] or not hmac.compare_digest(live_cap['sha256'], cap_rec['sha256']):
                        return False
                except Exception:
                    return False
            observed_handoffs = state.get('observed_handoffs', ())
            if expected_handoff_ids and not expected_handoff_ids <= {h['message_id'] for h in observed_handoffs}:
                return False
            for ho_rec in observed_handoffs:
                item = inbox_by_id.get(ho_rec['message_id'])
                if item is None:
                    return False
                try:
                    live_ho = self._verify_handoff_input(item.get('input', {}), state)
                    if live_ho['envelope']['envelope_sha256'] != ho_rec['envelope']['envelope_sha256']:
                        return False
                except Exception:
                    return False
            return True
        return self._host(check)

    def consumption_stage(self, attempt_id, message_id):
        """Return COL03 4-stage progression (Durable -> Routed -> Consumed -> Accepted) from real events."""
        def inspect():
            events = self.read_events(attempt_id)
            queued = next(
                (e for e in events if e.get('kind') == 'input_queued' and e.get('message_id') == message_id),
                None,
            )
            durable = queued is not None
            delivery_id = queued.get('delivery_id') if queued else None
            missed = any(
                e.get('kind') == 'input_missed'
                and (e.get('message_id') == message_id or (delivery_id and e.get('delivery_id') == delivery_id))
                for e in events
            )
            routed = durable and not missed
            observed_traces = {e.get('request_trace_id') for e in events if e.get('kind') == 'step_observed' and e.get('request_trace_id')}
            matching_req = None
            consumed_req = None
            for ev in events:
                if ev.get('kind') != 'request_included':
                    continue
                dids = set(ev.get('delivery_ids') or ())
                ho_mids = {h.get('message_id') for h in (ev.get('handoff_envelopes') or ()) if isinstance(h, dict)}
                cap_mids = {c.get('message_id') for c in (ev.get('capsule_envelopes') or ()) if isinstance(c, dict)}
                rt_mids = {r.get('message_id') for r in (ev.get('routine_envelopes') or ()) if isinstance(r, dict)}
                if (delivery_id and delivery_id in dids) or message_id in (ho_mids | cap_mids | rt_mids):
                    matching_req = ev
                    if ev.get('request_trace_id') in observed_traces:
                        consumed_req = ev
            step_ev = next(
                (e for e in events if e.get('kind') == 'step_observed' and consumed_req and e.get('request_trace_id') == consumed_req.get('request_trace_id')),
                None,
            )
            consumed = bool(consumed_req is not None and step_ev is not None)
            finished_ev = next(
                (e for e in reversed(events) if e.get('kind') == 'execution_finished' and e.get('receipt_id') and e.get('result_ref')),
                None,
            )
            acceptance_ev = next(
                (e for e in reversed(events) if e.get('kind') == 'handoff_accepted' and e.get('message_id') == message_id),
                None,
            )
            accepted = False
            acceptance_proof = None
            if consumed and acceptance_ev is not None:
                accepted = True
                acceptance_proof = acceptance_ev.get('acceptance_proof') or {
                    'event_id': acceptance_ev.get('event_id'),
                    'request_trace_id': consumed_req.get('request_trace_id'),
                    'result_ref': acceptance_ev.get('result_ref'),
                }
            elif consumed and finished_ev is not None:
                store = getattr(self.runtime, 'store', None)
                if store is not None:
                    res = next(
                        (r for r in store.all('results')
                         if r.get('attempt_id') == attempt_id
                         and r.get('receipt_id') == finished_ev.get('receipt_id')
                         and r.get('valid') is True and r.get('verified') is True),
                        None,
                    )
                    if res is not None:
                        accepted = True
                        acceptance_proof = {
                            'result_id': res.get('result_id'),
                            'result_ref': res.get('result_ref'),
                            'receipt_id': res.get('receipt_id'),
                            'request_trace_id': consumed_req.get('request_trace_id'),
                            'capsule_sha256': res.get('capsule_sha256'),
                        }
            stage = (
                'Accepted' if accepted
                else 'Consumed' if consumed
                else 'Routed' if routed
                else 'Durable' if durable
                else 'PENDING'
            )
            return {
                'stage': stage,
                'durable': durable,
                'routed': routed,
                'consumed': consumed,
                'accepted': accepted,
                'message_id': message_id,
                'delivery_id': delivery_id,
                'request_included': matching_req is not None,
                'step_observed': step_ev is not None,
                'request_trace_id': (consumed_req or matching_req or {}).get('request_trace_id'),
                'acceptance_proof': acceptance_proof,
                'delivery_receipt': {
                    'delivery_id': delivery_id,
                    'evidence_ref': queued.get('evidence_ref') if queued else None,
                    'missed': missed,
                },
            }
        return self._host(inspect)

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
