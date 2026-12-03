"""mount-v1 groups registration and trusted U01 admission port."""
from contextvars import ContextVar
from server.shared.transport import ApiError
from .adapter import GroupsAdapter, NativeSessions, NativeClientTransport, _raise

_admission = ContextVar('ui26_group_admission', default=None)


def adapter_for(app, identity=None):
    config = app.services.get('groups') or {}
    core = config.get('core')
    if core is None or not callable(getattr(core, 'call', None)):
        raise ApiError(503, 'GROUPS_CORE_UNAVAILABLE', 'Host Core GroupsService is not bound')
    def seats(identity):
        # Reuse U15's actual registry parser; paths/source identity are host-only.
        cfg = app.services.get('org_formal') or {}
        if not cfg.get('registry_path'):
            raise ApiError(503, 'REGISTRY_UNAVAILABLE', 'Formal registry is not configured')
        from server.features.org_formal.registry import RegistryReader
        return RegistryReader(cfg['registry_path'], source_kind=cfg.get('source_kind'), source_id=cfg.get('source_id')).read()
    sessions=config.get('sessions')
    if sessions is None:
        chat=app.services.get('target_role_adapter')
        if chat is not None and identity is not None:
            dispatcher=chat.config.get('dispatcher')
            projector=(lambda result:dispatcher.project_history(identity,result)) if dispatcher else None
            profiles = app.services.get('mimi_profiles')
            if profiles is not None:
                from server.shared.profiles_host import GroupProfileSessions
                sessions = GroupProfileSessions(profiles, core, identity, projector)
            else:
                sessions=NativeSessions(NativeClientTransport(lambda:chat.client(identity)),projector)
        else:
            sessions=NativeSessions(app.transport)
    return GroupsAdapter(core, sessions, config.get('seats') or seats)


def trusted_identity(request):
    identity = request.auth
    if not identity.get('authenticated') or not identity.get('principal') or not identity.get('profile'):
        raise ApiError(401, 'AUTH_REQUIRED', 'Trusted principal and profile required, including fixture tests')
    return identity


def authorize_session(app, identity, session_id):
    """I0 binds this to U01 authorize_session; Core-owned mappings authorize new IDs.

    During an already admitted synchronous callback, avoid re-entering Store's
    non-reentrant writer lock when U01 checks the SAME session a second time.
    ContextVar is host-only, scoped to this principal/profile/session and reset
    even when native admission fails. It is never an independent permission token.
    """
    if not identity.get('authenticated') or not identity.get('principal') or not identity.get('profile'):
        return False
    if _admission.get() == (identity['principal'],identity['profile'],session_id):
        return True
    if session_id in (identity.get('allowed_sessions') or []):
        return True
    config=app.services.get('groups') or {}
    core=config.get('core')
    if core is None:
        return False
    try:
        core.call('session_access',{'session_id':session_id},identity)
        return True
    except Exception as error:
        if getattr(error,'status',None) in (401,403,404,410):
            return False
        _raise(error)


def group_for_session(app, identity, session_id):
    """Trusted reverse lookup: omission of browser group_id cannot bypass policy."""
    core=(app.services.get('groups') or {}).get('core')
    if core is None:
        return None  # standalone U01 main/seat-only host has no group domain
    try:
        item=core.call('session_binding',{'session_id':session_id},identity)
    except Exception as error:
        _raise(error)
    return item if item and item['kind']=='group' else None


def dispatch_group(app, payload, identity, admit):
    """Export consumed by U01 server send: no separate fake authorize/send gap."""
    def admitted(route):
        token=_admission.set((identity['principal'],identity['profile'],route['session_id']))
        try:
            return admit(route)
        finally:
            _admission.reset(token)
    return adapter_for(app,identity).dispatch_group(payload, identity, admitted)


