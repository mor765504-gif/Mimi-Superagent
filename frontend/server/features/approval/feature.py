"""U11 host routes. The injected Core authority owns approval state and effects."""
import hashlib
import hmac
import json
import re

from server.auth.host import HostSessions
from server.shared.transport import ApiError

PREFIX = '/api/features/approval/items'
_FIELDS = ('session_id', 'run_id', 'request_id', 'request_key', 'expected_version')
_BINDING_FIELDS = {'body_hash', 'expected_generation'}
_STOP_KEY_PREFIX = 'approval-stop:'
_STOP_STATES = {'stop_requested', 'stopping', 'stop_unknown', 'cancelled', 'completed', 'failed', 'interrupted'}
_MESSAGES = {
    'APPROVAL_NOT_FOUND': 'This approval is no longer available.',
    'VERSION_CONFLICT': 'This approval changed. Refresh it and review the action again.',
    'APPROVAL_RESOLVED': 'This approval has already been decided.',
    'REQUEST_KEY_CONFLICT': 'This request conflicts with a previous action. Refresh the approval.',
    'NATIVE_OUTCOME_UNKNOWN': 'The result could not be confirmed. Refresh the approval before taking further action.',
    'CHOICE_FORBIDDEN': 'This choice is unavailable for the approval.',
    'GENERATION_CONFLICT': 'The permissions for this approval changed. Refresh it before continuing.',
    'TARGET_MISMATCH': 'This request does not match the original approval.',
}
_STATUS_MESSAGES = {
    400: 'The approval request is incomplete or invalid. Refresh the approval.',
    401: 'Sign in to review this approval.',
    403: 'You do not have permission to make this approval decision.',
    404: 'This approval is no longer available.',
    409: 'This approval changed. Refresh it and review the action again.',
}


def _user_identity(app, request, auth):
    # The shared host projects principal/profile and discards other fields.
    # Recover actor from the verified selector, never from POST JSON or headers.
    provider = app.auth_provider
    if app.remote_config.enabled and app._extract_remote_token(request.headers) is not None:
        resolver = app.services.get('remote_identity_for')
        legacy_resolver = app.services.get('remote_principal')
        facts = resolver(auth['principal'], auth['profile']) if resolver else (
            legacy_resolver(None) if legacy_resolver else auth
        )
    elif isinstance(provider, HostSessions):
        selector = provider.verify_session(request)
        facts = provider.identity_for(selector) if selector is not None else None
    else:
        facts = provider(request) if provider else auth
    if (not isinstance(facts, dict) or facts.get('authenticated') is not True
            or (facts.get('principal'), facts.get('profile')) != (auth['principal'], auth['profile'])
            or auth.get('actor', 'user') != 'user' or facts.get('actor', 'user') != 'user'):
        raise ApiError(403, 'USER_REQUIRED', 'Only a signed-in user can decide, revoke, or stop an approval.')
    identity = {**auth, 'actor': 'user'}
    if 'allowed_sessions' in facts:
        identity['allowed_sessions'] = [
            session for session in auth.get('allowed_sessions', [])
            if session in (facts['allowed_sessions'] or ())
        ]
    if 'generation' in facts:
        identity['generation'] = facts['generation']
    return identity


