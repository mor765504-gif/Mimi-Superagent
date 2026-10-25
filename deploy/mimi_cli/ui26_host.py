"""UI26 root composition on an ALREADY owning CoreServiceHost/Store.

No database opener, environment discovery, background consumers, or credentials.
Every optional native port is explicitly supplied by the trusted root. Missing
ports remain unavailable; construction never substitutes sample business data.
"""
from datetime import datetime, timezone
from pathlib import Path
import json

from assisthub_core.service_host import ServiceRejected
from assisthub_core.tools.registry import ToolContext
from assisthub_core.store import open_reader


class SelectorDomain:
    """Host-only named domain dispatcher; identity is re-resolved per call."""
    def __init__(self, service, identity_for, operations):
        self.service, self.identity_for = service, identity_for
        self.operations = frozenset(operations)

    def __call__(self, request):
        if (not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'}
                or not isinstance(request['selector'], str) or not isinstance(request['args'], dict)
                or not isinstance(request['operation'], str) or request['operation'] not in self.operations):
            raise ServiceRejected('invalid_ui26_host_request')
        identity = self.identity_for(request['selector'])
        if not identity or identity.get('authenticated') is not True:
            raise ServiceRejected('ui26_identity_unavailable')
        return self.service.call(request['operation'], request['args'], identity)


class NativeTransport:
    """Adapt the existing authenticated native client, retaining method/body."""
    def __init__(self, client):
        self.client = client

    def request(self, service, path, method='GET', body=None, headers=None):
        if service != 'hermes' or headers:
            raise ValueError('only_host_bound_hermes_transport')
        return self.client.open(method, path, body)


class ScopedFeed:
    """Inject current U07 permissions before U06's real reader/cache executes.

    U06 caches by principal. Keep one original FeedService per trusted full scope
    so switching profiles cannot reuse another profile's source cache. A denied
    source is removed BEFORE snapshot, which clears U06's original stale cache.
    """
    def __init__(self, connections, providers):
        self.connections, self.providers = connections, providers
        self.services = {}
        import threading
        self.lock = threading.RLock()

    def snapshot(self, identity, query=''):
        from adapters.ai_daily.ui26_feed import FeedService
        from adapters.ui26_connections import ConnectionError
        if not identity or identity.get('authenticated') is not True:
            raise PermissionError('trusted_identity_required')
        scope = (identity.get('principal'), identity.get('profile'))
        with self.lock:
            selected = dict(self.providers.get(scope, {}))
            if 'bilibili' in selected:
                try:
                    self.connections.read_binding(identity, 'bilibili', permission='read')
                except ConnectionError:
                    selected.pop('bilibili')
            service = self.services.setdefault(scope, FeedService({}))
            service.providers = selected
            return service.snapshot(identity, query=query)

    def detail(self, identity, content_id):
        # Use U06's own projection/detail rules, with the same current gate.
        self.snapshot(identity)
        scope = (identity.get('principal'), identity.get('profile'))
        with self.lock:
            return self.services[scope].detail(identity, content_id)


class FeedSummary:
    def __init__(self, feed, states):
        self.feed, self.states = feed, states

    def read(self, identity):
        snapshot = self.feed.snapshot(identity)
        ids = [item['content_id'] for item in snapshot['items']]
        result = self.states.call('get_feed_states', {'content_ids': ids}, identity)
        known = bool(ids) or any(source.get('status') == 'ok' for source in snapshot['sources'])
        return dict(result, status=('ok' if ids else 'empty') if known else 'unavailable',
                    known=known, unread_count=result['unread_count'] if known else None,
                    as_of=snapshot['as_of'], sources=snapshot['sources'], scope='explicit_content_ids')


class MemoryPort:
    def __init__(self, host):
        self.host = host

    def memory(self, operation, args, *, selector):
        return self.host.call('memory', dict(selector=selector, operation=operation, args=args), privileged=True)


class NativeSessionOwnership:
    """Use the host's EXISTING profile-bound Hermes SessionDB, never a lab DB.

    Only U01's successful native create callback calls grant_session. Native
    user_id/profile_name persist the trusted binding; reads recheck native rows.
    U02 group/side mappings stay separate and revocable in their Core authority.
    """
    def __init__(self, stores):
        self.stores = dict(stores)

    def _store(self, identity):
        scope = (identity.get('principal'), identity.get('profile'))
        if identity.get('authenticated') is not True or scope not in self.stores:
            raise PermissionError('native_session_scope_unavailable')
        return self.stores[scope], scope

    def sessions(self, identity):
        db, (principal, profile) = self._store(identity)
        # Native read helper uses its existing connection/serialization policy.
        return [row['id'] for row in db._read_all(
            "SELECT id FROM sessions WHERE source='api_server' AND user_id=? AND profile_name=?",
            (principal, profile))]

    def grant_session(self, identity, session_id):
        db, (principal, profile) = self._store(identity)
        def bind(conn):
            row = conn.execute('SELECT source,user_id,profile_name FROM sessions WHERE id=?', (session_id,)).fetchone()
            if (row is None or row['source'] != 'api_server'
                    or row['user_id'] not in (None, principal)
                    or row['profile_name'] not in (None, profile)):
                raise PermissionError('native_session_ownership_conflict')
            conn.execute('UPDATE sessions SET user_id=?,profile_name=? WHERE id=?', (principal, profile, session_id))
        db._execute_write(bind)