def register(app):
    @app.route('GET', '/api/features/groups/items')
    def items(request):
        identity=trusted_identity(request)
        return adapter_for(app,identity).list(identity)

    @app.route('POST', '/api/features/groups/items')
    def create(request):
        identity=trusted_identity(request)
        return 201, adapter_for(app,identity).create(request.json, identity, 'group')

    @app.route('POST', '/api/features/groups/sides')
    def side(request):
        identity=trusted_identity(request)
        return 201, adapter_for(app,identity).create(request.json, identity, 'side')

    @app.route('PATCH', '/api/features/groups/items/<resource_id>')
    def update(request):
        identity=trusted_identity(request)
        return adapter_for(app,identity).update(request.params['resource_id'], request.json, identity)

    @app.route('DELETE', '/api/features/groups/items/<resource_id>')
    def delete(request):
        identity=trusted_identity(request)
        return adapter_for(app,identity).delete(request.params['resource_id'], request.json, identity)

    @app.route('GET', '/api/features/groups/items/<resource_id>/messages')
    def messages(request):
        identity=trusted_identity(request)
        return adapter_for(app,identity).messages(request.params['resource_id'], identity)

    def collab_hub():
        hub = app.services.get('workshop_collaboration')
        if hub is None:
            control = app.services.get('workshop_control')
            hub = getattr(control, 'collaboration', None)
        if hub is None:
            raise ApiError(503, 'COLLABORATION_UNAVAILABLE', 'Workshop collaboration hub is not configured')
        return hub

    def call_hub(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ApiError:
            raise
        except Exception as error:
            if hasattr(error, 'status') and hasattr(error, 'code'):
                raise ApiError(error.status, error.code, str(error), getattr(error, 'details', None)) from error
            raise

    @app.route('GET', '/api/features/groups/items/<resource_id>/collab')
    def group_collab(request):
        identity = trusted_identity(request)
        item = adapter_for(app, identity).call('get', {'resource_id': request.params['resource_id']}, identity)
        hub = collab_hub()
        hub.register_group(
            identity,
            group_id=item['resource_id'],
            session_id=item['session_id'],
            name=item['name'],
            members=item.get('members') or (),
        )
        return call_hub(hub.inbox, identity, group_id=item['resource_id'])

    @app.route('PATCH', '/api/features/groups/items/<resource_id>/flags')
    def group_flags(request):
        identity = trusted_identity(request)
        body = request.json
        allowed = {'muted', 'dnd', 'stop_forwarding', 'reply_in_group_only', 'hop_budget'}
        if not isinstance(body, dict) or set(body) - allowed or not body:
            raise ApiError(400, 'INVALID_INPUT', 'Expected group collaboration flag fields')
        item = adapter_for(app, identity).call('get', {'resource_id': request.params['resource_id']}, identity)
        hub = collab_hub()
        hub.register_group(
            identity,
            group_id=item['resource_id'],
            session_id=item['session_id'],
            name=item['name'],
            members=item.get('members') or (),
        )
        return call_hub(hub.set_flags, identity, group_id=item['resource_id'], **body)

    @app.route('POST', '/api/features/groups/items/<resource_id>/discuss')
    def group_discuss(request):
        identity = trusted_identity(request)
        body = request.json
        allowed = {'text', 'sender_seat', 'mentions', 'reply_to', 'attachments', 'idempotency_key', 'kind', 'takeover_window_id', 'causality_chain', 'allow_everyone', 'window_id'}
        if not isinstance(body, dict) or set(body) - allowed:
            raise ApiError(400, 'INVALID_INPUT', 'Unexpected group discussion fields')
        item = adapter_for(app, identity).call('get', {'resource_id': request.params['resource_id']}, identity)
        if item.get('state') != 'active':
            raise ApiError(410, 'GROUP_UNAVAILABLE', 'Resource is not active')
        hub = collab_hub()
        hub.register_group(
            identity,
            group_id=item['resource_id'],
            session_id=item['session_id'],
            name=item['name'],
            members=item.get('members') or (),
        )
        return call_hub(
            hub.discuss,
            identity,
            group_id=item['resource_id'],
            session_id=item['session_id'],
            **body,
        )

    @app.route('POST', '/api/features/groups/handoffs')
    def send_handoff(request):
        identity = trusted_identity(request)
        body = request.json
        allowed = {
            'source_session_id', 'target_session_id', 'grant_ref', 'message_id',
            'source_group_id', 'target_group_id', 'source_window_id', 'target_window_id',
            'source_seat_id', 'target_seat_id', 'task_id', 'attempt_id', 'revision',
            'causality_chain', 'hop_budget', 'body', 'summary', 'reply_to', 'mentions',
            'attachments', 'capsule_refs', 'idempotency_key', 'requires_formal_task', 'steer', 'kind',
        }
        if not isinstance(body, dict) or set(body) - allowed:
            raise ApiError(400, 'INVALID_INPUT', 'Unexpected handoff fields')
        for sid_key in ('source_session_id', 'target_session_id'):
            sid = body.get(sid_key)
            if not isinstance(sid, str) or not sid or not authorize_session(app, identity, sid):
                raise ApiError(403, 'SESSION_FORBIDDEN', f'{sid_key} is not authorized')
        for gid_key in ('source_group_id', 'target_group_id'):
            if body.get(gid_key) is not None:
                adapter_for(app, identity).call('get', {'resource_id': body[gid_key]}, identity)
        return 201, call_hub(collab_hub().send_handoff, identity, **body)

    @app.route('GET', '/api/features/groups/handoffs')
    def list_handoffs(request):
        identity = trusted_identity(request)
        session_id = (request.query.get('session_id') or [None])[0]
        group_id = (request.query.get('group_id') or [None])[0]
        window_id = (request.query.get('window_id') or [None])[0]
        if session_id and not authorize_session(app, identity, session_id):
            raise ApiError(403, 'SESSION_FORBIDDEN', 'Session is not authorized')
        if group_id:
            adapter_for(app, identity).call('get', {'resource_id': group_id}, identity)
        return call_hub(collab_hub().inbox, identity, window_id=window_id, session_id=session_id, group_id=group_id)

    @app.route('POST', '/api/features/groups/handoffs/<delivery_id>/reconcile')
    def reconcile_handoff(request, ):
        identity = trusted_identity(request)
        return call_hub(collab_hub().reconcile_handoff, identity, delivery_id=request.params['delivery_id'])

    @app.route('POST', '/api/features/groups/handoffs/<delivery_id>/consume')
    def consume_handoff(request):
        identity = trusted_identity(request)
        body = request.json or {}
        if not isinstance(body, dict) or set(body) - {'request_trace_id', 'request_included', 'step_observed', 'proof'}:
            raise ApiError(400, 'INVALID_INPUT', 'Unexpected consumption proof fields')
        return call_hub(collab_hub().mark_consumed, identity, request.params['delivery_id'], **body)

    @app.route('POST', '/api/features/groups/handoffs/<delivery_id>/accept')
    def accept_handoff(request):
        identity = trusted_identity(request)
        body = request.json or {}
        if not isinstance(body, dict) or set(body) - {'result_ref', 'acceptance_proof'}:
            raise ApiError(400, 'INVALID_INPUT', 'Unexpected acceptance proof fields')
        return call_hub(collab_hub().mark_accepted, identity, request.params['delivery_id'], **body)

    @app.route('POST', '/api/features/groups/handoffs/revise')
    def revise_handoff_requirement(request):
        identity = trusted_identity(request)
        body = request.json or {}
        if not isinstance(body, dict) or set(body) - {'source_session_id', 'new_revision', 'task_id', 'source_group_id', 'reason'}:
            raise ApiError(400, 'INVALID_INPUT', 'Unexpected revision fields')
        sid = body.get('source_session_id')
        if not isinstance(sid, str) or not sid or not authorize_session(app, identity, sid):
            raise ApiError(403, 'SESSION_FORBIDDEN', 'source_session_id is not authorized')
        return call_hub(collab_hub().revise_requirement, identity, **body)

    @app.route('POST', '/api/features/groups/handoffs/revoke')
    def revoke_handoff_grant(request):
        identity = trusted_identity(request)
        body = request.json or {}
        if not isinstance(body, dict) or set(body) - {'grant_id', 'reason'}:
            raise ApiError(400, 'INVALID_INPUT', 'Unexpected revoke fields')
        return call_hub(collab_hub().revoke_grant, identity, **body)