def _body_hash(operation, payload):
    # Fixed array ordering keeps the browser and host byte representation identical.
    fields = [operation, payload['approval_id'], *(payload[name] for name in _FIELDS),
              payload['expected_generation'], payload.get('choice')]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def _validate(operation, payload):
    allowed = set(_FIELDS) | _BINDING_FIELDS | {'approval_id'}
    if operation == 'decision':
        allowed.add('choice')
    if set(payload) - allowed:
        raise ApiError(400, 'INVALID_FIELDS', 'This approval request contains unsupported fields.')
    if (any(not isinstance(payload.get(name), str) or not payload[name].strip() for name in _FIELDS[:-1])
            or len(payload['request_key']) > 200 or payload['request_key'].startswith(_STOP_KEY_PREFIX)
            or type(payload.get('expected_version')) is not int
            or (operation == 'decision' and not isinstance(payload.get('choice'), str))):
        raise ApiError(400, 'REQUEST_IDENTITY_REQUIRED', 'Refresh the approval before trying again.')
    if not (_BINDING_FIELDS & payload.keys()):
        # The route binds legacy callers from the trusted approval row below.
        return False
    body_hash = payload.get('body_hash')
    generation = payload.get('expected_generation')
    if ('expected_generation' not in payload or (generation is not None and (type(generation) is not int or generation < 0))
            or not isinstance(body_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', body_hash)):
        raise ApiError(400, 'INVALID_BINDING', 'Refresh the approval before trying again.')
    try:
        matches = hmac.compare_digest(body_hash, _body_hash(operation, payload))
    except UnicodeEncodeError:
        matches = False
    if not matches:
        raise ApiError(409, 'BODY_HASH_MISMATCH', 'The approval request changed. Refresh it and review the action again.')
    return True


def _read_target(service, payload, identity):
    read = getattr(service, 'read', None)
    if callable(read):
        # Read the Core approval without polling the native run.
        item = read(payload['approval_id'], identity)
    else:
        item = service.call('read', {key: payload[key] for key in ('approval_id', 'session_id', 'run_id')}, identity)
    if any(item.get(name) != payload[name] for name in ('approval_id', 'session_id', 'run_id', 'request_id')):
        raise ApiError(403, 'TARGET_MISMATCH', 'This request does not match the original approval.')
    return item


def _stop(service, payload, identity, item):
    if item['status'] not in ('pending', 'authorized', 'cancelled'):
        if item.get('run_status') in _STOP_STATES:
            return item
        return service.call('stop', payload, identity)

    # Close just this approval through Core's durable undo gate before signalling
    # the original run. A grant can cover other actions and remains independently
    # revocable by the shared RevocationFence.
    close = {**payload, 'stop_intent': True}
    close['body_hash'] = _body_hash('undo', close)
    try:
        item = service.call('undo', close, identity)
    except Exception as error:
        if getattr(error, 'code', None) != 'NATIVE_OUTCOME_UNKNOWN':
            raise
        # The approval gate may have closed even if native denial did not ACK.
        item = _read_target(service, payload, identity)
        if item['status'] != 'cancelled':
            raise
    if item.get('run_status') in _STOP_STATES:
        return item
    stop_key = hashlib.sha256(payload['request_key'].encode('utf-8')).hexdigest()
    stop = {**payload, 'request_key': _STOP_KEY_PREFIX + stop_key, 'expected_version': item['version']}
    stop['body_hash'] = _body_hash('stop', stop)
    return service.call('stop', stop, identity)


def register(app):
    def invoke(request, operation):
        auth = request.auth or {}
        if auth.get('authenticated') is not True or not auth.get('principal') or not auth.get('profile'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Sign in to review approvals.')
        mutation = request.method != 'GET'
        if mutation:
            auth = _user_identity(app, request, auth)
            if not isinstance(request.json, dict) or 'approval_id' in request.json:
                raise ApiError(400, 'INVALID_BODY', 'This approval request is invalid.')
            payload = dict(request.json)
        else:
            payload = {}
            for name in ('session_id', 'run_id'):
                values = request.query.get(name, [])
                if len(values) > 1:
                    raise ApiError(400, 'AMBIGUOUS_TARGET', 'Select a single approval target.')
                if values:
                    payload[name] = values[0]
        if request.params.get('approval_id'):
            payload['approval_id'] = request.params['approval_id']
        session_id = payload.get('session_id')
        if not isinstance(session_id, str) or session_id not in auth.get('allowed_sessions', []):
            raise ApiError(403, 'SESSION_FORBIDDEN', 'You do not have access to approvals for this conversation.')
        if operation != 'list' and (not isinstance(payload.get('run_id'), str) or not payload['run_id']):
            raise ApiError(400, 'RUN_REQUIRED', 'Select the approval from its original run.')
        bound = mutation and _validate(operation, payload)
        service = app.services.get('approval')
        if service is None or not callable(getattr(service, 'call', None)):
            raise ApiError(503, 'APPROVAL_UNAVAILABLE', 'Approvals are temporarily unavailable.')
        try:
            if not mutation:
                return service.call(operation, payload, auth)
            item = _read_target(service, payload, auth)
            if payload['expected_version'] > item['version']:
                raise ApiError(409, 'VERSION_CONFLICT', _MESSAGES['VERSION_CONFLICT'])
            generation = item.get('generation')
            if generation is not None and (type(generation) is not int or generation < 0):
                raise ApiError(409, 'GENERATION_CONFLICT', _MESSAGES['GENERATION_CONFLICT'])
            if bound and payload['expected_generation'] != generation:
                raise ApiError(409, 'GENERATION_CONFLICT', _MESSAGES['GENERATION_CONFLICT'])
            legacy_payload = None
            if not bound:
                legacy_payload = payload
                payload = {**payload, 'expected_generation': generation}
                try:
                    payload['body_hash'] = _body_hash(operation, payload)
                except UnicodeEncodeError as error:
                    raise ApiError(400, 'INVALID_BODY', _STATUS_MESSAGES[400]) from error
            try:
                if operation == 'stop':
                    return _stop(service, payload, auth, item)
                return service.call(operation, payload, auth)
            except Exception as error:
                # Core's append-only key ledger already has an entry. Only an
                # exact retry of a legacy request can match the old fingerprint.
                if legacy_payload is None or getattr(error, 'code', None) != 'REQUEST_KEY_CONFLICT':
                    raise
                return service.call(operation, legacy_payload, auth)
        except Exception as error:
            status = getattr(error, 'status', 503)
            code = getattr(error, 'code', 'APPROVAL_UNAVAILABLE')
            message = _MESSAGES.get(code, _STATUS_MESSAGES.get(status, 'The approval result could not be confirmed. Refresh the approval.'))
            raise ApiError(status, code, message) from error

    @app.route('GET', PREFIX)
    def items(request):
        return invoke(request, 'list')

    @app.route('GET', PREFIX+'/<approval_id>')
    def item(request):
        return invoke(request, 'read')

    @app.route('POST', PREFIX+'/<approval_id>/decision')
    def decision(request):
        return invoke(request, 'decision')

    @app.route('POST', PREFIX+'/<approval_id>/undo')
    def undo(request):
        return invoke(request, 'undo')

    @app.route('POST', PREFIX+'/<approval_id>/stop')
    def stop(request):
        return invoke(request, 'stop')