class NativeMMHost:
    """Join U09/U10 to already provisioned native MM roots and host ports.

    bindings[principal,profile] has store, context_factory and grants. The host
    factory supplies current provider/processing/read authority and admits the
    stored attempt; this composition never initializes/reopens a recovery owner.
    """
    def __init__(self, registry_root, bindings):
        import hashlib
        from adapters.multimodal.production import MMJobStore
        from adapters.multimodal.ui26_asr import NativeASRExecutor, recovery_registry_factory
        self.bindings, roots = dict(bindings), {}
        self.executors = {}
        for scope, binding in self.bindings.items():
            owner = json.dumps(list(scope), ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            expected = Path(registry_root).absolute()/hashlib.sha256(owner.encode()).hexdigest()/'media'
            store = binding['store']
            if not isinstance(store, MMJobStore) or store.guard.root != expected or expected in roots:
                raise ValueError('mm_host_requires_exact_single_recovery_root')
            if store.guard.status().get('state') != 'READY':
                raise ValueError('mm_host_requires_existing_ready_recovery')
            roots[expected] = store
            factory = binding['context_factory']
            if not callable(factory) or not callable(binding['grants']):
                raise ValueError('mm_native_context_and_grants_required')
            def context(identity, row, *, scope=scope, binding=binding, owner=owner):
                from adapters.multimodal.production import MaterialRegistry
                actual = (identity.get('principal'), identity.get('profile'))
                if actual != scope:
                    raise PermissionError('mm_host_scope_mismatch')
                mm = binding['store']
                registry = MaterialRegistry(mm.guard.root, owner, recovery_guard=mm.guard)
                ctx = binding['context_factory'](identity, row)
                if ctx.get('job_store') is not mm or ctx.get('blob_root') != mm.guard.root:
                    raise ValueError('mm_context_recovery_owner_mismatch')
                supplied = ctx.get('material_registry')
                if supplied is not None and (supplied.root != registry.root or supplied.owner != owner
                        or supplied.state.guard is not mm.guard):
                    raise ValueError('mm_context_registry_mismatch')
                result = dict(ctx, material_registry=registry, resolve_blob=registry.resolve)
                for name in ('audio_profile', 'audio_source', 'audio_upload'):
                    result.setdefault(name, getattr(registry, name))
                return result
            self.executors[scope] = NativeASRExecutor(binding['grants'], context)
        self.registry_factory = recovery_registry_factory(lambda root: roots[root])

    def executor(self, row, identity, *, resume):
        scope = (identity.get('principal'), identity.get('profile'))
        if scope not in self.executors:
            raise PermissionError('mm_host_scope_unavailable')
        return self.executors[scope](row, identity, resume=resume)


def prepare_native_sources(root):
    """Compose exact U01/U05/U11 patches on an explicitly marked source copy.

    Validate every source before any write. No installed checkout is discovered.
    The caller supplies a disposable copy and the marker, never a production root.
    """
    from deploy.hermes import ui26_message_identity as identity
    from deploy.hermes import patch_hermes_memory_prompt as memory
    from deploy.hermes import patch_hermes_approval as approval
    root = Path(root).resolve()
    if not (root/'.ui26-isolated-native').is_file():
        raise ValueError('explicit_isolated_native_source_marker_required')
    paths = ('gateway/platforms/api_server.py', 'agent/turn_finalizer.py', 'agent/turn_context.py')
    planned = identity.patched_sources({path: (root/path).read_text() for path in paths})
    planned['agent/turn_context.py'] = memory.patched_source(planned['agent/turn_context.py'])
    for path, patch in (
        ('gateway/platforms/api_server_runs.py', approval.patch_native_runs_source),
        ('agent/tool_executor.py', approval.patch_native_executor_source),
        ('tools/approval_gateway_wait.py', approval.patch_native_waiter_source),
        ('tools/terminal_tool.py', approval.patch_native_terminal_source),
    ):
        planned[path] = patch((root/path).read_text())
    planned['ui26_message_identity.py'] = Path(identity.__file__).read_text()
    for path, source in planned.items():
        compile(source, path, 'exec')
    for path, source in planned.items():
        (root/path).write_text(source)
    return tuple(planned)


def compose(core_host, *, lab_root, identity_for, native_for, u01_request,
            legacy_scopes=(), tool_env=None, source_objects=None, source_grants=None,
            feed_providers=None, preference_profiles=None, routine_providers=None,
            routine_bindings=(), memory_grants=(), registry=None, observations=None,
            materials=None, material_registry_factory=None, asr_executor=None, mm_bindings=None, notification=None, approval=None,
            clock=None):
    """Return concrete services for App, reusing exactly core_host.store.

    legacy_scopes explicitly authorizes access to the WHOLE legacy Core store:
    its old task/event rows have no owner column. Never infer these grants from
    the mere existence of an authenticated user. identity_for must re-resolve
    selectors against the host's current session/profile authority.
    """
    from assisthub_core.groups import GroupsService
    from assisthub_core.goals import GoalsService, FIELDS as GOAL_FIELDS
    from assisthub_core.feed_state import FeedStateService
    from assisthub_core.chat_feedback import ChatFeedbackService, ChatFeedbackHost, HermesMessageAuthorizer
    from assisthub_core.preferences import CorePreferencesHost
    from assisthub_core.ui26_routines import RoutineService, dispatch_host
    from deploy.mimi_cli.ui26_connections import compose as connections, ConnectionHost
    from deploy.hermes.ui26_blocks import CoreBlockRepository, NativeRenderer, CoreBlocksHost, BlockError
    from deploy.hermes.ui26_actions import CoreActionService, NativeSessionSender
    store = core_host.store
    root = Path(lab_root).resolve()
    clock = clock or (lambda: datetime.now(timezone.utc))
    service = {}
    if mm_bindings is not None and not materials:
        raise ValueError('mm_host_requires_actual_attachments')
    service['connections'] = connections(store, sources=source_objects or {}, grants=source_grants or {}, clock=clock)
    service['groups'] = {'core': GroupsService(store)}
    service['mimi_goals'] = GoalsService(store)
    service['mimi_feed_source'] = ScopedFeed(service['connections'], feed_providers or {})
    service['mimi_feed_state'] = FeedStateService(store, service['mimi_feed_source'], clock)
    service['ui26.feed_summary'] = FeedSummary(service['mimi_feed_source'], service['mimi_feed_state'])
    service['routines_guard'] = RoutineService(store, routine_providers or {}, routine_bindings, clock)
    service['gu_renderer'] = CoreBlockRepository(store, NativeRenderer(root/'web/shared/genui/validate.mjs'))
    service['gu_actions'] = CoreActionService(store, service['gu_renderer'], NativeSessionSender(u01_request))
    # The authorizer chooses a native transport from the CURRENT trusted identity.
    def message_authorizer(identity, session_id, message_ids):
        return HermesMessageAuthorizer(NativeTransport(native_for(identity)))(identity, session_id, message_ids)
    service['gu_renderer'].message_authorizer = message_authorizer
    service['chat_feedback'] = ChatFeedbackService(store, message_authorizer, clock)
    service['core_host'] = core_host
    # Core's native tools and recovery guard, never a copy of domain algorithms.
    service['ui26.tool_contexts'] = {scope: ToolContext(
        lambda: open_reader(store.db_path), dict(tool_env or {}), now=clock,
        command=store.command) for scope in legacy_scopes}
    from assisthub_core.ui26_task_restore import TrackingCore
    service['ui26.task_core'] = TrackingCore({scope: store for scope in legacy_scopes}, clock)
    if registry:
        service['org_formal'] = dict(registry)
    if observations:
        if not registry:
            raise ValueError('actual_organization_requires_formal_registry')
        from engineering.parallel_control.ui26_org_actual import OrgActual, FileObservations
        service['org_actual'] = OrgActual.from_store(store, registry['registry_path'],
            FileObservations(observations['path'], source_id=observations['source_id'],
                             coverage_path=observations.get('coverage_path')),
            source_id=registry['source_id'], readers=observations['readers'], writers=observations['writers'])
    if materials:
        from adapters.multimodal.ui26_materials import AttachmentMaterials, HermesMessageReader
        service['attachments'] = AttachmentMaterials(core_host, **materials)
        if mm_bindings is not None:
            if material_registry_factory is not None or asr_executor is not None:
                raise ValueError('duplicate_mm_host_binding')
            mm = NativeMMHost(materials['registry_root'], mm_bindings)
            material_registry_factory = mm.registry_factory
            asr_executor = mm.executor
            service['ui26.mm_host'] = mm
        if material_registry_factory is not None:
            # Existing U09/U10 documented seam, preserving the native recovery guard.
            service['attachments']._registry_type = material_registry_factory
    if asr_executor:
        if 'attachments' not in service:
            raise ValueError('asr_requires_actual_materials')
        from adapters.multimodal.ui26_asr import ASRService
        service['asr'] = ASRService(store, service['attachments'], asr_executor)
    if notification:
        from adapters.notify.ui26_notifications import (NotificationService, NotificationSources,
            TrustedChannels, ReservedOutbox, NotificationHost)
        # Existing native outbox only. No consumer/thread is started by composition.
        service['notifications'] = NotificationService(store,
            ReservedOutbox(notification['spool_dir'], source='ui26'),
            NotificationSources(notification['hermes_get'], service['mimi_feed_source']),
            TrustedChannels(service['connections'], notification['channels']))
        host = NotificationHost(service['notifications'], identity_for)
        core_host.bind_ui26('ui26_notifications', host.call)
    if approval:
        from deploy.hermes.patch_hermes_approval import create_core_approval_service, install_native_approval_bridge
        service['approval'] = create_core_approval_service(store, approval['transport'], approval['action_bindings'])
        if approval.get('native_adapter') is not None:
            resolver = approval.get('identity_for_run')
            if not callable(resolver):
                raise ValueError('trusted_native_run_identity_required')
            service['ui26.approval_bridge'] = install_native_approval_bridge(
                approval['native_adapter'], service['approval'], identity_for_run=resolver,
                compensation_for_call=approval.get('compensation_for_call'))
    # These handlers retain CoreServiceHost's existing owner-only socket guard.
    # No handler becomes a generic MCP/model tool.
    def identities_get(selector):
        return identity_for(selector)
    connection_host = ConnectionHost(service['connections'], _IdentityMap(identity_for))
    core_host.bind_ui26('ui26_connections', lambda r: connection_host.call(r, privileged=True))
    preference_host = CorePreferencesHost(store, preference_profiles or {}, clock)
    def preferences(request):
        identity = identity_for(request.get('selector')) if isinstance(request, dict) else None
        binding = (preference_profiles or {}).get(request.get('selector')) if isinstance(request, dict) else None
        if not identity or identity.get('authenticated') is not True or not binding or binding['principal'] != identity.get('principal'):
            raise ServiceRejected('preferences_identity_unavailable')
        return preference_host.call(request, privileged=True)
    core_host.bind_ui26('ui26_preferences', preferences)
    core_host.bind_ui26('ui26_routines', lambda r: dispatch_host(service['routines_guard'], _IdentityMap(identity_for), r, privileged=True))
    feedback_host = ChatFeedbackHost(service['chat_feedback'], identities_get)
    core_host.bind_ui26('ui26_chat_feedback', feedback_host.call)
    block_host = CoreBlocksHost(service['gu_renderer'], identities_get)
    def blocks(request):
        try:
            return block_host.call(request)
        except BlockError as error:
            raise ServiceRejected('UI26_BLOCK_ERROR:' + json.dumps(dict(code=error.code, message=str(error), status=error.status))) from error
    core_host.bind_ui26('gu_renderer', blocks)
    def actions(request):
        if not isinstance(request, dict) or set(request) != {'selector', 'operation', 'args'}:
            raise ServiceRejected('invalid_ui26_action_request')
        identity = identity_for(request['selector'])
        if not identity or identity.get('authenticated') is not True:
            raise ServiceRejected('ui26_identity_unavailable')
        operation, args = request['operation'], request['args']
        if operation in ('submit','status') and isinstance(args, dict) and set(args) == {'payload'}:
            return getattr(service['gu_actions'], operation)(args['payload'], identity)
        if operation == 'plain' and isinstance(args, dict) and set(args) == {'session_id','message_id'}:
            return service['gu_actions'].plain(**args, identity=identity)
        raise ServiceRejected('invalid_ui26_action_operation')
    core_host.bind_ui26('gu_actions', actions)
    for domain, key, operations in (
        ('ui26_groups', 'groups', GroupsService.OPERATIONS),
        ('ui26_goals', 'mimi_goals', GOAL_FIELDS),
        ('ui26_feed_state', 'mimi_feed_state', ('get_feed_states','mark_feed_read','set_feed_rating')),
        ('ui26_approval','approval',('list','read','decision','undo','stop')),
        ('ui26_org_actual','org_actual',('snapshot','decide')),
        ('ui26_attachments','attachments',('policy','upload','lookup','cancel','original','bind','history')),
        ('ui26_asr','asr',('prepare','submit','resume','jobs')),
    ):
        actual = service.get(key)
        if actual is not None:
            if key == 'groups':
                actual = actual['core']
                operations = GroupsService.OPERATIONS
            core_host.bind_ui26(domain, SelectorDomain(actual, identity_for, operations))
    return service


class _IdentityMap:
    """Mapping facade that never snapshots a revocable selector identity."""
    def __init__(self, resolve):
        self.resolve = resolve

    def get(self, selector, default=None):
        result = self.resolve(selector)
        return result if result is not None else default
