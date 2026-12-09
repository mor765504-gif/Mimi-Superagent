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
