"""Hermes 0.21.4 API trust bridge, installed on the default multiplex listener.

The API executor does not copy request ContextVars. Keep an authenticated binding
only for the duration of the HTTP handler, indexed by the native session fingerprint.
Desk sends a fresh system nonce per call, so fingerprints cannot alias concurrent
requests or revive a past delegation. Nothing is inferred from ambient env or text.
"""
import ipaddress
import threading

_bindings = {}
_lock = threading.Lock()


def current_identity():
    from gateway import session_context
    if not session_context.session_context_engaged():
        raise ValueError('authenticated_api_request_required')
    values = {}
    for suffix in ('ID', 'PROFILE', 'PLATFORM'):
        values[suffix] = session_context._VAR_MAP['HERMES_SESSION_' + suffix].get()
    if values['PROFILE'] != 'frugal' or values['PLATFORM'] != 'api_server':
        raise ValueError('authenticated_api_request_required')
    with _lock:
        who = _bindings.get(values['ID'])
        if who is None:
            raise ValueError('authenticated_api_request_required')
        return dict(who)


def install(native, adapter):
    """Documented register_platform_handler factory; adapter is read-only."""
    from aiohttp import web
    from gateway.platforms.api_server import _api_request_profile, _derive_chat_session_id

    @web.middleware
    async def admit(request, handler):
        if _api_request_profile.get() != 'frugal':
            return await handler(request)
        # Platform callbacks/shared ingress keep their own native verifiers.
        tail = request.path.removeprefix('/p/frugal')
        if tail.startswith('/api/platforms/') or not tail.startswith(('/api/', '/v1/')):
            return await handler(request)
        # No other API surface may mint a trusted travel turn (runs, resume, etc.).
        if request.method != 'POST' or request.path not in (
                '/p/frugal/v1/chat/completions', '/v1/chat/completions'):
            return web.json_response({'error': {'code': 'desk_chat_endpoint_required'}}, status=403)
        denied = adapter._check_auth(request)
        if denied is not None:
            return denied
        try:
            from agent.secret_scope import get_secret
            from .mcp_server import validate_session
            peer = request.transport.get_extra_info('peername') if request.transport else None
            if not isinstance(peer, (tuple, list)) or not peer or not ipaddress.ip_address(peer[0]).is_loopback:
                raise ValueError('loopback_required')
            # Never allow caller-supplied continuation/history to borrow this turn.
            if request.headers.get('X-Hermes-Session-Id') or request.headers.get('X-Hermes-Session-Key'):
                raise ValueError('fresh_request_required')
            body = await request.json()
            if body.get('stream') is not False:
                raise ValueError('synchronous_request_required')
            source = validate_session(body['metadata']['mimi_desk_source'])
            owner = get_secret('ASSISTHUB_WECOM_OWNER_USERID')
            if not owner or source['user_id'] != owner:
                raise ValueError('owner_required')
            messages = body['messages']
            if (not isinstance(messages, list) or len(messages) != 2 or
                    messages[0].get('role') != 'system' or messages[1].get('role') != 'user' or
                    not isinstance(messages[0].get('content'), str) or
                    not messages[0]['content'].startswith('Desk delegation request: ') or
                    not isinstance(messages[1].get('content'), str) or not messages[1]['content'].strip()):
                raise ValueError('desk_request_required')
            sid = _derive_chat_session_id(messages[0]['content'], messages[1]['content'])
            # A source turn may delegate several tasks. The client supplies a
            # fresh nonce in the system prompt for each call; bind Core's turn
            # to that native session fingerprint as well as the source message.
            who = dict(sender_id=source['user_id'], chat_id=source['chat_id'],
                       message_id=f"{source['message_id']}:{sid}")
        except (ValueError, TypeError, KeyError, AttributeError):
            return web.json_response({'error': {'code': 'trusted_desk_request_required'}}, status=403)
        with _lock:
            if sid in _bindings:
                return web.json_response({'error': {'code': 'delegation_in_progress'}}, status=409)
            _bindings[sid] = who
        try:
            return await handler(request)
        finally:
            with _lock:
                _bindings.pop(sid, None)

    native.middlewares.append(admit)
