"""Single root for actual UI26 composition on an existing Core authority.

In-process mode reuses CoreServiceHost.store; it never opens a lab business DB.
All native providers, session verification and configuration are host inputs.
"""
from pathlib import Path

from server.app import App
from server.auth.host import HostSessions
from server.shared.transport import ApiError


class PrivilegedClient:
    """In-process equivalent of the owner socket for a trusted root only."""
    def __init__(self, core_host):
        self.host = core_host

    def call(self, operation, request=None):
        return self.host.call(operation, request or {}, privileged=True)


def _bind_finance_approval_actions(service, approval_actions):
    """Compose an explicit host-owned admitter into an existing Core adapter."""
    if approval_actions is None:
        return service
    from server.features.enterprise_finance.feature import HostFinance
    if not isinstance(service, HostFinance) or not callable(getattr(approval_actions, 'admit', None)):
        raise ValueError('finance_approval_host_binding_required')
    return HostFinance(service.host_call, service.selector_for_auth, approval_actions=approval_actions)


def create_application(core_host, *, root, identity_for, verify_session,
                       native_for, selectors, target_role=None,
                       native_session_stores=None, profile_config=None,
                       preference_profiles=None, memory_grants=(),
                       genui_capability_provider=None, services=None, finance_approval_actions=None, **ports):
    from deploy.mimi_cli.ui26_host import compose, MemoryPort, NativeSessionOwnership
    from server.features.mimi_today_brief.adapter import BoundCoreTools
    from server.features.mimi_memory.feature import MemoryBackend
    from server.features.preferences.core_client import CorePreferences
    app = App(root=Path(root), fixture=False)
    profiles = None
    if profile_config is not None:
        if native_session_stores is not None:
            raise ValueError('profile_mode_forbids_native_session_stores')
        from server.shared.profiles_host import ProfilesHost
        profiles = ProfilesHost(core_host, selectors=selectors, identity_for=identity_for, **profile_config)
        if any(not callable(getattr(service, 'capture_route_fence', None)) for service in profiles.services.values()):
            raise ValueError('profile_gu_authority_fence_required')
        native_for = profiles.native_for
        app.services['mimi_profiles'] = profiles
    ownership = NativeSessionOwnership(native_session_stores) if native_session_stores else None
    selector_scopes = {}
    for scope, selector in selectors.items():
        if selector in selector_scopes and selector_scopes[selector] != scope:
            raise ValueError('selector_must_have_one_trusted_scope')
        selector_scopes[selector] = scope
    def resolve_identity(selector):
        facts = identity_for(selector)
        if not facts or selector_scopes.get(selector) != (facts.get('principal'), facts.get('profile')):
            return None
        if profiles is not None and facts.get('authenticated') is True:
            facts = {**facts, 'allowed_sessions': profiles.bindings(facts)['allowed_sessions']}
        if ownership is not None and facts.get('authenticated') is True:
            facts = {**facts, 'allowed_sessions': list(dict.fromkeys([
                *(facts.get('allowed_sessions') or []), *ownership.sessions(facts),
            ]))}
        groups = app.services.get('groups', {}).get('core')
        if facts.get('authenticated') is True and groups is not None:
            # U02 owns durable group/side session mappings. Project only this
            # principal/profile's active Core mappings into the shared U07 facts
            # consumed by U01/U13/U26; never grant browser-supplied session IDs.
            owned = groups.call('list', {}, facts)
            facts = {**facts, 'allowed_sessions': list(dict.fromkeys([
                *(facts.get('allowed_sessions') or []), *(item['session_id'] for item in owned),
            ]))}
        return facts
    def current_identity(selector):
        facts = None
        try:
            facts = resolve_identity(selector)
            return facts
        finally:
            repository = app.services.get('gu_renderer')
            scope = selector_scopes.get(selector)
            if repository is not None and scope is not None:
                repository.retain_identity(*scope, facts)
    current = HostSessions(verify_session, current_identity)
    # Deferred lookup invokes the SAME U01 sender after feature registration.
    def u01_request(method, path, body=None, *, identity):
        sender = app.services.get('u01_authenticated_request')
        if sender is None:
            raise ApiError(503, 'U01_UNAVAILABLE', 'Native U01 sender is not registered')
        return sender(method, path, body, identity=identity)
    app.services.update(compose(core_host, lab_root=root, identity_for=current_identity,
        native_for=native_for, u01_request=u01_request,
        preference_profiles=preference_profiles, **ports))
    if profiles is not None:
        repository = app.services.get('gu_renderer')
        if repository is None or not hasattr(repository, 'authority_fence'):
            raise ValueError('profile_gu_authority_fence_required')
        repository.authority_fence = profiles.capture_authority
    app.services['connections_auth'] = current
    # Host-only resolver for native callbacks: use the same current native/Core
    # scope as browser admission, including revocable group/side mappings.
    app.services['ui26.identity_for'] = current_identity
    app.services['ui26.core_tools'] = BoundCoreTools(app.services['ui26.tool_contexts'])
    client = PrivilegedClient(core_host)
    # U08's exact client is principal-keyed, with profiles verified by the host.
    # Refuse ambiguous mappings instead of selecting one profile silently.
    principal_selectors = {}
    for (principal, profile), selector in selectors.items():
        if principal in principal_selectors and principal_selectors[principal] != selector:
            raise ValueError('preferences_requires_one_trusted_profile_per_principal')
        principal_selectors[principal] = selector
    app.services['preferences'] = CorePreferences(client, principal_selectors)
    app.services['mimi_memory'] = MemoryBackend(MemoryPort(core_host), memory_grants)
    if genui_capability_provider is not None:
        app.services['genui_capability_provider'] = genui_capability_provider
    config = dict(target_role or {})
    native_binding_for = config.pop('native_invocation_binding_for', None)
    native_audience = config.pop('native_invocation_audience', None)
    if native_binding_for is None and native_audience is not None:
        current_tool_bindings = ports.get('tool_bindings', {})
        native_binding_for = lambda facts: current_tool_bindings[(facts['principal'],facts['profile'])]
    def bound_native(auth):
        client = native_for(auth)
        if native_binding_for is None:return client
        # Re-resolve current authenticated host identity, never browser fields.
        if auth.get('authenticated') is not True:raise ApiError(403,'INVOCATION_DENIED','Authenticated host binding required')
        selector=selectors.get((auth['principal'],auth['profile']))
        facts=current_identity(selector)
        if not facts or facts.get('authenticated') is not True or (facts.get('principal'),facts.get('profile'))!=(auth['principal'],auth['profile']):
            raise ApiError(403,'INVOCATION_DENIED','Current host identity changed')
        try:
            authority,reference=native_binding_for(facts)
            identity=authority.identity(reference)
        except Exception as exc:
            raise ApiError(403,'INVOCATION_DENIED','Current invocation binding unavailable') from exc
        if (identity.principal,identity.profile)!=(facts['principal'],facts['profile']):
            raise ApiError(403,'INVOCATION_DENIED','Current invocation binding mismatch')
        return client.with_invocation(reference,native_audience)
    config['hermes_for'] = bound_native
    # U01 alone parses native events; publish them to the same repository and
    # current trusted identity whose native-history verifier authorizes controls.
    if 'observe_session_event' in config:
        raise ValueError('duplicate_native_session_observer')
    def observe(event, *, identity):
        if profiles is None:
            return app.services['gu_renderer'].observe(event, identity=identity)
        facts = current_identity(selectors.get((identity.get('principal'), identity.get('profile'))))
        if not facts or not facts.get('authenticated'):
            raise ApiError(401, 'AUTH_REQUIRED', 'Current identity required')
        profiles.observe(event, identity=facts)
        facts = current_identity(selectors.get((identity.get('principal'), identity.get('profile'))))
        app.services['gu_renderer'].observe(event, identity=facts)
    config['observe_session_event'] = observe
    if profiles is not None:
        config['create_session'] = profiles.create_session
    if ownership is not None:
        if 'grant_session' in config:
            raise ValueError('duplicate_native_session_ownership')
        config['grant_session'] = ownership.grant_session
    from server.features.groups.feature import authorize_session
    def authorize(auth, sid):
        if profiles is None:
            return authorize_session(app, auth, sid)
        fresh = current_identity(selectors.get((auth.get('principal'), auth.get('profile'))))
        return bool(fresh and fresh.get('authenticated') and authorize_session(app, fresh, sid))
    config['authorize_session'] = authorize
    if 'registry' not in config and app.services.get('org_formal'):
        from server.features.org_formal.registry import RegistryReader
        registry = app.services['org_formal']
        config['registry'] = lambda: RegistryReader(registry['registry_path'],
            source_kind=registry['source_kind'], source_id=registry['source_id']).read()
    app.services['target_role'] = config
    from server.features.target_role.feature import ChatService
    app.services['gu_renderer'].message_source = NativeMessageSource(ChatService(config, app))
    for name, value in (services or {}).items():
        if name in app.services:
            raise ValueError('duplicate_host_service:' + name)
        app.services[name] = value
    if 'plugin_gateway' in app.services and 'plugins_auth' not in app.services:
        app.services['plugins_auth'] = current
    if ('personal_migration' in app.services or 'plugin_gateway' in app.services) and 'migration_auth' not in app.services:
        app.services['migration_auth'] = current
    if finance_approval_actions is not None:
        app.services['enterprise_finance'] = _bind_finance_approval_actions(app.services.get('enterprise_finance'), finance_approval_actions)
    # Fixed paired validator, never a browser-supplied flag or IPC selector.
    repository = app.services['gu_renderer']
    try:
        catalog = repository.renderer.call({'operation': 'catalog'})
        absolute = catalog.get('capabilities', {}).get('absoluteChecklist') is True
    except ValueError:
        absolute = False
    app.services['genui_control_capabilities'] = {'absoluteChecklist': absolute}
    app.register_features()
    # HTTP JSON capacity includes base64 expansion of the actual Core policy.
    materials = app.services.get('attachments')
    if materials is not None:
        app.max_body_bytes = max(app.max_body_bytes,
            4 * ((materials.max_bytes + 2) // 3) + 1024 * 1024)
    return app


class NativeMessageSource:
    """Read saved U01 identity links and their exact run, without observation recursion."""
    def __init__(self, service):
        self.service = service

    def __call__(self, identity, session_id, message_id):
        from server.app import Request
        request = Request('GET', '/', {}, {}, None, auth=identity)
        history = self.service.history(request, session_id)
        effective = history.get('session_id')
        if effective != session_id:
            return [] if message_id is None else None
        results = []
        for row in history.get('data', []):
            if message_id is not None and str(row.get('id')) != str(message_id):
                continue
            link = row.get('native_message_identity')
            if (row.get('role') != 'assistant' or row.get('display_kind') == 'hidden'
                    or not isinstance(link, dict) or link.get('native_identity') != 'verified'
                    or link.get('role') != 'assistant' or str(link.get('message_id')) != str(row.get('id'))
                    or link.get('session_id') != effective or not isinstance(row.get('content'), str)
                    or not all(isinstance(link.get(k), str) and link[k]
                               for k in ('origin_session_id', 'run_id', 'stream_message_id'))):
                continue
            try:
                run = self.service.run(request, session_id, link['run_id'])
            except ApiError as error:
                # Native /v1/runs is process-local. The saved_identity producer
                # durably binds its terminal status to this exact saved row/run.
                # Only a precise missing-run response permits that saved proof.
                if error.status != 404 or error.code not in ('run_not_found', 'RUN_NOT_FOUND'):
                    raise
                run = dict(run_id=link['run_id'], session_id=effective, status=link.get('run_status'))
            if (run.get('run_id', run.get('id')) != link['run_id']
                    or run.get('session_id') != effective
                    or run.get('status') not in ('completed', 'failed', 'cancelled')
                    or link.get('run_status') != run.get('status')):
                continue
            results.append(dict(origin_session_id=link['origin_session_id'], session_id=effective,
                message_id=str(row['id']), stream_message_id=link['stream_message_id'], run_id=link['run_id'],
                content=row['content'], final_received=True, terminal=run['status'],
                failure=None if run['status'] == 'completed' else run['status'], native_identity='verified'))
        return results if message_id is None else (results[0] if len(results) == 1 else None)
